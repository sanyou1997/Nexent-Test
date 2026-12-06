"""把业务平台法规库同步进 Nexent 知识库（在 nexent-config 容器内运行，走 Nexent 自身的上传 / 入库服务函数）。

平台法规库是主本，Nexent 知识库是检索副本（单向同步）：
- 知识库不存在则创建（向量模型沿用租户当前的 Embedding 配置，或 --embedding-model-id 指定）；
- 逐文件比对「同步指纹」：新增 / 内容有变化的重新上传入库，主本已下架的从知识库删除，未变化的跳过；
- 入库走 Nexent 标准流水线（MinIO + data-process，按标题切块，每条法规一块并带条号）。

同步到多个租户（--copy-to）：向量只在 --email 的租户（平台租户）算一次，其余租户直接复制它的入库结果：
- Nexent 2.8.5 的智能体不能跨租户检索，每个部门租户都要有一份「纪检监察业务平台法规库」；
- 同一向量模型（模型名、模型路径、维度相同）时，把平台租户索引里该法规的切块原样复制（Elasticsearch _reindex），
  不再逐租户解析、切块、算向量；目标租户用的向量模型不同则自动改走标准流水线；
- 复制来的切块与平台租户共用同一个原文件（MinIO 对象），在目标租户删除时只删索引里的切块，不动原文件；
  目标租户自己上传过的旧副本（改用复制之前的）照常走 Nexent 删除（连同它自己的原文件）。

用法见 sync_regulations_kb.sh；单独运行：
  docker exec -w /opt/backend -e PYTHONPATH=/opt/backend nexent-config \
      python /tmp/sync_regulations_kb.py --email <租户账号邮箱> --dir /tmp/ctas_kb [--kb 纪检监察业务平台法规库] [--wait 600] \
      [--copy-to <部门租户账号1>,<部门租户账号2>...]
"""
import argparse
import asyncio
import io
import json
import os
import sys
import time
from pathlib import Path

import requests
from sqlalchemy import func, select
from starlette.datastructures import Headers, UploadFile

from consts.const import VectorDatabaseType
from consts.model import ProcessParams
from consts.task_recovery import CONFIG_SERVICE_NAME
from database.client import get_db_session
from database.db_models import KnowledgeFileLifecycle, KnowledgeRecord, ModelRecord, UserTenant
from management.services.file.service import upload_files_impl
from management.services.knowledge_base.ingestion import trigger_data_process
from management.services.knowledge_base.service import ElasticSearchService, get_vector_db_core
from management.services.knowledge_base.task_state import get_redis_service
from management.services.permission.identity.authentication_helpers import generate_session_jwt
from management.services.configuration.tenant.settings import tenant_config_manager

ES = os.environ.get("ELASTICSEARCH_HOST", "http://nexent-elasticsearch:9200")
ES_HEADERS = {"Authorization": "ApiKey " + os.environ["ELASTICSEARCH_API_KEY"]} if os.environ.get("ELASTICSEARCH_API_KEY") else {}
COPY_GROUP = 40          # 每次 _reindex 复制的法规数


class ESUnavailable(RuntimeError):
    pass


def es_count(index: str, query: dict) -> int:
    """查询失败必须报错：曾把失败当作 0 条，ES 异常期间会把全部法规判为「有变化」先删后传，知识库被清空。"""
    try:
        r = requests.post(f"{ES}/{index}/_count", headers=ES_HEADERS, json={"query": query}, timeout=30, verify=False)
    except requests.RequestException as e:
        raise ESUnavailable(f"连不上 Elasticsearch：{type(e).__name__}") from e
    if not r.ok:
        raise ESUnavailable(f"Elasticsearch 查询返回 {r.status_code}（索引 {index}）")
    body = r.json()
    if (body.get("_shards") or {}).get("failed"):
        raise ESUnavailable(f"索引 {index} 有分片不可用")
    return body.get("count", 0)


def es_call(method: str, path: str, body: dict | None = None, params: dict | None = None, timeout: int = 60) -> dict:
    try:
        r = requests.request(method, f"{ES}/{path}", headers=ES_HEADERS, json=body, params=params, timeout=timeout, verify=False)
    except requests.RequestException as e:
        raise ESUnavailable(f"连不上 Elasticsearch：{type(e).__name__}") from e
    if not r.ok:
        raise ESUnavailable(f"Elasticsearch {path.split('?')[0]} 返回 {r.status_code}：{r.text[:160]}")
    return r.json()


