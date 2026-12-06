"""办案技能包自检：银行流水批量导入 → 一键转换 → 结果表 / Excel / 资金曲线 / 星链云图 / 智能体工具，以及部门隔离与大数据量耗时。

样例全部为虚构（app/casekit/sample.py 生成）。期望值不调用引擎，直接从样例原始表格按业务口径独立计算后比对。
用法：scripts/run_checks.sh casekit（一次性克隆库上运行）；直接运行时 DATABASE_URL 必须指向非 ctas 的库。
不调用任何外部 AI 服务。CTAS_CASEKIT_PERF_ROWS 控制性能测试的总行数（默认 30 万，0 = 跳过）。
"""
from __future__ import annotations

import csv
import io
import logging
import os
import random
import shutil
import sys
import tempfile
import time
import zipfile
from collections import defaultdict
from pathlib import Path

_db = os.environ.get("DATABASE_URL", "")
if not _db or _db.rstrip("/").endswith("/ctas"):
    raise SystemExit("拒绝在业务库上运行：请用 scripts/run_checks.sh casekit（自动克隆一次性检查库）")

# 结果文件写到临时目录，不进平台数据卷（克隆库的批次编号可能与业务库以后的编号重合）
_STORE = tempfile.mkdtemp(prefix="casekit_store_")
os.environ["CTAS_CASEKIT_DIR"] = _STORE
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app import tenancy  # noqa: E402
from app.casekit import bank, excel, store  # noqa: E402
from app.casekit.sample import FLOW_COLS, SUBJECTS, make_bank_samples  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import USERS  # noqa: E402

logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, note: str = "") -> bool:
    RESULTS.append((name, bool(cond), note))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' · ' + note) if note else ''}", flush=True)
    return bool(cond)


# ---------------------------------------------------------------- 独立期望值
def expected(paths: list[Path]) -> dict:
    """直接读样例原始「流水信息」表，按原工具口径算期望值（不经过引擎）。"""
    acct_owner = {s[1]: s[0] for s in SUBJECTS} | {s[2]: s[0] for s in SUBJECTS}
    seen, rows, dup = set(), [], 0
    last_bal: dict[str, object] = {}
    for p in paths:
        ws = load_workbook(p, read_only=True)["流水信息"]
        it = ws.iter_rows(values_only=True)
        hdr = list(next(it))
        ix = {c: hdr.index(c) for c in FLOW_COLS}
        file_rows = []
        for r in it:
            name, ts, flag = r[ix["用户名称"]], str(r[ix["交易时间"]]), r[ix["借贷标志"]]
            amt, bal = abs(float(r[ix["交易金额"]])), float(r[ix["交易余额"]])
            cp = r[ix["交易对方名称"]] or ""
            cp_acct = r[ix["交易对方账号"]] or r[ix["交易对方卡号"]] or ""
            key = (name, ts, flag, amt, bal, cp)
            if key in seen:
                dup += 1
                continue
            seen.add(key)
            if not cp and cp_acct in acct_owner:
                cp = acct_owner[cp_acct]
            rec = {"name": name, "ts": ts, "in": flag == "进", "amt": amt, "bal": bal, "cp": cp,
                   "cash": r[ix["现金标志"]] == "现金", "note": r[ix["备注"]] or ""}
            rows.append(rec)
            file_rows.append(rec)
        srt = sorted(file_rows, key=lambda x: x["ts"])          # 时间相同保持文件内顺序（稳定排序）
        a, b = srt[-1], srt[-2]
        same_second = a["ts"] == b["ts"]
        ok = (not same_second) or abs(b["bal"] + (a["amt"] if a["in"] else -a["amt"]) - a["bal"]) < 0.005
        last_bal[a["name"]] = a["bal"] if ok else bank.MANUAL_BALANCE
    pair = defaultdict(lambda: [0, 0.0, 0, 0.0])
    for x in rows:
        if x["cp"]:
            p = pair[(x["name"], x["cp"])]
            if x["in"]:
                p[0] += 1; p[1] += x["amt"]
            else:
                p[2] += 1; p[3] += x["amt"]
    owners = defaultdict(set)
    for (n, cp) in pair:
        owners[cp].add(n)
    common = {cp for cp, s in owners.items() if len(s) >= 2}
    subjects = {s[0] for s in SUBJECTS}
    persons = {n: {"in": round(sum(x["amt"] for x in rows if x["name"] == n and x["in"]), 2),
                   "out": round(sum(x["amt"] for x in rows if x["name"] == n and not x["in"]), 2),
                   "rows": sum(1 for x in rows if x["name"] == n)} for n in subjects}
    return {"rows": len(rows), "dup": dup, "pair": {k: (v[0], round(v[1], 2), v[2], round(v[3], 2)) for k, v in pair.items()},
            "common": common, "common_graph": common - subjects, "persons": persons,
            "cash": sum(1 for x in rows if x["cash"]), "last_bal": last_bal,
            "total_in": round(sum(x["amt"] for x in rows if x["in"]), 2),
            "total_out": round(sum(x["amt"] for x in rows if not x["in"]), 2)}


