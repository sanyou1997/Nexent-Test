"""清风智鉴（知识库）：总览 + 星链知识云、知识库工作台（检索即筛选、热度榜、批量管理、原文命中阅读）、导入整理、数据治理。

权限（按平台分部门方式）：
- 公共库（法规 / 理论文章 / 知识参考，dept_id 为空）：全员可检索浏览；只有平台管理员能导入、编辑、打标、删除；
- 本部门库（本部门资料）：本部门业务账号维护，只对本部门可见（行级隔离由 tenancy 统一施加，平台管理员看不到）；
- 委领导等查看账号只读。「法规」栏目由法规库映射，正文与删除只在法规库维护，这里可补标签。
热度榜（检索词、打开原文次数）按部门累计，部门之间不共享。
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import secrets
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import case, or_
from sqlalchemy.orm import Session, load_only

from app import dept_kb, kb_lib, tenancy
from app.audit import write_log
from app.database import SessionLocal, get_db
from app.deps import get_current_user
from app.models import AuditLog, Department, DeptKbDoc, KbDocView, KbSearchLog, KbTagAlias, KbTagClick, User

log = logging.getLogger("ctas.kb")
router = APIRouter(prefix="/api/kb", tags=["清风智鉴"])

MAX_FILES = 50
MAX_FILE_MB = 50
MAX_ZIP_MB = 300
PENDING = dept_kb.FILE_ROOT / "_pending"
SORTS = {"date_desc", "date_asc", "created_desc", "code_desc"}


# ============================ 权限 ============================

class Ctx:
    def __init__(self, db: Session, user: User):
        self.scope = tenancy.current_scope(db)
        self.user = user
        self.admin = user.role == "admin"
        d = db.get(Department, self.scope.dept_id) if self.scope and self.scope.dept_id else None
        self.dept = d if d is not None and not d.is_system else None
        self.manage_public = self.admin
        self.manage_dept = self.dept is not None and user.role == "staff"

    def writable(self, doc: DeptKbDoc) -> bool:
        if doc.dept_id is None:
            return self.manage_public
        return self.manage_dept and self.dept is not None and doc.dept_id == self.dept.id

    def write_filter(self, q):
        """只留当前账号能维护的记录（管理员 → 公共库；部门业务账号 → 本部门库；其余 → 空）。"""
        if self.manage_public:
            return q.filter(DeptKbDoc.dept_id.is_(None))
        if self.manage_dept:
            return q.filter(DeptKbDoc.dept_id == self.dept.id)
        return q.filter(DeptKbDoc.id < 0)


def _ctx(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Ctx:
    return Ctx(db, user)


def _sync_mirror() -> None:
    """法规库有变化时刷新「法规」栏目（系统会话，不带部门范围；失败不影响页面）。"""
    s = SessionLocal()
    try:
        kb_lib.mirror_regulations(s)
    except Exception:                      # noqa: BLE001
        s.rollback()
        log.exception("kb regulation mirror failed")
    finally:
        s.close()


def _local(ts: datetime | None) -> str:
    return (ts + (datetime.now() - datetime.utcnow())).strftime("%Y-%m-%d %H:%M") if ts else ""


def _get(db: Session, did: int) -> DeptKbDoc:
    doc = db.get(DeptKbDoc, did)            # 别部门的记录在范围过滤下等同于不存在
    if doc is None:
        raise HTTPException(404, "文档不存在")
    return doc


def _row(d: DeptKbDoc, c: Ctx, views: dict | None = None, terms: list[str] | None = None) -> dict:
    out = {"id": d.id, "code": d.code or f"KB-{d.id}", "title": d.title, "doc_type": d.doc_type or "本部门资料",
           "line": d.line or "", "issue_date": d.issue_date or "", "status": d.status or "通过", "effect": d.effect or "",
           "tags": d.tags or [], "manual": (d.tags_manual or {}).get("add") or [],
           "scope": "公共" if d.dept_id is None else "本部门", "writable": c.writable(d), "mirror": bool(d.regulation_id),
           "has_file": bool(d.stored), "chars": d.chars or 0, "source": d.source or "",
           "views": (views or {}).get(d.id, 0), "created_at": _local(d.created_at)}
    if terms:
        out["snippet"] = _snippet(d.text or "", terms)
    return out


def _terms(q: str) -> list[str]:
    return [t for t in re.split(r"[\s,，、;；]+", (q or "").strip()) if t][:6]


def _snippet(text: str, terms: list[str], width: int = 46) -> str:
    for t in terms:
        i = text.find(t)
        if i >= 0:
            a = max(0, i - width)
            return ("…" if a else "") + text[a:i + len(t) + width].replace("\n", " ") + "…"
    return ""


# ============================ 元信息 / 总览 / 星链知识云 ============================

@router.get("/meta")
def meta(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    _sync_mirror()
    lines = [x for (x,) in db.query(DeptKbDoc.line).filter(DeptKbDoc.line != "").distinct().limit(300) if x]
    return {"types": kb_lib.TYPES, "public_types": kb_lib.PUBLIC_TYPES, "statuses": kb_lib.STATUSES,
            "dept_categories": kb_lib.DEPT_CATEGORIES, "lines": sorted(lines),
            "tags": _tag_counts(db)[:300], "can_manage_public": c.manage_public, "can_manage_dept": c.manage_dept,
            "dept": {"id": c.dept.id, "name": c.dept.name} if c.dept else None,
            "exts": sorted(kb_lib.ALL_EXTS), "max_files": MAX_FILES, "max_file_mb": MAX_FILE_MB, "max_zip_mb": MAX_ZIP_MB}


def _tag_counts(db: Session, q=None) -> list[dict]:
    cnt: dict[str, int] = {}
    for (tags,) in (q if q is not None else db.query(DeptKbDoc.tags)):
        for t in tags or []:
            cnt[t] = cnt.get(t, 0) + 1
    return [{"tag": k, "count": v} for k, v in sorted(cnt.items(), key=lambda x: (-x[1], x[0]))]


@router.get("/overview")
def overview(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    _sync_mirror()
    docs = db.query(DeptKbDoc.id, DeptKbDoc.doc_type, DeptKbDoc.dept_id, DeptKbDoc.status, DeptKbDoc.chars,
                    DeptKbDoc.issue_date, DeptKbDoc.source, DeptKbDoc.line, DeptKbDoc.tags).all()
    by_type: dict[str, int] = {}
    by_scope = {"公共": 0, "本部门": 0}
    by_status = {"通过": 0, "存疑": 0}
    gaps = {"正文": 0, "形成日期": 0, "来源": 0, "条线": 0}
    chars = 0
    for d in docs:
        by_type[d.doc_type or "本部门资料"] = by_type.get(d.doc_type or "本部门资料", 0) + 1
        by_scope["公共" if d.dept_id is None else "本部门"] += 1
        by_status[d.status or "通过"] = by_status.get(d.status or "通过", 0) + 1
        chars += d.chars or 0
        writable = (d.dept_id is None and c.manage_public) or (d.dept_id is not None and c.manage_dept)
        if writable:
            for g in kb_lib.gaps(d):
                gaps[g] += 1
    recent = (db.query(DeptKbDoc).filter(DeptKbDoc.regulation_id.is_(None))
              .order_by(DeptKbDoc.created_at.desc(), DeptKbDoc.id.desc()).limit(8).all())
    lines: dict[str, int] = {}
    for d in docs:
        if d.line:
            lines[d.line] = lines.get(d.line, 0) + 1
    return {"total": len(docs), "by_type": [{"key": k, "count": by_type.get(k, 0)} for k in kb_lib.TYPES if by_type.get(k)],
            "by_scope": by_scope, "by_status": by_status, "chars": chars, "gaps": gaps,
            "gap_docs": sum(1 for d in docs if ((d.dept_id is None and c.manage_public) or (d.dept_id is not None and c.manage_dept))
                            and kb_lib.gaps(d)),
            "tags": _tag_counts(db, [(d.tags,) for d in docs])[:24],
            "lines": [{"key": k, "count": v} for k, v in sorted(lines.items(), key=lambda x: -x[1])[:12]],
            "recent": [_row(d, c) for d in recent], "can_manage": c.manage_public or c.manage_dept,
            "audit_count": db.query(AuditLog).filter(AuditLog.resource_type == "kb").count()}


_GRAPH_COLS = (DeptKbDoc.id, DeptKbDoc.code, DeptKbDoc.title, DeptKbDoc.doc_type, DeptKbDoc.issue_date,
               DeptKbDoc.tags, DeptKbDoc.enrich, DeptKbDoc.dept_id)


def _clicks(db: Session) -> dict[str, int]:
    return dict(db.query(KbTagClick.key, KbTagClick.count).all())


@router.get("/graph")
def graph(mode: str = "tag", type: str = "", db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    q = db.query(DeptKbDoc).options(load_only(*_GRAPH_COLS))
    if type:
        q = q.filter(DeptKbDoc.doc_type == type)
    return kb_lib.graph(q.all(), mode if mode in ("tag", "entity", "law") else "tag", _clicks(db))


class ClickIn(BaseModel):
    key: str


@router.post("/tags/click")
def tag_click(body: ClickIn, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """星链云点节点下钻：本部门累计点击（标签热度 = 点击 × 3 + 文档数）。"""
    k = body.key.strip()[:100]
    if not k:
        raise HTTPException(400, "缺少节点")
    row = db.query(KbTagClick).filter(KbTagClick.key == k).first()
    if row is None:
        row = KbTagClick(key=k, count=0)
        db.add(row)
    row.count = (row.count or 0) + 1
    row.updated_at = datetime.utcnow()
    db.commit()
    return {"key": k, "clicks": row.count}


def _by_date(docs: list[DeptKbDoc]) -> list[DeptKbDoc]:
    """形成日期倒序（最新在前），没有日期的垫底。"""
    return sorted(docs, key=lambda d: (bool(d.issue_date), d.issue_date or "", d.code or ""), reverse=True)


def _drill(d: DeptKbDoc, c: Ctx, tag: str = "") -> dict:
    ev: list[str] = []
    if tag:
        ev = next((t.get("evidence") or [] for t in (d.enrich or {}).get("topics") or [] if t.get("tag") == tag), [])
    return {**_row(d, c), "manual_tag": bool(tag) and tag in ((d.tags_manual or {}).get("add") or []), "evidence": ev}


@router.get("/tags/detail")
def tag_detail(tag: str, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """标签下钻：带这个标签的文档（形成日期倒序）、共现标签、点击热度。"""
    t = tag.strip()
    if not t:
        raise HTTPException(400, "缺少标签")
    docs = [d for d in db.query(DeptKbDoc).filter(DeptKbDoc.tags_text.ilike(f"%|{t}|%")).all() if t in (d.tags or [])]
    co = Counter(x for d in docs for x in (d.tags or []) if x != t)
    clicks = db.query(KbTagClick.count).filter(KbTagClick.key == t).scalar() or 0
    return {"tag": t, "doc_count": len(docs), "clicks": clicks,
            "co_tags": [{"tag": k, "n": v} for k, v in co.most_common(30)],
            "docs": [_drill(d, c, t) for d in _by_date(docs)[:300]]}


@router.get("/entity/detail")
def entity_detail(key: str, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """实体下钻（键如「人物:王某」「法规:监察法」）：证据文档、共现实体。关系只表示同一文档中共同出现，不是预警。"""
    typ, _, name = key.partition(":")
    if typ not in kb_lib.ENTITY_TYPES or not name:
        raise HTTPException(400, "实体格式不对")
    docs, co = [], Counter()
    for d in db.query(DeptKbDoc).all():
        ks = kb_lib.node_keys(d, "entity")
        if key in ks:
            docs.append(d)
            co.update(k for k in ks if k != key)
    clicks = db.query(KbTagClick.count).filter(KbTagClick.key == key).scalar() or 0
    return {"key": key, "name": name, "type": typ, "doc_count": len(docs), "clicks": clicks,
            "co": [{"key": k, "label": k.split(":", 1)[1], "type": k.split(":", 1)[0], "n": v} for k, v in co.most_common(30)],
            "docs": [_drill(d, c) for d in _by_date(docs)[:300]]}


# ============================ 工作台：检索即筛选 + 热度榜 ============================

def _search(db: Session, q: str, type: str, status: str, tag: str, line: str, scope: str):
    query = db.query(DeptKbDoc)
    for t in _terms(q):
        like = f"%{t}%"
        query = query.filter(or_(DeptKbDoc.title.ilike(like), DeptKbDoc.text.ilike(like),
                                 DeptKbDoc.code.ilike(like), DeptKbDoc.tags_text.ilike(like)))
    if type:
        query = query.filter(DeptKbDoc.doc_type == type)
    if status:
        query = query.filter(DeptKbDoc.status == status)
    if line:
        query = query.filter(DeptKbDoc.line == line)
    if tag:
        query = query.filter(DeptKbDoc.tags_text.ilike(f"%|{tag}|%"))
    if scope == "public":
        query = query.filter(DeptKbDoc.dept_id.is_(None))
    elif scope == "dept":
        query = query.filter(DeptKbDoc.dept_id.isnot(None))
    return query


def _sorted(query, sort: str):
    blank = case((or_(DeptKbDoc.issue_date.is_(None), DeptKbDoc.issue_date == ""), 1), else_=0)
    if sort == "date_asc":
        return query.order_by(blank, DeptKbDoc.issue_date.asc(), DeptKbDoc.id)
    if sort == "created_desc":
        return query.order_by(DeptKbDoc.created_at.desc(), DeptKbDoc.id.desc())
    if sort == "code_desc":
        return query.order_by(DeptKbDoc.code.desc())
    return query.order_by(blank, DeptKbDoc.issue_date.desc(), DeptKbDoc.id.desc())


@router.get("/docs")
def docs(q: str = "", type: str = "", status: str = "", tag: str = "", line: str = "", scope: str = "",
         sort: str = "date_desc", page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100), log_search: bool = False,
         ids_only: bool = False, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    query = _search(db, q, type, status, tag, line, scope)
    if ids_only:                             # 跨页全选：只回编号
        return {"ids": [i for (i,) in query.with_entities(DeptKbDoc.id).limit(5000)]}
    total = query.count()
    rows = _sorted(query, sort if sort in SORTS else "date_desc").offset((page - 1) * size).limit(size).all()
    terms = _terms(q)
    if log_search and q.strip():
        _log_search(db, q.strip()[:100])
    views = dict(db.query(KbDocView.doc_id, KbDocView.count).filter(KbDocView.doc_id.in_([r.id for r in rows])).all()) if rows else {}
    return {"total": total, "page": page, "size": size, "items": [_row(r, c, views, terms) for r in rows]}


def _log_search(db: Session, term: str) -> None:
    row = db.query(KbSearchLog).filter(KbSearchLog.term == term).first()
    if row is None:
        row = KbSearchLog(term=term, count=0)
        db.add(row)
    row.count = (row.count or 0) + 1
    row.updated_at = datetime.utcnow()
    db.commit()


@router.get("/hot")
def hot(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    searches = db.query(KbSearchLog).order_by(KbSearchLog.count.desc(), KbSearchLog.updated_at.desc()).limit(15).all()
    views = db.query(KbDocView).order_by(KbDocView.count.desc(), KbDocView.updated_at.desc()).limit(60).all()
    docs = {d.id: d for d in db.query(DeptKbDoc).filter(DeptKbDoc.id.in_([v.doc_id for v in views])).all()} if views else {}
    return {"searches": [{"term": s.term, "count": s.count} for s in searches],
            "docs": [{"id": v.doc_id, "code": docs[v.doc_id].code, "title": docs[v.doc_id].title,
                      "doc_type": docs[v.doc_id].doc_type, "count": v.count}
                     for v in views if v.doc_id in docs][:20]}


# ============================ 单篇：原文阅读 / 编辑 / 重打标 / 原件 ============================

@router.get("/docs/{did}")
def detail(did: int, view: bool = False, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    d = _get(db, did)
    if view:
        v = db.query(KbDocView).filter(KbDocView.doc_id == did).first()
        if v is None:
            v = KbDocView(doc_id=did, count=0)
            db.add(v)
        v.count = (v.count or 0) + 1
        v.updated_at = datetime.utcnow()
        db.commit()
    sup = db.get(DeptKbDoc, d.supersedes_id) if d.supersedes_id else None
    newer = db.query(DeptKbDoc).filter(DeptKbDoc.supersedes_id == d.id).all()
    e = d.enrich or {}
    return {**_row(d, c), "text": d.text or "", "summary": e.get("summary", ""), "topics": e.get("topics", []),
            "entities": e.get("entities", {}), "keywords": e.get("keywords", []), "date_cands": e.get("date_cands", []),
            "auto_tags": e.get("auto_tags", []), "removed": (d.tags_manual or {}).get("remove") or [],
            "filename": d.filename or "", "note": d.note or "", "uploader": d.uploader_name or "",
            "updated_at": _local(d.updated_at), "gaps": kb_lib.gaps(d),
            "supersedes": {"id": sup.id, "code": sup.code, "title": sup.title} if sup else None,
            "newer": [{"id": x.id, "code": x.code, "title": x.title} for x in newer]}


class DocPatch(BaseModel):
    title: str | None = None
    doc_type: str | None = None
    line: str | None = None
    source: str | None = None
    issue_date: str | None = None
    tags: list[str] | None = None
    supersedes_id: int | None = None
    supersedes_code: str | None = None        # 按编号填被替代的旧版（空串 = 取消关联）


def _need_write(c: Ctx, d: DeptKbDoc) -> None:
    if not c.writable(d):
        raise HTTPException(403, "公共库由平台管理员维护，其他账号只能查看" if d.dept_id is None
                            else "只能维护本部门的资料")


def _set_tags(d: DeptKbDoc, tags: list[str]) -> None:
    tags = [t.strip()[:30] for t in tags if t and t.strip()][:20]
    auto = (d.enrich or {}).get("auto_tags") or []
    d.tags_manual = {"add": [t for t in tags if t not in auto], "remove": [t for t in auto if t not in tags]}
    kb_lib.apply_tags(d, kb_lib.final_tags(auto, d.tags_manual))


@router.put("/docs/{did}")
def update(did: int, body: DocPatch, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    d = _get(db, did)
    _need_write(c, d)
    changes = {}
    if body.title is not None and body.title.strip() and body.title.strip() != d.title:
        if d.regulation_id:
            raise HTTPException(400, "法规标题与正文在法规库维护")
        changes["title"] = [d.title, body.title.strip()[:200]]
        d.title = body.title.strip()[:200]
        d.title_norm = kb_lib.title_norm(d.title)
    if body.doc_type is not None and body.doc_type != d.doc_type:
        if d.dept_id is not None or d.regulation_id or body.doc_type not in kb_lib.PUBLIC_TYPES:
            raise HTTPException(400, "该文档的栏目不能修改")
        changes["doc_type"] = [d.doc_type, body.doc_type]
        d.doc_type = body.doc_type
    for f in ("line", "source"):
        v = getattr(body, f)
        if v is not None and v.strip() != (getattr(d, f) or ""):
            changes[f] = [getattr(d, f), v.strip()]
            setattr(d, f, v.strip()[:200 if f == "source" else 60])
            if f == "line" and d.dept_id is not None and d.line in kb_lib.DEPT_CATEGORIES:
                d.category = d.line
    if body.issue_date is not None:
        v = kb_lib.norm_date(body.issue_date) if body.issue_date.strip() else ""
        if body.issue_date.strip() and not v:
            raise HTTPException(400, "形成日期格式不对，例如 2026-12-03")
        if v != (d.issue_date or ""):
            changes["issue_date"] = [d.issue_date, v]
            d.issue_date = v
    if body.tags is not None:
        old = list(d.tags or [])
        _set_tags(d, body.tags)
        if old != d.tags:
            changes["tags"] = [old, d.tags]
    if body.supersedes_code is not None:
        code = body.supersedes_code.strip()
        old_doc = db.query(DeptKbDoc).filter(DeptKbDoc.code == code).first() if code else None
        if code and old_doc is None:
            raise HTTPException(400, f"找不到编号 {code}")
        if (old_doc.id if old_doc else None) != d.supersedes_id:
            body.supersedes_id = old_doc.id if old_doc else 0
    if body.supersedes_id is not None:
        sid = body.supersedes_id or None
        if sid:
            old = _get(db, sid)
            if sid == d.id or old.dept_id != d.dept_id:
                raise HTTPException(400, "版本关联只能指向同一归属的另一篇文档")
        changes["supersedes_id"] = [d.supersedes_id, sid]
        d.supersedes_id = sid
    if changes:
        d.status = kb_lib.quality(d)
        d.updated_at = datetime.utcnow()
        db.commit()
        _audit(db, c, "kb_update", d.id, {"code": d.code, **{k: v for k, v in changes.items()}})
    return detail(did, False, db, c)


@router.post("/docs/{did}/retag")
def retag(did: int, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    d = _get(db, did)
    _need_write(c, d)
    kb_lib.enrich_doc(d)
    kb_lib.tag_aliases_apply(d, _alias_map(db, d.dept_id))
    d.updated_at = datetime.utcnow()
    db.commit()
    _audit(db, c, "kb_retag", d.id, {"code": d.code, "tags": d.tags})
    return detail(did, False, db, c)


@router.get("/docs/{did}/file")
def download(did: int, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    d = _get(db, did)
    path = (dept_kb.FILE_ROOT / d.stored) if d.stored else None
    if path is None or not path.is_file():
        raise HTTPException(404, "没有原件（法规库映射或表格导入的条目只有正文）")
    name = d.filename.split("/")[-1] if d.filename else path.name
    ascii_name = name.encode("ascii", "ignore").decode() or "download"
    return FileResponse(path, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})


@router.get("/docs/{did}/text")
def download_text(did: int, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """下载纯文本正文（扫描件识别后的文字、表格行拼成的正文都可下载）。"""
    d = _get(db, did)
    if not (d.text or "").strip():
        raise HTTPException(404, "没有正文")
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", f"{d.code or did}_{d.title or ''}")[:120] + ".txt"
    return Response(content=(d.text or "").encode("utf-8"), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"{d.code or did}.txt\"; filename*=UTF-8''{quote(name)}"})


# ============================ 批量操作（勾选可跨页）============================

class BatchIn(BaseModel):
    ids: list[int]
    action: str                      # add_tags / remove_tags / pass / delete
    tags: list[str] = []


def _delete_docs(db: Session, docs: list[DeptKbDoc]) -> None:
    ids = [d.id for d in docs]
    files = [d.stored for d in docs if d.stored]
    for d in docs:
        db.delete(d)
    db.query(KbDocView).filter(KbDocView.doc_id.in_(ids)).execution_options(tenancy_bypass=True).delete(
        synchronize_session=False)
    db.query(DeptKbDoc).filter(DeptKbDoc.supersedes_id.in_(ids)).execution_options(tenancy_bypass=True).update(
        {DeptKbDoc.supersedes_id: None}, synchronize_session=False)
    db.commit()
    for f in files:
        try:
            (dept_kb.FILE_ROOT / f).unlink(missing_ok=True)
        except OSError:
            log.warning("kb file not removed: %s", f)


@router.post("/batch")
def batch(body: BatchIn, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    if body.action not in ("add_tags", "remove_tags", "pass", "delete"):
        raise HTTPException(400, "未知操作")
    ids = list(dict.fromkeys(body.ids))[:5000]
    tags = [t.strip()[:30] for t in body.tags if t and t.strip()]
    if body.action in ("add_tags", "remove_tags") and not tags:
        raise HTTPException(400, "请填写标签")
    docs = db.query(DeptKbDoc).filter(DeptKbDoc.id.in_(ids)).all() if ids else []
    skipped, done = [], []
    for d in docs:
        if not c.writable(d):
            skipped.append({"id": d.id, "code": d.code, "reason": "无权维护（公共库由平台管理员维护）"})
        elif body.action == "delete" and d.regulation_id:
            skipped.append({"id": d.id, "code": d.code, "reason": "法规库映射的条目请在法规库下架或删除"})
        else:
            done.append(d)
    missing = len(ids) - len(docs)
    if body.action == "delete":
        info = [{"code": d.code, "title": d.title} for d in done]
        _delete_docs(db, done)
        _audit(db, c, "kb_delete", ",".join(str(d["code"]) for d in info)[:50], {"docs": info[:200], "count": len(info)})
    else:
        for d in done:
            if body.action == "pass":
                d.status = "通过" if (d.chars or 0) >= 20 else d.status
            else:
                cur = list(d.tags or [])
                new = cur + [t for t in tags if t not in cur] if body.action == "add_tags" else [t for t in cur if t not in tags]
                _set_tags(d, new)
            d.updated_at = datetime.utcnow()
        db.commit()
        _audit(db, c, f"kb_{body.action}", ",".join(d.code for d in done)[:50],
               {"count": len(done), "tags": tags, "codes": [d.code for d in done][:200]})
    return {"done": len(done), "skipped": skipped, "missing": missing}


class IdsIn(BaseModel):
    ids: list[int]


@router.post("/brief")
def brief(body: IdsIn, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """批量操作前的核对清单：勾选（可跨页）的编号、标题，以及哪些会被跳过。"""
    ids = list(dict.fromkeys(body.ids))[:5000]
    docs = db.query(DeptKbDoc).filter(DeptKbDoc.id.in_(ids)).order_by(DeptKbDoc.code).all() if ids else []
    return {"items": [{"id": d.id, "code": d.code, "title": d.title, "doc_type": d.doc_type,
                       "scope": "公共" if d.dept_id is None else "本部门", "writable": c.writable(d),
                       "mirror": bool(d.regulation_id)} for d in docs],
            "missing": len(ids) - len(docs)}


# ============================ 导入整理（导入前查重，命中重复须确认）============================

def _target(c: Ctx) -> int | None:
    if c.manage_public:
        return None
    if c.manage_dept:
        return c.dept.id
    raise HTTPException(403, "当前账号只能查看知识库：公共库由平台管理员导入，本部门库由本部门业务账号导入")


def _dups(db: Session, c: Ctx, sha: str, tnorm: str) -> tuple[str, DeptKbDoc | None]:
    base = c.write_filter(db.query(DeptKbDoc))
    if sha:
        hit = base.filter(DeptKbDoc.text_sha == sha).order_by(DeptKbDoc.id).first()
        if hit is not None:
            return "exact", hit
    if tnorm:
        hit = base.filter(DeptKbDoc.title_norm == tnorm).order_by(DeptKbDoc.id).first()
        if hit is not None:
            return "same_title", hit
    return "", None


def _create(db: Session, c: Ctx, it: dict, doc_type: str, line: str, source: str, supersedes: int | None = None) -> DeptKbDoc:
    m = it.get("meta") or {}
    dept = _target(c)
    text = (it.get("text") or "")[:kb_lib.MAX_CHARS]
    if dept is None:
        dt = doc_type if doc_type in kb_lib.PUBLIC_TYPES else (m.get("doc_type") or kb_lib.classify(it["title"], text))
        cat = dt
    else:
        dt = "本部门资料"
        cat = line if line in kb_lib.DEPT_CATEGORIES else "其他"
    now = datetime.utcnow()
    issue = m.get("issue_date") or ""
    d = DeptKbDoc(title=it["title"][:200] or "资料", category=cat, filename=(it.get("filename") or "")[:255],
                  size=len(it.get("data") or b""), text=text, chars=len(text), sha="", in_kb=dept is not None,
                  note=(m.get("note") or (f"表格行 {m['row']}" if m.get("row") else ""))[:300],
                  uploaded_by=c.user.id, uploader_name=(c.user.real_name or c.user.username)[:64],
                  created_at=now, updated_at=now, doc_type=dt, line=(line or m.get("line") or (cat if dept else ""))[:60],
                  source=(source or m.get("source") or ("本部门上传" if dept else ""))[:200], issue_date=issue,
                  tags_manual={"add": m.get("tags") or [], "remove": []}, supersedes_id=supersedes,
                  code=kb_lib.next_code(db, dt, kb_lib._year(issue)))
    if it.get("data"):
        import hashlib
        d.sha = hashlib.sha256(it["data"]).hexdigest()
    kb_lib.enrich_doc(d)
    kb_lib.tag_aliases_apply(d, _alias_map(db, dept))
    db.add(d)
    db.flush()                               # 取得 id；归属由范围自动盖章（管理员 → 公共库，部门账号 → 本部门）
    if it.get("data"):
        ext = Path(it.get("filename") or "").suffix.lower() or ".bin"
        folder = dept_kb.FILE_ROOT / ("public" if d.dept_id is None else str(d.dept_id))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{d.id}{ext}").write_bytes(it["data"])
        d.stored = f"{'public' if d.dept_id is None else d.dept_id}/{d.id}{ext}"
    return d


def _brief(d: DeptKbDoc, c: Ctx) -> dict:
    return {"id": d.id, "code": d.code, "title": d.title, "doc_type": d.doc_type, "line": d.line, "tags": d.tags or [],
            "status": d.status, "issue_date": d.issue_date or "", "chars": d.chars or 0, "created_at": _local(d.created_at)}


@router.post("/import")
def import_files(files: list[UploadFile] = File(...), doc_type: str = Form("auto"), line: str = Form(""),
                 source: str = Form(""), db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    _target(c)
    if len(files) > MAX_FILES:
        raise HTTPException(400, f"一次最多 {MAX_FILES} 个文件（整批资料请打成 zip 压缩包）")
    added, dups, failed = [], [], []
    seen: dict[str, str] = {}
    for f in files:
        name = Path(f.filename or "资料").name
        limit = (MAX_ZIP_MB if name.lower().endswith(".zip") else MAX_FILE_MB) * 1024 * 1024
        data = f.file.read(limit + 1)
        if len(data) > limit:
            failed.append({"file": name, "error": f"超过 {limit // 1024 // 1024}MB"})
            continue
        items, bad = kb_lib.parse_upload(name, data)
        failed.extend(bad)
        for it in items:
            sha, tn = kb_lib.text_sha(it["text"]), kb_lib.title_norm(it["title"])
            if sha and sha in seen:
                failed.append({"file": it["filename"], "error": f"与本批的「{seen[sha]}」正文相同，已跳过"})
                continue
            level, hit = _dups(db, c, sha, tn)
            if hit is not None:
                dups.append({"token": _park(c, it), "file": it["filename"], "title": it["title"], "level": level,
                             "existing": _brief(hit, c)})
                continue
            try:
                d = _create(db, c, it, doc_type, line, source)
                db.commit()
            except HTTPException:
                raise
            except Exception as e:           # noqa: BLE001
                db.rollback()
                log.exception("kb import failed: %s", it.get("filename"))
                failed.append({"file": it["filename"], "error": f"入库失败：{type(e).__name__}"})
                continue
            if sha:
                seen[sha] = it["title"]
            added.append(_brief(d, c))
    if added:
        _audit(db, c, "kb_import", ",".join(a["code"] for a in added)[:50],
               {"count": len(added), "codes": [a["code"] for a in added][:300], "duplicates": len(dups),
                "failed": len(failed), "scope": "公共库" if c.manage_public else (c.dept.name if c.dept else "")})
    return {"added": added, "duplicates": dups, "failed": failed}


def _park(c: Ctx, it: dict) -> str:
    """命中重复的条目先暂存，等管理员逐条选择（跳过 / 作为新版本 / 仍要入库）。"""
    PENDING.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(12)
    meta = {"user": c.user.id, "dept": c.dept.id if c.dept else None, "title": it["title"], "text": it["text"],
            "filename": it.get("filename"), "meta": it.get("meta") or {}, "has_data": bool(it.get("data")),
            "ts": datetime.utcnow().isoformat()}
    (PENDING / f"{token}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    if it.get("data"):
        (PENDING / f"{token}.bin").write_bytes(it["data"])
    return token


class ConfirmItem(BaseModel):
    token: str
    action: str                       # skip / version / force


class ConfirmIn(BaseModel):
    items: list[ConfirmItem]
    doc_type: str = "auto"
    line: str = ""
    source: str = ""


@router.post("/import/confirm")
def import_confirm(body: ConfirmIn, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    _target(c)
    added, skipped = [], 0
    for x in body.items:
        if not re.fullmatch(r"[0-9a-f]{24}", x.token or ""):
            continue
        jp, bp = PENDING / f"{x.token}.json", PENDING / f"{x.token}.bin"
        if not jp.is_file():
            continue
        p = json.loads(jp.read_text(encoding="utf-8"))
        if p.get("user") != c.user.id:
            continue
        try:
            if x.action in ("version", "force"):
                it = {"title": p["title"], "text": p["text"], "filename": p.get("filename"), "meta": p.get("meta") or {},
                      "data": bp.read_bytes() if p.get("has_data") and bp.is_file() else None}
                sup = None
                if x.action == "version":
                    _, hit = _dups(db, c, kb_lib.text_sha(p["text"]), kb_lib.title_norm(p["title"]))
                    sup = hit.id if hit is not None else None
                d = _create(db, c, it, body.doc_type, body.line, body.source, sup)
                db.commit()
                added.append(_brief(d, c))
            else:
                skipped += 1
        finally:
            jp.unlink(missing_ok=True)
            bp.unlink(missing_ok=True)
    if added:
        _audit(db, c, "kb_import_confirm", ",".join(a["code"] for a in added)[:50],
               {"count": len(added), "codes": [a["code"] for a in added]})
    return {"added": added, "skipped": skipped}


# ============================ 数据治理 ============================

@router.get("/governance/gaps")
def gaps(type: str = "", gap: str = "", page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
         db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    q = c.write_filter(db.query(DeptKbDoc))
    if type:
        q = q.filter(DeptKbDoc.doc_type == type)
    rows = [d for d in q.order_by(DeptKbDoc.id.desc()).all() if kb_lib.gaps(d) and (not gap or gap in kb_lib.gaps(d))]
    part = rows[(page - 1) * size: page * size]
    return {"total": len(rows), "all": c.write_filter(db.query(DeptKbDoc)).count(), "items": [{**_row(d, c), "gaps": kb_lib.gaps(d), "filename": d.filename or "",
                                           "date_cands": (d.enrich or {}).get("date_cands", []),
                                           "summary": (d.enrich or {}).get("summary", ""), "head": (d.text or "")[:1200]}
                                          for d in part]}


@router.get("/governance/duplicates")
def duplicates(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    docs = c.write_filter(db.query(DeptKbDoc)).order_by(DeptKbDoc.created_at, DeptKbDoc.id).all()
    by_sha: dict[str, list] = {}
    by_title: dict[str, list] = {}
    for d in docs:
        if d.text_sha:
            by_sha.setdefault(d.text_sha, []).append(d)
        if d.title_norm:
            by_title.setdefault(d.title_norm, []).append(d)
    groups = []

    def linked(ds: list) -> bool:
        ids = {x.id for x in ds}
        return all(x.supersedes_id in ids for x in ds[1:])

    for ds in by_sha.values():
        if len(ds) > 1:
            groups.append({"level": "exact", "linked": linked(ds), "docs": [_brief(x, c) for x in ds]})
    for ds in by_title.values():
        if len(ds) > 1 and len({x.text_sha for x in ds}) > 1:
            groups.append({"level": "same_title", "linked": linked(ds), "docs": [_brief(x, c) for x in ds]})
    return {"groups": groups}


class ResolveIn(BaseModel):
    ids: list[int]
    action: str                       # dedup（保留最早入库，删除其余）/ link（按入库时间建版本链，全部保留）


@router.post("/governance/duplicates/resolve")
def resolve(body: ResolveIn, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    docs = sorted(db.query(DeptKbDoc).filter(DeptKbDoc.id.in_(body.ids)).all(), key=lambda d: (d.created_at, d.id))
    if len(docs) < 2:
        raise HTTPException(400, "至少选择两篇")
    for d in docs:
        _need_write(c, d)
    if body.action == "dedup":
        drop = [d for d in docs[1:] if not d.regulation_id]
        info = [{"code": d.code, "title": d.title} for d in drop]
        _delete_docs(db, drop)
        _audit(db, c, "kb_dedup", docs[0].code, {"keep": docs[0].code, "deleted": info})
        return {"kept": docs[0].code, "deleted": len(info)}
    if body.action == "link":
        for prev, cur in zip(docs, docs[1:]):
            cur.supersedes_id = prev.id
        db.commit()
        _audit(db, c, "kb_link_versions", docs[-1].code, {"chain": [d.code for d in docs]})
        return {"chain": [d.code for d in docs]}
    raise HTTPException(400, "未知操作")


@router.get("/governance/audit")
def audit(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    rows = (db.query(AuditLog).filter(AuditLog.resource_type == "kb").order_by(AuditLog.id.desc()).limit(200).all())
    return {"items": [{"id": r.id, "time": _local(r.created_at), "user": r.username, "action": r.action,
                       "target": r.resource_id, "detail": r.detail or {}} for r in rows]}


@router.post("/governance/retag-all")
def retag_all(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    if not (c.manage_public or c.manage_dept):
        raise HTTPException(403, "当前账号只能查看知识库")
    docs = c.write_filter(db.query(DeptKbDoc)).all()
    amap = _alias_map(db, None if c.manage_public else c.dept.id)
    for d in docs:
        kb_lib.enrich_doc(d)
        kb_lib.tag_aliases_apply(d, amap)
    db.commit()
    _audit(db, c, "kb_retag_all", "", {"count": len(docs)})
    return {"count": len(docs)}


class TagOp(BaseModel):
    tag: str
    new: str = ""                     # 空 = 从所有文档移除该标签（不删文档）


def _own_dept(c: Ctx) -> int | None:
    """当前账号维护的归属：平台管理员 → 公共库（None）；部门业务账号 → 本部门。"""
    if not (c.manage_public or c.manage_dept):
        raise HTTPException(403, "当前账号只能查看知识库")
    return None if c.manage_public else c.dept.id


def _alias_q(db: Session, dept_id: int | None):
    q = db.query(KbTagAlias)
    return q.filter(KbTagAlias.dept_id.is_(None)) if dept_id is None else q.filter(KbTagAlias.dept_id == dept_id)


def _alias_map(db: Session, dept_id: int | None) -> dict[str, str]:
    """标签别名只作用于同一归属：公共库的别名管公共文档，部门的别名管本部门资料。"""
    return {a.alias: a.canonical for a in _alias_q(db, dept_id).all() if a.alias != a.canonical}


@router.post("/tags/rename")
def rename_tag(body: TagOp, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """标签规范化：改名（改成已有标签即合并）或从文档移除（不删文档）。改名会留下别名，以后新导入、重新打标自动套用。"""
    own = _own_dept(c)
    old, new = body.tag.strip(), body.new.strip()[:30]
    if not old:
        raise HTTPException(400, "请指定标签")
    if new == old:
        raise HTTPException(400, "新旧标签相同")
    docs = [d for d in c.write_filter(db.query(DeptKbDoc)).filter(DeptKbDoc.tags_text.ilike(f"%|{old}|%")).all()
            if old in (d.tags or [])]
    for d in docs:
        tags = [new if t == old else t for t in d.tags or []] if new else [t for t in d.tags or [] if t != old]
        _set_tags(d, list(dict.fromkeys(t for t in tags if t)))
        d.updated_at = datetime.utcnow()
    if new:
        for a in _alias_q(db, own).filter(KbTagAlias.canonical == old).all():
            a.canonical = new                          # 旧别名跟着指向新的规范名
        hit = _alias_q(db, own).filter(KbTagAlias.alias == old).first()
        if hit is not None:
            hit.canonical = new
        else:
            db.add(KbTagAlias(alias=old[:30], canonical=new, created_by=(c.user.real_name or c.user.username)[:64]))
        for a in _alias_q(db, own).filter(KbTagAlias.alias == new).all():
            db.delete(a)                               # 规范名本身不再是别名，避免来回改名成环
    db.commit()
    _audit(db, c, "kb_tag_rename" if new else "kb_tag_remove", old, {"from": old, "to": new, "count": len(docs)})
    return {"count": len(docs)}


@router.get("/tags/stats")
def tag_stats(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """标签治理：每个标签的关联文档、点击热度、人工确认篇数，以及已生效的别名。"""
    n, man = Counter(), Counter()
    for tags, tm in db.query(DeptKbDoc.tags, DeptKbDoc.tags_manual).all():
        tags = tags or []
        n.update(tags)
        man.update(t for t in (tm or {}).get("add") or [] if t in tags)
    clicks = _clicks(db)
    rows = db.query(KbTagAlias).order_by(KbTagAlias.created_at.desc()).all()
    return {"tags": [{"tag": t, "n": v, "clicks": clicks.get(t, 0), "manual": man.get(t, 0)}
                     for t, v in sorted(n.items(), key=lambda x: (-x[1], x[0]))],
            "aliases": [{"id": a.id, "alias": a.alias, "canonical": a.canonical, "scope": "公共" if a.dept_id is None else "本部门",
                         "writable": (a.dept_id is None and c.manage_public) or (a.dept_id is not None and c.manage_dept),
                         "by": a.created_by or "", "created_at": _local(a.created_at)} for a in rows]}


@router.delete("/tags/aliases/{aid}")
def delete_alias(aid: int, db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    own = _own_dept(c)
    a = _alias_q(db, own).filter(KbTagAlias.id == aid).first()
    if a is None:
        raise HTTPException(404, "别名不存在或不归你维护")
    info = {"alias": a.alias, "canonical": a.canonical}
    db.delete(a)
    db.commit()
    _audit(db, c, "kb_alias_delete", info["alias"], info)
    return {"ok": True}


# ============================ 设置：检索字段重建、数据导出 ============================

EXPORT_COLS = ["编号", "标题", "栏目", "归属", "条线", "来源", "形成日期", "状态", "标签", "字数", "入库时间", "上传人"]


@router.get("/export")
def export(fmt: str = "csv", scope: str = "", db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """按数据契约导出元数据（不含正文），供系统对接：只导出当前账号看得到的条目，写审计。"""
    _own_dept(c)
    q = _search(db, "", "", "", "", "", scope).options(load_only(
        DeptKbDoc.code, DeptKbDoc.title, DeptKbDoc.doc_type, DeptKbDoc.dept_id, DeptKbDoc.line, DeptKbDoc.source,
        DeptKbDoc.issue_date, DeptKbDoc.status, DeptKbDoc.tags, DeptKbDoc.chars, DeptKbDoc.created_at,
        DeptKbDoc.uploader_name))
    rows = [dict(zip(EXPORT_COLS, [d.code or "", d.title or "", d.doc_type or "", "公共" if d.dept_id is None else "本部门",
                                   d.line or "", d.source or "", d.issue_date or "", d.status or "", "、".join(d.tags or []),
                                   d.chars or 0, _local(d.created_at), d.uploader_name or ""]))
            for d in q.order_by(DeptKbDoc.code).all()]
    _audit(db, c, "kb_export", fmt, {"count": len(rows), "scope": scope or "全部可见"})
    stamp = datetime.now().strftime("%Y%m%d")
    if fmt == "json":
        body = json.dumps({"columns": EXPORT_COLS, "rows": rows}, ensure_ascii=False, indent=1).encode("utf-8")
        name, media = f"知识库导出_{stamp}.json", "application/json"
    else:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=EXPORT_COLS)
        w.writeheader()
        w.writerows(rows)
        body, name, media = ("﻿" + buf.getvalue()).encode("utf-8"), f"知识库导出_{stamp}.csv", "text/csv"
    return Response(content=body, media_type=f"{media}; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"kb_export.{fmt if fmt == 'json' else 'csv'}\"; "
                                                    f"filename*=UTF-8''{quote(name)}"})


@router.post("/reindex")
def reindex(db: Session = Depends(get_db), c: Ctx = Depends(_ctx)):
    """重建检索字段：标签检索串、查重指纹、标题规范化、字数与质检状态（平台管理员另刷新法规栏目映射）。"""
    _own_dept(c)
    mirror = None
    if c.manage_public:
        s = SessionLocal()
        try:
            mirror = kb_lib.mirror_regulations(s, force=True)
        except Exception:                      # noqa: BLE001
            s.rollback()
            log.exception("kb regulation mirror failed")
        finally:
            s.close()
    docs = c.write_filter(db.query(DeptKbDoc)).all()
    for d in docs:
        kb_lib.apply_tags(d, list(d.tags or []))
        d.text_sha = kb_lib.text_sha(d.text or "")
        d.title_norm = kb_lib.title_norm(d.title or "")
        d.chars = len(d.text or "")
        d.status = kb_lib.quality(d)
    db.commit()
    _audit(db, c, "kb_reindex", "", {"count": len(docs)})
    return {"count": len(docs), "mirror": mirror}


def _audit(db: Session, c: Ctx, action: str, target, detail: dict) -> None:
    write_log(db, user_id=c.user.id, username=c.user.username, action=action, resource_type="kb",
              resource_id=str(target)[:50], detail=detail)
