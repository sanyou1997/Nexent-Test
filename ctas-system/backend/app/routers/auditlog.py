"""审计日志（仅平台管理员）：全平台一条哈希链，按部门筛选查看。

部门内的流程轨迹（如审理事项时间轴）只读本部门记录；这里是安全审计用途，平台管理员看全量。
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import audit
from app.database import get_db
from app.deps import require_roles
from app.models import Department, User

router = APIRouter(prefix="/api/audit", tags=["审计"])


@router.get("")
def list_logs(page: int = 1, per_page: int = 20, dept_id: int | None = None, db: Session = Depends(get_db),
              user: User = Depends(require_roles("admin"))):
    q = db.query(audit.AuditLog).execution_options(tenancy_bypass=True)
    if dept_id:
        q = q.filter(audit.AuditLog.dept_id == dept_id)
    total = q.count()
    page = max(1, page)
    per_page = min(max(1, per_page), 200)
    logs = q.order_by(audit.AuditLog.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    names = {d.id: d.name for d in db.query(Department).all()}
    items = [{
        "id": lg.id, "username": lg.username, "action": lg.action,
        "resource_type": lg.resource_type, "resource_id": lg.resource_id,
        "detail": lg.detail, "dept_name": names.get(lg.dept_id, "") if lg.dept_id else "系统",
        "created_at": lg.created_at.strftime("%Y-%m-%d %H:%M:%S") if lg.created_at else "",
        "hash": lg.hash[:16],
    } for lg in logs]
    return {"items": items, "total": total}


@router.get("/verify")
def verify(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    return audit.verify_chain(db)
