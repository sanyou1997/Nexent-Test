#!/bin/sh
# 在全部 Nexent 租户安装「办公专区」与「办案技能」智能体。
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

# 平台账号 + 六个部门账号 → 各自的 office MCP 令牌（令牌内含部门编号）
python3 - "$TOKENS" > /tmp/office_targets.txt <<'PY'
import json, sys
tok = json.load(open(sys.argv[1], encoding='utf-8'))
by_dept = {v: k for k, v in tok.items()}
rows = [(1, 'HWtest2027@163.com'), (3, 'ctas-sc@ctas.local'), (5, 'ctas-jc1@ctas.local'),
        (6, 'ctas-jc2@ctas.local'), (7, 'ctas-jc3@ctas.local'), (8, 'ctas-bgs@ctas.local'),
        (9, 'ctas-ajsl@ctas.local')]
for dept, email in rows:
    if dept in by_dept:
        print(email, by_dept[dept])
PY

docker cp "$CTAS/docker/nexent/register_ctas_mcp.py" nexent-config:/tmp/register_ctas_mcp.py
docker cp "$DIR/office_agents.py" nexent-config:/tmp/office_agents.py
docker cp "$DIR/casekit_agents.py" nexent-config:/tmp/casekit_agents.py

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

  # 3) 办案技能智能体（casekit_bank / casekit_wechat / casekit_cdr）
  NX nexent-config python /tmp/casekit_agents.py --email "$EMAIL" --mcp office_tools 2>&1 | tail -1
done < /tmp/office_targets.txt

echo "完成。智能体列表里应看到 office_* 与 casekit_* 各 3 个。"
