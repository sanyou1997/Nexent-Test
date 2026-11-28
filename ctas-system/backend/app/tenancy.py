"""部门（租户）隔离 v3：工具化平台 + 部门间数据严格隔离。

一、平台定位
- 平台只提供工具类功能（材料识别、录音转写、档案数字化、文书起草与校验、资金流水分析、数据碰撞、法规问答、
  历史报告检索、智能体）与审理辅助系统（原 CTAS 审理辅助专项系统：审理台账、送审材料）。信访、线索、案件、
  党风、巡察、预警督办、廉政档案等业务办理模块已下线（历史数据保留在库中，不再有任何入口）。
- 部门：第一 / 第二 / 第三监督检查室、审查调查室；系统管理部门只放平台管理员。

二、隔离规则（部门 = 隔离单位）
- 每个部门只看得到本部门上传的数据，以及由这些数据产生的过程与结果数据（识别文本、转写稿、抽取字段、
  分析结论、命中清单、文书草稿与版本、智能体会话、审计轨迹…）。没有跨部门的数据范围、没有移交授权。
- 平台共享内容（法规库、平台文书模板、平台校验规则与白名单、平台报告语料）各部门只读，由平台管理员维护；
  部门自己新建的模板、规则、报告只对本部门可见。
- 平台管理员只做平台管理：看不到各部门的数据（管理员自己的数据归系统管理部门），审计页面看全量审计记录。

三、实现
- 过滤在 ORM 层统一施加（do_orm_execute + with_loader_criteria），覆盖 query / get / count / 批量 update / delete；
  新建记录在 flush 前自动归属操作人部门（子表随父记录），部门账号对共享内容的写入在 flush 前拦截（403）。
- 请求的范围挂在 Session.info（deps.get_current_user 设置）；启动脚本与后台任务的 Session 不带范围（系统上下文）。
- 需要跨部门的系统操作显式加 execution_options(tenancy_bypass=True)（仅平台管理员页面的统计 / 审计）。
- 接口按模块把关（check_api_access）：部门未开通的模块，接口直接 403。
- 智能体经 MCP 取数：平台在每轮对话里附带短时效的部门数据凭证（issue_ticket），MCP 工具凭凭证限定到
  发起人所在部门；没有凭证只能查平台共享的法规库。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import event, inspect as sa_inspect, or_
from sqlalchemy.orm import Session, with_loader_criteria

from app.config import settings
from app.models import (
    Alert, AlertFeedback, Appeal, AuditLog, Case, DataGrant, Department, DeptGrantable, DeptOwned,
    DeptOwnedOrShared, DispositionSuggestion, Document, DocumentVersion, HistoricalReport, ImportBatch,
    InspectionFinding, Inspection, Interrogation, IntegrityReplyRecord, KeywordWhitelist, Petition, PlatformMeta,
    ReportFinding, ReportReference, SharedReadOnly, Trial, TrialMaterial, User, VerifyRule,
)

SCOPE_KEY = "ctas.scope"
BYPASS = {"tenancy_bypass": True}

# ============================ 模块目录（前后端共用，前端从接口取） ============================
# kind：base 始终可用 / ctas 审理辅助系统 / tool 工具 / knowledge 知识与智能 / system 仅平台管理员
MODULES: list[dict] = [
    {"key": "workbench", "label": "我的工作台", "group": "工作台", "kind": "base"},
    {"key": "trials", "label": "审理台账", "group": "审理辅助", "kind": "ctas"},
    {"key": "ctas-materials", "label": "送审材料", "group": "审理辅助", "kind": "ctas"},
    {"key": "ocr", "label": "材料识别", "group": "材料处理", "kind": "tool"},
    {"key": "transcripts", "label": "录音转写", "group": "材料处理", "kind": "tool"},
    {"key": "archives", "label": "档案数字化", "group": "材料处理", "kind": "tool"},
    {"key": "documents", "label": "文书起草", "group": "文书工具", "kind": "tool"},
    {"key": "verify", "label": "文书校验", "group": "文书工具", "kind": "tool"},
    {"key": "bank", "label": "资金流水分析", "group": "数据分析", "kind": "tool"},
    {"key": "supervise", "label": "数据碰撞", "group": "数据分析", "kind": "tool"},
    {"key": "agents", "label": "智能体中心", "group": "知识与智能", "kind": "knowledge"},
    {"key": "qa", "label": "法规问答", "group": "知识与智能", "kind": "knowledge"},
    {"key": "regulations", "label": "法规库", "group": "知识与智能", "kind": "knowledge"},
    {"key": "historical-reports", "label": "历史报告库", "group": "知识与智能", "kind": "knowledge"},
    {"key": "departments", "label": "部门与权限", "group": "系统管理", "kind": "system"},
    {"key": "users", "label": "用户管理", "group": "系统管理", "kind": "system"},
    {"key": "audit", "label": "审计日志", "group": "系统管理", "kind": "system"},
    {"key": "nexent-settings", "label": "Nexent 接入", "group": "系统管理", "kind": "system"},
    {"key": "recognition-settings", "label": "识别服务", "group": "系统管理", "kind": "system"},
]
MODULE_LABEL = {m["key"]: m["label"] for m in MODULES}
ASSIGNABLE = [m["key"] for m in MODULES if m["kind"] in ("ctas", "tool", "knowledge")]
ALWAYS = frozenset(m["key"] for m in MODULES if m["kind"] == "base")
KIND_LABEL = {"ctas": "审理辅助", "tool": "工具", "knowledge": "知识与智能"}

# 接口前缀 → 可访问该接口的模块（具备任一即可）。未列出的为公共服务（识别、文书、法规、智能体对话等），
# 其数据仍受行级隔离约束。
API_MODULES: dict[str, set[str]] = {
    "trials": {"trials", "ctas-materials"},
    "trial-materials": {"ctas-materials", "trials"},
    "appeals": {"trials"},
    "transcripts": {"transcripts"},
    "archives": {"archives"},
    "verify": {"verify", "documents"},
    "bank": {"bank"},
    "supervise": {"supervise"},
    "datasets": {"supervise"},
    "alerts": {"supervise"},
    "qa": {"qa"},
    "historical-reports": {"historical-reports", "trials"},
}
ADMIN_ONLY_APIS = {"audit"}

# 默认部门（首次启动 / 布局迁移时建立；之后由平台管理员在「部门与权限」中维护）
DEFAULT_DEPTS = [
    {"code": "SYS", "name": "系统管理部门", "sort": 0, "is_system": True,
     "description": "平台管理员所在部门：维护账号、部门、法规库与平台共享模板；看不到各部门的数据。"},
    {"code": "JC1", "name": "第一监督检查室", "sort": 10,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
    {"code": "JC2", "name": "第二监督检查室", "sort": 20,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
    {"code": "JC3", "name": "第三监督检查室", "sort": 30,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
    {"code": "SC", "name": "审查调查室", "sort": 40,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
]
NAMES = {d["code"]: d["name"] for d in DEFAULT_DEPTS}
DEMO_DEPT = "SC"                      # 演示数据（示范案件、演示数据集等）归属部门
LEGACY_MERGE = {"XF": "SC", "SL": "SC"}   # v2 部门撤销：账号与数据并入
LEGACY_ROLES = ("xinfang", "banan", "shenli")
# v2 默认的部门说明（描述的是数据范围 / 移交）：升级时若未被改过，换成 v3 说明
LEGACY_DESCRIPTIONS = {
    "SYS": "平台管理员所在部门；平台管理员不受部门数据范围限制。",
    "SC": "线索处置、审查调查、监督预警；移送审理后可跟踪审理进度。",
}
LAYOUT_KEY, LAYOUT = "dept_layout", "v3-tools"

# 子表随父记录归属（新建时与回填共用）
INHERIT = {
    DocumentVersion: (Document, "document_id"),
    TrialMaterial: (Trial, "trial_id"),
    AlertFeedback: (Alert, "alert_id"),
    ReportFinding: (HistoricalReport, "report_id"),
    DispositionSuggestion: (Petition, "petition_id"),
    Interrogation: (Case, "case_id"),
    InspectionFinding: (Inspection, "inspection_id"),
}

PRIVATE = (DeptOwned, DeptGrantable)            # 只对本部门可见
OWNED_ANY = (DeptOwned, DeptGrantable, DeptOwnedOrShared)
SHARED_MSG = "平台共享内容只读（由平台管理员维护）；如需调整，可复制为本部门内容后修改"


def _mapped_classes():
    from app.database import Base
    return [m.class_ for m in Base.registry.mappers]


def owned_classes():
    return [c for c in _mapped_classes() if issubclass(c, OWNED_ANY)]


# ============================ 范围 ============================

@dataclass(frozen=True)
class Scope:
    user_id: int | None
    dept_id: int | None                   # None = 无部门：只看得到平台共享内容
    modules: frozenset[str] | None        # None = 全部模块（平台管理员）
    label: str = ""
    admin: bool = False                   # 平台管理员：可维护平台共享内容，但看不到各部门数据

    def has_module(self, key: str) -> bool:
        return self.modules is None or key in self.modules


def dept_modules(dept: Department) -> frozenset[str]:
    return frozenset((set(dept.modules or []) & set(ASSIGNABLE)) | ALWAYS)


def build_scope(db: Session, user: User) -> Scope:
    if user.role == "admin":
        return Scope(user.id, user.dept_id, None, "平台管理员", admin=True)
    dept = db.get(Department, user.dept_id) if user.dept_id else None
    if not dept:   # 未分配部门：只有工作台，看不到任何部门数据
        return Scope(user.id, None, ALWAYS, "未分配部门")
    if not dept.enabled:
        raise HTTPException(403, "所属部门已停用，请联系管理员")
    return Scope(user.id, dept.id, dept_modules(dept), dept.name)


def apply_scope(db: Session, scope: Scope | None) -> None:
    if scope is None:
        db.info.pop(SCOPE_KEY, None)
    else:
        db.info[SCOPE_KEY] = scope


def current_scope(db: Session) -> Scope | None:
    return db.info.get(SCOPE_KEY)


def check_api_access(path: str, user: User, scope: Scope) -> None:
    """接口级模块把关：路径 /api/<段>/...，段在 API_MODULES 中则须开通其一。"""
    parts = path.split("/")
    if len(parts) < 3 or parts[1] != "api":
        return
    seg = parts[2]
    if seg in ADMIN_ONLY_APIS and user.role != "admin":
        raise HTTPException(403, "仅平台管理员可访问")
    need = API_MODULES.get(seg)
    if need and scope.modules is not None and not (need & scope.modules):
        names = "、".join(MODULE_LABEL.get(k, k) for k in sorted(need))
        raise HTTPException(403, f"本部门未开通相关功能模块（{names}），请联系管理员")


# ============================ ORM 钩子 ============================

def _criteria(scope: Scope, write: bool):
    did = scope.dept_id if scope.dept_id is not None else -1    # 无部门：私有数据一条都不匹配
    shared_ok = not write or scope.admin                        # 共享行：读都可见，批量写仅管理员
    opts = [
        with_loader_criteria(DeptOwned, lambda cls: cls.dept_id == did, include_aliases=True),
        with_loader_criteria(DeptGrantable, lambda cls: cls.dept_id == did, include_aliases=True),
    ]
    if shared_ok:
        opts.append(with_loader_criteria(
            DeptOwnedOrShared, lambda cls: or_(cls.dept_id.is_(None), cls.dept_id == did), include_aliases=True))
    else:
        opts.append(with_loader_criteria(DeptOwnedOrShared, lambda cls: cls.dept_id == did, include_aliases=True))
    return opts


def _on_execute(state) -> None:
    scope: Scope | None = state.session.info.get(SCOPE_KEY)
    if scope is None or state.execution_options.get("tenancy_bypass"):
        return
    if state.is_select:
        # 已加载对象的属性刷新（如 commit 后过期重载）不再过滤：对象本身已在范围内或由本请求创建
        if state.is_column_load or state.is_relationship_load:
            return
        state.statement = state.statement.options(*_criteria(scope, write=False))
    elif state.is_update or state.is_delete:
        mapper = state.bind_mapper
        if mapper is not None and issubclass(mapper.class_, SharedReadOnly) and not scope.admin:
            raise HTTPException(403, SHARED_MSG)
        state.statement = state.statement.options(*_criteria(scope, write=True))


def _orig_dept(obj):
    hist = sa_inspect(obj).attrs.dept_id.history
    if hist.deleted:
        return hist.deleted[0]
    return obj.dept_id


def _assign_new(session: Session, obj, scope: Scope | None) -> None:
    if obj.dept_id is not None:
        return
    rule = INHERIT.get(type(obj))
    if rule:
        parent_cls, fk = rule
        pid = getattr(obj, fk, None)
        parent = session.get(parent_cls, pid, execution_options=BYPASS) if pid else None
        if parent is not None:
            if parent.dept_id is None and isinstance(obj, DeptOwnedOrShared):
                if scope is not None and not scope.admin:
                    raise HTTPException(403, SHARED_MSG)
                return            # 共享记录的子表仍为共享
            obj.dept_id = parent.dept_id
            return
    if scope is None:
        return                    # 系统上下文：由调用方指定归属，或启动时兜底回填
    if scope.admin and isinstance(obj, DeptOwnedOrShared):
        return                    # 平台管理员新建的模板 / 规则 / 报告语料为平台共享
    obj.dept_id = scope.dept_id


def _on_before_flush(session: Session, _ctx, _instances) -> None:
    scope: Scope | None = session.info.get(SCOPE_KEY)
    for obj in list(session.new):
        if isinstance(obj, SharedReadOnly) and scope is not None and not scope.admin:
            raise HTTPException(403, SHARED_MSG)
        if isinstance(obj, OWNED_ANY):
            _assign_new(session, obj, scope)
            if (scope is not None and obj.dept_id is not None and obj.dept_id != scope.dept_id
                    and not scope.admin):
                raise HTTPException(403, "不能为其他部门创建数据")
    if scope is None or scope.admin:
        return
    for obj in list(session.dirty) + list(session.deleted):
        deleted = obj in session.deleted
        if not deleted and not session.is_modified(obj, include_collections=False):
            continue
        if isinstance(obj, SharedReadOnly):
            raise HTTPException(403, SHARED_MSG)
        if isinstance(obj, OWNED_ANY):
            orig = _orig_dept(obj)
            if orig is None and isinstance(obj, DeptOwnedOrShared):
                raise HTTPException(403, SHARED_MSG)
            if orig != scope.dept_id or (not deleted and obj.dept_id != scope.dept_id):
                raise HTTPException(403, "不能修改其他部门的数据")


def install(session_factory) -> None:
    event.listen(session_factory, "do_orm_execute", _on_execute)
    event.listen(session_factory, "before_flush", _on_before_flush)


def dept_name(db: Session, dept_id: int | None) -> str:
    if not dept_id:
        return ""
    d = db.get(Department, dept_id)
    return d.name if d else ""


def dept_id_by_code(db: Session, code: str) -> int | None:
    d = db.query(Department).filter(Department.code == code).first()
    return d.id if d else None


# ============================ 智能体数据凭证（MCP） ============================
# Nexent 只有一个租户、一个 MCP 令牌，工具调用不带平台用户身份。平台在每轮对话里附带一个
# 短时效、HMAC 签名的凭证（部门 + 发起人 + 过期时间），MCP 数据工具凭它把查询限定到该部门。

TICKET_PREFIX = "ctk1"
TICKET_TTL = 4 * 3600


def _key(purpose: bytes) -> bytes:
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), purpose, hashlib.sha256).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def issue_ticket(user_id: int | None, dept_id: int | None, ttl: int = TICKET_TTL) -> str:
    body = _b64(json.dumps({"d": dept_id, "u": user_id, "e": int(time.time()) + ttl,
                            "n": secrets.token_hex(4)}, separators=(",", ":")).encode("utf-8"))
    sig = _b64(hmac.new(_key(b"ctas-data-ticket-v1"), body.encode("ascii"), hashlib.sha256).digest()[:18])
    return f"{TICKET_PREFIX}.{body}.{sig}"


def scope_for_ticket(db: Session, ticket: str) -> Scope | None:
    """校验凭证并返回对应部门的范围；凭证无效 / 过期 / 部门停用返回 None。"""
    try:
        prefix, body, sig = (ticket or "").strip().split(".")
        if prefix != TICKET_PREFIX:
            return None
        want = _b64(hmac.new(_key(b"ctas-data-ticket-v1"), body.encode("ascii"), hashlib.sha256).digest()[:18])
        if not hmac.compare_digest(sig, want):
            return None
        data = json.loads(_unb64(body))
        if int(data.get("e", 0)) < time.time() or not data.get("d"):
            return None
    except Exception:
        return None
    d = db.get(Department, int(data["d"]))
    if not d or not d.enabled or d.is_system:
        return None
    return Scope(data.get("u"), d.id, dept_modules(d), d.name)


def sign_ref(kind: str, value: str, dept_id: int | None) -> str:
    """给交给前端的外部引用（如 Nexent 附件对象名）签名，回传时校验确属本部门上传。"""
    msg = f"{kind}|{dept_id or 0}|{value}".encode("utf-8")
    return _b64(hmac.new(_key(b"ctas-ref-v1"), msg, hashlib.sha256).digest()[:18])


def check_ref(kind: str, value: str, dept_id: int | None, sig: str) -> bool:
    return bool(sig) and hmac.compare_digest(sign_ref(kind, value, dept_id), str(sig))


# ============================ MCP 部门令牌 ============================

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return "ctas_" + secrets.token_urlsafe(32)


def scope_for_mcp_token(db: Session, token: str) -> Scope | None:
    if not token:
        return None
    h = hash_token(token)
    for d in db.query(Department).filter(Department.mcp_token_hash != "", Department.enabled.is_(True)).all():
        if hmac.compare_digest(d.mcp_token_hash or "", h):
            return Scope(None, d.id, dept_modules(d), d.name)
    return None


# ============================ 启动：部门布局、账号、数据归属 ============================

def _ensure_depts(db: Session) -> tuple[dict[str, int], int]:
    have = {d.code: d for d in db.query(Department).all()}
    added = 0
    for spec in DEFAULT_DEPTS:
        d = have.get(spec["code"])
        if d is None:
            d = Department(code=spec["code"], name=spec["name"], description=spec["description"],
                           sort=spec["sort"], is_system=spec.get("is_system", False), data_scope="self",
                           modules=list(ASSIGNABLE), scope_dept_ids=[], enabled=True)
            hit = db.query(Department).filter(Department.name == spec["name"]).first()
            if hit is not None:      # 同名部门已存在（编码不同）：沿用它
                hit.code = spec["code"]
                d = hit
            else:
                db.add(d)
                added += 1
            db.flush()
            have[spec["code"]] = d
    return {c: d.id for c, d in have.items()}, added


def _ensure_accounts(db: Session, by_code: dict[str, int]) -> int:
    from app.security import hash_password
    from app.seed import USERS
    have = {u.username for u in db.query(User).all()}
    added = 0
    for username, pwd, real_name, role, code in USERS:
        if username in have:
            continue
        db.add(User(username=username, password_hash=hash_password(pwd), real_name=real_name, role=role,
                    dept_id=by_code.get(code)))
        added += 1
    db.flush()
    return added


def _migrate_layout(db: Session, by_code: dict[str, int]) -> dict:
    """一次性：v2（信访室 / 审查调查室 / 案件审理室 + 数据范围 + 移交授权）→ v3（四个工具部门，严格隔离）。"""
    info = {"merged_depts": [], "moved_users": 0, "moved_rows": 0, "grants_dropped": 0, "roles": 0}
    sys_id = by_code["SYS"]
    # 1) 撤销 v2 的信访室、案件审理室：账号与数据并入审查调查室，再删除部门定义
    for old_code, new_code in LEGACY_MERGE.items():
        old = db.query(Department).filter(Department.code == old_code).first()
        if old is None or old.is_system:
            continue
        target = by_code[new_code]
        info["moved_users"] += db.query(User).filter(User.dept_id == old.id).update(
            {User.dept_id: target}, synchronize_session=False)
        for cls in owned_classes():
            info["moved_rows"] += (db.query(cls).filter(cls.dept_id == old.id)
                                   .execution_options(**BYPASS).update({cls.dept_id: target},
                                                                      synchronize_session=False))
        info["merged_depts"].append(f"{old.name} → {NAMES[new_code]}")
        db.delete(old)
    db.flush()
    # 2) 不再有跨部门数据范围与移交授权
    info["grants_dropped"] = db.query(DataGrant).delete(synchronize_session=False)
    for d in db.query(Department).all():   # 业务模块下线后，各部门默认开通全部工具与审理辅助
        d.data_scope, d.scope_dept_ids, d.modules = "self", [], list(ASSIGNABLE)
        if LEGACY_DESCRIPTIONS.get(d.code) == (d.description or ""):
            d.description = next(x["description"] for x in DEFAULT_DEPTS if x["code"] == d.code)
    # 3) 岗位：旧版信访岗 / 办案岗 / 审理岗统一为业务人员
    info["roles"] = db.query(User).filter(User.role.in_(LEGACY_ROLES)).update(
        {User.role: "staff"}, synchronize_session=False)
    for u in db.query(User).filter(User.role == "admin", User.dept_id.is_(None)).all():
        u.dept_id = sys_id
    db.flush()
    # 4) 新纳入隔离的表（升级前全平台共享）：部门账号上传 / 新建的归其部门，其余保持平台共享
    users = {u.id: u for u in db.query(User).all()}

    def dept_of(uid):
        u = users.get(uid or 0)
        return u.dept_id if (u and u.role != "admin" and u.dept_id) else None

    for cls, attr, keep_shared in ((HistoricalReport, "uploaded_by", True), (VerifyRule, "created_by", True),
                                   (KeywordWhitelist, "created_by", True), (ReportReference, "user_id", False),
                                   (ImportBatch, "created_by", False)):
        for obj in db.query(cls).filter(cls.dept_id.is_(None)).all():
            did = dept_of(getattr(obj, attr, None))
            if did is None and not keep_shared:
                did = sys_id
            if did is not None:
                obj.dept_id = did
                info["moved_rows"] += 1
    db.flush()
    for f in db.query(ReportFinding).filter(ReportFinding.dept_id.is_(None)).all():
        parent = db.get(HistoricalReport, f.report_id) if f.report_id else None
        if parent is not None and parent.dept_id is not None:
            f.dept_id = parent.dept_id
    # 5) 审计记录归操作人部门（管理员 → 系统管理部门；无账号的系统记录保持空，只在管理员审计页可见）
    for uid, u in users.items():
        if u.dept_id:
            db.query(AuditLog).filter(AuditLog.user_id == uid, AuditLog.dept_id.is_(None)).update(
                {AuditLog.dept_id: u.dept_id}, synchronize_session=False)
    db.flush()
    return info


def bootstrap(db: Session) -> dict:
    """幂等：建默认部门与演示账号；首次升级到 v3 时执行一次部门布局迁移。"""
    by_code, added = _ensure_depts(db)
    info: dict = {"depts": added}
    meta = db.get(PlatformMeta, LAYOUT_KEY)
    if meta is None or meta.value != LAYOUT:
        info["layout"] = _migrate_layout(db, by_code)
        by_code = {d.code: d.id for d in db.query(Department).all()}
        info["accounts"] = _ensure_accounts(db, by_code)
        if meta is None:
            db.add(PlatformMeta(key=LAYOUT_KEY, value=LAYOUT, updated_at=datetime.utcnow()))
        else:
            meta.value, meta.updated_at = LAYOUT, datetime.utcnow()
    for u in db.query(User).filter(User.role == "admin", User.dept_id.is_(None)).all():
        u.dept_id = by_code["SYS"]
    db.commit()
    return {k: v for k, v in info.items() if v}


def backfill(db: Session) -> int:
    """兜底：系统上下文写入、未指定归属的私有数据，按经办人部门回填；查不到经办部门的归系统管理部门
    （宁可谁也看不到，也不落到别的部门）。审计记录不回填（无账号的系统记录只在管理员审计页可见）。"""
    sys_id = dept_id_by_code(db, "SYS")
    users = {u.id: u for u in db.query(User).all()}

    def creator_dept(obj) -> int | None:
        for attr in ("created_by", "uploaded_by", "user_id", "owner_id", "updated_by"):
            u = users.get(getattr(obj, attr, None) or 0)
            if u and u.dept_id:
                return u.dept_id
        return None

    n = 0
    for cls, (parent_cls, fk) in INHERIT.items():
        if issubclass(cls, DeptOwnedOrShared):
            continue
        for obj in db.query(cls).filter(cls.dept_id.is_(None)).all():
            parent = db.get(parent_cls, getattr(obj, fk)) if getattr(obj, fk, None) else None
            obj.dept_id = (parent.dept_id if parent else None) or creator_dept(obj) or sys_id
            n += 1
    doc_owner: dict[int, int] = {}
    for t in db.query(Trial).filter(Trial.dept_id.isnot(None)).all():
        for did in (t.report_doc_id, t.decision_doc_id):
            if did:
                doc_owner[did] = t.dept_id
    for a in db.query(Appeal).filter(Appeal.decision_doc_id.isnot(None), Appeal.dept_id.isnot(None)).all():
        doc_owner[a.decision_doc_id] = a.dept_id
    for r in db.query(IntegrityReplyRecord).filter(IntegrityReplyRecord.document_id.isnot(None),
                                                   IntegrityReplyRecord.dept_id.isnot(None)).all():
        doc_owner[r.document_id] = r.dept_id
    for cls in owned_classes():
        if cls in INHERIT or cls is AuditLog or issubclass(cls, DeptOwnedOrShared):
            continue
        for obj in db.query(cls).filter(cls.dept_id.is_(None)).all():
            obj.dept_id = (doc_owner.get(obj.id) if cls is Document else None) or creator_dept(obj) or sys_id
            n += 1
    db.commit()
    return n


def touch(dept: Department) -> None:
    dept.updated_at = datetime.utcnow()

