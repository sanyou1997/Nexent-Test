"""各业务板块的演示数据（2026-12）：一次性写入，归对应部门，只有该部门看得到。

信访室：信访件（含疑似重复、要素缺项、前后矛盾的样例）；案件监督管理室：问题线索台账（含编号不规范、重复登记、
各类时限节点）；党风政风监督室：四风问题台账；巡察工作办公室：两轮巡察、问题清单、调阅资料；
第一监督检查室 / 审查调查室：廉政档案、关系人、监督预警。人名单位均为「某某」化的虚构内容。
设置环境变量 CTAS_BOARD_DEMO=0 可不写入。
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta

from app.models import (Alert, Case, ConductCase, Department, Inspection, InspectionDoc, InspectionFinding, Petition,
                        PersonArchive, PersonRelation, PlatformMeta, User)

log = logging.getLogger("ctas.board_demo")
KEY = "board_demo"
TAG = "演示数据"


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _days(n: int) -> datetime:
    return _now() - timedelta(days=n)


PETITIONS = [
    ("网络", "实名", 40, "反映某县自然资源局副局长周某某在2025年6月至2026年3月期间，多次接受辖区房地产开发商宴请，"
     "收受购物卡共计3万元，其中2025年中秋节1万元、2026年春节1万元。并在土地出让审批中为该开发商打招呼。"
     "有微信聊天记录截图和转账记录可以证实。本人实名举报，联系电话13900000001。"),
    ("来信", "匿名", 32, "反映某县自然资源局周某某接受开发商宴请、收受购物卡，在土地审批中为开发商提供便利，2026年春节期间仍有往来。"),
    ("来访", "实名", 28, "本人系某镇西岭村村民。反映村主任吴某某在2025年发放惠农补贴时优亲厚友，把补贴发给其亲属，"
     "克扣村民补贴资金约8万元，多名村民联名反映。附村民签名材料。联系电话13900000002。"),
    ("网络", "匿名", 21, "反映某区教育局有领导经常出入私人会所，作风不好，希望组织查一查。"),
    ("电话", "匿名", 18, "反映某市城投集团副总经理郑某某（城投集团总经理）违规持有关联公司干股，"
     "2026年8月收受工程款回扣15万元，2027年1月又收受5万元。"),
    ("来信", "实名", 12, "实名举报某区卫健委财务科科长冯某某挪用单位公款用于个人炒股，金额约20万元，"
     "有银行流水为证。本人系该单位职工，因担心打击报复暂不留联系方式。"),
    ("网络", "匿名", 9, "反映某镇西岭村村主任吴某某克扣惠农补贴，优亲厚友，群众意见很大，此前已多次反映未见处理。"),
    ("来信", "匿名", 5, "对2025年受到的党内警告处分不服，认为事实认定不清、量纪过重，申请复查。"),
    ("网络", "匿名", 3, "反映某县交通运输局局长何某某公车私用，周末驾驶公务用车接送子女，2026年11月有照片为证。"),
]

CASES = [  # code, source, subject, unit, title, problem_type, status, disposition, 登记距今天数, extra
    ("XS20261008001", "信访", "周某某", "某县自然资源局副局长", "收受购物卡、违规接受宴请", "违反中央八项规定精神",
     "已分办", "谈话函询", 59, {"letter_days": 12}),
    ("XS20261015002", "信访", "吴某某", "某镇西岭村村主任", "克扣惠农补贴、优亲厚友", "违反群众纪律", "初核中", "初步核实", 52,
     {"chuhe_days": 50}),
    ("XS20261102003", "巡察移交", "何某某", "某县交通运输局局长", "公车私用", "违反中央八项规定精神", "待研判", "", 34, {}),
    ("XS2026-1105", "审计移交", "冯某某", "某区卫健委财务科科长", "挪用公款", "职务违法", "已立案", "初步核实转立案", 31,
     {"opened_days": 25}),
    ("XS20261110005", "信访", "郑某某", "某市城投集团副总经理", "收受工程款回扣、违规持股", "违反廉洁纪律", "已立案", "立案审查", 26,
     {"opened_days": 20, "liuzhi_days": 8}),
    ("XS20261112006", "信访", "吴某某", "某镇西岭村村主任", "克扣补贴资金（重复反映）", "", "待研判", "", 24, {}),
    ("XS20261120007", "上级交办", "", "某区教育局", "领导出入私人会所", "违反中央八项规定精神", "待研判", "", 16, {}),
    ("XS20261125008", "主动发现", "钱某某", "某街道办事处主任", "违规发放津补贴", "违反中央八项规定精神", "已分办", "谈话函询", 11,
     {"letter_days": 4}),
    ("XS20261132009", "信访", "孙某某", "某区市场监管局", "执法中吃拿卡要", "违反群众纪律", "待研判", "", 6, {}),
    ("XS20261203010", "信访", "李某某", "某县水利局科员", "反映问题不具体", "", "待研判", "", 3, {}),
]

CONDUCT = [  # subject, unit, category, title, source, status, exposure, 距今天数
    ("何某某", "某县交通运输局", "公车私用", "周末驾驶公务用车接送子女", "信访", "待处置", "否", 3),
    ("钱某某", "某街道办事处", "滥发津补贴", "以加班补助名义违规发放津补贴 4.2 万元", "日常监督", "整改中", "否", 20),
    ("某单位", "某区住建局", "违规吃喝", "中秋节前在内部食堂违规公款宴请", "节点监督", "已通报", "是", 70),
    ("沈某某", "某县农业农村局", "收送礼品礼金", "春节期间收受管理服务对象礼金 6000 元", "信访", "已通报", "是", 300),
    ("韩某某", "某区城管局", "形式主义官僚主义", "督查检查过多过频、层层要求报材料", "巡视巡察", "整改中", "否", 45),
    ("杨某某", "某镇政府", "违规吃喝", "工作日中午违规饮酒", "媒体", "已办结", "否", 120),
    ("朱某某", "某县教育局", "收送礼品礼金", "升学宴收受下属礼金", "信访", "待处置", "否", 8),
    ("秦某某", "某区财政局", "公车私用", "节假日公车私用", "节点监督", "已通报", "是", 200),
]

INSPECTIONS = [
    ("XC2025030001", "一届市委第三轮巡察", "某县农业农村局", "第二巡察组", "2025-03-10", "2025-05-10", "已结束", 600),
    ("XC2026090002", "一届市委第六轮巡察", "某县农业农村局", "第一巡察组", "2026-09-08", "2026-11-08", "反馈中", 90),
    ("XC2026090003", "一届市委第六轮巡察", "某区城管局", "第三巡察组", "2026-09-08", "2026-11-08", "整改中", 90),
]

FINDINGS = [  # 巡察序号, content, category, severity, fix_status, 期限距今天数(负=已过)
    (0, "违规发放津补贴，超范围设立奖金项目", "滥发津补贴", "中", "已销号", -400),
    (0, "大额资金支出未经党组集体研究", "财务管理", "高", "已销号", -380),
    (0, "惠农补贴发放审核不严，存在优亲厚友现象", "惠民资金", "高", "整改中", -200),
    (1, "继续以奖励名义违规发放津补贴，上轮巡察问题整改不到位", "滥发津补贴", "高", "待整改", 20),
    (1, "惠农补贴发放仍存在优亲厚友，村级公示不规范", "惠民资金", "高", "待整改", 20),
    (1, "党组会议议事规则执行不严，大额支出事后补签", "财务管理", "中", "整改中", 10),
    (1, "落实党中央关于粮食安全决策部署有差距，耕地保护措施不力", "贯彻落实", "中", "待整改", 30),
    (1, "基层党支部三会一课不规范，组织生活流于形式", "基层党建", "低", "待整改", 30),
    (2, "执法过程中存在吃拿卡要问题，群众反映强烈", "作风问题", "高", "整改中", -5),
    (2, "督查检查过多过频，形式主义问题突出", "形式主义", "中", "整改中", 15),
    (2, "违规选人用人，干部选拔程序不规范", "选人用人", "中", "待整改", 25),
]

DOCS = [
    ("2026年第8次党组会议纪要.docx", 1, "会议纪要",
     ["某县农业农村局党组会议纪要", "时间：2026年8月18日", "参会人员：党组书记、局长及班子成员", "列席：财务科科长",
      "议题一：研究2026年第三季度工作。", "议题二：关于发放加班补助的事项。会议同意以奖励名义向全局干部职工发放加班补助，"
      "每人3000元，共计18万元，资金从项目工作经费中列支。", "议题三：关于惠农补贴发放的事项。会议听取了补贴发放情况汇报。",
      "议题四：关于办公楼维修工程（合同金额86万元）的事项，因工期紧张，同意先行实施，事后补办审批手续。"]),
    ("2026年9月记账凭证（摘录）.pdf", 1, "财务凭证",
     ["记账凭证 第0921号", "摘要：发放加班补助", "会计科目：项目支出-工作经费", "借方金额：180000.00",
      "附件：发放名单1张，审批单1张", "审批人：局长", "记账凭证 第0935号", "摘要：支付办公楼维修工程款（首期）",
      "借方金额：430000.00", "附件：合同1份，发票1张", "备注：党组会议研究纪要后补"]),
    ("办公楼维修工程施工合同.docx", 1, "合同协议",
     ["办公楼维修工程施工合同", "甲方：某县农业农村局", "乙方：某建筑工程有限公司", "合同金额：人民币捌拾陆万元整（860000元）",
      "签订日期：2026年8月10日", "第一条 工程内容：办公楼外墙及屋面维修。", "第二条 付款方式：合同签订后支付50%，验收后支付余款。",
      "备注：本工程未进行公开招标，采取直接委托方式。"]),
]

ARCHIVES = {  # dept_code → [(person, unit, post, rank, org_notes)]
    "SC": [("张某某", "某县住建局", "局长", "正科级", "2024年曾因信访举报被谈话函询，本人作出说明。"),
           ("刘某某", "某市城投集团", "董事长", "正处级", "配偶在集团下属公司持股，需核实个人有关事项报告情况。")],
    "JC1": [("周某某", "某县自然资源局", "副局长", "副科级", "分管土地出让、规划审批。"),
            ("何某某", "某县交通运输局", "局长", "正科级", "")],
}
RELATIONS = {  # dept_code → [(person, related, type, note)]
    "SC": [("张某某", "李某", "利益关联", "私营企业主，多次承接住建局工程"), ("张某某", "张某", "亲属", "弟弟，经营建材公司"),
           ("刘某某", "王某某", "同事", "曾同在城投集团任职"), ("刘某某", "刘某", "家庭成员", "配偶")],
    "JC1": [("周某某", "某房地产开发商", "利益关联", "土地出让审批服务对象"), ("周某某", "吴某某", "亲属", "表兄弟"),
            ("何某某", "何某", "家庭成员", "子女")],
}
JC1_CASES = [
    ("JC20261020001", "信访", "周某某", "某县自然资源局", "收受购物卡", "违反中央八项规定精神", "初核中", 47),
    ("JC20261108002", "主动发现", "何某某", "某县交通运输局", "公车私用", "违反中央八项规定精神", "待研判", 28),
]
JC1_ALERTS = [  # 与「监督模型工厂」的碰撞命中同一口径（source=数据碰撞，指纹 user:<模型键>:<对象>），可做误报 / 属实反馈
    ("user:user_demo_relative:zhou", "高", "数据碰撞", "公职人员亲属承接本单位项目（示例）：周某某 的亲属 吴某某 名下公司中标土地整理项目"),
    ("user:user_demo_relative:he", "中", "数据碰撞", "公职人员亲属承接本单位项目（示例）：何某某 的子女 何某 名下公司承接道路养护"),
    ("user:user_demo_subsidy:jc1-01", "高", "数据碰撞", "公职人员违规领取惠民补贴（示例）：吴某某 命中 2025 年惠农补贴发放名单"),
]


def run(db) -> dict:
    if os.environ.get("CTAS_BOARD_DEMO", "1") == "0" or db.get(PlatformMeta, KEY) is not None:
        return {}
    by_code = {d.code: d for d in db.query(Department).all()}
    staff = {}
    for u in db.query(User).filter(User.role == "staff").order_by(User.id).all():
        staff.setdefault(u.dept_id, u.id)
    info: dict = {}
    try:
        info = _load(db, by_code, staff)
        db.add(PlatformMeta(key=KEY, value="v1", updated_at=datetime.utcnow()))
        db.commit()
    except Exception as e:                       # noqa: BLE001 —— 演示数据失败不影响启动，下次重试
        db.rollback()
        log.exception("board demo failed")
        info = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    return info


def _load(db, by_code: dict, staff: dict) -> dict:
    from app import board_lib as B
    info: dict = {}
    taken = {c for (c,) in db.query(Petition.code).all()} | {c for (c,) in db.query(Case.code).all()} | \
            {c for (c,) in db.query(ConductCase.code).all()} | {c for (c,) in db.query(Inspection.code).all()}

    def code(c):
        return None if c is None or c in taken else c

    d = by_code.get("XFS")
    if d:
        for i, (ch, real, ago, text) in enumerate(PETITIONS, 1):
            el = B.extract_elements(text)
            db.add(Petition(code=code(f"XF{_days(ago):%Y%m%d}{100 + i}"), content=text, channel=ch,
                            petitioner="实名举报人" if real == "实名" else "匿名", petitioner_type=real, status="已抽取",
                            elements={k: v for k, v in el.items() if not k.startswith("_")}, labels=el["事项"],
                            file_name=TAG, created_at=_days(ago), created_by=staff.get(d.id), dept_id=d.id))
        info["petitions"] = len(PETITIONS)
    d = by_code.get("AJGL")
    if d:
        for c, src, subj, unit, title, pt, st, disp, ago, ex in CASES:
            obj = Case(code=code(c), source=src, subject=subj, unit=unit, title=title, problem_type=pt, status=st,
                       disposition=disp, content=f"{unit}{subj}{title}。（{TAG}）", created_at=_days(ago),
                       created_by=staff.get(d.id), dept_id=d.id, extras={"demo": True})
            if "letter_days" in ex:
                obj.extras = {"demo": True, "letter_at": _days(ex["letter_days"]).date().isoformat()}
            if "chuhe_days" in ex:
                obj.chuhe_at = _days(ex["chuhe_days"])
            if "opened_days" in ex:
                obj.opened_at = _days(ex["opened_days"])
                obj.due_at = obj.opened_at + timedelta(days=90)
            if "liuzhi_days" in ex:
                obj.liuzhi_status, obj.liuzhi_start = "已采取", _days(ex["liuzhi_days"])
                obj.liuzhi_end = obj.liuzhi_start + timedelta(days=90)
            db.add(obj)
        info["cases"] = len(CASES)
    d = by_code.get("DFZF")
    if d:
        for i, (subj, unit, cat, title, src, st, exp, ago) in enumerate(CONDUCT, 1):
            db.add(ConductCase(code=code(f"DF{_days(ago):%Y%m%d}{100 + i}"), subject=subj, unit=unit, category=cat,
                               title=title, content=f"{unit}{subj}{title}。", source=src, status=st, exposure=exp,
                               created_at=_days(ago), created_by=staff.get(d.id), dept_id=d.id, extras={"demo": True}))
        info["conduct"] = len(CONDUCT)
    d = by_code.get("XCB")
    if d:
        ids = []
        for c, rnd, target, grp, sd, ed, st, ago in INSPECTIONS:
            obj = Inspection(code=code(c), round_name=rnd, target=target, group_name=grp, start_date=sd, end_date=ed,
                             status=st, created_at=_days(ago), created_by=staff.get(d.id), dept_id=d.id)
            db.add(obj)
            db.flush()
            ids.append(obj.id)
        for k, content, cat, sev, fix, due in FINDINGS:
            db.add(InspectionFinding(inspection_id=ids[k], content=content, category=cat, severity=sev, fix_status=fix,
                                     transfer_to="未移交", due_at=_now() + timedelta(days=due),
                                     fix_at=_now() + timedelta(days=due) if fix == "已销号" else None,
                                     fix_effect="好" if fix == "已销号" else "未评估", created_by=staff.get(d.id),
                                     created_at=_days(80), dept_id=d.id))
        for name, k, cat, lines in DOCS:
            text = "\n".join(lines)
            db.add(InspectionDoc(inspection_id=ids[k], name=name, category=cat, text=text, page_count=1,
                                 char_count=len(text), uploaded_by=staff.get(d.id), dept_id=d.id))
        info["inspections"] = len(INSPECTIONS)
    for dc, rows in ARCHIVES.items():
        d = by_code.get(dc)
        if not d:
            continue
        have = {p for (p,) in db.query(PersonArchive.person).filter(PersonArchive.dept_id == d.id).all()}
        for person, unit, post, rank, notes in rows:
            if person not in have:
                db.add(PersonArchive(person=person, unit=unit, post=post, rank=rank, org_notes=notes,
                                     remark=TAG, updated_by=staff.get(d.id), dept_id=d.id))
        for person, rel, typ, note in RELATIONS.get(dc, []):
            db.add(PersonRelation(person=person, related_name=rel, relation_type=typ, note=note, source=TAG,
                                  created_by=staff.get(d.id), dept_id=d.id))
    d = by_code.get("JC1")
    if d:
        for c, src, subj, unit, title, pt, st, ago in JC1_CASES:
            db.add(Case(code=code(c), source=src, subject=subj, unit=unit, title=title, problem_type=pt, status=st,
                        content=f"{unit}{subj}{title}。（{TAG}）", created_at=_days(ago), chuhe_at=_days(ago - 2) if st == "初核中" else None,
                        created_by=staff.get(d.id), dept_id=d.id, extras={"demo": True}))
        have = {f for (f,) in db.query(Alert.fingerprint).filter(Alert.dept_id == d.id).all()}
        for fp, lv, src, title in JC1_ALERTS:
            if fp not in have:
                db.add(Alert(fingerprint=fp, level=lv, source=src, title=title, detail=TAG, ref_type="person",
                             ref_id=title.split("：")[-1][:3], dept_id=d.id))
        info["jc1"] = len(JC1_CASES) + len(JC1_ALERTS)
    db.flush()
    return info
