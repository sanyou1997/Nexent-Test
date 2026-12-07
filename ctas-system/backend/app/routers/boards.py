"""业务板块辅助工具（2026-12，按客户 11 个板块补齐；规则引擎在 app/board_lib.py，大模型推理在页面上走部门智能体）。

- 智慧办案：线索研判（/api/clue）、廉政档案画像（/api/integrity）、办案台账与统计（/api/case-ledger）
- 智慧信访：要素抽取 / 重复关联比对 / 受理质检 / 信访材料库（/api/petition）
- 智慧案管：线索台账校验 / 程序时限 / 质量评查清单 / 统计看板 / 纪法条款对照（/api/case-mgmt）
- 智慧党风：报表勾稽与口径校验 / 监督清单、谈话提纲、通报草稿 / 四风问题台账（/api/conduct）
- 智慧巡察：调阅资料目录与检索（命中到页 / 行）/ 谈话要点 / 问题底稿 / 问题—条款—定性 / 四个聚焦报告 /
  历史问题比对 / 巡察台账（/api/inspection）

数据都按部门隔离（tenancy 统一过滤、新建自动归属）；结论只作提示：不自动合并、不审批、不定性。
各板块都可导入 Word / PDF / 文本材料（/parse），导入并保存的内容落在本部门。
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import board_lib as B
from app.audit import write_log
from app.database import get_db
from app.deps import get_current_user
from app.kb_lib import PERSON_RE
from app.models import (Alert, Case, ConductCase, Inspection, InspectionDoc, InspectionFinding, Petition,
                        PersonArchive, PersonRelation, PlatformMeta, User)

MAX_MB = 30
TEXT_EXTS = {".docx", ".pdf", ".txt", ".md"}
IMG_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}


class TextIn(BaseModel):
    text: str = ""


def _writer(user: User) -> None:
    if user.role == "leader":
        raise HTTPException(403, "当前账号只读")


def _d(v) -> str:
    return v.isoformat()[:19] if isinstance(v, (datetime, date)) else (v or "")


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


async def _read(file: UploadFile, exts: set[str]) -> tuple[str, bytes]:
    name = Path(file.filename or "").name
    ext = Path(name).suffix.lower()
    if ext not in exts:
        raise HTTPException(400, f"不支持的文件类型 {ext or '（无扩展名）'}，支持：{'、'.join(sorted(exts))}")
    data = await file.read()
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(400, f"文件超过 {MAX_MB}MB")
    if not data:
        raise HTTPException(400, "文件为空")
    return name, data


def _doc_text(name: str, data: bytes) -> str:
    ext = Path(name).suffix.lower()
    if ext in (".txt", ".md"):
        return _decode(data)
    if ext in IMG_EXTS:
        from app.routers.ocr import ocr_image_detail
        items, _, _ = ocr_image_detail(data)
        return "\n".join(x.get("text", "") for x in items)
    from app.report_extract import extract_text
    try:
        return extract_text(data, name).get("text", "")
    except ValueError as e:
        raise HTTPException(400, str(e))


def _table(name: str, data: bytes) -> tuple[list[str], list[list]]:
    """读表格第一张有内容的工作表：返回（表头, 数据行）。"""
    if name.lower().endswith(".csv"):
        rows = [r for r in csv.reader(io.StringIO(_decode(data))) if any(str(c).strip() for c in r)]
    else:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            rows = []
            for ws in wb.worksheets:
                rows = [list(r) for r in ws.iter_rows(values_only=True) if any(c not in (None, "") for c in r)]
                if rows:
                    break
        finally:
            wb.close()
    if not rows:
        raise HTTPException(400, "表格是空的")
    header = [str(c or "").strip() for c in rows[0]]
    return header, [[("" if c is None else c) for c in r] for r in rows[1:2001]]


def _seq(db: Session, prefix: str) -> str:
    """全局流水号：前缀 + 日期 + 3 位序号（如 XF20261206001），各部门共用计数，避免撞号。"""
    day = datetime.now().strftime("%Y%m%d")
    key = f"seq:{prefix}{day}"
    row = db.query(PlatformMeta).filter(PlatformMeta.key == key).with_for_update().first()
    if row is None:
        row = PlatformMeta(key=key, value="0", updated_at=datetime.utcnow())
        db.add(row)
        db.flush()
    n = int(row.value or 0) + 1
    row.value, row.updated_at = str(n), datetime.utcnow()
    return f"{prefix}{day}{n:03d}"


def _laws(db: Session, text: str, k: int = 5) -> list[dict]:
    try:
        from app.rag import retrieve
        res = retrieve.retrieve(db, (text or "")[:300], top_k=k)
        return [{"regulation": h["regulation"], "article_no": h["article_no"], "content": h["content"][:240],
                 "score": h["score"], "status": h["status"]} for h in res.get("hits", [])]
    except Exception:                       # noqa: BLE001 —— 检索不可用不影响规则结论
        return []


def _add_parse(router: APIRouter) -> None:
    @router.post("/parse")
    async def parse(file: UploadFile = File(...), user: User = Depends(get_current_user)):
        """导入材料（Word / PDF / 文本 / 图片）取正文，供本页面分析或保存。"""
        name, data = await _read(file, TEXT_EXTS | IMG_EXTS)
        text = _doc_text(name, data).strip()
        if not text:
            raise HTTPException(400, "没有取到文字（扫描件请先用「材料识别」识别）")
        return {"name": name, "text": text[:200000], "chars": len(text)}


def _page(q, page: int, size: int):
    total = q.count()
    return total, q.offset((max(page, 1) - 1) * size).limit(size).all()


# ============================ 智慧办案：线索研判 ============================

clue = APIRouter(prefix="/api/clue", tags=["线索研判"])
_add_parse(clue)


@clue.post("/analyze")
def clue_analyze(data: TextIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if len((data.text or "").strip()) < 10:
        raise HTTPException(400, "请粘贴或导入线索材料（至少 10 个字）")
    res = B.clue_analysis(data.text)
    res["regulations"] = _laws(db, " ".join(t["type"] for t in res["problem_types"]) + " " + data.text[:200])
    # 本部门已有的关联记录：同名被反映人
    names = res["elements"]["被反映人"]
    rel = []
    if names:
        for c in db.query(Case).filter(Case.subject.in_(names)).limit(20).all():
            rel.append({"kind": "案件线索", "code": c.code, "title": c.title or c.content[:40], "status": c.status})
        for p in db.query(Petition).filter(or_(*[Petition.content.contains(n) for n in names])).limit(20).all():
            rel.append({"kind": "信访件", "code": p.code, "title": p.content[:40], "status": p.status})
    res["related"] = rel
    return res


# ============================ 智慧办案：廉政档案画像 ============================

integrity = APIRouter(prefix="/api/integrity", tags=["廉政档案画像"])
LEVEL_W = {"高": 20, "中": 10, "低": 5, "提示": 2}


def _names_in(text: str) -> list[str]:
    return list(dict.fromkeys(PERSON_RE.findall(text or "")))


def _collect(db: Session) -> dict[str, dict]:
    people: dict[str, dict] = {}

    def hit(name, kind, unit=""):
        if not name:
            return
        p = people.setdefault(name, {"name": name, "unit": "", "counts": Counter()})
        p["counts"][kind] += 1
        p["unit"] = p["unit"] or unit
    for a in db.query(PersonArchive).all():
        people.setdefault(a.person, {"name": a.person, "unit": a.unit or "", "counts": Counter()})["archive"] = True
    for c in db.query(Case).all():
        hit(c.subject, "案件线索", c.unit)
    for c in db.query(ConductCase).all():
        hit(c.subject, "四风问题", c.unit)
    for p in db.query(Petition).all():
        for n in _names_in(p.content)[:2]:
            hit(n, "信访举报")
    for a in db.query(Alert).all():
        for n in _names_in(a.title)[:1]:
            hit(n, "监督预警")
    for r in db.query(PersonRelation).all():
        people.setdefault(r.person, {"name": r.person, "unit": "", "counts": Counter()})
    return people


def _score(counts: Counter, alerts: list[Alert] | None = None, extra: int = 0) -> tuple[int, str]:
    s = counts.get("案件线索", 0) * 25 + counts.get("四风问题", 0) * 15 + counts.get("信访举报", 0) * 10 + extra
    if alerts is not None:
        s += sum(LEVEL_W.get(a.level, 5) for a in alerts)
    else:
        s += counts.get("监督预警", 0) * 10
    s = min(100, s)
    return s, ("高" if s >= 60 else "中" if s >= 30 else "低")


@integrity.get("/persons")
def persons(q: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    out = []
    for p in _collect(db).values():
        if q and q not in p["name"] and q not in (p["unit"] or ""):
            continue
        s, lv = _score(p["counts"])
        out.append({"name": p["name"], "unit": p["unit"], "counts": dict(p["counts"]), "archive": p.get("archive", False),
                    "score": s, "level": lv})
    out.sort(key=lambda x: (-x["score"], x["name"]))
    return out[:300]


@integrity.get("/profile")
def profile(name: str = Query(..., min_length=1), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    arc = db.query(PersonArchive).filter(PersonArchive.person == name).first()
    rels = db.query(PersonRelation).filter(or_(PersonRelation.person == name, PersonRelation.related_name == name)).all()
    cases = db.query(Case).filter(Case.subject == name).all()
    conduct = db.query(ConductCase).filter(ConductCase.subject == name).all()
    pets = db.query(Petition).filter(Petition.content.contains(name)).order_by(Petition.id.desc()).limit(30).all()
    alerts = db.query(Alert).filter(Alert.title.contains(name)).all()
    counts = Counter({"案件线索": len(cases), "四风问题": len(conduct), "信访举报": len(pets)})
    flagged = {c.subject for c in db.query(Case.subject).all()} | {c.subject for c in db.query(ConductCase.subject).all()}
    risky = [r for r in rels if (r.related_name if r.person == name else r.person) in flagged]
    s, lv = _score(counts, alerts, extra=10 * len(risky))
    tags = []
    for c in cases:
        if c.problem_type and c.problem_type not in tags:
            tags.append(c.problem_type)
    for c in conduct:
        if c.category and c.category not in tags:
            tags.append(c.category)
    if len(pets) >= 2:
        tags.append("多次被举报")
    if risky:
        tags.append("社交圈涉及问题人员")
    unit = (arc.unit if arc else "") or next((c.unit for c in cases + conduct if c.unit), "")
    nodes = [{"id": name, "name": name, "cat": "本人", "value": s}]
    edges = []
    seen = {name}

    def node(nid, label, cat):
        if nid not in seen:
            seen.add(nid)
            nodes.append({"id": nid, "name": label, "cat": cat})
    for r in rels:
        other = r.related_name if r.person == name else r.person
        node(other, other, "问题人员" if other in flagged else "关系人")
        edges.append({"source": name, "target": other, "label": r.relation_type})
    for c in cases:
        node(f"case:{c.id}", c.code, "案件线索")
        edges.append({"source": name, "target": f"case:{c.id}", "label": c.status})
    for c in conduct:
        node(f"conduct:{c.id}", c.code, "四风问题")
        edges.append({"source": name, "target": f"conduct:{c.id}", "label": c.category})
    for p in pets[:8]:
        node(f"pet:{p.id}", p.code, "信访举报")
        edges.append({"source": name, "target": f"pet:{p.id}", "label": p.channel})
    for a in alerts[:8]:
        node(f"alert:{a.id}", a.source or "预警", "监督预警")
        edges.append({"source": name, "target": f"alert:{a.id}", "label": a.level})
    timeline = sorted(
        [{"date": _d(c.created_at)[:10], "kind": "案件线索", "text": f"{c.code} {c.title or c.content[:30]}（{c.status}）"} for c in cases]
        + [{"date": _d(c.created_at)[:10], "kind": "四风问题", "text": f"{c.code} {c.title or c.category}（{c.status}）"} for c in conduct]
        + [{"date": _d(p.created_at)[:10], "kind": "信访举报", "text": f"{p.code} {p.content[:40]}"} for p in pets]
        + [{"date": _d(a.created_at)[:10], "kind": "监督预警", "text": f"{a.title}（{a.level}）"} for a in alerts],
        key=lambda x: x["date"], reverse=True)
    return {
        "name": name, "unit": unit, "score": s, "level": lv, "tags": tags,
        "archive": {k: getattr(arc, k) for k in ("unit", "post", "rank", "org_notes", "personal_report", "remark")} if arc else None,
        "relations": [{"id": r.id, "person": r.person, "related_name": r.related_name, "relation_type": r.relation_type,
                       "note": r.note, "source": r.source, "flagged": (r.related_name if r.person == name else r.person) in flagged}
                      for r in rels],
        "counts": dict(counts) | {"监督预警": len(alerts)},
        "timeline": timeline[:60], "graph": {"nodes": nodes, "edges": edges},
    }


class ArchiveIn(BaseModel):
    person: str
    unit: str = ""
    post: str = ""
    rank: str = ""
    org_notes: str = ""
    personal_report: str = ""
    remark: str = ""


@integrity.put("/archive")
def save_archive(data: ArchiveIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _writer(user)
    name = data.person.strip()
    if not name:
        raise HTTPException(400, "请填写姓名")
    arc = db.query(PersonArchive).filter(PersonArchive.person == name).first()
    if arc is None:
        arc = PersonArchive(person=name)
        db.add(arc)
    for k in ("unit", "post", "rank", "org_notes", "personal_report", "remark"):
        setattr(arc, k, getattr(data, k))
    arc.updated_by = user.id
    db.commit()
    write_log(db, user.id, user.username, "保存廉政档案", "integrity", name)
    return {"ok": True}


class RelationIn(BaseModel):
    person: str
    related_name: str
    relation_type: str = "其他"
    note: str = ""


@integrity.post("/relations")
def add_relation(data: RelationIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _writer(user)
    if not data.person.strip() or not data.related_name.strip():
        raise HTTPException(400, "请填写双方姓名")
    r = PersonRelation(person=data.person.strip(), related_name=data.related_name.strip(),
                       relation_type=data.relation_type or "其他", note=data.note, source="手工录入", created_by=user.id)
    db.add(r)
    db.commit()
    return {"id": r.id}


@integrity.delete("/relations/{rid}")
def del_relation(rid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _writer(user)
    r = db.get(PersonRelation, rid)
    if r is None:
        raise HTTPException(404, "关系不存在")
    db.delete(r)
    db.commit()
    return {"ok": True}


# ============================ 智慧办案：办案台账与统计 ============================

ledger = APIRouter(prefix="/api/case-ledger", tags=["办案台账与统计"])
DONE = ("已处置", "已了结", "已结案", "已办结")


def _case_row(c: Case) -> dict:
    return {"id": c.id, "code": c.code, "source": c.source, "subject": c.subject, "unit": c.unit, "title": c.title,
            "content": (c.content or "")[:200], "problem_type": c.problem_type, "urgency": c.urgency, "status": c.status,
            "disposition": c.disposition, "created_at": _d(c.created_at), "due_at": _d(c.due_at),
            "overdue": bool(c.due_at and c.due_at < datetime.utcnow() and c.status not in DONE)}


def _case_stats(db: Session) -> dict:
    rows = db.query(Case).all()
    now = datetime.utcnow()
    months = Counter(c.created_at.strftime("%Y-%m") for c in rows if c.created_at)
    last = [(now.replace(day=1) - timedelta(days=30 * i)).strftime("%Y-%m") for i in range(11, -1, -1)]
    return {
        "total": len(rows),
        "status": Counter(c.status or "未填" for c in rows).most_common(),
        "problem_type": Counter(c.problem_type or "未填" for c in rows).most_common(),
        "source": Counter(c.source or "未填" for c in rows).most_common(),
        "disposition": Counter(c.disposition or "未处置" for c in rows).most_common(),
        "monthly": [[m, months.get(m, 0)] for m in last],
        "overdue": [_case_row(c) for c in rows if c.due_at and c.due_at < now and c.status not in DONE],
    }


@ledger.get("")
def list_cases(q: str = "", status: str = "", page: int = 1, size: int = 20,
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    qq = db.query(Case)
    if q:
        qq = qq.filter(or_(Case.code.contains(q), Case.subject.contains(q), Case.unit.contains(q), Case.title.contains(q),
                           Case.content.contains(q)))
    if status:
        qq = qq.filter(Case.status == status)
    total, rows = _page(qq.order_by(Case.id.desc()), page, min(size, 100))
    return {"total": total, "items": [_case_row(c) for c in rows]}


@ledger.get("/stats")
def case_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _case_stats(db)


# ============================ 智慧信访 ============================

petition = APIRouter(prefix="/api/petition", tags=["智慧信访"])
_add_parse(petition)


def _el_public(el: dict) -> dict:
    out = {k: v for k, v in el.items() if not k.startswith("_")}
    out["persons"] = el.get("_persons", [])
    out["matters"] = el.get("_matters", [])
    return out


@petition.post("/extract")
def pet_extract(data: TextIn, user: User = Depends(get_current_user)):
    if not (data.text or "").strip():
        raise HTTPException(400, "请粘贴或导入信访材料")
    return _el_public(B.extract_elements(data.text))


@petition.post("/qc")
def pet_qc(data: TextIn, user: User = Depends(get_current_user)):
    if not (data.text or "").strip():
        raise HTTPException(400, "请粘贴或导入信访材料")
    el = B.extract_elements(data.text)
    return {**B.quality_check(data.text, el), "elements": _el_public(el)}


class DupIn(BaseModel):
    text: str = ""
    exclude_id: int | None = None


@petition.post("/dup")
def pet_dup(data: DupIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not (data.text or "").strip():
        raise HTTPException(400, "请粘贴或导入信访材料")
    el = B.extract_elements(data.text)
    out = []
    for p in db.query(Petition).order_by(Petition.id.desc()).limit(2000).all():
        if p.id == data.exclude_id:
            continue
        r = B.compare(data.text, el, p.content, B.extract_elements(p.content))
        if r["level"]:
            out.append({"id": p.id, "code": p.code, "channel": p.channel, "status": p.status,
                        "created_at": _d(p.created_at), "content": p.content[:160], **r})
    out.sort(key=lambda x: (x["level"] != "疑似重复", -len(x["hit_dims"]), -x["text_sim"]))
    return {"elements": _el_public(el), "items": out[:30],
            "note": "只提示疑似重复 / 关联，不自动合并；是否并件由承办人核实后决定。"}


def _pet_row(p: Petition) -> dict:
    el = p.elements if isinstance(p.elements, dict) else {}
    return {"id": p.id, "code": p.code, "channel": p.channel, "status": p.status, "petitioner": p.petitioner,
            "petitioner_type": p.petitioner_type, "content": p.content, "created_at": _d(p.created_at),
            "persons": el.get("被反映人") or _names_in(p.content)[:3], "matters": el.get("事项") or []}


@petition.get("/items")
def pet_items(q: str = "", page: int = 1, size: int = 20, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    qq = db.query(Petition)
    if q:
        qq = qq.filter(or_(Petition.code.contains(q), Petition.content.contains(q)))
    total, rows = _page(qq.order_by(Petition.id.desc()), page, min(size, 100))
    return {"total": total, "items": [_pet_row(p) for p in rows]}


@petition.get("/stats")
def pet_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.query(Petition).all()
    types = Counter()
    for p in rows:
        el = p.elements if isinstance(p.elements, dict) and p.elements.get("事项") else B.extract_elements(p.content)
        for t in el.get("事项") or ["未识别"]:
            types[t] += 1
    return {"total": len(rows), "channel": Counter(p.channel or "未填" for p in rows).most_common(),
            "status": Counter(p.status or "未填" for p in rows).most_common(), "types": types.most_common()}


class PetIn(BaseModel):
    content: str
    channel: str = "来信"
    petitioner: str = "匿名"
    source_name: str = ""


@petition.post("/items")
def pet_save(data: PetIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """保存进本部门信访材料库（落盘），同时记下抽取的要素。"""
    _writer(user)
    text = (data.content or "").strip()
    if len(text) < 10:
        raise HTTPException(400, "材料内容太短")
    el = B.extract_elements(text)
    p = Petition(code=_seq(db, "XF"), content=text[:20000], channel=data.channel or "来信",
                 petitioner=(data.petitioner or "匿名")[:50], status="已抽取", petitioner_type=el["举报方式"],
                 elements={k: v for k, v in el.items() if not k.startswith("_")}, labels=el["事项"],
                 file_name=(data.source_name or "")[:200], created_by=user.id)
    db.add(p)
    db.commit()
    write_log(db, user.id, user.username, "信访材料入库", "petition", p.code)
    return _pet_row(p)


@petition.delete("/items/{pid}")
def pet_delete(pid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _writer(user)
    p = db.get(Petition, pid)
    if p is None:
        raise HTTPException(404, "信访件不存在")
    code = p.code
    db.delete(p)
    db.commit()
    write_log(db, user.id, user.username, "删除信访材料", "petition", code)
    return {"ok": True}


# ============================ 智慧案管 ============================

casemgmt = APIRouter(prefix="/api/case-mgmt", tags=["智慧案管"])
_add_parse(casemgmt)

_COLS = {"code": ("线索编号", "编号", "案号", "code"), "subject": ("被反映人", "姓名", "被举报人"),
         "unit": ("单位", "工作单位", "单位职务", "单位/职务"), "title": ("案由", "标题", "问题概要", "主要问题"),
         "content": ("反映内容", "内容", "问题线索", "主要内容"), "source": ("线索来源", "来源"),
         "problem_type": ("问题类型", "类型", "问题类别"), "created": ("登记日期", "受理日期", "收到日期", "日期")}


@casemgmt.get("/clue-check")
def clue_check(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = [{"code": c.code, "subject": c.subject, "unit": c.unit, "title": c.title, "content": c.content,
             "source": c.source, "problem_type": c.problem_type, "created": _d(c.created_at)[:10]}
            for c in db.query(Case).order_by(Case.id).all()]
    return B.ledger_check(rows)


@casemgmt.post("/clue-check/upload")
async def clue_check_upload(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    name, data = await _read(file, {".xlsx", ".csv"})
    header, rows = _table(name, data)
    idx = {k: next((i for i, h in enumerate(header) if h in names), -1) for k, names in _COLS.items()}
    if idx["code"] < 0 and idx["subject"] < 0:
        raise HTTPException(400, "表头里没有「线索编号」或「被反映人」列，请按模板整理")
    items = []
    for r in rows:
        it = {k: (str(r[i]).strip() if 0 <= i < len(r) and r[i] not in (None, "") else "") for k, i in idx.items()}
        if isinstance(it["created"], str) and re.match(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}", it["created"]):
            y, m, d = re.split(r"[-/.]", it["created"][:10])[:3]
            it["created"] = f"{int(y):04d}-{int(m):02d}-{int(d[:2]):02d}"
        items.append(it)
    return {"name": name, **B.ledger_check(items)}


@casemgmt.get("/deadlines")
def deadlines(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    today = B.today()
    out = []
    for c in db.query(Case).all():
        ref = {"case_id": c.id, "code": c.code, "subject": c.subject, "status": c.status}
        if c.created_at:
            out.append(B.deadline_item("clue", c.created_at.date(), today,
                                       done=c.status not in ("待研判", "") or bool(c.disposition), ref=ref))
        letter = (c.extras or {}).get("letter_at") if isinstance(c.extras, dict) else None
        if "函询" in (c.disposition or "") or letter:
            start = B._to_date(str(letter)[:10]) if letter else (c.created_at.date() if c.created_at else today)
            out.append(B.deadline_item("letter", start, today, done=c.status in DONE, ref=ref))
        if c.chuhe_at:
            out.append(B.deadline_item("chuhe", c.chuhe_at.date(), today, done=c.status in ("已立案",) + DONE, ref=ref))
        if c.opened_at:
            out.append(B.deadline_item("review", c.opened_at.date(), today,
                                       done=bool(c.transferred_at) or c.status in DONE, ref=ref))
        if c.liuzhi_start:
            out.append(B.deadline_item("liuzhi", c.liuzhi_start.date(), today, done=bool(c.liuzhi_release_at), ref=ref))
            out.append(B.deadline_item("notify", c.liuzhi_start.date(), today, done=bool(c.liuzhi_notify_at), ref=ref))
    order = {"已超期": 0, "临期": 1, "正常": 2, "已办结": 3}
    out.sort(key=lambda x: (order[x["level"]], x["left_days"]))
    return {"items": out, "rules": B.DEADLINE_RULES, "counts": Counter(x["level"] for x in out),
            "note": "只做提醒、不做审批；工作日只跳过周末，法定节假日和调休未计入，以实际日历为准。"}


class CalcIn(BaseModel):
    rule: str
    start: str


@casemgmt.post("/deadline-calc")
def deadline_calc(data: CalcIn, user: User = Depends(get_current_user)):
    if data.rule not in B.RULE:
        raise HTTPException(400, "未知的时限规则")
    d = B._to_date(data.start[:10])
    if d is None:
        raise HTTPException(400, "起算日期格式应为 YYYY-MM-DD")
    return B.deadline_item(data.rule, d, B.today())


@casemgmt.post("/review")
def review(data: TextIn, user: User = Depends(get_current_user)):
    if len((data.text or "").strip()) < 20:
        raise HTTPException(400, "请粘贴或导入案件材料（审查报告、处分决定等）")
    return B.review_checklist(data.text)


@casemgmt.get("/board")
def board(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    st = _case_stats(db)
    dl = deadlines(db, user)
    st["deadline_counts"] = dl["counts"]
    st["deadline_alerts"] = [x for x in dl["items"] if x["level"] in ("已超期", "临期")][:20]
    return st


@casemgmt.post("/law-compare")
def law_compare(data: TextIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if len((data.text or "").strip()) < 4:
        raise HTTPException(400, "请输入问题事实描述")
    return {"matches": B.match_problem(data.text), "regulations": _laws(db, data.text, 6),
            "note": "条款对照仅供参考，定性量纪以审理意见和集体研究为准。"}


# ============================ 智慧党风 ============================

conduct = APIRouter(prefix="/api/conduct", tags=["智慧党风"])
_add_parse(conduct)

SAMPLE_REPORT = {
    "title": "（示例）2026 年第三季度纠治「四风」问题统计表",
    "header": ["问题类别", "7月", "8月", "9月", "合计", "党纪处分人数", "处分占比%"],
    "rows": [
        ["违规吃喝", 4, 5, 13, 22, 6, 27.3],
        ["违规收送礼品礼金", 3, 2, 2, 7, 3, 42.9],
        ["公车私用", 2, 2, 1, 6, 1, 16.7],
        ["其中：节假日期间", 3, 1, 0, 4, 0, 0],
        ["违规发放津补贴", 1, 1, 1, 3, 4, 133.3],
        ["形式主义官僚主义", 6, 6, 7, 19, 2, 10.5],
        ["合计", 16, 16, 24, 58, 16, 27.6],
    ],
}


class ReportIn(BaseModel):
    header: list[str]
    rows: list[list]
    wave: float = 0.5


@conduct.get("/report-sample")
def report_sample(user: User = Depends(get_current_user)):
    return SAMPLE_REPORT


@conduct.post("/report-check")
def report_check(data: ReportIn, user: User = Depends(get_current_user)):
    if len(data.header) < 2 or not data.rows:
        raise HTTPException(400, "表格至少要有一列项目名和一列数据")
    return B.report_check(data.header, data.rows, max(0.1, min(data.wave, 5)))


@conduct.post("/report-check/upload")
async def report_upload(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    name, data = await _read(file, {".xlsx", ".csv"})
    header, rows = _table(name, data)
    return {"name": name, "header": header, "rows": rows, **B.report_check(header, rows)}


def _conduct_row(c: ConductCase) -> dict:
    return {"id": c.id, "code": c.code, "subject": c.subject, "unit": c.unit, "category": c.category, "title": c.title,
            "content": c.content, "source": c.source, "status": c.status, "exposure": c.exposure,
            "rectify_due": c.rectify_due, "created_at": _d(c.created_at)}


@conduct.get("/ledger")
def conduct_ledger(q: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    qq = db.query(ConductCase)
    if q:
        qq = qq.filter(or_(ConductCase.subject.contains(q), ConductCase.title.contains(q), ConductCase.unit.contains(q),
                           ConductCase.category.contains(q)))
    rows = qq.order_by(ConductCase.id.desc()).limit(500).all()
    allr = db.query(ConductCase).all()
    return {"items": [_conduct_row(c) for c in rows],
            "stats": {"total": len(allr), "category": Counter(c.category or "未填" for c in allr).most_common(),
                      "status": Counter(c.status or "未填" for c in allr).most_common(),
                      "exposed": sum(1 for c in allr if c.exposure == "是")}}


class DraftIn(BaseModel):
    kind: str                    # checklist 监督清单 / outline 谈话提纲 / notice 通报草稿
    ids: list[int] = []
    topic: str = ""


@conduct.post("/draft")
def conduct_draft(data: DraftIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cs = db.query(ConductCase).filter(ConductCase.id.in_(data.ids)).all() if data.ids else []
    topic = data.topic.strip() or (cs[0].category if cs else "纠治「四风」")
    cats = list(dict.fromkeys(c.category for c in cs if c.category)) or [topic]
    if data.kind == "checklist":
        lines = [f"{topic}专项监督清单（草稿）", ""]
        base = [("责任落实", "是否研究部署专项整治、明确责任分工"), ("制度建设", "公务接待、公车管理、津补贴发放等制度是否健全"),
                ("重点时段", "节假日前后是否开展提醒教育和明察暗访"), ("台账管理", "问题线索、整改情况是否建立台账并动态更新")]
        for i, (k, v) in enumerate(base, 1):
            lines.append(f"{i}. 【{k}】{v}；")
        for j, c in enumerate(cats, len(base) + 1):
            lines.append(f"{j}. 【{c}】核查是否存在{c}问题，调取相关票据、台账、审批单核对；")
        lines += ["", "监督方式：查阅资料、个别谈话、实地抽查、数据比对。", "（草稿，须结合本单位实际修改，经审核后使用。）"]
    elif data.kind == "outline":
        who = cs[0].subject if cs else "谈话对象"
        lines = [f"与{who}的谈话提纲（草稿）", "", "一、谈话目的", f"    了解{topic}相关情况，听取本人说明，提醒教育。",
                 "", "二、谈话要点"]
        qs = ["请介绍本人分管工作和岗位职责。", f"对{topic}相关规定的学习掌握情况。"]
        for c in cs:
            qs.append(f"关于「{c.title or c.content[:30]}」的问题，请说明具体经过、涉及人员和金额。")
        qs += ["是否存在其他需要向组织说明的情况？", "对存在的问题有何认识，下一步如何整改？"]
        lines += [f"    {i}. {q}" for i, q in enumerate(qs, 1)]
        lines += ["", "三、注意事项", "    谈话两人以上进行，做好记录，谈话结束由谈话对象签字确认。", "（草稿，须经审核后使用。）"]
    elif data.kind == "notice":
        lines = [f"关于{topic}典型问题的通报（草稿）", "", "各单位：",
                 "    为进一步严明纪律、深化纠治「四风」，现将近期查处的典型问题通报如下："]
        for i, c in enumerate(cs or [], 1):
            lines.append(f"    {i}. {c.unit or ''}{c.subject or ''}{c.title or c.content[:40]}问题。"
                         f"（处理结果：{'已通报' if c.status == '已通报' else '待写明'}）")
        if not cs:
            lines.append("    （请在左侧勾选要通报的问题。）")
        lines += ["    上述问题，有的发生在重要节点，有的顶风违纪，影响恶劣。各单位要引以为戒，举一反三……",
                  "    一要提高政治站位……二要压实主体责任……三要强化监督检查……", "",
                  "（草稿：事实、处理结果以正式处理决定为准，人名单位按通报范围脱敏，经审核后印发。）"]
    else:
        raise HTTPException(400, "kind 应为 checklist / outline / notice")
    return {"text": "\n".join(lines), "cases": [_conduct_row(c) for c in cs]}


# ============================ 智慧巡察 ============================

inspection = APIRouter(prefix="/api/inspection", tags=["智慧巡察"])
_add_parse(inspection)
DOC_CATS = {
    "会议纪要": ("会议纪要", "会议记录", "党委会", "常委会", "党组会", "议题", "参会人员", "列席"),
    "财务凭证": ("记账凭证", "凭证", "报销", "发票", "付款", "收款", "借方", "贷方", "会计科目", "原始单据"),
    "合同协议": ("合同", "协议", "甲方", "乙方", "违约", "签订"),
    "制度文件": ("制度", "实施细则", "管理办法", "第一条", "第二条", "本办法"),
    "人事资料": ("任免", "考察", "职级", "人事", "花名册", "干部任用", "选拔"),
    "工作报告": ("工作报告", "工作总结", "情况汇报", "情况报告", "述职"),
}
LINES_PER_PAGE = 40


def _classify(name: str, text: str) -> str:
    best, score = "其他", 0
    for cat, words in DOC_CATS.items():
        s = sum((text[:5000].count(w) + 3 * (w in name)) for w in words)
        if s > score:
            best, score = cat, s
    return best


def _pages(name: str, data: bytes) -> list[str]:
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        from app.rag.pdf_extract import extract_pdf
        res = extract_pdf(data, name, return_images=False)
        if res.get("encrypted"):
            raise HTTPException(400, f"{name}：PDF 已加密")
        return [p.get("text") or "" for p in res.get("pages") or []]
    text = _doc_text(name, data)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if ext in IMG_EXTS:
        return ["\n".join(lines)]
    return ["\n".join(lines[i:i + LINES_PER_PAGE]) for i in range(0, max(len(lines), 1), LINES_PER_PAGE)]


def _idoc(d: InspectionDoc) -> dict:
    return {"id": d.id, "name": d.name, "category": d.category, "page_count": d.page_count, "char_count": d.char_count,
            "inspection_id": d.inspection_id, "created_at": _d(d.created_at)}


@inspection.get("/docs")
def idocs(inspection_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(InspectionDoc)
    if inspection_id:
        q = q.filter(InspectionDoc.inspection_id == inspection_id)
    rows = q.order_by(InspectionDoc.id.desc()).all()
    return {"items": [_idoc(d) for d in rows], "catalog": Counter(d.category for d in rows).most_common()}


@inspection.post("/docs")
async def idoc_upload(files: list[UploadFile] = File(...), inspection_id: int | None = None,
                      db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _writer(user)
    if len(files) > 30:
        raise HTTPException(400, "一次最多 30 个文件")
    done, failed = [], []
    for f in files:
        try:
            name, data = await _read(f, TEXT_EXTS | IMG_EXTS)
            pages = _pages(name, data)
            text = "\f".join(pages)
            if not text.strip():
                raise HTTPException(400, "没有取到文字")
            d = InspectionDoc(inspection_id=inspection_id, name=name[:200], category=_classify(name, text), text=text,
                              page_count=len(pages), char_count=len(text), uploaded_by=user.id)
            db.add(d)
            db.commit()
            done.append(_idoc(d))
        except HTTPException as e:
            db.rollback()
            failed.append({"name": f.filename, "error": e.detail})
        except Exception as e:                   # noqa: BLE001
            db.rollback()
            failed.append({"name": f.filename, "error": f"{type(e).__name__}: {str(e)[:120]}"})
    if done:
        write_log(db, user.id, user.username, "导入巡察调阅资料", "inspection", f"{len(done)} 份")
    return {"done": done, "failed": failed}


@inspection.delete("/docs/{did}")
def idoc_delete(did: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _writer(user)
    d = db.get(InspectionDoc, did)
    if d is None:
        raise HTTPException(404, "资料不存在")
    db.delete(d)
    db.commit()
    return {"ok": True}


@inspection.get("/docs/{did}/page/{n}")
def idoc_page(did: int, n: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d = db.get(InspectionDoc, did)
    if d is None:
        raise HTTPException(404, "资料不存在")
    pages = (d.text or "").split("\f")
    if not 1 <= n <= len(pages):
        raise HTTPException(404, "页码超出范围")
    return {**_idoc(d), "page": n, "lines": pages[n - 1].splitlines()}


def _search_docs(db: Session, terms: list[str], limit: int = 200) -> list[dict]:
    terms = [t for t in terms if t]
    if not terms:
        return []
    q = db.query(InspectionDoc).filter(or_(*[InspectionDoc.text.contains(t) for t in terms]))
    hits = []
    for d in q.order_by(InspectionDoc.id.desc()).limit(200).all():
        for pi, page in enumerate((d.text or "").split("\f"), 1):
            for li, line in enumerate(page.splitlines(), 1):
                found = [t for t in terms if t in line]
                if found:
                    hits.append({"doc_id": d.id, "name": d.name, "category": d.category, "page": pi, "line": li,
                                 "text": line.strip()[:200], "terms": found})
                    if len(hits) >= limit:
                        return hits
    return hits


@inspection.get("/search")
def isearch(q: str = Query(..., min_length=1), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    terms = [t for t in re.split(r"\s+", q.strip()) if t][:5]
    hits = _search_docs(db, terms)
    return {"terms": terms, "hits": hits, "docs": len({h["doc_id"] for h in hits})}


@inspection.post("/talk")
def italk(data: TextIn, user: User = Depends(get_current_user)):
    if len((data.text or "").strip()) < 20:
        raise HTTPException(400, "请粘贴或导入谈话记录（可先用「录音转写」转写录音）")
    return B.talk_points(data.text)


class IDraftIn(BaseModel):
    finding_id: int | None = None
    content: str = ""


@inspection.post("/draft")
def idraft(data: IDraftIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    f = db.get(InspectionFinding, data.finding_id) if data.finding_id else None
    content = (data.content or (f.content if f else "")).strip()
    if not content:
        raise HTTPException(400, "请选择问题或填写问题描述")
    m = B.match_problem(content, 3)
    words = list(dict.fromkeys([w for x in m for w in x["hit"]] + re.findall(r"[一-龥]{2,6}", content)[:4]))[:6]
    ev = _search_docs(db, words, 30)
    lines = ["巡察问题底稿（草稿）", "", "一、问题事实", f"    {content}"]
    if f:
        lines.append(f"    （问题类别：{f.category or '未填'}；严重程度：{f.severity or '未填'}）")
    lines += ["", "二、证据索引"]
    if ev:
        lines += [f"    {i}. 《{h['name']}》第 {h['page']} 页第 {h['line']} 行：{h['text'][:60]}" for i, h in enumerate(ev[:10], 1)]
    else:
        lines.append("    （调阅资料中暂未检索到相关内容，请补充导入相关资料或手工填写证据出处。）")
    lines += ["", "三、适用条款与定性参考"]
    if m:
        lines += [f"    {i}. {x['clause']}——{x['nature']}" for i, x in enumerate(m, 1)]
    else:
        lines.append("    （未匹配到常见问题类型，请在「问题—条款—定性」中检索。）")
    lines += ["", "四、巡察组意见", "    （待巡察组集体研究后填写。）", "", "（本底稿为辅助生成，须经人工核实确认后使用。）"]
    return {"text": "\n".join(lines), "evidence": ev, "matches": m}


@inspection.post("/match")
def imatch(data: TextIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if len((data.text or "").strip()) < 2:
        raise HTTPException(400, "请输入问题描述")
    return {"matches": B.match_problem(data.text, 8), "regulations": _laws(db, data.text, 6),
            "note": "匹配结果仅供参考，定性以集体研究和审理意见为准。"}


class ReportGenIn(BaseModel):
    inspection_id: int | None = None
    target: str = ""


@inspection.post("/report")
def ireport(data: ReportGenIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(InspectionFinding)
    insp = db.get(Inspection, data.inspection_id) if data.inspection_id else None
    if insp:
        q = q.filter(InspectionFinding.inspection_id == insp.id)
    fs = [{"content": f.content, "category": f.category, "severity": f.severity} for f in q.all()]
    return B.four_focus(fs, data.target or (insp.target if insp else ""))


@inspection.post("/history")
def ihistory(data: TextIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    text = (data.text or "").strip()
    if len(text) < 4:
        raise HTTPException(400, "请输入要比对的问题描述")
    insp = {i.id: i for i in db.query(Inspection).all()}
    rows = db.query(InspectionFinding).all()
    mine = {x["problem"] for x in B.match_problem(text, 3)}
    out = []
    for f in rows:
        sim = B.text_sim(text, f.content or "")
        same = bool(mine & {x["problem"] for x in B.match_problem(f"{f.category} {f.content}", 3)})
        if sim >= 0.2 or same or (f.category and f.category in text):
            i = insp.get(f.inspection_id)
            out.append({"id": f.id, "content": f.content, "category": f.category, "severity": f.severity,
                        "fix_status": f.fix_status, "fix_effect": f.fix_effect, "sim": sim, "same_type": same,
                        "inspection": f"{i.round_name} · {i.target}" if i else "", "target": i.target if i else "",
                        "date": i.start_date if i else ""})
    out.sort(key=lambda x: (-x["same_type"], -x["sim"]))
    by_target = Counter(x["target"] for x in out if x["target"])
    repeat = [t for t, n in by_target.items() if n >= 2]
    unfixed = [x for x in out if x["fix_status"] != "已销号"]
    return {"items": out[:30], "repeat_targets": repeat, "unfixed": len(unfixed),
            "summary": f"同类问题 {len(out)} 条；反复发生的单位 {len(repeat)} 个；未销号 {len(unfixed)} 条"}


@inspection.get("/ledger")
def iledger(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    fs = db.query(InspectionFinding).all()
    by = {}
    for f in fs:
        by.setdefault(f.inspection_id, []).append({
            "id": f.id, "content": f.content, "category": f.category, "severity": f.severity, "transfer_to": f.transfer_to,
            "fix_status": f.fix_status, "fix_effect": f.fix_effect, "due_at": _d(f.due_at),
            "overdue": bool(f.due_at and f.due_at < datetime.utcnow() and f.fix_status != "已销号")})
    items = [{"id": i.id, "code": i.code, "round_name": i.round_name, "target": i.target, "group_name": i.group_name,
              "start_date": i.start_date, "end_date": i.end_date, "status": i.status, "findings": by.get(i.id, [])}
             for i in db.query(Inspection).order_by(Inspection.id.desc()).all()]
    return {"items": items, "stats": {"inspections": len(items), "findings": len(fs),
                                      "fix_status": Counter(f.fix_status or "未填" for f in fs).most_common(),
                                      "category": Counter(f.category or "未填" for f in fs).most_common()}}


# ============================ 智慧园区：智能体广场 ============================

plaza = APIRouter(prefix="/api/plaza", tags=["智能体广场"])


@plaza.post("/parse")
async def plaza_parse(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    """给广场里的智能体准备材料：Word / PDF / 文本 / 图片取正文，Excel / CSV 转成制表符分隔的文本。"""
    name, data = await _read(file, TEXT_EXTS | IMG_EXTS | {".xlsx", ".csv"})
    if Path(name).suffix.lower() in (".xlsx", ".csv"):
        header, rows = _table(name, data)
        text = "\n".join("\t".join(str(c) for c in r) for r in [header, *rows[:500]])
    else:
        text = _doc_text(name, data).strip()
    if not text:
        raise HTTPException(400, "没有取到文字（扫描件请先用「材料识别」识别）")
    return {"name": name, "text": text[:60000], "chars": len(text)}


routers = (clue, integrity, ledger, petition, casemgmt, conduct, inspection, plaza)
