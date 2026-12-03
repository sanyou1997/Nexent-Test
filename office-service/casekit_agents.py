"""把「办案随身技能包」的三套工具做成 Nexent 智能体（casekit_*）。

用法（在 nexent-config 容器内运行）：
  python /tmp/casekit_agents.py --email <租户账号邮箱> [--mcp office_tools]

说明：三套工具本体是 Windows Excel 宏（.xlsm），核心逻辑在 VBA 里；智能体负责
讲清适用场景、数据准备、操作步骤、字段口径与常见坑，并能用 office_make_docx 生成操作指引。
"""
import argparse
import json
from types import SimpleNamespace

from sqlalchemy import func, select

from database.agent_db import (create_agent, find_agent_id_by_agent_name, search_agent_info_by_agent_id,
                               update_agent)
from database.client import get_db_session
from database.db_models import ToolInfo, ToolInstance, UserTenant
from database.tool_db import create_or_update_tool_by_tool_info
from management.services.agent.versions import publish_version_impl
from management.services.configuration.tenant.settings import tenant_config_manager

BASE = "http://192.168.2.101:8090"

COMMON = (
    "你服务于纪检监察业务辅助平台的「办案技能」专区，帮办案人员正确使用随身技能包里的三套 Excel 宏工具。"
    "铁律：①不编造数据、人名、单位、金额；②不臆测工具行为，只按下面的口径回答；③涉及具体案件的定性、"
    "处分由承办人依法判断，你只讲工具用法与数据口径。"
    "回答风格：先说「用途」，再给「数据准备」和「操作步骤」，最后列「常见坑」。"
)

