"""数据碰撞命中清单（「数据碰撞」工具的结果数据）：清单 + 误报 / 属实反馈。

命中由各部门在「数据碰撞」里用本部门上传的数据集运行自建模型产生（routers/supervise.py），只归本部门；
误报反馈只影响本部门模型的再次运行。原「督办预警中枢」的督办下发、分办、超期升级等业务办理功能已下线。
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import audit
from app import feedback as fb
from app.database import get_db
from app.deps import get_current_user
from app.models import Alert, SuperviseModel, User

router = APIRouter(prefix="/api/alerts", tags=["数据碰撞命中"])

SOURCE = "数据碰撞"


def _alert_out(a: Alert, db: Session, fb_rec: dict | None = None) -> dict:
    ack_user = ""
    if a.acked_by:
        u = db.get(User, a.acked_by)
        ack_user = (u.real_name or u.username) if u else ""
    return {
        "id": a.id, "level": a.level, "source": a.source, "title": a.title,
        "detail": a.detail, "ref_type": a.ref_type, "ref_id": a.ref_id,
        "status": a.status, "acked_by": ack_user,
        "last_seen": a.last_seen.strftime("%Y-%m-%d %H:%M") if a.last_seen else "",
        "created_at": a.created_at.strftime("%Y-%m-%d %H:%M") if a.created_at else "",
        "model_key": fb.model_key_of(a.fingerprint),
        "verdict": (fb_rec or {}).get("verdict", ""),
        "feedback_reason": (fb_rec or {}).get("reason", ""),
        "feedback_by": (fb_rec or {}).get("by", ""),
    }


@router.get("")
def list_alerts(level: str = "", status: str = "", q: str = "", model_key: str = "",
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """本部门的碰撞命中（只含「数据碰撞」来源；旧版业务预警不再展示）。"""
    qry = db.query(Alert).filter(Alert.source == SOURCE)
    if level:
        qry = qry.filter(Alert.level == level)
    if status:
        qry = qry.filter(Alert.status == status)
    if model_key:
        qry = qry.filter(Alert.fingerprint.like(f"user:{model_key}:%"))
    if q:
        like = f"%{q}%"
        qry = qry.filter((Alert.title.like(like)) | (Alert.detail.like(like)))
    rows = qry.order_by(Alert.level != "高", Alert.last_seen.desc()).limit(2000).all()
    vmap = fb.verdict_map(db, [a.fingerprint for a in rows])   # 批量取反馈，避免 N+1
    return [_alert_out(a, db, vmap.get(a.fingerprint)) for a in rows]


class AlertFeedbackIn(BaseModel):
    verdict: str            # 误报 / 属实
    reason: str = ""        # 误报必填（调优依据）；属实可留空


@router.get("/feedback/stats")
def feedback_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """误报反馈统计：总体 + 分模型误报率（模型调优的直接依据）。"""
    models = [{"key": m.key, "name": m.name, "kind": m.kind}
              for m in db.query(SuperviseModel).filter(SuperviseModel.builtin.is_(False)).all()]
    return fb.model_stats(db, models)


@router.get("/feedback")
def feedback_list(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """反馈记录清单（误报分析页展示 / 撤销）。"""
    return fb.feedback_rows(db)


def _own_hit(db: Session, aid: int) -> Alert:
    a = db.get(Alert, aid)
    if not a or a.source != SOURCE:
        raise HTTPException(404, "命中记录不存在")
    return a


@router.post("/{aid}/feedback")
def alert_feedback(aid: int, body: AlertFeedbackIn, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    """人工判定：误报（必填理由）/ 属实。误报 → 该模型再次运行不再产出该对象。"""
    a = _own_hit(db, aid)
    try:
        res = fb.record(db, a, body.verdict, body.reason, user)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit.write_log(db, user_id=user.id, username=user.username,
                    action="alert_feedback", resource_type="alert", resource_id=str(aid),
                    detail={"verdict": res["verdict"], "model_key": fb.model_key_of(a.fingerprint)})
    return _alert_out(a, db, {"verdict": res["verdict"], "reason": res["reason"],
                              "by": user.real_name or user.username})


@router.delete("/{aid}/feedback")
def alert_feedback_revoke(aid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """撤销反馈：退回「待处理」，恢复该对象再次被模型产出的资格。"""
    a = _own_hit(db, aid)
    if not fb.revoke(db, a):
        raise HTTPException(404, "该命中暂无反馈记录")
    audit.write_log(db, user_id=user.id, username=user.username,
                    action="alert_feedback_revoke", resource_type="alert", resource_id=str(aid),
                    detail={"model_key": fb.model_key_of(a.fingerprint)})
    return _alert_out(a, db, {"verdict": "", "reason": "", "by": ""})