def ensure_index_ready(index: str) -> None:
    """动手改知识库之前先确认索引可用（green / yellow），否则中止，不做任何改动。"""
    try:
        r = requests.get(f"{ES}/_cluster/health/{index}", headers=ES_HEADERS, params={"timeout": "20s", "wait_for_status": "yellow"},
                         timeout=40, verify=False)
        status = r.json().get("status", "")
    except (requests.RequestException, ValueError) as e:
        raise ESUnavailable(f"连不上 Elasticsearch：{type(e).__name__}") from e
    if status not in ("green", "yellow"):
        raise ESUnavailable(f"知识库索引 {index} 状态为 {status or r.status_code}，不可用")


def chunks_of(index: str, filename: str) -> int:
    return es_count(index, {"term": {"filename": filename}})


def has_fingerprint(index: str, filename: str, fp: str) -> bool:
    return es_count(index, {"bool": {"filter": [{"term": {"filename": filename}}],
                                     "must": [{"match_phrase": {"content": f"同步指纹 {fp}"}}]}}) > 0


def refresh(index: str) -> None:
    try:
        requests.post(f"{ES}/{index}/_refresh", headers=ES_HEADERS, timeout=30, verify=False)
    except requests.RequestException:
        pass


async def wait_gone(index: str, names: list[str], vdb, seconds: int = 60) -> None:
    """等旧文档确实从知识库文件列表里消失。Nexent 上传时按这份列表查重名：旧文档刚删还看得到时，
    新文件会被改名成「原名_1」，之后按原名就找不到了。"""
    low = {n.lower() for n in names}
    for _ in range(max(1, seconds // 2)):
        refresh(index)
        listed = await ElasticSearchService.list_files(index, include_chunks=False, vdb_core=vdb)
        left = {(f.get("file") or f.get("filename") or "").strip().lower() for f in listed.get("files", [])} & low
        if not left:
            return
        await asyncio.sleep(2)


def safe_chunks(index: str, manifest: dict) -> dict:
    try:
        return {n: chunks_of(index, n) for n in manifest}
    except ESUnavailable:
        return {}            # 只是汇总展示，入库情况以 still_processing 为准


# ----------------------------------------------------------------- 租户与知识库

def tenant_kb(email: str, kb: str) -> tuple[str, str, str | None]:
    """(user_id, tenant_id, 知识库索引名或 None)。"""
    with get_db_session() as db:
        u = db.scalars(select(UserTenant).where(func.lower(UserTenant.user_email) == email.lower(),
                                                UserTenant.delete_flag == "N")).one()
        rec = db.scalars(select(KnowledgeRecord).where(KnowledgeRecord.tenant_id == u.tenant_id,
                                                       KnowledgeRecord.knowledge_name == kb,
                                                       KnowledgeRecord.delete_flag != "Y")).first()
        return u.user_id, u.tenant_id, (rec.index_name if rec else None)


def create_kb(kb: str, uid: str, tid: str, vdb, emb_id: int | None = None) -> str:
    emb_id = emb_id or (tenant_config_manager.get_model_config("EMBEDDING_ID", tenant_id=tid) or {}).get("model_id")
    res = ElasticSearchService.create_knowledge_base(
        knowledge_name=kb, embedding_dim=None, vdb_core=vdb, user_id=uid, tenant_id=tid,
        ingroup_permission="READ_ONLY", embedding_model_id=emb_id, preserve_source_file=True)
    return res["id"]


async def existing_files(index: str, vdb) -> dict[str, list[str]]:
    listed = await ElasticSearchService.list_files(index, include_chunks=False, vdb_core=vdb)
    out: dict[str, list[str]] = {}
    for f in listed.get("files", []):
        out.setdefault(f.get("file") or f.get("filename") or "", []).append(f.get("path_or_url"))
    return out


def vector_signature(index: str) -> dict:
    """知识库的向量口径：模型名、模型路径、索引里的向量维度。三者相同，切块向量就能直接复用。"""
    with get_db_session() as db:
        rec = db.scalars(select(KnowledgeRecord).where(KnowledgeRecord.index_name == index,
                                                       KnowledgeRecord.delete_flag != "Y")).first()
        m = db.get(ModelRecord, rec.embedding_model_id) if rec is not None and rec.embedding_model_id else None
        name = (m.model_name if m is not None else (rec.embedding_model_name if rec is not None else "")) or ""
        repo = (m.model_repo if m is not None else "") or ""
    mapping = es_call("GET", f"{index}/_mapping")
    props = (next(iter(mapping.values()), {}).get("mappings") or {}).get("properties") or {}
    return {"model": name, "repo": repo, "dims": (props.get("embedding") or {}).get("dims")}


def same_vectors(a: dict, b: dict) -> bool:
    return bool(a.get("model") and a.get("dims")) and all(a.get(k) == b.get(k) for k in ("model", "repo", "dims"))


def owned_paths(index: str) -> set[str]:
    """目标租户自己上传进这个知识库的原文件（Nexent 有它的入库记录）；复制来的切块没有。"""
    with get_db_session() as db:
        rows = db.scalars(select(KnowledgeFileLifecycle.object_name).where(
            KnowledgeFileLifecycle.index_name == index, KnowledgeFileLifecycle.delete_flag != "Y")).all()
    return {r for r in rows if r}


# ----------------------------------------------------------------- 标准流水线（算向量）

async def sync_tenant(email: str, kb: str, src: Path, manifest: dict, vdb, emb_id: int | None, wait: int, batch_size: int) -> dict:
    uid, tid, index = tenant_kb(email, kb)
    created = False
    if not index:
        index, created = create_kb(kb, uid, tid, vdb, emb_id), True

    if not created:
        ensure_index_ready(index)
    existing = await existing_files(index, vdb)

    to_upload, skipped, removed = [], [], []
    for name, meta in manifest.items():
        if name in existing and has_fingerprint(index, name, meta["fingerprint"]):
            skipped.append(name)
            continue
        to_upload.append(name)

    # 指纹全部比对完、确认 ES 正常后才开始删改；比对期间任何查询失败都会中止（见 es_count）
    if not created:
        ensure_index_ready(index)

    async def drop(name: str):
        for path in existing.get(name, []):
            if not path:
                continue
            await ElasticSearchService.delete_document_by_scope(index, path, "full", vdb)
            try:
                get_redis_service().delete_document_records(index, path)
            except Exception:
                pass

    for name in list(existing):
        if name and name not in manifest:  # 主本已下架 / 改名
            await drop(name)
            removed.append(name)
    # 分批入库：一批入完再传下一批。一次全传会同时占满解析、向量与 Elasticsearch，内存紧张的机器上会把 ES 压垮
    tasks, pending, stopped = None, set(), ""
    batch = batch_size if batch_size > 0 else max(1, len(to_upload))
    t0 = time.time()
    for k in range(0, len(to_upload), batch):
        group = to_upload[k:k + batch]
        try:
            ensure_index_ready(index) if not created or k else None
        except ESUnavailable as e:
            stopped = str(e)
            pending |= set(to_upload[k:])       # 这些还没有动过，旧内容仍在库里
            break
        for name in group:
            await drop(name)
        if any(name in existing for name in group):
            await wait_gone(index, group, vdb)
        files = [UploadFile(file=io.BytesIO((src / n).read_bytes()), filename=n,
                            headers=Headers({"content-type": "text/markdown"})) for n in group]
        errors, paths, names = await upload_files_impl("minio", files, None, index, uid,
                                                       uploader_tenant_id=tid, upload_owner_service=CONFIG_SERVICE_NAME)
        if errors:
            print(json.dumps({"upload_errors": errors}, ensure_ascii=False))
        params = ProcessParams(chunking_strategy="by_title", source_type="minio", index_name=index,
                               authorization=generate_session_jwt(uid))
        # 按原名入库（不用上传接口返回的去重名）：同名旧文档已删，去重名只会让下次比对找不到这部法规
        tasks = await trigger_data_process([{"path_or_url": x, "filename": n} for x, n in zip(paths, group)], params)
        left = set(group)
        while left and wait and time.time() - t0 < wait:
            await asyncio.sleep(5)
            try:
                left = {n for n in left if not has_fingerprint(index, n, manifest[n]["fingerprint"])}
            except ESUnavailable:
                continue      # 入库期间 ES 短暂不可用：继续等，到时仍未入库的列入 still_processing
        pending |= left
        if wait and left and time.time() - t0 >= wait:
            pending |= set(to_upload[k + batch:])
            stopped = "等待超时"
            break

    return dict(
        tenant=tid[:8], kb=kb, index=index, created=created,
        uploaded=len(to_upload), skipped=len(skipped), removed=removed, stopped=stopped,
        still_processing=sorted(pending), task_submit=("ok" if tasks else None) if to_upload else "n/a",
        chunks=safe_chunks(index, manifest),
    )


# ----------------------------------------------------------------- 复制到其他租户（不重算向量）

async def copy_tenant(email: str, kb: str, manifest: dict, source: dict, vdb, a, src: Path) -> dict:
    uid, tid, index = tenant_kb(email, kb)
    created = False
    if not index:
        index, created = create_kb(kb, uid, tid, vdb), True
    sig = vector_signature(index)
    if not same_vectors(source["signature"], sig):
        res = await sync_tenant(email, kb, src, manifest, vdb, None, a.wait, a.batch)
        return {**res, "email": email, "mode": "upload", "copied": 0,
                "note": f"向量模型与平台租户不同（{sig.get('model') or '未配置'}/{sig.get('dims')} 维），已按标准流水线入库"}

    ensure_index_ready(index)
    existing = await existing_files(index, vdb)
    owned = owned_paths(index)
    to_copy, skipped, waiting = [], [], []
    for name, meta in manifest.items():
        if name in existing and has_fingerprint(index, name, meta["fingerprint"]):
            skipped.append(name)
        elif name in source["done"]:
            to_copy.append(name)
        else:
            waiting.append(name)        # 平台租户还没入库完：本轮不复制，下次补齐
    removed = [n for n in existing if n and n not in manifest]
    ensure_index_ready(index)

    async def drop(name: str):
        for path in existing.get(name, []):
            if not path:
                continue
            if path in owned or path.startswith(f"attachments/{uid}/"):
                # 本租户自己上传的旧副本：走 Nexent 删除（切块、原文件、入库记录一起清）
                await ElasticSearchService.delete_document_by_scope(index, path, "full", vdb)
                try:
                    get_redis_service().delete_document_records(index, path)
                except Exception:
                    pass
            else:
                # 复制来的切块：原文件属于平台租户，只删本索引里的切块
                es_call("POST", f"{index}/_delete_by_query", {"query": {"term": {"path_or_url": path}}},
                        params={"refresh": "true", "conflicts": "proceed"}, timeout=120)

    for name in removed:
        await drop(name)
    for name in to_copy:
        if name in existing:
            await drop(name)
    for k in range(0, len(to_copy), COPY_GROUP):
        names = to_copy[k:k + COPY_GROUP]
        r = es_call("POST", "_reindex", {"source": {"index": source["index"], "query": {"terms": {"filename": names}}},
                                          "dest": {"index": index}},
                    params={"refresh": "true", "wait_for_completion": "true", "timeout": "10m"}, timeout=900)
        if r.get("failures"):
            raise ESUnavailable(f"复制切块失败：{json.dumps(r['failures'][:1], ensure_ascii=False)[:160]}")
    refresh(index)
    missing = [n for n in to_copy if not has_fingerprint(index, n, manifest[n]["fingerprint"])]
    return dict(email=email, tenant=tid[:8], kb=kb, index=index, created=created, mode="copy",
                copied=len(to_copy) - len(missing), uploaded=0, skipped=len(skipped), removed=removed,
                still_processing=sorted(set(waiting) | set(missing)), error="")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--dir", default="/tmp/ctas_kb")
    ap.add_argument("--kb", default="纪检监察业务平台法规库")
    ap.add_argument("--embedding-model-id", type=int, default=None)
    ap.add_argument("--wait", type=int, default=600, help="等待入库完成的秒数（0 不等待）")
    ap.add_argument("--batch", type=int, default=6, help="每批入库的文件数（0 = 一次全传）")
    ap.add_argument("--copy-to", default="", help="逗号分隔的其他租户账号：复制 --email 租户的入库结果，不重算向量")
    a = ap.parse_args()

    started = time.time()
    src = Path(a.dir)
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    vdb = get_vector_db_core(db_type=VectorDatabaseType.ELASTICSEARCH)

    res = await sync_tenant(a.email, a.kb, src, manifest, vdb, a.embedding_model_id, a.wait, a.batch)
    res["started"] = started
    targets = [e.strip() for e in a.copy_to.split(",") if e.strip() and e.strip().lower() != a.email.lower()]
    copies = []
    if targets:
        source = {"index": res["index"], "signature": vector_signature(res["index"]),
                  "done": set(manifest) - set(res["still_processing"])}
        for email in targets:
            try:
                copies.append(await copy_tenant(email, a.kb, manifest, source, vdb, a, src))
            except ESUnavailable as e:
                copies.append({"email": email, "error": f"Elasticsearch 不可用：{e}"[:200]})
            except Exception as e:        # 一个租户失败不影响其他租户
                copies.append({"email": email, "error": f"{type(e).__name__}: {e}"[:200]})
    res["copies"] = copies
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ESUnavailable as e:
        print(f"同步中止（未改动知识库）：{e}。常见原因是内存不足，恢复 Elasticsearch 后重跑", file=sys.stderr)
        sys.exit(3)
