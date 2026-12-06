"""办案技能包 · 银行流水（复刻【央地银行格式一键转换工具】.xlsm 的「清洗&分析」）。

输入：多个银行流水文件（一个文件一个账户或一批账户），支持
- 央地格式：工作簿含「流水信息」（及「客户基本信息」「账号信息」），列名与原工具一致（用户名称 / 查询账号 /
  查询卡号 / 交易时间 / 借贷标志 / 交易金额 / 交易余额 / 交易类型 / 交易对方名称 …）；
- 粤数站格式：「粤数站流水信息模板」「粤数站账户信息模板」两种表头；
- 其他银行导出：沿用资金流水分析的表头识别与字段映射（本方户名 / 账号 / 银行取自文件名「户名-账号-银行」），
  结果标注「通用识别」，须人工复核。

输出（sheet 顺序与原工具一致）：客户基本信息、账号信息、合并、存取现、两两转账、各账户简况、共同对手清单、
共同对手总表、相同收支分析、相同收支（不含整百）；另加「资金曲线（按月）」与「说明」。

口径与原宏一致；以下几处是宏里的统计漏洞，按业务本意修正（「说明」sheet 逐条列出）：
- 共同对手总表：宏漏掉了排在第一的（涉及金额最大的）共同对手，这里全部列出；
- 存取现汇总：宏漏数了每人第一笔存取现，这里全部计入；
- 相同收支：宏漏判了排在第一的组合，并多数了「不含整百」的次数，这里按实际次数；
- 对方账号：宏想在对方账号为空时取对方卡号但没生效，这里逐行回落到对方卡号；
- 各账户简况的余额核对：宏拿上一行（可能是别的账户）比对，这里只和同一账户的上一笔比对；
- 银行：宏一律写「央地」，这里有「本方银行」列时取实际银行名称。
"""
from __future__ import annotations

import io
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

TEMPLATE = ["银行", "本方户名", "本方账号", "本方卡号", "交易日期", "交易时间", "方向", "交易金额", "余额", "币种",
            "交易行", "交易摘要", "对方户名", "对方账号", "现金注释", "备注1", "本方归属地", "本方开户行",
            "对方归属地", "对方开户行"]
MERGED_COLS = TEMPLATE + ["年份"]
IN, OUT = "转入", "转出"
MANUAL_BALANCE = "请手动查询账户余额"

# 央地「流水信息」列名（与宏里 Application.Match 的列名一致）
YD = {
    "本方银行": "本方银行", "用户名称": "本方户名", "查询账号": "本方账号", "查询卡号": "本方卡号",
    "交易金额": "交易金额", "交易余额": "余额", "币种": "币种", "交易网点名称": "交易行", "交易类型": "交易摘要",
    "交易对方名称": "对方户名", "现金标志": "现金注释", "备注": "备注1", "本方归属地": "本方归属地",
    "开户网点": "本方开户行", "对方归属地": "对方归属地", "交易对方账号开户行": "对方开户行",
}
YD_KEYS = ("用户名称", "查询账号", "交易时间", "借贷标志", "交易金额", "交易对方名称")
# 粤数站流水信息模板 / 账户信息模板
YSZ_FLOW_KEYS = ("客户名称", "本方账号", "交易日期", "借贷标识", "交易金额", "摘要中文")
YSZ_ACCT_KEYS = ("账户户名", "账号", "身份证件号码", "客户号归属机构网点名称")

_KW = json.loads((Path(__file__).with_name("cash_keywords.json")).read_text(encoding="utf-8"))
CASH_WORDS = frozenset(_KW["cash"])        # 「存取现字段」：摘要命中即算存取现
HALF_CASH_WORDS = frozenset(_KW["half"])   # 「半存取现字段」：摘要命中且对方账号为空才算

MAX_ROWS = 1_000_000                       # 与原工具一致：超过 100 万条请分批


class KitError(Exception):
    """可直接展示给用户的错误。"""


# ----------------------------- 基础解析 -----------------------------

def _s(v) -> str:
    if v is None:
        return ""
    s = str(v).replace("\t", "").replace("\r", "").replace("\n", "").strip()
    return "" if s in ("nan", "NaN", "None", "NaT") else s


def _h(v) -> str:
    """表头比对：去掉空白与换行（粤数站模板的表头带换行）。"""
    return re.sub(r"\s+", "", str(v or ""))


_DT = re.compile(r"^(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?"
                 r"(?:[\sT]*(\d{1,2})\s*[:：时]\s*(\d{1,2})(?:\s*[:：分]\s*(\d{1,2}))?)?")
_TM = re.compile(r"^(\d{1,2})\s*[:：时]\s*(\d{1,2})(?:\s*[:：分]\s*(\d{1,2}))?")


def _ok_date(y: int, m: int, d: int) -> int | None:
    if 1900 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31:
        return y * 10000 + m * 100 + d
    return None


