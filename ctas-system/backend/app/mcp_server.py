"""业务平台 MCP 服务（ctas-tools）：把平台的审理数据、文书工具、数据分析与确定性引擎开放给 Nexent 智能体。

- 只读 / 预览：不写任何业务数据；量纪说理、证据链、程序合规均为离线确定性计算；
- 鉴权：必须携带服务令牌（CTAS_MCP_TOKEN，在 Nexent 注册 MCP 时填写），否则一律 401；
- 部门隔离：部门之间数据完全隔离。平台级令牌（单 Nexent 租户部署）本身不带任何部门数据权限——
  审理 / 报告类数据工具必须带 ticket（平台在每轮对话里附带的部门数据凭证，HMAC 签名、4 小时过期），
  只返回凭证所属部门的数据；不带凭证只能查平台共享的法规库与平台报告语料。
  部门级令牌（「部门与权限」中生成，注册到该部门专用的 Nexent 租户）直接限定到该部门。
- 留痕：每次工具调用写入平台审计链（操作人记为 nexent-mcp，归凭证所属部门）。

运行：python -m app.mcp_server（容器内由 compose 的 ctas-mcp 服务启动，SSE 端点 /sse）。
"""
from __future__ import annotations

import contextvars
import hmac
import os

import uvicorn
from mcp.server.fastmcp import FastMCP
from sqlalchemy import or_
from starlette.responses import JSONResponse

from app import audit, tenancy
from app.database import SessionLocal, install_tenancy
from app.models import Case, Trial
from app.rag.status import note as status_note

install_tenancy()
# 本连接的鉴权结果：None = 平台级令牌（数据工具须带 ticket）；Scope = 部门级令牌
_CONN: contextvars.ContextVar = contextvars.ContextVar("ctas_mcp_conn", default=None)
# 平台共享内容的只读范围：没有部门，私有数据一条都看不到
SHARED_ONLY = tenancy.Scope(None, None, frozenset(), "平台共享内容")
NO_TICKET = {"error": "缺少或无效的数据凭证 ticket：请把平台在对话中提供的「数据凭证」（ctk1. 开头）原样作为 "
                      "ticket 参数传入；凭证只对发起对话的部门有效，过期后请让用户重新发起提问。"}

TOKEN = os.getenv("CTAS_MCP_TOKEN", "").strip()
PORT = int(os.getenv("CTAS_MCP_PORT", "8097"))
mcp = FastMCP("纪检监察业务平台", host="0.0.0.0", port=PORT)

MAX_TEXT = 3000


def _open(ticket: str = "", required: bool = True):
    """按连接令牌 / 数据凭证打开限定范围的 Session。返回 (db, None) 或 (None, 错误)。"""
    db = SessionLocal()
    conn = _CONN.get()
    if conn is not None:                       # 部门级令牌：固定为该部门
        scope = conn
    else:
        scope = tenancy.scope_for_ticket(db, ticket) if ticket else None
        if scope is None:
            if required:
                db.close()
                return None, NO_TICKET
            scope = SHARED_ONLY
    tenancy.apply_scope(db, scope)
    return db, None


def _cut(s: str | None, n: int = MAX_TEXT) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n] + "…（已截断）"


def _log(db, tool: str, detail: dict):
    try:
        sc = tenancy.current_scope(db)
        audit.write_log(db, None, "nexent-mcp", "mcp_tool_call", "mcp", tool,
                        {**detail, "scope": sc.label if sc else ""})
    except Exception:
        pass


# ----------------------------- 审理 -----------------------------

@mcp.tool()
def search_trials(ticket: str, keyword: str = "", limit: int = 10) -> dict:
    """按事项名称或被审查调查人检索本部门的审理事项，返回 {total, items:[trial_id、事项、被审查调查人、状态]}。
    ticket 为平台在对话中提供的数据凭证（ctk1. 开头），原样传入；只返回发起部门的数据。"""
    db, err = _open(ticket)
    if err:
        return err
    try:
        q = db.query(Trial)
        if keyword:
            k = f"%{keyword}%"
            q = q.filter(or_(Trial.title.like(k), Trial.subject.like(k)))
        rows = q.order_by(Trial.id.desc()).limit(max(1, min(limit, 30))).all()
        _log(db, "search_trials", {"keyword": keyword, "hits": len(rows)})
        # 必须返回对象：返回列表时 MCP 会拆成多段内容（Nexent 只取第一段），空列表则没有内容（Nexent 报 500）
        # 关联案件建档的事项，被审查调查人、问题性质记在案件上：为空时取案件的（案件同样受部门范围限制）
        def _case(t):
            return db.get(Case, t.case_id) if t.case_id and not (t.subject and t.problem_type) else None
        items = []
        for t in rows:
            c = _case(t)
            items.append({"trial_id": t.id, "title": t.title, "subject": t.subject or (c.subject if c else ""),
                          "status": t.status, "problem_type": t.problem_type or (c.problem_type if c else "")})
        return {"total": len(items), "items": items,
                "note": "" if items else "本部门没有符合条件的审理事项"}
    finally:
        db.close()


