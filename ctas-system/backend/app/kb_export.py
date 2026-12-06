"""法规库 → Nexent 知识库：导出同步文件。

平台法规库是唯一主本（结构化到条、可维护、可审计）；Nexent 知识库是它的检索副本，供场景智能体与其它
Nexent 智能体统一检索。本模块把「现行有效」的法规，以及业务指引、待核对、参考资料（文首与各条均带标注）逐部导出为 Markdown（每条一个小节，便于切块后仍带条号），
并在文首写入「同步指纹」，同步脚本据此只重传有变化的法规、删除已下架的法规。

用法：python -m app.kb_export <输出目录>   （输出 *.md 与 manifest.json）
同步：docker/nexent/sync_regulations_kb.sh
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

from app.database import SessionLocal
from app.models import Regulation, RegulationArticle
from app.rag.status import HEAD_MARKS, KB_STATUSES, note

_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]+')


# 书名号在标题末尾（其后只有括注）才是法规本名：「中共中央印发《X条例》」「中组部《X规定》（2022年…发布）」→ X；
# 书名号在中间的是另一部文件，如「关于《中华人民共和国刑法》第三十条的解释」不能当成《刑法》
_TAIL_BOOK = re.compile(r"《([^》]+)》\s*(?:[（(][^（）()]*[)）]\s*)*$")
_ISSUER_TAIL = re.compile(r"(实施|细则|办法|规定|条例|解释)$")


def short_name(title: str) -> str:
    m = _TAIL_BOOK.search(title or "")
    return m.group(1) if m else (title or "")


def _norm(s: str) -> str:
    return re.sub(r"[\s　、·,，《》“”\"]", "", s or "")


def same_law(a: str, b: str) -> bool:
    """是不是同一部法规：简称相同，或一方只是多了发文机关前缀（如「中央组织部 人力资源社会保障部《X》」与「X」）。
    「X实施条例」「X若干问题的解释」不算 X。"""
    x, y = _norm(short_name(a)), _norm(short_name(b))
    if x == y:
        return bool(x)
    lo, hi = sorted((x, y), key=len)
    return len(lo) >= 6 and hi.endswith(lo) and not _ISSUER_TAIL.search(hi[: -len(lo)])


def _filename(title: str) -> str:
    """文件名即 Nexent 检索结果里显示的来源名：用法规简称，去掉文件系统不允许的字符。"""
    return _BAD.sub(" ", short_name(title)).strip()[:80] + ".md"


def render(reg: Regulation, arts: list[RegulationArticle], short: str) -> tuple[str, str]:
    body_lines, chapter = [], None
    mark = HEAD_MARKS.get(reg.status, "")
    if "指引" in mark and "指引" in short:
        mark = ""
    for a in arts:
        if (a.chapter or "") != chapter:
            chapter = a.chapter or ""
            if chapter:
                body_lines.append(f"\n## {chapter}\n")
        body_lines.append(f"### {short}{mark} {a.article_no}\n\n{(a.content or '').strip()}\n")
    body = "\n".join(body_lines)
    fp = hashlib.sha256((reg.title + reg.version + reg.status + body).encode("utf-8")).hexdigest()[:12]
    head = (f"# {reg.title}\n\n"
            f"- 版本：{reg.version or '未载明'}；施行：{reg.effective_date or '未载明'}；效力：{reg.status}\n"
            f"- 类别：{reg.category}；条文数：{len(arts)}\n"
            f"- 来源：纪检监察业务平台法规库（同步指纹 {fp}）\n"
            + (f"- 性质：{note(reg.status)}\n" if note(reg.status) else ""))
    return head + "\n" + body, fp


def build(db) -> dict:
    """{文件名: {text, fingerprint, title, regulation_id, articles}}：进入知识库的法规（见 rag/status.py）的同步内容（不落盘）。"""
    out = {}
    regs = db.query(Regulation).filter(Regulation.status.in_(KB_STATUSES)).order_by(Regulation.id).all()
    by_reg: dict[int, list] = {}
    A = RegulationArticle             # 只取渲染用的列（不带向量），一次查完
    for a in (db.query(A.regulation_id, A.chapter, A.article_no, A.content).filter(A.regulation_id.in_([r.id for r in regs]))
              .order_by(A.regulation_id, A.id).all() if regs else []):
        by_reg.setdefault(a.regulation_id, []).append(a)
    for reg in regs:
        arts = by_reg.get(reg.id) or []
        if not arts:
            continue
        fname = _filename(reg.title)
        # 条文小节标题带法规简称：切块后单看一块也知道出处
        text, fp = render(reg, arts, fname[:-3])
        out[fname] = {"text": text, "fingerprint": fp, "title": reg.title, "regulation_id": reg.id, "articles": len(arts)}
    return out


def export(out_dir: str | Path) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):
        old.unlink()
    db = SessionLocal()
    try:
        files = build(db)
    finally:
        db.close()
    manifest = {}
    for fname, f in files.items():
        (out / fname).write_text(f["text"], encoding="utf-8")
        manifest[fname] = {"fingerprint": f["fingerprint"], "title": f["title"], "articles": f["articles"]}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = export(sys.argv[1] if len(sys.argv) > 1 else "/app/data/kb_export")
    print(json.dumps({"files": len(m), "articles": sum(v["articles"] for v in m.values())}, ensure_ascii=False))
