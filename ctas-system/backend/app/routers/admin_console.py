"""系统管理控制台（仅平台管理员）：权限管理 · 内容管理 · 算力资源 · 数据库管理。

部门隔离不变：控制台只出条数、体积、用时等统计（跨部门统计显式 tenancy_bypass），不出任何部门的数据内容；
维护类操作（重建索引、ANALYZE、VACUUM、备份）在系统上下文里执行，并写审计日志。
"""
from __future__ import annotations

import os
import time
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import audit, db_admin, llm_quota, slowlog, tenancy
from app import nexent_client as nx
from app.agent_gate import GATE
from app.database import SessionLocal, get_db
from app.deps import ROLE_NAMES, require_roles
from app.models import (
    Dataset, Department, Document, DocumentTemplate, HistoricalReport, KeywordWhitelist, Regulation,
    RegulationArticle, User, VerifyRule,
)
from app.rag.status import KB_STATUSES

router = APIRouter(prefix="/api/admin", tags=["系统管理控制台"])
B = tenancy.BYPASS


# ================================================================ 权限管理

ROLE_DESC = {
    "admin": "全部系统管理功能（部门、账号、模型资源、数据库维护）；看不到各部门的数据；审理数据只读",
    "leader": "智慧审理只读查看 + 知识库与智能体中心；不受所在部门开通模块的限制",
    "staff": "按所在部门开通的功能模块使用；只看得到本部门的数据",
}