@mcp.tool()
def get_trial_context(ticket: str, trial_id: int) -> dict:
    """取审理事项的结构化案情摘要：基本情况、主要问题、阅卷摘要、证据与程序校验结论、量纪说理稿。
    ticket 为平台在对话中提供的数据凭证（ctk1. 开头），原样传入；只能查发起部门的审理事项。"""
    from app.routers.nexent import build_trial_context
    db, err = _open(ticket)
    if err:
        return err
    try:
        try:
            ctx = build_trial_context(db, trial_id)
        except Exception:
            return {"error": f"未找到审理事项 {trial_id}"}
        _log(db, "get_trial_context", {"trial_id": trial_id, "chars": ctx["chars"]})
        return {"trial_id": trial_id, "title": ctx["title"], "text": _cut(ctx["text"], 6000)}
    finally:
        db.close()


@mcp.tool()
def sentencing_reasoning(ticket: str, trial_id: int) -> dict:
    """运行量纪说理引擎（离线确定性）：定性、适用条款、党纪 / 政务处分参考区间、从轻从重情节与说理稿。
    ticket 为平台在对话中提供的数据凭证（ctk1. 开头），原样传入；只能查发起部门的审理事项。"""
    from app.sentencing import build_sentencing_reasoning
    db, err = _open(ticket)
    if err:
        return err
    try:
        t = db.get(Trial, trial_id)
        if not t:
            return {"error": f"未找到审理事项 {trial_id}"}
        c = db.get(Case, t.case_id) if t.case_id else None
        r = build_sentencing_reasoning(t, c, db) or {}
        _log(db, "sentencing_reasoning", {"trial_id": trial_id})
        return {"category": r.get("category"), "party_range": r.get("tier_range"), "gov_range": r.get("gov_tier_range"),
                "light": r.get("light"), "heavy": r.get("heavy"), "text": _cut(r.get("text"), 5000),
                "note": "处分档次须经审理组集体审议，系统不替代人工结论"}
    finally:
        db.close()


@mcp.tool()
def evidence_and_procedure_check(ticket: str, trial_id: int) -> dict:
    """重新计算（不落库）证据链完整性校验与程序合规检查，返回结论与问题清单。
    ticket 为平台在对话中提供的数据凭证（ctk1. 开头），原样传入；只能查发起部门的审理事项。"""
    from app.routers.trials import _evidence_chain, _procedure_check
    db, err = _open(ticket)
    if err:
        return err
    try:
        t = db.get(Trial, trial_id)
        if not t:
            return {"error": f"未找到审理事项 {trial_id}"}
        c = db.get(Case, t.case_id) if t.case_id else None
        ev, pr = _evidence_chain(t, c), _procedure_check(t, c)
        _log(db, "evidence_and_procedure_check", {"trial_id": trial_id})

        def brief(x):
            return {"verdict": x.get("verdict"), "gaps": x.get("gaps") or [],
                    "issues": [{k: i.get(k) for k in ("point", "item", "status", "level", "note") if i.get(k)}
                               for i in (x.get("checks") or []) if i.get("level") in ("error", "warn")]}
        return {"evidence": brief(ev), "procedure": brief(pr)}
    finally:
        db.close()


# ----------------------------- 法规与类案 -----------------------------

@mcp.tool()
def check_legal_citations(text: str) -> dict:
    """从文书文本中抽取法规引用（《法规名》第X条），逐条核对平台法规库是否存在该条款及原文。"""
    from app.refcheck import check_refs, extract_refs
    db, _ = _open(required=False)
    try:
        refs = extract_refs(text or "")
        result = check_refs(db, refs) if refs else []
        _log(db, "check_legal_citations", {"refs": len(refs)})
        return {"citations": result[:30], "total": len(result)}
    finally:
        db.close()


@mcp.tool()
def get_regulation_article(law: str, article_no: str) -> dict:
    """按法规名称（全称或简称）和条号（如「第九十七条」或「97」）精确取平台法规库中的条文原文、所属章节与版本。"""
    from app.models import Regulation, RegulationArticle
    from app.refcheck import check_refs
    db, _ = _open(required=False)
    try:
        no = article_no.strip()
        r = (check_refs(db, [{"law": law.strip("《》 "), "article_no": no}]) or [{}])[0]
        _log(db, "get_regulation_article", {"law": law[:40], "article_no": no, "status": r.get("status")})
        aid = r.get("matched_article_id")
        if not aid:
            return {"found": False, "law": law, "article_no": no, "reason": r.get("reason") or "平台法规库未检索到该条款"}
        a = db.get(RegulationArticle, aid)
        reg = db.get(Regulation, a.regulation_id)
        return {"found": True, "law": reg.title, "version": reg.version, "status": reg.status,
                "chapter": a.chapter, "article_no": a.article_no, "content": a.content,
                **({"note": status_note(reg.status)} if status_note(reg.status) else {})}
    finally:
        db.close()



