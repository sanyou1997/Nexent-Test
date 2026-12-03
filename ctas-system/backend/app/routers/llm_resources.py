"""大模型资源（仅平台管理员）：模型注册表、部门配额、场景路由、用量统计。

与 Nexent 的分工（平台不做模型路由，见 llm/provider.py）：
- 模型注册：模型在 Nexent「模型管理」里按租户登记，这里经北向接口 /models 只读展示（不回传密钥，只显示是否配置）；
- 场景路由：平台把 10 个业务场景各交给一个 Nexent 智能体（scene_agents），模型由智能体在 Nexent 里决定，
  这里可改「场景 → 智能体」，并显示各租户里该智能体当前用的模型；
- 部门配额：各部门共用同一套推理服务，按部门限制每日 / 每月交给 Nexent 的调用次数（app/llm_quota.py），
  并发上限见智能体并发闸门（app/agent_gate.py）；
- 用量统计：llm_calls（场景调用 + 对话 + 文书校对润色），只统计条数、用时、Token，不含内容。
"""
from __future__ import annotations

import ipaddress
import os
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import audit, llm_quota
from app import nexent_client as nx
from app.agent_gate import GATE
from app.database import get_db
from app.deps import require_roles
from app.models import Department, LLMCall, LLMQuota, User

router = APIRouter(prefix="/api/llm-resources", tags=["大模型资源"])

EXTRA_SCENES = {"chat": "智能体对话", "doc_review": "文书校对润色"}
MODEL_TYPES = {"llm": "大语言模型", "vlm": "视觉语言模型", "embedding": "向量模型", "multi_embedding": "多模态向量",
               "rerank": "重排序", "stt": "语音识别", "tts": "语音合成"}
CONNECT = {"available": "可用", "unavailable": "不可用", "detecting": "检测中", "not_detected": "未检测"}


def scene_label(tag: str | None) -> str:
    tag = tag or ""
    if tag in EXTRA_SCENES:
        return EXTRA_SCENES[tag]
    key = tag if tag in nx.SCENES else nx.scene_of(tag)
    return nx.SCENES[key][0] if key in nx.SCENES else (tag or "未标注")


def _location(base_url: str) -> tuple[str, str]:
    """(主机, 位置)：本机 / 内网 / 公网。只给主机名，不给路径与参数。"""
    host = (urlparse(base_url or "").hostname or "").lower()
    if not host:
        return "", "未知"
    if host in ("localhost", "host.docker.internal") or "." not in host:
        return host, "本机"
    try:
        ip = ipaddress.ip_address(host)
        return host, "本机" if ip.is_loopback else "内网" if ip.is_private else "公网"
    except ValueError:
        return host, "内网" if host.endswith((".local", ".lan", ".internal", ".intra", ".corp")) else "公网"


# ---------------------------------------------------------------- Nexent 模型与智能体（按租户，缓存 30 秒）

_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()
TTL = 30


def _tenants(db: Session) -> list[dict]:
    """平台租户 + （部门租户模式下）各业务部门的租户。"""
    base = nx.load_settings()
    out = [{"ref": nx.PLATFORM, "label": "平台租户", "dept_id": None, "opened": nx.is_ready(base), "cfg": base}]
    if base.get("tenant_mode") == "per_dept":
        for d in db.query(Department).filter(Department.is_system.is_(False)).order_by(Department.sort, Department.id).all():
            cfg = nx.settings_for_dept(d.id, False, base)
            out.append({"ref": cfg.get("tenant_ref"), "label": d.name, "dept_id": d.id,
                        "opened": bool(cfg.get("api_key")) and nx.is_ready(cfg), "cfg": cfg})
    return out


