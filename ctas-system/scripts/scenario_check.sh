#!/bin/sh
# 场景测试：仿真附件（testdata/10_本部门资料、11_场景问题）+ 场景问题，从页面接口走一遍
# 「本部门资料库上传 → 同步进部门 Nexent 租户 → 法规问答 / 部门智能体作答（含对话附件）→ 部门隔离」，并对回答判分。
#
# 不碰业务库：克隆一次性库 ctas_scn + 复制数据卷，用临时容器（当前工作区代码）运行。
# 会调用 Nexent 智能体（产生少量模型用量），并把仿真资料临时同步进信访室 / 案件监督管理室 / 巡察工作办公室 /
# 党风政风监督室的 Nexent「本部门资料库」；结束时（含中途失败）按业务库重新同步这几个部门，仿真资料随之移除。
# 前提：部门租户模式（deploy.sh --dept-tenants）已开通；ctas、ctas-db、nexent-config 在运行。
# 用法：sh scripts/scenario_check.sh            结果明细：scripts/scenario_check.json
#       SCENARIO_ONLY=AG-01,QA-03 sh scripts/scenario_check.sh   只跑指定场景（资料照常准备）
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "$(uname -s)" in MINGW*|MSYS*) WROOT="$(cd "$ROOT" && pwd -W)";; *) WROOT="$ROOT";; esac
X="env MSYS_NO_PATHCONV=1"
DB=ctas_scn
VOL=ctas_scn_data
C=ctas-scn
ENVF="$(mktemp)"
ENVF_ARG="$(cygpath -m "$ENVF" 2>/dev/null || echo "$ENVF")"   # Git Bash 下 docker 要 Windows 路径
DEPTS=""
RC=0

cleanup() {
  # 恢复：按业务库重新同步这几个部门的本部门资料库（业务库里没有仿真资料，同步后即从 Nexent 移除）
  for D in $DEPTS; do
    (unset MSYS_NO_PATHCONV; sh "$ROOT/docker/nexent/sync_dept_kb.sh" --dept "$D" >/dev/null 2>&1) \
      || echo "[注意] 部门 $D 的本部门资料库未能恢复，请手动运行：sh docker/nexent/sync_dept_kb.sh --dept $D"
  done
  docker rm -f $C >/dev/null 2>&1 || true
  $X docker exec ctas-db dropdb -U ctas --if-exists $DB >/dev/null 2>&1 || true
  docker volume rm -f $VOL >/dev/null 2>&1 || true
  rm -f "$ENVF"
}
trap cleanup EXIT

[ "$($X docker exec -w /app ctas python -c "from app import nexent_client as n; print(n.load_settings().get('tenant_mode', ''))" 2>/dev/null)" = per_dept ] \
  || { echo "需要部门租户模式（sh scripts/deploy.sh --dept-tenants）"; exit 2; }

echo "[1/5] 克隆业务库 → $DB，复制数据卷，启动临时容器 ..."
$X docker exec ctas-db sh -c "dropdb -U ctas --if-exists $DB && createdb -U ctas $DB && pg_dump -U ctas ctas | psql -q -U ctas -d $DB >/dev/null"
docker volume rm -f $VOL >/dev/null 2>&1 || true
docker volume create $VOL >/dev/null
VOLSRC="$(docker inspect ctas --format '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Name}}{{end}}{{end}}')"
$X docker run --rm --entrypoint sh -v "$VOLSRC:/from:ro" -v $VOL:/to ctas-system:2.0 -c "cp -a /from/. /to/"
docker inspect ctas --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -E '^(CTAS_|NEXENT_|SECRET_KEY|DATABASE_URL|TZ|CORS_ORIGINS)' \
  | sed -E "s#^(DATABASE_URL=.*)/ctas\$#\1/$DB#" > "$ENVF"
grep -q "/$DB\$" "$ENVF" || { echo "DATABASE_URL 未指向克隆库，中止"; exit 1; }
NET="$(docker inspect ctas --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' | tr ' ' '\n' | grep -v nexent | head -n 1)"
$X docker run -d --name $C --network "$NET" --env-file "$ENVF_ARG" -v $VOL:/app/data \
  -v "$WROOT/backend/app:/app/app:ro" --tmpfs /app/app/data -v "$WROOT/backend:/src:ro" -v "$WROOT/testdata:/td:ro" \
  -w /app -e PYTHONPATH=/app --entrypoint sh ctas-system:2.0 -c "sleep 7200" >/dev/null
docker network connect nexent_network $C
$X docker exec -i -w /app $C python - <<'PY'
import os
assert os.environ["DATABASE_URL"].endswith("/ctas_scn"), "只允许在克隆库上运行"
from app import migrate, tenancy
from app.database import Base, SessionLocal, engine
from app.models import Department, User
from app.security import hash_password
from app.seed import USERS
Base.metadata.create_all(bind=engine)
migrate.migrate(engine)
db = SessionLocal()
tenancy.bootstrap(db)
depts = {d.code: d for d in db.query(Department)}
for username, password, real_name, role, code in USERS:     # 克隆库里恢复演示账号（默认密码、启用）
    u = db.query(User).filter(User.username == username).first()
    if u is None:
        u = User(username=username, real_name=real_name)
        db.add(u)
    d = depts.get(code)
    u.password_hash, u.role, u.is_active = hash_password(password), role, True
    if d is not None:
        u.dept_id, d.enabled = d.id, True
db.commit()
PY
$X docker exec $C cp /src/scenario_check.py /app/scenario_check.py

echo "[2/5] 各部门上传仿真资料（Word 段落 / 表格、GBK 文本、PDF），核对抽取与隔离 ..."
$X docker exec -w /app $C python scenario_check.py prepare /td \
  || { echo "准备阶段未通过（退出码 $?），不再提问"; exit 1; }

echo "[3/5] 同步进各部门的 Nexent「本部门资料库」..."
DEPTS="$($X docker exec -w /app $C python -c "
from app.database import SessionLocal
from app.models import Department
db = SessionLocal()
print(' '.join(str(d.id) for d in db.query(Department).filter(Department.code.in_(['XFS', 'AJGL', 'XCB', 'DFZF'])).order_by(Department.id)))")"
for D in $DEPTS; do
  (unset MSYS_NO_PATHCONV; CTAS_CONTAINER=$C sh "$ROOT/docker/nexent/sync_dept_kb.sh" --dept "$D") || RC=1
done

echo "[4/5] 场景提问（法规问答 + 部门智能体，调用 Nexent）..."
$X docker exec -w /app -e SCENARIO_ONLY="${SCENARIO_ONLY:-}" $C python scenario_check.py ask /td || RC=1
docker cp $C:/tmp/scenario_report.json "$ROOT/scripts/scenario_check.json" >/dev/null 2>&1 || true

echo "[5/5] 恢复各部门的本部门资料库、清理临时容器与克隆库 ..."
exit $RC