@mcp.tool()
def search_similar_reports(query: str, top_k: int = 5, ticket: str = "") -> dict:
    """在历史审计 / 巡察 / 审理报告库中检索类似问题，返回报告标题、单位、问题类别、金额与命中片段。
    带 ticket（平台在对话中提供的数据凭证）时检索本部门上传的报告 + 平台报告语料；不带只检索平台报告语料。"""
    from app.routers.historical_reports import search_reports
    from app.schemas import HistoricalReportSearchIn
    db, _ = _open(ticket, required=False)
    try:
        r = search_reports(HistoricalReportSearchIn(q=query, top_k=max(1, min(top_k, 10))), db=db, user=None)
        _log(db, "search_similar_reports", {"query": query[:60], "hits": len(r.get("hits") or [])})
        keep = ("id", "title", "report_type", "year", "region", "audited_org", "problem_category", "severity", "amount",
                "findings", "legal_refs", "score", "snippets")
        return {"hits": [{k: h.get(k) for k in keep if k in h} for h in (r.get("hits") or [])]}
    finally:
        db.close()


# ----------------------------- 文书工具（文书助手用） -----------------------------
# 只读 / 预览：起草结果只回到对话里，由用户在界面上「存为文书草稿」，工具不写文书库。

@mcp.tool()
def list_doc_templates(ticket: str, keyword: str = "") -> dict:
    """列出可用的文书模板（平台模板 + 本部门模板）：template_id、名称、文种、需要填写的字段。
    ticket 为平台在对话中提供的数据凭证（ctk1. 开头），原样传入。"""
    from app.models import DocumentTemplate
    db, err = _open(ticket)
    if err:
        return err
    try:
        q = db.query(DocumentTemplate)
        if keyword:
            k = f"%{keyword}%"
            q = q.filter(or_(DocumentTemplate.name.like(k), DocumentTemplate.doc_type.like(k)))
        rows = q.order_by(DocumentTemplate.pinned.desc(), DocumentTemplate.id).limit(60).all()
        _log(db, "list_doc_templates", {"keyword": keyword, "hits": len(rows)})
        items = [{"template_id": t.id, "name": t.name, "doc_type": t.doc_type,
                  "owner": "平台模板" if t.dept_id is None else "本部门",
                  "fields": [f.get("key") or f.get("label") for f in (t.fields or []) if isinstance(f, dict)]}
                 for t in rows]
        return {"total": len(items), "items": items}
    finally:
        db.close()


@mcp.tool()
def render_doc_template(ticket: str, template_id: int, fields: dict) -> dict:
    """按模板与要素生成文书正文（预览，不保存）。fields 为 {字段名: 内容}；没有提供的字段标「〔待补充〕」，不得自行编造。
    返回 content（正文）、pending（待补充处数）与 missing_fields。ticket 为平台提供的数据凭证。"""
    import re as _re
    from app.models import DocumentTemplate
    db, err = _open(ticket)
    if err:
        return err
    try:
        t = db.get(DocumentTemplate, int(template_id))
        if not t:
            return {"error": f"没有可用的模板 {template_id}（只能用平台模板与本部门模板）"}
        content = t.template or ""
        for k, v in (fields or {}).items():
            content = content.replace("{{" + str(k) + "}}", str(v or "").strip())
        missing = sorted(set(_re.findall(r"\{\{([^{}\n]+)\}\}", content)))
        content = _re.sub(r"\{\{[^{}\n]+\}\}", "〔待补充〕", content)
        _log(db, "render_doc_template", {"template_id": t.id, "fields": len(fields or {})})
        return {"template": t.name, "content": _cut(content, 8000), "pending": content.count("〔待补充〕"),
                "missing_fields": missing,
                "note": "预览稿，未保存；用户可在对话里点「存为文书草稿」，或到文书起草页按模板生成"}
    finally:
        db.close()


@mcp.tool()
def verify_document_text(ticket: str, text: str) -> dict:
    """用平台文书校验引擎检查一段文书：错别字、标点、规范表述、敏感词、占位符残留、法规引用核对、前后连贯性。
    返回得分与问题清单（级别、类别、位置、说明、修改建议）。规则 = 平台规则 + 本部门规则。ticket 为平台提供的数据凭证。"""
    from app.routers import verify as V
    db, err = _open(ticket)
    if err:
        return err
    try:
        content = (text or "").strip()
        if not content:
            return {"error": "文书内容为空"}
        if len(content) > 20000:
            return {"error": "文书超过 2 万字，请分段校验"}
        r = V._run_checks(V._segments_from_text(content), db, content, do_format=True, user=None, source=None)
        _log(db, "verify_document_text", {"chars": len(content), "issues": len(r["items"]), "score": r["score"]})
        keep = ("level", "category", "locate", "message", "suggestion", "context")
        return {"score": r["score"], "stats": r["stats"],
                "items": [{k: i.get(k) for k in keep if i.get(k)} for i in r["items"][:60]]}
    finally:
        db.close()


