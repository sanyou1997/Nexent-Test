"""工作台：本部门的审理待办 + 各工具里本部门的数据与最近结果（一次请求返回）。

所有查询都经 ORM 层部门隔离：只统计 / 列出本部门上传的数据及其过程、结果数据。
平台共享内容（法规库、平台模板与报告语料）不计入本部门数据。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import tenancy
from app.database import get_db
from app.deps import get_current_user
from app.models import (
    Alert, Appeal, BankStatement, Case, ConductCase, Dataset, Document, HistoricalReport, Inspection, Petition, Transcript,
    Trial, User,
)

router = APIRouter(prefix="/api/workbench", tags=["workbench"])
SOON = timedelta(days=7)


def _fmt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else ""


def _due(dt: datetime | None, now: datetime) -> dict:
    if not dt:
        return {"due_at": "", "overdue": False, "soon": False}
    return {"due_at": dt.strftime("%Y-%m-%d"), "overdue": dt < now, "soon": now <= dt <= now + SOON}


def _section(key, title, route, items, total) -> dict:
    items.sort(key=lambda i: (not i["overdue"], not i["soon"], i.get("due_at") or "9999"))
    return {"key": key, "title": title, "route": route, "total": total,
            "overdue": sum(1 for i in items if i["overdue"]), "soon": sum(1 for i in items if i["soon"]),
            "items": items[:6]}


def _trials(db, now):
    from app.routers.trials import _sla
    items, total = [], 0
    for t in db.query(Trial).filter(~Trial.status.in_(["不予受理"]), Trial.archived_at.is_(None)).all():
        if t.status == "已执行" and getattr(t, "execution_closed", 0):
            continue
        total += 1
        s = _sla(t)
        reason = "待受理" if not t.accept_decision else ("待报结" if t.status == "已执行" else t.status)
        items.append({"id": t.id, "title": t.title or f"{t.subject or ''}审理事项", "sub": t.subject or "",
                      "tag": reason, "link": f"/trials?open={t.id}",
                      "due_at": s.get("due_at", ""), "overdue": bool(s.get("overdue")),
                      "soon": bool(s.get("needs_attention")) and not s.get("overdue")})
    return _section("trials", "审理待办", "/trials", items, total)


def _appeals(db, now):
    items = []
    rows = db.query(Appeal).filter(Appeal.status.in_(["待受理", "复查中"])).all()
    for a in rows:
        due = (a.accepted_at + timedelta(days=90)) if a.accepted_at else None
        items.append({"id": a.id, "title": f"{a.code} · {a.appellant or ''}申诉", "sub": a.appellant_unit or "",
                      "tag": a.status, "link": "/trials?view=appeal", **_due(due, now)})
    return _section("appeals", "申诉复查", "/trials?view=appeal", items, len(rows))


# 工具 → (模块键, 名称, 路由, 模型, 标题字段, 状态字段, 额外过滤)
TOOLS = [
    ("transcripts", "录音转写", "/transcripts", Transcript, "filename", "status", None),
    ("documents", "文书起草", "/documents", Document, "title", "status", None),
    ("bank", "资金流水分析", "/bank", BankStatement, "filename", None, None),
    ("supervise", "碰撞数据集", "/supervise", Dataset, "name", None, None),
    ("supervise", "碰撞命中", "/supervise", Alert, "title", "status", lambda q: q.filter(Alert.source == "数据碰撞")),
    ("historical-reports", "历史报告（本部门）", "/historical-reports", HistoricalReport, "title", "status",
     lambda q: q.filter(HistoricalReport.dept_id.isnot(None))),
    ("petition", "信访件", "/petition/library", Petition, "content", "status", None),
    ("case-ledger", "问题线索与案件", "/case-ledger", Case, "title", "status", None),
    ("conduct", "四风问题", "/conduct/ledger", ConductCase, "title", "status", None),
    ("inspection", "巡察项目", "/inspection/ledger", Inspection, "target", "status", None),
]


def _tools(db, scope) -> list[dict]:
    out = []
    for key, label, route, cls, title_attr, status_attr, extra in TOOLS:
        if scope is not None and not scope.has_module(key):
            continue
        q = db.query(cls)
        if extra:
            q = extra(q)
        total = q.with_entities(func.count(cls.id)).scalar() or 0
        latest = q.order_by(cls.id.desc()).limit(3).all()
        out.append({
            "key": f"{key}:{cls.__tablename__}", "module": key, "label": label, "route": route, "total": total,
            "recent": [{"id": r.id, "title": (getattr(r, title_attr, "") or "")[:40] or f"#{r.id}",
                        "status": (getattr(r, status_attr, "") or "") if status_attr else "",
                        "at": _fmt(getattr(r, "created_at", None))} for r in latest],
        })
    return out


@router.get("")
def workbench(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    now = datetime.utcnow()
    scope = tenancy.current_scope(db)
    sections = []
    if scope is None or scope.has_module("trials"):
        for build in (_trials, _appeals):
            try:
                sections.append(build(db, now))
            except Exception as e:  # 单个分区出错不拖垮整个工作台
                sections.append({"key": build.__name__.strip("_"), "title": build.__name__, "route": "/",
                                 "total": 0, "overdue": 0, "soon": 0, "items": [], "error": type(e).__name__})
    return {
        "role": user.role, "dept_name": scope.label if scope else "",
        "isolation": "平台管理：平台共享内容与系统管理部门的数据；审理数据只读" if (scope and scope.admin)
        else "审理数据只读：可查看案件审理室的审理事项、材料与文书" if (scope and scope.trial_depts)
        else "本部门数据：只统计本部门上传的数据及其过程、结果",
        "trial_readonly": bool(scope and scope.trial_depts),
        "sections": sections, "tools": _tools(db, scope),
        "totals": {"pending": sum(s["total"] for s in sections),
                   "overdue": sum(s["overdue"] for s in sections),
                   "soon": sum(s["soon"] for s in sections)},
    }
