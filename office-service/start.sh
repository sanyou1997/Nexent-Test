#!/bin/sh
# 启动 office-service（办公专区后端）：CTAS 平台通过 ctas_default 网络访问
set -e
DIR=/opt/office-service
mkdir -p "$DIR"

if [ ! -f "$DIR/.env" ]; then
  SECRET=$(openssl rand -hex 24 2>/dev/null || head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
  cat > "$DIR/.env" <<EOF
OFFICE_SECRET=$SECRET
OFFICE_PLATFORM_BASE=http://192.168.2.101:8090
EOF
fi
. "$DIR/.env"

# 每个部门一个 MCP 令牌（令牌 -> 部门 id）
if [ ! -f "$DIR/tokens.json" ]; then
  python3 - <<'PY' > "$DIR/tokens.json"
import json, secrets
depts = {1: "sys", 3: "sc", 5: "jc1", 6: "jc2", 7: "jc3", 8: "bgs", 9: "ajsl"}
print(json.dumps({f"off_{code}_{secrets.token_hex(12)}": did for did, code in depts.items()}, ensure_ascii=False, indent=1))
PY
fi
TOKENS=$(cat "$DIR/tokens.json")

docker rm -f office-service >/dev/null 2>&1 || true
docker run -d --name office-service \
  --restart unless-stopped \
  --network ctas_default \
  -e OFFICE_SECRET="$OFFICE_SECRET" \
  -e OFFICE_PLATFORM_BASE="$OFFICE_PLATFORM_BASE" \
  -e OFFICE_TOKENS="$TOKENS" \
  -v office-data:/data \
  --memory 4g --cpus 4 \
  office-service:1.0 >/dev/null

for i in $(seq 1 30); do
  st=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' office-service 2>/dev/null)
  [ "$st" = healthy ] && break
  sleep 2
done
echo "office-service: $st"
docker exec office-service python -c "import urllib.request,json;print(urllib.request.urlopen('http://127.0.0.1:8098/health',timeout=5).read().decode())"