@mcp.tool()
def list_documents(ticket: str, keyword: str = "", limit: int = 20) -> dict:
    """检索本部门文书库：document_id、标题、案件名称、状态、来源、创建时间。ticket 为平台提供的数据凭证。"""
    from app.models import Document
    db, err = _open(ticket)
    if err:
        return err
    try:
        q = db.query(Document)
        if keyword:
            k = f"%{keyword}%"
            q = q.filter(or_(Document.title.like(k), Document.case_name.like(k)))
        rows = q.order_by(Document.id.desc()).limit(max(1, min(limit, 50))).all()
        _log(db, "list_documents", {"keyword": keyword, "hits": len(rows)})
        return {"total": len(rows), "items": [{
            "document_id": d.id, "title": d.title, "case_name": d.case_name, "status": d.status, "source": d.source,
            "created_at": d.created_at.strftime("%Y-%m-%d %H:%M") if d.created_at else ""} for d in rows]}
    finally:
        db.close()


@mcp.tool()
def get_document(ticket: str, document_id: int) -> dict:
    """取本部门一份文书的正文（超长截断）。ticket 为平台提供的数据凭证。"""
    from app.models import Document
    db, err = _open(ticket)
    if err:
        return err
    try:
        d = db.get(Document, int(document_id))
        _log(db, "get_document", {"document_id": document_id, "found": bool(d)})
        if not d:
            return {"error": f"本部门没有文书 {document_id}"}
        return {"document_id": d.id, "title": d.title, "status": d.status, "content": _cut(d.content, 8000)}
    finally:
        db.close()


# ----------------------------- 数据分析（数据分析助手用） -----------------------------
# 只读 / 试算：碰撞只返回命中样本，不建模、不写命中清单；身份证号等对象键一律脱敏。

def _bank_row(r: dict) -> dict:
    amt = float(r.get("amount") or 0)
    if "in" in r or "out" in r:
        inflow = float(r.get("in") or 0) > 0
    else:
        inflow = (r.get("direction") or "") == "in"
    return {"date": r.get("date", ""), "time": r.get("time", ""), "counterparty": r.get("counterparty", ""),
            "summary": r.get("summary") or r.get("desc") or "", "amount": round(abs(amt), 2),
            "direction": "流入" if inflow else "流出"}


@mcp.tool()
def list_transcripts(ticket: str, keyword: str = "", limit: int = 20) -> dict:
    """列出本部门的录音转写记录：transcript_id、文件名、时长、状态、说话人数、是否已有纪要、时间。
    keyword 按文件名或转写全文筛选。ticket 为平台提供的数据凭证。"""
    from app.models import Transcript
    db, err = _open(ticket)
    if err:
        return err
    try:
        q = db.query(Transcript)
        if keyword:
            k = f"%{keyword}%"
            q = q.filter(or_(Transcript.filename.like(k), Transcript.text.like(k)))
        rows = q.order_by(Transcript.id.desc()).limit(max(1, min(limit, 50))).all()
        _log(db, "list_transcripts", {"keyword": keyword, "hits": len(rows)})
        return {"total": len(rows), "items": [{
            "transcript_id": t.id, "filename": t.filename, "duration_s": t.duration_s or 0, "status": t.status,
            "speakers": t.speaker_count or 0, "has_minutes": bool(t.minutes), "chars": len(t.text or ""),
            "created_at": t.created_at.strftime("%Y-%m-%d %H:%M") if t.created_at else ""} for t in rows]}
    finally:
        db.close()


@mcp.tool()
def get_transcript(ticket: str, transcript_id: int, offset: int = 0, with_time: bool = False) -> dict:
    """取本部门一份录音转写稿的全文，每次最多 6000 字，长稿用 offset 续取（next_offset 为空即取完）。
    with_time=true 时按分段返回，带时间戳与说话人。已有的会议纪要一并返回。ticket 为平台提供的数据凭证。"""
    from app.models import Transcript
    db, err = _open(ticket)
    if err:
        return err
    try:
        t = db.get(Transcript, int(transcript_id))
        if not t:
            return {"error": f"录音转写记录 {transcript_id} 不存在"}
        _log(db, "get_transcript", {"transcript_id": t.id, "offset": offset, "with_time": with_time})
        if with_time and t.segments:
            names = t.speaker_names or {}
            body = "\n".join(
                f"[{s.get('ts') or s.get('start')}] "
                f"{names.get(str(s.get('speaker', 0))) or '说话人' + chr(65 + int(s.get('speaker') or 0) % 26)}：{s.get('text', '')}"
                for s in t.segments)
        else:
            body = t.text or ""
        start = max(0, int(offset or 0))
        part = body[start:start + 6000]
        return {"transcript_id": t.id, "filename": t.filename, "status": t.status, "text": part,
                "total_chars": len(body), "next_offset": start + len(part) if start + len(part) < len(body) else None,
                "minutes": _cut(t.minutes) if start == 0 else "",
                "note": "机器转写稿，可能有错字；说话人按停顿划分，不是声纹识别"}
    finally:
        db.close()


