#!/bin/sh
# 清风智鉴首页 41 个技能的真实调用检查：用前端源码里的技能定义（skills.tsx）生成每个技能的真实提问，
# 按该账号本部门实际可用的智能体选执行者（与页面一致），逐个调用 Nexent 并判分。
# 会真实调用智能体（约 41 次，4 路并发，十几分钟），产生少量模型用量和会话记录（归该账号）。
# 前提：平台在运行（默认 http://127.0.0.1:8090）；演示账号是 seed.py 里的默认密码。
# 用法：sh scripts/skills_check.sh [账号，默认 jc1] [只跑的技能 key，逗号分隔]
#       CTAS_API=http://服务器:8090/api sh scripts/skills_check.sh xfs
# 明细：scripts/skills_check_out/result.json（每个技能执行的智能体、用时、问题、完整回答）
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "$(uname -s)" in MINGW*|MSYS*) W() { (cd "$1" && pwd -W); };; *) W() { (cd "$1" && pwd); };; esac
export MSYS_NO_PATHCONV=1
USER_="${1:-jc1}"
ONLY="${2:-}"
API="${CTAS_API:-http://127.0.0.1:8090/api}"
OUT="$ROOT/scripts/skills_check_out"
mkdir -p "$OUT"
PY="$(command -v python3 2>/dev/null || true)"
"$PY" -c "import sys" 2>/dev/null || PY=python

# 1) 把 skills.tsx 打包成 node 能加载的模块（依赖卷与 build_frontend.sh 共用；没有就先装依赖）
FE="$(W "$ROOT/frontend")"
docker run --rm -v "$FE:/fe:ro" -v "$FE/src:/w/src:ro" -v ctas-fe-node-modules:/w/node_modules -v "$(W "$OUT"):/o" -w /w   node:20-alpine sh -c '
  set -e
  cp /fe/package.json /fe/package-lock.json /w/
  [ -x node_modules/.bin/esbuild ] || npm install --no-audit --no-fund --loglevel=error
  node_modules/.bin/esbuild src/pages/home/skills.tsx --bundle --platform=node --format=esm --jsx=automatic \
    --loader:.css=empty --log-level=error --outfile=/o/skills.bundle.mjs'

# 2) 逐个技能真实调用并判分
WR="$(W "$ROOT")"     # Windows 下 python.exe 要 Windows 路径
PYTHONIOENCODING=utf-8 "$PY" "$WR/scripts/skills_check/skills_check.py" "$WR/backend/app/seed.py" "$API" "$USER_" "$(W "$OUT")" "$ONLY"
