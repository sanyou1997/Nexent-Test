"""Nexent 北向接口接入层（CTAS 作为业务系统，调用 Nexent 已发布的智能体与会话能力）。

接入方式：Nexent 北向 API（/nb/v1/*），Bearer API Key 鉴权。
- 租户模式（tenant_mode）：
  · shared   全平台一个 Nexent 租户（管理员在「系统管理 → Nexent 接入」配置的 Key），Nexent 侧会话都记在该账号下；
  · per_dept 每个业务部门一个 Nexent 租户（dept_tenants：部门 id → 该租户账号的 Key）。部门账号触发的全部 AI 调用
    （场景智能体、智能体对话、附件、会话查看）都走本部门租户，Nexent 里的会话、附件、调用记录也按部门分开；
    本部门租户未开通时 AI 功能不可用，绝不回落到共享租户。平台管理员与系统任务用平台租户（上面那个 Key）。
  智能体在各租户里由同一份脚本安装（docker/nexent/install_scene_agents.py），定义只有一份。
- 会话归属由 CTAS 自己的 nexent_conversations 表登记（含所在租户），保证每个 CTAS 用户只看得到自己的会话。

配置持久化在 BASE_DIR/data/nexent_settings.json（data/ 不进版本库，Key 不会被提交）；
未配置时回落到环境变量 NEXENT_BASE_URL / NEXENT_API_KEY / NEXENT_DEFAULT_AGENT。
Key 只在服务端使用，任何接口都只返回脱敏后的尾号，不回传明文。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

try:  # openai 3.x 依赖的是 httpx2（API 与 httpx 一致）；两者择一可用即可
    import httpx  # type: ignore
except ImportError:  # pragma: no cover
    import httpx2 as httpx  # type: ignore

from app.agent_gate import BUSY, GATE
from app.config import BASE_DIR

SETTINGS_FILE = Path(os.getenv("NEXENT_SETTINGS_FILE") or (BASE_DIR / "data" / "nexent_settings.json"))
DEFAULT_BASE_URL = "http://127.0.0.1:5013"

_lock = threading.Lock()
_status_cache: dict[str, Any] = {"at": 0.0, "value": None, "by_key": {}}
_STATUS_TTL = 15.0


# ----------------------------- 场景智能体 -----------------------------
# 平台所有大模型调用按「场景」交给一个 Nexent 智能体处理；用哪个模型、挂哪些知识库与工具都在 Nexent 里配，
# 平台不做模型路由。key = 场景，value = (名称, 说明, 默认智能体名)
SCENES: dict[str, tuple[str, str, str]] = {
    "extract": ("要素抽取", "报告字段补空、审理材料字段、流水表头映射等结构化抽取（JSON）", "ctas_extract"),
    "writing": ("文书起草与润色", "立案决定书、审理报告、申诉决定书、廉政回复、模板文书的起草润色", "ctas_writer"),
    # 文书审查只看文本本身（条款引用已由平台法规库确定性核对），用不带工具的写作智能体，响应快
    "review": ("文书审查", "文书连贯性、逻辑矛盾、前后表述一致性复核", "ctas_writer"),
    "law_qa": ("法规问答", "基于本地法规库的党纪法规问答（逐条出处）", "ctas_law_qa"),
    "minutes": ("谈话纪要", "谈话 / 会议录音转写后的结构化纪要", "ctas_writer"),
    "analysis": ("研判分析", "审理协审、类案比对等需要推理的分析（经数据凭证只取本部门数据）", "ctas_analyst"),
    "doc_assist": ("文书助手", "文书起草、文书校验页的对话操作：查模板、按要素起草、校验、核对法规引用", "ctas_doc_assistant"),
    "data_assist": ("数据分析助手", "资金流水分析、数据碰撞页的对话操作：流水筛查、碰撞试算、命中查询", "ctas_data_assistant"),
    "casekit_assist": ("办案技能包", "办案技能包页的对话操作：查询银行流水批量转换结果（两两转账、共同对手、账户、存取现）与人物关系", "casekit_skillpack"),
    "ocr_assist": ("材料识别助手", "材料识别页的对话操作：整理识别文本、提取要素、归纳要点（只处理用户附带的识别结果）", "ctas_ocr_assistant"),
    "asr_assist": ("录音转写助手", "录音转写页的对话操作：查转写稿、整理纪要与要点、时间线、矛盾点", "ctas_asr_assistant"),
}
# 代码里各调用点的 scene 标签 → 场景
SCENE_ALIASES = {
    "extract": "extract", "petition_summary": "extract", "bank": "extract",
    "document": "writing", "assistant": "writing", "education": "writing", "mode_test": "writing",
    "verify": "review", "qa": "law_qa", "minutes": "minutes", "analyze": "analysis", "analysis": "analysis",
}


def scene_of(tag: str) -> str:
    return SCENE_ALIASES.get(tag or "", "writing")


# ----------------------------- 配置 -----------------------------

def _env_defaults() -> dict:
    return {
        "enabled": True,
        "base_url": os.getenv("NEXENT_BASE_URL", DEFAULT_BASE_URL),
        "api_key": os.getenv("NEXENT_API_KEY", ""),
        "default_agent": os.getenv("NEXENT_DEFAULT_AGENT", ""),
        "attach_context_default": True,
        "timeout": int(os.getenv("NEXENT_TIMEOUT", "600") or 600),
        "scene_agents": {k: v[2] for k, v in SCENES.items()},
        "tenant_mode": "shared",
        "dept_tenants": {},
    }


TENANT_MODES = {"shared": "全平台共用一个 Nexent 租户", "per_dept": "每个部门一个 Nexent 租户"}
PLATFORM = ""          # 会话所在租户标记：空 = 平台租户；部门租户为 "dept:<部门 id>"


def load_settings() -> dict:
    """平台租户的配置（平台管理员、系统任务、识别服务配置读取用）；部门调用请用 settings_for_user / settings_for_dept。"""
    cfg = _env_defaults()
    try:
        if SETTINGS_FILE.exists():
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                sa = saved.pop("scene_agents", None)
                cfg.update({k: v for k, v in saved.items() if k in cfg})
                if isinstance(sa, dict):
                    cfg["scene_agents"].update({k: v for k, v in sa.items() if k in SCENES and v is not None})
    except Exception:
        pass
    return cfg


def save_settings(patch: dict) -> dict:
    with _lock:
        cfg = load_settings()
        for k in ("enabled", "base_url", "default_agent", "attach_context_default", "timeout"):
            if k in patch and patch[k] is not None:
                cfg[k] = patch[k]
        if isinstance(patch.get("scene_agents"), dict):
            cfg["scene_agents"].update({k: (v or "") for k, v in patch["scene_agents"].items() if k in SCENES})
        if patch.get("tenant_mode") in TENANT_MODES:
            cfg["tenant_mode"] = patch["tenant_mode"]
        if isinstance(patch.get("dept_tenants"), dict):      # {部门 id: {api_key, email, tenant, code, name} | None}
            tenants = dict(cfg.get("dept_tenants") or {})
            for k, v in patch["dept_tenants"].items():
                if v is None:
                    tenants.pop(str(k), None)
                elif isinstance(v, dict):
                    cur = dict(tenants.get(str(k)) or {})
                    cur.update({x: str(v[x]).strip() for x in ("api_key", "email", "tenant", "code", "name") if v.get(x)})
                    cur["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    tenants[str(k)] = cur
            cfg["dept_tenants"] = tenants
        # Key：传非空才更新；clear_api_key=True 显式清空
        if patch.get("clear_api_key"):
            cfg["api_key"] = ""
        elif patch.get("api_key"):
            cfg["api_key"] = str(patch["api_key"]).strip()
        cfg["base_url"] = (cfg.get("base_url") or DEFAULT_BASE_URL).strip()
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    invalidate_status()
    return cfg


def mask_key(key: str) -> str:
    key = key or ""
    if not key:
        return ""
    return "••••" + key[-4:] if len(key) > 4 else "••••"


def public_settings(cfg: dict | None = None) -> dict:
    """给前端看的配置（Key 脱敏）。"""
    cfg = cfg or load_settings()
    return {
        "enabled": bool(cfg.get("enabled")),
        "base_url": cfg.get("base_url") or "",
        "api_root": api_root(cfg),
        "has_api_key": bool(cfg.get("api_key")),
        "api_key_masked": mask_key(cfg.get("api_key", "")),
        "default_agent": cfg.get("default_agent") or "",
        "attach_context_default": bool(cfg.get("attach_context_default", True)),
        "timeout": int(cfg.get("timeout") or 600),
        "web_url": os.getenv("NEXENT_WEB_URL", "").strip().rstrip("/"),
        "gate": GATE.snapshot(),
        "scene_agents": cfg.get("scene_agents") or {},
        "scenes": [{"key": k, "name": v[0], "desc": v[1], "default": v[2]} for k, v in SCENES.items()],
        "tenant_mode": cfg.get("tenant_mode") or "shared",
        "tenant_modes": TENANT_MODES,
        "dept_tenants": {k: {"email": v.get("email", ""), "tenant": v.get("tenant", ""), "code": v.get("code", ""),
                             "name": v.get("name", ""), "has_api_key": bool(v.get("api_key")),
                             "api_key_masked": mask_key(v.get("api_key", "")), "updated_at": v.get("updated_at", "")}
                         for k, v in (cfg.get("dept_tenants") or {}).items()},
    }


# ----------------------------- 按部门取配置 -----------------------------

def _dept_of_user(user_id) -> tuple[int | None, bool]:
    """(部门 id, 是否系统管理部门)。查不到返回 (None, False)。"""
    if not user_id:
        return None, False
    try:
        from app.database import SessionLocal
        from app.models import Department, User
        db = SessionLocal()
        try:
            u = db.get(User, int(user_id))
            d = db.get(Department, u.dept_id) if u and u.dept_id else None
            return (d.id if d else None), bool(d and d.is_system) or bool(u and u.role == "admin")
        finally:
            db.close()
    except Exception:
        return None, False


def settings_for_dept(dept_id: int | None, is_system: bool = False, base: dict | None = None) -> dict:
    """某部门应使用的 Nexent 配置。共享模式 / 系统管理部门：平台租户；部门租户模式：该部门租户
    （未开通时 api_key 为空 → is_ready 为假，调用方据此报「本部门未开通」，不回落到共享租户）。"""
    cfg = dict(base or load_settings())
    cfg["tenant_ref"] = PLATFORM
    cfg["dept_id"] = dept_id              # 并发闸门按部门计数（共享租户模式下也区分部门）
    if cfg.get("tenant_mode") != "per_dept" or is_system:
        return cfg
    t = (cfg.get("dept_tenants") or {}).get(str(dept_id or "")) or {}
    cfg["api_key"] = t.get("api_key", "")
    cfg["tenant_ref"] = f"dept:{dept_id}" if dept_id else "dept:none"
    cfg["tenant_name"] = t.get("name", "")
    if not cfg["api_key"]:
        cfg["not_ready_reason"] = "本部门的 Nexent 租户尚未开通，智能体暂不可用，请联系平台管理员"
    return cfg


def settings_for_user(user_id) -> dict:
    dept_id, is_system = _dept_of_user(user_id)
    if not user_id:                       # 系统任务：平台租户
        is_system = True
    return settings_for_dept(dept_id, is_system)


def settings_for_ref(tenant_ref: str | None) -> dict:
    """按会话登记的租户标记取配置（查看 / 续聊旧会话时，会话在哪个租户就去哪个租户）。"""
    base = load_settings()
    ref = tenant_ref or PLATFORM
    if ref == PLATFORM:
        cfg = dict(base)
        cfg["tenant_ref"] = PLATFORM
        return cfg
    try:
        dept_id = int(ref.split(":", 1)[1])
    except (IndexError, ValueError):
        dept_id = None
    t = (base.get("dept_tenants") or {}).get(str(dept_id or "")) or {}
    cfg = dict(base)
    cfg.update(api_key=t.get("api_key", ""), tenant_ref=ref, tenant_name=t.get("name", ""))
    return cfg


def api_root(cfg: dict) -> str:
    """规范化北向接口根地址：允许填 http://host:5013、http://host:3000/api 或完整 …/nb/v1。"""
    base = (cfg.get("base_url") or DEFAULT_BASE_URL).strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = "http://" + base
    return base if base.endswith("/nb/v1") else base + "/nb/v1"


