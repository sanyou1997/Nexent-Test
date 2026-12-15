#!/bin/sh
# 部门资料库 → 各部门 Nexent 租户「本部门资料库」单向增量同步（按同步指纹只重传有变化的资料，删掉的自动移除）。
# 只同步已开通本部门 Nexent 租户的部门；资料只进本部门自己的租户，别的部门的智能体检索不到。
#
# 用法：
#   sh docker/nexent/sync_dept_kb.sh                 只同步有变化的部门（没有变化时几秒内结束，适合定时任务）
#   sh docker/nexent/sync_dept_kb.sh --all           所有已开通租户的部门
#   sh docker/nexent/sync_dept_kb.sh --dept <部门id>  只同步一个部门
#   加 --no-bind：首次建库后不自动绑定给场景智能体（部署脚本随后会统一安装智能体时用）
#
# 定时同步（Linux crontab，每 5 分钟；上一轮没跑完会自动跳过）：
#   */5 * * * * cd /opt/ctas-system && sh docker/nexent/sync_dept_kb.sh >> /var/log/ctas_dept_kb.log 2>&1
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
case "$(uname -s)" in MINGW*|MSYS*) HERE="$(cd "$HERE" && pwd -W)";; esac
X="env MSYS_NO_PATHCONV=1"
KB="本部门资料库"
CTAS="${CTAS_CONTAINER:-ctas}"      # 业务平台容器名（检查时可指向临时容器）

MODE=changed; ONLY=""; BIND=1
while [ $# -gt 0 ]; do
  case "$1" in
    --all) MODE=all ;;
    --dept) ONLY="${2:?--dept 后面要跟部门 id}"; MODE=all; shift ;;
    --no-bind) BIND=0 ;;
    *) sed -n '2,12p' "$0"; exit 2 ;;
  esac
  shift
done

# 防止定时任务重叠：上一轮还在跑就跳过（锁超过 2 小时视为残留）
LOCK="${TMPDIR:-/tmp}/ctas_dept_kb.lock"
find "$LOCK" -maxdepth 0 -mmin +120 -exec rmdir {} \; 2>/dev/null || true
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "部门资料库：上一轮同步还在进行，本次跳过"
  exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

if [ $MODE = all ]; then
  ROWS="$($X docker exec -w /app "$CTAS" python -m app.dept_kb pending --all)"
else
  ROWS="$($X docker exec -w /app "$CTAS" python -m app.dept_kb pending)"
fi
[ -n "$ONLY" ] && ROWS="$(printf '%s\n' "$ROWS" | grep "^$ONLY:" || true)"
if [ -z "$ROWS" ]; then
  echo "部门资料库：没有需要同步的部门"
  exit 0
fi

docker cp "$HERE/sync_regulations_kb.py" nexent-config:/tmp/sync_regulations_kb.py
FAILED=0
OLDIFS="$IFS"; IFS='
'
for ROW in $ROWS; do
  IFS="$OLDIFS"
  DID="$(echo "$ROW" | cut -d: -f1)"; CODE="$(echo "$ROW" | cut -d: -f2)"; EMAIL="$(echo "$ROW" | cut -d: -f3-)"
  D="ctas_dkb_$DID"
  # 导出 → 容器间直接传输（不落宿主机）
  if ! { $X docker exec -w /app "$CTAS" sh -c "rm -rf /tmp/$D && python -m app.dept_kb export /tmp/$D $DID" >/dev/null \
         && $X docker exec nexent-config rm -rf "/tmp/$D" \
         && $X docker exec "$CTAS" tar -C /tmp -cf - "$D" | $X docker exec -i nexent-config tar -C /tmp -xf -; }; then
    echo "[$CODE] 导出本部门资料失败" >&2
    FAILED=1
    continue
  fi
  ERRF="$(mktemp)"; OUTF="$(mktemp)"
  # 进度行（@progress 开头）实时显示；其余输出只取最后一行结果
  $X docker exec -w /opt/backend -e PYTHONPATH=/opt/backend nexent-config \
    python -u /tmp/sync_regulations_kb.py --email "$EMAIL" --kb "$KB" --dir "/tmp/$D" \
      --batch "${CTAS_KB_BATCH:-6}" --wait "${CTAS_KB_WAIT:-600}" 2>"$ERRF" \
    | while IFS= read -r line; do
        case "$line" in
          '@progress '*) printf '[%s]%s\n' "$CODE" "${line#@progress }" ;;
          *) printf '%s\n' "$line" >>"$OUTF" ;;
        esac
      done || true
  RESULT="$(tail -n 1 "$OUTF")"; rm -f "$OUTF"
  case "$RESULT" in
    '{"tenant"'*)
      printf '%s\n' "$RESULT" | $X docker exec -i -w /app "$CTAS" python -m app.dept_kb record "$DID" "/tmp/$D/manifest.json" >/dev/null
      UP="$(printf '%s' "$RESULT" | sed -n 's/.*"uploaded": \([0-9]*\).*/\1/p')"
      SK="$(printf '%s' "$RESULT" | sed -n 's/.*"skipped": \([0-9]*\).*/\1/p')"
      echo "[$CODE] 本部门资料库：上传 ${UP:-0} 份，未变 ${SK:-0} 份$(printf '%s' "$RESULT" | grep -q '"removed": \[\]' || echo '，已移除删掉的资料')"
      case "$RESULT" in
        *'"still_processing": []'*) ;;
        *) echo "[$CODE] 注意：有资料还没入库完成，下一轮同步会补齐" >&2 ;;
      esac
      # 首次建库：绑定给本部门的场景智能体（与公共法规库一起检索）；保留各智能体现有的模型与提示词
      case "$RESULT" in
        *'"created": true'*)
          if [ $BIND = 1 ]; then
            docker cp "$HERE/install_scene_agents.py" nexent-config:/tmp/install_scene_agents.py >/dev/null
            if $X docker exec -w /opt/backend -e PYTHONPATH=/opt/backend nexent-config \
                python /tmp/install_scene_agents.py --email "$EMAIL" --dept-kb "$KB" >/dev/null; then
              echo "[$CODE] 已把本部门资料库绑定给场景智能体"
            else
              echo "[$CODE] 绑定场景智能体失败：重跑 scripts/deploy.sh 即可补上" >&2
              FAILED=1
            fi
          fi ;;
      esac ;;
    *)
      echo "[$CODE] 本部门资料库同步失败：$(grep -E "同步中止|Error" "$ERRF" | tail -1)" >&2
      FAILED=1 ;;
  esac
  rm -f "$ERRF"
  $X docker exec "$CTAS" rm -rf "/tmp/$D" || true
  $X docker exec nexent-config rm -rf "/tmp/$D" || true
  IFS='
'
done
IFS="$OLDIFS"
exit $FAILED
