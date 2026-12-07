"""本部门资料库：各部门上传、维护自己的工作资料（只对本部门可见），同步进本部门 Nexent 租户供智能体检索。

- 公共库是平台法规库（平台管理员维护，各部门只读），本接口只管部门私有资料；
- 行级隔离由 tenancy 统一施加：查、改、删都只落在本部门。DeptKbDoc 同时承载清风智鉴的公共库（dept_id 为空），
  本接口只处理本部门的记录（公共库走 /api/kb）；
- 原件放 data/dept_kb/<部门 id>/<记录 id><扩展名>，只经由记录下载；
- 进入智能体的方式与状态见 app/dept_kb.py（部门租户模式下由 sync_dept_kb.sh 同步）。
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import dept_kb, kb_lib, tenancy
from app.audit import write_log
from app.database import get_db
from app.deps import get_current_user
from app.models import Department, DeptKbDoc, Regulation, User

log = logging.getLogger("ctas.dept_kb")
router = APIRouter(prefix="/api/dept-kb", tags=["本部门资料库"])

ALLOWED = (".docx", ".pdf", ".txt", ".md")
CATEGORIES = ["工作制度", "业务指引", "典型案例", "会议纪要", "培训资料", "其他"]
MAX_FILES = 30
MAX_FILE_MB = 50
MAX_CHARS = 1_000_000
NO_DEPT_MSG = "部门资料库按业务部门设立；系统管理部门不设。公共资料（业务指引、参考资料）请在法规库维护"


def _dept(db: Session) -> Department | None:
    scope = tenancy.current_scope(db)
    d = db.get(Department, scope.dept_id) if scope and scope.dept_id else None
    return None if d is None or d.is_system else d


def _need_dept(db: Session) -> Department:
    d = _dept(db)
    if d is None:
        raise HTTPException(403, NO_DEPT_MSG)
    return d


def _get(db: Session, did: int) -> DeptKbDoc:
    doc = db.get(DeptKbDoc, did)             # 别部门的记录在范围过滤下等同于不存在
    if doc is None or doc.dept_id is None:   # 公共库记录不归本接口
        raise HTTPException(404, "资料不存在")
    return doc


def _local(ts: datetime | None) -> str:
    """库里存 UTC（datetime.utcnow），页面显示本地时间。"""
    return (ts + (datetime.now() - datetime.utcnow())).strftime("%Y-%m-%d %H:%M") if ts else ""


def _out(d: DeptKbDoc, sync: str = "") -> dict:
    return {"id": d.id, "title": d.title, "category": d.category, "filename": d.filename, "size": d.size,
            "chars": d.chars, "in_kb": bool(d.in_kb), "note": d.note, "uploader": d.uploader_name,
            "created_at": _local(d.created_at), "updated_at": _local(d.updated_at),
            "has_file": bool(d.stored), "sync": sync if d.in_kb else "off"}


def _public(db: Session) -> dict:
    from app.rag.status import KB_STATUSES
    n = db.query(Regulation).filter(Regulation.status.in_(KB_STATUSES)).count()
    return {"kb": "纪检监察业务平台法规库", "regulations": n}


@router.get("")
def overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d = _dept(db)
    base = {"categories": CATEGORIES, "public": _public(db), "allowed": list(ALLOWED),
            "max_files": MAX_FILES, "max_file_mb": MAX_FILE_MB}
    if d is None:
        admin = user.role == "admin"
        return {**base, "dept": None, "message": NO_DEPT_MSG, "admin": admin,
                "depts": dept_kb.overview(db) if admin else [], "sync_command": dept_kb.SYNC_CMD if admin else ""}
    st = dept_kb.status(db, d.id)
    docs = db.query(DeptKbDoc).filter(DeptKbDoc.dept_id == d.id).order_by(DeptKbDoc.id.desc()).all()
    by_doc = st.pop("by_doc")
    return {**base, "dept": {"id": d.id, "name": d.name}, "link": dept_kb.agent_link(d.id), "sync": st,
            "items": [_out(x, by_doc.get(x.id, "")) for x in docs]}


def _extract(data: bytes, name: str) -> dict:
    from app.report_extract import extract_text
    low = name.lower()
    return extract_text(data, name[:-3] + ".txt" if low.endswith(".md") else name)


@router.post("/upload")
def upload(files: list[UploadFile] = File(...), category: str = Form("其他"),
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d = _need_dept(db)
    if len(files) > MAX_FILES:
        raise HTTPException(400, f"一次最多上传 {MAX_FILES} 个文件")
    category = category if category in CATEGORIES else "其他"
    added, skipped, failed = [], [], []
    for f in files:
        name = Path(f.filename or "资料").name
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED:
            failed.append({"file": name, "error": "仅支持 .docx / .pdf / .txt / .md（.doc 旧格式请先另存为 .docx）"})
            continue
        data = f.file.read(MAX_FILE_MB * 1024 * 1024 + 1)
        if len(data) > MAX_FILE_MB * 1024 * 1024:
            failed.append({"file": name, "error": f"超过 {MAX_FILE_MB}MB"})
            continue
        sha = hashlib.sha256(data).hexdigest()
        dup = db.query(DeptKbDoc).filter(DeptKbDoc.dept_id == d.id, DeptKbDoc.sha == sha).first()
        if dup is not None:
            skipped.append({"file": name, "reason": f"本部门资料库已有同一文件：{dup.title}"})
            continue
        try:
            res = _extract(data, name)
        except ValueError as e:
            failed.append({"file": name, "error": str(e)})
            continue
        except Exception as e:                 # 解析组件异常不影响其他文件
            log.exception("dept kb extract failed: %s", name)
            failed.append({"file": name, "error": f"解析失败：{type(e).__name__}"})
            continue
        text = res["text"]
        note = "；".join(x for x in (res.get("engine", ""), res.get("note", "")) if x)
        if len(text) > MAX_CHARS:
            text, note = text[:MAX_CHARS], (note + f"；正文超过 {MAX_CHARS} 字，只保留前 {MAX_CHARS} 字").lstrip("；")
        now = datetime.utcnow()
        doc = DeptKbDoc(title=Path(name).stem[:200] or "资料", category=category, filename=name[:255], size=len(data),
                        text=text, chars=len(text), sha=sha, in_kb=True, note=note[:300], uploaded_by=user.id,
                        uploader_name=(user.real_name or user.username)[:64], created_at=now, updated_at=now,
                        doc_type="本部门资料", line=category, source="本部门上传", tags_manual={},
                        code=kb_lib.next_code(db, "本部门资料"))
        kb_lib.enrich_doc(doc)
        db.add(doc)
        db.flush()                              # 取得 id；dept_id 由范围自动盖章为本部门
        folder = dept_kb.FILE_ROOT / str(doc.dept_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{doc.id}{ext}").write_bytes(data)
        doc.stored = f"{doc.dept_id}/{doc.id}{ext}"
        db.commit()
        added.append(_out(doc, "new"))
    if added:
        write_log(db, user_id=user.id, username=user.username, action="dept_kb_upload", resource_type="dept_kb",
                  resource_id=",".join(str(x["id"]) for x in added),
                  detail={"dept": d.name, "files": [x["title"] for x in added], "category": category})
    return {"added": added, "skipped": skipped, "failed": failed}


@router.get("/{did}")
def detail(did: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _need_dept(db)
    doc = _get(db, did)
    return {**_out(doc), "text": doc.text}


class DocPatch(BaseModel):
    title: str | None = None
    category: str | None = None
    in_kb: bool | None = None


@router.patch("/{did}")
def update(did: int, body: DocPatch, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _need_dept(db)
    doc = _get(db, did)
    changes = {}
    if body.title is not None and body.title.strip() and body.title.strip() != doc.title:
        changes["title"] = [doc.title, body.title.strip()[:200]]
        doc.title = body.title.strip()[:200]
        doc.title_norm = kb_lib.title_norm(doc.title)
    if body.category is not None and body.category in CATEGORIES and body.category != doc.category:
        changes["category"] = [doc.category, body.category]
        doc.category = body.category
        doc.line = body.category
    if body.in_kb is not None and body.in_kb != bool(doc.in_kb):
        changes["in_kb"] = [bool(doc.in_kb), body.in_kb]
        doc.in_kb = body.in_kb
    if changes:
        doc.updated_at = datetime.utcnow()
        db.commit()
        write_log(db, user_id=user.id, username=user.username, action="dept_kb_update", resource_type="dept_kb",
                  resource_id=did, detail=changes)
    return _out(doc)


@router.delete("/{did}")
def delete(did: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _need_dept(db)
    doc = _get(db, did)
    title, stored = doc.title, doc.stored
    db.delete(doc)
    db.commit()
    if stored:
        try:
            (dept_kb.FILE_ROOT / stored).unlink(missing_ok=True)
        except OSError:
            log.warning("dept kb file not removed: %s", stored)
    write_log(db, user_id=user.id, username=user.username, action="dept_kb_delete", resource_type="dept_kb",
              resource_id=did, detail={"title": title})
    return {"ok": True}


@router.get("/{did}/file")
def download(did: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _need_dept(db)
    doc = _get(db, did)
    path = (dept_kb.FILE_ROOT / doc.stored) if doc.stored else None
    if path is None or not path.is_file():
        raise HTTPException(404, "原件不存在")
    name = doc.filename or path.name
    ascii_name = name.encode("ascii", "ignore").decode() or "download"
    return FileResponse(path, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})
