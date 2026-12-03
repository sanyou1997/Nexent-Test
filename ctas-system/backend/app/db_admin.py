"""数据库管理（管理控制台 → 数据库管理）：表统计、完整性校验、ANALYZE、VACUUM、在线备份、性能面板。

- 只读统计与校验用独立连接上的原生 SQL（不经 ORM，不受部门行级过滤影响；只出条数 / 体积，不出内容）。
- VACUUM 用普通 VACUUM (ANALYZE)：回收死元组、可在线执行、不锁表；不做 VACUUM FULL（会独占锁表，业务停摆）。
- 在线备份：应用镜像里没有 pg_dump，这里用 psycopg 的 COPY 在一个可重复读快照里导出全部表，生成与
  pg_dump 纯文本格式同构的 SQL（建序列 → 建表 → COPY 数据 → 序列归位 → 外键 → 索引），gzip 压缩后放在
  数据卷 data/backups/db/。恢复：gunzip -c 备份.sql.gz | psql -U ctas -d <空库>。
  备份含各部门数据，按部门隔离要求不提供网页下载，只能在服务器上取用（见 restore_hint）。
- 维护操作互斥（同一时刻只跑一项），并写审计日志（由路由层负责）。
"""
from __future__ import annotations

import gzip
import os
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable

from app.config import BASE_DIR, settings
from app.database import IS_SQLITE, engine

DATA_DIR = BASE_DIR / "data"
BACKUP_DIR = DATA_DIR / "backups" / "db"
BACKUP_NAME = re.compile(r"^ctas-\d{8}-\d{6}\.(sql\.gz|db)$")
_op_lock = threading.Lock()
_last_check: dict | None = None

# 表的中文说明（未列出的显示表名）
TABLE_LABELS = {
    "alert_feedback": "碰撞命中反馈", "alerts": "碰撞命中 / 预警", "appeals": "申诉复查", "archives": "档案（已下线）",
    "audit_logs": "审计日志", "bank_statements": "资金流水", "cases": "案件（已下线）", "conduct_cases": "党风问题（已下线）",
    "data_grants": "移交授权（旧版）", "datasets": "碰撞数据集", "departments": "部门", "disposition_suggestions": "处置建议",
    "document_templates": "文书模板", "document_versions": "文书版本", "documents": "文书", "historical_reports": "历史报告",
    "import_batches": "导入批次", "inspection_findings": "巡察问题（已下线）", "inspections": "巡察（已下线）",
    "integrity_reply_records": "廉政回复（已下线）", "interrogations": "谈话记录", "keyword_whitelist": "关键词白名单",
    "llm_calls": "智能体调用记录", "llm_quotas": "部门调用配额", "nexent_conversations": "智能体会话",
    "person_archives": "人员档案（已下线）", "person_relations": "人员关系", "petitions": "信访件（已下线）",
    "platform_meta": "平台元数据", "regulation_articles": "法规条文", "regulations": "法规", "report_findings": "报告问题",
    "report_references": "报告引用", "supervise_dispatches": "督办（已下线）", "supervise_models": "碰撞模型",
    "transcripts": "录音转写", "trial_materials": "送审材料", "trials": "审理事项", "users": "用户账号",
    "verify_rule": "文书校验规则",
}


class Busy(Exception):
    pass


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _run_exclusive(fn, *a, **kw):
    if not _op_lock.acquire(blocking=False):
        raise Busy("另一项数据库维护操作正在进行，请稍后再试")
    try:
        return fn(*a, **kw)
    finally:
        _op_lock.release()


def _table_names(conn) -> list[str]:
    return sorted(sa.inspect(conn).get_table_names())


def disk_usage() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    u = shutil.disk_usage(DATA_DIR)
    return {"total": u.total, "used": u.used, "free": u.free, "pct": round(u.used * 100 / u.total, 1) if u.total else 0,
            "path": "平台数据目录"}


