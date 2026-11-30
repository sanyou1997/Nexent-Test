#!/bin/sh
# 平台补丁：让平台管理员也能使用数据类智能体工具（文书模板/文书库/业务查询）。
#
# 背景（v3 设计）：
#   平台在每轮提问开头给"有部门的业务账号"注入 HMAC 数据凭证（ctk1.…），MCP 数据工具凭它限定部门范围。
#   原实现有两处把"平台管理员"排除在外，导致 admin 使用文书助手时必然报
#   「查询文书模板需要数据凭证」：
#     1) app/routers/nexent.py  _ticket_line():  scope.admin 时直接返回空 → 不下发凭证
#     2) app/tenancy.py         scope_for_ticket(): 部门 is_system 时判为无效 → SYS 部门的凭证被拒
#   本补丁放开这两处。管理员凭证绑定其所属部门（SYS），因此：
#     · 平台共享内容（8 个文书模板等 dept_id 为空的行）可见；
#     · 各部门业务数据仍不可见（SYS 下 cases/trials 均为 0），隔离不被破坏。
#
# 用法（在 /opt/Nexent-Test 下）：
#   sh ctas-system/patches/apply-admin-ticket.sh
# 注意：补丁写入容器内文件，docker restart 保留；若 docker compose up --force-recreate
#       或重建镜像（deploy.sh 带 --nexent / 改了 backend 代码）后需重新执行本脚本。
set -e

CONTAINERS="ctas ctas-mcp"

apply_in() {
  c="$1"
  docker exec -i "$c" python - <<'PY'
import io
def patch(path, old, new):
    s = open(path, encoding='utf-8').read()
    if old not in s:
        if new in s:
            print(f'  {path}: 已是补丁状态')
        else:
            print(f'  {path}: 未找到目标片段，跳过')
        return
    open(path, 'w', encoding='utf-8').write(s.replace(old, new, 1))
    print(f'  {path}: 已打补丁')

patch('/app/app/routers/nexent.py',
      '    if scope is None or scope.admin or not scope.dept_id:\n        return ""',
      '    if scope is None or not scope.dept_id:\n        return ""')
patch('/app/app/tenancy.py',
      '    if not d or not d.enabled or d.is_system:',
      '    if not d or not d.enabled:')
PY
}

for c in $CONTAINERS; do
  echo "== $c =="
  apply_in "$c"
done

echo "== 重启 ctas 与 ctas-mcp 使补丁生效 =="
docker restart ctas-mcp >/dev/null
docker restart ctas >/dev/null
for c in ctas ctas-mcp; do
  i=0
  while [ $i -lt 40 ]; do
    s=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$c" 2>/dev/null || echo unknown)
    [ "$s" = healthy ] && break
    sleep 2; i=$((i + 1))
  done
  echo "  $c: $s"
done
echo "完成。管理员与部门账号的数据工具均可使用；各部门数据仍互相隔离。"
