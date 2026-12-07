"""清风智鉴（知识库）核心：编号、智能标签、分类、指纹查重、质检、法规库映射、批量导入解析、星链云图。

组织方式按客户要求（参照其知识库管理工具）：三个公共栏目「法规 / 理论文章 / 知识参考」+ 条线 / 标签 / 状态 / 形成日期；
归属按平台分部门方式：公共库（dept_id 为空，平台管理员维护、全员只读）+ 本部门库（本部门维护、只对本部门可见）。
数据都在 dept_kb_docs 一张表（models.DeptKbDoc），本部门库的部分同时就是同步进部门 Nexent 租户的「本部门资料库」。

智能标签是初稿：按主题词典在正文里找证据（书名号里的法规名不算主题证据，避免「引用一次就打标」），
人工增删记在 tags_manual，重新打标时保留；日期只给候选，不自动填（质检缺口如实暴露，由人对照原文采纳）。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

TYPES = ["法规", "理论文章", "知识参考", "本部门资料"]
PUBLIC_TYPES = ["法规", "理论文章", "知识参考"]
PREFIX = {"法规": "FG", "理论文章": "LL", "知识参考": "CK", "本部门资料": "BM"}
DEPT_CATEGORIES = ["工作制度", "业务指引", "典型案例", "会议纪要", "培训资料", "其他"]
STATUSES = ["通过", "存疑"]
DOC_EXTS = {".docx", ".pdf", ".txt", ".md"}
SHEET_EXTS = {".csv", ".xlsx"}
ALL_EXTS = DOC_EXTS | SHEET_EXTS | {".zip"}
MAX_CHARS = 300_000
ZIP_MAX_ENTRIES = 2000
ZIP_MAX_BYTES = 300 * 1024 * 1024
SHEET_MAX_ROWS = 5000

# ============================ 主题词典（强特征词计 2 分、一般词计 1 分，≥3 分或标题命中才打标）============================
TOPICS: dict[str, tuple[list[str], list[str]]] = {
    "纪检监察": (["纪检监察机关", "纪律检查委员会", "监察委员会", "国家监委", "中央纪委", "纪委监委", "派驻机构"],
              ["纪检监察", "纪律检查", "监察", "执纪", "监督执纪"]),
    "廉政建设": (["廉洁自律", "廉洁从政", "反腐败斗争", "廉政建设", "廉洁文化", "清廉"],
              ["廉政", "廉洁", "反腐", "腐败"]),
    "八项规定": (["中央八项规定", "八项规定精神", "纠治四风", "违规吃喝", "礼品礼金", "公款吃喝"],
              ["八项规定", "四风", "形式主义", "官僚主义", "享乐主义", "奢靡之风"]),
    "党纪处分": (["纪律处分条例", "严重警告", "撤销党内职务", "留党察看", "开除党籍", "党内警告"],
              ["处分", "党纪", "量纪", "处分决定"]),
    "政务处分": (["政务处分", "政务记过", "政务撤职", "政务警告"], ["记过", "记大过", "降级", "撤职"]),
    "巡视巡察": (["巡视组", "巡察组", "政治巡视", "巡视反馈", "巡察反馈", "巡视整改", "巡察整改"],
              ["巡视", "巡察"]),
    "信访举报": (["信访举报", "检举控告", "举报受理", "控告申诉", "信访工作"], ["信访", "举报", "控告", "检举"]),
    "问题线索": (["问题线索", "线索处置", "谈话函询", "初步核实", "暂存待查", "予以了结"], ["线索"]),
    "审查调查": (["审查调查", "立案审查", "留置措施", "调查取证", "移送起诉"], ["立案", "审查", "调查", "留置"]),
    "案件审理": (["案件审理", "审理工作", "审理报告", "复核申诉"], ["审理", "申诉", "复核"]),
    "党内监督": (["党内监督", "民主生活会", "组织生活会", "四种形态", "两个责任", "主体责任", "监督责任"],
              ["监督", "一岗双责", "民主集中制"]),
    "问责追责": (["问责条例", "严肃问责", "责任追究", "失职失责", "终身问责"], ["问责", "追责"]),
    "全面从严治党": (["全面从严治党", "管党治党", "自我革命", "从严治党"], ["从严"]),
    "思想理论": (["习近平新时代中国特色社会主义思想", "两个确立", "两个维护", "四个意识", "四个自信", "马克思主义"],
              ["理论学习", "思想建设", "政治建设", "意识形态", "理论"]),
    "作风建设": (["作风建设", "工作作风", "调查研究", "为民服务"], ["作风"]),
    "组织人事": (["干部选拔", "干部任用", "选人用人", "干部考核", "领导班子"], ["干部", "选拔", "任用", "公务员"]),
    "基层党建": (["基层党组织", "党支部", "基层党建", "换届选举"], ["基层", "支部", "党建"]),
    "党员管理": (["党员教育", "党员管理", "党组织关系", "党员权利", "党费"], ["党员", "党籍"]),
    "财经纪律": (["财经纪律", "公务接待", "公务用车", "办公用房", "三公经费", "会议费", "差旅费"],
              ["经费", "财务", "预算", "资金", "报销"]),
    "群众利益": (["侵害群众利益", "惠民惠农", "群众身边", "民生领域", "急难愁盼"], ["群众", "民生", "惠民"]),
    "法治建设": (["依规治党", "依法治国", "全面依法治国", "法治思维", "党内法规"], ["法治", "法规制度"]),
    "机构编制": (["机构编制", "编制管理", "机构改革", "领导职数", "职能配置"], ["编制"]),
    "行政执法": (["行政处罚", "行政许可", "行政执法", "行政复议", "行政强制"], ["执法", "处罚"]),
}
_BOOK = re.compile(r"《[^《》]{1,60}》")
LAW_RE = re.compile(r"《([^《》]{2,40}?(?:法|条例|规定|办法|规则|章程|准则|细则|决定|意见|规范|纲要))》")
ORG_RE = re.compile(r"(中共中央纪律检查委员会|中央纪委国家监委|国家监察委员会|中央纪委|国家监委|全国人大常委会|"
                    r"最高人民法院|最高人民检察院|国务院办公厅|国务院|中共中央办公厅|中央办公厅|中央组织部|中央宣传部|"
                    r"中央机构编制委员会|财政部|审计署|[一-龥]{2,6}(?:省|市|县|区)纪委监委|[一-龥]{2,6}(?:省|市|县|区)委)")
_SURNAMES = ("王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈"
             "姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤")
PERSON_RE = re.compile(r"([" + _SURNAMES + r"]某{1,2})")
DATE_RES = (re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"),
            re.compile(r"(?<!\d)(\d{4})[-./](\d{1,2})[-./](\d{1,2})(?!\d)"))
_FW = str.maketrans("０１２３４５６７８９－／．", "0123456789-/.")
_LAW_TITLE = re.compile(r"(条例|规定|办法|规则|准则|细则|章程|规范|决定|意见|通知|法)(（[^）]{0,10}）)?$")


# ============================ 文本工具 ============================

def norm_digits(s: str) -> str:
    return (s or "").translate(_FW)


def text_sha(text: str) -> str:
    t = re.sub(r"\s+", "", text or "")
    return hashlib.sha256(t.encode("utf-8")).hexdigest() if t else ""


def title_norm(title: str) -> str:
    t = re.sub(r"[\s《》〈〉「」『』“”\"'‘’（）()\[\]【】、，,。．.：:；;！!？?·\-—_]+", "", title or "")
    return t.lower()[:200]


def norm_date(s: str) -> str:
    """把各种写法的日期归一成 YYYY-MM-DD；认不出返回空串（不猜）。"""
    s = norm_digits(str(s or "")).strip()
    for rx in DATE_RES:
        m = rx.search(s)
        if m:
            y, mo, d = (int(x) for x in m.groups())
            if 1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                return f"{y:04d}-{mo:02d}-{d:02d}"
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return ""


def date_candidates(text: str, limit: int = 6) -> list[str]:
    t = norm_digits(text or "")
    out: list[str] = []
    for rx in DATE_RES:
        for m in rx.finditer(t):
            d = norm_date(m.group(0))
            if d and d not in out:
                out.append(d)
            if len(out) >= limit:
                return out
    return out


# ============================ 智能标签 ============================

def analyze(title: str, text: str) -> dict:
    """阅读正文按证据打标：返回 {topics:[{tag,score,evidence}], entities, keywords, summary, date_cands}。"""
    body = text or ""
    plain = _BOOK.sub("", body)                     # 书名号里的法规名不当主题证据
    topics = []
    for tag, (strong, weak) in TOPICS.items():
        score, ev = 0, []
        for w in strong:
            c = plain.count(w)
            if c:
                score += 2 * c
                ev.append((w, c))
        for w in weak:
            c = plain.count(w)
            if c:
                score += c
                ev.append((w, c))
        in_title = any(w in (title or "") for w in strong + weak)
        if score >= 3 or (in_title and score >= 1):
            ev.sort(key=lambda x: -x[1])
            topics.append({"tag": tag, "score": score + (6 if in_title else 0), "evidence": [w for w, _ in ev[:4]]})
    topics.sort(key=lambda x: -x["score"])
    topics = topics[:6]
    laws = [n for n, _ in Counter(LAW_RE.findall(body)).most_common(10)]
    orgs = [n for n, _ in Counter(ORG_RE.findall(body)).most_common(8)]
    persons = [n for n, _ in Counter(PERSON_RE.findall(body)).most_common(8)]
    kw = Counter()
    for t in topics:
        for w in t["evidence"]:
            kw[w] += plain.count(w)
    keywords = [w for w, _ in kw.most_common(8)]
    return {"topics": topics, "entities": {"法规": laws, "机构": orgs, "人物": persons},
            "keywords": keywords, "summary": summarize(body, keywords), "date_cands": date_candidates(body)}


def summarize(text: str, keywords: list[str], limit: int = 150) -> str:
    sents = [s.strip() for s in re.split(r"(?<=[。！？!?])\s*|\n+", text or "") if len(s.strip()) >= 12]
    if not sents:
        return (text or "").strip()[:limit]
    picked = [s for s in sents[:60] if any(k in s for k in keywords[:3])][:2] or sents[:2]
    out = "".join(picked)
    return out[:limit] + ("…" if len(out) > limit else "")


def final_tags(auto: list[str], manual: dict | None) -> list[str]:
    manual = manual or {}
    add = [t for t in (manual.get("add") or []) if t]
    remove = set(manual.get("remove") or [])
    out: list[str] = []
    for t in add + list(auto):
        if t and t not in remove and t not in out:
            out.append(t)
    return out[:20]


def apply_tags(doc, tags: list[str]) -> None:
    """写最终标签（JSON 供展示，纯文本供检索）。"""
    doc.tags = list(tags)
    doc.tags_text = "|" + "|".join(tags) + "|" if tags else ""


def classify(title: str, text: str) -> str:
    """公共库自动分栏目：标题像法规（条例 / 规定 / 办法…结尾）→ 法规，否则 → 理论文章；表格行由调用方指定知识参考。"""
    t = re.sub(r"[（(][^）)]{0,12}[）)]$", "", (title or "").strip())
    if _LAW_TITLE.search(t) or re.search(r"^第[一二三四五六七八九十]+条", (text or "").lstrip()[:20]):
        return "法规"
    return "理论文章"


def auto_line(doc_type: str, title: str, topics: list[dict]) -> str:
    if doc_type == "法规":
        if re.search(r"中国共产党|党内|党组|党委|中共中央", title or ""):
            return "党内法规"
        if re.search(r"法$|法（", title or ""):
            return "国家法律"
        if re.search(r"纪检|监察|纪委", title or ""):
            return "纪检监察法规"
        return "规范性文件"
    return topics[0]["tag"] if topics else ""


def gaps(doc) -> list[str]:
    """质检缺口（中文字段名）：数据不全不进入分析，由管理员对照原文补录。"""
    out = []
    if (doc.chars or 0) < 20:
        out.append("正文")
    if not doc.issue_date:
        out.append("形成日期")
    if not (doc.source or "").strip():
        out.append("来源")
    if not (doc.line or "").strip():
        out.append("条线")
    return out


def quality(doc) -> str:
    return "存疑" if (doc.chars or 0) < 20 else "通过"


def enrich_doc(doc, keep_line: bool = True) -> None:
    """（重新）智能分析一篇：写 enrich、tags（保留人工增删）、指纹与质检状态。"""
    a = analyze(doc.title or "", doc.text or "")
    auto = [t["tag"] for t in a["topics"]]
    doc.enrich = {**a, "auto_tags": auto, "analyzed_at": datetime.utcnow().isoformat(timespec="seconds")}
    apply_tags(doc, final_tags(auto, doc.tags_manual))
    doc.text_sha = text_sha(doc.text or "")
    doc.title_norm = title_norm(doc.title or "")
    if not (keep_line and (doc.line or "").strip()):
        doc.line = auto_line(doc.doc_type or "", doc.title or "", a["topics"])
    doc.status = quality(doc)


# ============================ 编号（按类型 + 年份累计，永不复用）============================

def next_code(db, doc_type: str, year: int | None = None) -> str:
    from app.models import PlatformMeta
    prefix = PREFIX.get(doc_type, "QT")
    year = year or datetime.now().year
    key = f"kb_seq:{prefix}-{year}"
    row = db.query(PlatformMeta).filter(PlatformMeta.key == key).with_for_update().first()
    if row is None:
        row = PlatformMeta(key=key, value="0", updated_at=datetime.utcnow())
        db.add(row)
        db.flush()
    n = int(row.value or 0) + 1
    row.value, row.updated_at = str(n), datetime.utcnow()
    return f"KB-{prefix}-{year}-{n:06d}"


# ============================ 法规库 → 「法规」栏目映射（只在系统上下文运行）============================

MIRROR_KEY = "kb_reg_mirror"


def _year(s: str | None) -> int | None:
    m = re.match(r"\s*(\d{4})", norm_digits(s or ""))
    return int(m.group(1)) if m and 1900 <= int(m.group(1)) <= 2100 else None


def _reg_signature(db) -> str:
    from sqlalchemy import func
    from app.models import Regulation, RegulationArticle
    r = db.query(func.count(Regulation.id), func.max(Regulation.id)).execution_options(tenancy_bypass=True).one()
    a = db.query(func.count(RegulationArticle.id), func.max(RegulationArticle.id)).execution_options(tenancy_bypass=True).one()
    st = db.query(Regulation.status, func.count(Regulation.id)).group_by(Regulation.status).execution_options(
        tenancy_bypass=True).all()
    return f"{r[0]}:{r[1]}:{a[0]}:{a[1]}:" + ",".join(f"{k}{v}" for k, v in sorted(st, key=lambda x: str(x[0])))


def mirror_regulations(db, force: bool = False) -> dict:
    """把法规库映射进公共库「法规」栏目：正文 = 全部条文（只在法规库维护），条线 = 法规分类，效力 = 法规库状态。
    已映射的保留人工标签与补录信息；法规库删掉的同步移除。调用方须用不带部门范围的会话（启动或系统任务）。"""
    from app.models import DeptKbDoc, PlatformMeta, Regulation, RegulationArticle
    sig = _reg_signature(db)
    meta = db.get(PlatformMeta, MIRROR_KEY)
    if meta is not None and meta.value == sig and not force:
        return {"changed": False}
    regs = {r.id: r for r in db.query(Regulation).execution_options(tenancy_bypass=True).all()}
    arts: dict[int, list] = {}
    for a in (db.query(RegulationArticle).order_by(RegulationArticle.regulation_id, RegulationArticle.id)
              .execution_options(tenancy_bypass=True).all()):
        arts.setdefault(a.regulation_id, []).append(a)
    have = {d.regulation_id: d for d in db.query(DeptKbDoc).filter(DeptKbDoc.regulation_id.isnot(None))
            .execution_options(tenancy_bypass=True).all()}
    added = updated = removed = 0
    for rid, reg in regs.items():
        parts, chap = [], None
        for a in arts.get(rid, []):
            if a.chapter and a.chapter != chap:
                parts.append(a.chapter)
                chap = a.chapter
            parts.append(f"{a.article_no} {a.content}".strip())
        text = "\n".join(parts)[:MAX_CHARS]
        doc = have.pop(rid, None)
        if doc is None:
            now = datetime.utcnow()
            doc = DeptKbDoc(dept_id=None, regulation_id=rid, doc_type="法规", title=reg.title[:200], category="法规",
                            filename="", stored="", size=0, in_kb=False, uploader_name="法规库",
                            code=next_code(db, "法规", _year(reg.effective_date)),
                            tags_manual={}, created_at=now, updated_at=now)
            db.add(doc)
            added += 1
        elif doc.text_sha == text_sha(text) and doc.title == reg.title[:200] and doc.effect == (reg.status or ""):
            continue
        else:
            updated += 1
        doc.title, doc.text, doc.chars = reg.title[:200], text, len(text)
        doc.effect = reg.status or ""
        doc.line = doc.line or (reg.category or "")
        doc.source = doc.source or (reg.source or "法规库")
        doc.issue_date = doc.issue_date or norm_date(reg.effective_date or "")
        doc.note = f"法规库映射 · {len(arts.get(rid, []))} 条"
        enrich_doc(doc)
        doc.updated_at = datetime.utcnow()
    for doc in have.values():
        db.delete(doc)
        removed += 1
    if meta is None:
        meta = PlatformMeta(key=MIRROR_KEY)
        db.add(meta)
    meta.value, meta.updated_at = sig[:200], datetime.utcnow()
    db.commit()
    return {"changed": True, "added": added, "updated": updated, "removed": removed}


BACKFILL_KEY = "kb_backfill"


def backfill(db) -> int:
    """旧的本部门资料补齐清风智鉴字段（编号、类型、条线、标签、指纹）。系统上下文运行，幂等。"""
    from app.models import DeptKbDoc
    n = 0
    for d in (db.query(DeptKbDoc).filter(DeptKbDoc.dept_id.isnot(None))
              .filter((DeptKbDoc.code.is_(None)) | (DeptKbDoc.code == "")).execution_options(tenancy_bypass=True).all()):
        d.doc_type = "本部门资料"
        d.line = d.line or d.category or "其他"
        d.source = d.source or "本部门上传"
        d.tags_manual = d.tags_manual or {}
        d.code = next_code(db, "本部门资料", (d.created_at or datetime.utcnow()).year)
        enrich_doc(d)
        n += 1
    db.commit()
    return n


def ensure(db) -> dict:
    """启动时调用（系统会话）：法规库映射 + 旧资料补字段。失败不影响平台启动。"""
    info = {}
    try:
        info["mirror"] = mirror_regulations(db)
        info["backfill"] = backfill(db)
    except Exception as e:                       # noqa: BLE001
        db.rollback()
        info["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    return info


# ============================ 批量导入解析 ============================

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


_COL = {
    "title": ("标题", "名称", "文件名称", "题目", "title"),
    "text": ("正文", "内容", "全文", "text", "content"),
    "date": ("形成日期", "日期", "发布日期", "成文日期", "施行日期", "date"),
    "line": ("条线", "栏目", "子栏目", "类别", "分类", "领域", "line"),
    "source": ("来源", "出处", "发布机关", "source"),
    "type": ("类型", "栏目类型", "doc_type"),
    "tags": ("标签", "关键词", "tags"),
}


def _pick(header: list[str], key: str) -> int:
    for i, h in enumerate(header):
        if (h or "").strip().lower() in _COL[key]:
            return i
    return -1


def _rows_to_items(sheet: str, rows: list[list[str]], fname: str) -> list[dict]:
    """表格一行一档：有「标题 / 正文」列按列映射；否则每行按「字段：值」拼正文（知识参考栏目，如风险点清单）。"""
    rows = [[("" if c is None else str(c)).strip() for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    hi = next((i for i, r in enumerate(rows[:10]) if sum(1 for c in r if c) >= 2), None)
    if hi is None:
        return []
    header = [h or f"第{j + 1}列" for j, h in enumerate(rows[hi])]
    cols = {k: _pick(header, k) for k in _COL}
    items = []
    for n, r in enumerate(rows[hi + 1:hi + 1 + SHEET_MAX_ROWS], start=hi + 2):
        r = r + [""] * (len(header) - len(r))
        if not any(r):
            continue
        g = lambda k: r[cols[k]] if cols[k] >= 0 else ""          # noqa: E731
        if cols["text"] >= 0 and g("text"):
            text = g("text")
        else:
            text = "\n".join(f"{header[j]}：{v}" for j, v in enumerate(r) if v)
        title = g("title") or next((v for v in r if 4 <= len(v) <= 80), "") or f"{sheet} 第{n}行"
        tags = [t for t in re.split(r"[，,、;；\s]+", g("tags")) if t] if g("tags") else []
        items.append({"title": title[:200], "text": text, "filename": fname, "data": None,
                      "meta": {"issue_date": norm_date(g("date")), "line": g("line") or sheet, "source": g("source"),
                               "doc_type": g("type") if g("type") in PUBLIC_TYPES else "知识参考", "tags": tags,
                               "row": f"{sheet}!{n}"}})
    return items


def parse_sheet(name: str, data: bytes) -> list[dict]:
    if name.lower().endswith(".csv"):
        rows = list(csv.reader(io.StringIO(_decode(data))))
        return _rows_to_items(Path(name).stem, rows, name)
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    items: list[dict] = []
    try:
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            items.extend(_rows_to_items(ws.title, rows, name))
    finally:
        wb.close()
    return items


def _extract_doc(name: str, data: bytes) -> tuple[str, str]:
    from app.report_extract import extract_text
    low = name.lower()
    if low.endswith(".md"):
        return _decode(data), "Markdown 文本"
    res = extract_text(data, name)
    note = "；".join(x for x in (res.get("engine", ""), res.get("note", "")) if x)
    return res.get("text", ""), note


def _manifest(z: zipfile.ZipFile) -> dict[str, dict]:
    """压缩包里的 JSON 清单（如网站打包下发的栏目包）：按文件名取标题 / 栏目 / 日期 / 来源。"""
    out: dict[str, dict] = {}
    for info in z.infolist():
        if not info.filename.lower().endswith(".json") or info.file_size > 20 * 1024 * 1024:
            continue
        try:
            obj = json.loads(_decode(z.read(info)))
        except Exception:                        # noqa: BLE001
            continue
        rows = obj if isinstance(obj, list) else obj.get("items") or obj.get("docs") or obj.get("data") or []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            f = str(r.get("file") or r.get("filename") or r.get("path") or "")
            if f:
                out[Path(f).name] = r
    return out


def parse_upload(name: str, data: bytes) -> tuple[list[dict], list[dict]]:
    """一个上传文件 → (待入库条目, 失败)。zip 解包（只读内存，不落地解压；条目数与总大小有上限）、表格一行一档。"""
    name = Path(name or "资料").name
    ext = Path(name).suffix.lower()
    items: list[dict] = []
    failed: list[dict] = []
    if ext == ".zip":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            return [], [{"file": name, "error": "不是有效的 zip 压缩包"}]
        infos = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename
                 and not Path(i.filename).name.startswith((".", "~$"))]
        if len(infos) > ZIP_MAX_ENTRIES or sum(i.file_size for i in infos) > ZIP_MAX_BYTES:
            return [], [{"file": name, "error": f"压缩包过大（最多 {ZIP_MAX_ENTRIES} 个文件、解压后 300MB）"}]
        man = _manifest(z)
        for info in infos:
            inner = Path(_zip_name(info)).name
            iext = Path(inner).suffix.lower()
            if iext == ".json":
                continue
            if iext not in DOC_EXTS | SHEET_EXTS:
                failed.append({"file": f"{name}/{inner}", "error": "不支持的格式，已跳过"})
                continue
            sub, bad = parse_upload(inner, z.read(info))
            m = man.get(Path(info.filename).name) or man.get(inner) or {}
            for it in sub:
                it["filename"] = f"{name}/{inner}"
                if m:
                    it["title"] = str(m.get("title") or it["title"])[:200]
                    mt = it["meta"]
                    mt["issue_date"] = norm_date(m.get("date") or m.get("publish_date") or "") or mt.get("issue_date", "")
                    mt["line"] = str(m.get("subcat") or m.get("sub_category") or m.get("category") or mt.get("line", ""))[:60]
                    mt["source"] = str(m.get("source") or m.get("url") or mt.get("source", ""))[:200]
                    if m.get("doc_type") in PUBLIC_TYPES:
                        mt["doc_type"] = m["doc_type"]
            items.extend(sub)
            failed.extend(bad)
        return items, failed
    if ext in SHEET_EXTS:
        try:
            return parse_sheet(name, data), []
        except Exception as e:                   # noqa: BLE001
            return [], [{"file": name, "error": f"表格解析失败：{type(e).__name__}"}]
    if ext not in DOC_EXTS:
        return [], [{"file": name, "error": "仅支持 Word（.docx）、PDF、TXT、MD、CSV、Excel（.xlsx）和 zip 压缩包"}]
    try:
        text, note = _extract_doc(name, data)
    except ValueError as e:
        return [], [{"file": name, "error": str(e)}]
    except Exception as e:                       # noqa: BLE001
        return [], [{"file": name, "error": f"解析失败：{type(e).__name__}"}]
    return [{"title": Path(name).stem[:200] or "资料", "text": text[:MAX_CHARS], "filename": name, "data": data,
             "meta": {"note": note, "doc_type": "", "line": "", "source": "", "issue_date": "", "tags": []}}], []


def _zip_name(info: zipfile.ZipInfo) -> str:
    """zip 里的中文文件名：未标 UTF-8 的按 GBK 还原（Windows 资源管理器打的包）。"""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("gb18030")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


# ============================ 星链知识云 ============================

ENTITY_TYPES = ("人物", "机构", "法规")


def law_name(n: str) -> str:
    return re.sub(r"^中华人民共和国", "", n or "")[:40]


def _entity_ok(name: str) -> bool:
    """实体名的噪声过滤：太短、太长或全是数字符号的不进星图（星图上注明隐藏了几个，不猜着补）。"""
    n = (name or "").strip()
    return 2 <= len(n) <= 40 and not re.fullmatch(r"[\d\W_]+", n)


def node_keys(d, mode: str) -> dict[str, tuple[str, str]]:
    """一篇文档在星图里贡献的节点：键 → (显示名, 类别)。标签模式键 = 标签；实体 / 法规模式键 = 「类别:名称」。"""
    ents = (d.enrich or {}).get("entities") or {}
    if mode == "tag":
        return {t: (t, "标签") for t in (d.tags or []) if t}
    out: dict[str, tuple[str, str]] = {}
    types = ("法规",) if mode == "law" else ENTITY_TYPES
    for typ in types:
        names = list(ents.get(typ) or [])
        if typ == "法规" and d.doc_type == "法规":
            names.append(d.title or "")
        for n in names:
            n = law_name(n) if typ == "法规" else (n or "").strip()
            if _entity_ok(n):
                out[f"{typ}:{n}"] = (n, typ)
    return out


def graph(docs: list, mode: str = "tag", clicks: dict | None = None, limit: int = 48) -> dict:
    """星链知识云：标签模式（标签共现）、实体模式（人物 / 机构 / 法规共现）、法规模式（同一文档共同引用的法规）。

    节点：n = 关联文档数，clicks = 本部门点击次数，heat = 点击 × 3 + 文档数（最高热度放圆心，不写死任何人）；
    docs = 最新 3 篇证据文档。连线：w = 同一文档里共同出现的次数，kind = 同类 / 跨类。数据不全时如实给出识别率。"""
    clicks = clicks or {}
    node_n: Counter = Counter()
    label: dict[str, tuple[str, str]] = {}
    node_docs: dict[str, list] = {}
    pair: Counter = Counter()
    with_ent, noise = 0, set()
    ordered = sorted(docs, key=lambda d: (d.issue_date or "", d.id or 0), reverse=True)
    for d in ordered:
        keys = node_keys(d, mode)
        if mode != "tag":
            ents = (d.enrich or {}).get("entities") or {}
            raw = [n for t in (("法规",) if mode == "law" else ENTITY_TYPES) for n in (ents.get(t) or [])]
            if keys:
                with_ent += 1
            noise.update(n for n in raw if not _entity_ok(law_name(n)))
        for k, v in keys.items():
            node_n[k] += 1
            label[k] = v
            lst = node_docs.setdefault(k, [])
            if len(lst) < 3:
                lst.append({"id": d.id, "code": d.code or "", "title": d.title or ""})
        ks = sorted(keys)
        for i in range(len(ks)):
            for j in range(i + 1, len(ks)):
                pair[(ks[i], ks[j])] += 1
    heat = {k: clicks.get(k, 0) * 3 + n for k, n in node_n.items()}
    top = sorted(node_n, key=lambda k: (-heat[k], -node_n[k], k))[:limit]
    keep = set(top)
    links = [{"a": a, "b": b, "w": c, "kind": "跨类" if label[a][1] != label[b][1] else "同类"}
             for (a, b), c in pair.most_common(600) if a in keep and b in keep][:limit * 3]
    nodes = [{"key": k, "label": label[k][0], "type": label[k][1], "n": node_n[k], "clicks": clicks.get(k, 0),
              "heat": heat[k], "docs": node_docs.get(k, [])} for k in top]
    quality = {"docs": len(docs), "docs_with_entities": with_ent,
               "entity_rate": round(with_ent / len(docs), 4) if docs else 0, "entity_noise": len(noise)}
    return {"mode": mode, "center": top[0] if top else "", "nodes": nodes, "links": links,
            "shown": len(nodes), "total": len(node_n), "quality": quality}


def tag_aliases_apply(doc, amap: dict[str, str]) -> None:
    """按标签别名把一篇文档的自动标签、人工增删统一成规范名（新导入、重新打标后调用）。"""
    if not amap:
        return
    m = lambda t: amap.get(t, t)  # noqa: E731
    e = dict(doc.enrich or {})
    auto = list(dict.fromkeys(m(t) for t in e.get("auto_tags") or []))
    e["auto_tags"] = auto
    doc.enrich = e
    man = doc.tags_manual or {}
    doc.tags_manual = {"add": list(dict.fromkeys(m(t) for t in man.get("add") or [])),
                       "remove": list(dict.fromkeys(m(t) for t in man.get("remove") or []))}
    apply_tags(doc, final_tags(auto, doc.tags_manual))
