"""演示 / 自检用的模拟央地流水（人名、账号全部虚构）。

列名按原工具宏里读取的「流水信息」「客户基本信息」「账号信息」字段生成，并刻意放入原工具要处理的情况：
重复导出的交易、对方户名为空但对方账号是另一名被调查人、同一秒两笔交易、存取现摘要、多次相同金额、
多人共同的交易对手、被调查人之间互相转账。
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import Workbook

FLOW_COLS = ["序号", "本方银行", "用户名称", "查询账号", "查询卡号", "证件号码", "交易时间", "借贷标志", "交易金额",
             "交易余额", "币种", "交易类型", "效果摘要", "交易网点名称", "交易网点代码", "交易对方名称",
             "交易对方账号", "交易对方卡号", "交易对方证件号码", "交易对方账号开户行", "现金标志", "备注",
             "本方归属地", "开户网点", "对方归属地", "交易渠道", "IP地址", "MAC地址", "交易流水号", "日志号",
             "凭证种类", "凭证号", "交易柜员号", "终端号", "交易是否成功", "传票号", "商户名称"]
CUST_COLS = ["序号", "客户名称", "证件号码", "证件类型", "客户性质", "联系电话", "联系手机", "单位电话", "住宅电话",
             "工作单位", "单位地址", "住宅地址", "邮政编码", "电子邮箱", "代办人姓名", "代办人证件号码", "国籍",
             "职业", "开户日期", "客户号", "反馈单位", "备注"]
ACCT_COLS = ["序号", "账户开户名称", "账号", "卡号", "账户类型", "开户网点", "账户状态", "开户日期", "销户日期",
             "币种", "余额", "可用余额", "最后交易时间", "开户联系电话", "代理人", "代理人证件号", "通讯地址",
             "证件号码", "反馈单位"]

SUBJECTS = [   # 户名, 账号, 卡号, 银行
    ("张某某", "44050100000000011111", "6222000000000011111", "中国工商银行"),
    ("李某", "44050100000000022222", "6228000000000022222", "中国农业银行"),
    ("王某某", "44050100000000033333", "6217000000000033333", "中国建设银行"),
    ("赵某某", "44050100000000044444", "6216000000000044444", "中国银行"),
    ("陈某", "44050100000000055555", "6214000000000055555", "招商银行"),
]
OTHERS = [     # 对手, 账号
    ("某市某工程有限公司", "44001500000088880001"), ("某某贸易商行", "44001500000088880002"),
    ("刘某某", "6230000000000077771"), ("周某", "6230000000000077772"), ("某某物业管理有限公司", "44001500000088880003"),
    ("孙某某", "6230000000000077773"), ("某某酒店", "44001500000088880004"), ("吴某", "6230000000000077774"),
    ("财付通支付科技有限公司", "243300133"), ("支付宝（中国）网络技术有限公司", "215500690"),
]


def _ts(d: datetime) -> str:
    return d.strftime("%Y%m%d%H%M%S")


def make_bank_samples(out_dir: Path, seed: int = 20261203) -> list[Path]:
    rnd = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    start = datetime(2022, 1, 3, 9, 0, 0)
    sub_acct = {s[0]: s[1] for s in SUBJECTS}
    flows: dict[str, list] = {s[0]: [] for s in SUBJECTS}

    def add(owner, when, flag, amount, typ, cp="", cp_acct="", cash="", note="", same_second=False):
        flows[owner].append([when, flag, round(amount, 2), typ, cp, cp_acct, cash, note, same_second])

    for i in range(260):                                  # 日常收支
        for s in SUBJECTS:
            when = start + timedelta(days=rnd.randint(0, 900), hours=rnd.randint(0, 12), minutes=rnd.randint(0, 59))
            cp, acct = rnd.choice(OTHERS[5:])
            if rnd.random() < 0.5:
                add(s[0], when, "出", rnd.choice([38.5, 126.0, 268.8, 520.0, 1999.0, 86.4]), "消费", cp, acct)
            else:
                add(s[0], when, "进", rnd.choice([300.0, 1200.0, 2650.5, 880.0]), "转账", cp, acct)
    for k, s in enumerate(SUBJECTS):                     # 工资：相同金额多次
        for m in range(30):
            when = datetime(2022, 1, 10, 10, 0, 0) + timedelta(days=30 * m)
            add(s[0], when, "进", 8650.37 + 1000 * k, "代发工资", "某市某局", "44001500000099990000", note="工资")
    for s in SUBJECTS[:4]:                               # 共同对手：工程公司、贸易商行、刘某某
        for _ in range(rnd.randint(3, 6)):
            add(s[0], start + timedelta(days=rnd.randint(100, 800)), "进", rnd.choice([50000.0, 80000.0, 120000.0]),
                "转账", "某市某工程有限公司", OTHERS[0][1], note="咨询费")
        for _ in range(rnd.randint(2, 4)):
            add(s[0], start + timedelta(days=rnd.randint(100, 800)), "出", rnd.choice([20000.0, 30000.0]),
                "转账", "某某贸易商行", OTHERS[1][1])
    for s in SUBJECTS[1:]:
        add(s[0], start + timedelta(days=rnd.randint(200, 700)), "进", 66000.0, "转账", "刘某某", OTHERS[2][1])
    for s in SUBJECTS:                                   # 存取现
        for _ in range(8):
            when = start + timedelta(days=rnd.randint(0, 900), hours=3)
            add(s[0], when, "进", rnd.choice([5000.0, 20000.0, 50000.0]), rnd.choice(["现金存入", "ATM存款", "卡存"]),
                cash="现金")
            add(s[0], when + timedelta(days=2), "出", rnd.choice([3000.0, 10000.0, 30000.0]),
                rnd.choice(["ATM取款", "取现", "卡取"]), cash="现金")
    # 被调查人之间互转（双方流水各记一笔；一笔对方户名为空，只有对方账号）
    pairs = [("张某某", "李某", 150000.0), ("李某", "王某某", 98000.0), ("赵某某", "张某某", 200000.0),
             ("陈某", "王某某", 45000.0)]
    for j, (a, b, amt) in enumerate(pairs):
        when = start + timedelta(days=300 + 40 * j, hours=2)
        add(a, when, "出", amt, "转账", "" if j == 1 else b, sub_acct[b])
        add(b, when, "进", amt, "转账", a, sub_acct[a])
    # 同一秒两笔（余额顺序核对）：陈某最后两笔
    last = start + timedelta(days=1000)
    add("陈某", last, "进", 500.0, "转账", "吴某", OTHERS[7][1], same_second=True)
    add("陈某", last, "出", 800.0, "转账", "吴某", OTHERS[7][1], same_second=True)

    paths = []
    for idx, (name, acct, card, bank) in enumerate(SUBJECTS):
        rows = sorted(flows[name], key=lambda r: r[0])
        bal = 60000.0 + 10000 * idx
        out = []
        for n, (when, flag, amt, typ, cp, cp_acct, cash, note, same) in enumerate(rows, 1):
            bal = round(bal + (amt if flag == "进" else -amt), 2)
            out.append([n, bank, name, acct, card, f"44010119800101{idx:04d}", _ts(when), flag,
                        amt if flag == "进" else -amt, bal, "人民币", typ, typ, f"{bank}某某支行", "0101",
                        cp, cp_acct if not cp_acct.startswith("62") else "", cp_acct if cp_acct.startswith("62") else "",
                        "", "某银行某支行" if cp else "", cash, note, "广东省某市", f"{bank}某某支行",
                        "广东省某市" if cp else "", "网银" if not cash else "柜面", "", "", f"T{idx}{n:06d}", "", "", "",
                        "", "", "成功", "", ""])
        if name == "陈某":                                # 同一秒两笔：导出顺序颠倒，余额对不上
            out[-1], out[-2] = out[-2], out[-1]
        out += [list(r) for r in out[5:8]]                # 重复导出的 3 笔
        wb = Workbook()
        ws = wb.active
        ws.title = "流水信息"
        ws.append(FLOW_COLS)
        for r in out:
            ws.append(r)
        ws2 = wb.create_sheet("客户基本信息")
        ws2.append(CUST_COLS)
        ws2.append([1, name, f"44010119800101{idx:04d}", "身份证", "个人", "", f"1380000{idx:04d}", "", "",
                    "某市某局", "", "广东省某市某区", "", "", "", "", "中国", "公务员", "2015-03-01",
                    f"C{idx:08d}", bank, ""])
        ws3 = wb.create_sheet("账号信息")
        ws3.append(ACCT_COLS)
        ws3.append([1, name, acct, card, "个人结算账户", f"{bank}某某支行", "正常", "2015-03-01", "", "人民币",
                    bal, bal, _ts(rows[-1][0]), f"1380000{idx:04d}", "", "", "广东省某市某区",
                    f"44010119800101{idx:04d}", bank])
        p = out_dir / f"{name}-{acct}-{bank}.xlsx"
        wb.save(p)
        paths.append(p)
    return paths
