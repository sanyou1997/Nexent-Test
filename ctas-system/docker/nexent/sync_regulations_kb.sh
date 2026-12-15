#!/bin/sh
# 业务平台法规库 → Nexent 知识库「纪检监察业务平台法规库」单向同步（增量：按同步指纹只处理有变化的法规）。
#
# 用法：
#   sh docker/nexent/sync_regulations_kb.sh --all              同步到全部租户：平台租户入库（向量只算一次），
#                                                             再复制到每个已开通的部门租户
#   sh docker/nexent/sync_regulations_kb.sh --all --if-needed  同上，但都已同步且没有页面请求时几秒内结束（适合定时任务）
#   sh docker/nexent/sync_regulations_kb.sh --to <部门租户账号>  平台租户入库后只复制到这一个部门租户（部署脚本用）
#   sh docker/nexent/sync_regulations_kb.sh <租户账号邮箱> [知识库名称]   只同步一个租户，走标准流水线（逐租户算向量）
#
# 平台租户 = 部署时的 Nexent 账号（.env 的 CTAS_NEXENT_EMAIL，也可用同名环境变量指定）。
# 入库时实时显示进度。同时入库的法规数从 1 部起步、按入库速度自动增减，上限默认 6（内存紧张时调小：
#   CTAS_KB_BATCH=2 sh docker/nexent/sync_regulations_kb.sh --all）；连续 CTAS_KB_WAIT 秒（默认 600）没有新条文入库就停止等待
# 定时同步（Linux crontab，每 5 分钟；法规库有改动或管理员在页面上请求同步时才真正执行；上一轮没跑完会自动跳过）：
#   */5 * * * * cd /opt/ctas-system && sh docker/nexent/sync_regulations_kb.sh --all --if-needed >> /var/log/ctas_kb.log 2>&1
# 单租户模式首次创建知识库后，再执行 install_scene_agents.py --kb <知识库名称> 把它绑定给场景智能体。
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# docker cp 的宿主机路径：Git Bash 下用 Windows 形式，调用方设了 MSYS_NO_PATHCONV=1 时也能找到文件
case "$(uname -s)" in MINGW*|MSYS*) HERE="$(cd "$HERE" && pwd -W)";; esac
# Windows Git Bash 下避免把容器内路径（/tmp、/app）改写成 Windows 路径；Linux 下无影响
X="env MSYS_NO_PATHCONV=1"
CTAS="${CTAS_CONTAINER:-ctas}"      # 业务平台容器名（检查时可指向临时容器）
KB="纪检监察业务平台法规库"

ALL=0; IFNEED=0; TO=""; EMAIL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --all) ALL=1 ;;
    --if-needed) IFNEED=1 ;;
    --to) TO="${2:?--to 后面要跟部门租户账号}"; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    -*) sed -n '2,16p' "$0"; exit 2 ;;
    *) if [ -z "$EMAIL" ]; then EMAIL="$1"; else KB="$1"; fi ;;
  esac
  shift
done

COPY=""
if [ $ALL = 1 ] || [ -n "$TO" ]; then
  [ -n "$EMAIL" ] && { echo "--all / --to 不用再给账号：平台租户取 .env 的 CTAS_NEXENT_EMAIL" >&2; exit 2; }
  EMAIL="${CTAS_NEXENT_EMAIL:-}"
  [ -z "$EMAIL" ] && [ -f "$ROOT/.env" ] && EMAIL="$(sed -n 's/^CTAS_NEXENT_EMAIL=//p' "$ROOT/.env" | tail -n 1 | tr -d '\r"')"
  [ -n "$EMAIL" ] || { echo "找不到平台租户的 Nexent 账号：先运行 scripts/deploy.sh，或设置环境变量 CTAS_NEXENT_EMAIL" >&2; exit 2; }
fi
[ -n "$EMAIL" ] || { sed -n '2,16p' "$0"; exit 2; }