@mcp.tool()
def list_bank_statements(ticket: str) -> dict:
    """列出本部门已入库的资金流水：statement_id、文件名、户名、笔数、流入 / 流出合计、完整度、入库时间。
    ticket 为平台提供的数据凭证。"""
    from app.models import BankStatement
    db, err = _open(ticket)
    if err:
        return err
    try:
        rows = db.query(BankStatement).order_by(BankStatement.id.desc()).limit(50).all()
        _log(db, "list_bank_statements", {"hits": len(rows)})
        return {"total": len(rows), "items": [{
            "statement_id": b.id, "filename": b.filename, "account_name": b.account_name, "rows": b.row_count,
            "total_in": b.total_in, "total_out": b.total_out, "completeness": b.completeness_level or "",
            "created_at": b.created_at.strftime("%Y-%m-%d") if b.created_at else ""} for b in rows]}
    finally:
        db.close()


@mcp.tool()
def query_bank_statement(ticket: str, statement_id: int, counterparty: str = "", keyword: str = "",
                         min_amount: float = 0, direction: str = "", limit: int = 30) -> dict:
    """分析本部门的一份资金流水：规则筛查摘要与风险提示、对手方汇总（前 15）、按条件筛选的交易明细。
    counterparty / keyword（摘要）为模糊匹配；min_amount 为金额下限（元）；direction 为「流入」或「流出」。
    数字以工具返回为准，不要自行推算。ticket 为平台提供的数据凭证。"""
    from collections import defaultdict
    from app.models import BankStatement
    db, err = _open(ticket)
    if err:
        return err
    try:
        b = db.get(BankStatement, int(statement_id))
        _log(db, "query_bank_statement", {"statement_id": statement_id, "found": bool(b)})
        if not b:
            return {"error": f"本部门没有资金流水 {statement_id}"}
        rows = [_bank_row(r) for r in (b.cleaned or []) if isinstance(r, dict)]
        agg = defaultdict(lambda: {"in": 0.0, "out": 0.0, "n": 0})
        for r in rows:
            a = agg[r["counterparty"] or "（未载明）"]
            a["in" if r["direction"] == "流入" else "out"] += r["amount"]
            a["n"] += 1
        top = sorted(({"counterparty": k, "in": round(v["in"], 2), "out": round(v["out"], 2), "n": v["n"]}
                      for k, v in agg.items()), key=lambda x: -(x["in"] + x["out"]))[:15]
        sel = [r for r in rows
               if (not counterparty or counterparty in r["counterparty"])
               and (not keyword or keyword in r["summary"])
               and r["amount"] >= float(min_amount or 0)
               and (not direction or r["direction"] == direction)]
        sel.sort(key=lambda r: -r["amount"])
        an = b.analysis or {}
        risk = an.get("risk_points") or [
            {"type": a.get("type"), "reason": a.get("reason"), "amount": a.get("amount"), "date": a.get("date"),
             "counterparty": a.get("counterparty")} for a in (an.get("anomalies") or [])[:20]]
        return {"statement_id": b.id, "filename": b.filename, "account_name": b.account_name, "rows": len(rows),
                "total_in": round(sum(r["amount"] for r in rows if r["direction"] == "流入"), 2),
                "total_out": round(sum(r["amount"] for r in rows if r["direction"] == "流出"), 2),
                "summary": an.get("summary", ""), "risk_points": risk[:20],
                "risky_counterparties": (an.get("risky_counterparties") or [])[:10],
                "top_counterparties": top, "matched": len(sel), "transactions": sel[:max(1, min(limit, 100))],
                "disclaimer": "规则筛查提示，不构成定性结论"}
    finally:
        db.close()


@mcp.tool()
def list_datasets(ticket: str) -> dict:
    """列出本部门上传的碰撞数据集：dataset_id、名称、列名、行数。ticket 为平台提供的数据凭证。"""
    from app.models import Dataset
    db, err = _open(ticket)
    if err:
        return err
    try:
        rows = db.query(Dataset).order_by(Dataset.id.desc()).limit(50).all()
        _log(db, "list_datasets", {"hits": len(rows)})
        return {"total": len(rows), "items": [{"dataset_id": d.id, "name": d.name, "columns": d.columns or [],
                                              "rows": d.row_count} for d in rows]}
    finally:
        db.close()


