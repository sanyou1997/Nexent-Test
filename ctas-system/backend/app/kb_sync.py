"""法规库 ↔ Nexent 知识库 联动状态（平台租户 + 各部门租户）。

平台法规库是主本，各 Nexent 租户里的「纪检监察业务平台法规库」是它的检索副本，由
docker/nexent/sync_regulations_kb.sh 单向增量同步（入库必须走 Nexent 自身流水线，平台进程无权直接写 Nexent 知识库）：
- 平台租户（部署时的 Nexent 账号）按 Nexent 标准流水线入库，向量只在这里算一次；
- 部门租户模式下，每个部门租户各有一份只读副本（Nexent 2.8.5 智能体不能跨租户检索），由平台租户的入库结果
  直接复制过去（同一向量模型时不重算向量；模型不同的租户自动改为按标准流水线入库）。
本模块负责让联动「可见、可核对」：
- 同步脚本结束时调用 `python -m app.kb_sync record`，按租户记录本次同步进去的各法规同步指纹；
- 平台随时按当前条文重算指纹，与各租户的记录比对：已同步 / 有更新待同步 / 未同步，以及待移除的旧文件；
- 平台管理员可在页面上「请求同步到全部租户」，由部署机上的定时同步（--all --if-needed）执行。

命令行（在 ctas 容器内运行，由同步脚本调用）：
  python -m app.kb_sync record <manifest.json> [--email <账号>] [--all]   从标准输入读同步结果（最后一行 JSON）
  python -m app.kb_sync pending     需要同步时输出原因（platform / dept:<id> / request），无输出 = 都已同步
  python -m app.kb_sync targets     已开通的部门租户，每行「部门id:编码:Nexent账号邮箱」
  python -m app.kb_sync summary     从标准输入读同步结果，输出各租户一行的摘要（有租户失败时退出码 4）
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from app.config import BASE_DIR

STATE_FILE = Path(os.getenv("CTAS_KB_SYNC_FILE", str(BASE_DIR / "data" / "kb_sync.json")))
REQUEST_FILE = Path(os.getenv("CTAS_KB_SYNC_REQUEST_FILE", str(BASE_DIR / "data" / "kb_sync_request.json")))
KB_NAME = "纪检监察业务平台法规库"
SYNC_CMD = "sh docker/nexent/sync_regulations_kb.sh --all"
CRON_LINE = ("*/5 * * * * cd /opt/ctas-system && sh docker/nexent/sync_regulations_kb.sh --all --if-needed "
             ">> /var/log/ctas_kb.log 2>&1")
STALE_REQUEST_MIN = 15           # 请求超过这么久还没执行：多半没配定时同步，页面提示改为手动执行


# ----------------------------------------------------------------- 状态文件

def load_state() -> dict:
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"platform": {}, "tenants": {}}
    if "files" in st:                       # 旧格式：只记一个租户
        st = {"platform": st, "tenants": {}}
    st.setdefault("platform", {})
    st.setdefault("tenants", {})
    return st


def _save(st: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _entry(res: dict, manifest: dict, mode: str) -> dict:
    pending = set(res.get("still_processing") or [])
    return {
        "kb": res.get("kb", KB_NAME), "index": res.get("index", ""), "tenant": res.get("tenant", ""),
        "synced_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "mode": mode,
        "files": {f: m["fingerprint"] for f, m in manifest.items() if f not in pending},
        "still_processing": sorted(pending), "error": "",
        "last_run": {k: res.get(k) for k in ("uploaded", "copied", "skipped", "removed")},
    }


def _dept_by_email(cfg: dict) -> dict[str, str]:
    return {(t.get("email") or "").lower(): did for did, t in (cfg.get("dept_tenants") or {}).items() if t.get("email")}


def record(result: dict, manifest: dict, email: str = "", all_run: bool = False) -> dict:
    """result：sync_regulations_kb.py 输出（含 copies：复制到各部门租户的结果）；manifest：本次导出的
    {文件名: {fingerprint, title}}。仍在入库处理中的文件不记为已同步；复制失败的租户保留上次记录并标出错误。"""
    from app import nexent_client as nx
    by_email = _dept_by_email(nx.load_settings())
    st = load_state()
    did = by_email.get((email or "").lower())
    if did:
        st["tenants"][did] = _entry(result, manifest, "upload")
    else:
        st["platform"] = _entry(result, manifest, "upload")
    n = 0
    for c in result.get("copies") or []:
        cdid = by_email.get((c.get("email") or "").lower())
        if not cdid:
            continue
        if c.get("error"):
            old = st["tenants"].get(cdid) or {}
            st["tenants"][cdid] = {**old, "error": c["error"][:200], "failed_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
            continue
        st["tenants"][cdid] = _entry(c, manifest, c.get("mode") or "copy")
        n += 1
    _save(st)
    if all_run:
        req = load_request()
        if req and req.get("ts", 0) <= result.get("started", time.time()):
            REQUEST_FILE.unlink(missing_ok=True)
    return {"platform": not did, "tenants": n + (1 if did else 0)}


# ----------------------------------------------------------------- 同步请求（页面 → 部署机定时同步）

def load_request() -> dict:
    try:
        return json.loads(REQUEST_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def request_sync(username: str) -> dict:
    req = {"at": datetime.now().strftime("%Y-%m-%d %H:%M"), "ts": time.time(), "by": username}
    REQUEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    REQUEST_FILE.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
    return req


def _request_view() -> dict | None:
    req = load_request()
    if not req:
        return None
    waited = (time.time() - req.get("ts", time.time())) / 60
    return {"at": req.get("at", ""), "by": req.get("by", ""), "stale": waited > STALE_REQUEST_MIN}


# ----------------------------------------------------------------- 比对

def _compare(current: dict, st: dict) -> dict:
    synced = st.get("files") or {}
    counts, items = {"synced": 0, "changed": 0, "new": 0}, []
    for fname, f in current.items():
        s = "new" if fname not in synced else "changed" if synced[fname] != f["fingerprint"] else "synced"
        counts[s] += 1
        items.append({"regulation_id": f["regulation_id"], "title": f["title"], "file": fname,
                      "articles": f["articles"], "status": s})
    removed = sorted(set(synced) - set(current))
    return {**counts, "items": items, "removed": removed,
            "in_sync": bool(st.get("files") is not None and st) and counts["changed"] == counts["new"] == 0 and not removed}


def _tenants(db, cfg: dict) -> list[tuple[int, str, str, dict]]:
    """[(部门 id, 编码, 名称, 租户配置)]：已开通 Nexent 租户的业务部门（不看租户模式，见 dept_kb.pending）。"""
    from app.models import Department
    dts = cfg.get("dept_tenants") or {}
    out = []
    for d in (db.query(Department).filter(Department.is_system.is_(False), Department.enabled.is_(True))
              .order_by(Department.sort, Department.id)):
        t = dts.get(str(d.id)) or {}
        if t.get("api_key") and t.get("email"):
            out.append((d.id, d.code, d.name, t))
    return out


def status(db) -> dict:
    from app import nexent_client as nx
    from app.kb_export import build
    st = load_state()
    current = build(db)
    plat = st["platform"]
    p = _compare(current, plat)
    tenants = []
    for did, code, name, _t in _tenants(db, nx.load_settings()):
        ts = st["tenants"].get(str(did)) or {}
        c = _compare(current, ts)
        tenants.append({"dept_id": did, "code": code, "name": name, "synced_at": ts.get("synced_at", ""),
                        "in_sync": c["in_sync"] and not ts.get("error"), "synced": c["synced"],
                        "pending": c["changed"] + c["new"] + len(c["removed"]), "mode": ts.get("mode", ""),
                        "error": ts.get("error", ""), "ever": bool(ts.get("files"))})
    return {
        "configured": bool(plat), "kb": plat.get("kb") or KB_NAME, "index": plat.get("index", ""),
        "synced_at": plat.get("synced_at", ""), "still_processing": plat.get("still_processing") or [],
        "total": len(current), "synced": p["synced"], "changed": p["changed"], "new": p["new"], "removed": p["removed"],
        "in_sync": p["in_sync"], "items": p["items"],
        "tenants": tenants, "tenants_in_sync": sum(1 for t in tenants if t["in_sync"]),
        "all_in_sync": p["in_sync"] and all(t["in_sync"] for t in tenants),
        "request": _request_view(), "sync_command": SYNC_CMD, "cron": CRON_LINE,
    }


def pending(db) -> list[str]:
    """定时同步据此决定要不要跑：平台租户或任一部门租户与主本不一致、上次有文件没入库完、或管理员请求了同步。"""
    from app import nexent_client as nx
    from app.kb_export import build
    st = load_state()
    current = build(db)
    out = []
    if not _compare(current, st["platform"])["in_sync"] or st["platform"].get("still_processing"):
        out.append("platform")
    for did, _code, _name, _t in _tenants(db, nx.load_settings()):
        ts = st["tenants"].get(str(did)) or {}
        if not _compare(current, ts)["in_sync"] or ts.get("still_processing") or ts.get("error"):
            out.append(f"dept:{did}")
    if load_request():
        out.append("request")
    return out


def summary(result: dict) -> tuple[list[str], int]:
    """同步脚本的屏幕摘要：每个租户一行。有租户失败时返回码 4（定时任务日志里能看出来）。"""
    from app import nexent_client as nx
    names = {(t.get("email") or "").lower(): t.get("name") or t.get("code") or ""
             for t in (nx.load_settings().get("dept_tenants") or {}).values()}

    def line(who: str, r: dict) -> str:
        how, n = ("复制", r.get("copied")) if r.get("mode") == "copy" else ("上传", r.get("uploaded"))
        s = f"  {who}：{how} {n or 0} 部，未变 {r.get('skipped') or 0} 部，移除 {len(r.get('removed') or [])} 部"
        if r.get("still_processing"):
            s += f"，{len(r['still_processing'])} 部下次补齐"
        return s + (f"（{r['note']}）" if r.get("note") else "")

    out, rc = [line("平台租户", {**result, "mode": "upload"})], 0
    for c in result.get("copies") or []:
        who = names.get((c.get("email") or "").lower()) or (c.get("email") or "").split("@")[0]
        if c.get("error"):
            out.append(f"  {who}：失败（{c['error']}）")
            rc = 4
        else:
            out.append(line(who, c))
    if result.get("still_processing"):
        out.append("注意：平台租户有法规还没入库完成，稍后重跑本脚本（或等下一轮定时同步）补齐，已完成的会跳过")
    return out, rc


def main(argv: list[str]) -> int:
    from app.database import SessionLocal
    cmd = argv[0] if argv else ""
    if cmd == "summary":
        lines, rc = summary(json.loads(sys.stdin.read().strip().splitlines()[-1]))
        print("\n".join(lines))
        return rc
    if cmd == "record" and len(argv) >= 2:
        email = argv[argv.index("--email") + 1] if "--email" in argv[2:] else ""
        res = json.loads(sys.stdin.read().strip().splitlines()[-1])
        out = record(res, json.loads(Path(argv[1]).read_text(encoding="utf-8")), email=email, all_run="--all" in argv[2:])
        print(json.dumps(out, ensure_ascii=False))
        return 0
    if cmd in ("pending", "targets"):
        db = SessionLocal()
        try:
            if cmd == "pending":
                for row in pending(db):
                    print(row)
            else:
                from app import nexent_client as nx
                for did, code, _name, t in _tenants(db, nx.load_settings()):
                    print(f"{did}:{code}:{t['email']}")
        finally:
            db.close()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
