"""部门（租户）隔离 v3：工具化平台 + 部门间数据严格隔离。

一、平台定位
- 平台只提供工具类功能（材料识别、录音转写、文书起草与校验、资金流水分析、数据碰撞、法规问答、
  历史报告检索、智能体）与审理辅助系统（原 CTAS 审理辅助专项系统：审理台账、送审材料）。信访、线索、案件、
  党风、巡察、预警督办、廉政档案等业务办理模块和档案数字化已下线（历史数据保留在库中，不再有任何入口）。
- 部门：第一 / 第二 / 第三监督检查室、审查调查室、案件审理室；系统管理部门放平台管理员与委领导账号。
- 智慧审理（统计面板、审理台账、送审材料、申诉复查、数据管理）只归案件审理室办理；委领导与平台管理员只读查看。

二、隔离规则（部门 = 隔离单位）
- 每个部门只看得到本部门上传的数据，以及由这些数据产生的过程与结果数据（识别文本、转写稿、抽取字段、
  分析结论、命中清单、文书草稿与版本、智能体会话、审计轨迹…）。没有跨部门的数据范围、没有移交授权。
- 平台共享内容（法规库、平台文书模板、平台校验规则与白名单、平台报告语料）各部门只读，由平台管理员维护；
  部门自己新建的模板、规则、报告只对本部门可见。
- 平台管理员只做平台管理：看不到各部门的数据（管理员自己的数据归系统管理部门），审计页面看全量审计记录。
- 唯一的例外是审理数据：委领导（leader）与平台管理员（admin）可只读查看案件审理室的审理事项、送审材料、申诉与
  审理文书（Scope.trial_depts）。只读由三层保证：接口按请求方法拦截、批量写的过滤条件不放宽、flush 前再校验。
  智能体凭证（MCP ticket）不带这一范围，查看账号也不开放 AI 协审，审理内容不会进入平台租户。

三、实现
- 过滤在 ORM 层统一施加（do_orm_execute + with_loader_criteria），覆盖 query / get / count / 批量 update / delete；
  新建记录在 flush 前自动归属操作人部门（子表随父记录），部门账号对共享内容的写入在 flush 前拦截（403）。
- 请求的范围挂在 Session.info（deps.get_current_user 设置）；启动脚本与后台任务的 Session 不带范围（系统上下文）。
- 需要跨部门的系统操作显式加 execution_options(tenancy_bypass=True)（仅平台管理员页面的统计 / 审计）。
- 接口按模块把关（check_api_access）：部门未开通的模块，接口直接 403。
- 智能体经 MCP 取数：平台在每轮对话里附带短时效的部门数据凭证（issue_ticket），MCP 工具凭凭证限定到
  发起人所在部门；没有凭证只能查平台共享的法规库。平台管理员的凭证绑定系统管理部门（只见平台共享内容与
  系统管理部门自己的数据）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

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

log = logging.getLogger("ctas.tenancy")
SCOPE_KEY = "ctas.scope"
BYPASS = {"tenancy_bypass": True}

# ============================ 模块目录（前后端共用，前端从接口取） ============================
# kind：base 始终可用 / ctas 智慧审理 / tool 工具 / knowledge 知识库与智能体 / system 仅平台管理员
# group：与侧边栏一致的原分组；各部门的业务工具归「本部门业务」（「部门与权限」按它分组）
MODULES: list[dict] = [
    {"key": "workbench", "label": "我的工作台", "group": "工作台", "kind": "base"},
    {"key": "clue", "label": "线索研判", "group": "本部门业务", "kind": "tool"},
    {"key": "integrity", "label": "廉政档案画像", "group": "本部门业务", "kind": "tool"},
    {"key": "case-ledger", "label": "办案台账与统计", "group": "本部门业务", "kind": "tool"},
    {"key": "alerts", "label": "监督预警", "group": "本部门业务", "kind": "tool"},
    {"key": "petition", "label": "智慧信访", "group": "本部门业务", "kind": "tool"},
    {"key": "case-mgmt", "label": "智慧案管", "group": "本部门业务", "kind": "tool"},
    {"key": "conduct", "label": "智慧党风", "group": "本部门业务", "kind": "tool"},
    {"key": "inspection", "label": "智慧巡察", "group": "本部门业务", "kind": "tool"},
    {"key": "trial-dashboard", "label": "审理统计面板", "group": "智慧审理", "kind": "ctas"},
    {"key": "trials", "label": "审理台账", "group": "智慧审理", "kind": "ctas"},
    {"key": "ctas-materials", "label": "送审材料", "group": "智慧审理", "kind": "ctas"},
    {"key": "trial-data", "label": "审理数据管理", "group": "智慧审理", "kind": "ctas"},
    {"key": "ocr", "label": "材料识别", "group": "材料处理", "kind": "tool"},
    {"key": "transcripts", "label": "录音转写", "group": "材料处理", "kind": "tool"},
    {"key": "documents", "label": "文书起草", "group": "文书工具", "kind": "tool"},
    {"key": "verify", "label": "文书校验", "group": "文书工具", "kind": "tool"},
    {"key": "bank", "label": "资金流水分析", "group": "数据分析", "kind": "tool"},
    {"key": "supervise", "label": "数据碰撞", "group": "数据分析", "kind": "tool"},
    {"key": "casekit", "label": "办案技能包", "group": "数据分析", "kind": "tool"},
    {"key": "kb", "label": "知识库（总览、工作台、导入、治理）", "group": "知识库", "kind": "knowledge"},
    {"key": "regulations", "label": "法规库", "group": "知识库", "kind": "knowledge"},
    {"key": "dept-kb", "label": "本部门资料库", "group": "知识库", "kind": "knowledge"},
    {"key": "historical-reports", "label": "历史报告库", "group": "知识库", "kind": "knowledge"},
    {"key": "agents", "label": "清风智鉴 / 智能体对话", "group": "智能体中心", "kind": "knowledge"},
    {"key": "office", "label": "办公类智能体（智能体对话「办公」分类）", "group": "智能体中心", "kind": "base"},
    {"key": "qa", "label": "法规问答", "group": "智能体中心", "kind": "knowledge"},
    {"key": "departments", "label": "部门与权限", "group": "系统管理", "kind": "system"},
    {"key": "users", "label": "用户管理", "group": "系统管理", "kind": "system"},
    {"key": "audit", "label": "审计日志", "group": "系统管理", "kind": "system"},
    {"key": "nexent-settings", "label": "Nexent 接入", "group": "系统管理", "kind": "system"},
    {"key": "recognition-settings", "label": "识别服务", "group": "系统管理", "kind": "system"},
    {"key": "admin-console", "label": "管理控制台", "group": "系统管理", "kind": "system"},
    {"key": "llm-resources", "label": "大模型资源", "group": "系统管理", "kind": "system"},
]
MODULE_LABEL = {m["key"]: m["label"] for m in MODULES}
ASSIGNABLE = [m["key"] for m in MODULES if m["kind"] in ("ctas", "tool", "knowledge")]
ALWAYS = frozenset(m["key"] for m in MODULES if m["kind"] == "base")
TRIAL_MODULES = frozenset(m["key"] for m in MODULES if m["kind"] == "ctas")
# 委领导账号可用的模块：智慧审理（只读）+ 知识库 + 智能体中心
LEADER_MODULES = frozenset(ALWAYS | TRIAL_MODULES | {"agents", "qa", "regulations", "historical-reports", "kb"})
# 业务板块专属模块：默认只开给对应部门（新建库与一次性升级共用），其他部门由平台管理员按需开通
BOARD_DEFAULTS: dict[str, tuple[str, ...]] = {
    "clue": ("JC1", "JC2", "JC3", "SC"),
    "integrity": ("JC1", "JC2", "JC3", "SC"),
    "alerts": ("JC1", "JC2", "JC3", "SC"),
    "case-ledger": ("SC", "AJGL"),
    "petition": ("XFS",),
    "case-mgmt": ("AJGL",),
    "conduct": ("DFZF",),
    "inspection": ("XCB",),
}
KIND_LABEL = {"ctas": "智慧审理", "tool": "工具", "knowledge": "知识库与智能体"}

# 接口前缀 → 可访问该接口的模块（具备任一即可）。未列出的为公共服务（识别、文书、法规、智能体对话等），
# 其数据仍受行级隔离约束。
API_MODULES: dict[str, set[str]] = {
    "trial-dashboard": {"trial-dashboard"},
    "trial-data": {"trial-data"},
    "trials": {"trials", "ctas-materials"},
    "trial-materials": {"ctas-materials", "trials"},
    "appeals": {"trials"},
    "transcripts": {"transcripts"},
    "verify": {"verify", "documents"},
    "bank": {"bank"},
    "supervise": {"supervise"},
    "casekit": {"casekit"},
    "datasets": {"supervise"},
    "alerts": {"supervise", "alerts"},
    "kb": {"kb"},
    "clue": {"clue"},
    "integrity": {"integrity"},
    "case-ledger": {"case-ledger"},
    "petition": {"petition"},
    "case-mgmt": {"case-mgmt"},
    "conduct": {"conduct"},
    "inspection": {"inspection"},
    "qa": {"qa"},
    "historical-reports": {"historical-reports", "trials"},
    "dept-kb": {"dept-kb"},
    "plaza": {"agents", "office"},
}
ADMIN_ONLY_APIS = {"audit", "admin", "llm-resources"}
# 审理数据接口：查看账号（委领导、平台管理员）只能读；列出的 POST 只做核对计算，不改数据
TRIAL_APIS = {"trials", "trial-materials", "appeals", "trial-data", "trial-dashboard"}
TRIAL_READ_POSTS = {"/api/trial-materials/completeness"}
TRIAL_READONLY_MSG = "当前账号对审理数据只有查看权限；办理请使用案件审理室账号"

# 默认部门（首次启动 / 布局迁移时建立；之后由平台管理员在「部门与权限」中维护）
DEFAULT_DEPTS = [
    {"code": "SYS", "name": "系统管理部门", "sort": 0, "is_system": True,
     "description": "平台管理员与委领导账号所在部门：维护账号、部门、法规库与平台共享模板；只读查看审理数据，看不到其他部门的数据。"},
    {"code": "JC1", "name": "第一监督检查室", "sort": 10,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
    {"code": "JC2", "name": "第二监督检查室", "sort": 20,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
    {"code": "JC3", "name": "第三监督检查室", "sort": 30,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
    {"code": "SC", "name": "审查调查室", "sort": 40,
     "description": "只看得到本室上传的材料及其识别、分析、生成结果。"},
    {"code": "AJSL", "name": "案件审理室", "sort": 50,
     "description": "办理智慧审理（统计面板、台账、送审材料、申诉复查、数据管理）；委领导与平台管理员只读查看本室审理数据。"},
    # 按业务板块补齐的部门（2026-12）：开通哪些模块由平台管理员在「部门与权限」中调整
    {"code": "XFS", "name": "信访室", "sort": 60,
     "description": "智慧信访：信访件识别、要素抽取、疑似重复比对与受理质检。只看得到本室上传的材料及其处理结果。"},
    {"code": "AJGL", "name": "案件监督管理室", "sort": 70,
     "description": "智慧案管：线索台账校验、程序时限提示、文书校核与质量评查辅助。只看得到本室上传的材料及其处理结果。"},
    {"code": "DFZF", "name": "党风政风监督室", "sort": 80,
     "description": "智慧党风：报表勾稽与口径校验、监督清单、谈话提纲与通报草稿。只看得到本室上传的材料及其处理结果。"},
    {"code": "XCB", "name": "巡察工作办公室", "sort": 90,
     "description": "智慧巡察：调阅资料检索、谈话要点梳理、问题底稿与报告初稿辅助。只看得到本室上传的材料及其处理结果。"},
]
BUSINESS_DEPTS = ("XFS", "AJGL", "DFZF", "XCB")   # 2026-12 新增的业务部门（已有平台升级时补建演示账号）
BUSINESS_DEPTS_KEY = "business_depts"
DEFAULT_DEPTS_KEY = "default_depts"   # 已建过的默认部门编码（逗号分隔）：建过的不再补建
TRIAL_DEPT = "AJSL"                   # 审理数据归属部门
NAMES = {d["code"]: d["name"] for d in DEFAULT_DEPTS}
DEMO_DEPT = "SC"                      # 演示数据（示范案件、演示数据集等）归属部门
LEGACY_MERGE = {"XF": "SC", "SL": "SC"}   # v2 部门撤销：账号与数据并入
LEGACY_ROLES = ("xinfang", "banan", "shenli")
VIEWER_ROLES = ("admin", "leader")    # 可只读查看审理数据的角色
# v2 默认的部门说明（描述的是数据范围 / 移交）：升级时若未被改过，换成 v3 说明
LEGACY_DESCRIPTIONS = {
    "SYS": "平台管理员所在部门；平台管理员不受部门数据范围限制。",
    "SC": "线索处置、审查调查、监督预警；移送审理后可跟踪审理进度。",
}
LAYOUT_KEY, LAYOUT = "dept_layout", "v3-tools"
TRIAL_OFFICE_KEY, TRIAL_OFFICE = "trial_office", "v1"    # 审理辅助收归案件审理室（一次性迁移）
DEPT_KB_KEY = "dept_kb_module"        # 新增「本部门资料库」模块：已有业务部门一并开通（一次性，之后由管理员调整）
CASEKIT_KEY = "casekit_module"        # 新增「办案技能包」模块：已开通资金流水分析的部门一并开通（一次性）
BOARDS_KEY = "board_modules"          # 按 11 个业务板块补的模块：清风智鉴开给全部业务部门，板块专属模块按 BOARD_DEFAULTS（一次性）
OLD_SYS_DESCRIPTION = "平台管理员所在部门：维护账号、部门、法规库与平台共享模板；看不到各部门的数据。"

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
# 查看账号（委领导、平台管理员）可跨部门只读的表；审理文书按审理事项逐份取（linked_document），不整表放开
TRIAL_READ = (Trial, TrialMaterial, Appeal, Case)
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
    trial_depts: frozenset[int] = frozenset()   # 可只读查看其审理数据的部门（委领导、平台管理员）

    def has_module(self, key: str) -> bool:
        return self.modules is None or key in self.modules


def dept_modules(dept: Department) -> frozenset[str]:
    return frozenset((set(dept.modules or []) & set(ASSIGNABLE)) | ALWAYS)


def build_scope(db: Session, user: User) -> Scope:
    if user.role in VIEWER_ROLES:
        tid = dept_id_by_code(db, TRIAL_DEPT)
        view = frozenset([tid]) if tid else frozenset()
        if user.role == "admin":
            return Scope(user.id, user.dept_id, None, "平台管理员", admin=True, trial_depts=view)
        return Scope(user.id, user.dept_id, LEADER_MODULES, "委领导", trial_depts=view)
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


def check_api_access(path: str, user: User, scope: Scope, method: str = "GET") -> None:
    """接口级模块把关：路径 /api/<段>/...，段在 API_MODULES 中则须开通其一；审理数据对查看账号只读。"""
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
    if (seg in TRIAL_APIS and scope.trial_depts and method.upper() not in ("GET", "HEAD", "OPTIONS")
            and path.rstrip("/") not in TRIAL_READ_POSTS):
        raise HTTPException(403, TRIAL_READONLY_MSG)


# ============================ ORM 钩子 ============================

@lru_cache(maxsize=64)
def _viewer_criteria(did: int, trial_depts: frozenset[int]) -> tuple:
    """查看账号的读条件：审理表放宽到案件审理室，其余表与普通账号相同（逐表声明，不与 mixin 条件叠加）。"""
    opts = []
    for cls in owned_classes():
        if cls in TRIAL_READ:
            crit = cls.dept_id.in_(sorted({did, *trial_depts}))
        elif issubclass(cls, DeptOwnedOrShared):
            crit = or_(cls.dept_id.is_(None), cls.dept_id == did)
        else:
            crit = cls.dept_id == did
        opts.append(with_loader_criteria(cls, crit, include_aliases=True))
    return tuple(opts)


def _criteria(scope: Scope, write: bool):
    did = scope.dept_id if scope.dept_id is not None else -1    # 无部门：私有数据一条都不匹配
    if scope.trial_depts and not write:
        return list(_viewer_criteria(did, scope.trial_depts))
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
            if scope is not None and scope.trial_depts and isinstance(obj, TRIAL_READ):
                raise HTTPException(403, TRIAL_READONLY_MSG)
    if scope is None:
        return
    if scope.trial_depts:      # 查看账号：审理数据不可改（含平台管理员）
        for obj in list(session.dirty) + list(session.deleted):
            if isinstance(obj, (*TRIAL_READ, Document, DocumentVersion)) and _orig_dept(obj) in scope.trial_depts and (
                    obj in session.deleted or session.is_modified(obj, include_collections=False)):
                raise HTTPException(403, TRIAL_READONLY_MSG)
    if scope.admin:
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


def is_viewer(db: Session) -> bool:
    """当前请求是否为审理数据查看账号（委领导、平台管理员）。"""
    s = current_scope(db)
    return bool(s and s.trial_depts)


def linked_document(db: Session, doc_id: int | None) -> Document | None:
    """审理事项 / 申诉上挂的文书。调用方须先按范围取到该事项；查看账号凭事项读文书，普通账号仍受部门隔离。"""
    if not doc_id:
        return None
    return db.get(Document, doc_id, execution_options=BYPASS if is_viewer(db) else {})


def trial_logs(db: Session, resource_type: str, resource_id: int):
    """某审理事项 / 申诉的流程轨迹查询（同上：先取到事项再查轨迹）。"""
    q = db.query(AuditLog).filter(AuditLog.resource_type == resource_type,
                                  AuditLog.resource_id == str(resource_id))
    if is_viewer(db):
        q = q.filter(AuditLog.dept_id.in_(current_scope(db).trial_depts)).execution_options(**BYPASS)
    return q.order_by(AuditLog.id.asc())


def dept_name(db: Session, dept_id: int | None) -> str:
    if not dept_id:
        return ""
    d = db.get(Department, dept_id)
    return d.name if d else ""


def is_system_dept(db: Session, dept_id: int | None) -> bool:
    d = db.get(Department, dept_id) if dept_id else None
    return bool(d and d.is_system)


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
    """校验凭证并返回对应部门的范围；凭证无效 / 过期 / 部门停用返回 None。
    系统管理部门的凭证（平台管理员）按普通部门限定，不带管理员权限。"""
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
    if not d or not d.enabled:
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

def default_modules(code: str) -> list[str]:
    """部门默认开通的模块：审理辅助只给案件审理室，板块专属模块只给对应部门（系统管理部门的清单不限制管理员）。"""
    if code == "SYS":
        return list(ASSIGNABLE)
    mods = [m for m in ASSIGNABLE if m not in BOARD_DEFAULTS or code in BOARD_DEFAULTS[m]]
    if code == TRIAL_DEPT:
        return mods
    return [m for m in mods if m not in TRIAL_MODULES]


def _ensure_depts(db: Session) -> tuple[dict[str, int], int]:
    """默认部门每个只建一次（记在 platform_meta.default_depts）：之后由平台管理员维护，
    管理员改了编码或删掉的默认部门，重启时不再补建（否则会出现重名部门）。系统管理部门始终保留。"""
    have = {d.code: d for d in db.query(Department).all()}
    meta = db.get(PlatformMeta, DEFAULT_DEPTS_KEY)
    known = set(filter(None, (meta.value if meta else "").split(",")))
    added = 0
    for spec in DEFAULT_DEPTS:
        d = have.get(spec["code"])
        if d is None and spec["code"] in known and spec["code"] != "SYS":
            continue
        known.add(spec["code"])
        if d is None:
            d = Department(code=spec["code"], name=spec["name"], description=spec["description"],
                           sort=spec["sort"], is_system=spec.get("is_system", False), data_scope="self",
                           modules=default_modules(spec["code"]), scope_dept_ids=[], enabled=True)
            hit = db.query(Department).filter(Department.name == spec["name"]).first()
            if hit is not None:      # 同名部门已存在（编码不同）：沿用它
                hit.code = spec["code"]
                d = hit
            else:
                db.add(d)
                added += 1
            db.flush()
            have[spec["code"]] = d
    value = ",".join(sorted(known))
    if meta is None:
        db.add(PlatformMeta(key=DEFAULT_DEPTS_KEY, value=value, updated_at=datetime.utcnow()))
    elif meta.value != value:
        meta.value, meta.updated_at = value, datetime.utcnow()
    return {c: d.id for c, d in have.items()}, added


def _migrate_trial_office(db: Session, by_code: dict[str, int]) -> dict:
    """一次性：审理辅助收归案件审理室。其他业务部门关闭审理模块；已有审理事项及其送审材料、申诉、审理文书、
    关联案件与流程轨迹移交案件审理室（origin_dept_id 记原部门）；旧的审理室账号一并归回。"""
    from app import audit
    did = by_code[TRIAL_DEPT]
    info: dict = {"moved": {}, "from": {}}
    names = {d.id: d.name for d in db.query(Department).all()}
    codes = {d.id: d.code for d in db.query(Department).all()}
    taken = {c for (c,) in db.query(Appeal.code).filter(Appeal.dept_id == did).execution_options(**BYPASS).all()}
    for d in db.query(Department).all():
        if d.id == did:
            d.modules = [m for m in ASSIGNABLE if m in set(d.modules or []) | TRIAL_MODULES] or list(ASSIGNABLE)
        elif not d.is_system:
            d.modules = [m for m in (d.modules or []) if m not in TRIAL_MODULES]
        elif d.description == OLD_SYS_DESCRIPTION:
            d.description = next(x["description"] for x in DEFAULT_DEPTS if x["code"] == "SYS")
    sc = by_code.get("SC")
    for u in db.query(User).filter(User.username == "shenli", User.role == "staff", User.dept_id == sc).all():
        u.dept_id = did
        info["account"] = u.username

    def move(cls, cond, origin=True) -> list[int]:
        rows = (db.query(cls).filter(cls.dept_id.isnot(None), cls.dept_id != did, cond)
                .execution_options(**BYPASS).all())
        for r in rows:
            key = names.get(r.dept_id, str(r.dept_id))
            if cls is Trial:
                info["from"][key] = info["from"].get(key, 0) + 1
            if cls is Appeal:      # 申诉编号原来只在部门内唯一：合到一起撞号的，加原部门编码后缀
                if r.code in taken:
                    r.code = f"{r.code}-{codes.get(r.dept_id, r.dept_id)}"[:30]
                taken.add(r.code)
            if origin and r.origin_dept_id is None:
                r.origin_dept_id = r.dept_id
            r.dept_id = did
        if rows:
            info["moved"][cls.__tablename__] = len(rows)
        return [r.id for r in rows]

    always = Trial.id.isnot(None)
    move(Trial, always)
    move(TrialMaterial, TrialMaterial.id.isnot(None))
    move(Appeal, Appeal.id.isnot(None))
    db.flush()
    trials = db.query(Trial).execution_options(**BYPASS).all()
    appeals = db.query(Appeal).execution_options(**BYPASS).all()
    mats = db.query(TrialMaterial.id).execution_options(**BYPASS).all()
    tids, aids = {t.id for t in trials}, {a.id for a in appeals}
    case_ids = {x.case_id for x in (*trials, *appeals) if x.case_id}
    doc_ids = {d for t in trials for d in (t.report_doc_id, t.decision_doc_id) if d}
    doc_ids |= {a.decision_doc_id for a in appeals if a.decision_doc_id}
    res = {"trial": {str(i) for i in tids}, "appeal": {str(i) for i in aids},
           "trial_material": {str(m.id) for m in mats}}
    logs = (db.query(AuditLog).filter(AuditLog.resource_type.in_(list(res))).execution_options(**BYPASS).all())
    n = 0
    for lg in logs:
        if lg.resource_id not in res[lg.resource_type]:
            continue
        # 历次生成的审理报告、决定书、执行报告也在轨迹里留有文书号
        doc = (lg.detail or {}).get("doc_id") if isinstance(lg.detail, dict) else None
        if isinstance(doc, int):
            doc_ids.add(doc)
        if lg.dept_id is not None and lg.dept_id != did:
            lg.dept_id = did
            n += 1
    if n:
        info["moved"]["audit_logs"] = n
    if doc_ids:
        move(Document, Document.id.in_(doc_ids))
        move(DocumentVersion, DocumentVersion.document_id.in_(doc_ids), origin=False)
    if case_ids:
        move(Case, Case.id.in_(case_ids), origin=False)
    db.flush()
    if info["moved"] or info.get("account"):
        audit.write_log(db, None, "system", action="trial_office_migrate", resource_type="department",
                        resource_id=did, detail={k: v for k, v in info.items() if v})
    return {k: v for k, v in info.items() if v}


def _ensure_accounts(db: Session, by_code: dict[str, int], codes: tuple[str, ...] | None = None) -> int:
    """建缺少的演示账号；codes 给定时只建这些部门的账号（不重建管理员删掉的其他账号）。"""
    from app.security import hash_password
    from app.seed import USERS
    have = {u.username for u in db.query(User).all()}
    added = 0
    for username, pwd, real_name, role, code in USERS:
        if username in have or (codes is not None and code not in codes) or code not in by_code:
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
        d.data_scope, d.scope_dept_ids, d.modules = "self", [], default_modules(d.code)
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
    # 「审理辅助」改名「智慧审理」（2026-12）：案件审理室的默认说明跟着改（管理员改写过的说明不含原句，不动）
    for d in db.query(Department).filter(Department.description.like("办理审理辅助（%")).all():
        d.description = d.description.replace("办理审理辅助（", "办理智慧审理（", 1)
        touch(d)
    for u in db.query(User).filter(User.role == "admin", User.dept_id.is_(None)).all():
        u.dept_id = by_code["SYS"]
    db.commit()
    if db.get(PlatformMeta, TRIAL_OFFICE_KEY) is None:
        try:      # 移交失败整体回滚、不打标记（下次启动重试），不影响平台启动
            info["trial_office"] = _migrate_trial_office(db, by_code)
            db.add(PlatformMeta(key=TRIAL_OFFICE_KEY, value=TRIAL_OFFICE, updated_at=datetime.utcnow()))
            db.commit()
        except Exception as e:
            db.rollback()
            log.exception("trial office migration failed")
            info["trial_office_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    if db.get(PlatformMeta, CASEKIT_KEY) is None:
        n = 0
        for d in db.query(Department).all():
            mods = list(d.modules or [])
            if "bank" in mods and "casekit" not in mods:
                d.modules = mods + ["casekit"]
                touch(d)
                n += 1
        db.add(PlatformMeta(key=CASEKIT_KEY, value="v1", updated_at=datetime.utcnow()))
        db.commit()
        info["casekit_module"] = n
    if db.get(PlatformMeta, DEPT_KB_KEY) is None:
        n = 0
        for d in db.query(Department).filter(Department.is_system.is_(False)).all():
            mods = list(d.modules or [])
            if "dept-kb" not in mods:
                d.modules = mods + ["dept-kb"]
                touch(d)
                n += 1
        db.add(PlatformMeta(key=DEPT_KB_KEY, value="v1", updated_at=datetime.utcnow()))
        db.commit()
        info["dept_kb_module"] = n
    if db.get(PlatformMeta, BOARDS_KEY) is None:
        n = 0
        for d in db.query(Department).filter(Department.is_system.is_(False)).all():
            mods = list(d.modules or [])
            add = ["kb"] + [m for m, codes in BOARD_DEFAULTS.items() if d.code in codes]
            add = [m for m in add if m not in mods]
            if add:
                d.modules = mods + add
                touch(d)
                n += 1
        db.add(PlatformMeta(key=BOARDS_KEY, value="v1", updated_at=datetime.utcnow()))
        db.commit()
        info["board_modules"] = n
    if db.get(PlatformMeta, BUSINESS_DEPTS_KEY) is None:
        # 一次性：已有平台升级后，新增的业务部门（_ensure_depts 已建）补上演示账号
        by_code = {d.code: d.id for d in db.query(Department).all()}
        info["business_accounts"] = _ensure_accounts(db, by_code, BUSINESS_DEPTS)
        db.add(PlatformMeta(key=BUSINESS_DEPTS_KEY, value="v1", updated_at=datetime.utcnow()))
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

