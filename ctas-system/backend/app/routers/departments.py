"""部门与权限（仅平台管理员）：部门维护、功能模块开通、部门级 MCP 令牌。

v3 起部门之间数据完全隔离：每个部门只看得到本部门上传的数据及其过程、结果数据；没有跨部门数据范围，
也没有移交授权。管理员只看到各部门的数据量统计，看不到数据内容。规则说明见 app/tenancy.py。
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, tenancy
from app.database import get_db
from app.deps import ROLE_NAMES, get_current_user, require_roles
from app.models import (
    Alert, Archive, BankStatement, Dataset, Department, Document, HistoricalReport, Transcript, Trial, User,
)

router = APIRouter(prefix="/api/departments", tags=["departments"])

# 部门数据量概览（只统计条数，不返回内容）
SUMMARY = [("trials", "审理事项", Trial), ("documents", "文书", Document), ("archives", "档案", Archive),
           ("transcripts", "录音转写", Transcript), ("bank", "资金流水", BankStatement),
           ("datasets", "碰撞数据集", Dataset), ("hits", "碰撞命中", Alert),
           ("reports", "历史报告", HistoricalReport)]


class DeptIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=30)
    name: str = Field(..., min_length=1, max_length=80)
    description: str = ""
    modules: list[str] = []
    enabled: bool = True
    sort: int = 0


def _clean(db: Session, data: DeptIn, dept_id: int | None) -> dict:
    code = data.code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{1,30}", code):
        raise HTTPException(400, "部门编码只能是字母、数字、下划线或短横线")
    name = data.name.strip()
    for col, val, label in ((Department.code, code, "编码"), (Department.name, name, "名称")):
        hit = db.query(Department).filter(col == val).first()
        if hit and hit.id != dept_id:
            raise HTTPException(400, f"部门{label}已存在")
    unknown = [m for m in data.modules if m not in tenancy.ASSIGNABLE]
    if unknown:
        raise HTTPException(400, f"未知或不可分配的模块：{'、'.join(unknown)}")
    mods = [m for m in tenancy.ASSIGNABLE if m in set(data.modules)]   # 按目录顺序去重
    return {"code": code, "name": name, "description": data.description.strip()[:300], "modules": mods,
            "enabled": data.enabled, "sort": data.sort}


def _counts(db: Session) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {}
    for key, _label, cls in SUMMARY:
        stmt = select(cls.dept_id, func.count(cls.id)).group_by(cls.dept_id)
        if cls is Alert:
            stmt = stmt.where(Alert.source == "数据碰撞")
        for did, n in db.execute(stmt.execution_options(**tenancy.BYPASS)).all():
            if did is not None:
                out.setdefault(did, {})[key] = n
    return out


def _out(d: Department, members: int, counts: dict) -> dict:
    return {
        "id": d.id, "code": d.code, "name": d.name, "description": d.description or "",
        "modules": [m for m in (d.modules or []) if m in tenancy.ASSIGNABLE],
        "is_system": bool(d.is_system), "enabled": bool(d.enabled), "sort": d.sort or 0,
        "members": members, "data": counts, "mcp_token": bool(d.mcp_token_hash),
        "updated_at": d.updated_at.strftime("%Y-%m-%d %H:%M") if d.updated_at else "",
    }


@router.get("/catalog")
def catalog(user: User = Depends(get_current_user)):
    """模块目录 / 角色 / 统计口径（前端导航与配置界面共用）。"""
    return {"modules": tenancy.MODULES, "assignable": tenancy.ASSIGNABLE, "kinds": tenancy.KIND_LABEL,
            "roles": ROLE_NAMES, "summary": [{"key": k, "label": label} for k, label, _ in SUMMARY]}


@router.get("")
def list_departments(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    depts = db.query(Department).order_by(Department.sort, Department.id).all()
    members = dict(db.query(User.dept_id, func.count(User.id)).group_by(User.dept_id).all())
    counts = _counts(db)
    return {"items": [_out(d, members.get(d.id, 0), counts.get(d.id, {})) for d in depts]}


@router.post("")
def create_department(data: DeptIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    vals = _clean(db, data, None)
    d = Department(**vals, data_scope="self", scope_dept_ids=[])
    db.add(d)
    db.commit()
    audit.write_log(db, user.id, user.username, action="dept_create", resource_type="department",
                    resource_id=d.id, detail={"name": d.name, "modules": d.modules})
    return _out(d, 0, {})


@router.put("/{did}")
def update_department(did: int, data: DeptIn, db: Session = Depends(get_db),
                      user: User = Depends(require_roles("admin"))):
    d = db.get(Department, did)
    if not d:
        raise HTTPException(404, "部门不存在")
    vals = _clean(db, data, did)
    if d.is_system and not vals["enabled"]:
        raise HTTPException(400, "系统管理部门不可停用")
    before = {"modules": d.modules, "enabled": d.enabled, "name": d.name}
    for k, v in vals.items():
        setattr(d, k, v)
    tenancy.touch(d)
    db.commit()
    audit.write_log(db, user.id, user.username, action="dept_update", resource_type="department",
                    resource_id=did, detail={"before": before, "after": {k: getattr(d, k) for k in before}})
    members = db.query(func.count(User.id)).filter(User.dept_id == did).scalar() or 0
    return _out(d, members, _counts(db).get(did, {}))


@router.delete("/{did}")
def delete_department(did: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    d = db.get(Department, did)
    if not d:
        raise HTTPException(404, "部门不存在")
    if d.is_system:
        raise HTTPException(400, "系统管理部门不可删除")
    if db.query(User).filter(User.dept_id == did).count():
        raise HTTPException(400, "部门下仍有账号，请先调整账号所属部门（或改为停用部门）")
    owned = 0
    for cls in tenancy.owned_classes():
        owned += db.query(func.count(cls.id)).filter(cls.dept_id == did).execution_options(**tenancy.BYPASS).scalar() or 0
    if owned:
        raise HTTPException(400, f"部门名下仍有 {owned} 条数据，不能删除，可改为停用")
    db.delete(d)
    db.commit()
    audit.write_log(db, user.id, user.username, action="dept_delete", resource_type="department",
                    resource_id=did, detail={"name": d.name})
    return {"ok": True}


@router.post("/{did}/mcp-token")
def issue_mcp_token(did: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """生成部门级 MCP 服务令牌（只显示一次）：在该部门专用的 Nexent 租户注册 ctas-tools 时填写，
    智能体经 MCP 只能查到该部门的数据。重新生成即作废旧令牌。"""
    d = db.get(Department, did)
    if not d:
        raise HTTPException(404, "部门不存在")
    if d.is_system:
        raise HTTPException(400, "系统管理部门没有业务数据，无需 MCP 令牌")
    token = tenancy.new_token()
    d.mcp_token_hash = tenancy.hash_token(token)
    tenancy.touch(d)
    db.commit()
    audit.write_log(db, user.id, user.username, action="dept_mcp_token", resource_type="department",
                    resource_id=did, detail={"op": "issue"})
    return {"token": token}


@router.delete("/{did}/mcp-token")
def revoke_mcp_token(did: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    d = db.get(Department, did)
    if not d:
        raise HTTPException(404, "部门不存在")
    d.mcp_token_hash = ""
    tenancy.touch(d)
    db.commit()
    audit.write_log(db, user.id, user.username, action="dept_mcp_token", resource_type="department",
                    resource_id=did, detail={"op": "revoke"})
    return {"ok": True}
