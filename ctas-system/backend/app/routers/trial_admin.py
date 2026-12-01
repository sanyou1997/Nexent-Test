"""审理统计面板（/api/trial-dashboard）与审理数据管理（/api/trial-data）。

只给案件审理室（办理）与委领导、平台管理员（只读）使用：模块把关见 tenancy.API_MODULES，只读见 tenancy.TRIAL_APIS；
行级隔离仍由 ORM 层统一施加，这里不做任何跨部门放行。审理文书不整表放开，只按审理事项 / 申诉逐份取。
"""
from __future__ import annotations

import io
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import audit, gongwen, tenancy
from app.database import get_db
from app.deps import get_current_user
from app.models import Appeal, AuditLog, Case, Document, Trial, TrialMaterial, User
from app.routers.appeals import _sla as appeal_sla
from app.routers.trial_materials import MATERIAL_CATEGORIES, REQUIRED_CHECKLIST, UPLOAD_DIR
from app.routers.trials import ACTION_LABEL, TRIAL_DUE_DAYS, TRIAL_STATUS, _sla

dashboard = APIRouter(prefix="/api/trial-dashboard", tags=["审理统计面板"])
router = APIRouter(prefix="/api/trial-data", tags=["审理数据管理"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
REQ_KEYS = [c["key"] for c in REQUIRED_CHECKLIST]
MAX_IMPORT_ROWS, MAX_IMPORT_BYTES = 500, 5 * 1024 * 1024


def _d(dt: datetime | None, fmt: str = "%Y-%m-%d") -> str:
    return dt.strftime(fmt) if dt else ""


def _cases(db: Session, trials: list[Trial]) -> dict[int, Case]:
    ids = {t.case_id for t in trials if t.case_id}
    return {c.id: c for c in db.query(Case).filter(Case.id.in_(ids)).all()} if ids else {}


def _subject(t: Trial, cases: dict[int, Case]) -> str:
    c = cases.get(t.case_id)
    return t.subject or (c.subject if c else "") or ""


def _problem(t: Trial, cases: dict[int, Case]) -> str:
    c = cases.get(t.case_id)
    return (t.problem_type or (c.problem_type if c else "") or "").strip() or "未填写"


def _title(t: Trial, cases: dict[int, Case]) -> str:
    s = _subject(t, cases)
    return t.title or (f"{s}涉嫌违纪案审理" if s else f"审理事项 #{t.id}")


def _ranked(counter: Counter, limit: int = 10) -> list[dict]:
    return [{"key": k, "count": v} for k, v in counter.most_common(limit)]


def _pct(a: int, b: int) -> int | None:
    return round(a * 100 / b) if b else None


def _months(n: int = 12) -> list[str]:
    now, out = datetime.utcnow(), []
    y, m = now.year, now.month
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def _by_trial(db: Session) -> dict[int, list[TrialMaterial]]:
    """{事项 id: [(类别, 识别状态)]}：只取需要的列，不加载识别全文。"""
    out: dict[int, list] = {}
    for tid, cat, st in db.query(TrialMaterial.trial_id, TrialMaterial.category, TrialMaterial.ocr_status).all():
        out.setdefault(tid, []).append((cat, st or ""))
    return out


def _missing(mats: list[tuple[str, str]]) -> list[str]:
    cats = {c for c, _ in mats}
    return [k for k in REQ_KEYS if k not in cats]


# ============================ 统计面板 ============================

@dashboard.get("")
def overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    every = db.query(Trial).all()
    ts = [t for t in every if t.archived_at is None]
    cases = _cases(db, ts)
    mats = _by_trial(db)
    now = datetime.utcnow()
    status = Counter(t.status or "待阅卷" for t in ts)
    sla = {t.id: _sla(t) for t in ts}
    missing = {t.id: _missing(mats.get(t.id, [])) for t in ts}
    open_ts = [t for t in ts if t.status in ("待阅卷", "审理中", "已报告")]

    # 审理时长与按时率：以受理为起点、定稿为终点（只统计两端都有记录的事项）
    closed = [t for t in ts if t.accepted_at and t.confirmed_at and t.confirmed_at >= t.accepted_at]
    days = [(t.confirmed_at - t.accepted_at).total_seconds() / 86400 for t in closed]
    on_time = sum(1 for d in days if d <= TRIAL_DUE_DAYS)

    months = _months()
    monthly = {m: {"month": m, "created": 0, "accepted": 0, "concluded": 0} for m in months}
    for t in ts:
        for at, key in ((t.created_at, "created"), (t.accepted_at, "accepted"), (t.confirmed_at, "concluded")):
            if at and _d(at, "%Y-%m") in monthly:
                monthly[_d(at, "%Y-%m")][key] += 1

    focus = []
    for t in open_ts:
        s, miss = sla[t.id], missing[t.id]
        score = (100 if s["overdue"] else 0) + (20 if s["needs_attention"] else 0) + (50 if miss else 0)
        if score:
            focus.append({"id": t.id, "title": _title(t, cases), "status": t.status, "overdue": s["overdue"],
                          "attention": s["needs_attention"], "missing": miss, "due_at": s["due_at"], "_s": score})
    focus.sort(key=lambda x: (-x["_s"], x["due_at"] or "9999"))
    for f in focus:
        f.pop("_s")

    live = {t.id for t in ts}
    flat = [x for tid, rows in mats.items() if tid in live for x in rows]
    appeals = db.query(Appeal).all()
    a_sla = {a.id: appeal_sla(a) for a in appeals}
    concluded = [a for a in appeals if a.conclusion]
    complete = sum(1 for t in ts if not missing[t.id])
    recent = sorted(ts, key=lambda t: t.created_at or now, reverse=True)[:6]
    return {
        "readonly": tenancy.is_viewer(db), "generated_at": _d(now + timedelta(hours=8), "%Y-%m-%d %H:%M:%S"),
        "due_days": TRIAL_DUE_DAYS,
        "kpi": {
            "total": len(ts), "pending": status["待阅卷"], "in_trial": status["审理中"], "reported": status["已报告"],
            "done": status["已定稿"], "executed": status["已执行"],
            "overdue": sum(1 for t in ts if sla[t.id]["overdue"]),
            "attention": sum(1 for t in ts if sla[t.id]["needs_attention"]),
            "returned": sum(1 for t in ts if t.returned_at), "archived": len(every) - len(ts),
            "appeals": len(appeals), "appeals_open": sum(1 for a in appeals if a.status in ("待受理", "复查中")),
        },
        "efficiency": {
            "closed": len(closed), "avg_days": round(sum(days) / len(days), 1) if days else None,
            "on_time_rate": _pct(on_time, len(days)),
            "return_rate": _pct(sum(1 for t in ts if t.returned_at), sum(1 for t in ts if t.accept_decision)),
            "interview_rate": _pct(sum(1 for t in ts if t.interview_at),
                                   sum(1 for t in ts if t.status in ("已报告", "已定稿", "已执行"))),
            "execution_closed_rate": _pct(sum(1 for t in ts if t.execution_closed), status["已执行"]),
        },
        "by_status": [{"key": s, "count": status[s]} for s in TRIAL_STATUS if status[s]],
        "by_accept": _ranked(Counter(t.accept_decision or "待受理" for t in ts)),
        "by_problem": _ranked(Counter(_problem(t, cases) for t in ts)),
        "by_transfer": _ranked(Counter((t.transfer_from or "").strip() or "未填写" for t in ts)),
        "by_rank": _ranked(Counter((t.rank or "").strip() or "未填写" for t in ts)),
        "monthly": list(monthly.values()),
        "materials": {
            "total": len(flat), "ocr_done": sum(1 for _, s in flat if s == "已识别"),
            "complete": complete, "complete_rate": _pct(complete, len(ts)),
            "required_total": len(REQ_KEYS),
            "missing_by_category": [{"key": k, "count": n} for k in REQ_KEYS
                                    if (n := sum(1 for t in open_ts if k in missing[t.id]))],
        },
        "appeals": {
            "total": len(appeals), "by_status": _ranked(Counter(a.status for a in appeals)),
            "overdue": sum(1 for a in appeals if a_sla[a.id]["overdue"]),
            "by_conclusion": _ranked(Counter(a.conclusion for a in concluded)),
            "correction_rate": _pct(sum(1 for a in concluded if a.conclusion in ("变更", "撤销")), len(concluded)),
        },
        "focus": focus[:10], "focus_total": len(focus),
        "recent": [{"id": t.id, "title": _title(t, cases), "status": t.status, "subject": _subject(t, cases),
                    "created_at": _d(t.created_at)} for t in recent],
    }


# ============================ 数据管理：概览 ============================

ISSUES = {
    "subject": "缺被审查调查人", "unit": "缺单位职务", "problem_type": "缺问题性质", "accepted": "已进入审理但未记受理",
    "materials": "必备送审材料不齐", "no_material": "没有登记任何材料",
}


def _issues_of(t: Trial, cases: dict[int, Case], mats: list) -> list[str]:
    out = []
    if not _subject(t, cases):
        out.append("subject")
    c = cases.get(t.case_id)
    if not (t.unit or (c.unit if c else "")):
        out.append("unit")
    if _problem(t, cases) == "未填写":
        out.append("problem_type")
    if t.status in ("审理中", "已报告", "已定稿", "已执行") and not t.accept_decision:
        out.append("accepted")
    if not mats:
        out.append("no_material")
    elif _missing(mats):
        out.append("materials")
    return out


def _linked_docs(db: Session) -> list[dict]:
    """审理事项与申诉上挂的文书：[{doc_id, kind, trial_id, owner_title, appeal_id}]。"""
    out, trials = [], db.query(Trial).all()
    cases = _cases(db, trials)
    titles = {t.id: _title(t, cases) for t in trials}
    for t in trials:
        for did, kind in ((t.report_doc_id, "审理报告"), (t.decision_doc_id, "处分决定书")):
            if did:
                out.append({"doc_id": did, "kind": kind, "trial_id": t.id, "appeal_id": None, "owner": titles[t.id]})
    # 执行情况报告与历次审理报告不在事项字段里，从流程轨迹取文书号
    have = {o["doc_id"] for o in out}
    q = db.query(AuditLog).filter(AuditLog.resource_type == "trial",
                                  AuditLog.action.in_(["trial_execution_report", "trial_report"]))
    if tenancy.is_viewer(db):
        q = (q.filter(AuditLog.dept_id.in_(tenancy.current_scope(db).trial_depts))
             .execution_options(**tenancy.BYPASS))
    for lg in q.all():
        did = (lg.detail or {}).get("doc_id") if isinstance(lg.detail, dict) else None
        if isinstance(did, int) and did not in have and str(lg.resource_id).isdigit() and int(lg.resource_id) in titles:
            have.add(did)
            kind = "执行情况报告" if lg.action == "trial_execution_report" else "审理报告（历次稿）"
            out.append({"doc_id": did, "kind": kind, "trial_id": int(lg.resource_id), "appeal_id": None,
                        "owner": titles[int(lg.resource_id)]})
    for a in db.query(Appeal).filter(Appeal.decision_doc_id.isnot(None)).all():
        out.append({"doc_id": a.decision_doc_id, "kind": "申诉复查决定书", "trial_id": a.trial_id, "appeal_id": a.id,
                    "owner": f"{a.code} · {a.appellant or ''}申诉"})
    return out


def _docs_by_id(db: Session, ids: set[int]) -> dict[int, Document]:
    """按文书号取文书（号来自已授权的审理事项）。只认审理数据归属部门的文书，防止借文书号读到别的部门。"""
    if not ids:
        return {}
    q = db.query(Document).filter(Document.id.in_(ids))
    if tenancy.is_viewer(db):
        q = q.filter(Document.dept_id.in_(tenancy.current_scope(db).trial_depts)).execution_options(**tenancy.BYPASS)
    return {d.id: d for d in q.all()}


@router.get("/overview")
def data_overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ts = db.query(Trial).all()
    live = [t for t in ts if t.archived_at is None]
    cases, mats = _cases(db, live), _by_trial(db)
    issues = Counter(k for t in live for k in _issues_of(t, cases, mats.get(t.id, [])))
    flat = [x for rows in mats.values() for x in rows]
    links = _linked_docs(db)
    return {
        "readonly": tenancy.is_viewer(db),
        "counts": {"trials": len(live), "archived": len(ts) - len(live), "materials": len(flat),
                   "materials_ocr": sum(1 for _, s in flat if s == "已识别"),
                   "documents": len(_docs_by_id(db, {x["doc_id"] for x in links})),
                   "appeals": db.query(func.count(Appeal.id)).scalar() or 0},
        "issues": [{"key": k, "label": label, "count": issues[k]} for k, label in ISSUES.items() if issues[k]],
        "statuses": TRIAL_STATUS, "categories": MATERIAL_CATEGORIES,
        "problem_types": sorted({_problem(t, cases) for t in live}),
    }


# ============================ 数据管理：审理事项 ============================

def _filter_trials(db: Session, q: str, status: str, problem: str, issue: str, archived: str) -> list[Trial]:
    query = db.query(Trial)
    if archived == "1":
        query = query.filter(Trial.archived_at.isnot(None))
    elif archived != "all":
        query = query.filter(Trial.archived_at.is_(None))
    if status:
        query = query.filter(Trial.status == status)
    rows = query.order_by(Trial.id.desc()).all()
    cases = _cases(db, rows)
    if q:
        k = q.strip().lower()
        rows = [t for t in rows if any(k in (x or "").lower() for x in (
            _title(t, cases), _subject(t, cases), t.unit, t.transfer_from, t.decision_no,
            cases[t.case_id].code if t.case_id in cases else ""))]
    if problem:
        rows = [t for t in rows if _problem(t, cases) == problem]
    if issue:
        mats = _by_trial(db)
        rows = [t for t in rows if issue in _issues_of(t, cases, mats.get(t.id, []))]
    return rows


def _row(t: Trial, cases: dict, mats: list, users: dict[int, str]) -> dict:
    s, c = _sla(t), cases.get(t.case_id)
    issues = _issues_of(t, cases, mats)
    opened = t.opened_at or (c.opened_at if c else None)
    return {
        "id": t.id, "title": _title(t, cases), "subject": _subject(t, cases), "unit": t.unit or (c.unit if c else "") or "",
        "rank": t.rank or "", "political_status": t.political_status or "",
        "problem_type": "" if _problem(t, cases) == "未填写" else _problem(t, cases),
        "source": t.source or (c.source if c else "") or "", "case_code": c.code if c else "",
        "case_status": t.case_status or (c.status if c else "") or "", "opened_at": _d(opened),
        "involved_amount": t.involved_amount or "", "transfer_from": t.transfer_from or "", "brief": t.brief or "",
        "status": t.status, "accept_decision": t.accept_decision or "", "accepted_at": _d(t.accepted_at),
        "confirmed_at": _d(t.confirmed_at), "due_at": s["due_at"], "overdue": s["overdue"], "attention": s["needs_attention"],
        "materials": len(mats), "missing": _missing(mats), "issues": [ISSUES[k] for k in issues],
        "has_report": bool(t.report_doc_id), "has_decision": bool(t.decision_doc_id), "decision_no": t.decision_no or "",
        "executed_at": _d(t.executed_at), "created_by": users.get(t.created_by or 0, ""), "created_at": _d(t.created_at),
        "archived_at": _d(t.archived_at, "%Y-%m-%d %H:%M"),
    }


def _rows(db: Session, ts: list[Trial]) -> list[dict]:
    cases, mats = _cases(db, ts), _by_trial(db)
    ids = {t.created_by for t in ts if t.created_by}
    users = {u.id: u.real_name or u.username for u in db.query(User).filter(User.id.in_(ids)).all()} if ids else {}
    return [_row(t, cases, mats.get(t.id, []), users) for t in ts]


@router.get("/trials")
def list_data(q: str = "", status: str = "", problem: str = "", issue: str = "", archived: str = "0",
              page: int = 1, per_page: int = 20, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ts = _filter_trials(db, q, status, problem, issue, archived)
    page, per_page = max(1, page), max(1, min(200, per_page))
    return {"items": _rows(db, ts[(page - 1) * per_page: page * per_page]), "total": len(ts), "page": page, "per_page": per_page}


# (字段, 列名, 列宽, 可导入)
COLUMNS = [
    ("title", "事项名称", 34, True), ("subject", "被审查调查人", 14, True), ("unit", "单位职务", 26, True),
    ("rank", "职级", 12, True), ("political_status", "政治面貌", 12, True), ("problem_type", "问题性质", 16, True),
    ("source", "线索来源", 12, True), ("case_status", "立案状态", 12, True), ("opened_at", "立案时间", 13, True),
    ("involved_amount", "涉案金额", 14, True), ("transfer_from", "移送部门", 22, True), ("brief", "简要案情", 46, True),
    ("status", "审理状态", 12, False), ("accept_decision", "受理决定", 10, False), ("accepted_at", "受理时间", 13, False),
    ("due_at", "审理期限", 13, False), ("confirmed_at", "定稿时间", 13, False), ("decision_no", "处分决定文号", 18, False),
    ("executed_at", "宣布执行", 13, False), ("materials", "材料份数", 10, False), ("missing", "缺必备材料", 34, False),
    ("created_by", "建档人", 16, False), ("created_at", "建档时间", 13, False), ("archived_at", "归档时间", 17, False),
]
EDITABLE = [k for k, _, _, imp in COLUMNS if imp]
LIMITS = {"title": 200, "subject": 80, "unit": 120, "rank": 40, "political_status": 20, "problem_type": 40, "source": 20,
          "case_status": 20, "involved_amount": 40, "transfer_from": 120, "brief": 5000}


def _sheet(title: str, headers: list[tuple[str, int]], rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for i, (name, width) in enumerate(headers, 1):
        c = ws.cell(row=1, column=i, value=name)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1D4ED8")
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[c.column_letter].width = width
    for r, row in enumerate(rows, 2):
        for i, v in enumerate(row, 1):
            c = ws.cell(row=r, column=i, value=v)
            if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
                c.data_type = "s"       # 文本内容按文本写入，不被当作公式
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _download(data: bytes, name: str) -> Response:
    return Response(content=data, media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/trials/export")
def export_trials(q: str = "", status: str = "", problem: str = "", issue: str = "", archived: str = "0",
                  db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = _rows(db, _filter_trials(db, q, status, problem, issue, archived))
    body = [["、".join(r[k]) if isinstance(r[k], list) else r[k] for k, *_ in COLUMNS] for r in rows]
    audit.write_log(db, user.id, user.username, action="trial_data_export", resource_type="trial_data",
                    detail={"rows": len(rows), "archived": archived})
    return _download(_sheet("审理事项", [(n, w) for _, n, w, _ in COLUMNS], body),
                     f"审理事项导出_{datetime.now().strftime('%Y%m%d')}.xlsx")


@router.get("/trials/template")
def import_template(user: User = Depends(get_current_user)):
    cols = [(n, w) for _, n, w, imp in COLUMNS if imp]
    demo = ["（示例，导入前请删除本行）张某涉嫌违纪案审理", "张某", "某局副局长", "县处级副职", "中共党员", "违反廉洁纪律",
            "巡视移交", "已立案", "2026-10-08", "12.5万元", "第一监督检查室", "简要案情……"]
    return _download(_sheet("审理事项", cols, [demo]), "审理事项导入模板.xlsx")


def _parse_date(v) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v
    s = str(v).strip().replace("/", "-").replace(".", "-").replace("年", "-").replace("月", "-").replace("日", "")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(f"日期格式应为 2026-10-08：{v}")


@router.post("/trials/import")
def import_trials(file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """按模板批量建档。逐行校验：有问题的行跳过并说明原因，其余照常导入；同名同人的已有事项不重复建。"""
    data = file.file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "文件超过 5MB")
    try:
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
    except Exception:
        raise HTTPException(400, "无法读取，请使用模板（.xlsx）")
    if not rows:
        raise HTTPException(400, "文件为空")
    by_name = {n: k for k, n, _, imp in COLUMNS if imp}
    heads = [by_name.get(str(h or "").strip()) for h in rows[0]]
    if "subject" not in heads and "title" not in heads:
        raise HTTPException(400, "表头不符：至少要有「事项名称」或「被审查调查人」列，请下载模板")
    if len(rows) - 1 > MAX_IMPORT_ROWS:
        raise HTTPException(400, f"一次最多导入 {MAX_IMPORT_ROWS} 行")
    have = {(t.title or "", t.subject or "") for t in db.query(Trial).all()}
    created, skipped = [], []
    for n, raw in enumerate(rows[1:], 2):
        if not any(v not in (None, "") for v in raw):
            continue
        v = {k: raw[i] for i, k in enumerate(heads) if k and i < len(raw)}
        try:
            opened = _parse_date(v.pop("opened_at", None))
            vals = {k: str(x if x is not None else "").strip() for k, x in v.items()}
            if vals.get("title", "").startswith("（示例"):
                raise ValueError("示例行，已忽略")
            too = [dict((k, n2) for k, n2, *_ in COLUMNS)[k] for k, x in vals.items() if len(x) > LIMITS.get(k, 200)]
            if too:
                raise ValueError(f"内容过长：{'、'.join(too)}")
            subj = vals.get("subject", "")
            vals["title"] = vals.get("title") or (f"{subj}涉嫌违纪案审理" if subj else "")
            if not vals["title"]:
                raise ValueError("事项名称和被审查调查人都为空")
            if (vals["title"], subj) in have:
                raise ValueError("已有同名同人的审理事项")
        except ValueError as e:
            skipped.append({"row": n, "reason": str(e)})
            continue
        t = Trial(**vals, opened_at=opened, created_by=user.id, status="待阅卷")
        db.add(t)
        db.flush()
        have.add((vals["title"], subj))
        created.append(t.id)
    db.commit()
    for tid in created:
        audit.write_log(db, user.id, user.username, action="trial_create", resource_type="trial", resource_id=tid,
                        detail={"import": (file.filename or "")[:80]})
    audit.write_log(db, user.id, user.username, action="trial_data_import", resource_type="trial_data",
                    detail={"file": (file.filename or "")[:80], "created": len(created), "skipped": len(skipped)})
    return {"created": len(created), "skipped": skipped[:50], "skipped_total": len(skipped)}


class TrialEdit(BaseModel):
    title: str | None = None
    subject: str | None = None
    unit: str | None = None
    rank: str | None = None
    political_status: str | None = None
    problem_type: str | None = None
    source: str | None = None
    case_status: str | None = None
    opened_at: str | None = None
    involved_amount: str | None = None
    transfer_from: str | None = None
    brief: str | None = None


def _get(db: Session, tid: int) -> Trial:
    t = db.get(Trial, tid)
    if not t:
        raise HTTPException(404, "审理事项不存在")
    return t


@router.put("/trials/{tid}")
def edit_trial(tid: int, data: TrialEdit, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """修改建档信息（不改流程状态、结论与文书）。已定稿、已执行的事项只能补空项，不能改已有内容。"""
    t = _get(db, tid)
    locked = t.status in ("已定稿", "已执行")
    changes = {}
    for k, v in data.model_dump(exclude_unset=True).items():
        if k == "opened_at":
            try:
                new = _parse_date(v)
            except ValueError as e:
                raise HTTPException(400, str(e))
            same = _d(t.opened_at) == _d(new)
        else:
            new = (v or "").strip()
            if len(new) > LIMITS[k]:
                raise HTTPException(400, f"内容过长：{k}")
            same = (getattr(t, k) or "") == new
        if same:
            continue
        if locked and getattr(t, k):
            label = next(n for f, n, *_ in COLUMNS if f == k)
            raise HTTPException(400, f"该事项{t.status}，「{label}」已有内容，不能修改（只能补充空项）")
        changes[k] = {"from": _d(getattr(t, k)) if k == "opened_at" else (getattr(t, k) or "")[:100],
                      "to": _d(new) if k == "opened_at" else new[:100]}
        setattr(t, k, new)
    if "title" in changes and not t.title:
        raise HTTPException(400, "事项名称不能为空")
    db.commit()
    if changes:
        audit.write_log(db, user.id, user.username, action="trial_edit", resource_type="trial", resource_id=tid, detail=changes)
    return _rows(db, [t])[0]


class ArchiveIn(BaseModel):
    archived: bool
    reason: str = ""


@router.post("/trials/{tid}/archive")
def archive_trial(tid: int, data: ArchiveIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """归档 / 恢复。归档后不在台账与统计里出现，材料、文书、轨迹都保留，可随时恢复；平台不提供审理事项的彻底删除。"""
    t = _get(db, tid)
    if data.archived and t.status in ("审理中", "已报告") and not data.reason.strip():
        raise HTTPException(400, "该事项尚未办结，归档请填写原因")
    t.archived_at = datetime.utcnow() if data.archived else None
    db.commit()
    audit.write_log(db, user.id, user.username, action="trial_archive" if data.archived else "trial_unarchive",
                    resource_type="trial", resource_id=tid, detail={"reason": data.reason.strip()[:200]})
    return _rows(db, [t])[0]


# ============================ 数据管理：送审材料 ============================

@router.get("/materials")
def list_materials(q: str = "", category: str = "", ocr: str = "", trial_id: int = 0, page: int = 1, per_page: int = 20,
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = db.query(TrialMaterial)
    if trial_id:
        query = query.filter(TrialMaterial.trial_id == trial_id)
    if category:
        query = query.filter(TrialMaterial.category == category)
    if ocr == "done":
        query = query.filter(TrialMaterial.ocr_status == "已识别")
    elif ocr == "failed":
        query = query.filter(TrialMaterial.ocr_status == "识别失败")
    elif ocr == "none":
        query = query.filter(or_(TrialMaterial.ocr_status.is_(None), TrialMaterial.ocr_status == ""))
    if q:
        k = f"%{q.strip()}%"
        query = query.filter(or_(TrialMaterial.name.like(k), TrialMaterial.file_name.like(k),
                                 TrialMaterial.source.like(k), TrialMaterial.ocr_text.like(k)))
    total = query.count()
    page, per_page = max(1, page), max(1, min(200, per_page))
    rows = query.order_by(TrialMaterial.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    ids = {m.trial_id for m in rows}
    trials = db.query(Trial).filter(Trial.id.in_(ids)).all() if ids else []
    cases = _cases(db, trials)
    titles = {t.id: _title(t, cases) for t in trials}
    return {"items": [{
        "id": m.id, "trial_id": m.trial_id, "trial_title": titles.get(m.trial_id, ""), "name": m.name or "",
        "category": m.category or "", "seq": m.seq or "", "pages": m.pages or 0, "formed_at": m.formed_at or "",
        "source": m.source or "", "is_original": m.is_original or "", "sign_note": m.sign_note or "",
        "required": bool(m.required), "file_name": m.file_name or "", "has_file": bool(_material_path(m)),
        "ocr_status": m.ocr_status or "", "ocr_chars": len(m.ocr_text or ""), "created_at": _d(m.created_at),
    } for m in rows], "total": total, "page": page, "per_page": per_page}


def _material_path(m: TrialMaterial) -> Path | None:
    """原件路径：只认材料目录里的文件（库里存的是绝对路径，换机部署后按文件名在当前目录找）。"""
    if not m.file_path:
        return None
    p = UPLOAD_DIR / Path(m.file_path.replace("\\", "/")).name
    return p if p.is_file() else None


def _material(db: Session, mid: int) -> TrialMaterial:
    m = db.get(TrialMaterial, mid)
    if not m:
        raise HTTPException(404, "材料不存在")
    return m


@router.get("/materials/{mid}/text")
def material_text(mid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    m = _material(db, mid)
    return {"id": m.id, "name": m.name or "", "text": m.ocr_text or "", "ocr_status": m.ocr_status or "", "note": m.note or ""}


@router.get("/materials/{mid}/file")
def material_file(mid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    m = _material(db, mid)
    p = _material_path(m)
    if not p:
        raise HTTPException(404, "原件文件不存在")
    audit.write_log(db, user.id, user.username, action="trial_material_download", resource_type="trial_material",
                    resource_id=mid, detail={"file": m.file_name})
    return FileResponse(p, filename=m.file_name or p.name)


# ============================ 数据管理：审理文书 ============================

@router.get("/documents")
def list_documents(q: str = "", kind: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    links = _linked_docs(db)
    docs = _docs_by_id(db, {x["doc_id"] for x in links})
    out = []
    for x in links:
        d = docs.get(x["doc_id"])
        if d is None or (kind and x["kind"] != kind):
            continue
        if q and q.strip().lower() not in f"{d.title} {x['owner']}".lower():
            continue
        out.append({**x, "title": d.title, "status": d.status, "chars": len(d.content or ""), "created_at": _d(d.created_at)})
    out.sort(key=lambda r: -r["doc_id"])
    return {"items": out, "total": len(out), "kinds": sorted({x["kind"] for x in links})}


def _document(db: Session, did: int) -> Document:
    if did not in {x["doc_id"] for x in _linked_docs(db)}:
        raise HTTPException(404, "审理文书不存在")
    d = _docs_by_id(db, {did}).get(did)
    if d is None:
        raise HTTPException(404, "审理文书不存在")
    return d


@router.get("/documents/{did}")
def document_view(did: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d = _document(db, did)
    return {"id": d.id, "title": d.title, "status": d.status, "content": d.content or "", "created_at": _d(d.created_at)}


@router.get("/documents/{did}/docx")
def document_docx(did: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d = _document(db, did)
    payload = gongwen.to_docx(d.content or "")
    audit.write_log(db, user.id, user.username, action="trial_document_export", resource_type="trial_data",
                    resource_id=did, detail={"title": d.title[:80]})
    return Response(content=payload, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(d.title[:60])}.docx"})


# ============================ 数据管理：操作记录 ============================

LOG_TYPES = ("trial", "trial_material", "appeal", "trial_data")
LOG_LABEL = {
    **ACTION_LABEL, "trial_edit": "修改建档信息", "trial_archive": "归档", "trial_unarchive": "恢复归档",
    "trial_data_export": "导出审理事项", "trial_data_import": "批量导入", "trial_execution_report": "生成执行情况报告",
    "trial_document_export": "导出审理文书", "trial_material_create": "登记材料", "trial_material_delete": "删除材料",
    "trial_material_ocr": "材料识别", "trial_material_download": "下载材料原件", "appeal_create": "登记申诉",
    "appeal_accept": "申诉受理", "appeal_assign": "指定复查承办人", "appeal_conclude": "作出复查结论",
    "nexent_chat": "AI 协审对话", "nexent_save_doc": "AI 稿存为文书", "appeal_serve": "送达复查决定", "appeal_correct": "纠错执行", "appeal_reappeal": "再申诉", "appeal_finalize": "复查终结",
}


@router.get("/logs")
def list_logs(q: str = "", page: int = 1, per_page: int = 20, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    """审理数据操作记录（本部门；查看账号看案件审理室的记录）。"""
    query = db.query(AuditLog).filter(AuditLog.resource_type.in_(LOG_TYPES))
    if tenancy.is_viewer(db):
        query = (query.filter(AuditLog.dept_id.in_(tenancy.current_scope(db).trial_depts))
                 .execution_options(**tenancy.BYPASS))
    if q:
        k = f"%{q.strip()}%"
        acts = [a for a, label in LOG_LABEL.items() if q.strip() in label]
        query = query.filter(or_(AuditLog.username.like(k), AuditLog.action.in_(acts), AuditLog.resource_id == q.strip()))
    total = query.count()
    page, per_page = max(1, page), max(1, min(100, per_page))
    rows = query.order_by(AuditLog.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    return {"items": [{"id": r.id, "at": _d((r.created_at or datetime.utcnow()) + timedelta(hours=8), "%Y-%m-%d %H:%M:%S"),
                       "username": r.username, "action": LOG_LABEL.get(r.action, r.action),
                       "resource": {"trial": "审理事项", "trial_material": "送审材料", "appeal": "申诉",
                                    "trial_data": "数据管理"}.get(r.resource_type, r.resource_type),
                       "resource_id": r.resource_id, "detail": r.detail if isinstance(r.detail, dict) else {}} for r in rows],
            "total": total, "page": page, "per_page": per_page}
