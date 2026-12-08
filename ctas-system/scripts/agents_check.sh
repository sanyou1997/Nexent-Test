#!/bin/sh
# 全部 Nexent 租户 × 全部智能体的可用性检查（平台租户 + 每个已开通的部门租户；不需要各部门有登录账号）：
# 核对 11 个场景智能体都已安装、可用，逐个提问确认有回答，每个租户再走一次「法规库检索 + 取条文」。
# 会真实调用智能体（本机 12 个租户约 150 次、2 分钟左右）。版本更新、update_scene_agents.sh 之后跑一遍。
# 用法：sh scripts/agents_check.sh
export MSYS_NO_PATHCONV=1
docker exec -w /app ctas python agents_check.py > /tmp/ctas_agents_check.log 2>&1
RC=$?
grep -v -E "^INFO|HTTP Request" /tmp/ctas_agents_check.log
exit $RC