@mcp.tool()
def preview_collision(ticket: str, dataset_a: int, dataset_b: int, key_a: str, key_b: str = "",
                      rule: str = "intersection", params: dict | None = None) -> dict:
    """在本部门两个数据集之间试算碰撞（不保存模型、不写命中清单）：
    rule = intersection（同一对象在 A、B 两表都出现，按 key_a / key_b 关联）
         / duplicate（A 表内 key_a 重复出现，dataset_b 填 dataset_a 即可）
         / threshold（A 表按 key_a 分组汇总后达到阈值，params={"agg": "sum"|"avg"|"count", "agg_field": 数值列, "value": 阈值}）
         / inclusion（A 表 key_a 的值出现在 B 表某个文本列里，params={"field_b": B 表列名}，用于名称穿透）。
    key_a / key_b 为关联列（如「身份证号」）。先用 list_datasets 看清列名。返回命中数与前 20 条样本（证件号脱敏）。
    ticket 为平台提供的数据凭证。"""
    from app.routers.supervise import _collide, _dataset_df, mask_key
    db, err = _open(ticket)
    if err:
        return err
    try:
        try:
            df_a, na = _dataset_df(db, int(dataset_a))
            df_b, nb = (df_a, na) if rule in ("duplicate", "threshold") else _dataset_df(db, int(dataset_b))
        except Exception:
            return {"error": "数据集不存在（只能用本部门上传的数据集）"}
        cfg = {"dataset_a": int(dataset_a), "dataset_b": int(dataset_b), "join_key_a": key_a,
               "join_key_b": key_b or key_a, "rule": rule, "params": params or {}}
        try:
            hits = _collide(df_a, df_b, cfg, {"a": na, "b": nb})
        except Exception as e:
            return {"error": f"碰撞参数有误：{str(getattr(e, 'detail', '') or e)[:200]}（规则：intersection / duplicate / "
                             f"threshold / inclusion；列名须与 list_datasets 返回的一致）"}
        _log(db, "preview_collision", {"a": dataset_a, "b": dataset_b, "rule": rule, "hits": len(hits)})
        # 命中对象在两张表里的原始行（其余字段如单位、补贴项目、金额），证件类字段脱敏
        rows_a = _rows_by_key(df_a, key_a)
        rows_b = _rows_by_key(df_b, key_b or key_a) if rule == "intersection" else {}
        sample = []
        for h in hits[:20]:
            k = str(h.get("key", "")).strip()
            item = {"key": mask_key(k), "name": h.get("label", ""), "reason": h.get("reason", "")}
            if rows_a.get(k):
                item["rows_a"] = rows_a[k][:5]
            if rows_b.get(k):
                item["rows_b"] = rows_b[k][:5]
            sample.append(item)
        return {"rule": rule, "dataset_a": na, "dataset_b": nb, "total_hits": len(hits), "sample": sample,
                "note": "试算结果，未保存；rows_a / rows_b 为命中对象在两张表中的原始行；需要长期使用时到「数据碰撞」页保存为模型并运行"}
    finally:
        db.close()


_ID_COL = ("身份证", "证件", "证号", "身份号")


def _mask_row(row: dict) -> dict:
    from app.routers.supervise import mask_key
    return {str(k): (mask_key(str(v)) if any(x in str(k) for x in _ID_COL) else ("" if str(v) == "nan" else v))
            for k, v in row.items()}


def _rows_by_key(df, key: str) -> dict:
    out: dict[str, list] = {}
    if df is None or key not in df.columns:
        return out
    for rec in df.to_dict(orient="records"):
        k = str(rec.get(key, "")).strip()
        if k:
            out.setdefault(k, []).append(_mask_row(rec))
    return out


@mcp.tool()
def query_dataset(ticket: str, dataset_id: int, column: str = "", value: str = "", keyword: str = "",
                  limit: int = 20) -> dict:
    """查本部门某个数据集里的行：column + value 为某列等于某值（如 姓名=张某某），keyword 为任意列包含该词；
    都不给时返回前若干行。证件号等字段脱敏。先用 list_datasets 看列名。ticket 为平台提供的数据凭证。"""
    from app.routers.supervise import _dataset_df
    db, err = _open(ticket)
    if err:
        return err
    try:
        try:
            df, name = _dataset_df(db, int(dataset_id))
        except Exception:
            return {"error": "数据集不存在（只能用本部门上传的数据集）"}
        if column and column not in df.columns:
            return {"error": f"列「{column}」不存在，可用列：{'、'.join(map(str, df.columns))}"}
        recs = df.to_dict(orient="records")
        if column and value:
            recs = [r for r in recs if str(r.get(column, "")).strip() == str(value).strip()]
        if keyword:
            recs = [r for r in recs if any(keyword in str(v) for v in r.values())]
        _log(db, "query_dataset", {"dataset_id": dataset_id, "matched": len(recs)})
        return {"dataset": name, "columns": [str(c) for c in df.columns], "matched": len(recs),
                "rows": [_mask_row(r) for r in recs[:max(1, min(limit, 100))]]}
    finally:
        db.close()


@mcp.tool()
def list_collision_hits(ticket: str, model_key: str = "", keyword: str = "", limit: int = 30) -> dict:
    """查看本部门数据碰撞的模型与命中清单（含人工判定的误报 / 属实）。model_key 为空时列出全部模型及最近命中。
    ticket 为平台提供的数据凭证。"""
    from app import feedback as fb
    from app.models import Alert, SuperviseModel
    db, err = _open(ticket)
    if err:
        return err
    try:
        models = [{"model_key": m.key, "name": m.name, "rule": (m.config or {}).get("rule", "pipeline"),
                   "severity": m.severity} for m in db.query(SuperviseModel).filter(SuperviseModel.builtin.is_(False)).all()]
        q = db.query(Alert).filter(Alert.source == "数据碰撞")
        if model_key:
            q = q.filter(Alert.fingerprint.like(f"user:{model_key}:%"))
        if keyword:
            k = f"%{keyword}%"
            q = q.filter(or_(Alert.title.like(k), Alert.detail.like(k)))
        rows = q.order_by(Alert.last_seen.desc()).limit(max(1, min(limit, 100))).all()
        vmap = fb.verdict_map(db, [a.fingerprint for a in rows])
        _log(db, "list_collision_hits", {"model_key": model_key, "hits": len(rows)})
        return {"models": models, "total": len(rows), "hits": [{
            "title": a.title, "level": a.level, "detail": _cut(a.detail, 300), "status": a.status,
            "verdict": (vmap.get(a.fingerprint) or {}).get("verdict", ""),
            "last_seen": a.last_seen.strftime("%Y-%m-%d %H:%M") if a.last_seen else ""} for a in rows]}
    finally:
        db.close()


