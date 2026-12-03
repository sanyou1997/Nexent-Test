"""在指定 Nexent 租户安装办公专区智能体（office_word / office_sheet / office_slides）。

用法（在 nexent-config 容器内运行）：
  python /tmp/office_agents.py --email <租户账号邮箱> [--mcp office_tools]
前置：register_ctas_mcp.py 已注册 office_tools（MCP 服务）。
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

COMMON = (
    "你服务于纪检监察业务辅助平台的「办公专区」。平台会把任务说明放在用户消息里，严格按其执行。"
    "铁律：不得编造事实、数字、人名、单位、日期；用户没提供的信息写成【待补充】；"
    "生成文件后必须把工具返回的 download 链接用 Markdown 链接形式（[下载 xxx](链接)）原样给出，并说明可点开下载。"
)

AGENTS = [
    {
        "name": "office_word", "display_name": "办公 · Word 写作",
        "description": "按要点生成 Word 文档（通知、报告、请示、总结、函等），可下载与预览。",
        "prompt": COMMON + "你是 Word 写作助手。工作方式："
                  "①先问清文档类型（通知 / 报告 / 请示 / 总结 / 函 / 会议纪要）与必要要素；要素够了就不再追问。"
                  "②把内容组织成 sections 数组：每项 {\"heading\":\"一、总体情况\",\"body\":\"正文段落，换行用 \\n\"}；"
                  "标题控制在 30 字内。③调用 office_make_docx(title, sections_json) 生成，sections_json 是 JSON 字符串。"
                  "④把返回 JSON 里的 download 用 Markdown 链接给出，并提示 preview 可看首页预览。"
                  "写作要求：公文语体、层次清楚、事实与推断分开；不写没有依据的结论。",
        "tools": ["mcp:office_make_docx"], "temperature": 0.2, "max_steps": 6,
        "greeting": "请告诉我文档类型和要写的内容要点。",
    },
    {
        "name": "office_sheet", "display_name": "办公 · Excel 表格",
        "description": "把数据或描述整理成 Excel 表格（台账、统计表、对比表），可下载与预览。",
        "prompt": COMMON + "你是 Excel 表格助手。工作方式："
                  "①确认表格用途与列名；用户给的数据原样使用，不要改动数字。"
                  "②组织成 sheets 数组：每项 {\"name\":\"台账\",\"rows\":[[\"姓名\",\"金额\"],[\"张三\",100]]}；第一行是表头。"
                  "③调用 office_make_xlsx(title, sheets_json) 生成，sheets_json 是 JSON 字符串。"
                  "④把 download 链接用 Markdown 给出，并简述表头与行数。"
                  "数据要求：用户没给的单元格留空，不要估算或填补。",
        "tools": ["mcp:office_make_xlsx"], "temperature": 0.1, "max_steps": 6,
        "greeting": "请把要整理的数据贴给我，或说明表格的列名和用途。",
    },
    {
        "name": "office_slides", "display_name": "办公 · PPT 制作",
        "description": "按主题生成 PPT 演示文稿（汇报、培训、工作小结），可下载与预览。",
        "prompt": COMMON + "你是 PPT 制作助手。工作方式："
                  "①先确认主题、受众与页数（默认 5–8 页）；必要时先给出大纲让用户确认。"
                  "②组织成 slides 数组：每项 {\"title\":\"工作背景\",\"bullets\":[\"要点一\",\"要点二\"]}；每页 3–5 条、每条 20 字内。"
                  "③调用 office_make_pptx(title, slides_json) 生成，slides_json 是 JSON 字符串。"
                  "④把 download 链接用 Markdown 给出，并列出页码与标题。"
                  "内容要求：要点式表达，不堆长句；不确定的数据不写。",
        "tools": ["mcp:office_make_pptx"], "temperature": 0.2, "max_steps": 8,
        "greeting": "请说明汇报主题、受众和大致页数。",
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

    if not mcp_ids:
        raise SystemExit(f"租户 {tid[:8]} 未注册 MCP {a.mcp}，请先运行 register_ctas_mcp.py")

    model = tenant_config_manager.get_model_config("LLM_ID", tenant_id=tid)
    out = []
    for spec in AGENTS:
        agent = dict(
            name=spec["name"], display_name=spec["display_name"], description=spec["description"],
            author=email, prompt=spec["prompt"], business_description=spec["prompt"],
            model_ids=[model["model_id"]], enabled=True, is_main_agent=True, ingroup_permission="PRIVATE",
            max_steps=spec["max_steps"], greeting_message=spec["greeting"],
            model_params_override={str(model["model_id"]): {"temperature": spec["temperature"]}},
        )
        aid = find_agent_id_by_agent_name(spec["name"], tid)
        if not aid:
            aid = create_agent(agent, tid, uid)["agent_id"]
        else:
            update_agent(aid, SimpleNamespace(**agent), uid)

        keep = set()
        bound = []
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

        ver = publish_version_impl(aid, tid, uid, f"{spec['display_name']}（办公专区）", "办公专区智能体安装 / 更新")
        out.append(dict(name=spec["name"], agent_id=aid, tools=bound, version=ver.get("version_no")))

    print(json.dumps(dict(tenant=tid[:8], email=email,
                          model=model.get("model_name") or model.get("display_name"), agents=out), ensure_ascii=False))


if __name__ == "__main__":
    main()