def is_ready(cfg: dict) -> bool:
    return bool(cfg.get("enabled") and cfg.get("api_key") and cfg.get("base_url"))


def auth_headers(cfg: dict, extra: dict | None = None) -> dict:
    h = {"Authorization": f"Bearer {cfg.get('api_key', '')}"}
    if extra:
        h.update(extra)
    return h


def invalidate_status() -> None:
    _status_cache["at"] = 0.0
    _status_cache["value"] = None
    _status_cache["by_key"] = {}


class NexentError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _explain(resp) -> str:
    try:
        detail = resp.json().get("detail")
    except Exception:
        detail = (resp.text or "")[:200]
    if resp.status_code == 401:
        return "Nexent 拒绝了 API Key（401），请检查 Key 是否有效或已被撤销"
    if resp.status_code == 403:
        return f"Nexent 拒绝访问（403）：{detail or '无权限'}"
    if resp.status_code == 404:
        return f"Nexent 未找到资源（404）：{detail or ''}"
    if resp.status_code == 429:
        return "Nexent 请求过于频繁（429），请稍后再试"
    return f"Nexent 返回 {resp.status_code}：{detail or '未知错误'}"


# 智能体运行报错多为英文技术信息，先换成使用者看得懂的话（原文附在后面，便于运维定位）
_ERROR_HINTS: list[tuple[tuple[str, ...], str]] = [
    (("maximum context", "context length", "context_length", "max_model_len", "too many tokens", "prompt is too long"),
     "内容超过了大模型一次能处理的长度，请精简提问、减少附件，或新建会话再问"),
    (("out of memory", "outofmemory", "oom", "npu oom", "cuda oom"),
     "模型服务显存不足，请稍后再试；反复出现请联系管理员检查模型服务的并发设置"),
    (("429", "rate limit", "too many requests"), "模型服务当前请求较多，请稍后再试"),
    (("apiconnectionerror", "connection error", "connecterror", "connection refused", "model_connection_error",
      "name or service not known", "name resolution"),
     "连接不上大模型服务，请联系管理员检查模型服务是否启动、地址是否可达"),
    (("timeout", "timed out"), "大模型响应超时，请稍后重试"),
    (("401", "invalid api key", "authentication", "unauthorized"), "模型服务拒绝了访问凭据，请管理员检查 Nexent「模型配置」"),
    (("model not found", "does not exist", "model_not_found"), "模型服务里找不到智能体所用的模型，请管理员检查 Nexent「模型配置」"),
]