@router.get("/permissions", summary="权限矩阵：部门 × 功能模块，及角色与账号概况")
def permissions(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    tenants = nx.load_settings()
    per_dept = tenants.get("tenant_mode") == "per_dept"
    opened = {k for k, v in (tenants.get("dept_tenants") or {}).items() if v.get("api_key")}
    counts: dict = {}
    for did, role, active, n in db.query(User.dept_id, User.role, User.is_active, func.count(User.id)).group_by(
            User.dept_id, User.role, User.is_active).all():
        c = counts.setdefault(did, {"total": 0, "active": 0, "roles": {}})
        c["total"] += n
        c["active"] += n if active else 0
        c["roles"][role] = c["roles"].get(role, 0) + n
    depts = []
    for d in db.query(Department).order_by(Department.sort, Department.id).all():
        c = counts.get(d.id, {"total": 0, "active": 0, "roles": {}})
        depts.append({
            "id": d.id, "code": d.code, "name": d.name, "is_system": bool(d.is_system), "enabled": bool(d.enabled),
            "modules": [m for m in (d.modules or []) if m in tenancy.ASSIGNABLE],
            "members": c["total"], "active": c["active"], "roles": c["roles"],
            "trial_office": d.code == tenancy.TRIAL_DEPT, "mcp_token": bool(d.mcp_token_hash),
            "nexent": "平台租户" if (not per_dept or d.is_system) else ("已开通" if str(d.id) in opened else "未开通"),
        })
    role_n = dict(db.query(User.role, func.count(User.id)).group_by(User.role).all())
    active_n = db.query(func.count(User.id)).filter(User.is_active.is_(True)).scalar() or 0
    return {
        "modules": [m for m in tenancy.MODULES if m["key"] in tenancy.ASSIGNABLE],
        "kinds": tenancy.KIND_LABEL,
        "system_modules": [m for m in tenancy.MODULES if m["kind"] == "system"],
        "trial_modules": sorted(tenancy.TRIAL_MODULES),
        "depts": depts,
        "roles": [{"key": k, "label": v, "count": role_n.get(k, 0), "desc": ROLE_DESC.get(k, ""),
                   "modules": sorted(tenancy.LEADER_MODULES - tenancy.ALWAYS) if k == "leader" else None}
                  for k, v in ROLE_NAMES.items()],
        "users": {"total": sum(role_n.values()), "active": active_n, "disabled": sum(role_n.values()) - active_n},
    }


class PermIn(BaseModel):
    dept_id: int
    module: str
    enabled: bool


@router.put("/permissions", summary="开通 / 关闭某部门的某个功能模块")
def set_permission(body: PermIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    if body.module not in tenancy.ASSIGNABLE:
        raise HTTPException(400, "该模块不可分配（工作台始终可用，系统管理仅限平台管理员）")
    d = db.get(Department, body.dept_id)
    if not d:
        raise HTTPException(404, "部门不存在")
    if d.is_system:
        raise HTTPException(400, "系统管理部门的账号（平台管理员、委领导）按角色授权，不按部门模块")
    mods = set(m for m in (d.modules or []) if m in tenancy.ASSIGNABLE)
    before = sorted(mods)
    (mods.add if body.enabled else mods.discard)(body.module)
    d.modules = [m for m in tenancy.ASSIGNABLE if m in mods]
    tenancy.touch(d)
    db.commit()
    audit.write_log(db, user.id, user.username, "dept_module_toggle", "department", d.id,
                    {"dept": d.name, "module": tenancy.MODULE_LABEL.get(body.module, body.module),
                     "enabled": body.enabled, "before": before, "after": d.modules})
    return {"ok": True, "dept_id": d.id, "modules": d.modules}


# ================================================================ 内容管理

def _n(db: Session, col, *conds) -> int:
    return int(db.query(func.count(col)).filter(*conds).execution_options(**B).scalar() or 0)


@router.get("/content", summary="平台内容概况（只出条数）")
def content(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    live_regs = [rid for (rid,) in db.query(Regulation.id).filter(Regulation.status.in_(KB_STATUSES)).all()]
    by_status = dict(db.query(Regulation.status, func.count(Regulation.id)).group_by(Regulation.status).all())
    ds_rows = int(db.query(func.coalesce(func.sum(Dataset.row_count), 0)).execution_options(**B).scalar() or 0)
    rep_shared = _n(db, HistoricalReport.id, HistoricalReport.dept_id.is_(None))
    tpl_shared = _n(db, DocumentTemplate.id, DocumentTemplate.dept_id.is_(None))
    items = [
        {"key": "regulations", "label": "法规", "total": _n(db, Regulation.id), "active": len(live_regs),
         "active_label": "参与问答", "foot": " · ".join(f"{k} {v}" for k, v in sorted(by_status.items(), key=lambda x: -x[1])),
         "link": "/regulations"},
        {"key": "articles", "label": "法规条文", "total": _n(db, RegulationArticle.id),
         "active": _n(db, RegulationArticle.id, RegulationArticle.regulation_id.in_(live_regs)) if live_regs else 0,
         "active_label": "参与问答", "foot": "本地检索按条文建索引", "link": "/regulations"},
        {"key": "templates", "label": "文书模板", "total": _n(db, DocumentTemplate.id), "active": tpl_shared,
         "active_label": "平台共享", "foot": f"部门自建 {_n(db, DocumentTemplate.id, DocumentTemplate.dept_id.isnot(None))}",
         "link": "/documents"},
        {"key": "documents", "label": "已成文文书", "total": _n(db, Document.id),
         "active": _n(db, Document.id, Document.status == "已定稿"), "active_label": "已定稿",
         "foot": "各部门文书只统计条数"},
        {"key": "reports", "label": "历史报告", "total": _n(db, HistoricalReport.id),
         "active": _n(db, HistoricalReport.id, HistoricalReport.status != "待补录"), "active_label": "可检索",
         "foot": f"平台语料 {rep_shared} · 部门 {_n(db, HistoricalReport.id) - rep_shared}", "link": "/historical-reports"},
        {"key": "datasets", "label": "数据集", "total": _n(db, Dataset.id),
         "active": _n(db, Dataset.id, Dataset.row_count > 0), "active_label": "有数据", "foot": f"共 {ds_rows} 行"},
        {"key": "verify_rules", "label": "文书校验规则", "total": _n(db, VerifyRule.id),
         "active": _n(db, VerifyRule.id, VerifyRule.enabled.is_(True)), "active_label": "启用",
         "foot": f"平台共享 {_n(db, VerifyRule.id, VerifyRule.dept_id.is_(None))}", "link": "/verify"},
        {"key": "whitelist", "label": "关键词白名单", "total": _n(db, KeywordWhitelist.id),
         "active": _n(db, KeywordWhitelist.id, KeywordWhitelist.dept_id.is_(None)), "active_label": "平台共享",
         "foot": "校对时不纠正的专有词"},
    ]
    return {"items": items, "kb_statuses": list(KB_STATUSES)}


@router.post("/content/reindex", summary="重建本地检索索引（法规条文 + 历史报告）")
def reindex(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    from app.llm import embeddings
    from app.rag import retrieve
    from app.routers.historical_reports import _index_text
    t0 = time.time()
    sys_db = SessionLocal()          # 系统上下文：只重算派生的检索向量，不改任何内容字段
    try:
        art_n = art_changed = rep_n = rep_changed = 0
        for a in sys_db.query(RegulationArticle).all():
            v = embeddings.embed_local(f"{a.chapter or ''} {a.article_no} {a.content}")
            art_n += 1
            if v != (a.tf_vector or {}):
                a.tf_vector = v
                art_changed += 1
        for r in sys_db.query(HistoricalReport).all():
            v = embeddings.embed_local(_index_text(r))
            rep_n += 1
            if v != (r.tf_vector or {}):
                r.tf_vector = v
                rep_changed += 1
        sys_db.commit()
    finally:
        sys_db.close()
    retrieve.invalidate_corpus()
    res = {"articles": art_n, "articles_changed": art_changed, "reports": rep_n, "reports_changed": rep_changed,
           "seconds": round(time.time() - t0, 2)}
    audit.write_log(db, user.id, user.username, "search_reindex", "system", "retrieval", res)
    return res


# ================================================================ 算力资源

def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _host() -> dict:
    cpu = os.cpu_count() or 0
    cpu_limit = None
    q = _read("/sys/fs/cgroup/cpu.max").split()
    if len(q) == 2 and q[0] != "max":
        try:
            cpu_limit = round(int(q[0]) / int(q[1]), 1)
        except ValueError:
            pass
    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemTotal", "MemAvailable"):
            mem[k] = int(v.split()[0]) * 1024
    mem_limit = _read("/sys/fs/cgroup/memory.max")
    rss = 0
    for line in _read("/proc/self/status").splitlines():
        if line.startswith("VmRSS:"):
            rss = int(line.split()[1]) * 1024
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except (OSError, AttributeError):
        load = []
    return {"cpu": cpu, "cpu_limit": cpu_limit, "load": load,
            "mem_total": mem.get("MemTotal"), "mem_available": mem.get("MemAvailable"),
            "mem_limit": int(mem_limit) if mem_limit.isdigit() else None, "rss": rss or None,
            "disk": db_admin.disk_usage(), "started_at": slowlog.STARTED_AT.strftime("%Y-%m-%d %H:%M")}


@router.get("/compute", summary="算力资源：主机、智能体调用、并发闸门、Nexent 模型与识别服务")
def compute(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    from app import recognizer
    from app.routers import llm_resources as lr
    cfg = nx.load_settings()
    st = nx.status(cfg=cfg)
    plat = next((t for t in lr.registry(db) if t["ref"] == nx.PLATFORM), None)
    models = (plat or {}).get("models") or []
    eff = recognizer.effective()
    return {
        "host": _host(),
        "llm": lr.summarize(lr.usage_rows(db)),
        "llm_7d": lr.summarize(lr.usage_rows(db, llm_quota.day_start_utc(6))),
        "gate": GATE.snapshot(),
        "nexent": {"reachable": bool(st.get("reachable")), "authorized": bool(st.get("authorized")),
                   "agents": st.get("agent_count"), "error": st.get("error") or (plat or {}).get("error") or "",
                   "tenant_mode": nx.TENANT_MODES.get(cfg.get("tenant_mode") or "shared", ""),
                   "models": [{k: m[k] for k in ("name", "display_name", "type_label", "location", "status", "status_label", "used_by")}
                              for m in models]},
        "recognition": {"ocr": recognizer.ocr_label(eff), "asr": recognizer.asr_label(eff)},
    }


# ================================================================ 数据库管理

@router.get("/db", summary="数据库概况与性能面板")
def db_overview(user: User = Depends(require_roles("admin"))):
    tables = db_admin.table_stats()
    missing = db_admin.missing_indexes()
    return {
        "engine": "SQLite" if db_admin.IS_SQLITE else "PostgreSQL",
        "size": db_admin.db_size(), "tables": tables,
        "table_count": len(tables), "rows": sum(t["rows"] for t in tables),
        "dead": sum(t["dead"] for t in tables), "disk": db_admin.disk_usage(),
        "slow": slowlog.summary(24), "missing_indexes": missing,
        "missing_index_tables": len({m["table"] for m in missing}),
        "last_check": db_admin.last_check(), "backups": db_admin.list_backups(),
    }


def _maint(db: Session, user: User, action: str, fn, *a):
    try:
        res = fn(*a)
    except db_admin.Busy as e:
        raise HTTPException(409, str(e))
    audit.write_log(db, user.id, user.username, f"db_{action}", "system", "database",
                    {k: v for k, v in res.items() if k not in ("items", "restore")} if isinstance(res, dict) else {})
    return res


@router.post("/db/check", summary="完整性校验")
def db_check(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    sys_db = SessionLocal()
    try:
        return _maint(db, user, "check", db_admin.integrity_check, sys_db)
    finally:
        sys_db.close()


@router.post("/db/analyze", summary="ANALYZE 刷新统计信息")
def db_analyze(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    return _maint(db, user, "analyze", db_admin.analyze)


@router.post("/db/vacuum", summary="VACUUM 回收空间（在线，不锁表）")
def db_vacuum(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    return _maint(db, user, "vacuum", db_admin.vacuum)


@router.post("/db/backup", summary="在线备份（存于服务器数据卷）")
def db_backup(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    return _maint(db, user, "backup", db_admin.backup)


@router.delete("/db/backups/{name}", summary="删除一份备份")
def db_backup_delete(name: str, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    try:
        db_admin.delete_backup(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "备份不存在")
    audit.write_log(db, user.id, user.username, "db_backup_delete", "system", "database", {"name": name})
    return {"ok": True}
