"""全部 Nexent 租户 × 全部智能体的可用性检查（在平台容器内运行，不需要各部门有登录账号）。

用平台记录的接入配置逐个租户（平台租户 + 每个启用的部门，按部门开通的租户）列出智能体，
核对 11 个场景智能体都已安装、已发布可用，再逐个发一句简单提问，确认能返回回答。
运维另装的智能体（如 office_*）在列表里的也一并调用。

用法：docker exec -w /app ctas python agents_check.py      （或 sh scripts/agents_check.sh）
会真实调用智能体（每个租户 11 次左右，产生少量模型用量和 Nexent 会话记录，不登记到平台的会话列表）。
"""
import concurrent.futures as cf
import re
import sys
import time

from app import nexent_client as nx
from app.database import SessionLocal
from app.models import Department

# install_scene_agents.py 安装的场景智能体（每个租户都应有）
EXPECTED = [
    "ctas_extract", "ctas_writer", "ctas_law_qa", "ctas_analyst", "ctas_doc_assistant", "ctas_data_assistant",
    "casekit_skillpack", "ctas_ocr_assistant", "ctas_asr_assistant", "ctas_office", "ctas_edu_writer",
]
QUESTION = "请用一句话说明你能帮我做什么。不要调用任何工具。"
# 每个租户再走一次「知识库检索 + MCP 取条文」：确认本租户的法规库与部门级 MCP 都通
LAW_AGENT, LAW_QUESTION = "ctas_law_qa", "党员违规收受礼品礼金，依据哪一条处分？请给出法规名称和条号。"
LAW_RE = re.compile(r"第[一二三四五六七八九十百零]+条")
PAR = 6


def tenants() -> list[tuple[str, dict]]:
    base = nx.load_settings()
    db = SessionLocal()
    try:
        out, seen = [], set()
        for d in db.query(Department).filter(Department.enabled.is_(True)).order_by(Department.sort, Department.id).all():
            cfg = nx.settings_for_dept(d.id, bool(d.is_system), base)
            ref = cfg["tenant_ref"]
            if ref in seen:          # 共享租户模式下各部门是同一个租户，只测一次
                continue
            seen.add(ref)
            out.append(("平台租户（" + d.name + "）" if ref == nx.PLATFORM else d.name, cfg))
        return out
    finally:
        db.close()


def main() -> int:
    t0 = time.monotonic()
    rows = tenants()
    jobs, problems = [], []
    print(f"租户模式：{nx.load_settings().get('tenant_mode') or 'shared'}；共 {len(rows)} 个租户", flush=True)
    for name, cfg in rows:
        if not nx.is_ready(cfg):
            problems.append(f"{name}：{cfg.get('not_ready_reason') or 'Nexent 未配置'}")
            print(f"✗ {name}：租户未开通", flush=True)
            continue
        try:
            agents = nx.list_agents(cfg)
        except Exception as e:
            problems.append(f"{name}：列智能体失败 {type(e).__name__}: {str(e)[:120]}")
            print(f"✗ {name}：列智能体失败", flush=True)
            continue
        names = {a["name"]: a for a in agents}
        missing = [n for n in EXPECTED if n not in names]
        unavailable = [n for n, a in names.items() if not a.get("available", True)]
        for n in missing:
            problems.append(f"{name}：缺少智能体 {n}")
        for n in unavailable:
            problems.append(f"{name}：智能体 {n} 不可用（未发布或模型不可用）")
        print(f"  {name}：{len(names)} 个智能体" + (f"；缺 {missing}" if missing else "")
              + (f"；不可用 {unavailable}" if unavailable else ""), flush=True)
        jobs += [(name, cfg, n, QUESTION) for n in names if n not in unavailable]
        if LAW_AGENT in names and LAW_AGENT not in unavailable:
            jobs.append((name, cfg, LAW_AGENT + "（法规库 + 取条文）", LAW_QUESTION))

    def one(j):
        name, cfg, agent, q = j
        t = time.monotonic()
        r = nx.run_agent(cfg, agent.split("（")[0], q, timeout=240)
        if q is LAW_QUESTION and not r.get("error") and not LAW_RE.search(r.get("text") or ""):
            r = {**r, "error": "回答里没有引用条款（法规库或取条文工具可能不通）"}
        return name, agent, r, round(time.monotonic() - t, 1)

    by_tenant: dict[str, list[str]] = {}
    with cf.ThreadPoolExecutor(PAR) as ex:
        for name, agent, r, secs in ex.map(one, jobs):
            good = bool((r.get("text") or "").strip()) and not r.get("error")
            if not good:
                problems.append(f"{name} · {agent}：{r.get('error') or '没有返回内容'}")
                print(f"✗ {name} · {agent} {secs}s {r.get('error') or '没有返回内容'}", flush=True)
            by_tenant.setdefault(name, []).append("✓" if good else "✗")
    print()
    for name, _ in rows:
        marks = by_tenant.get(name, [])
        print(f"{name:<14} {marks.count('✓')}/{len(marks)}")
    ok = sum(m.count("✓") for m in by_tenant.values())
    print(f"\n智能体应答 {ok}/{len(jobs)}；问题 {len(problems)} 项；用时 {time.monotonic() - t0:.0f}s")
    for p in problems:
        print("  -", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
