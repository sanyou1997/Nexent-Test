"""按原工具【央地清洗】.xlsx 的 sheet 顺序与版式写出 Excel（openpyxl 流式写入，100 万行也不占大内存）。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from app.casekit import bank as B

THIN = Side(style="thin", color="999999")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
BOLD = Font(bold=True)
FILL = {k: PatternFill("solid", start_color=v, end_color=v) for k, v in {
    "head": "D9E1F2", "green": "D8E4BC", "red": "E6B8B7", "yellow": "FFE699", "band": "FFF2CC",
    "cash_in": "C6E0B4", "cash_out": "F8CBAD", "pick": "FCE4D6",
}.items()}
MONEY = "#,##0.00"


class _Sheet:
    def __init__(self, wb: Workbook, title: str):
        self.ws = wb.create_sheet(title)

    def cell(self, v, fill=None, bold=False, border=False, fmt=None, red=False):
        c = WriteOnlyCell(self.ws, value=_v(v))
        if fill:
            c.fill = FILL[fill]
        if bold or red:
            c.font = Font(bold=True, color="C00000") if red else BOLD
        if border:
            c.border = BORDER
        if fmt:
            c.number_format = fmt
        return c

    def widths(self, w: dict):
        for col, width in w.items():
            self.ws.column_dimensions[col].width = width


def _v(v):
    if v is None:
        return None
    if isinstance(v, float) and pd.isna(v):
        return None
    if hasattr(v, "item"):          # numpy 标量
        return v.item()
    return v


def _rows(df: pd.DataFrame):
    if df is None or df.empty:
        return []
    return df.itertuples(index=False, name=None)


def _table(wb, title, df, head_fill="head", border=True, widths=None, freeze=True, money=()):
    s = _Sheet(wb, title)
    if freeze:
        s.ws.freeze_panes = "A2"
    if widths:
        s.widths(widths)
    if df is None or df.empty and len(getattr(df, "columns", [])) == 0:
        s.ws.append([s.cell("（本批数据中没有这类信息）")])
        return
    cols = list(df.columns)
    s.ws.append([s.cell(c, fill=head_fill, bold=True, border=border) for c in cols])
    mi = {i for i, c in enumerate(cols) if c in money}
    for r in _rows(df):
        s.ws.append([s.cell(v, border=border, fmt=MONEY if i in mi else None) for i, v in enumerate(r)])


def _merged(wb, df: pd.DataFrame):
    s = _Sheet(wb, "合并")
    s.ws.freeze_panes = "A2"
    s.widths({"B": 12, "C": 22, "D": 22, "E": 11, "F": 10, "H": 14, "I": 14, "K": 20, "L": 16, "M": 20, "N": 22,
              "P": 20})
    s.ws.append([s.cell(c, fill="head", bold=True) for c in B.MERGED_COLS])
    for r in _rows(df[B.MERGED_COLS]):
        s.ws.append([_v(v) for v in r])


def _cash(wb, cash_df: pd.DataFrame, summ: pd.DataFrame, merged_rows: int):
    """存取现：左侧明细（21 列，隐藏 D、J、O:T）；右侧三块每人汇总（各自按金额从大到小）与分年度下拉查询。"""
    s = _Sheet(wb, "存取现")
    s.ws.freeze_panes = "A2"
    for col in ["D", "J"] + [get_column_letter(i) for i in range(15, 21)]:
        s.ws.column_dimensions[col].hidden = True
    s.widths({"B": 12, "C": 22, "L": 16, "M": 18, "W": 12, "AC": 12, "AI": 12})
    n = len(summ)
    dep = summ.sort_values("存现金额", ascending=False, kind="mergesort")[
        ["本方户名", "存现笔数", "存现金额", "1万以上存现笔数", "1万以上存现金额"]].values.tolist()
    wd = summ.sort_values("取现金额", ascending=False, kind="mergesort")[
        ["本方户名", "取现笔数", "取现金额", "1万以上取现笔数", "1万以上取现金额"]].values.tolist()
    tot = summ.sort_values("总交易流水金额", ascending=False, kind="mergesort")[
        ["本方户名", "总交易笔数", "总交易流水金额"]].values.tolist()
    sel_row, head_row = n + 5, n + 7
    years = []
    if len(cash_df):
        years = list(range(int(cash_df["年份"].min()), datetime.now().year + 1))
    first = summ["本方户名"].iloc[0] if n else ""
    left = list(_rows(cash_df[B.MERGED_COLS])) if len(cash_df) else []
    total_rows = max(len(left) + 1, head_row + len(years) if n else 1)
    money_cols = {"存现金额", "1万以上存现金额", "取现金额", "1万以上取现金额", "总交易流水金额"}

    def block(start_col: int, header: list, row_vals, fill):
        return start_col, header, row_vals, fill

    for r in range(1, total_rows + 1):
        cells = []
        lv = left[r - 2] if 2 <= r <= len(left) + 1 else None
        if r == 1:
            cells = [s.cell(c, fill="head", bold=True) for c in B.MERGED_COLS]
        elif lv is not None:
            cells = [_v(v) for v in lv]
        cells += [None] * (22 - len(cells))          # 补到 V 列
        right: list = [None] * 15                    # W..AK
        if n:
            if r == 1:
                hdr = (["本方户名", "存现笔数", "存现金额", "1万以上存现笔数", "1万以上存现金额", None,
                        "本方户名", "取现笔数", "取现金额", "1万以上取现笔数", "1万以上取现金额", None,
                        "本方户名", "总交易笔数", "总交易流水金额"])
                fills = ["cash_in"] * 5 + [None] + ["cash_out"] * 5 + [None] + ["yellow"] * 3
                right = [s.cell(h, fill=f, bold=True, border=True) if h else None for h, f in zip(hdr, fills)]
            elif 2 <= r <= n + 1:
                i = r - 2
                vals = dep[i] + [None] + wd[i] + [None] + tot[i]
                heads = (["本方户名", "存现笔数", "存现金额", "1万以上存现笔数", "1万以上存现金额", None,
                          "本方户名", "取现笔数", "取现金额", "1万以上取现笔数", "1万以上取现金额", None,
                          "本方户名", "总交易笔数", "总交易流水金额"])
                right = [s.cell(v, border=True, fmt=MONEY if h in money_cols else None) if h else None
                         for v, h in zip(vals, heads)]
            elif r == sel_row:
                right = [s.cell(first, fill="pick", red=True, border=True)] + [None] * 11 + \
                        [s.cell(first, fill="pick", red=True, border=True), None, None]
            elif r == sel_row + 1:
                right = [s.cell("↑ 下拉选择人员，下方按年份统计", fmt=None)] + [None] * 11 + \
                        [s.cell("↑ 下拉选择人员", fmt=None), None, None]
            elif r == head_row:
                hdr = ["年份", "存现笔数", "存现金额", "1万以上存现笔数", "1万以上存现金额", None,
                       "年份", "取现笔数", "取现金额", "1万以上取现笔数", "1万以上取现金额", None,
                       "年份", "总交易笔数", "总交易流水金额"]
                fills = ["cash_in"] * 5 + [None] + ["cash_out"] * 5 + [None] + ["yellow"] * 3
                right = [s.cell(h, fill=f, bold=True, border=True) if h else None for h, f in zip(hdr, fills)]
            elif head_row < r <= head_row + len(years):
                y = years[r - head_row - 1]
                W, AI = f"$W${sel_row}", f"$AI${sel_row}"
                cin = f'B:B,{W},G:G,"转入",U:U,W{r}'
                cout = f'B:B,{W},G:G,"转出",U:U,AC{r}'
                right = [
                    s.cell(y, border=True), s.cell(f"=COUNTIFS({cin})", border=True),
                    s.cell(f"=SUMIFS(H:H,{cin})", border=True, fmt=MONEY),
                    s.cell(f'=COUNTIFS({cin},H:H,">=10000")', border=True),
                    s.cell(f'=SUMIFS(H:H,{cin},H:H,">=10000")', border=True, fmt=MONEY), None,
                    s.cell(y, border=True), s.cell(f"=COUNTIFS({cout})", border=True),
                    s.cell(f"=SUMIFS(H:H,{cout})", border=True, fmt=MONEY),
                    s.cell(f'=COUNTIFS({cout},H:H,">=10000")', border=True),
                    s.cell(f'=SUMIFS(H:H,{cout},H:H,">=10000")', border=True, fmt=MONEY), None,
                    s.cell(y, border=True), s.cell(f"=COUNTIFS(合并!B:B,{AI},合并!U:U,AI{r})", border=True),
                    s.cell(f"=SUMIFS(合并!H:H,合并!B:B,{AI},合并!U:U,AI{r})", border=True, fmt=MONEY),
                ]
        s.ws.append(cells + right)
    if n:
        dv = DataValidation(type="list", formula1=f"=$W$2:$W${n + 1}", allow_blank=True)
        dv.add(f"W{sel_row}")
        dv.add(f"AI{sel_row}")
        s.ws.data_validations.append(dv)
    _ = merged_rows


def _pairs(wb, p: pd.DataFrame):
    s = _Sheet(wb, "两两转账")
    s.ws.freeze_panes = "A2"
    s.widths({"A": 12, "B": 22, "D": 14, "F": 14, "G": 14, "K": 12, "L": 22, "N": 14, "P": 14, "Q": 14})
    right = p.copy()
    right["净转入金额"] = -right["净转入金额"]
    right = right.sort_values("净转入金额", ascending=False, kind="mergesort")
    rh = B.PAIR_COLS[:6] + ["净转出金额"] + B.PAIR_COLS[7:]
    s.ws.append([s.cell(c, fill="green", bold=True, border=True) for c in B.PAIR_COLS] + [None] +
                [s.cell(c, fill="red", bold=True, border=True) for c in rh])
    money = {3, 5, 6}
    for a, b in zip(_rows(p), _rows(right)):
        s.ws.append([s.cell(v, border=True, fmt=MONEY if i in money else None) for i, v in enumerate(a)] + [None] +
                    [s.cell(v, border=True, fmt=MONEY if i in money else None) for i, v in enumerate(b)])


def _accounts(wb, acc: pd.DataFrame, per: pd.DataFrame):
    s = _Sheet(wb, "各账户简况")
    s.ws.freeze_panes = "A2"
    s.widths({"A": 12, "B": 22, "C": 22, "D": 12, "E": 18, "G": 16, "H": 13, "I": 15, "K": 12, "L": 20})
    s.ws.append([s.cell(c, fill="head", bold=True, border=True) for c in acc.columns] + [None] +
                [s.cell(c, fill="head", bold=True, border=True) for c in per.columns])
    a_rows, p_rows = list(_rows(acc)), list(_rows(per))
    for i in range(max(len(a_rows), len(p_rows))):
        left = ([s.cell(v, border=True, fmt=MONEY if j in (4, 6) and isinstance(v, (int, float)) else None)
                 for j, v in enumerate(a_rows[i])] if i < len(a_rows) else [None] * len(acc.columns))
        right = ([s.cell(v, border=True, fmt=MONEY if j == 1 else None) for j, v in enumerate(p_rows[i])]
                 if i < len(p_rows) else [])
        s.ws.append(left + [None] + right)


def _common_list(wb, lst: pd.DataFrame):
    """共同对手清单：按对手分组，偶数组底色；右侧单独列出个人对手（户名不超过 3 个字）。"""
    s = _Sheet(wb, "共同对手清单")
    s.ws.freeze_panes = "A2"
    s.widths({"A": 12, "B": 26, "D": 14, "F": 14, "G": 14, "I": 12, "J": 12, "L": 14, "N": 14, "O": 14})
    body = lst[B.COMMON_COLS].values.tolist() if len(lst) else []
    groups = lst["组"].tolist() if len(lst) else []
    person_idx = [i for i, r in enumerate(body) if len(str(r[1])) <= 3]
    p_band, j, prev = {}, 0, None
    for i in person_idx:
        if body[i][1] != prev:
            j += 1
            prev = body[i][1]
        p_band[i] = j % 2 == 0
    persons = [(body[i], p_band[i]) for i in person_idx]
    s.ws.append([s.cell(c, fill="yellow", bold=True) for c in B.COMMON_COLS] + [None] +
                [s.cell(c, fill="yellow", bold=True) for c in B.COMMON_COLS])
    money = {3, 5, 6}
    for i in range(max(len(body), len(persons))):
        left = []
        if i < len(body):
            band = groups[i] % 2 == 0
            left = [s.cell(v, fill="band" if band else None, fmt=MONEY if k in money else None)
                    for k, v in enumerate(body[i])]
        else:
            left = [None] * 7
        right = []
        if i < len(persons):
            r, band = persons[i]
            right = [s.cell(v, fill="band" if band else None, fmt=MONEY if k in money else None)
                     for k, v in enumerate(r)]
        s.ws.append(left + [None] + right)


def _notes(wb, reports: list, summary: dict, batch_name: str):
    s = _Sheet(wb, "说明")
    s.widths({"A": 34, "B": 16, "C": 12, "D": 12, "E": 30, "F": 60})
    s.ws.append([s.cell(f"办案技能包 · 银行流水转换：{batch_name}", bold=True)])
    s.ws.append([f"生成时间：{datetime.now():%Y-%m-%d %H:%M}"])
    s.ws.append([f"文件 {summary['files']} 个；读取 {summary['rows_read']} 行，有效 {summary['rows']} 笔"
                 f"（剔除重复 {summary['dup']} 笔、无效 {summary['dropped']} 行）；"
                 f"交易日期 {summary.get('date_min') or '—'} 至 {summary.get('date_max') or '—'}"])
    s.ws.append([])
    s.ws.append([s.cell(h, fill="head", bold=True, border=True) for h in
                 ("文件", "识别格式", "读取行数", "有效笔数", "剔除", "说明")])
    for r in reports:
        drop = "；".join(f"{k} {v}" for k, v in (r.get("dropped") or {}).items())
        s.ws.append([s.cell(x, border=True) for x in (r["name"], r["format"], r["rows"], r["kept"], drop, r["note"])])
    s.ws.append([])
    s.ws.append([s.cell("与原工具的差异（原宏的统计漏洞按业务本意修正）", bold=True)])
    for i, t in enumerate(summary.get("notes") or [], 1):
        s.ws.append([f"{i}. {t}"])
    s.ws.append([])
    s.ws.append([s.cell("以上为数据整理与线索提示，不构成定性结论；请以原始流水为准核对。", red=True)])


def write(path: Path, result: dict, batch_name: str, progress=None) -> None:
    """progress(stage, pct)：写出各 sheet 时回报进度（pct 50–95，大批量时 Excel 写出比计算更耗时）。"""
    t, summary = result["tables"], result["summary"]

    def step(stage: str, pct: int):
        if progress:
            progress(f"写出 Excel：{stage}", pct)

    wb = Workbook(write_only=True)
    step("客户与账号信息", 52)
    _table(wb, "客户基本信息", t["customers"], border=False)
    _table(wb, "账号信息", t["accounts_info"], border=False)
    if len(t.get("ysz_accounts", [])):
        _table(wb, "粤数站账户信息", t["ysz_accounts"], border=False)
    step(f"合并（{len(t['merged']):,} 行）", 55)
    _merged(wb, t["merged"])
    step("存取现", 80)
    _cash(wb, t["cash"], t["cash_summary"], len(t["merged"]))
    step("两两转账、各账户简况", 84)
    _pairs(wb, t["pairs"])
    _accounts(wb, t["accounts"], t["person_balance"])
    step("共同对手", 88)
    _common_list(wb, t["common_list"])
    _table(wb, "共同对手总表", t["common_summary"], widths={"A": 60, "B": 26, "C": 10, "D": 16},
           money=("涉及金额",))
    step("相同收支、资金曲线", 91)
    _table(wb, "相同收支分析", t["same"], head_fill="yellow",
           widths={"A": 12, "C": 14, "E": 50, "F": 50, "G": 50}, money=("交易金额",))
    _table(wb, "相同收支（不含整百）", t["same_odd"], head_fill="yellow",
           widths={"A": 12, "C": 14, "E": 50, "F": 50, "G": 50}, money=("交易金额",))
    _table(wb, "资金曲线（按月）", t["monthly"], widths={"A": 12, "B": 10, "D": 16, "F": 16, "G": 16},
           money=("转入金额", "转出金额", "净流入"))
    _notes(wb, result["reports"], summary, batch_name)
    step("保存文件", 95)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    wb.save(tmp)
    tmp.replace(path)