def db_size() -> int:
    if IS_SQLITE:
        try:
            return os.path.getsize(settings.DB_PATH)
        except OSError:
            return 0
    with engine.connect() as c:
        return int(c.execute(sa.text("SELECT pg_database_size(current_database())")).scalar() or 0)


# ---------------------------------------------------------------- 表统计 / 性能面板

def table_stats() -> list[dict]:
    out = []
    with engine.connect() as c:
        names = _table_names(c)
        if IS_SQLITE:
            for t in names:
                rows = c.execute(sa.text(f"SELECT count(*) FROM {_q(t)}")).scalar() or 0
                idx = len(c.execute(sa.text(f"PRAGMA index_list({_q(t)})")).all())
                out.append({"name": t, "label": TABLE_LABELS.get(t, ""), "rows": rows, "indexes": idx,
                            "size": 0, "dead": 0, "last_vacuum": "", "last_analyze": ""})
            return out
        meta = {r.relname: r for r in c.execute(sa.text(
            "SELECT relname, n_dead_tup, pg_total_relation_size(relid) AS size, "
            "greatest(last_vacuum, last_autovacuum) AS vac, greatest(last_analyze, last_autoanalyze) AS ana "
            "FROM pg_stat_user_tables WHERE schemaname = current_schema()")).all()}
        idx = dict(c.execute(sa.text(
            "SELECT tablename, count(*) FROM pg_indexes WHERE schemaname = current_schema() GROUP BY tablename")).all())
        for t in names:
            rows = c.execute(sa.text(f"SELECT count(*) FROM {_q(t)}")).scalar() or 0   # 精确行数（统计信息重启后会清零）
            m = meta.get(t)
            out.append({
                "name": t, "label": TABLE_LABELS.get(t, ""), "rows": int(rows), "indexes": int(idx.get(t, 0)),
                "size": int(m.size) if m else 0, "dead": int(m.n_dead_tup) if m else 0,
                "last_vacuum": m.vac.strftime("%Y-%m-%d %H:%M") if m and m.vac else "",
                "last_analyze": m.ana.strftime("%Y-%m-%d %H:%M") if m and m.ana else "",
            })
    return out


def _orm_fks():
    """ORM 声明的外键：[(子表, 子列, 父表, 父列)]。"""
    from app.database import Base
    out = []
    for t in Base.metadata.tables.values():
        for fk in t.foreign_keys:
            out.append((t.name, fk.parent.name, fk.column.table.name, fk.column.name))
    return out


LOOKUP_PARENTS = {"users", "departments"}


def missing_indexes() -> list[dict]:
    """缺失索引建议：① 指向业务记录的外键列没有以它打头的索引（按父记录查子记录、删除父记录时全表扫）；
    ② 行数过万、顺序扫描远多于索引扫描的表（统计自数据库上次重启）。"""
    out = []
    with engine.connect() as c:
        insp = sa.inspect(c)
        have = set(insp.get_table_names())
        lead: dict[str, set[str]] = {}
        for t in have:
            cols = set()
            pk = insp.get_pk_constraint(t).get("constrained_columns") or []
            if pk:
                cols.add(pk[0])
            for ix in insp.get_indexes(t):
                if ix.get("column_names"):
                    cols.add(ix["column_names"][0])
            for uc in insp.get_unique_constraints(t):
                if uc.get("column_names"):
                    cols.add(uc["column_names"][0])
            lead[t] = cols
        seen = set()
        for child, col, parent, _pcol in _orm_fks():
            if parent in LOOKUP_PARENTS:   # 经办人 / 部门这类引用：不按它查、也不删父记录，不值得为它建索引
                continue
            if child in have and col not in lead.get(child, set()) and (child, col) not in seen:
                seen.add((child, col))
                out.append({"table": child, "label": TABLE_LABELS.get(child, ""), "column": col,
                            "reason": f"外键列（引用 {parent}）没有索引"})
        if not IS_SQLITE:
            for r in c.execute(sa.text(
                    "SELECT relname, seq_scan, coalesce(idx_scan, 0) AS idx_scan, n_live_tup FROM pg_stat_user_tables "
                    "WHERE schemaname = current_schema() AND n_live_tup > 10000 AND seq_scan > 200 "
                    "AND seq_scan > 10 * coalesce(idx_scan, 0)")).all():
                out.append({"table": r.relname, "label": TABLE_LABELS.get(r.relname, ""), "column": "",
                            "reason": f"顺序扫描 {r.seq_scan} 次、索引扫描 {r.idx_scan} 次（{r.n_live_tup} 行）"})
    return out