if [ $ALL = 1 ]; then
  # 防止定时任务重叠：上一轮还在跑就跳过（锁超过 2 小时视为残留）
  LOCK="${TMPDIR:-/tmp}/ctas_regulations_kb.lock"
  find "$LOCK" -maxdepth 0 -mmin +120 -exec rmdir {} \; 2>/dev/null || true
  if ! mkdir "$LOCK" 2>/dev/null; then
    echo "法规知识库：上一轮同步还在进行，本次跳过"
    exit 0
  fi
  trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
  if [ $IFNEED = 1 ] && [ -z "$($X docker exec -w /app "$CTAS" python -m app.kb_sync pending)" ]; then
    exit 0
  fi
  COPY="$($X docker exec -w /app "$CTAS" python -m app.kb_sync targets | cut -d: -f3- | paste -sd, -)"
elif [ -n "$TO" ]; then
  COPY="$TO"
fi

echo "[1/4] 从业务平台导出法规库 ..."
$X docker exec -w /app "$CTAS" sh -c 'rm -rf /tmp/ctas_kb && python -m app.kb_export /tmp/ctas_kb'

echo "[2/4] 拷入 Nexent（容器间直接传输，不落宿主机）..."
$X docker exec nexent-config rm -rf /tmp/ctas_kb
$X docker exec "$CTAS" tar -C /tmp -cf - ctas_kb | $X docker exec -i nexent-config tar -C /tmp -xf -
docker cp "$HERE/sync_regulations_kb.py" nexent-config:/tmp/sync_regulations_kb.py

if [ -n "$COPY" ]; then
  echo "[3/4] 入库：平台租户按 Nexent 标准流水线（MinIO + data-process，按标题切块），再复制到 $(printf '%s' "$COPY" | tr ',' '\n' | grep -c .) 个部门租户 ..."
else
  echo "[3/4] 入库（Nexent 标准流水线：MinIO + data-process，按标题切块）..."
fi
ERRF="$(mktemp)"; OUTF="$(mktemp)"
# 进度行（@progress 开头）实时显示；其余输出只取最后一行结果
$X docker exec -w /opt/backend -e PYTHONPATH=/opt/backend nexent-config \
  python -u /tmp/sync_regulations_kb.py --email "$EMAIL" --kb "$KB" --dir /tmp/ctas_kb --copy-to "$COPY" \
    --batch "${CTAS_KB_BATCH:-6}" --wait "${CTAS_KB_WAIT:-600}" 2>"$ERRF" \
  | while IFS= read -r line; do
      case "$line" in
        '@progress '*) printf '%s\n' "${line#@progress }" ;;
        *) printf '%s\n' "$line" >>"$OUTF" ;;
      esac
    done || true
RESULT="$(tail -n 1 "$OUTF")"; rm -f "$OUTF"
case "$RESULT" in
  '{"tenant"'*) rm -f "$ERRF" ;;
  *) echo "法规知识库同步失败：$(grep -E "同步中止|Error" "$ERRF" | tail -1)" >&2; rm -f "$ERRF"; exit 3 ;;
esac

echo "[4/4] 回写同步记录到业务平台（法规库页面据此显示各租户、各法规的联动状态）..."
if [ $ALL = 1 ]; then
  printf '%s\n' "$RESULT" | $X docker exec -i -w /app "$CTAS" python -m app.kb_sync record /tmp/ctas_kb/manifest.json --email "$EMAIL" --all >/dev/null
else
  printf '%s\n' "$RESULT" | $X docker exec -i -w /app "$CTAS" python -m app.kb_sync record /tmp/ctas_kb/manifest.json --email "$EMAIL" >/dev/null
fi
# 摘要（各租户：复制 / 上传 / 未变 / 移除）；有租户失败时退出码为 4
printf '%s\n' "$RESULT" | $X docker exec -i -w /app "$CTAS" python -m app.kb_sync summary