# ----------------------------- 办案技能包 -----------------------------

CASEKIT_TABLES = {
    "merged": "合并（全部流水，按交易时间排序）", "pairs": "两两转账", "accounts": "各账户简况",
    "common_summary": "共同对手总表", "common_list": "共同对手清单", "cash": "存取现明细",
    "cash_summary": "存取现汇总", "cash_year": "存取现分年度", "same": "相同收支分析",
    "same_odd": "相同收支（不含整百）", "monthly": "资金曲线（按月）", "person_balance": "每人余额合计",
}
_AMOUNT_COL = {"merged": "交易金额", "cash": "交易金额", "same": "交易金额", "same_odd": "交易金额",
               "common_summary": "涉及金额", "accounts": "总交易金额", "cash_summary": "总交易流水金额",
               "cash_year": "总交易流水金额"}


def _casekit_local(ts) -> str:
    """库里存 UTC，对外给本地时间（与页面一致）。"""
    from datetime import datetime
    return (ts + (datetime.now() - datetime.utcnow())).strftime("%Y-%m-%d %H:%M") if ts else ""


def _casekit_batch(db, batch_id: int):
    from app.models import CaseKitBatch
    b = db.get(CaseKitBatch, int(batch_id))
    if not b:
        return None, {"error": f"本部门没有办案技能包批次 {batch_id}"}
    if b.status != "完成":
        return None, {"error": f"批次 {batch_id} 当前状态为「{b.status}」，转换完成后才能查询"}
    return b, None


@mcp.tool()
def list_casekit_batches(ticket: str, kind: str = "bank") -> dict:
    """列出本部门「办案技能包」已导入的批次：batch_id、名称、状态、文件数、有效笔数、涉及人员、交易日期范围、
    两两转账组合数、共同对手数。kind：bank（银行流水）。ticket 为平台提供的数据凭证。"""
    from app.models import CaseKitBatch
    db, err = _open(ticket)
    if err:
        return err
    try:
        q = db.query(CaseKitBatch)
        if kind:
            q = q.filter(CaseKitBatch.kind == kind)
        rows = q.order_by(CaseKitBatch.id.desc()).limit(30).all()
        _log(db, "list_casekit_batches", {"hits": len(rows)})
        items = []
        for b in rows:
            s = b.summary or {}
            items.append({"batch_id": b.id, "name": b.name, "status": b.status, "files": len(b.files or []),
                          "rows": s.get("rows", 0), "persons": [p["name"] for p in (s.get("persons") or [])],
                          "date_range": [s.get("date_min"), s.get("date_max")], "pairs": s.get("pairs", 0),
                          "common_counterparties": s.get("common", 0),
                          "created_at": _casekit_local(b.created_at)})
        return {"total": len(items), "items": items}
    finally:
        db.close()


@mcp.tool()
def get_casekit_overview(ticket: str, batch_id: int) -> dict:
    """一个银行流水批次的总览：每人转入 / 转出合计与笔数、各账户余额、净额最大的两两转账（前 10）、
    涉及金额最大的共同对手（前 10）、存取现汇总、相同收支条数。数字以工具返回为准。ticket 为平台提供的数据凭证。"""
    from app.casekit import store
    db, err = _open(ticket)
    if err:
        return err
    try:
        b, e = _casekit_batch(db, batch_id)
        _log(db, "get_casekit_overview", {"batch_id": batch_id, "found": bool(b)})
        if e:
            return e
        s = b.summary or {}

        def top(key, n=10):
            df = store.load_table(b.id, key)
            if df is None or df.empty:
                return []
            return df.head(n).astype(object).where(df.head(n).notna(), None).to_dict("records")

        return {"batch_id": b.id, "name": b.name, "files": s.get("files"), "rows": s.get("rows"),
                "duplicates_removed": s.get("dup"), "date_range": [s.get("date_min"), s.get("date_max")],
                "total_in": s.get("total_in"), "total_out": s.get("total_out"), "persons": s.get("persons"),
                "accounts": top("accounts", 30), "top_pairs_by_net_in": top("pairs"),
                "top_common_counterparties": top("common_summary"), "cash_summary": top("cash_summary", 30),
                "same_amount_groups": s.get("same", 0),
                "tables": CASEKIT_TABLES,
                "disclaimer": "数据整理与线索提示，不构成定性结论；以原始流水为准"}
    finally:
        db.close()