# ---------------------------------------------------------------- 完整性校验

def integrity_check(db) -> dict:
    return _run_exclusive(_integrity_check, db)


def _integrity_check(db) -> dict:
    global _last_check
    from app import audit
    from app.database import Base
    t0 = time.time()
    items = []
    total_rows, read_errors = 0, []
    with engine.connect() as c:
        insp = sa.inspect(c)
        have = set(insp.get_table_names())
        # ① 表结构与程序一致
        miss_t = sorted(set(Base.metadata.tables) - have)
        miss_c = []
        for name, t in Base.metadata.tables.items():
            if name in have:
                cols = {x["name"] for x in insp.get_columns(name)}
                miss_c += [f"{name}.{col.name}" for col in t.columns if col.name not in cols]
        items.append({"key": "schema", "label": "表结构与程序一致", "ok": not miss_t and not miss_c,
                      "detail": "一致" if not miss_t and not miss_c else
                      "缺表：" + "、".join(miss_t) + ("；" if miss_t and miss_c else "") + ("缺列：" + "、".join(miss_c[:10]) if miss_c else "")})
        # ② 全表可读（顺序读一遍每张表）
        for t in sorted(have):
            try:
                total_rows += int(c.execute(sa.text(f"SELECT count(*) FROM {_q(t)}")).scalar() or 0)
            except Exception as e:  # noqa: BLE001
                c.rollback()
                read_errors.append(f"{t}：{type(e).__name__}")
        items.append({"key": "readable", "label": "全部表可完整读取", "ok": not read_errors,
                      "detail": f"{len(have)} 张表、{total_rows} 行" if not read_errors else "读取失败：" + "；".join(read_errors)})
        # ③ 引擎级检查：SQLite integrity_check / PostgreSQL 索引有效性
        if IS_SQLITE:
            res = [r[0] for r in c.execute(sa.text("PRAGMA integrity_check")).all()]
            items.append({"key": "engine", "label": "SQLite integrity_check", "ok": res == ["ok"], "detail": "；".join(res[:5])})
        else:
            bad = [r[0] for r in c.execute(sa.text(
                "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema() "
                "AND (NOT i.indisvalid OR NOT i.indisready)")).all()]
            items.append({"key": "engine", "label": "索引全部有效", "ok": not bad,
                          "detail": "全部有效" if not bad else "失效索引：" + "、".join(bad)})
        # ④ 外键引用无悬空
        orphans = []
        for child, col, parent, pcol in _orm_fks():
            if child not in have or parent not in have:
                continue
            n = c.execute(sa.text(
                f"SELECT count(*) FROM {_q(child)} x WHERE x.{_q(col)} IS NOT NULL AND NOT EXISTS "
                f"(SELECT 1 FROM {_q(parent)} p WHERE p.{_q(pcol)} = x.{_q(col)})")).scalar() or 0
            if n:
                orphans.append(f"{child}.{col} → {parent}：{n} 行")
        items.append({"key": "fk", "label": "外键引用无悬空记录", "ok": not orphans,
                      "detail": f"检查 {len(_orm_fks())} 处引用，无悬空" if not orphans else "；".join(orphans)})
    # ⑤ 审计哈希链未被篡改
    chain = audit.verify_chain(db)
    items.append({"key": "audit", "label": "审计日志哈希链完整", "ok": bool(chain["valid"]),
                  "detail": f"{chain['total']} 条，未被篡改" if chain["valid"] else f"在第 {chain['broken_at']} 条断裂"})
    size = db_size()
    _last_check = {
        "ok": all(i["ok"] for i in items), "items": items, "tables": len(have), "rows": total_rows, "size": size,
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(time.time() - t0, 2),
    }
    return _last_check