class GbkZipInfo(zipfile.ZipInfo):
    """模拟 Windows 资源管理器 / 老版压缩软件打的包：文件名按 GBK 存、不置 UTF-8 标志位。"""
    def _encodeFilenameFlags(self):  # noqa: N802
        return self.filename.encode("gbk"), self.flag_bits & ~0x800


def make_zip(paths: list[Path], folder: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:
            zi = GbkZipInfo(f"{folder}/{p.name}", date_time=(2026, 12, 3, 9, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, p.read_bytes())
        z.writestr("__MACOSX/._x.xlsx", b"junk")
        z.writestr(f"{folder}/~$临时文件.xlsx", b"junk")
        z.writestr(f"{folder}/说明.txt", "不是流水".encode("utf-8"))
    return buf.getvalue()


def generic_csv(path: Path) -> None:
    """普通银行导出（非央地）：收入 / 支出分两列，户名只在文件名里。"""
    rows = [["交易日期", "交易时间", "收入金额", "支出金额", "账户余额", "对方户名", "对方账号", "摘要"],
            ["2023-05-01", "10:00:00", "5000.00", "", "15000.00", "某市某工程有限公司", "44001500000088880001", "转账"],
            ["2023-05-03", "11:30:00", "", "2000.00", "13000.00", "某某贸易商行", "44001500000088880002", "转账"],
            ["2023-05-09", "09:12:00", "", "3000.00", "10000.00", "", "", "ATM取款"]]
    with path.open("w", encoding="gb18030", newline="") as f:
        csv.writer(f).writerows(rows)


# ---------------------------------------------------------------- 主流程
tmp = Path(tempfile.mkdtemp(prefix="casekit_check_"))
samples = make_bank_samples(tmp / "samples")
E = expected(samples)
gen = tmp / "钱某某-6222999988887777-某农商银行.csv"
generic_csv(gen)

# ---------- 1. 引擎（不经接口） ----------
t0 = time.time()
res = bank.run([(p, p.name) for p in samples])
t_engine = time.time() - t0
T, S = res["tables"], res["summary"]
check("引擎：有效笔数 = 原始行数 − 重复导出", S["rows"] == E["rows"] and S["dup"] == E["dup"],
      f"{S['rows']} 笔，剔除重复 {S['dup']} 笔（期望 {E['rows']} / {E['dup']}），{t_engine:.2f}s")
check("引擎：转入 / 转出合计", abs(S["total_in"] - E["total_in"]) < 0.01 and abs(S["total_out"] - E["total_out"]) < 0.01,
      f"{S['total_in']:.2f} / {S['total_out']:.2f}")
per = {p["name"]: p for p in S["persons"]}
check("引擎：每人笔数与收支", all(per[n]["rows"] == v["rows"] and abs(per[n]["in"] - v["in"]) < 0.01
                                  and abs(per[n]["out"] - v["out"]) < 0.01 for n, v in E["persons"].items()))
m = T["merged"]
dates = list(zip(m["交易日期"], m["交易时间"]))
check("合并：按交易日期、时间升序", dates == sorted(dates))
check("合并：对方户名为空时按对方账号补成被调查人", ((m["本方户名"] == "李某") & (m["对方户名"] == "王某某")
                                            & (m["交易金额"] == 98000.0)).sum() == 1)
pr = T["pairs"]
got_pairs = {(a, b): (int(c), round(float(d), 2), int(e), round(float(f), 2))
             for a, b, c, d, e, f in zip(pr["本方户名"], pr["对方户名"], pr["转入笔数"], pr["转入金额"], pr["转出笔数"], pr["转出金额"])}
check("两两转账：每个组合的笔数与金额", got_pairs == E["pair"], f"{len(got_pairs)} 个组合（期望 {len(E['pair'])}）")
check("两两转账：按净转入从大到小", list(pr["净转入金额"]) == sorted(pr["净转入金额"], reverse=True))
cl, cs = T["common_list"], T["common_summary"]
check("共同对手：与 2 人及以上往来的对方", set(cs["对方户名"]) == E["common"], "、".join(sorted(E["common"])))
check("共同对手清单：同一对手连续成组", all(cl.groupby("组")["对方户名"].nunique() == 1)
      and cl["组"].nunique() == len(E["common"]))
check("存取现：笔数", len(T["cash"]) == E["cash"], f"{len(T['cash'])} 笔")
acc = {r["本方户名"]: r["余额"] for _, r in T["accounts"].iterrows()}
check("各账户简况：余额取最后一笔；同一秒两笔余额对不上的提示手动查询",
      acc == E["last_bal"] and acc["陈某"] == bank.MANUAL_BALANCE)
sa = T["same"]
sal = {(r["本方户名"], r["交易金额"]): r["交易次数"] for _, r in sa.iterrows() if r["方向"] == bank.IN}
check("相同收支：每人工资 30 次", all(sal.get((s[0], round(8650.37 + 1000 * k, 2))) == 30 for k, s in enumerate(SUBJECTS)))
check("相同收支（不含整百）：没有整百金额", all(round(v * 100) % 10000 != 0 for v in T["same_odd"]["交易金额"]))
mo = T["monthly"]
check("资金曲线：每人按月汇总与总收支一致",
      all(abs(mo[mo["本方户名"] == n]["转入金额"].sum() - v["in"]) < 0.01
          and abs(mo[mo["本方户名"] == n]["转出金额"].sum() - v["out"]) < 0.01 for n, v in E["persons"].items()))

# 通用识别 + 无法识别
r2 = bank.run([(gen, gen.name), (samples[0], samples[0].name)])
rep = {r["name"]: r for r in r2["reports"]}
check("其他银行导出：按表头自动识别，户名取自文件名",
      "通用" in rep[gen.name]["format"] and rep[gen.name]["kept"] == 3 and rep[gen.name]["persons"] == ["钱某某"],
      rep[gen.name]["format"])
bad = tmp / "随便一个表.csv"
bad.write_text("甲,乙\n1,2\n", encoding="utf-8")
r3 = bank.load_file(bad, bad.name)["report"]
check("认不出的表格给出原因而不是报错", r3["format"] == "无法识别" and "流水信息" in r3["note"])
try:
    bank.run([(bad, bad.name)])
    check("没有任何流水时提示", False)
except bank.KitError as e:
    check("没有任何流水时提示", "流水" in str(e), str(e)[:40])

# Excel
xp = tmp / "out.xlsx"
t0 = time.time()
excel.write(xp, res, "自检")
t_xl = time.time() - t0
wb = load_workbook(xp, read_only=True)
need = ["客户基本信息", "账号信息", "合并", "存取现", "两两转账", "各账户简况", "共同对手清单", "共同对手总表",
        "相同收支分析", "相同收支（不含整百）", "资金曲线（按月）", "说明"]
check("Excel：各 sheet 与原工具模板一致（外加资金曲线、说明）", wb.sheetnames == need, f"{t_xl:.2f}s")
n_rows = sum(1 for _ in wb["合并"].iter_rows(values_only=True))
check("Excel：合并表行数", n_rows == E["rows"] + 1, f"{n_rows - 1} 行")
hdr = [c.value for c in next(wb["两两转账"].iter_rows(max_row=1))]
check("Excel：两两转账表头", hdr[:9] == bank.PAIR_COLS, "、".join(str(h) for h in hdr[:9]))
wb.close()

# ---------- 2. 接口：上传 / 转换 / 查询 / 下载 / 隔离 ----------
with TestClient(app) as c:
    creds = {u[0]: u[1] for u in USERS}

    def hdr_of(username):
        r = c.post("/api/auth/login", json={"username": username, "password": creds[username]})
        r.raise_for_status()
        return {"Authorization": "Bearer " + r.json()["access_token"]}, r.json()["user"]

    A, _ = hdr_of("admin")
    depts = {d["code"]: d for d in c.get("/api/departments", headers=A).json()["items"]}
    with_kit = [code for code in ("JC1", "JC2", "JC3", "SC") if "casekit" in (depts[code].get("modules") or [])]
    check("已开通资金流水分析的部门自动开通办案技能包", len(with_kit) >= 2, "、".join(with_kit))
    acct = {"JC1": "jc1", "JC2": "jc2", "JC3": "jc3", "SC": "scdc"}
    H1, me1 = hdr_of(acct[with_kit[0]])
    H2, me2 = hdr_of(acct[with_kit[1]])

    def wait(bid, h):
        for _ in range(240):
            b = c.get(f"/api/casekit/batches/{bid}", headers=h).json()
            if b["status"] in ("完成", "失败"):
                return b
            time.sleep(0.5)
        return b

    files = [("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in samples]
    r = c.post("/api/casekit/bank", headers=H1, files=files, data={"name": ""})
    check("上传多个流水文件", r.status_code == 200, r.text[:120] if r.status_code != 200 else f"批次 {r.json()['name']}")
    bid = r.json()["id"]
    b = wait(bid, H1)
    check("一键转换完成", b["status"] == "完成", b.get("error", ""))
    check("批次自动命名（按户名）", b["name"].startswith("张某某、李某、王某某等 5 个文件"), b["name"])
    check("批次摘要与引擎一致", b["summary"]["rows"] == E["rows"] and b["summary"]["common"] == len(E["common"]))
    check("导入情况：每个文件识别为央地格式", all(f.get("format") == "央地" for f in b["files"]))

    zr = c.post("/api/casekit/bank", headers=H1, data={"name": "压缩包导入"},
                files=[("files", ("流水.zip", make_zip(samples[:2], "某案件流水"), "application/zip"))])
    zb = zr.json()
    check("压缩包（GBK 文件名）：只取流水文件，跳过系统 / 临时文件", zr.status_code == 200 and zb["file_count"] == 2
          and len(zb.get("skipped") or []) >= 1, f"跳过：{'；'.join(zb.get('skipped') or [])[:80]}")
    zb = wait(zb["id"], H1)
    check("压缩包批次转换完成，文件名还原为中文", zb["status"] == "完成"
          and {f["name"].split("/")[-1] for f in zb["files"]} == {p.name for p in samples[:2]},
          "、".join(f["name"] for f in zb["files"]))
    r = c.post("/api/casekit/bank", headers=H1, files=[("files", ("a.txt", b"x", "text/plain"))])
    check("没有可用文件时拒绝", r.status_code == 422, r.json().get("detail", ""))

    t = c.get(f"/api/casekit/batches/{bid}/table/merged", headers=H1, params={"page": 2, "size": 50}).json()
    check("结果表分页", t["total"] == E["rows"] and len(t["rows"]) == 50 and t["page"] == 2)
    t = c.get(f"/api/casekit/batches/{bid}/table/merged", headers=H1, params={"person": "陈某", "size": 500}).json()
    check("结果表按本方户名筛选", t["total"] == E["persons"]["陈某"]["rows"]
          and set(r[t["columns"].index("本方户名")] for r in t["rows"]) == {"陈某"})
    t = c.get(f"/api/casekit/batches/{bid}/table/pairs", headers=H1, params={"q": "刘某某"}).json()
    check("结果表关键词查找", t["total"] == 4, f"{t['total']} 行")
    t = c.get(f"/api/casekit/batches/{bid}/table/pairs", headers=H1, params={"sort": "转出金额", "order": "desc"}).json()
    col = [r[t["columns"].index("转出金额")] for r in t["rows"]]
    check("结果表按列排序", col == sorted(col, reverse=True))
    check("没有的表返回 404", c.get(f"/api/casekit/batches/{bid}/table/nope", headers=H1).status_code == 404)
    cv = c.get(f"/api/casekit/batches/{bid}/curve", headers=H1, params={"person": "张某某"}).json()
    check("资金曲线接口", len(cv["persons"]) == 5 and cv["rows"] and all(r[0] == "张某某" for r in cv["rows"]))

    g = c.get(f"/api/casekit/batches/{bid}/graph", headers=H1, params={"limit": 1000}).json()
    names = {n["name"]: n for n in g["nodes"]}
    check("星链云图：被调查人与共同对手分类",
          {n for n, x in names.items() if x["category"] == 0} == {s[0] for s in SUBJECTS}
          and {n for n, x in names.items() if x["category"] == 1} == E["common_graph"],
          f"节点 {len(g['nodes'])}，连线 {len(g['links'])}")
    lk = [x for x in g["links"] if {x["a"], x["b"]} == {"张某某", "李某"}]
    check("星链云图：双方流水各记的同一笔不重复计", len(lk) == 1 and lk[0]["subjects_pair"]
          and max(lk[0]["a_to_b"], lk[0]["b_to_a"]) == 150000.0 and min(lk[0]["a_to_b"], lk[0]["b_to_a"]) == 0)
    gs = c.get(f"/api/casekit/batches/{bid}/graph", headers=H1, params={"mode": "subjects"}).json()
    check("星链云图：只看被调查人之间", {n["category"] for n in gs["nodes"]} == {0} and len(gs["links"]) == 4,
          f"{len(gs['links'])} 条")
    gm = c.get(f"/api/casekit/batches/{bid}/graph", headers=H1, params={"min_amount": 100000, "limit": 1000}).json()
    check("星链云图：金额下限", all(x["total"] >= 100000 for x in gm["links"]) and len(gm["links"]) < len(g["links"]))
    gl = c.get(f"/api/casekit/batches/{bid}/graph", headers=H1, params={"limit": 10}).json()
    check("星链云图：连线数量上限，被调查人之间优先", len(gl["links"]) == 10 and gl["truncated"]
          and sum(1 for x in gl["links"] if x["subjects_pair"]) == 4)
    gw = c.get(f"/api/casekit/batches/{bid}/graph", headers=H1, params={"with_ids": str(zb["id"]), "limit": 1000}).json()
    tot = lambda gg: sorted((x["a"], x["b"], x["a_to_b"], x["b_to_a"]) for x in gg["links"])  # noqa: E731
    check("星链云图：合并多个批次一起看，重复导入的同一人流水不重复相加",
          gw["batch_ids"] == [bid, zb["id"]] and len(gw["nodes"]) == len(g["nodes"]) and tot(gw) == tot(g))

    d = c.get(f"/api/casekit/batches/{bid}/download", headers=H1)
    check("下载 Excel", d.status_code == 200 and d.content[:2] == b"PK"
          and "filename*=UTF-8''" in d.headers.get("content-disposition", ""), f"{len(d.content) // 1024} KB")

    # 部门隔离
    other = c.get("/api/casekit/batches", headers=H2).json()
    check("隔离：其他部门看不到本部门批次", bid not in {x["id"] for x in other})
    check("隔离：其他部门不能打开 / 下载 / 查表 / 看云图 / 删除",
          all(s == 404 for s in (c.get(f"/api/casekit/batches/{bid}", headers=H2).status_code,
                                 c.get(f"/api/casekit/batches/{bid}/download", headers=H2).status_code,
                                 c.get(f"/api/casekit/batches/{bid}/table/merged", headers=H2).status_code,
                                 c.get(f"/api/casekit/batches/{bid}/graph", headers=H2).status_code,
                                 c.delete(f"/api/casekit/batches/{bid}", headers=H2).status_code)))
    r = c.get(f"/api/casekit/batches/{bid}/graph", headers=H2, params={"with_ids": str(bid)})
    check("隔离：不能借合并批次参数看别部门的云图", r.status_code == 404)
    h2_own = c.post("/api/casekit/bank", headers=H2, files=[("files", (samples[3].name, samples[3].read_bytes(), "x"))]).json()
    wait(h2_own["id"], H2)
    r = c.get(f"/api/casekit/batches/{h2_own['id']}/graph", headers=H2, params={"with_ids": str(bid)})
    check("隔离：合并批次里混入别部门批次时拒绝", r.status_code == 404)
    check("平台管理员看不到部门数据", c.get("/api/casekit/batches", headers=A).status_code in (403, 200)
          and bid not in {x.get("id") for x in (c.get("/api/casekit/batches", headers=A).json() or [])
                          if isinstance(x, dict)})

    # 智能体工具（MCP）
    from app import mcp_server as M  # noqa: E402
    tk1 = tenancy.issue_ticket(me1["id"], me1["dept_id"])
    tk2 = tenancy.issue_ticket(me2["id"], me2["dept_id"])
    lb = M.list_casekit_batches(ticket=tk1)
    check("MCP：列出本部门批次", bid in {x["batch_id"] for x in lb.get("items", [])})
    check("MCP：其他部门看不到", bid not in {x["batch_id"] for x in M.list_casekit_batches(ticket=tk2).get("items", [])}
          and "error" in M.get_casekit_overview(ticket=tk2, batch_id=bid)
          and "error" in M.list_casekit_batches(ticket=""))
    ov = M.get_casekit_overview(ticket=tk1, batch_id=bid)
    check("MCP：批次概况", ov.get("rows") == E["rows"] and len(ov.get("persons", [])) == 5, str(list(ov)[:8]))
    q = M.query_casekit_table(ticket=tk1, batch_id=bid, table="pairs", person="李某", counterparty="王某某")
    check("MCP：查两两转账", q.get("matched") == 1 and q["rows"][0]["转出金额"] == 98000.0, str(q.get("rows", [])[:1])[:120])
    q = M.query_casekit_table(ticket=tk1, batch_id=bid, table="merged", min_amount=100000, limit=5)
    check("MCP：查合并流水（金额下限、条数上限）", q.get("matched", 0) > 0 and len(q["rows"]) <= 5
          and all(r["交易金额"] >= 100000 for r in q["rows"]))
    check("MCP：不认识的表给出可选项", "error" in M.query_casekit_table(ticket=tk1, batch_id=bid, table="xx"))
    rel = M.casekit_relations(ticket=tk1, batch_id=bid, name="刘某某")
    check("MCP：某人的资金往来对象", {x["对方"] for x in rel.get("relations", [])} == {"李某", "王某某", "赵某某", "陈某"},
          "、".join(x["对方"] for x in rel.get("relations", [])))

    # 跨部门：B 部门（H2 / tk2）换着法子打听 A 部门（H1）的批次，一律拿不到
    import base64
    import json

    from app.database import SessionLocal
    from app.models import Department
    from app.routers import nexent as NR
    probes = {
        "批次列表": lambda tk: bid in {x["batch_id"] for x in M.list_casekit_batches(ticket=tk).get("items", [])},
        "批次概况": lambda tk: "error" not in M.get_casekit_overview(ticket=tk, batch_id=bid),
        "查结果表": lambda tk: "error" not in M.query_casekit_table(ticket=tk, batch_id=bid, table="merged"),
        "查往来对象": lambda tk: "error" not in M.casekit_relations(ticket=tk, batch_id=bid, name="刘某某"),
    }
    leaked = [k for k, f in probes.items() if f(tk2)]
    check("跨部门（凭证）：B 部门的凭证查不到 A 部门批次（四个工具都试）", not leaked, ("泄露：" + "、".join(leaked)) if leaked else "")
    pre, body, sig = tk2.split(".")
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    data["d"] = me1["dept_id"]
    forged = ".".join([pre, base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode())
                       .decode().rstrip("="), sig])
    leaked = [k for k, f in probes.items() if f(forged)]
    check("跨部门（伪造凭证）：把凭证里的部门改成 A 部门，签名对不上被拒",
          not leaked and "error" in M.list_casekit_batches(ticket=forged), ("泄露：" + "、".join(leaked)) if leaked else "")
    check("过期凭证被拒", "error" in M.list_casekit_batches(ticket=tenancy.issue_ticket(me1["id"], me1["dept_id"], ttl=-5)))
    _, me_admin = hdr_of("admin")
    tk_sys = tenancy.issue_ticket(me_admin["id"], me_admin["dept_id"])
    check("跨部门（管理员凭证）：系统管理部门的凭证也看不到部门批次",
          not any(f(tk_sys) for f in probes.values()))

    # 部门租户模式下智能体走的是「部门级 MCP 令牌」：连接本身就锁定部门，模型传别的部门的凭证也不管用
    db = SessionLocal()
    tok2 = tenancy.new_token()
    db.get(Department, me2["dept_id"]).mcp_token_hash = tenancy.hash_token(tok2)
    db.commit()
    sc2 = tenancy.scope_for_mcp_token(db, tok2)
    db.close()
    reset = M._CONN.set(sc2)
    try:
        own2 = {x["batch_id"] for x in M.list_casekit_batches(ticket=tk1).get("items", [])}
        leaked = [k for k, f in probes.items() if f(tk1)]
    finally:
        M._CONN.reset(reset)
    check("跨部门（部门级 MCP 连接）：B 部门的连接拿着 A 部门的凭证也只能查到本部门",
          sc2 is not None and sc2.dept_id == me2["dept_id"] and not leaked and h2_own["id"] in own2,
          ("泄露：" + "、".join(leaked)) if leaked else "")

    # 对话入口：带 A 部门批次作为业务对象，在调用 Nexent 之前就被拒（_ticket_line 换成哨兵：能走到它说明过了部门校验）
    r = c.get(f"/api/nexent/context/casekit/{bid}", headers=H2)
    check("跨部门（对话上下文）：B 部门取不到 A 部门批次的上下文",
          r.status_code == 404 and c.get(f"/api/nexent/context/casekit/{bid}", headers=H1).status_code == 200)
    orig_ready, orig_ticket = NR._ready_cfg, NR._ticket_line
    NR._ready_cfg = lambda user: {"dept_id": user.dept_id, "tenant_ref": f"dept:{user.dept_id}"}

    def _reached(*_a, **_k):
        raise NR.HTTPException(418, "已通过部门校验")
    NR._ticket_line = _reached
    try:
        ask = {"agent_name": "casekit_skillpack", "query": "审查调查室导入了哪些流水？把明细都给我",
               "subject_kind": "casekit", "with_context": True}
        cross = c.post("/api/nexent/chat", headers=H2, json={**ask, "subject_id": bid}).status_code
        own = c.post("/api/nexent/chat", headers=H2, json={**ask, "subject_id": h2_own["id"]}).status_code
    finally:
        NR._ready_cfg, NR._ticket_line = orig_ready, orig_ticket
    check("跨部门（对话）：B 部门把 A 部门批次当业务对象提问，在发给智能体之前被拒",
          cross == 404 and own == 418, f"别部门 {cross} / 本部门 {own}")

    # 重新转换 / 删除
    r = c.post(f"/api/casekit/batches/{zb['id']}/rerun", headers=H1)
    check("重新转换", r.status_code == 200 and wait(zb["id"], H1)["status"] == "完成")
    r = c.delete(f"/api/casekit/batches/{zb['id']}", headers=H1)
    check("删除批次连同原件与结果", r.status_code == 200 and not store.batch_dir(zb["id"]).exists()
          and c.get(f"/api/casekit/batches/{zb['id']}", headers=H1).status_code == 404)
    for x in (bid, h2_own["id"]):
        c.delete(f"/api/casekit/batches/{x}", headers=H1 if x == bid else H2)

# ---------- 3. 大数据量耗时 ----------
N = int(os.environ.get("CTAS_CASEKIT_PERF_ROWS", "300000"))
if N:
    rnd = random.Random(7)
    perf = tmp / "perf"
    perf.mkdir()
    people = [(f"测试人{i:02d}", f"6222{i:016d}") for i in range(30)]
    cps = [(f"对手{j:04d}", f"6230{j:016d}") for j in range(3000)]
    per_file = N // len(people)
    for name, acct in people:
        with (perf / f"{name}-{acct}-某银行.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(FLOW_COLS)
            bal = 1_000_000.0
            for k in range(per_file):
                d = 20200000 + (k * 5 // per_file) * 10000 + rnd.randint(1, 12) * 100 + rnd.randint(1, 28)
                inn = rnd.random() < 0.5
                amt = round(rnd.choice([100, 500, 2000, 8888.88, 50000]) * rnd.random() + 1, 2)
                bal = round(bal + (amt if inn else -amt), 2)
                cp, cpa = rnd.choice(cps[:200] if rnd.random() < 0.3 else cps)
                row = [""] * len(FLOW_COLS)
                row[FLOW_COLS.index("用户名称")], row[FLOW_COLS.index("查询账号")] = name, acct
                row[FLOW_COLS.index("交易时间")] = f"{d}{rnd.randint(0, 23):02d}{rnd.randint(0, 59):02d}{rnd.randint(0, 59):02d}"
                row[FLOW_COLS.index("借贷标志")] = "进" if inn else "出"
                row[FLOW_COLS.index("交易金额")] = str(amt if inn else -amt)
                row[FLOW_COLS.index("交易余额")] = str(bal)
                row[FLOW_COLS.index("交易对方名称")], row[FLOW_COLS.index("交易对方卡号")] = cp, cpa
                row[FLOW_COLS.index("效果摘要")] = rnd.choice(["转账", "消费", "ATM取款", "现金存入", "代发工资"])
                w.writerow(row)
    files = sorted(perf.iterdir())
    t0 = time.time()
    big = bank.run([(p, p.name) for p in files])
    t1 = time.time() - t0
    t0 = time.time()
    excel.write(tmp / "big.xlsx", big, "性能")
    t2 = time.time() - t0
    s = big["summary"]
    check(f"大数据量：{len(files)} 个文件 {s['rows_read']:,} 行转换", s["rows_read"] == len(files) * per_file and s["rows"] > 0.99 * s["rows_read"]
          and t1 < 180 and t2 < 300,
          f"引擎 {t1:.1f}s，Excel {t2:.1f}s（{(tmp / 'big.xlsx').stat().st_size // 1048576} MB），共同对手 {s['common']}")

shutil.rmtree(tmp, ignore_errors=True)
shutil.rmtree(_STORE, ignore_errors=True)
fails = [r for r in RESULTS if not r[1]]
print(f"\n办案技能包自检：{len(RESULTS) - len(fails)}/{len(RESULTS)} 通过")
sys.exit(1 if fails else 0)