def _fetch(t: dict) -> dict:
    res = {"ref": t["ref"], "label": t["label"], "dept_id": t["dept_id"], "opened": t["opened"],
           "ok": False, "error": "", "models": [], "agents": {}}
    if not t["opened"]:
        res["error"] = "未开通" if t["dept_id"] else (nx.status(cfg=t["cfg"]).get("error") or "Nexent 未接入")
        return res
    try:
        raw_agents = nx.request(t["cfg"], "GET", "/agents", timeout=10)
        items = raw_agents.get("data") if isinstance(raw_agents, dict) else raw_agents
        for a in items or []:
            if isinstance(a, dict) and a.get("name"):
                res["agents"][a["name"]] = {
                    "display_name": a.get("display_name") or a["name"],
                    "model": a.get("model_name") or "",
                    "models": [m for m in (a.get("model_names") or []) if m],
                    # 同一个模型名可能对应多条记录（llm/vlm 或历史改名留下的重复），
                    # 统计「谁在用」必须按 model_id，否则同名模型会各自显示全部使用者。
                    "ids": [int(x) for x in (a.get("model_ids") or []) if str(x).isdigit()],
                    "available": a.get("is_available", True) is not False,
                }
        raw_models = nx.request(t["cfg"], "GET", "/models", timeout=10)
        items = raw_models.get("data") if isinstance(raw_models, dict) else raw_models
        for m in items or []:
            if not isinstance(m, dict):
                continue
            name = m.get("model_name") or ""
            host, loc = _location(m.get("base_url") or "")
            mid = m.get("model_id")
            used_by = sorted(n for n, a in res["agents"].items() if mid is not None and mid in a["ids"])
            res["models"].append({
                "id": m.get("model_id"), "name": name, "display_name": m.get("display_name") or name,
                "type": m.get("model_type") or "", "type_label": MODEL_TYPES.get(m.get("model_type") or "", m.get("model_type") or ""),
                "factory": m.get("model_factory") or "", "host": host, "location": loc,
                "status": m.get("connect_status") or "", "status_label": CONNECT.get(m.get("connect_status") or "", m.get("connect_status") or "未知"),
                "has_key": bool(m.get("api_key")),        # 只回传是否配置，密钥本身绝不出接口
                "max_tokens": m.get("max_tokens"), "used_by": used_by,
            })
        res["models"].sort(key=lambda x: (list(MODEL_TYPES).index(x["type"]) if x["type"] in MODEL_TYPES else 99, x["name"]))
        res["ok"] = True
    except nx.NexentError as e:
        res["error"] = str(e)
    except Exception as e:  # noqa: BLE001
        res["error"] = f"读取失败：{type(e).__name__}"
    return res


def registry(db: Session, force: bool = False) -> list[dict]:
    tenants = _tenants(db)
    now = time.time()
    todo, out = [], {}
    with _cache_lock:
        for t in tenants:
            hit = _cache.get(t["ref"])
            key = (t["opened"], (t["cfg"].get("api_key") or "")[-6:])
            if hit and not force and now - hit[0] < TTL and hit[1].get("_key") == key:
                out[t["ref"]] = hit[1]
            else:
                todo.append((t, key))
    if todo:
        with ThreadPoolExecutor(max_workers=min(6, len(todo))) as ex:
            for (t, key), r in zip(todo, ex.map(lambda x: _fetch(x[0]), todo)):
                r["_key"] = key
                out[t["ref"]] = r
                with _cache_lock:
                    _cache[t["ref"]] = (now, r)
    return [{k: v for k, v in out[t["ref"]].items() if k != "_key"} for t in tenants]


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


