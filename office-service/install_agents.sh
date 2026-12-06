#!/bin/sh
# 在全部 Nexent 租户安装「办公专区」智能体（office_word / office_sheet / office_slides）。
#
# 「办案技能包」智能体（casekit_skillpack）由 ctas-system 的 deploy.sh 安装，这里不再装；
# 旧的 casekit_bank / casekit_wechat / casekit_cdr 已合并进它，deploy.sh 会自动删除旧的三个。
#
# 用法（在 Nexent-Test 仓库根目录执行）：
#   sh office-service/install_agents.sh
# 前置：
#   - office-service 已启动（docker compose up -d），tokens.json 已生成
#   - ctas-system 的 Nexent 已接入（deploy.sh 跑过）
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
CTAS=${CTAS_DIR:-/opt/Nexent-Test/ctas-system}
TOKENS="$DIR/tokens.json"

[ -f "$TOKENS" ] || { echo "缺少 $TOKENS，请先运行 office-service/start.sh"; exit 1; }

envget() { sed -n "s/^$1=//p" "$CTAS/.env" 2>/dev/null | tail -n 1; }
PLATFORM_EMAIL=$(envget CTAS_NEXENT_EMAIL)
DOMAIN=$(envget CTAS_DEPT_EMAIL_DOMAIN); DOMAIN=${DOMAIN:-ctas.local}
[ -n "$PLATFORM_EMAIL" ] || { echo "$CTAS/.env 里没有 CTAS_NEXENT_EMAIL，请先运行 ctas-system 的 deploy.sh"; exit 1; }

# 部门编号以平台库为准（不同服务器上编号可能不同），不在脚本里写死
docker exec -w /app ctas python -c "
from app.database import SessionLocal
from app.models import Department
db = SessionLocal()
for d in db.query(Department).filter(Department.enabled.is_(True)).order_by(Department.id).all():
    print(d.id, d.code, 1 if d.is_system else 0)
" > /tmp/office_depts.txt

# 平台账号（系统管理部门）+ 各业务部门账号 → 各自的 office MCP 令牌（令牌内含部门编号）。
# 令牌按「编号 + 编码」双重核对：编号对上但编码对不上（服务器上部门编号与 start.sh 生成时不一致）就跳过，
# 宁可该部门暂时没有办公智能体，也不把别的部门的令牌装进来。
python3 - "$TOKENS" /tmp/office_depts.txt "$PLATFORM_EMAIL" "$DOMAIN" > /tmp/office_targets.txt <<'PY'
import json, sys
tokens = json.load(open(sys.argv[1], encoding='utf-8'))
platform_email, domain = sys.argv[3], sys.argv[4]
by_dept = {}
for tok, did in tokens.items():
    code = tok.split('_')[1] if tok.count('_') >= 2 else ''
    by_dept[int(did)] = (tok, code.lower())
for line in open(sys.argv[2], encoding='utf-8'):
    parts = line.split()
    if len(parts) != 3:
        continue
    did, code, is_sys = int(parts[0]), parts[1], parts[2] == '1'
    hit = by_dept.get(did)
    if not hit:
        print(f'跳过 {code}（部门 {did}）：tokens.json 里没有它的办公令牌', file=sys.stderr)
        continue
    tok, tok_code = hit
    if tok_code != code.lower():
        print(f'跳过 {code}（部门 {did}）：办公令牌属于 {tok_code}，部门编号不一致，请重新生成 tokens.json',
              file=sys.stderr)
        continue
    email = platform_email if is_sys else f'ctas-{code.lower()}@{domain}'
    print(email, tok)
PY

docker cp "$CTAS/docker/nexent/register_ctas_mcp.py" nexent-config:/tmp/register_ctas_mcp.py
docker cp "$DIR/office_agents.py" nexent-config:/tmp/office_agents.py

NX() { docker exec -w /opt/backend -e PYTHONPATH=/opt/backend "$@"; }

while read -r EMAIL TOKEN; do
  [ -z "$EMAIL" ] && continue
  echo "===== $EMAIL ====="

  # 1) 注册 office_tools MCP（幂等：已存在则更新地址与令牌）
  NX -e CTAS_MCP_TOKEN="$TOKEN" nexent-config \
     python /tmp/register_ctas_mcp.py --email "$EMAIL" --name office_tools \
     --url http://office-service:8098/mcp/sse 2>&1 | tail -1

  # 2) 办公智能体（office_word / office_sheet / office_slides）
  NX nexent-config python /tmp/office_agents.py --email "$EMAIL" --mcp office_tools 2>&1 | tail -1
done < /tmp/office_targets.txt

echo "完成。智能体列表里应看到 office_* 3 个；办案技能包（casekit_skillpack）由 ctas-system 的 deploy.sh 安装。"