def _fmt_time(h: int, mi: int, sec: int) -> str:
    if 0 <= h <= 23 and 0 <= mi <= 59 and 0 <= sec <= 59:
        return f"{h:02d}:{mi:02d}:{sec:02d}"
    return ""


def parse_time(s: str) -> str:
    s = _s(s)
    if not s:
        return ""
    m = _TM.match(s)
    if m:
        return _fmt_time(int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    if re.fullmatch(r"0?\.\d+", s):                      # Excel 时间小数
        sec = round(float(s) * 86400)
        return _fmt_time(sec // 3600, sec % 3600 // 60, sec % 60)
    d = re.sub(r"\D", "", s)
    if len(d) in (5, 6):
        d = d.zfill(6)
        return _fmt_time(int(d[:2]), int(d[2:4]), int(d[4:6]))
    if len(d) in (3, 4):
        d = d.zfill(4)
        return _fmt_time(int(d[:2]), int(d[2:4]), 0)
    return ""


def parse_dt(s: str) -> tuple[int | None, str]:
    """→ (交易日期 yyyymmdd 整数, 交易时间 HH:MM:SS)。兼容 20160101034831 / 2016-01-01 03:48:31 / Excel 序列号。"""
    s = _s(s)
    if not s:
        return None, ""
    m = _DT.match(s)
    if m:
        date = _ok_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        t = _fmt_time(int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)) if m.group(4) else ""
        return date, t
    if re.fullmatch(r"\d{5}(\.\d+)?", s) and 20000 <= float(s) < 80000:      # Excel 日期序列号
        dt = datetime(1899, 12, 30) + timedelta(days=float(s))
        t = dt.strftime("%H:%M:%S") if "." in s else ""
        return int(dt.strftime("%Y%m%d")), t
    d = re.sub(r"\D", "", s)
    if len(d) >= 8 and d[:2] in ("19", "20"):
        date = _ok_date(int(d[:4]), int(d[4:6]), int(d[6:8]))
        rest = d[8:14]
        t = ""
        if len(rest) == 6:
            t = _fmt_time(int(rest[:2]), int(rest[2:4]), int(rest[4:]))
        elif len(rest) == 4:
            t = _fmt_time(int(rest[:2]), int(rest[2:]), 0)
        return date, t
    return None, ""


def parse_amount(s) -> float | None:
    s = _s(s).replace(",", "").replace("，", "").replace("¥", "").replace("￥", "").replace("元", "").replace(" ", "")
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def direction(flag: str, raw_amount: float | None = None) -> str:
    f = _s(flag)
    in_hit = any(w in f for w in ("进", "入", "贷", "收"))
    out_hit = any(w in f for w in ("出", "借", "支", "付"))
    if in_hit and not out_hit:
        return IN
    if out_hit and not in_hit:
        return OUT
    if not f and raw_amount is not None and raw_amount != 0:
        return OUT if raw_amount < 0 else ""
    return ""


# ----------------------------- 读取 -----------------------------

def read_tables(path: Path) -> dict[str, pd.DataFrame]:
    """读取一个文件的全部工作表（不设表头，全部按文本）。"""
    name = path.name.lower()
    try:
        if name.endswith(".csv"):
            data = path.read_bytes()
            for enc in ("utf-8-sig", "gb18030"):
                try:
                    df = pd.read_csv(io.BytesIO(data), header=None, dtype=str, encoding=enc,
                                     keep_default_na=False, on_bad_lines="skip")
                    return {path.stem: df}
                except UnicodeDecodeError:
                    continue
            raise KitError("CSV 编码无法识别（已尝试 UTF-8 / GB18030）")
        if name.endswith(".xls"):
            try:
                import xlrd  # noqa: F401
            except ImportError:
                raise KitError("服务器未安装 .xls 读取组件，请用 Excel / WPS 另存为 .xlsx 后再导入")
            return pd.read_excel(path, sheet_name=None, header=None, dtype=str, keep_default_na=False,
                                 engine="xlrd")
        if name.endswith((".xlsx", ".xlsm")):
            return pd.read_excel(path, sheet_name=None, header=None, dtype=str, keep_default_na=False,
                                 engine="openpyxl")
    except KitError:
        raise
    except Exception as e:
        raise KitError(f"文件无法读取（{type(e).__name__}）：{str(e)[:120]}")
    raise KitError("不支持的文件类型（支持 .xlsx / .xls / .csv）")


def _find_header(df: pd.DataFrame, keys: tuple[str, ...], need: int) -> int | None:
    for i in range(min(10, len(df))):
        cells = {_h(v) for v in df.iloc[i].tolist()}
        if sum(1 for k in keys if k in cells) >= need:
            return i
    return None


def _frame(df: pd.DataFrame, hdr: int) -> pd.DataFrame:
    """以第 hdr 行为表头取出数据区（重名列加序号）。"""
    cols, seen = [], Counter()
    for v in df.iloc[hdr].tolist():
        c = _h(v) or "列"
        seen[c] += 1
        cols.append(c if seen[c] == 1 else f"{c}_{seen[c]}")
    body = df.iloc[hdr + 1:].copy()
    body.columns = cols
    body = body.map(_s) if hasattr(body, "map") else body.applymap(_s)
    return body[(body != "").any(axis=1)]


def _col(df: pd.DataFrame, name: str) -> pd.Series:
    return df[name] if name in df.columns else pd.Series([""] * len(df), index=df.index, dtype=object)


def _yd_flow(body: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=body.index)
    bank = _col(body, "本方银行")
    out["银行"] = bank.where(bank != "", "央地")
    for src, dst in YD.items():
        if dst in ("交易金额",) or src == "本方银行":
            continue
        out[dst] = _col(body, src)
    dts = _col(body, "交易时间").map(parse_dt)
    out["交易日期"] = dts.map(lambda x: x[0])
    out["交易时间"] = dts.map(lambda x: x[1])
    raw_amt = _col(body, "交易金额").map(parse_amount)
    out["方向"] = [direction(f, a) for f, a in zip(_col(body, "借贷标志"), raw_amt)]
    out["交易金额"] = raw_amt.map(lambda v: None if v is None else round(abs(v), 2))
    out["余额"] = _col(body, "交易余额").map(parse_amount)
    acct, card = _col(body, "交易对方账号"), _col(body, "交易对方卡号")
    out["对方账号"] = acct.where(acct != "", card)
    return out


def _ysz_flow(body: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=body.index)
    out["银行"] = "粤数站"
    out["本方户名"] = _col(body, "客户名称")
    out["本方账号"] = _col(body, "本方账号")
    out["本方卡号"] = _col(body, "本方交易介质")
    dates = _col(body, "交易日期").map(parse_dt)
    times = _col(body, "交易时间").map(parse_time)
    out["交易日期"] = dates.map(lambda x: x[0])
    out["交易时间"] = [t or d[1] for t, d in zip(times, dates)]
    raw_amt = _col(body, "交易金额").map(parse_amount)
    out["方向"] = [direction(f, a) for f, a in zip(_col(body, "借贷标识"), raw_amt)]
    out["交易金额"] = raw_amt.map(lambda v: None if v is None else round(abs(v), 2))
    out["余额"] = _col(body, "当前金额").map(parse_amount)
    out["币种"] = _col(body, "交易货币")
    out["交易行"] = _col(body, "交易行")
    out["交易摘要"] = _col(body, "摘要中文")
    out["对方户名"] = _col(body, "对手账号名称")
    out["对方账号"] = _col(body, "对方账号")
    out["现金注释"] = ""
    out["备注1"] = [";".join(x for x in (a, b) if x) for a, b in zip(_col(body, "备注"), _col(body, "附言"))]
    out["本方归属地"] = _col(body, "交易地点")
    out["本方开户行"] = ""
    out["对方归属地"] = ""
    out["对方开户行"] = _col(body, "对手账号行所号")
    return out


def _owner_from_filename(stem: str) -> tuple[str, str, str]:
    """「户名-账号或卡号-银行」→ (户名, 账号, 银行)。"""
    parts = [p.strip() for p in re.split(r"[-_－—]+", stem) if p.strip()]
    name = parts[0] if parts else ""
    acct = next((p for p in parts[1:] if re.fullmatch(r"[\dXx*]{6,}", p)), "")
    bank = next((p for p in parts[1:] if p != acct and not p.isdigit()), "")
    return name, acct, bank


def _generic_flow(raw: pd.DataFrame, stem: str) -> tuple[pd.DataFrame | None, str]:
    """沿用资金流水分析的表头识别与映射；识别不到日期或金额则放弃。"""
    from app.routers import bank as single
    hdr, header_cells, template = single._detect_header(raw)
    mapping, pending = single._suggest_mapping(header_cells)
    if "date" not in mapping or not ("amount" in mapping or ("in_amt" in mapping and "out_amt" in mapping)):
        return None, ""
    rows, _qc = single._normalize(raw, hdr, mapping, single.DEFAULT_THRESHOLD)
    if not rows:
        return None, ""
    name, acct, bank = _owner_from_filename(stem)
    recs = []
    for r in rows:
        date, _ = parse_dt(r["date"])
        recs.append({
            "银行": bank or template or "其他", "本方户名": name, "本方账号": acct, "本方卡号": "",
            "交易日期": date, "交易时间": parse_time(r.get("time", "")), "方向": OUT if r["out"] > 0 else IN,
            "交易金额": round(float(r["amount"]), 2), "余额": parse_amount(r.get("balance", "")), "币种": "",
            "交易行": "", "交易摘要": r.get("summary", ""), "对方户名": r.get("counterparty", ""),
            "对方账号": r.get("account", ""), "现金注释": "", "备注1": "", "本方归属地": "", "本方开户行": "",
            "对方归属地": "", "对方开户行": "",
        })
    note = f"通用识别（{template or '未匹配到银行模板'}），本方户名 / 账号取自文件名，请复核"
    return pd.DataFrame(recs), note


def load_file(path: Path, display_name: str) -> dict:
    """读取一个文件：返回 {flows, customers, accounts, ysz_accounts, report}。"""
    rep = {"name": display_name, "size": path.stat().st_size, "format": "", "sheets": [], "rows": 0,
           "kept": 0, "dropped": {}, "persons": [], "note": ""}
    out = {"flows": [], "customers": [], "accounts": [], "ysz_accounts": [], "report": rep}
    try:
        tables = read_tables(path)
    except KitError as e:
        rep["format"], rep["note"] = "无法读取", str(e)
        return out
    formats = []
    for sname, df in tables.items():
        if df is None or df.empty:
            continue
        hdr = _find_header(df, YD_KEYS, 4)
        if hdr is not None:
            out["flows"].append(_yd_flow(_frame(df, hdr)))
            formats.append("央地")
            rep["sheets"].append(f"{sname}（央地流水）")
            continue
        hdr = _find_header(df, YSZ_FLOW_KEYS, 4)
        if hdr is not None:
            out["flows"].append(_ysz_flow(_frame(df, hdr)))
            formats.append("粤数站")
            rep["sheets"].append(f"{sname}（粤数站流水）")
            continue
        hdr = _find_header(df, YSZ_ACCT_KEYS, 3)
        if hdr is not None:
            out["ysz_accounts"].append(_frame(df, hdr))
            rep["sheets"].append(f"{sname}（粤数站账户信息）")
            continue
        sn = _h(sname)
        if "客户基本信息" in sn or "账号信息" in sn:
            hdr = next((i for i in range(min(5, len(df))) if any(_s(v) for v in df.iloc[i].tolist())), None)
            if hdr is not None:
                out["customers" if "客户基本信息" in sn else "accounts"].append(_frame(df, hdr))
                rep["sheets"].append(sname)
            continue
    if not out["flows"]:
        # 没有央地 / 粤数站流水：按普通银行导出识别第一张能认出的表
        for sname, df in tables.items():
            if df is None or len(df) < 2:
                continue
            flow, note = _generic_flow(df, path.stem if display_name == path.name else Path(display_name).stem)
            if flow is not None:
                out["flows"].append(flow)
                formats.append("通用识别")
                rep["sheets"].append(f"{sname}（通用识别）")
                rep["note"] = note
                break
    rep["format"] = "、".join(dict.fromkeys(formats)) or ("仅账户信息" if rep["sheets"] else "无法识别")
    if not formats and not rep["sheets"]:
        rep["note"] = "没有找到流水信息表（央地格式需含「流水信息」表，表头含 用户名称 / 查询账号 / 交易时间 / 借贷标志 / 交易金额）"
    dropped = Counter()
    kept_frames = []
    for f in out["flows"]:
        rep["rows"] += len(f)
        bad_date = f["交易日期"].isna()
        bad_amt = f["交易金额"].isna() & ~bad_date
        dropped["无有效交易日期"] += int(bad_date.sum())
        dropped["金额无法识别"] += int(bad_amt.sum())
        kept_frames.append(f[~bad_date & ~f["交易金额"].isna()])
    out["flows"] = kept_frames
    rep["kept"] = sum(len(f) for f in kept_frames)
    rep["dropped"] = {k: v for k, v in dropped.items() if v}
    rep["persons"] = sorted({p for f in kept_frames for p in f["本方户名"].unique() if p}, key=name_key)[:20]
    return out


# ----------------------------- 清洗 -----------------------------

def name_key(s: str) -> bytes:
    """户名排序：GB2312 一级汉字按拼音排列，按 GBK 编码排序与 Excel / WPS 的中文排序基本一致。"""
    return str(s or "").encode("gbk", errors="replace")


def merge(flows: list[pd.DataFrame]) -> tuple[pd.DataFrame, int]:
    """合并 → 按交易日期、时间排序 → 去重（户名 / 日期 / 时间 / 方向 / 金额 / 余额 / 对方户名）→ 补对方户名。"""
    if not flows:
        return pd.DataFrame(columns=MERGED_COLS), 0
    df = pd.concat(flows, ignore_index=True)
    for c in TEMPLATE:
        if c not in df.columns:
            df[c] = ""
    df = df[TEMPLATE].copy()
    for c in TEMPLATE:
        if c not in ("交易日期", "交易金额", "余额"):
            df[c] = df[c].fillna("").astype(str)
    df["交易日期"] = df["交易日期"].astype("int64")
    df["交易金额"] = df["交易金额"].astype(float)
    df["余额"] = pd.to_numeric(df["余额"], errors="coerce")
    if len(df) > MAX_ROWS:
        raise KitError(f"数据超过 {MAX_ROWS // 10000} 万条，请分批处理")
    df = df.sort_values(["交易日期", "交易时间"], kind="mergesort").reset_index(drop=True)
    key = df[["本方户名", "交易日期", "交易时间", "方向", "交易金额", "余额", "对方户名"]].copy()
    key["余额"] = key["余额"].fillna(-1e18)
    dup = key.duplicated(keep="first")
    n_dup = int(dup.sum())
    df = df[~dup].reset_index(drop=True)
    # 补充对方户名：本方账号 / 卡号 → 本方户名，对方账号 → 对方户名（先出现的为准）
    book: dict[str, str] = {}
    for a, c, n, oa, on in zip(df["本方账号"], df["本方卡号"], df["本方户名"], df["对方账号"], df["对方户名"]):
        if a and n and a not in book:
            book[a] = n
        if c and n and c not in book:
            book[c] = n
        if oa and on and oa not in book:
            book[oa] = on
    blank = (df["对方户名"] == "") & (df["对方账号"] != "")
    df.loc[blank, "对方户名"] = df.loc[blank, "对方账号"].map(lambda x: book.get(x, ""))
    df["年份"] = df["交易日期"] // 10000
    return df, n_dup


def merge_info(frames: list[pd.DataFrame]) -> pd.DataFrame:
    """客户基本信息 / 账号信息：多文件按列名并表（列顺序以先出现的为准）。"""
    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame()
    cols: list[str] = []
    for f in frames:
        cols += [c for c in f.columns if c not in cols]
    return pd.concat([f.reindex(columns=cols) for f in frames], ignore_index=True).fillna("")


# ----------------------------- 分析 -----------------------------

def cash(df: pd.DataFrame) -> pd.DataFrame:
    s = df["交易摘要"]
    hit = (s != "") & (s.isin(CASH_WORDS) | (s.isin(HALF_CASH_WORDS) & (df["对方账号"] == "")))
    return df[hit].reset_index(drop=True)


def cash_summary(cash_df: pd.DataFrame, merged: pd.DataFrame) -> pd.DataFrame:
    """每人：存现 / 取现笔数与金额（含 1 万以上），以及全部流水的总笔数与总金额。"""
    if cash_df.empty:
        return pd.DataFrame(columns=["本方户名", "存现笔数", "存现金额", "1万以上存现笔数", "1万以上存现金额",
                                     "取现笔数", "取现金额", "1万以上取现笔数", "1万以上取现金额",
                                     "总交易笔数", "总交易流水金额"])
    names = list(dict.fromkeys(cash_df["本方户名"]))
    g = cash_df.assign(big=cash_df["交易金额"] >= 10000)
    rows = []
    tot = merged.groupby("本方户名")["交易金额"].agg(["count", "sum"])
    for n in names:
        x = g[g["本方户名"] == n]
        i, o = x[x["方向"] == IN], x[x["方向"] == OUT]
        rows.append({
            "本方户名": n,
            "存现笔数": len(i), "存现金额": round(i["交易金额"].sum(), 2),
            "1万以上存现笔数": int(i["big"].sum()), "1万以上存现金额": round(i.loc[i["big"], "交易金额"].sum(), 2),
            "取现笔数": len(o), "取现金额": round(o["交易金额"].sum(), 2),
            "1万以上取现笔数": int(o["big"].sum()), "1万以上取现金额": round(o.loc[o["big"], "交易金额"].sum(), 2),
            "总交易笔数": int(tot.loc[n, "count"]) if n in tot.index else 0,
            "总交易流水金额": round(float(tot.loc[n, "sum"]), 2) if n in tot.index else 0.0,
        })
    return pd.DataFrame(rows)


def cash_by_year(cash_df: pd.DataFrame, merged: pd.DataFrame) -> pd.DataFrame:
    """每人每年的存现 / 取现与总流水（原工具在存取现表下方用下拉框逐人查看，这里一次列全）。"""
    cols = ["本方户名", "年份", "存现笔数", "存现金额", "1万以上存现笔数", "1万以上存现金额",
            "取现笔数", "取现金额", "1万以上取现笔数", "1万以上取现金额", "总交易笔数", "总交易流水金额"]
    if cash_df.empty:
        return pd.DataFrame(columns=cols)
    c = cash_df.assign(big=cash_df["交易金额"] >= 10000)
    t = merged.groupby(["本方户名", "年份"])["交易金额"].agg(["count", "sum"])
    rows = []
    for n in sorted(dict.fromkeys(c["本方户名"]), key=name_key):
        x = c[c["本方户名"] == n]
        start = int(x["年份"].min())
        for y in range(start, datetime.now().year + 1):
            xy = x[x["年份"] == y]
            i, o = xy[xy["方向"] == IN], xy[xy["方向"] == OUT]
            rows.append({
                "本方户名": n, "年份": y,
                "存现笔数": len(i), "存现金额": round(i["交易金额"].sum(), 2),
                "1万以上存现笔数": int(i["big"].sum()), "1万以上存现金额": round(i.loc[i["big"], "交易金额"].sum(), 2),
                "取现笔数": len(o), "取现金额": round(o["交易金额"].sum(), 2),
                "1万以上取现笔数": int(o["big"].sum()), "1万以上取现金额": round(o.loc[o["big"], "交易金额"].sum(), 2),
                "总交易笔数": int(t.loc[(n, y), "count"]) if (n, y) in t.index else 0,
                "总交易流水金额": round(float(t.loc[(n, y), "sum"]), 2) if (n, y) in t.index else 0.0,
            })
    return pd.DataFrame(rows, columns=cols)


PAIR_COLS = ["本方户名", "对方户名", "转入笔数", "转入金额", "转出笔数", "转出金额", "净转入金额",
             "最早交易日期", "最晚交易日期"]


def pairs(df: pd.DataFrame) -> pd.DataFrame:
    """两两转账：每个「本方户名-对方户名」的转入 / 转出笔数与金额、净转入、最早 / 最晚交易日期，按净转入从大到小。"""
    x = df[(df["本方户名"] != "") & (df["对方户名"] != "") & df["方向"].isin([IN, OUT])]
    if x.empty:
        return pd.DataFrame(columns=PAIR_COLS)
    x = x.assign(_in=(x["方向"] == IN).astype(int), _out=(x["方向"] == OUT).astype(int))
    x = x.assign(_ia=x["交易金额"] * x["_in"], _oa=x["交易金额"] * x["_out"])
    g = x.groupby(["本方户名", "对方户名"], sort=False).agg(
        转入笔数=("_in", "sum"), 转入金额=("_ia", "sum"), 转出笔数=("_out", "sum"), 转出金额=("_oa", "sum"),
        最早交易日期=("交易日期", "min"), 最晚交易日期=("交易日期", "max")).reset_index()
    g["转入金额"] = g["转入金额"].round(2)
    g["转出金额"] = g["转出金额"].round(2)
    g["净转入金额"] = (g["转入金额"] - g["转出金额"]).round(2)
    g = g[PAIR_COLS].sort_values("净转入金额", ascending=False, kind="mergesort").reset_index(drop=True)
    for c in ("转入笔数", "转出笔数", "最早交易日期", "最晚交易日期"):
        g[c] = g[c].astype("int64")
    return g


def accounts(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """各账户简况（按本方账号）与每人余额合计（不含需手动查询的部分）。"""
    cols = ["本方户名", "本方账号", "本方卡号", "所属银行", "余额", "总交易笔数", "总交易金额",
            "第一笔交易日期", "最后一笔交易日期"]
    if df.empty:
        return pd.DataFrame(columns=cols), pd.DataFrame(columns=["本方户名", "余额（不含手动部分）"])
    key = df["本方账号"].where(df["本方账号"] != "", df["本方卡号"])
    rows = []
    for _, x in df.assign(_k=key).groupby("_k", sort=False):
        last = x.iloc[-1]
        bal = last["余额"]
        if len(x) >= 2:
            prev = x.iloc[-2]
            if prev["交易日期"] == last["交易日期"] and prev["交易时间"] == last["交易时间"]:
                sign = 1 if last["方向"] == IN else (-1 if last["方向"] == OUT else 0)
                ok = (sign != 0 and pd.notna(prev["余额"]) and pd.notna(bal)
                      and abs(prev["余额"] + sign * last["交易金额"] - bal) < 0.005)
                if not ok:
                    bal = MANUAL_BALANCE
        rows.append({
            "本方户名": last["本方户名"], "本方账号": last["本方账号"], "本方卡号": last["本方卡号"],
            "所属银行": last["银行"], "余额": ("" if isinstance(bal, float) and pd.isna(bal) else bal),
            "总交易笔数": len(x), "总交易金额": round(float(x["交易金额"].sum()), 2),
            "第一笔交易日期": int(x["交易日期"].iloc[0]), "最后一笔交易日期": int(last["交易日期"]),
        })

    def k(r):
        b = r["余额"]
        num = isinstance(b, (int, float))
        return (name_key(r["本方户名"]), 0 if num else 1, -(b if num else 0))

    rows.sort(key=k)
    acc = pd.DataFrame(rows, columns=cols)
    per = {}
    for r in rows:
        b = r["余额"] if isinstance(r["余额"], (int, float)) else 0.0
        per[r["本方户名"]] = round(per.get(r["本方户名"], 0.0) + b, 2)
    person = pd.DataFrame([{"本方户名": n, "余额（不含手动部分）": v} for n, v in per.items()])
    person = person.sort_values("余额（不含手动部分）", kind="mergesort").reset_index(drop=True)
    return acc, person


COMMON_COLS = ["本方户名", "对方户名", "转入笔数", "转入金额", "转出笔数", "转出金额", "净转入金额"]


def common(pair_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """共同对手：与 2 个及以上本方户名有往来的对方户名。

    清单按「对手交易总额」（各本方净转入绝对值之和）从大到小分组排列；总表每个对手一行：
    本方户名集合（每人净额，万元）、交易笔数、涉及金额。"""
    if pair_df.empty:
        return (pd.DataFrame(columns=COMMON_COLS + ["本方人数", "对手交易总额", "组"]),
                pd.DataFrame(columns=["本方户名集合", "对方户名", "交易笔数", "涉及金额"]))
    p = pair_df.copy()
    p["_abs"] = p["净转入金额"].abs()
    stat = p.groupby("对方户名").agg(本方人数=("本方户名", "count"), 对手交易总额=("_abs", "sum"))
    p = p.join(stat, on="对方户名")
    p = p[p["本方人数"] >= 2].copy()
    p["对手交易总额"] = p["对手交易总额"].round(2)
    p = p.sort_values(["对手交易总额", "对方户名", "最早交易日期"], ascending=[False, True, False],
                      kind="mergesort").reset_index(drop=True)
    p["组"] = (p["对方户名"] != p["对方户名"].shift()).cumsum()
    lst = p[COMMON_COLS + ["本方人数", "对手交易总额", "组"]].copy()
    summ = []
    for _, x in p.groupby("组", sort=True):
        names = ";".join(f"{a}{_wan(v)}万" for a, v in zip(x["本方户名"], x["_abs"]))
        summ.append({"本方户名集合": names, "对方户名": x["对方户名"].iloc[0],
                     "交易笔数": int((x["转入笔数"] + x["转出笔数"]).sum()),
                     "涉及金额": round(float(x["_abs"].sum()), 2)})
    return lst, pd.DataFrame(summ, columns=["本方户名集合", "对方户名", "交易笔数", "涉及金额"])


def _wan(v: float) -> int:
    return int(round(v / 10000))     # 与 VBA Round 一致：银行家舍入


SAME_COLS = ["本方户名", "方向", "交易金额", "交易次数", "交易摘要", "对方户名", "备注1"]


def same_amount(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """相同收支：同一人同一方向同一金额（> 100 元）出现 3 次及以上；另出一张去掉整百金额的。"""
    x = df[df["交易金额"] > 100]
    if x.empty:
        return pd.DataFrame(columns=SAME_COLS), pd.DataFrame(columns=SAME_COLS)

    def uniq(s: pd.Series) -> str:
        return ";".join(dict.fromkeys(v for v in s if v))

    g = x.groupby(["本方户名", "方向", "交易金额"], sort=False).agg(
        交易次数=("交易日期", "size"), 交易摘要=("交易摘要", uniq), 对方户名=("对方户名", uniq),
        备注1=("备注1", uniq)).reset_index()
    g = g[g["交易次数"] >= 3][SAME_COLS]
    g = g.assign(_k=g["本方户名"].map(name_key)).sort_values(
        ["_k", "交易金额"], ascending=[True, False], kind="mergesort").drop(columns="_k").reset_index(drop=True)
    odd = g[(g["交易金额"] * 100).round().astype("int64") % 10000 != 0].reset_index(drop=True)
    return g, odd


def monthly(df: pd.DataFrame) -> pd.DataFrame:
    """资金曲线（按月）：每人每月转入 / 转出笔数与金额、净流入。"""
    cols = ["本方户名", "月份", "转入笔数", "转入金额", "转出笔数", "转出金额", "净流入"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    x = df.assign(月份=(df["交易日期"] // 100).map(lambda v: f"{v // 100:04d}-{v % 100:02d}"),
                  _in=(df["方向"] == IN), _out=(df["方向"] == OUT))
    x = x.assign(_ia=x["交易金额"].where(x["_in"], 0.0), _oa=x["交易金额"].where(x["_out"], 0.0))
    g = x.groupby(["本方户名", "月份"]).agg(转入笔数=("_in", "sum"), 转入金额=("_ia", "sum"),
                                         转出笔数=("_out", "sum"), 转出金额=("_oa", "sum")).reset_index()
    g["转入金额"] = g["转入金额"].round(2)
    g["转出金额"] = g["转出金额"].round(2)
    g["净流入"] = (g["转入金额"] - g["转出金额"]).round(2)
    g["转入笔数"] = g["转入笔数"].astype("int64")
    g["转出笔数"] = g["转出笔数"].astype("int64")
    g = g.assign(_k=g["本方户名"].map(name_key)).sort_values(["_k", "月份"], kind="mergesort")
    return g.drop(columns="_k").reset_index(drop=True)[cols]


# ----------------------------- 总流程 -----------------------------

SHEETS = [   # key, sheet 名（与原工具一致的在前）
    ("customers", "客户基本信息"), ("accounts_info", "账号信息"), ("merged", "合并"), ("cash", "存取现"),
    ("pairs", "两两转账"), ("accounts", "各账户简况"), ("common_list", "共同对手清单"),
    ("common_summary", "共同对手总表"), ("same", "相同收支分析"), ("same_odd", "相同收支（不含整百）"),
    ("monthly", "资金曲线（按月）"),
]
EXTRA_TABLES = [("ysz_accounts", "粤数站账户信息"), ("cash_summary", "存取现汇总"), ("cash_year", "存取现分年度"),
                ("person_balance", "每人余额合计")]
TABLE_LABEL = dict(SHEETS + EXTRA_TABLES)

DIFF_NOTES = [
    "共同对手总表：原工具漏掉排在第一（涉及金额最大）的共同对手，本平台全部列出。",
    "存取现汇总：原工具漏数每人第一笔存取现，本平台全部计入。",
    "相同收支：原工具漏判排在第一的组合、多数「不含整百」的次数，本平台按实际次数。",
    "对方账号：对方账号为空时取对方卡号（原工具意图如此但未生效）。",
    "各账户简况：余额核对只与同一账户的上一笔比对（原工具与上一行比对，可能是别的账户）。",
    "银行：流水有「本方银行」列时取实际银行名称（原工具一律写「央地」）。",
    "交易时间写为 时:分:秒（原工具写成数字，会丢掉开头的 0）。",
    "存取现分年度：原工具在存取现表下方用下拉框逐人查看，本平台另出「存取现分年度」一次列全；Excel 里的下拉框照旧保留。",
    "新增「资金曲线（按月）」：每人每月转入、转出与净流入，用于看资金曲线。",
]


def run(files: list[tuple[Path, str]], progress: Callable[[str, int], None] | None = None) -> dict:
    """files: [(磁盘路径, 显示名)]。返回 {tables: {key: DataFrame}, reports: [...], summary: {...}}。"""
    def step(stage: str, pct: int):
        if progress:
            progress(stage, pct)

    flows, customers, accts, ysz, reports = [], [], [], [], []
    for i, (path, name) in enumerate(files):
        step(f"读取文件 {i + 1}/{len(files)}：{name}", 5 + int(55 * i / max(1, len(files))))
        r = load_file(path, name)
        flows += r["flows"]
        customers += r["customers"]
        accts += r["accounts"]
        ysz += r["ysz_accounts"]
        reports.append(r["report"])
    if not any(len(f) for f in flows):
        raise KitError("没有读到有效的流水数据：请检查文件格式（央地格式需含「流水信息」表）")
    step("合并、排序、去重", 62)
    merged, n_dup = merge(flows)
    step("存取现分析", 68)
    cash_df = cash(merged)
    step("两两转账", 74)
    pair_df = pairs(merged)
    step("各账户简况", 80)
    acc_df, person_bal = accounts(merged)
    step("共同对手", 85)
    common_list, common_summary = common(pair_df)
    step("相同收支", 90)
    same_df, same_odd = same_amount(merged)
    tables = {
        "customers": merge_info(customers), "accounts_info": merge_info(accts),
        "ysz_accounts": merge_info(ysz), "merged": merged, "cash": cash_df,
        "cash_summary": cash_summary(cash_df, merged), "cash_year": cash_by_year(cash_df, merged),
        "pairs": pair_df, "accounts": acc_df, "person_balance": person_bal,
        "common_list": common_list, "common_summary": common_summary,
        "same": same_df, "same_odd": same_odd, "monthly": monthly(merged),
    }
    m = merged.assign(_i=merged["交易金额"].where(merged["方向"] == IN, 0.0),
                      _o=merged["交易金额"].where(merged["方向"] == OUT, 0.0))
    persons = m.groupby("本方户名").agg(笔数=("交易金额", "size"), 转入=("_i", "sum"), 转出=("_o", "sum")).reset_index()
    persons["转入"] = persons["转入"].round(2)
    persons["转出"] = persons["转出"].round(2)
    persons = persons.assign(_k=persons["本方户名"].map(name_key)).sort_values("_k").drop(columns="_k")
    summary = {
        "files": len(files), "rows_read": sum(r["rows"] for r in reports), "rows": len(merged), "dup": n_dup,
        "dropped": sum(sum(r["dropped"].values()) for r in reports),
        "date_min": int(merged["交易日期"].min()) if len(merged) else None,
        "date_max": int(merged["交易日期"].max()) if len(merged) else None,
        "total_in": round(float(merged.loc[merged["方向"] == IN, "交易金额"].sum()), 2),
        "total_out": round(float(merged.loc[merged["方向"] == OUT, "交易金额"].sum()), 2),
        "persons": [{"name": r["本方户名"] or "（未载明）", "rows": int(r["笔数"]), "in": r["转入"], "out": r["转出"]}
                    for _, r in persons.iterrows()],
        "accounts": len(acc_df), "pairs": len(pair_df), "common": len(common_summary), "cash_rows": len(cash_df),
        "same": len(same_df), "formats": sorted({r["format"] for r in reports if r["format"]}),
        "counts": {k: len(v) for k, v in tables.items()},
        "notes": DIFF_NOTES,
    }
    return {"tables": tables, "reports": reports, "summary": summary}
