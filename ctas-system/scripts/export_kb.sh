#!/bin/sh
# 把当前法规库导出成知识库成品（knowledge_base/*.md + manifest.json）。
# 法规全文不进公开仓库（.gitignore），导出结果只留在本机，需要时放进「法规数据包」。
# 平台法规库是主本，正常部署由 docker/nexent/sync_regulations_kb.sh 直接同步，用不到这些文件；
# 它们用于核对知识库内容，以及脚本不能用时在 Nexent 界面手工上传。
# 用法：sh scripts/export_kb.sh   （ctas 容器须在运行）
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
X="env MSYS_NO_PATHCONV=1"
OUT="$ROOT/knowledge_base"
mkdir -p "$OUT"
$X docker exec -w /app ctas python -m app.kb_export /tmp/ctas_kb_export
find "$OUT" -maxdepth 1 -type f \( -name "*.md" -o -name "manifest.json" \) ! -name "README.md" -delete
$X docker exec ctas tar -C /tmp/ctas_kb_export -cf - . | tar -C "$OUT" -xf -
echo "已导出到 knowledge_base/：$(find "$OUT" -maxdepth 1 -name "*.md" ! -name README.md | wc -l | tr -d ' ') 部"
