#!/bin/sh
# 全模块功能检查 + 审理引擎自检：在一次性克隆库上运行，不触碰业务库。
#   1) ctas-db 内把业务库 ctas 克隆为 ctas_check（pg_dump | psql，业务库在线也可克隆）
#   2) 把 testdata/ 拷入 ctas 容器，分别运行 platform_check.py（全模块）、ctas_selfcheck.py（审理引擎 107 项）
#      与 tenancy_check.py（部门隔离：部门布局 / 业务模块下线 / 各工具数据与过程结果隔离 / 共享内容只读 / 数据凭证）
#   3) 删除克隆库；结果 JSON 拷回 scripts/platform_check.json
#      以及 casekit_check.py（办案技能包：银行流水批量转换 / 结果表 / Excel / 星链云图 / 智能体工具 / 隔离 / 30 万行耗时）
# 用法：sh scripts/run_checks.sh [platform|selfcheck|tenancy|stability|casekit|all]（默认 all）
# 说明：检查会真实调用 OCR / ASR / Nexent 场景智能体（产生少量 Nexent 会话与调用记录），耗时约 5–10 分钟。
set -e
WHAT="${1:-all}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
X="env MSYS_NO_PATHCONV=1"   # Windows Git Bash：不改写容器内路径

echo "[1/4] 克隆业务库 → ctas_check ..."
$X docker exec ctas-db sh -c 'dropdb -U ctas --if-exists ctas_check && createdb -U ctas ctas_check && pg_dump -U ctas ctas | psql -q -U ctas -d ctas_check >/dev/null'
trap '$X docker exec ctas-db dropdb -U ctas --if-exists ctas_check >/dev/null 2>&1 || true' EXIT

# 检查用演示账号登录。正式环境按要求改过演示账号密码、停用了账号或部门后，只在克隆库里把它们恢复为默认，业务库不受影响。
# 克隆库先按新代码完成部门布局迁移（tenancy.bootstrap，幂等），再恢复演示账号
echo "      克隆库内恢复演示账号（默认密码、启用、默认部门）..."
$X docker exec -i -w /app ctas sh -c 'DATABASE_URL="${DATABASE_URL%/ctas}/ctas_check" python -' <<'PY'
import os
assert os.environ["DATABASE_URL"].endswith("/ctas_check"), "只允许在克隆库上运行"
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
for username, password, real_name, role, code in USERS:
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

echo "[2/4] 拷入测试样本 ..."
$X docker exec ctas rm -rf /tmp/testdata
(cd "$ROOT" && tar -cf - testdata) | $X docker exec -i ctas tar -C /tmp -xf -
docker cp "$ROOT/backend/platform_check.py" ctas:/app/platform_check.py
docker cp "$ROOT/backend/ctas_selfcheck.py" ctas:/app/ctas_selfcheck.py
docker cp "$ROOT/backend/tenancy_check.py" ctas:/app/tenancy_check.py
docker cp "$ROOT/backend/stability_check.py" ctas:/app/stability_check.py
docker cp "$ROOT/backend/casekit_check.py" ctas:/app/casekit_check.py
if [ -d "$ROOT/knowledge_base" ]; then
  $X docker exec ctas rm -rf /tmp/kb_snapshot
  (cd "$ROOT" && tar -cf - knowledge_base) | $X docker exec -i ctas sh -c 'mkdir -p /tmp/kb_snapshot && tar -C /tmp/kb_snapshot -xf -'
fi

RC=0
if [ "$WHAT" = all ] || [ "$WHAT" = platform ]; then
  echo "[3/4] 全模块功能检查 ..."
  $X docker exec -w /app -e CTAS_TESTDATA=/tmp/testdata ctas sh -c 'DATABASE_URL="${DATABASE_URL%/ctas}/ctas_check" python platform_check.py' || RC=1
  docker cp ctas:/tmp/platform_check.json "$ROOT/scripts/platform_check.json" 2>/dev/null || true
fi
if [ "$WHAT" = all ] || [ "$WHAT" = selfcheck ]; then
  echo "[4/4] 审理引擎自检 ..."
  $X docker exec -w /app ctas sh -c 'DATABASE_URL="${DATABASE_URL%/ctas}/ctas_check" python ctas_selfcheck.py' | tail -12 || RC=1
fi
if [ "$WHAT" = all ] || [ "$WHAT" = tenancy ]; then
  echo "[+] 部门隔离自检 ..."
  OUT=$($X docker exec -w /app -e CTAS_KB_SNAPSHOT=/tmp/kb_snapshot/knowledge_base ctas sh -c 'DATABASE_URL="${DATABASE_URL%/ctas}/ctas_check" python tenancy_check.py' 2>&1) || RC=1
  echo "$OUT" | grep -E "^\[FAIL\]|自检|Error" || true
fi
if [ "$WHAT" = all ] || [ "$WHAT" = stability ]; then
  echo "[+] 对话稳定性自检 ..."
  OUT=$($X docker exec -w /app ctas sh -c 'DATABASE_URL="${DATABASE_URL%/ctas}/ctas_check" python stability_check.py' 2>&1) || RC=1
  echo "$OUT" | grep -E "^\[FAIL\]|自检|Error" || true
fi
if [ "$WHAT" = all ] || [ "$WHAT" = casekit ]; then
  echo "[+] 办案技能包自检 ..."
  OUT=$($X docker exec -w /app ctas sh -c 'DATABASE_URL="${DATABASE_URL%/ctas}/ctas_check" python casekit_check.py' 2>&1) || RC=1
  echo "$OUT" | grep -E "^\[FAIL\]|大数据量|自检|Error" || true
fi
exit $RC
