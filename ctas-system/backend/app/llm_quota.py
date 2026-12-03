"""部门智能体调用配额与用量口径。

- 只数「已交给 Nexent」的调用（llm_calls.provider = nexent，且记了部门）：未接入、未指定智能体、超配额、
  排队超时这些没发出去的请求记为 skipped，不占配额。
- 日 / 月按北京时间的自然日、自然月算（llm_calls.created_at 存的是 UTC）。
- 配额为 0 表示不限；没有配额记录的部门同样不限。系统任务（无发起人）不受配额约束。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import case, func, text
from sqlalchemy.orm import Session

from app.models import LLMCall, LLMQuota

SENT = "nexent"
SKIPPED = "skipped"


def _utc_offset() -> timedelta:
    off = datetime.now() - datetime.utcnow()
    return timedelta(minutes=round(off.total_seconds() / 60))


def period_starts() -> tuple[datetime, datetime]:
    """(今日零点, 本月一日零点)，均为 UTC naive，可直接与 created_at 比较。"""
    now = datetime.now()
    off = _utc_offset()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return day - off, day.replace(day=1) - off


def day_start_utc(days_ago: int) -> datetime:
    now = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return now - timedelta(days=days_ago) - _utc_offset()


def local_date(ts: datetime) -> str:
    return (ts + _utc_offset()).strftime("%Y-%m-%d")


def usage(db: Session, dept_ids: list[int] | None = None) -> dict[int, dict[str, int]]:
    """各部门今日 / 本月已发出的调用次数：{dept_id: {"today": n, "month": n}}。"""
    day, month = period_starts()
    q = (db.query(LLMCall.dept_id,
                  func.sum(case((LLMCall.created_at >= day, 1), else_=0)),
                  func.count(LLMCall.id))
         .filter(LLMCall.provider == SENT, LLMCall.dept_id.isnot(None), LLMCall.created_at >= month))
    if dept_ids:
        q = q.filter(LLMCall.dept_id.in_(dept_ids))
    return {did: {"today": int(t or 0), "month": int(m or 0)} for did, t, m in q.group_by(LLMCall.dept_id).all()}


def exceeded(db: Session, dept_id: int | None) -> str:
    """超出配额时返回提示语，否则返回空串。"""
    if not dept_id:
        return ""
    q = db.query(LLMQuota).filter(LLMQuota.dept_id == dept_id).first()
    if not q or not (q.daily_limit or q.monthly_limit):
        return ""
    u = usage(db, [dept_id]).get(dept_id, {"today": 0, "month": 0})
    if q.daily_limit and u["today"] >= q.daily_limit:
        return f"本部门今日智能体调用已达配额（{q.daily_limit} 次），请明日再试或联系平台管理员调整配额"
    if q.monthly_limit and u["month"] >= q.monthly_limit:
        return f"本部门本月智能体调用已达配额（{q.monthly_limit} 次），请联系平台管理员调整配额"
    return ""


def check(dept_id: int | None) -> str:
    """独立会话版（场景调用路径没有请求会话）。出错时放行：配额检查不能挡住业务。"""
    if not dept_id:
        return ""
    try:
        from app.database import SessionLocal
        db = SessionLocal()
        try:
            return exceeded(db, dept_id)
        finally:
            db.close()
    except Exception:
        return ""


def record(*, user_id, dept_id, scene: str, agent: str, ok: bool, latency_ms: int, sent: bool = True,
           conversation_id=None, note: str = "", tokens: tuple[int, int] = (0, 0)) -> None:
    """写一条调用记录；尽力而为，绝不影响业务调用。"""
    try:
        from app.database import SessionLocal
        db = SessionLocal()
        try:
            db.add(LLMCall(user_id=user_id, dept_id=dept_id, scene=(scene or "")[:30],
                           provider=SENT if sent else SKIPPED, model=(agent or "")[:50], ok=bool(ok),
                           latency_ms=int(latency_ms or 0), conversation_id=conversation_id,
                           note=(note or "")[:200], prompt_tokens=int(tokens[0] or 0),
                           completion_tokens=int(tokens[1] or 0)))
            db.commit()
        finally:
            db.close()
    except Exception:
        pass


def ensure_indexes(engine) -> None:
    """旧库补索引（create_all 不给已有表加索引）。"""
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_llm_calls_dept_time ON llm_calls (dept_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_llm_calls_time ON llm_calls (created_at)"))
    except Exception:
        pass