@mcp.tool()
def query_casekit_table(ticket: str, batch_id: int, table: str, person: str = "", counterparty: str = "",
                        keyword: str = "", min_amount: float = 0, limit: int = 30) -> dict:
    """查询银行流水批次的某张结果表（与导出 Excel 的 sheet 一致）。table 取值：merged 合并流水 / pairs 两两转账 /
    accounts 各账户简况 / common_summary 共同对手总表 / common_list 共同对手清单 / cash 存取现明细 /
    cash_summary 存取现汇总 / cash_year 存取现分年度 / same 相同收支 / same_odd 相同收支（不含整百）/
    monthly 资金曲线（按月）/ person_balance 每人余额合计。
    person 为本方户名（精确），counterparty 为对方户名（模糊），keyword 在文字列里模糊匹配，min_amount 为金额下限（元）。
    返回 matched（命中总数）与前 limit 行，表内原有顺序即原工具的排序。ticket 为平台提供的数据凭证。"""
    from app.casekit import store
    db, err = _open(ticket)
    if err:
        return err
    try:
        b, e = _casekit_batch(db, batch_id)
        _log(db, "query_casekit_table", {"batch_id": batch_id, "table": table, "found": bool(b)})
        if e:
            return e
        if table not in CASEKIT_TABLES:
            return {"error": f"没有这张表：{table}", "tables": CASEKIT_TABLES}
        df = store.load_table(b.id, table)
        if df is None:
            return {"error": "结果表不存在，请在页面上重新转换该批次"}
        if person and "本方户名" in df.columns:
            df = df[df["本方户名"] == person]
        if counterparty and "对方户名" in df.columns:
            df = df[df["对方户名"].astype(str).str.contains(counterparty, regex=False, na=False)]
        if keyword:
            mask = None
            for c in df.columns:
                if df[c].dtype == object or str(df[c].dtype).startswith(("str", "string")):
                    m = df[c].astype(str).str.contains(keyword, regex=False, na=False)
                    mask = m if mask is None else (mask | m)
            if mask is not None:
                df = df[mask]
        col = _AMOUNT_COL.get(table)
        if min_amount and col and col in df.columns:
            df = df[pd_numeric(df[col]) >= float(min_amount)]
        elif min_amount and table == "pairs":
            df = df[(df["转入金额"] + df["转出金额"]) >= float(min_amount)]
        part = df.head(max(1, min(int(limit or 30), 200)))
        return {"batch_id": b.id, "table": table, "label": CASEKIT_TABLES[table], "matched": len(df),
                "rows": part.astype(object).where(part.notna(), None).to_dict("records"),
                "note": "交易日期为 yyyymmdd；方向：转入 / 转出；净转入金额 = 转入金额 - 转出金额"}
    finally:
        db.close()


def pd_numeric(s):
    import pandas as pd
    return pd.to_numeric(s, errors="coerce").fillna(0)


@mcp.tool()
def casekit_relations(ticket: str, batch_id: int, name: str, limit: int = 30) -> dict:
    """星链云图里某个人（或单位）的一度关系：与谁有资金往来、各方向金额与笔数、往来起止日期，
    以及他和其他被调查人共同的交易对手。name 为户名（精确）。ticket 为平台提供的数据凭证。"""
    from app.casekit import graph, store
    db, err = _open(ticket)
    if err:
        return err
    try:
        b, e = _casekit_batch(db, batch_id)
        _log(db, "casekit_relations", {"batch_id": batch_id, "found": bool(b)})
        if e:
            return e
        p = store.load_table(b.id, "pairs")
        res = graph.neighbors([p] if p is not None else [], name.strip(), limit=limit)
        res["note"] = "按户名归并，同名不同人无法区分；被调查人之间的往来已去掉双方流水的重复记录"
        return res
    finally:
        db.close()


# ----------------------------- 启动 -----------------------------

class TokenAuth:
    """纯 ASGI 鉴权（不用 BaseHTTPMiddleware：它会缓冲 / 打断 SSE 长连接）。
    Nexent 把注册时填写的令牌原样放进 Authorization 头，带不带 Bearer 前缀都接受。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope.get("path") == "/healthz":
            return await JSONResponse({"ok": True})(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        got = headers.get(b"authorization", b"").decode("latin-1").removeprefix("Bearer ").strip()
        if TOKEN and hmac.compare_digest(got.encode(), TOKEN.encode()):
            dept_scope = None                      # 平台级令牌：数据工具须带部门数据凭证
        else:
            db = SessionLocal()
            try:
                dept_scope = tenancy.scope_for_mcp_token(db, got)
            finally:
                db.close()
            if dept_scope is None:
                return await JSONResponse({"detail": "unauthorized"}, status_code=401)(scope, receive, send)
        # 工具调用在 SSE 连接的会话任务里执行，会继承这里设置的上下文
        _CONN.set(dept_scope)
        return await self.app(scope, receive, send)


def create_app():
    return TokenAuth(mcp.sse_app())


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("CTAS_MCP_TOKEN 未设置，拒绝以无鉴权方式启动 MCP 服务")
    uvicorn.run(create_app(), host="0.0.0.0", port=PORT, proxy_headers=True)
