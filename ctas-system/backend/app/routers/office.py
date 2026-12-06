"""办公专区：Word / Excel / PPT 产物的下载与预览（代理到 office-service）。

产物由 office-service 生成，链接自带部门与有效期；这里再做一次登录与部门校验，
避免把链接转发到别的部门。
"""
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import tenancy
from app.database import get_db
from app.deps import get_current_user
from app.models import User

router = APIRouter(prefix="/api/office", tags=["Office"])
BASE = os.getenv("OFFICE_SERVICE_URL", "http://office-service:8098").rstrip("/")


def _dept(db: Session):
    """下载 / 预览必须落到某个部门：没有部门的账号一律拒绝（不能带空部门去取别人的产物）。"""
    scope = tenancy.current_scope(db)
    if not scope or not scope.dept_id:
        raise HTTPException(403, "文件不存在或无权访问")
    return scope.dept_id


def _fetch(path: str, dept):
    try:
        with httpx.Client(timeout=180) as c:
            return c.get(BASE + path, headers={"X-Dept-Id": str(dept or 0)})
    except Exception as e:  # 服务未启动 / 网络不通
        raise HTTPException(502, f"办公服务不可用（{type(e).__name__}）")


@router.get("/download/{token}")
def download(token: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    r = _fetch(f"/files/{token}", _dept(db))
    if r.status_code in (403, 404):
        raise HTTPException(r.status_code, "文件不存在或无权访问")
    if r.status_code >= 400:
        raise HTTPException(502, "办公服务返回错误")
    return Response(
        content=r.content,
        media_type=r.headers.get("content-type", "application/octet-stream"),
        headers={"Content-Disposition": r.headers.get("content-disposition", 'attachment; filename="office.bin"')},
    )


@router.get("/preview/{token}/{page}")
def preview(token: str, page: int = 1, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    r = _fetch(f"/preview/{token}/{page}", _dept(db))
    if r.status_code in (403, 404):
        raise HTTPException(r.status_code, "预览不存在或无权访问")
    if r.status_code >= 400:
        raise HTTPException(502, "预览生成失败")
    return Response(content=r.content, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/kit/{name}")
def kit(name: str, user: User = Depends(get_current_user)):
    """办案技能包工具下载（zip）：非部门数据，登录即可下载。"""
    safe = name.replace("/", "").replace("..", "")
    r = _fetch(f"/kit/{safe}", None)
    if r.status_code == 404:
        raise HTTPException(404, "工具包不存在")
    if r.status_code >= 400:
        raise HTTPException(502, "下载失败")
    return Response(
        content=r.content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe}"'},
    )
