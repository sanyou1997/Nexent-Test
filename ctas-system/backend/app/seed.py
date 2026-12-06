"""种子数据：全部为虚构模拟数据（演示红线 P5）。
法规语料为公开文本节选（演示用，正式使用请替换为官方全文并核对条文）。
幂等：已有数据时跳过。
"""
from app.models import User, DocumentTemplate, Archive, BankStatement, Transcript, VerifyRule
from app.rag import ingest as rag_ingest
from app.config import settings

# 演示账号：(用户名, 口令, 显示名, 角色, 部门编码)。平台管理员在系统管理部门，看不到各部门数据；
# 各部门账号只看得到本部门上传的数据。账号由 tenancy.bootstrap 在建好部门后创建。
USERS = [
    ("admin", "Admin@123", "系统管理员", "admin", "SYS"),
    ("jc1", "Jc1@123456", "第一监督检查室·周干事", "staff", "JC1"),
    ("jc2", "Jc2@123456", "第二监督检查室·吴干事", "staff", "JC2"),
    ("jc3", "Jc3@123456", "第三监督检查室·郑干事", "staff", "JC3"),
    ("scdc", "Sc@123456", "审查调查室·陈干事", "staff", "SC"),
    ("shenli", "Sl@123456", "审理室·赵科长", "staff", "AJSL"),
    # 按业务板块新增的部门（用户名避开 v2 的 xinfang / banan 旧账号）
    ("xfs", "Xfs@123456", "信访室·孙干事", "staff", "XFS"),
    ("ajgl", "Ajgl@123456", "案件监督管理室·钱干事", "staff", "AJGL"),
    ("dfzf", "Dfzf@123456", "党风政风监督室·李干事", "staff", "DFZF"),
    ("xcb", "Xcb@123456", "巡察工作办公室·王干事", "staff", "XCB"),
]

