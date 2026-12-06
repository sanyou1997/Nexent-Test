"""办公服务：生成 Word / Excel / PPT，并提供 PDF 预览。

- MCP（/mcp/sse）：给 Nexent 智能体调用的工具，按 Bearer 令牌识别部门。
- HTTP：ctas 平台代理下载与预览。

环境变量：
  OFFICE_DATA           文件目录，默认 /data
  OFFICE_SECRET         文件 token 的 HMAC 密钥
  OFFICE_PLATFORM_BASE  生成下载链接用的平台地址，例如 http://192.168.2.101:8090
  OFFICE_TOKENS         JSON，令牌 -> 部门 id，例如 {"off_sc_xxx": 3}
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

DATA = Path(os.getenv("OFFICE_DATA", "/data"))
FILES = DATA / "files"
PREVIEW = DATA / "preview"
KIT_DIR = Path(os.getenv("OFFICE_KIT_DIR", "/kit"))
SECRET = os.getenv("OFFICE_SECRET", "").encode() or b"office-dev-secret"
PLATFORM = os.getenv("OFFICE_PLATFORM_BASE", "http://127.0.0.1:8090").rstrip("/")

try:
    TOKENS: dict[str, int] = {str(k): int(v) for k, v in json.loads(os.getenv("OFFICE_TOKENS", "{}")).items()}
except Exception:
    TOKENS = {}

DEPT = contextvars.ContextVar("office_dept", default=0)
TTL = 7 * 24 * 3600


# ---------------------------------------------------------------- token
def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


_INDEX_FILE = DATA / "index.json"
_INDEX: dict[str, dict] = {}


def _load_index() -> None:
    global _INDEX
    try:
        _INDEX = json.loads(_INDEX_FILE.read_text(encoding="utf-8"))
    except Exception:
        _INDEX = {}


def _save_index() -> None:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        _INDEX_FILE.write_text(json.dumps(_INDEX, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def issue(dept: int, filename: str) -> str:
    """短链接：8~12 字符 id，避免模型抄写长 token 时截断。"""
    sid = uuid.uuid4().hex[:12]
    _INDEX[sid] = {"d": dept, "f": filename, "e": int(time.time()) + TTL}
    _save_index()
    return sid


def parse(token: str) -> tuple[int, str]:
    if "." not in (token or ""):
        rec = _INDEX.get(token)
        if not rec:
            raise HTTPException(403, "链接无效或已过期")
        if int(rec.get("e", 0)) < time.time():
            raise HTTPException(403, "链接已过期")
        return int(rec["d"]), os.path.basename(str(rec["f"]))
    try:
        body, sig = token.split(".")
        want = _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest()[:18])
        if not hmac.compare_digest(sig, want):
            raise ValueError("bad sig")
        data = json.loads(_unb64(body))
        if int(data["e"]) < time.time():
            raise ValueError("expired")
        name = os.path.basename(str(data["f"]))
        if not name or name.startswith("."):
            raise ValueError("bad name")
        return int(data["d"]), name
    except Exception:
        raise HTTPException(403, "链接无效或已过期")


# ---------------------------------------------------------------- 生成
def _save(dept: int, name: str, blob: bytes) -> dict:
    FILES.mkdir(parents=True, exist_ok=True)
    (FILES / name).write_bytes(blob)
    token = issue(dept, name)
    return {
        "filename": name,
        "download": f"{PLATFORM}/api/office/download/{token}",
        "preview": f"{PLATFORM}/api/office/preview/{token}/1",
        "token": token,
    }


def make_docx(dept: int, title: str, sections: list[dict]) -> dict:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Noto Serif CJK SC"
    style.font.size = Pt(11)
    doc.add_heading(title or "文档", level=0)
    for sec in sections or []:
        head = str(sec.get("heading") or "").strip()
        body = str(sec.get("body") or "")
        if head:
            doc.add_heading(head, level=1)
        for para in [p for p in body.split("\n")]:
            doc.add_paragraph(para)
    buf = io.BytesIO()
    doc.save(buf)
    return _save(dept, f"{_slug(title)}-{uuid.uuid4().hex[:6]}.docx", buf.getvalue())


def make_xlsx(dept: int, title: str, sheets: list[dict]) -> dict:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.remove(wb.active)
    for idx, sh in enumerate(sheets or [{"name": "Sheet1", "rows": []}]):
        ws = wb.create_sheet(title=str(sh.get("name") or f"Sheet{idx + 1}")[:31])
        for r, row in enumerate(sh.get("rows") or []):
            for c, val in enumerate(row or []):
                cell = ws.cell(row=r + 1, column=c + 1, value=val)
                if r == 0:
                    cell.font = Font(bold=True)
        for col in ws.columns:
            width = max((len(str(c.value)) if c.value is not None else 0) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(60, max(10, width + 4))
    buf = io.BytesIO()
    wb.save(buf)
    return _save(dept, f"{_slug(title)}-{uuid.uuid4().hex[:6]}.xlsx", buf.getvalue())


def make_pptx(dept: int, title: str, slides: list[dict]) -> dict:
    from pptx import Presentation
    from pptx.util import Pt

    prs = Presentation()
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = title or "演示文稿"
    for sl in slides or []:
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = str(sl.get("title") or "")
        body = s.placeholders[1].text_frame
        body.text = ""
        for i, b in enumerate(sl.get("bullets") or []):
            p = body.paragraphs[0] if i == 0 else body.add_paragraph()
            p.text = str(b)
            p.font.size = Pt(18)
    buf = io.BytesIO()
    prs.save(buf)
    return _save(dept, f"{_slug(title)}-{uuid.uuid4().hex[:6]}.pptx", buf.getvalue())


def _slug(text: str) -> str:
    keep = "".join(ch for ch in (text or "office") if ch.isalnum() or ch in "-_")
    return (keep or "office")[:40]


# ---------------------------------------------------------------- 预览
def preview_png(token: str, page: int) -> Path:
    dept, name = parse(token)
    src = FILES / name
    if not src.exists():
        raise HTTPException(404, "文件不存在")
    out = PREVIEW / token[:24]
    png = out / f"p{page}.png"
    if png.exists():
        return png
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            ["soffice", "--headless", "--norestore", "--convert-to", "pdf", "--outdir", tmp, str(src)],
            check=True, timeout=180, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        pdfs = list(Path(tmp).glob("*.pdf"))
        if not pdfs:
            raise HTTPException(500, "预览生成失败")
        subprocess.run(
            ["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile", "-r", "90", "-png",
             str(pdfs[0]), str(out / f"p{page}")],
            check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    if not png.exists():
        raise HTTPException(404, "该页不存在")
    return png


# ---------------------------------------------------------------- MCP
_load_index()

mcp = FastMCP("办公工具", transport_security=TransportSecuritySettings(
    enable_dns_rebinding_protection=False))


@mcp.tool(description="生成 Word 文档。sections_json 是 JSON 数组，元素形如 {\"heading\":\"一、总体情况\",\"body\":\"正文段落\"}")
def office_make_docx(title: str, sections_json: str) -> str:
    sections = json.loads(sections_json or "[]")
    return json.dumps(make_docx(DEPT.get(), title, sections), ensure_ascii=False)


@mcp.tool(description="生成 Excel 表格。sheets_json 是 JSON 数组，元素形如 {\"name\":\"台账\",\"rows\":[[\"姓名\",\"金额\"],[\"张三\",100]]}")
def office_make_xlsx(title: str, sheets_json: str) -> str:
    sheets = json.loads(sheets_json or "[]")
    return json.dumps(make_xlsx(DEPT.get(), title, sheets), ensure_ascii=False)


@mcp.tool(description="生成 PPT 演示文稿。slides_json 是 JSON 数组，元素形如 {\"title\":\"背景\",\"bullets\":[\"要点一\",\"要点二\"]}")
def office_make_pptx(title: str, slides_json: str) -> str:
    slides = json.loads(slides_json or "[]")
    return json.dumps(make_pptx(DEPT.get(), title, slides), ensure_ascii=False)


class MCPAuth:
    """从 Bearer 令牌识别部门，再交给 FastMCP 的 SSE 应用。"""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        raw = headers.get(b"authorization", b"").decode("latin-1").removeprefix("Bearer ").strip()
        dept = TOKENS.get(raw)
        if dept is None:
            return await JSONResponse({"detail": "unauthorized"}, status_code=401)(scope, receive, send)
        DEPT.set(dept)
        return await self.inner(scope, receive, send)


# ---------------------------------------------------------------- HTTP
app = FastAPI(title="CTAS 办公服务")
app.mount("/mcp", MCPAuth(mcp.sse_app()))


@app.get("/health")
def health():
    ok = shutil.which("soffice") is not None
    return {"ok": True, "soffice": ok, "tokens": len(TOKENS)}


@app.post("/make/docx")
async def http_docx(req: Request, x_dept_id: int = Header(0)):
    body = await req.json()
    return make_docx(x_dept_id, body.get("title", ""), body.get("sections") or [])


@app.post("/make/xlsx")
async def http_xlsx(req: Request, x_dept_id: int = Header(0)):
    body = await req.json()
    return make_xlsx(x_dept_id, body.get("title", ""), body.get("sheets") or [])


@app.post("/make/pptx")
async def http_pptx(req: Request, x_dept_id: int = Header(0)):
    body = await req.json()
    return make_pptx(x_dept_id, body.get("title", ""), body.get("slides") or [])


@app.get("/kit/{name}")
def kit(name: str):
    """办案技能包工具下载（zip）：非部门数据，登录后即可下载。"""
    p = KIT_DIR / os.path.basename(name)
    if not p.is_file():
        raise HTTPException(404, "工具包不存在")
    return FileResponse(p, filename=name, media_type="application/zip")


@app.get("/files/{token}")
def download(token: str, x_dept_id: int = Header(0)):
    dept, name = parse(token)
    if not x_dept_id or dept != x_dept_id:      # 不带部门（或部门不符）一律拒绝
        raise HTTPException(403, "无权访问该文件")
    path = FILES / name
    if not path.exists():
        raise HTTPException(404, "文件不存在")
    return FileResponse(path, filename=name)


@app.get("/preview/{token}/{page}")
def preview(token: str, page: int = 1, x_dept_id: int = Header(0)):
    dept, _ = parse(token)
    if not x_dept_id or dept != x_dept_id:      # 不带部门（或部门不符）一律拒绝
        raise HTTPException(403, "无权访问该文件")
    return FileResponse(preview_png(token, page), media_type="image/png")
