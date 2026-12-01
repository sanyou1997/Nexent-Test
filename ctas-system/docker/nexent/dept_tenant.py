"""部署脚本用：为业务平台的一个部门开通独立的 Nexent 租户（在 nexent-config 容器内运行，使用 Nexent 自身的数据库与服务函数）。

由 scripts/deploy.sh 在「部门租户模式」下逐个部门调用，一般不需要手动运行：
  docker cp docker/nexent/dept_tenant.py nexent-config:/tmp/
  docker exec -w /opt/backend -e PYTHONPATH=/opt/backend nexent-config \
      python /tmp/dept_tenant.py --email <部门服务账号邮箱> --name <租户名> --source-email <平台 Nexent 账号邮箱>

做什么（幂等，已有的跳过）：
1. 建租户（Nexent 标准 create_tenant：默认用户组等），建该租户的管理员账号（Supabase 管理接口直接建、免邮件确认，
   密码随机生成且不输出——这是服务账号，平台用 API Key 调用，不需要有人登录 Nexent 界面），加入默认用户组，
   初始化工具与技能目录（与 Nexent 注册流程相同）；
2. 让部门租户的对话 / 视觉模型与平台账号所在租户一致（LLM_ID、VLM_ID：换了模型、改了地址或参数，重跑部署即同步）；
   向量模型首次复制，之后只同步连接参数——换成另一个向量模型须重建知识库，不自动切换，只提示。
随后由 deploy.sh 用已有脚本对该账号做：API Key、关闭记忆、法规知识库同步、MCP（部门级令牌）、场景智能体。
标准输出只打印一行 JSON（不含任何密钥）。
"""
import argparse
import asyncio
import json
import secrets
import string
import sys

from sqlalchemy import func, select

from database.client import get_db_session
from database.db_models import ModelRecord, TenantConfig, UserTenant

MODEL_KEYS = ("LLM_ID", "EMBEDDING_ID", "VLM_ID")
SKIP_COLS = {"model_id", "tenant_id", "created_by", "updated_by", "create_time", "update_time"}
# 同步已有模型记录时不覆盖的列：标识本身、运行状态与用量
KEEP_COLS = SKIP_COLS | {"model_repo", "model_name", "model_type", "used_token", "connect_status", "monitoring_id", "delete_flag"}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _user_by_email(email: str):
    with get_db_session() as db:
        u = db.scalars(select(UserTenant).where(func.lower(UserTenant.user_email) == email.strip().lower(),
                                                UserTenant.delete_flag == "N")
                       .order_by(UserTenant.user_tenant_id)).first()
        return (u.user_id, u.tenant_id) if u else (None, None)


def _password() -> str:
    alphabet = string.ascii_letters + string.digits
    body = "".join(secrets.choice(alphabet) for _ in range(24))
    return "Aa1" + body          # 满足 Nexent 口令强度（大小写 + 数字，≥8 位）


async def _create_account(email: str, name: str) -> tuple[str, str]:
    from management.services.permission.identity.authentication_helpers import get_supabase_admin_client
    from management.services.permission.identity.groups import add_user_to_groups, get_tenant_default_group_id
    from management.services.permission.identity.tenants import create_tenant
    from management.services.skill.transfer import init_skill_list_for_tenant
    from management.services.tool.configuration import init_tool_list_for_tenant
    from database.user_tenant_db import insert_user_tenant

    tenant = create_tenant(tenant_name=name)
    tid = tenant["tenant_id"]
    admin = get_supabase_admin_client()
    if admin is None:
        raise SystemExit("无法连接 Nexent 账号服务（Supabase 管理接口）")
    resp = admin.auth.admin.create_user({"email": email, "password": _password(), "email_confirm": True})
    uid = resp.user.id
    insert_user_tenant(user_id=uid, tenant_id=tid, user_role="ADMIN", user_email=email)
    gid = get_tenant_default_group_id(tid)
    if gid:
        add_user_to_groups(uid, [gid], uid)
    await init_tool_list_for_tenant(tid, uid)
    await init_skill_list_for_tenant(tid, uid)
    log(f"已建租户「{name}」与服务账号 {email}")
    return uid, tid


def sync_model(src_model_id: int, dst_tid: str, uid: str, create: bool = True) -> int | None:
    """让目标租户有一份与源模型一致的记录（同类型、同名视为同一模型，只更新连接与参数），返回目标租户的 model_id。"""
    with get_db_session() as db:
        m = db.get(ModelRecord, int(src_model_id))
        if m is None or m.delete_flag != "N":
            return None
        cols = [c.name for c in ModelRecord.__table__.columns]
        old = db.scalars(select(ModelRecord).where(
            ModelRecord.tenant_id == dst_tid, ModelRecord.delete_flag == "N", ModelRecord.model_type == m.model_type,
            ModelRecord.model_name == m.model_name, ModelRecord.model_repo == m.model_repo)
            .order_by(ModelRecord.model_id)).first()
        if old is not None:
            for c in cols:
                if c not in KEEP_COLS and getattr(old, c) != getattr(m, c):
                    setattr(old, c, getattr(m, c))
            old.updated_by = uid
            db.flush()
            return old.model_id
        if not create:
            return None
        new = ModelRecord(**{c: getattr(m, c) for c in cols if c not in SKIP_COLS},
                          tenant_id=dst_tid, created_by=uid, updated_by=uid)
        db.add(new)
        db.flush()
        return new.model_id


def _copy_models(src_tid: str, dst_tid: str, uid: str) -> list[str]:
    from management.services.configuration.tenant.settings import tenant_config_manager
    have = tenant_config_manager.load_config(dst_tid) or {}
    src = tenant_config_manager.load_config(src_tid) or {}
    copied = []
    for key in MODEL_KEYS:
        if not src.get(key):
            continue
        if key == "EMBEDDING_ID" and have.get(key):
            if sync_model(int(src[key]), dst_tid, uid, create=False) != int(have[key]):
                log("[注意] 平台租户的向量模型已更换，部门租户未自动切换（已有知识库绑定原向量模型，须重建后再换）")
            continue
        new_id = sync_model(int(src[key]), dst_tid, uid)
        if new_id is None or str(new_id) == str(have.get(key) or ""):
            continue
        if have.get(key):
            tenant_config_manager.delete_single_config(tenant_id=dst_tid, key=key)
        tenant_config_manager.set_single_config(user_id=None, tenant_id=dst_tid, key=key, value=str(new_id))
        copied.append(key)
    return copied


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True, help="部门服务账号邮箱")
    ap.add_argument("--name", required=True, help="租户名（如 CTAS-第一监督检查室）")
    ap.add_argument("--source-email", required=True, help="平台 Nexent 账号邮箱：模型配置与其租户保持一致")
    a = ap.parse_args()

    _, src_tid = _user_by_email(a.source_email)
    if not src_tid:
        raise SystemExit(f"Nexent 中没有平台账号 {a.source_email}")
    uid, tid = _user_by_email(a.email)
    created = False
    if not tid:
        uid, tid = await _create_account(a.email, a.name)
        created = True
    if tid == src_tid:
        raise SystemExit("部门账号与平台账号在同一个租户里，不能作为部门租户")
    copied = _copy_models(src_tid, tid, uid)
    with get_db_session() as db:
        n = db.scalar(select(func.count()).select_from(TenantConfig).where(
            TenantConfig.tenant_id == tid, TenantConfig.config_key.in_(MODEL_KEYS), TenantConfig.delete_flag == "N"))
    print(json.dumps({"email": a.email, "tenant": tid, "created": created, "models_copied": copied,
                      "model_keys": n}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