def last_check() -> dict | None:
    return _last_check


# ---------------------------------------------------------------- ANALYZE / VACUUM

def _dead_total(c) -> int:
    if IS_SQLITE:
        return 0
    return int(c.execute(sa.text(
        "SELECT coalesce(sum(n_dead_tup), 0) FROM pg_stat_user_tables WHERE schemaname = current_schema()")).scalar() or 0)


def analyze() -> dict:
    def run():
        t0 = time.time()
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(sa.text("ANALYZE"))
        return {"seconds": round(time.time() - t0, 2)}
    return _run_exclusive(run)


def vacuum() -> dict:
    def run():
        t0 = time.time()
        before_size = db_size()
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            before_dead = _dead_total(c)
            c.execute(sa.text("VACUUM" if IS_SQLITE else "VACUUM (ANALYZE)"))
        time.sleep(0.5)   # 统计收集器异步更新
        with engine.connect() as c:
            after_dead = _dead_total(c)
        return {"seconds": round(time.time() - t0, 2), "dead_before": before_dead, "dead_after": after_dead,
                "size_before": before_size, "size_after": db_size()}
    return _run_exclusive(run)


# ---------------------------------------------------------------- 在线备份

def restore_hint(name: str) -> str:
    if name.endswith(".db"):
        return f"docker cp ctas:/app/data/backups/db/{name} ./  # SQLite 库文件，替换 data 下的库文件即可"
    # 全部在容器内完成（宿主不需要装 PostgreSQL 客户端；PowerShell 管道会损坏二进制文件，故不经宿主管道）。
    # 先恢复到新库 ctas_restore 核对，确认后再切换，不直接覆盖业务库。
    return (f"docker cp ctas:/app/data/backups/db/{name} . ; docker cp {name} ctas-db:/tmp/{name} ; "
            f"docker exec ctas-db sh -c \"createdb -U ctas ctas_restore && gunzip -c /tmp/{name} | psql -q -U ctas -d ctas_restore\"")


def list_backups() -> list[dict]:
    if not BACKUP_DIR.is_dir():
        return []
    out = []
    for p in BACKUP_DIR.iterdir():
        if p.is_file() and BACKUP_NAME.match(p.name):
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size,
                        "created_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        "restore": restore_hint(p.name)})
    return sorted(out, key=lambda x: x["name"], reverse=True)


def delete_backup(name: str) -> None:
    if not BACKUP_NAME.match(name or ""):
        raise ValueError("备份文件名不合法")
    p = BACKUP_DIR / name
    if not p.is_file():
        raise FileNotFoundError(name)
    p.unlink()


def backup() -> dict:
    return _run_exclusive(_backup)


def _backup() -> dict:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    t0 = time.time()
    if IS_SQLITE:
        dst = BACKUP_DIR / f"ctas-{stamp}.db"
        src = sqlite3.connect(settings.DB_PATH)
        try:
            out = sqlite3.connect(dst)
            with out:
                src.backup(out)
            out.close()
        finally:
            src.close()
        return {"name": dst.name, "size": dst.stat().st_size, "tables": None, "rows": None,
                "seconds": round(time.time() - t0, 2), "restore": restore_hint(dst.name)}
    return _pg_backup(stamp, t0)


_NEXTVAL = re.compile(r"nextval\('([^']+)'(?:::regclass)?\)")


