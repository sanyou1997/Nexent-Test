"""把业务平台法规库同步进 Nexent 知识库（在 nexent-config 容器内运行，走 Nexent 自身的上传 / 入库服务函数）。

平台法规库是主本，Nexent 知识库是检索副本（单向同步）：
- 知识库不存在则创建（向量模型沿用租户当前的 Embedding 配置，或 --embedding-model-id 指定）；
- 逐文件比对「同步指纹」：新增 / 内容有变化的重新上传入库，主本已下架的从知识库删除，未变化的跳过；
- 入库走 Nexent 标准流水线（MinIO + data-process，按标题切块，每条法规一块并带条号）。

用法见 sync_regulations_kb.sh；单独运行：
  docker exec -w /opt/backend -e PYTHONPATH=/opt/backend nexent-config \
      python /tmp/sync_regulations_kb.py --email <租户管理员邮箱> --dir /tmp/ctas_kb [--kb 纪检监察业务平台法规库] [--wait 600]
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
from database.db_models import KnowledgeRecord, UserTenant
from management.services.file.service import upload_files_impl
from management.services.knowledge_base.ingestion import trigger_data_process
from management.services.knowledge_base.service import ElasticSearchService, get_vector_db_core
from management.services.knowledge_base.task_state import get_redis_service
from management.services.permission.identity.authentication_helpers import generate_session_jwt
from management.services.configuration.tenant.settings import tenant_config_manager

ES = os.environ.get("ELASTICSEARCH_HOST", "http://nexent-elasticsearch:9200")
ES_HEADERS = {"Authorization": "ApiKey " + os.environ["ELASTICSEARCH_API_KEY"]} if os.environ.get("ELASTICSEARCH_API_KEY") else {}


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


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--dir", default="/tmp/ctas_kb")
    ap.add_argument("--kb", default="纪检监察业务平台法规库")
    ap.add_argument("--embedding-model-id", type=int, default=None)
    ap.add_argument("--wait", type=int, default=600, help="等待入库完成的秒数（0 不等待）")
    ap.add_argument("--batch", type=int, default=6, help="每批入库的文件数（0 = 一次全传）")
    a = ap.parse_args()

    src = Path(a.dir)
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))

    with get_db_session() as db:
        u = db.scalars(select(UserTenant).where(func.lower(UserTenant.user_email) == a.email.lower(),
                                                UserTenant.delete_flag == "N")).one()
        uid, tid = u.user_id, u.tenant_id
        rec = db.scalars(select(KnowledgeRecord).where(KnowledgeRecord.tenant_id == tid,
                                                       KnowledgeRecord.knowledge_name == a.kb,
                                                       KnowledgeRecord.delete_flag != "Y")).first()
        index = rec.index_name if rec else None

    vdb = get_vector_db_core(db_type=VectorDatabaseType.ELASTICSEARCH)
    created = False
    if not index:
        emb_id = a.embedding_model_id or (tenant_config_manager.get_model_config("EMBEDDING_ID", tenant_id=tid) or {}).get("model_id")
        res = ElasticSearchService.create_knowledge_base(
            knowledge_name=a.kb, embedding_dim=None, vdb_core=vdb, user_id=uid, tenant_id=tid,
            ingroup_permission="READ_ONLY", embedding_model_id=emb_id, preserve_source_file=True)
        index, created = res["id"], True

    if not created:
        ensure_index_ready(index)
    listed = await ElasticSearchService.list_files(index, include_chunks=False, vdb_core=vdb)
    existing: dict[str, list[str]] = {}
    for f in listed.get("files", []):
        existing.setdefault(f.get("file") or f.get("filename") or "", []).append(f.get("path_or_url"))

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
    batch = a.batch if a.batch > 0 else max(1, len(to_upload))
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
        wait = set(group)
        while wait and a.wait and time.time() - t0 < a.wait:
            await asyncio.sleep(5)
            try:
                wait = {n for n in wait if not has_fingerprint(index, n, manifest[n]["fingerprint"])}
            except ESUnavailable:
                continue      # 入库期间 ES 短暂不可用：继续等，到时仍未入库的列入 still_processing
        pending |= wait
        if a.wait and wait and time.time() - t0 >= a.wait:
            pending |= set(to_upload[k + batch:])
            stopped = "等待超时"
            break

    print(json.dumps(dict(
        tenant=tid[:8], kb=a.kb, index=index, created=created,
        uploaded=len(to_upload), skipped=len(skipped), removed=removed, stopped=stopped,
        still_processing=sorted(pending), task_submit=("ok" if tasks else None) if to_upload else "n/a",
        chunks=safe_chunks(index, manifest),
    ), ensure_ascii=False))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ESUnavailable as e:
        print(f"同步中止（未改动知识库）：{e}。常见原因是内存不足，恢复 Elasticsearch 后重跑", file=sys.stderr)
        sys.exit(3)