TEMPLATES = [
    {
        "name": "初步核实情况报告",
        "doc_type": "初核报告",
        "template": (
            "关于{{被反映人}}{{问题摘要}}的初步核实情况报告\n\n"
            "一、线索来源及初核依据\n"
            "{{线索来源}}。经批准，{{承办部门}}成立核查组，对反映问题开展初步核实。\n\n"
            "二、被反映人基本情况\n"
            "{{基本情况}}\n\n"
            "三、初步核实情况\n"
            "{{核实情况}}\n\n"
            "四、初核意见\n"
            "{{初核意见}}\n\n"
            "核查组成员：{{核查组成员}}\n{{日期}}"
        ),
        "fields": [
            {"key": "被反映人", "label": "被反映人", "placeholder": "如：张某某"},
            {"key": "问题摘要", "label": "问题摘要", "placeholder": "如：违规收受礼金问题"},
            {"key": "线索来源", "label": "线索来源", "placeholder": "如：信访举报（编号XF...）"},
            {"key": "承办部门", "label": "承办部门", "placeholder": "如：第二监督检查室"},
            {"key": "基本情况", "label": "被反映人基本情况", "placeholder": "姓名、单位、职务等"},
            {"key": "核实情况", "label": "初步核实情况", "placeholder": "核查认定的事实"},
            {"key": "初核意见", "label": "初核意见", "placeholder": "如：建议予以了结/建议立案审查"},
            {"key": "核查组成员", "label": "核查组成员", "placeholder": "如：李某某、王某某"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年10月10日"},
        ],
    },
    {
        "name": "党纪处分决定",
        "doc_type": "处分决定",
        "template": (
            "关于给予{{被处分人}}{{处分种类}}处分的决定\n\n"
            "经审理查明：{{违纪事实}}。\n\n"
            "上述行为违反{{违反条款}}之规定。依据《中国共产党纪律处分条例》{{依据条款}}，"
            "经{{决定机关}}研究决定：\n\n"
            "给予{{被处分人}}{{处分种类}}处分。本决定自作出之日起生效。"
            "如对本处分决定不服，可依照《中国共产党纪律处分条例》相关规定提出申诉。\n\n"
            "{{决定机关}}\n{{日期}}"
        ),
        "fields": [
            {"key": "被处分人", "label": "被处分人", "placeholder": "如：张某某"},
            {"key": "处分种类", "label": "处分种类", "placeholder": "警告/严重警告/撤销党内职务/留党察看/开除党籍"},
            {"key": "违纪事实", "label": "违纪事实", "placeholder": "审理认定的事实"},
            {"key": "违反条款", "label": "违反条款", "placeholder": "如：《条例》第二编分则相关条款"},
            {"key": "依据条款", "label": "依据条款", "placeholder": "如：第X条"},
            {"key": "决定机关", "label": "决定机关", "placeholder": "如：中共某某县纪委"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年10月10日"},
        ],
    },
    {
        "name": "谈话笔录",
        "doc_type": "谈话笔录",
        "template": (
            "谈 话 笔 录\n\n"
            "时间：{{谈话时间}}\n地点：{{谈话地点}}\n"
            "谈话人：{{谈话人}}\n记录人：{{记录人}}\n被谈话人：{{被谈话人}}\n"
            "工作单位及职务：{{单位职务}}\n\n"
            "谈话内容：\n"
            "问：{{问话内容}}\n"
            "答：{{答话内容}}\n\n"
            "（以下空白）/ 共{{页数}}页\n\n"
            "被谈话人签名：{{被谈话人签名}}\n谈话人签名：{{谈话人签名}}\n{{日期}}"
        ),
        "fields": [
            {"key": "谈话时间", "label": "谈话时间", "placeholder": "如：2026年10月10日9时至11时"},
            {"key": "谈话地点", "label": "谈话地点", "placeholder": "如：某某县纪委谈话室"},
            {"key": "谈话人", "label": "谈话人", "placeholder": "如：李某某、王某某"},
            {"key": "记录人", "label": "记录人", "placeholder": "如：赵某某"},
            {"key": "被谈话人", "label": "被谈话人", "placeholder": "如：张某某"},
            {"key": "单位职务", "label": "工作单位及职务", "placeholder": "如：某县住建局局长"},
            {"key": "问话内容", "label": "问话内容", "placeholder": "谈话人提问"},
            {"key": "答话内容", "label": "答话内容", "placeholder": "被谈话人回答（如实记录）"},
            {"key": "页数", "label": "页数", "placeholder": "如：3"},
            {"key": "被谈话人签名", "label": "被谈话人签名", "placeholder": ""},
            {"key": "谈话人签名", "label": "谈话人签名", "placeholder": ""},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年10月10日"},
        ],
    },
    {
        "name": "初步核实工作方案",
        "doc_type": "初核方案",
        "template": (
            "关于{{被反映人}}{{问题摘要}}的初步核实工作方案\n\n"
            "一、初步核实对象\n{{被反映人}}，{{单位职务}}。\n\n"
            "二、反映的主要问题\n{{问题摘要}}。\n\n"
            "三、初核组成人员\n组长：{{核查组组长}}；成员：{{核查组成员}}。\n\n"
            "四、核实方法与步骤\n{{核实方法}}。\n\n"
            "五、时间安排\n{{时间安排}}。\n\n"
            "六、工作要求\n{{工作要求}}。\n\n"
            "承办部门：{{承办部门}}\n{{日期}}"
        ),
        "fields": [
            {"key": "被反映人", "label": "被反映人", "placeholder": "如：张某某"},
            {"key": "单位职务", "label": "单位及职务", "placeholder": "如：某县住建局局长"},
            {"key": "问题摘要", "label": "问题摘要", "placeholder": "如：违规收受礼金问题"},
            {"key": "核查组组长", "label": "核查组组长", "placeholder": "如：李某某"},
            {"key": "核查组成员", "label": "核查组成员", "placeholder": "如：王某某、赵某某"},
            {"key": "核实方法", "label": "核实方法与步骤", "placeholder": "调取资料/谈话了解/查询账目等"},
            {"key": "时间安排", "label": "时间安排", "placeholder": "如：2026年10月11日至10月31日"},
            {"key": "工作要求", "label": "工作要求", "placeholder": "保密要求/依规依纪等"},
            {"key": "承办部门", "label": "承办部门", "placeholder": "如：第二监督检查室"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年10月10日"},
        ],
    },
    {
        "name": "立案审查调查决定",
        "doc_type": "立案决定",
        "template": (
            "关于对{{被审查调查人}}{{问题摘要}}立案审查调查的决定\n\n"
            "{{被审查调查人}}，{{单位职务}}。\n\n"
            "经初步核实，{{被审查调查人}}涉嫌{{问题摘要}}，需要追究{{责任类型}}责任。"
            "依据《中国共产党纪律检查机关监督执纪工作规则》{{依据条款}}，"
            "经{{批准机关}}批准，决定对{{被审查调查人}}{{问题摘要}}问题立案审查调查。\n\n"
            "承办部门：{{承办部门}}\n立案日期：{{立案日期}}\n{{日期}}"
        ),
        "fields": [
            {"key": "被审查调查人", "label": "被审查调查人", "placeholder": "如：张某某"},
            {"key": "单位职务", "label": "单位及职务", "placeholder": "如：某县住建局局长"},
            {"key": "问题摘要", "label": "问题摘要", "placeholder": "如：违规收受管理服务对象礼金"},
            {"key": "责任类型", "label": "责任类型", "placeholder": "如：纪律/法律"},
            {"key": "依据条款", "label": "依据条款", "placeholder": "如：第三十七条"},
            {"key": "批准机关", "label": "批准机关", "placeholder": "如：县纪委常委会"},
            {"key": "承办部门", "label": "承办部门", "placeholder": "如：第二监督检查室"},
            {"key": "立案日期", "label": "立案日期", "placeholder": "如：2026年10月15日"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年10月15日"},
        ],
    },
    {
        "name": "审理报告",
        "doc_type": "审理报告",
        "template": (
            "关于{{被审查人}}{{问题摘要}}的审理报告\n\n"
            "一、案件来源及审理经过\n{{案件来源}}。{{审理经过}}。\n\n"
            "二、被审查人基本情况\n{{被审查人}}，{{单位职务}}。\n\n"
            "三、审查认定的事实\n{{认定事实}}。\n\n"
            "四、定性及依据\n{{定性依据}}。\n\n"
            "五、审理意见\n{{审理意见}}。\n\n"
            "六、涉案财物处理意见\n{{涉案财物处理}}。\n\n"
            "审理室：{{审理部门}}\n{{日期}}"
        ),
        "fields": [
            {"key": "被审查人", "label": "被审查人", "placeholder": "如：张某某"},
            {"key": "单位职务", "label": "单位及职务", "placeholder": "如：某县住建局局长"},
            {"key": "问题摘要", "label": "问题摘要", "placeholder": "如：违规收受礼金问题"},
            {"key": "案件来源", "label": "案件来源", "placeholder": "如：信访举报（编号XF...）"},
            {"key": "审理经过", "label": "审理经过", "placeholder": "受理/审核证据/谈话核实情况"},
            {"key": "认定事实", "label": "审查认定的事实", "placeholder": "经审理查明的事实"},
            {"key": "定性依据", "label": "定性及依据", "placeholder": "违反何种纪律及条款依据"},
            {"key": "审理意见", "label": "审理意见", "placeholder": "如：建议给予党内警告处分"},
            {"key": "涉案财物处理", "label": "涉案财物处理意见", "placeholder": "收缴/退还/随案移送"},
            {"key": "审理部门", "label": "审理部门", "placeholder": "如：县纪委审理室"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年11月10日"},
        ],
    },
    {
        "name": "监察建议书",
        "doc_type": "监察建议",
        "template": (
            "监 察 建 议 书\n\n"
            "{{被建议单位}}：\n\n"
            "在对{{单位简称}}开展监督工作中，发现{{发现问题}}。"
            "依据《中华人民共和国监察法》{{依据条款}}，提出如下监察建议：\n\n"
            "一、{{建议事项一}}；\n二、{{建议事项二}}；\n三、{{建议事项三}}。\n\n"
            "请于{{整改期限}}内将整改落实情况函复我委。\n\n"
            "{{监察机关}}\n{{日期}}"
        ),
        "fields": [
            {"key": "被建议单位", "label": "被建议单位", "placeholder": "如：某县住建局"},
            {"key": "单位简称", "label": "单位简称", "placeholder": "如：你单位"},
            {"key": "发现问题", "label": "发现问题", "placeholder": "如：工程招投标监管存在漏洞"},
            {"key": "依据条款", "label": "依据条款", "placeholder": "如：第四十五条"},
            {"key": "建议事项一", "label": "建议事项一", "placeholder": "如：完善招投标内控制度"},
            {"key": "建议事项二", "label": "建议事项二", "placeholder": "如：加强关键岗位监督"},
            {"key": "建议事项三", "label": "建议事项三", "placeholder": "如：开展警示教育"},
            {"key": "整改期限", "label": "整改期限", "placeholder": "如：收到建议书后60日内"},
            {"key": "监察机关", "label": "监察机关", "placeholder": "如：某某县监察委员会"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年10月20日"},
        ],
    },
    {
        "name": "信访结果反馈函",
        "doc_type": "信访反馈",
        "template": (
            "关于{{反映人}}反映{{问题摘要}}问题的反馈函\n\n"
            "{{反映人}}：\n\n"
            "你于{{反映日期}}反映{{被反映人}}{{问题摘要}}问题的信访件（编号：{{信访编号}}）收悉。"
            "经核查，{{核查结论}}。\n\n"
            "{{处理情况}}。\n\n"
            "感谢你对纪检监察工作的支持。\n\n"
            "{{承办部门}}\n{{日期}}"
        ),
        "fields": [
            {"key": "反映人", "label": "反映人", "placeholder": "如：李先生"},
            {"key": "反映日期", "label": "反映日期", "placeholder": "如：2026年9月1日"},
            {"key": "被反映人", "label": "被反映人", "placeholder": "如：某县住建局张某某"},
            {"key": "问题摘要", "label": "问题摘要", "placeholder": "如：违规收受礼金"},
            {"key": "信访编号", "label": "信访编号", "placeholder": "如：XF20260901001"},
            {"key": "核查结论", "label": "核查结论", "placeholder": "如：反映问题部分属实"},
            {"key": "处理情况", "label": "处理情况", "placeholder": "如：已对张某某立案审查"},
            {"key": "承办部门", "label": "承办部门", "placeholder": "如：某某县纪委信访室"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年10月25日"},
        ],
    },
    # —— 通用公文：各职能部门日常起草用，与审理、办案无关 ——
    {
        "name": "通知",
        "doc_type": "通知",
        "template": (
            "关于{{通知事项}}的通知\n\n"
            "{{主送单位}}：\n\n"
            "{{通知缘由}}。现将有关事项通知如下：\n\n"
            "一、{{事项一}}\n\n"
            "二、{{事项二}}\n\n"
            "三、{{工作要求}}\n\n"
            "{{发文单位}}\n{{日期}}"
        ),
        "fields": [
            {"key": "通知事项", "label": "通知事项", "placeholder": "如：开展季度监督检查工作"},
            {"key": "主送单位", "label": "主送单位", "placeholder": "如：各派驻纪检监察组"},
            {"key": "通知缘由", "label": "缘由与依据", "placeholder": "如：为落实年度监督工作安排"},
            {"key": "事项一", "label": "事项一", "placeholder": "具体安排"},
            {"key": "事项二", "label": "事项二", "placeholder": "具体安排"},
            {"key": "工作要求", "label": "工作要求", "placeholder": "时间、责任、报送要求"},
            {"key": "发文单位", "label": "发文单位（署名）", "placeholder": "如：某某县纪委监委办公室"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年11月30日"},
        ],
    },
    {
        "name": "请示",
        "doc_type": "请示",
        "template": (
            "关于{{请示事项}}的请示\n\n"
            "{{主送单位}}：\n\n"
            "{{请示缘由}}。\n\n"
            "{{请示内容}}。\n\n"
            "妥否，请批示。\n\n"
            "{{发文单位}}\n{{日期}}\n\n"
            "（联系人：{{联系人}}）"
        ),
        "fields": [
            {"key": "请示事项", "label": "请示事项", "placeholder": "一文一事"},
            {"key": "主送单位", "label": "主送单位", "placeholder": "只写一个上级单位"},
            {"key": "请示缘由", "label": "请示缘由", "placeholder": "背景、依据、必要性"},
            {"key": "请示内容", "label": "请示内容", "placeholder": "拟采取的做法与需批准的事项"},
            {"key": "联系人", "label": "联系人", "placeholder": "姓名与电话"},
            {"key": "发文单位", "label": "发文单位（署名）", "placeholder": "如：某某县纪委监委办公室"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年11月30日"},
        ],
    },
    {
        "name": "工作报告",
        "doc_type": "报告",
        "template": (
            "关于{{报告事项}}的报告\n\n"
            "{{主送单位}}：\n\n"
            "现将{{报告事项}}有关情况报告如下：\n\n"
            "一、基本情况\n{{基本情况}}\n\n"
            "二、主要做法与成效\n{{主要做法}}\n\n"
            "三、存在的问题\n{{存在问题}}\n\n"
            "四、下一步工作\n{{下一步工作}}\n\n"
            "特此报告。\n\n"
            "{{发文单位}}\n{{日期}}"
        ),
        "fields": [
            {"key": "报告事项", "label": "报告事项", "placeholder": "如：第四季度监督工作"},
            {"key": "主送单位", "label": "主送单位", "placeholder": "如：县纪委常委会"},
            {"key": "基本情况", "label": "基本情况", "placeholder": "时间、范围、数据"},
            {"key": "主要做法", "label": "主要做法与成效", "placeholder": "只写已完成的事项"},
            {"key": "存在问题", "label": "存在的问题", "placeholder": "问题与原因"},
            {"key": "下一步工作", "label": "下一步工作", "placeholder": "措施与时限"},
            {"key": "发文单位", "label": "发文单位（署名）", "placeholder": "如：某某县纪委监委办公室"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年11月30日"},
        ],
    },
    {
        "name": "函",
        "doc_type": "函",
        "template": (
            "关于{{事由}}的函\n\n"
            "{{主送单位}}：\n\n"
            "{{去函缘由}}。\n\n"
            "{{商请事项}}。\n\n"
            "请予支持，并于{{回复期限}}前函复。\n\n"
            "{{发文单位}}\n{{日期}}\n\n"
            "（联系人：{{联系人}}）"
        ),
        "fields": [
            {"key": "事由", "label": "事由", "placeholder": "如：商请协助提供有关资料"},
            {"key": "主送单位", "label": "主送单位", "placeholder": "如：某某局"},
            {"key": "去函缘由", "label": "去函缘由", "placeholder": "工作背景与依据"},
            {"key": "商请事项", "label": "商请 / 答复事项", "placeholder": "需要对方办理或告知的内容"},
            {"key": "回复期限", "label": "回复期限", "placeholder": "如：12月10日"},
            {"key": "联系人", "label": "联系人", "placeholder": "姓名与电话"},
            {"key": "发文单位", "label": "发文单位（署名）", "placeholder": "如：某某县纪委监委办公室"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年11月30日"},
        ],
    },
    {
        "name": "会议纪要",
        "doc_type": "纪要",
        "template": (
            "{{会议名称}}纪要\n\n"
            "时间：{{会议时间}}\n地点：{{会议地点}}\n主持人：{{主持人}}\n出席：{{出席人员}}\n记录：{{记录人}}\n\n"
            "一、会议内容\n{{会议内容}}\n\n"
            "二、议定事项\n{{议定事项}}\n\n"
            "三、责任分工\n{{责任分工}}"
        ),
        "fields": [
            {"key": "会议名称", "label": "会议名称", "placeholder": "如：第三监督检查室室务会议"},
            {"key": "会议时间", "label": "会议时间", "placeholder": "如：2026年11月30日"},
            {"key": "会议地点", "label": "会议地点", "placeholder": "如：302会议室"},
            {"key": "主持人", "label": "主持人", "placeholder": "姓名职务"},
            {"key": "出席人员", "label": "出席人员", "placeholder": "姓名，用顿号分隔"},
            {"key": "记录人", "label": "记录人", "placeholder": "姓名"},
            {"key": "会议内容", "label": "会议内容", "placeholder": "发言与讨论要点"},
            {"key": "议定事项", "label": "议定事项", "placeholder": "逐条列出"},
            {"key": "责任分工", "label": "责任分工", "placeholder": "事项、责任人、时限"},
        ],
    },
    {
        "name": "监督检查情况报告",
        "doc_type": "监督检查报告",
        "template": (
            "关于{{检查对象}}{{检查主题}}监督检查情况的报告\n\n"
            "{{主送单位}}：\n\n"
            "根据工作安排，{{检查时间}}，{{承办部门}}对{{检查对象}}{{检查主题}}情况开展监督检查。现将有关情况报告如下：\n\n"
            "一、检查基本情况\n{{检查方式}}\n\n"
            "二、发现的主要问题\n{{发现问题}}\n\n"
            "三、问题线索处置建议\n{{处置建议}}\n\n"
            "四、整改意见\n{{整改意见}}\n\n"
            "{{承办部门}}\n{{日期}}"
        ),
        "fields": [
            {"key": "检查对象", "label": "检查对象", "placeholder": "如：某某镇"},
            {"key": "检查主题", "label": "检查主题", "placeholder": "如：惠民补贴资金管理使用"},
            {"key": "主送单位", "label": "主送单位", "placeholder": "如：县纪委常委会"},
            {"key": "检查时间", "label": "检查时间", "placeholder": "如：2026年11月10日至20日"},
            {"key": "承办部门", "label": "承办部门", "placeholder": "如：第一监督检查室"},
            {"key": "检查方式", "label": "检查方式与范围", "placeholder": "查阅资料、走访、抽查数量"},
            {"key": "发现问题", "label": "发现的主要问题", "placeholder": "逐条写明事实、数据"},
            {"key": "处置建议", "label": "问题线索处置建议", "placeholder": "没有写“无”"},
            {"key": "整改意见", "label": "整改意见", "placeholder": "措施与时限"},
            {"key": "日期", "label": "成文日期", "placeholder": "如：2026年11月30日"},
        ],
    },
]


def _seed_verify_rules(db):
    """预置权威纪检文书质检规则（幂等：仅当库为空时写入）。

    覆盖：规范表述 / 绝对化 / 敏感规范词 / 政治表述 / 数字金额 / 上下文。
    接管原 verify.py 中硬编码的 SPOKEN_WORDS / ABSOLUTE_WORDS / SENSITIVE_TIPS，
    改为数据驱动，业务人员可在界面增删、开关、改建议。
    """
    if db.query(VerifyRule).count() > 0:
        return
    R = []
    add = lambda cat, level, term, sug, rx=False: R.append(
        VerifyRule(category=cat, level=level, term=term, suggestion=sug,
                   is_regex=rx, enabled=True, builtin=True))

    # 规范表述（口语化 / 不确定 / 笼统）
    add("规范表述", "warn", "打架", "规范表述建议：'殴打他人'")
    add("规范表述", "warn", "抓了", "口语化表述，建议改为'被查获/被采取强制措施'")
    add("规范表述", "warn", "交代", "建议使用'供述/陈述'")
    add("规范表述", "warn", "很有钱", "口语化表述，建议核实并写明具体财产状况")
    add("规范表述", "warn", "据说", "传闻性表述，应写明证据来源或删除")
    add("规范表述", "warn", "好像是", "不确定表述，应核实后写明认定事实")
    add("规范表述", "warn", "大概", "模糊数量表述，应核实准确数字")
    add("规范表述", "warn", "情况属实", "建议写明查证认定的具体事实，避免笼统下结论")
    add("规范表述", "info", "违法", "注意区分'违纪/违法/犯罪'表述，须与认定口径一致")
    add("规范表述", "info", "贪污", "涉嫌罪名表述应与司法机关认定口径一致")

    # 绝对化表述
    add("绝对化表述", "info", "一定", "绝对化表述，建议注明依据或使用'可能/经查'")
    add("绝对化表述", "info", "肯定", "绝对化表述，建议注明依据")
    add("绝对化表述", "info", "肯定是", "绝对化表述，建议注明依据")

    # 敏感规范词（旧称 / 涉罪口径）
    add("敏感规范词", "info", "涉嫌犯罪", "涉及涉罪表述，建议与司法机关移送材料核对口径")
    add("敏感规范词", "info", "双规", "规范表述为'留置'（《监察法》施行后）")
    add("敏感规范词", "info", "两规", "规范表述为'留置'（《监察法》施行后）")

    # 政治表述（规范公文用语）
    add("政治表述", "warn", "四风", "规范表述为'形式主义、官僚主义、享乐主义和奢靡之风'")
    add("政治表述", "warn", "一岗双责", "建议写明具体责任内容")
    add("政治表述", "warn", "主体责任", "规范表述为'全面从严治党主体责任'")
    add("政治表述", "warn", "四种形态", "规范表述为'监督执纪\"四种形态\"'")

    # 数字金额规范（正则；"截止→截至"已由 proofread 模块覆盖，规则库不再重复）
    add("数字金额规范", "warn", r"\d+(?:\.\d+)?\s*万(?!\s*元)", "金额表述建议补全为「X万元」", rx=True)

    # 上下文规则（确定性，与一键修正同源）
    add("上下文", "warn", r"必需(?![品物费经])", "后接动词「必需」改为「必须」", rx=True)
    add("上下文", "warn", r"处于(?=(警告|严重警告|记过|记大过|降级|撤职|开除|留置))", "处分表述「处于」改为「处以」", rx=True)
    add("上下文", "warn", r"反应(?=(情况|问题|意见|线索|诉求|群众|举报|反映))", "报送表述「反应」改为「反映」", rx=True)
    add("上下文", "warn", r"权利(?=(机关|部门|行使|滥用|公))", "公权表述「权利」改为「权力」", rx=True)
    add("上下文", "warn", r"(做|办|搞|干|说|写|执行|完成|处理|改|查|看|听|学|研究|抓)的(很|较|不|非常|十分|更|还|多|好|快|出|差)", "动词后程度补语「的」改为「得」", rx=True)
    add("上下文", "warn", r"做出(?=了?决定|了?处理|了?处分)", "公文常用'作出'而非'做出'", rx=True)

    db.add_all(R)
    db.commit()


def _demo_owner(db):
    """工具演示数据的归属：演示部门（审查调查室）及其演示账号；部门未建时返回 (None, None)。"""
    from app.models import Department
    from app.tenancy import DEMO_DEPT
    dept = db.query(Department).filter(Department.code == DEMO_DEPT).first()
    if dept is None:
        return None, None
    u = db.query(User).filter(User.dept_id == dept.id, User.role != "admin").order_by(User.id).first()
    return dept.id, (u.id if u else None)


def run(db):
    """平台共享内容（文书模板、法规库、校验规则、报告语料）+ 工具演示数据（归演示部门）。须在部门建好后调用。"""
    demo_dept, demo_user = _demo_owner(db)

    # 文书模板库：按名幂等补齐（老库只有 2 条时也能补齐新增模板，不重复插入）
    _have = {t.name for t in db.query(DocumentTemplate).all()}
    _new = [DocumentTemplate(name=t["name"], doc_type=t["doc_type"],
                             template=t["template"], fields=t["fields"])
            for t in TEMPLATES if t["name"] not in _have]
    if _new:
        db.add_all(_new)
        db.commit()

    from app.models import Regulation
    if db.query(Regulation).count() == 0:
        # 顶层 *.txt：演示节选语料
        files = sorted(settings.CORPUS_DIR.glob("*.txt"))
        # official/ 子目录：正式全文（此前因 glob 不递归被漏导，现一并入库并标记只读）
        official_dir = settings.CORPUS_DIR / "official"
        if official_dir.exists():
            files += sorted(official_dir.glob("*.txt"))
        for f in files:
            is_official = f.parent.name == "official"
            try:
                text = f.read_text(encoding="utf-8")
                src = (f"正式文档原件（演示语料）｜{f.name}" if is_official
                       else "公开文本（演示语料）")
                rag_ingest.ingest(db, text, source=src)
                if is_official:
                    title = text.strip().splitlines()[0].split("|")[0].strip()
                    reg = (db.query(Regulation).filter(Regulation.title == title)
                           .order_by(Regulation.id.desc()).first())
                    if reg and not reg.is_official:
                        reg.is_official = True
                        db.commit()
            except ValueError:
                pass

    # ---- 工具演示数据（档案 / 流水 / 录音）：归演示部门，其他部门看不到 ----
    if db.query(Archive).count() == 0:
        _samples = [
            ("DA202601010001", "关于给予张某党内警告处分的决定", "县纪委", "案件档案",
             "经查，张某违反廉洁纪律，收受管理服务对象礼金人民币伍万元。依据《中国共产党纪律处分条例》相关规定，经研究决定给予张某党内警告处分。", "已归档"),
            ("DA202601010002", "某单位2025年度党风廉政建设工作总结", "党风室", "文书档案",
             "2025年度，我单位严格落实全面从严治党主体责任，深入开展党风廉政教育，持续纠治四风，全年未发生重大违纪问题。", "已入库"),
            ("DA202601010003", "财务内控制度与大额支出审批台账（节选）", "财务科", "财务档案",
             "大额支出须集体研究并附会议记录；单笔超过五万元支出由班子会审批，严禁拆分报销。", "待编目"),
        ]
        for no, title, source, cat, text, st in _samples:
            db.add(Archive(archive_no=no, title=title, source=source, category=cat,
                           ocr_text=text, page_count=1, char_count=len(text),
                           status=st, file_name="", file_type="", uploaded_by=demo_user, dept_id=demo_dept))
        db.commit()

    # ---- 银行流水 / 语音转录 演示数据（此前无 seed，首屏为空）----
    if db.query(BankStatement).count() == 0:
        bank = BankStatement(
            filename="对公账户流水_某县城投_2026Q1.xlsx",
            account_name="某县城建投资有限公司·对公账户",
            row_count=5, dup_count=1,
            total_in=1280000.0, total_out=965000.0,
            cleaned=[
                {"date": "2026-01-08", "desc": "收到财政拨付款", "counterparty": "县财政局", "amount": 600000.0, "direction": "in"},
                {"date": "2026-02-14", "desc": "支付工程款", "counterparty": "某建筑工程有限公司", "amount": 480000.0, "direction": "out"},
                {"date": "2026-03-02", "desc": "备用金转入", "counterparty": "法人账户", "amount": 200000.0, "direction": "in"},
                {"date": "2026-03-19", "desc": "向关联个人转出", "counterparty": "刘某某（个人）", "amount": 185000.0, "direction": "out"},
                {"date": "2026-03-19", "desc": "向关联个人转出（重复记账）", "counterparty": "刘某某（个人）", "amount": 185000.0, "direction": "out"},
            ],
            analysis={
                "summary": "本期对公账户流入 128.0 万元、流出 96.5 万元；发现 1 笔关联方个人大额转出、1 笔疑似重复记账。",
                "risk_points": [
                    {"type": "关联方交易", "level": "高",
                     "desc": "向个人账户刘某某转出 18.5 万元，对方为被反映人关联人，建议核查资金来源与用途"},
                    {"type": "重复记账", "level": "中",
                     "desc": "2026-03-19 同一笔 18.5 万元转出出现两次，疑为拆分或重复记账"},
                ],
            },
            created_by=demo_user, dept_id=demo_dept,
        )
        db.add(bank)
        db.commit()

    if db.query(Transcript).count() == 0:
        segs = [
            {"start": 0.0, "end": 14.0, "text": "问：请说明你单位津补贴发放的具体项目和依据。"},
            {"start": 14.0, "end": 36.0, "text": "答：我们按上级文件设立了几项补贴，但具体审批台账现在不太齐全。"},
            {"start": 36.0, "end": 58.0, "text": "问：是否存在超范围、超标准发放的情况？"},
            {"start": 58.0, "end": 82.0, "text": "答：这个……个别项目可能标准偏高，我们回去再核实。"},
        ]
        transcript = Transcript(
            filename="谈话录音_赵某某_津补贴_20260815.wav",
            duration_s=82.0, language="zh", status="完成",
            segments=segs, text="\n".join(s["text"] for s in segs),
            audio_path="", created_by=demo_user, dept_id=demo_dept,
        )
        db.add(transcript)
        db.commit()

    # ---- 文书质检规则库（权威纪检术语，数据驱动，业务可编辑）----
    _seed_verify_rules(db)

    # ---- 历史报告库演示语料（与 CTAS 同源，见 app/seed_historical.py）----
    from app import seed_historical
    seed_historical.run(db, operator_id=1)