def _pg_backup(stamp: str, t0: float) -> dict:
    import psycopg

    dst = BACKUP_DIR / f"ctas-{stamp}.sql.gz"
    part = dst.with_name(dst.name + ".part")
    url = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    md = sa.MetaData()
    md.reflect(bind=engine)
    # 不按外键排序：建表时不带外键、数据导完再加外键，顺序无关（cases ↔ trials 互相引用，本来也排不出来）
    tables = sorted(md.tables.values(), key=lambda t: t.name)
    dialect = engine.dialect
    serial: list[tuple[str, str, str]] = []      # (表, 列, 序列)
    for t in tables:
        for col in t.columns:
            arg = getattr(col.server_default, "arg", None) if col.server_default is not None else None
            m = _NEXTVAL.search(str(arg)) if arg is not None else None
            if m:
                serial.append((t.name, col.name, m.group(1)))

    def ddl(el) -> bytes:
        return (str(el.compile(dialect=dialect)).strip() + ";\n").encode("utf-8")

    creates = {t.name: ddl(CreateTable(t, include_foreign_key_constraints=[])) for t in tables}
    # 自增主键会被渲染成 SERIAL（建表时自带序列，名字由库决定）：恢复后按 pg_get_serial_sequence 归位；
    # 其余 nextval 默认值引用的是具名序列，须先建序列
    own_serial = {(t, c) for t, c, _s in serial
                  if re.search(rf'(^|[\s(,"]){re.escape(c)}"?\s+(SMALL|BIG)?SERIAL\b', creates[t].decode("utf-8"))}
    named = [(t, c, s) for t, c, s in serial if (t, c) not in own_serial]

    rows_total = 0
    try:
        with psycopg.connect(url) as conn, gzip.open(part, "wb", compresslevel=6) as f:
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ   # 一致快照：备份期间业务照常写
            conn.read_only = True
            f.write((f"-- 纪检监察业务辅助平台 数据库在线备份 {stamp}\n"
                     f"-- 恢复：gunzip -c {dst.name} | psql -U ctas -d <空库>\n"
                     "SET client_encoding = 'UTF8';\nSET standard_conforming_strings = on;\n"
                     "SET check_function_bodies = false;\nBEGIN;\n\n").encode("utf-8"))
            for _t, _c, seq in named:
                f.write(f"CREATE SEQUENCE IF NOT EXISTS {seq};\n".encode("utf-8"))
            f.write(b"\n")
            for t in tables:
                f.write(creates[t.name])
            f.write(b"\n")
            with conn.cursor() as cur:
                for t in tables:
                    cols = ", ".join(_q(c.name) for c in t.columns)
                    f.write(f"COPY {_q(t.name)} ({cols}) FROM stdin;\n".encode("utf-8"))
                    with cur.copy(f"COPY {_q(t.name)} ({cols}) TO STDOUT") as cp:
                        for chunk in cp:
                            f.write(bytes(chunk))
                    f.write(b"\\.\n\n")
                    cur.execute(f"SELECT count(*) FROM {_q(t.name)}")
                    rows_total += int(cur.fetchone()[0])
            for t, c, seq in serial:
                target = f"pg_get_serial_sequence('{_q(t)}', '{c}')" if (t, c) in own_serial else f"'{seq}'"
                if (t, c) not in own_serial:
                    f.write(f"ALTER SEQUENCE {seq} OWNED BY {_q(t)}.{_q(c)};\n".encode("utf-8"))
                f.write((f"SELECT pg_catalog.setval({target}, coalesce((SELECT max({_q(c)}) FROM {_q(t)}), 1), "
                         f"(SELECT max({_q(c)}) FROM {_q(t)}) IS NOT NULL);\n").encode("utf-8"))
            f.write(b"\n")
            for t in tables:
                for fk in t.foreign_key_constraints:
                    f.write(ddl(AddConstraint(fk)))
            for t in tables:
                for ix in sorted(t.indexes, key=lambda i: i.name or ""):
                    f.write(ddl(CreateIndex(ix)))
            f.write(b"\nCOMMIT;\n")
        part.replace(dst)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    return {"name": dst.name, "size": dst.stat().st_size, "tables": len(tables), "rows": rows_total,
            "seconds": round(time.time() - t0, 2), "restore": restore_hint(dst.name)}