def friendly_error(msg: Any) -> str:
    raw = " ".join(str(msg or "").split())
    if not raw:
        return "智能体运行出错，请重试"
    low = raw.lower()
    for keys, text in _ERROR_HINTS:
        if any(re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", low) for k in keys):
            return f"{text}（{raw[:160]}）"
    if re.search(r"[\u4e00-\u9fff]", raw):      # 已是中文提示，原样给出
        return raw[:400]
    return f"智能体运行出错，请重试；反复出现请把括号内信息发给管理员（{raw[:200]}）"


# ----------------------------- 同步调用 -----------------------------

def history_answer(cfg: dict, conversation_id: int, tries: int = 3) -> str:
    """会话记录里最后一条智能体回答。Nexent 偶发把回答当作思考过程流出、结束时的 final_answer 为空，
    但会话记录里有完整回答：流式与非流式调用都用它兜底（记录可能稍后才落库，短暂重试）。"""
    for i in range(tries):
        try:
            hist = request(cfg, "GET", f"/conversations/{conversation_id}")
            msgs = [m for m in ((hist.get("data") or {}).get("history") or []) if m.get("role") in ("user", "assistant")]
            # 只认会话最后一条就是回答的情况：本轮没有回答时，不能拿上一轮的回答顶替
            last = msgs[-1] if msgs else {}
            if last.get("role") == "assistant" and isinstance(last.get("content"), str) and last["content"].strip():
                return last["content"]
        except Exception:
            pass
        if i + 1 < tries:
            time.sleep(0.6)
    return ""


def request(cfg: dict, method: str, path: str, *, timeout: float = 20.0, **kw) -> Any:
    """调用北向接口（非流式），返回 JSON；失败抛 NexentError。"""
    url = api_root(cfg) + path
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as c:
            resp = c.request(method, url, headers=auth_headers(cfg, kw.pop("headers", None)), **kw)
    except httpx.TimeoutException:
        raise NexentError("连接 Nexent 超时，请确认服务地址与网络", 504)
    except httpx.HTTPError as e:
        raise NexentError(f"无法连接 Nexent（{api_root(cfg)}）：{type(e).__name__}", 502)
    if resp.status_code >= 400:
        raise NexentError(_explain(resp), 502 if resp.status_code >= 500 else resp.status_code)
    try:
        return resp.json()
    except Exception:
        return {}


def health(cfg: dict) -> bool:
    try:
        with httpx.Client(timeout=5.0, trust_env=False) as c:
            r = c.get(api_root(cfg) + "/health")
        return r.status_code == 200
    except Exception:
        return False


def normalize_agent(a: dict) -> dict:
    name = a.get("name") or ""
    return {
        "name": name,
        "display_name": a.get("display_name") or name,
        "description": a.get("description") or a.get("business_description") or "",
        "greeting": a.get("greeting_message") or "",
        "author": a.get("author") or "",
        "version_name": a.get("version_name") or "",
        "version_no": a.get("current_version_no"),
        "available": a.get("is_available", True) is not False,
        "unavailable_reasons": a.get("unavailable_reasons") or [],
        "tool_count": len(a.get("tools") or []),
    }


def list_agents(cfg: dict) -> list[dict]:
    data = request(cfg, "GET", "/agents")
    items = data.get("data") if isinstance(data, dict) else data
    agents = [normalize_agent(a) for a in (items or []) if isinstance(a, dict) and a.get("name")]
    # 默认智能体置顶，其余按显示名排序
    default = (cfg.get("default_agent") or "").strip()
    agents.sort(key=lambda a: (a["name"] != default, a["display_name"]))
    return agents


def status(force: bool = False, cfg: dict | None = None) -> dict:
    """连接状态（顶栏状态灯用），按 Key 分别缓存 15 秒，避免每次刷新页面都打 Nexent。cfg 缺省为平台租户。"""
    now = time.time()
    cfg = cfg or load_settings()
    ck = (cfg.get("tenant_ref") or "") + "|" + (cfg.get("api_key") or "")[-8:]
    hit = _status_cache["by_key"].get(ck)
    if not force and hit and now - hit[0] < _STATUS_TTL:
        return hit[1]
    out = {
        "enabled": bool(cfg.get("enabled")),
        "configured": bool(cfg.get("api_key")),
        "reachable": False,
        "authorized": False,
        "agent_count": 0,
        "default_agent": cfg.get("default_agent") or "",
        "attach_context_default": bool(cfg.get("attach_context_default", True)),
        "error": "",
    }
    if not cfg.get("enabled"):
        out["error"] = "管理员已停用 Nexent 接入"
    elif not cfg.get("api_key"):
        out["reachable"] = health(cfg)
        out["error"] = cfg.get("not_ready_reason") or "尚未配置 Nexent API Key"
    else:
        out["reachable"] = health(cfg)
        if not out["reachable"]:
            out["error"] = f"无法连接 Nexent 北向接口（{api_root(cfg)}）"
        else:
            try:
                out["agent_count"] = len(list_agents(cfg))
                out["authorized"] = True
            except NexentError as e:
                out["error"] = str(e)
    out["tenant_mode"] = cfg.get("tenant_mode") or "shared"
    out["tenant_name"] = cfg.get("tenant_name") or ("" if out["tenant_mode"] == "shared" else "平台租户")
    _status_cache["by_key"][ck] = (now, out)
    return out


def async_client(cfg: dict):
    t = float(cfg.get("timeout") or 600)
    # trust_env=False：Nexent 是内网服务，不走系统代理（本机若设了 HTTP_PROXY 会把 127.0.0.1 也转发出去）
    return httpx.AsyncClient(timeout=httpx.Timeout(t, connect=10.0), trust_env=False)


# ----------------------------- 同步调用智能体（场景智能体用） -----------------------------

_CITE_MARK = re.compile(r"\[\[[a-zA-Z]?\d+\]\]")


def strip_citations(text: str) -> str:
    """去掉 Nexent 知识库检索留在答案里的引用标记（如 [[a5]]）：平台不渲染引用卡片，留着会原样显示、写进文书。"""
    return _CITE_MARK.sub("", text or "")


def _add_tokens(acc: list[int], content) -> None:
    """累加 Nexent token_count 事件（每个推理步骤一条）。"""
    try:
        d = json.loads(content) if isinstance(content, str) else (content or {})
        acc[0] += int(d.get("step_input_tokens") or 0)
        acc[1] += int(d.get("step_output_tokens") or 0)
    except Exception:
        pass


def run_agent(cfg: dict, agent_name: str, query: str, *, timeout: float = 300, meta: dict | None = None) -> dict:
    """同步调用一个已发布智能体并取得最终答案。

    返回 {"text", "conversation_id", "error"}；只取主智能体的最终答案（subagent_start 声明的子智能体不计入），
    流里拿不到时以 Nexent 已持久化的会话记录兜底。
    """
    ticket = GATE.wait(cfg.get("dept_id"), timeout=min(timeout, 60))
    if ticket is None:
        return {"text": "", "conversation_id": None, "error": BUSY, "queued_out": True, "tokens": (0, 0)}
    try:
        return _run_agent(cfg, agent_name, query, timeout=timeout, meta=meta)
    finally:
        GATE.leave(ticket)


def _run_agent(cfg: dict, agent_name: str, query: str, *, timeout: float, meta: dict | None) -> dict:
    out: dict[str, Any] = {"text": "", "conversation_id": None, "error": "", "tokens": (0, 0)}
    tokens = [0, 0]
    payload = {"agent_name": agent_name, "query": query, "final_answer_mode": "complete",
               "meta_data": {"source": "ctas", **(meta or {})}}
    sub_ids: set[str] = set()
    answer = ""
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0), trust_env=False) as c:
            with c.stream("POST", api_root(cfg) + "/chat/run", json=payload,
                          headers=auth_headers(cfg, {"Content-Type": "application/json"})) as resp:
                if resp.status_code >= 400:
                    resp.read()
                    out["error"] = _explain(resp)
                    return out
                buf = ""
                for chunk in resp.iter_text():
                    buf += chunk.replace("\r\n", "\n")
                    while "\n\n" in buf:
                        raw, buf = buf.split("\n\n", 1)
                        data = "\n".join(ln[5:].lstrip() for ln in raw.splitlines() if ln.startswith("data:"))
                        if not data:
                            continue
                        try:
                            ev = json.loads(data)
                        except Exception:
                            continue
                        et = ev.get("type")
                        if et == "conversation_created":
                            try:
                                out["conversation_id"] = int((ev.get("content") or {}).get("conversation_id"))
                            except Exception:
                                pass
                        elif et == "subagent_start":
                            inv = ev.get("invocation_id")
                            if not inv:
                                try:
                                    inv = json.loads(ev.get("content") or "{}").get("invocation_id")
                                except Exception:
                                    inv = None
                            if inv:
                                sub_ids.add(inv)
                        elif et == "final_answer" and ev.get("invocation_id") not in sub_ids:
                            t = ev.get("content")
                            if isinstance(t, str) and t:
                                answer = t if ev.get("answer_phase") in (None, "complete") else answer + t
                        elif et == "token_count":
                            _add_tokens(tokens, ev.get("content"))
                        elif et == "error":
                            out["error"] = friendly_error(ev.get("content"))
    except httpx.TimeoutException:
        out["error"] = f"智能体响应超时（>{int(timeout)}s）"
    except httpx.HTTPError as e:
        out["error"] = f"无法连接 Nexent：{type(e).__name__}"
    if not answer.strip() and out["conversation_id"] and not out["error"]:
        answer = history_answer(cfg, out["conversation_id"])
    out["tokens"] = (tokens[0], tokens[1])
    out["text"] = strip_citations(answer).strip()
    if not out["text"] and not out["error"]:
        out["error"] = "智能体没有返回内容"
    return out