@router.get("/registry", summary="Nexent 模型注册表与场景路由（按租户）")
def get_registry(force: bool = False, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    cfg = nx.load_settings()
    tenants = registry(db, force)
    agents = cfg.get("scene_agents") or {}
    scenes = []
    for key, (name, desc, default) in nx.SCENES.items():
        agent = agents.get(key, "")
        scenes.append({"key": key, "name": name, "desc": desc, "default": default, "agent": agent,
                       "models": [{"ref": t["ref"], "label": t["label"],
                                   "model": (t["agents"].get(agent) or {}).get("model", "") if t["ok"] else "",
                                   "found": bool(agent and agent in t["agents"]) if t["ok"] else None,
                                   "available": (t["agents"].get(agent) or {}).get("available") if t["ok"] else None}
                                  for t in tenants]})
    platform_agents = next((t["agents"] for t in tenants if t["ref"] == nx.PLATFORM), {})
    return {
        "tenant_mode": cfg.get("tenant_mode") or "shared",
        "tenant_mode_label": nx.TENANT_MODES.get(cfg.get("tenant_mode") or "shared", ""),
        "tenants": [{k: v for k, v in t.items() if k != "agents"} | {"agent_count": len(t["agents"])} for t in tenants],
        "scenes": scenes,
        "agents": sorted(({"name": n, "display_name": a["display_name"], "model": a["model"]}
                          for n, a in platform_agents.items()), key=lambda a: a["name"]),
        "web_url": os.getenv("NEXENT_WEB_URL", "").strip().rstrip("/"),
    }


class RouteIn(BaseModel):
    scene: str
    agent: str = ""


@router.put("/routes", summary="设定场景 → Nexent 智能体")
def set_route(body: RouteIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    if body.scene not in nx.SCENES:
        raise HTTPException(400, "未知场景")
    agent = (body.agent or "").strip()
    if agent:
        plat = next((t for t in registry(db) if t["ref"] == nx.PLATFORM), None)
        if plat and plat["ok"] and agent not in plat["agents"]:
            raise HTTPException(400, f"平台租户里没有已发布的智能体「{agent}」")
    before = (nx.load_settings().get("scene_agents") or {}).get(body.scene, "")
    nx.save_settings({"scene_agents": {body.scene: agent}})
    clear_cache()
    audit.write_log(db, user.id, user.username, "scene_route_update", "system", body.scene,
                    {"scene": nx.SCENES[body.scene][0], "before": before, "after": agent})
    return {"ok": True, "scene": body.scene, "agent": agent}


# ---------------------------------------------------------------- 部门配额

def _dept_names(db: Session) -> dict[int, str]:
    return dict(db.query(Department.id, Department.name).all())


@router.get("/quotas", summary="部门调用配额与今日 / 本月用量")
def get_quotas(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    cfg = nx.load_settings()
    per_dept = cfg.get("tenant_mode") == "per_dept"
    tenants = cfg.get("dept_tenants") or {}
    quotas = {q.dept_id: q for q in db.query(LLMQuota).all()}
    used = llm_quota.usage(db)
    gate = GATE.snapshot()
    items = []
    for d in db.query(Department).order_by(Department.sort, Department.id).all():
        q = quotas.get(d.id)
        u = used.get(d.id, {"today": 0, "month": 0})
        tenant = "平台租户" if (not per_dept or d.is_system) else (
            "部门租户" if (tenants.get(str(d.id)) or {}).get("api_key") else "部门租户（未开通）")
        items.append({
            "dept_id": d.id, "code": d.code, "name": d.name, "is_system": bool(d.is_system), "enabled": bool(d.enabled),
            "tenant": tenant, "daily_limit": q.daily_limit if q else 0, "monthly_limit": q.monthly_limit if q else 0,
            "note": q.note if q else "", "today": u["today"], "month": u["month"],
            "updated_at": q.updated_at.strftime("%Y-%m-%d %H:%M") if q and q.updated_at else "",
        })
    return {"items": items, "gate": gate}


class QuotaIn(BaseModel):
    daily_limit: int = Field(0, ge=0, le=1_000_000)
    monthly_limit: int = Field(0, ge=0, le=10_000_000)
    note: str = ""


@router.put("/quotas/{dept_id}", summary="设定部门配额（0 = 不限）")
def set_quota(dept_id: int, body: QuotaIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    d = db.get(Department, dept_id)
    if not d:
        raise HTTPException(404, "部门不存在")
    if body.daily_limit and body.monthly_limit and body.daily_limit > body.monthly_limit:
        raise HTTPException(400, "日限额不能大于月限额")
    q = db.query(LLMQuota).filter(LLMQuota.dept_id == dept_id).first()
    before = {"daily_limit": q.daily_limit, "monthly_limit": q.monthly_limit} if q else {}
    if not q:
        q = LLMQuota(dept_id=dept_id)
        db.add(q)
    q.daily_limit, q.monthly_limit, q.note = body.daily_limit, body.monthly_limit, (body.note or "").strip()[:200]
    q.updated_by = user.id
    q.updated_at = datetime.utcnow()
    db.commit()
    audit.write_log(db, user.id, user.username, "llm_quota_update", "department", dept_id,
                    {"dept": d.name, "before": before, "after": {"daily_limit": q.daily_limit, "monthly_limit": q.monthly_limit}})
    return {"ok": True}


# ---------------------------------------------------------------- 用量统计

def usage_rows(db: Session, since=None):
    q = db.query(LLMCall.created_at, LLMCall.scene, LLMCall.provider, LLMCall.ok, LLMCall.latency_ms,
                 LLMCall.prompt_tokens, LLMCall.completion_tokens, LLMCall.dept_id, LLMCall.user_id, LLMCall.note)
    if since is not None:
        q = q.filter(LLMCall.created_at >= since)
    return q.all()


def summarize(rows) -> dict:
    sent = [r for r in rows if r.provider != llm_quota.SKIPPED]
    ok = [r for r in sent if r.ok]
    tin = sum(int(r.prompt_tokens or 0) for r in sent)
    tout = sum(int(r.completion_tokens or 0) for r in sent)
    return {
        "calls": len(sent), "ok": len(ok), "failed": len(sent) - len(ok),
        "skipped": len(rows) - len(sent),
        "success_rate": round(len(ok) * 100 / len(sent), 1) if sent else None,
        "avg_latency_ms": int(sum(int(r.latency_ms or 0) for r in ok) / len(ok)) if ok else None,
        "tokens": tin + tout, "tokens_in": tin, "tokens_out": tout,
        "token_calls": sum(1 for r in sent if (r.prompt_tokens or 0) or (r.completion_tokens or 0)),
    }


@router.get("", summary="用量统计（近 N 天）")
def overview(days: int = 7, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    days = max(1, min(int(days or 7), 90))
    since = llm_quota.day_start_utc(days - 1)
    rows = usage_rows(db, since)
    names = _dept_names(db)
    user_dept = dict(db.query(User.id, User.dept_id).all())

    def dept_of(r):
        return r.dept_id if r.dept_id is not None else user_dept.get(r.user_id) if r.user_id else None

    labels = [llm_quota.local_date(llm_quota.day_start_utc(i)) for i in range(days - 1, -1, -1)]
    day = {k: {"calls": 0, "ok": 0, "tokens": 0} for k in labels}
    scene: dict[str, list] = defaultdict(list)
    dept: dict = defaultdict(list)
    reasons = Counter()
    for r in rows:
        k = llm_quota.local_date(r.created_at)
        if r.provider != llm_quota.SKIPPED and k in day:
            day[k]["calls"] += 1
            day[k]["ok"] += 1 if r.ok else 0
            day[k]["tokens"] += int(r.prompt_tokens or 0) + int(r.completion_tokens or 0)
        scene[scene_label(r.scene)].append(r)
        dept[dept_of(r)].append(r)
        if not r.ok and r.note:
            reasons[r.note[:60]] += 1
    first = db.query(LLMCall.created_at).filter(
        (LLMCall.prompt_tokens > 0) | (LLMCall.completion_tokens > 0)).order_by(LLMCall.id).first()
    return {
        "days": days, "kpi": summarize(rows), "all_time": summarize(usage_rows(db)),
        "daily": [{"date": k, **v} for k, v in day.items()],
        "by_scene": sorted(({"scene": k, **summarize(v)} for k, v in scene.items()), key=lambda x: -x["calls"]),
        "by_dept": sorted(({"dept_id": k, "name": names.get(k, "系统任务") if k else "系统任务", **summarize(v)}
                           for k, v in dept.items()), key=lambda x: -x["calls"]),
        "failures": [{"reason": k, "count": n} for k, n in reasons.most_common(8)],
        "token_since": llm_quota.local_date(first[0]) if first else "",
        "gate": GATE.snapshot(),
    }
