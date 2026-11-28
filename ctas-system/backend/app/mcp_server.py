"""业务平台 MCP 服务（ctas-tools）：把平台的审理数据查询与确定性引擎开放给 Nexent 智能体。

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
                "chapter": a.chapter, "article_no": a.article_no, "content": a.content}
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
