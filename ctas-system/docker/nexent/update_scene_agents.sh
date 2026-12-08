#!/bin/sh
# 只更新场景智能体（不重建租户、不同步知识库）：平台租户 + 每个已开通的部门租户依次运行 install_scene_agents.py。
# 智能体清单或提示词有改动时用它，几十秒完成；全量部署（scripts/deploy.sh）也会做同样的事，但要逐部门重建租户，慢得多。
#
# 用法（在 ctas-system 目录执行）：
#   sh docker/nexent/update_scene_agents.sh            新增 / 更新智能体，保留现场在 Nexent 里改过的模型与提示词
#   sh docker/nexent/update_scene_agents.sh --reset    恢复为租户默认模型和平台自带提示词
# 平台租户 = .env 的 CTAS_NEXENT_EMAIL；部门租户 = 平台记录里已开通的（deploy.sh --dept-tenants 开通时写入）。
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
case "$(uname -s)" in MINGW*|MSYS*) HERE="$(cd "$HERE" && pwd -W)";; esac
export MSYS_NO_PATHCONV=1
RESET=""
[ "$1" = "--reset" ] && RESET="--reset"

envget() { sed -n "s/^$1=//p" "$ROOT/.env" 2>/dev/null | tail -n 1 | tr -d '\r'; }
NX() { docker exec -w /opt/backend -e PYTHONPATH=/opt/backend "$@"; }
EMAIL="${CTAS_NEXENT_EMAIL:-$(envget CTAS_NEXENT_EMAIL)}"
[ -n "$EMAIL" ] || { echo "没有平台 Nexent 账号：.env 里缺 CTAS_NEXENT_EMAIL（先运行 scripts/deploy.sh）"; exit 1; }

docker cp "$HERE/install_scene_agents.py" nexent-config:/tmp/install_scene_agents.py >/dev/null
docker cp "$HERE/dept_tenant.py" nexent-config:/tmp/dept_tenant.py >/dev/null

# 输出只留每个智能体的名称与版本（不回显账号）；在容器里解析，宿主机不需要 Python
brief() { docker exec -i nexent-config python -c '
import json, sys
for line in sys.stdin:
    line = line.strip()
    if line.startswith("{"):
        d = json.loads(line)
        names = ["%s v%s" % (a["name"], a.get("version")) for a in d["agents"]]
        print("  " + "，".join(names) + ("；已删除 %s" % d["retired"] if d.get("retired") else ""))
'; }

FAILED=0
echo "[平台租户]"
if OUT="$(NX nexent-config python /tmp/install_scene_agents.py --email "$EMAIL" $RESET)"; then
  echo "$OUT" | brief
else
  echo "  安装失败（见上方输出）"; FAILED=1
fi

# 已开通的部门租户（per_dept 模式下才有）：账号取平台记录，与部署脚本开通时一致
TARGETS="$(docker exec -w /app ctas python -m app.dept_tenants status | docker exec -i ctas python -c '
import json, sys
d = json.load(sys.stdin)
if d.get("tenant_mode") == "per_dept":
    for x in d["depts"]:
        if x["configured"] and x["email"]:
            print(x["email"] + "	" + x["name"])
')"
OLDIFS="$IFS"; IFS='
'
for ROW in $TARGETS; do
  IFS="$OLDIFS"
  DEMAIL="$(printf '%s' "$ROW" | cut -f1)"; DNAME="$(printf '%s' "$ROW" | cut -f2)"
  echo "[部门租户] $DNAME"
  if OUT="$(NX nexent-config python /tmp/install_scene_agents.py --email "$DEMAIL" --follow "$EMAIL" $RESET)"; then
    echo "$OUT" | brief
  else
    echo "  安装失败（见上方输出）"; FAILED=1
  fi
  IFS='
'
done
IFS="$OLDIFS"
[ $FAILED = 0 ] && echo "场景智能体已更新。" || { echo "有租户更新失败，见上方输出。"; exit 1; }
