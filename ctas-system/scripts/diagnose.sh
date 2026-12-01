#!/bin/sh
# 现场诊断（只读）：收集业务平台、Nexent、识别服务的运行状态，定位「network error」、识别失败、卡顿 / OOM 等问题。
# 不修改任何配置，不重启任何容器；输出不含密码、令牌、API Key 和业务内容。
# 用法（在部署服务器上）：sh ctas-system/scripts/diagnose.sh [小时数，默认 24] > diagnose.txt 2>&1
# 出错后尽快运行，把 diagnose.txt 交给实施人员。
set -u
HOURS="${1:-24}"
export MSYS_NO_PATHCONV=1
sec() { printf '\n===== %s =====\n' "$1"; }
# 日志脱敏：令牌、Key、数据凭证、密码
mask() { sed -E 's/(ctk1|ctas|sk|nexent)[._-][A-Za-z0-9._-]{12,}/\1***/g; s/([Bb]earer )[A-Za-z0-9._-]+/\1***/g; s#(://[^:/ ]+:)[^@ ]+@#\1***@#g; s/((password|api_key|token|secret)[\"'"'"' :=]+)[^\"'"'"' ,}]+/\1***/Ig'; }

sec "1 主机"
date; uname -srm
command -v nproc >/dev/null && echo "CPU 核数：$(nproc)"
free -h 2>/dev/null || true
df -h / /var/lib/docker 2>/dev/null | awk 'NR==1||!seen[$6]++'
echo "负载：$(cat /proc/loadavg 2>/dev/null)"
echo "内核 OOM 记录（最近 20 条，需要 root 权限）："
(dmesg -T 2>/dev/null || true) | grep -iE "out of memory|oom-kill|killed process" | tail -n 20
command -v npu-smi >/dev/null && npu-smi info
command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=index,name,memory.used,memory.total --format=csv

sec "2 容器（重启次数 / 是否被 OOM 杀掉 / 启动时间）"
NAMES="$(docker ps -a --format '{{.Names}}' | grep -E '^(ctas|nexent|supabase|codex-local-asr|deepanalyze-local)' | sort)"
for c in $NAMES; do
  docker inspect -f '{{.Name}} | {{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}} | 重启 {{.RestartCount}} 次 | OOM {{.State.OOMKilled}} | 退出码 {{.State.ExitCode}} | 启动 {{.State.StartedAt}}' "$c"
done
echo "—— 资源占用 ——"
[ -n "$NAMES" ] && docker stats --no-stream --format '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' $NAMES

sec "3 网络：各容器所在的 Docker 网络"
for n in nexent_network nexent_local_ocr; do
  printf '%s：' "$n"
  docker network inspect -f '{{range .Containers}}{{.Name}} {{end}}' "$n" 2>/dev/null || echo "不存在"
done

sec "4 识别服务（从业务平台容器内检查）"
docker exec -i -w /app ctas python - <<'PY' 2>&1 | mask
from app import recognizer as r
e = r.effective()
print("OCR 配置来源:", e["ocr"]["from"], "| 服务:", e["ocr"]["provider"], "| PDF:", e["ocr"]["pdf_mode"])
print("ASR 配置来源:", e["asr"]["from"], "| 服务:", e["asr"]["provider"])
n = r.nexent_config()
print("跟随 Nexent 配置:", "正常" if n.get("ok") else n.get("error") or "未启用")
# 只测 TCP 连通，不上传内容；旧版本平台也能用
import socket
from urllib.parse import urlsplit
for label, url in (("文字识别 " + e["ocr"]["provider"], e["ocr"]["urls"].get(e["ocr"]["provider"], "")),
                   ("扫描 PDF mineru", e["ocr"]["urls"].get("mineru", "")),
                   ("语音识别 " + e["asr"]["provider"], e["asr"]["urls"].get(e["asr"]["provider"], ""))):
    u = urlsplit(url)
    try:
        socket.create_connection((u.hostname or "", u.port or 80), timeout=3).close()
        print(f"[可用] {label} {u.hostname}:{u.port}")
    except OSError as x:
        hint = "找不到主机：容器没启动或不在同一 Docker 网络" if isinstance(x, socket.gaierror) else str(x)
        print(f"[不可用] {label} {u.hostname}:{u.port} · {hint}")
PY
docker ps -a --format '{{.Names}} | {{.Image}} | {{.Status}}' | grep -iE "umi|ocr|asr|paraformer|mineru" || echo "没有找到 OCR / ASR / MinerU 容器（未部署）"

sec "5 Nexent 接入与并发"
docker exec -i -w /app ctas python - <<'PY' 2>&1 | mask
from app import nexent_client as n
s = n.status(force=True)
print({k: s.get(k) for k in ("enabled", "configured", "reachable", "authorized", "agent_count", "error")})
PY
WEB="$(docker port nexent-web 2>/dev/null | head -n 1)"; echo "Nexent 工作台端口映射：${WEB:-未找到 nexent-web}"

sec "6 业务平台：最近 $HOURS 小时的智能体调用失败"
docker exec ctas-db psql -U ctas -d ctas -P pager=off -c "select date_trunc('hour', created_at) as 小时, count(*) as 调用, sum(case when ok then 0 else 1 end) as 失败, round(avg(latency_ms)/1000.0,1) as 平均秒 from llm_calls where created_at > now() at time zone 'utc' - interval '$HOURS hours' group by 1 order by 1" 2>&1
docker exec ctas-db psql -U ctas -d ctas -P pager=off -c "select left(note,120) as 失败原因, count(*) as 次数 from llm_calls where not ok and created_at > now() at time zone 'utc' - interval '$HOURS hours' group by 1 order by 2 desc limit 15" 2>&1 | mask

sec "7 日志中的错误（最近 $HOURS 小时，已脱敏，每类只留末尾若干行）"
for c in ctas ctas-mcp nexent-northbound nexent-runtime nexent-config nexent-web; do
  docker inspect "$c" >/dev/null 2>&1 || continue
  echo "---- $c"
  docker logs --since "${HOURS}h" "$c" 2>&1 \
    | grep -iE "error|exception|traceback|timeout|refused|reset|oom|out of memory|killed|shutting down|Started server process| 50[0-9] " \
    | grep -viE "uvicorn.error|\"level\"|issues" | cut -c1-260 | tail -n 25 | mask
done

sec "8 模型服务（如在本机）"
for p in 8001 8002 8003 8004 8005; do
  m="$(curl -s -m 3 "http://127.0.0.1:$p/metrics" 2>/dev/null | grep -E '^vllm:(num_requests_running|num_requests_waiting|kv_cache_usage_perc|gpu_cache_usage_perc|num_preemptions)' | head -n 6)"
  [ -n "$m" ] && { echo "端口 $p："; echo "$m"; }
done
echo "（模型在另一台推理服务器时，请在那台服务器上执行：curl -s http://127.0.0.1:8001/metrics | grep -E 'num_requests|cache_usage|preemption'）"
printf '\n诊断完成。\n'
