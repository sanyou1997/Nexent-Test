"""部门资料库 ↔ 本部门 Nexent 知识库：导出同步文件、记录与比对同步状态（部署脚本与页面共用）。

知识库分两层：
- 公共库 = 平台法规库（平台管理员维护，各部门只读；业务指引、参考资料也在法规库里带标注维护），
  每个部门租户各有一份只读副本「纪检监察业务平台法规库」（sync_regulations_kb.sh）；
- 部门私有库 = 本模块：各部门在平台上传、维护（routers/dept_kb.py，按部门隔离）。部门租户模式下由
  docker/nexent/sync_dept_kb.sh 单向增量同步进该部门自己的 Nexent 租户「本部门资料库」，场景智能体同时挂
  「公共法规库 + 本部门资料库」。别的部门的租户里没有这份资料，Nexent 也拒绝跨租户读取。
- 共享租户模式下不同步：一个租户里的智能体所有部门都在用，私有资料放进去就不再私有。

命令行（在 ctas 容器内运行，由同步脚本调用）：
  python -m app.dept_kb export <目录> <部门id>            导出该部门进入智能体的资料（*.md + manifest.json）
  python -m app.dept_kb record <部门id> <manifest.json>   从标准输入读同步结果（最后一行 JSON），记录同步状态
  python -m app.dept_kb pending [--all]                    需要同步的部门，每行「部门id:编码:Nexent账号邮箱」
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from app.config import BASE_DIR

KB_NAME = "本部门资料库"
STATE_FILE = Path(os.getenv("CTAS_DEPT_KB_SYNC_FILE", str(BASE_DIR / "data" / "dept_kb_sync.json")))
FILE_ROOT = Path(os.getenv("CTAS_DEPT_KB_DIR", str(BASE_DIR / "data" / "dept_kb")))
SYNC_CMD = "sh docker/nexent/sync_dept_kb.sh"
NATURE = "本部门内部工作资料，只供本部门参考，不是法规依据；引用时注明「本部门资料」，定性量纪以法规原文为准"
SECTION = 900          # 每段约 900 字（按段落拼），段标题带资料名与「本部门资料」，切块后单看一块也知道出处

_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]+')


# ----------------------------------------------------------------- 渲染

def filename(doc) -> str:
    """文件名即 Nexent 检索结果里显示的来源名；带记录号保证部门内唯一（改标题 = 换文件，旧的自动删除）。"""
    return f"{_BAD.sub(' ', doc.title).strip()[:60] or '资料'}_{doc.id}.md"


def _sections(text: str) -> list[str]:
    paras = [re.sub(r"^#+\s*", "", p.strip()) for p in re.split(r"\n+", text or "")]
    out, cur = [], ""
    for p in paras:
        if not p:
            continue
        while len(p) > SECTION:              # 超长段落硬切
            if cur:
                out.append(cur)
                cur = ""
            out.append(p[:SECTION])
            p = p[SECTION:]
        if cur and len(cur) + len(p) + 1 > SECTION:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{p}" if cur else p
    if cur:
        out.append(cur)
    return out


def render(doc, dept_name: str) -> tuple[str, str]:
    short = (doc.title or "资料")[:30]
    secs = _sections(doc.text)
    body = "\n".join(f"## {short}（本部门资料）第{i}段\n\n{s}\n" for i, s in enumerate(secs, 1))
    fp = hashlib.sha256(f"{dept_name}|{doc.title}|{doc.category}|{body}".encode("utf-8")).hexdigest()[:12]
    day = (doc.created_at + (datetime.now() - datetime.utcnow())).strftime("%Y-%m-%d") if doc.created_at else ""
    head = (f"# {doc.title}（{dept_name}·本部门资料）\n\n"
            f"- 分类：{doc.category or '其他'}；上传：{day}；字数：{doc.chars or len(doc.text or '')}\n"
            f"- 性质：{NATURE}\n"
            f"- 来源：纪检监察业务平台·{dept_name}资料库（同步指纹 {fp}）\n")
    return head + "\n" + body, fp


def build(db, dept_id: int) -> dict:
    """{文件名: {text, fingerprint, title, doc_id, chars}}：该部门进入智能体检索的资料（不落盘）。

    按传入的部门显式过滤、不走请求范围（管理员概况要按部门算数量）；接口只传当前账号自己的部门。"""
    from app.models import Department, DeptKbDoc
    dept = db.get(Department, dept_id)
    if dept is None:
        return {}
    out = {}
    docs = (db.query(DeptKbDoc).filter(DeptKbDoc.dept_id == dept_id, DeptKbDoc.in_kb.is_(True))
            .order_by(DeptKbDoc.id).execution_options(tenancy_bypass=True).all())
    for d in docs:
        if not (d.text or "").strip():
            continue
        text, fp = render(d, dept.name)
        out[filename(d)] = {"text": text, "fingerprint": fp, "title": d.title, "doc_id": d.id, "chars": d.chars}
    return out


# ----------------------------------------------------------------- 同步状态

def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def record(dept_id: int, result: dict, manifest: dict) -> dict:
    """result：sync_regulations_kb.py 的输出；仍在入库处理中的文件不记为已同步。"""
    pending = set(result.get("still_processing") or [])
    allst = load_state()
    st = {
        "kb": result.get("kb", KB_NAME), "index": result.get("index", ""), "tenant": result.get("tenant", ""),
        "synced_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "files": {f: m["fingerprint"] for f, m in manifest.items() if f not in pending},
        "still_processing": sorted(pending),
        "last_run": {k: result.get(k) for k in ("uploaded", "skipped", "removed")},
    }
    allst[str(dept_id)] = st
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(allst, ensure_ascii=False, indent=1), encoding="utf-8")
    return st


def status(db, dept_id: int) -> dict:
    """本部门资料逐份的联动状态：synced 已同步 / changed 有更新待同步 / new 未同步 / processing 入库中；
    removed：已删除或移出智能体、还在 Nexent 知识库里的文件（下次同步时删除）。"""
    st = load_state().get(str(dept_id)) or {}
    synced, processing = st.get("files") or {}, set(st.get("still_processing") or [])
    current = build(db, dept_id)
    by_doc, counts = {}, {"synced": 0, "changed": 0, "new": 0, "processing": 0}
    for fname, f in current.items():
        if fname in processing:
            s = "processing"
        elif fname not in synced:
            s = "new"
        elif synced[fname] != f["fingerprint"]:
            s = "changed"
        else:
            s = "synced"
        counts[s] += 1
        by_doc[f["doc_id"]] = s
    removed = sorted(set(synced) - set(current))
    return {"synced_at": st.get("synced_at", ""), "kb": st.get("kb") or KB_NAME, "total": len(current), **counts,
            "removed": [re.sub(r"_\d+\.md$", "", r) for r in removed],
            "in_sync": bool(st) and counts["changed"] == counts["new"] == counts["processing"] == 0 and not removed,
            "by_doc": by_doc, "ever_synced": bool(st)}


def _tenant(cfg: dict, dept_id: int) -> dict:
    t = (cfg.get("dept_tenants") or {}).get(str(dept_id)) or {}
    return t if t.get("api_key") and t.get("email") else {}


def agent_link(dept_id: int) -> str:
    """本部门资料能否进入智能体：linked 已联动 / shared_mode 共享租户模式（不同步）/ not_opened 部门租户未开通。"""
    from app import nexent_client as nx
    cfg = nx.load_settings()
    if cfg.get("tenant_mode") != "per_dept":
        return "shared_mode"
    return "linked" if _tenant(cfg, dept_id) else "not_opened"


def pending(db, include_all: bool = False) -> list[str]:
    """需要同步的部门（本部门 Nexent 租户已开通）：从未同步过、资料有增删改、或上次有文件没入库完。
    不看租户模式：部门租户只服务本部门，同步进去不会外泄；首次部署时模式要等全部部门开通后才切换。"""
    from app import nexent_client as nx
    from app.models import Department
    cfg = nx.load_settings()
    rows = []
    for d in (db.query(Department).filter(Department.is_system.is_(False), Department.enabled.is_(True))
              .order_by(Department.sort, Department.id)):
        t = _tenant(cfg, d.id)
        if not t:
            continue
        if include_all or not status(db, d.id)["in_sync"]:
            rows.append(f"{d.id}:{d.code}:{t['email']}")
    return rows


def overview(db) -> list[dict]:
    """平台管理员看的各部门联动概况：只有数量，不含资料标题与内容。"""
    from app.models import Department, DeptKbDoc
    from sqlalchemy import func
    bypass = {"tenancy_bypass": True}
    totals = dict(db.query(DeptKbDoc.dept_id, func.count(DeptKbDoc.id)).group_by(DeptKbDoc.dept_id)
                  .execution_options(**bypass).all())
    out = []
    for d in (db.query(Department).filter(Department.is_system.is_(False))
              .order_by(Department.sort, Department.id)):
        s = status(db, d.id)
        out.append({"dept_id": d.id, "name": d.name, "docs": totals.get(d.id, 0), "in_kb": s["total"],
                    "pending": s["changed"] + s["new"] + s["processing"] + len(s["removed"]),
                    "synced_at": s["synced_at"], "link": agent_link(d.id)})
    return out


# ----------------------------------------------------------------- 命令行

def export(out_dir: str | Path, dept_id: int) -> dict:
    from app.database import SessionLocal
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):
        old.unlink()
    db = SessionLocal()
    try:
        files = build(db, dept_id)
    finally:
        db.close()
    manifest = {}
    for fname, f in files.items():
        (out / fname).write_text(f["text"], encoding="utf-8")
        manifest[fname] = {"fingerprint": f["fingerprint"], "title": f["title"], "doc_id": f["doc_id"]}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def main(argv: list[str]) -> int:
    from app.database import SessionLocal
    cmd = argv[0] if argv else ""
    if cmd == "export" and len(argv) >= 3:
        m = export(argv[1], int(argv[2]))
        print(json.dumps({"files": len(m)}, ensure_ascii=False))
    elif cmd == "record" and len(argv) >= 3:
        res = json.loads(sys.stdin.read().strip().splitlines()[-1])
        st = record(int(argv[1]), res, json.loads(Path(argv[2]).read_text(encoding="utf-8")))
        print(json.dumps({"recorded": len(st["files"]), "synced_at": st["synced_at"]}, ensure_ascii=False))
    elif cmd == "pending":
        db = SessionLocal()
        try:
            for row in pending(db, include_all="--all" in argv[1:]):
                print(row)
        finally:
            db.close()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
