"""部门 Nexent 租户：部署脚本用的命令行（在 ctas 容器内运行）。

  python -m app.dept_tenants list                         业务部门清单：每行「部门id:编码:名称」
  python -m app.dept_tenants save-key <部门id> <邮箱> <租户>  从标准输入读该部门租户的 API Key 写入平台（不回显）
  python -m app.dept_tenants mcp-token <部门id>            生成部门级 MCP 令牌（旧令牌作废），打印到标准输出
  python -m app.dept_tenants mode <shared|per_dept>        切换租户模式
  python -m app.dept_tenants status                        各部门租户开通情况（不含 Key）

部门租户模式下，部门账号的全部 AI 调用都走本部门租户；本部门租户未开通时 AI 不可用，不回落到共享租户。
"""
from __future__ import annotations

import json
import sys

from app import nexent_client as nx
from app import tenancy
from app.database import SessionLocal, install_tenancy
from app.models import Department


def _depts(db):
    return (db.query(Department).filter(Department.is_system.is_(False), Department.enabled.is_(True))
            .order_by(Department.sort, Department.id).all())


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    install_tenancy()
    db = SessionLocal()
    try:
        if cmd == "list":
            for d in _depts(db):
                print(f"{d.id}:{d.code}:{d.name}")
        elif cmd == "save-key":
            did, email, tenant = int(args[0]), args[1], (args[2] if len(args) > 2 else "")
            d = db.get(Department, did)
            if not d or d.is_system:
                raise SystemExit("部门不存在或为系统管理部门")
            key = sys.stdin.read().strip()
            if not key:
                raise SystemExit("未取得 API Key")
            nx.save_settings({"dept_tenants": {str(did): {"api_key": key, "email": email, "tenant": tenant[:8],
                                                          "code": d.code, "name": d.name}}})
            cfg = nx.settings_for_dept(did, False, {**nx.load_settings(), "tenant_mode": "per_dept"})
            st = nx.status(force=True, cfg=cfg)
            if not st.get("authorized"):
                raise SystemExit(f"{d.name}：Key 已写入，但调用 Nexent 失败：{st.get('error')}")
            print(f"{d.name}：已接入本部门 Nexent 租户（智能体 {st.get('agent_count')} 个）", file=sys.stderr)
        elif cmd == "mcp-token":
            d = db.get(Department, int(args[0]))
            if not d or d.is_system:
                raise SystemExit("部门不存在或为系统管理部门")
            token = tenancy.new_token()
            d.mcp_token_hash = tenancy.hash_token(token)
            tenancy.touch(d)
            db.commit()
            print(token)
        elif cmd == "mode":
            if args[0] not in nx.TENANT_MODES:
                raise SystemExit("模式应为 shared / per_dept")
            nx.save_settings({"tenant_mode": args[0]})
            print(f"Nexent 租户模式：{nx.TENANT_MODES[args[0]]}", file=sys.stderr)
        elif cmd == "status":
            cfg = nx.load_settings()
            out = {"tenant_mode": cfg.get("tenant_mode"), "depts": []}
            for d in _depts(db):
                t = (cfg.get("dept_tenants") or {}).get(str(d.id)) or {}
                out["depts"].append({"code": d.code, "name": d.name, "email": t.get("email", ""),
                                     "configured": bool(t.get("api_key"))})
            print(json.dumps(out, ensure_ascii=False))
        else:
            print(__doc__)
            return 2
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