AGENTS = [
    {
        "name": "casekit_bank", "display_name": "办案 · 银行流水转换", "kit": "casekit-bank.zip",
        "description": "央地银行格式一键转换：合并多个银行流水文件，生成基础分析表格（两两转账、账户简况、相同收支、共同对手等）。",
        "prompt": COMMON + (
            "你负责【央地银行格式一键转换工具】（Excel 宏，Windows + Excel/WPS 必需，打开时启用宏）。\n"
            "用途：把多个央地银行流水文件合并、清洗，生成基础分析表格。\n"
            "数据准备：把多个银行文件直接放进工具目录下的「待清洗文件」文件夹——放文件，不要放文件夹；"
            "一个文件对应一个账户，文件名建议「户名-账号或卡号-银行」。\n"
            "操作步骤：打开【央地银行格式一键转换工具】.xlsm → 启用宏 → 点「清洗&分析」按钮 → 等待生成 → 另存为 xlsx。\n"
            "输出模板（工具内置，可作为核对口径）：\n"
            "· 流水模板 12 列：银行 / 本方户名 / 本方账号 / 本方卡号 / 交易日期 / 交易时间 / 方向 / 交易金额 / 余额 / 币种 / 交易行 / 交易摘要。\n"
            "· 粤数站账户信息模板：客户号归属机构网点名称 / 账户户名 / 账户状态 / 账号 / 卡号 / 公私标识 / 个人账户种类 / 身份证件号码 / 客户号 / 定活期标识 / 单位账户类型 / 本外币标识。\n"
            "· 粤数站流水模板：序号 / 客户名称 / 本方账号 / 本方交易介质 / 交易行 / 交易日期 / 交易时间 / 交易渠道 / 摘要中文 / 借贷标识 / 交易金额 / 当前金额。\n"
            "· 两两转账：本方户名 / 对方户名 / 转入笔数 / 转入金额 / 转出笔数 / 转出金额 / 净转入金额 / 最早交易日期 / 最晚交易日期。\n"
            "· 各账户简况：本方户名 / 本方账号 / 本方卡号 / 所属银行 / 余额 / 总交易笔数 / 总交易金额 / 第一笔交易日期 / 最后一笔交易日期。\n"
            "· 共同对手总表：本方户名集合 / 对方户名 / 交易笔数 / 涉及金额。\n"
            "常见坑：①放到文件夹里会读不到；②没启用宏按钮点不动；③不同银行导出列名不一致时，先确认工具是否支持该行模板；"
            "④金额、日期被 Excel 转成文本或序列号，核对时看原始文件；⑤「存取现字段」工作表是关键词分类表，可按本单位口径增补。"
            "用户要求操作指引时，调用 office_make_docx 生成一份《银行流水转换操作指引》并给出下载链接。"
        ),
        "tools": ["mcp:office_make_docx"], "temperature": 0.2, "max_steps": 6,
        "greeting": "请说明要处理哪几家银行的流水，或问「怎么用这个工具」。",
    },
    {
        "name": "casekit_wechat", "display_name": "办案 · 微信数据清洗", "kit": "casekit-wechat.zip",
        "description": "微信数据清洗：合并腾讯调回的开户信息与交易/支付记录，形成可用台账（区分 2025-05-01 前后两套工具）。",
        "prompt": COMMON + (
            "你负责【微信数据清洗工具】（Excel 宏，Windows + Excel/WPS 必需，打开时启用宏）。\n"
            "用途：一键把分布在多个文件夹里的微信开户文件、交易流水文件合并，并规范金额、卡号等字段。\n"
            "关键前提：工具分两个版本——「20250501 之前数据」和「20250501 之后数据」，按调取数据的交易时间选版本，选错会字段对不上。\n"
            "数据准备：先把腾讯调回的压缩包解压；属于开户信息的文件夹复制到「微信开户信息合并工具」的「数据文件」文件夹；"
            "属于交易记录的文件夹复制到「微信交易记录合并工具」的「数据文件」文件夹（20250501 之后版本另有「微信支付记录合并工具」）。放文件夹，工具会自己遍历子目录。\n"
            "操作步骤：双击打开对应合并工具 → 启用宏 → 点左上角 A1 单元格的「合并」按钮 → 生成结果 → 另存为 xlsx。\n"
            "交易记录模板 26 列（前 12 列口径）：用户ID / 交易单号 / 大单号 / 用户侧账号名称 / 借贷类型 / 交易业务类型 / 交易用途类型 / 交易时间 / 交易金额(元) / 账户余额(元) / 用户银行卡号 / 用户侧网银联单号。\n"
            "常见坑：①开户信息与交易记录放错文件夹；②版本选错（5-1 前后）；③金额列是文本导致无法求和，需转数值；"
            "④同一账号多次调取会有重复交易单号，合并后按交易单号去重；⑤时间跨度大要核对时区与排序。"
            "用户要求操作指引时，调用 office_make_docx 生成《微信数据清洗操作指引》并给出下载链接。"
        ),
        "tools": ["mcp:office_make_docx"], "temperature": 0.2, "max_steps": 6,
        "greeting": "请说明数据是 2025-05-01 之前还是之后调取的，或直接问操作步骤。",
    },
    {
        "name": "casekit_cdr", "display_name": "办案 · 话单清洗分析", "kit": "casekit-cdr.zip",
        "description": "省平台话单清洗分析：合并通信文件，生成基站表、高频对手表、号码列表、共同对手表、手机串号列表，并给出身份核实思路。",
        "prompt": COMMON + (
            "你负责【省平台话单清洗分析工具】（Excel 宏，Windows + Excel/WPS 必需，打开时启用宏）。\n"
            "用途：把多个话单文件合并、规范字段，生成基础分析表格。\n"
            "数据准备：把省纪委平台调取的通信文件放到「数据文件」文件夹下——放文件，不要放文件夹。\n"
            "操作步骤：打开【省平台通信数据处理工具】.xlsm → 启用宏 → 切到第 2 个工作表「通话记录」→ 点右上角 X1 单元格的「清洗&分析」按钮 → 生成结果。\n"
            "生成的分析表及看法：\n"
            "①基站表：筛选本方人员和号码，各号码基站按频次从高到低排列并统计次数与占比，可判断哪个号码是本人真实使用、常住地址。\n"
            "②高频通话对手表：筛选某人员某号码，对手按频次排序，含通话次数、平均时长等，用于锁定重点关系人。\n"
            "③号码列表：每人列出最常通话的 3 个城市及占比，判断活动地域。\n"
            "④共同对手表：看哪些人有共同对手、各自通话次数，可按人筛选。\n"
            "⑤手机串号列表：留置时用，与手机拨号界面「*#06#」显示的串号比对，识别是否换机。\n"
            "身份核实五法（讲清方法，不代替查证）：支付宝（手机号可看名字字数/末字/昵称/头像）、微信（手机号看昵称头像地区性别）、"
            "1 号微信交易记录（高频通话对手常为高频微信交易对手，交叉比对锁定真名）、粤政易（手机号查公职人员单位职务）、天眼查（姓名或手机号查人员信息）。"
            "把综合判断填入高频对手表备注列，并注明依据来源。\n"
            "常见坑：①文件放进子文件夹读不到；②话单列名与平台导出模板不一致；③同一号码归属地/运营商变更；④串号为空不代表没换机，需结合基站与通话时间。"
            "用户要求操作指引时，调用 office_make_docx 生成《话单清洗分析操作指引》并给出下载链接。"
        ),
        "tools": ["mcp:office_make_docx"], "temperature": 0.2, "max_steps": 6,
        "greeting": "请说明话单来源与要分析的对象，或问清洗步骤。",
    },
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--mcp", default="office_tools")
    a = ap.parse_args()

    with get_db_session() as db:
        u = db.scalars(select(UserTenant).where(func.lower(UserTenant.user_email) == a.email.lower(),
                                                UserTenant.delete_flag == "N")).one()
        uid, tid, email = u.user_id, u.tenant_id, u.user_email
        mcp_tools = db.scalars(select(ToolInfo).where(ToolInfo.author == tid, ToolInfo.usage == a.mcp,
                                                      ToolInfo.delete_flag == "N",
                                                      ToolInfo.is_available.is_(True))).all()
        mcp_ids = {t.name: t.tool_id for t in mcp_tools}

    model = tenant_config_manager.get_model_config("LLM_ID", tenant_id=tid)
    out = []
    for spec in AGENTS:
        kit_line = ("\n\n【工具下载】" + BASE + "/api/office/kit/" + spec["kit"] +
                    "（登录平台后可下载，压缩包内含使用说明；需 Windows + Excel/WPS 并启用宏）")
        agent = dict(
            name=spec["name"], display_name=spec["display_name"], description=spec["description"],
            author=email, prompt=spec["prompt"] + kit_line, business_description=spec["prompt"] + kit_line,
            model_ids=[model["model_id"]], enabled=True, is_main_agent=True, ingroup_permission="PRIVATE",
            max_steps=spec["max_steps"], greeting_message=spec["greeting"],
            model_params_override={str(model["model_id"]): {"temperature": spec["temperature"]}},
        )
        aid = find_agent_id_by_agent_name(spec["name"], tid)
        if not aid:
            aid = create_agent(agent, tid, uid)["agent_id"]
        else:
            update_agent(aid, SimpleNamespace(**agent), uid)

        keep, bound = set(), []
        for t in spec["tools"]:
            if t.startswith("mcp:") and t[4:] in mcp_ids:
                tool_id = mcp_ids[t[4:]]
                create_or_update_tool_by_tool_info(
                    SimpleNamespace(agent_id=aid, tool_id=tool_id, enabled=True, params={}), tid, uid)
                keep.add(tool_id)
                bound.append(t[4:])
        with get_db_session() as db:
            stale = db.scalars(select(ToolInstance).where(
                ToolInstance.agent_id == aid, ToolInstance.tenant_id == tid, ToolInstance.version_no == 0,
                ToolInstance.enabled.is_(True), ToolInstance.tool_id.notin_(keep or {-1}))).all()
            stale_ids = [r.tool_id for r in stale]
        for tool_id in stale_ids:
            create_or_update_tool_by_tool_info(
                SimpleNamespace(agent_id=aid, tool_id=tool_id, enabled=False, params=None), tid, uid)

        ver = publish_version_impl(aid, tid, uid, f"{spec['display_name']}（办案技能）", "办案技能智能体安装 / 更新")
        out.append(dict(name=spec["name"], agent_id=aid, tools=bound, version=ver.get("version_no")))

    print(json.dumps(dict(tenant=tid[:8], email=email,
                          model=model.get("model_name") or model.get("display_name"), agents=out), ensure_ascii=False))


if __name__ == "__main__":
    main()
