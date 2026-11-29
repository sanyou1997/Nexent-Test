"""部门隔离自检（v3 工具化平台）：部门布局、业务模块下线、模块把关、各工具数据与过程 / 结果数据的部门隔离、
平台共享内容只读、ORM 写入拦截、部门内编号、智能体数据凭证（MCP）与附件签名。

用法：由 scripts/run_checks.sh 调用（一次性克隆库 ctas_check 上运行，跑完即删）；
直接运行时 DATABASE_URL 必须指向非 ctas 的库，否则拒绝执行。不调用任何外部 AI 服务（报告导入关闭 LLM 补空）。
"""
from __future__ import annotations

import io
import json
import os
import sys
import time

_db = os.environ.get("DATABASE_URL", "")
if not _db or _db.rstrip("/").endswith("/ctas"):
    raise SystemExit("拒绝在业务库上运行：请用 scripts/run_checks.sh（自动克隆一次性检查库 ctas_check）")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import tenancy  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AuditLog, DataGrant, Department, Document, DocumentTemplate, NexentConversation, Transcript, Trial, User,
)
from app.seed import USERS  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
TAG = time.strftime("%H%M%S")


def check(name: str, cond: bool, note: str = "") -> bool:
    RESULTS.append((name, bool(cond), note))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' · ' + note) if note else ''}", flush=True)
    return bool(cond)


def ids(rows) -> set:
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("hits") or []
    return {r.get("id") for r in rows if isinstance(r, dict)}


def scoped(dept_code: str | None, admin: bool = False):
    """直接用 ORM 会话模拟某部门的请求范围（用于验证 ORM 层拦截）。"""
    db = SessionLocal()
    d = db.query(Department).filter(Department.code == dept_code).first() if dept_code else None
    tenancy.apply_scope(db, tenancy.Scope(None, d.id if d else None, None, d.name if d else "", admin=admin))
    return db


with TestClient(app) as c:
    creds = {u[0]: u[1] for u in USERS}

    def hdr(username):
        r = c.post("/api/auth/login", json={"username": username, "password": creds[username]})
        r.raise_for_status()
        return {"Authorization": "Bearer " + r.json()["access_token"]}, r.json()["user"]

    A, admin_me = hdr("admin")
    J1, j1_me = hdr("jc1")
    J2, j2_me = hdr("jc2")
    J3, _ = hdr("jc3")
    SC, sc_me = hdr("scdc")

    # ---------------- 1. 部门布局与账号 ----------------
    depts = c.get("/api/departments", headers=A).json()["items"]
    by_code = {d["code"]: d for d in depts}
    check("四个业务部门 + 系统管理部门", set(by_code) == {"SYS", "JC1", "JC2", "JC3", "SC"},
          "、".join(d["name"] for d in depts))
    check("部门名称", [by_code[k]["name"] for k in ("JC1", "JC2", "JC3", "SC")]
          == ["第一监督检查室", "第二监督检查室", "第三监督检查室", "审查调查室"])
    users = c.get("/api/users", headers=A).json()
    check("账号都已归属部门，角色只有平台管理员 / 业务人员",
          all(u["dept_id"] for u in users) and {u["role"] for u in users} <= {"admin", "staff"}, f"{len(users)} 个账号")
    sys_id = by_code["SYS"]["id"]
    check("平台管理员只在系统管理部门", all((u["dept_id"] == sys_id) == (u["role"] == "admin") for u in users))
    check("登录返回本部门与工具模块", j1_me["dept_name"] == "第一监督检查室" and "trials" in (j1_me["modules"] or [])
          and "bank" in (j1_me["modules"] or []) and j1_me["data_scope"] == "self")
    db = SessionLocal()
    check("移交授权已清空（部门之间无数据授权）", db.query(DataGrant).count() == 0)
    db.close()
    r = c.post("/api/users", headers=A, json={"username": f"tmp{TAG}", "password": "Tmp@123456", "role": "admin",
                                             "dept_id": by_code["JC1"]["id"]})
    check("平台管理员不能放进业务部门", r.status_code == 400, r.json().get("detail", ""))

    # ---------------- 2. 业务模块下线（只保留工具 + 审理辅助） ----------------
    mods = set(j1_me["modules"] or [])
    retired = {"petitions", "clue", "cases", "conduct", "inspections", "alerts", "integrity", "data-intake"}
    check("目录里没有业务办理模块", not (mods & retired) and {"trials", "ctas-materials", "ocr", "transcripts",
                                                       "documents", "verify", "supervise"} <= mods, "、".join(sorted(mods)))
    gone = ["/api/petitions", "/api/cases", "/api/clue", "/api/conduct", "/api/inspections", "/api/integrity/list",
            "/api/stats", "/api/data-intake/overview", "/api/alerts/hub", "/api/alerts/dispatches",
            "/api/departments/receivers?modules=cases", "/api/departments/grants", "/api/assistant/chat"]
    codes = {p: c.get(p, headers=A).status_code for p in gone}
    check("业务模块接口已下线（404 / 405）", all(v in (404, 405) for v in codes.values()),
          "；".join(f"{k}={v}" for k, v in codes.items() if v not in (404, 405)))

    # ---------------- 3. 模块把关 ----------------
    j3 = by_code["JC3"]
    keep = [m for m in j3["modules"] if m != "bank"]
    c.put(f"/api/departments/{j3['id']}", headers=A, json={**{k: j3[k] for k in ("code", "name", "description",
                                                                              "enabled", "sort")}, "modules": keep})
    r = c.get("/api/bank", headers=J3)
    check("未开通的模块接口 403", r.status_code == 403, r.json().get("detail", ""))
    c.put(f"/api/departments/{j3['id']}", headers=A, json={**{k: j3[k] for k in ("code", "name", "description",
                                                                              "enabled", "sort")}, "modules": j3["modules"]})
    check("恢复开通后可访问", c.get("/api/bank", headers=J3).status_code == 200)

    # ---------------- 4. 审理辅助：审理事项、送审材料、流程轨迹、申诉 ----------------
    t1 = c.post("/api/trials", headers=J1, json={"subject": f"一室甲{TAG}", "title": f"一室审理{TAG}",
                                                 "problem_type": "违反廉洁纪律"}).json()
    t2 = c.post("/api/trials", headers=J2, json={"subject": f"二室乙{TAG}", "title": f"二室审理{TAG}"}).json()
    check("各部门新建审理事项", bool(t1.get("id")) and bool(t2.get("id")))
    l1, l2, la = (ids(c.get("/api/trials?per_page=500", headers=h).json()) for h in (J1, J2, A))
    check("审理事项只对本部门可见", t1["id"] in l1 and t1["id"] not in l2 and t2["id"] not in l1
          and t1["id"] not in la and t2["id"] not in la, "平台管理员也看不到")
    check("按 ID 访问其他部门的审理事项 404",
          c.get(f"/api/trials/{t1['id']}", headers=J2).status_code == 404
          and c.get(f"/api/trials/{t1['id']}/timeline", headers=J2).status_code == 404)
    m1 = c.post("/api/trial-materials", headers=J1, json={"trial_id": t1["id"], "name": f"送审材料{TAG}",
                                                          "category": "证据卷宗", "pages": 3})
    check("送审材料登记", m1.status_code == 200, str(m1.status_code))
    r = c.post("/api/trial-materials", headers=J2, json={"trial_id": t1["id"], "category": "其他"})
    check("不能往其他部门的审理事项登记材料", r.status_code == 404)
    mats2 = c.get(f"/api/trial-materials?trial_id={t1['id']}", headers=J2).json()
    check("送审材料（过程数据）只对本部门可见", mats2.get("total") == 0
          and c.get(f"/api/trial-materials?trial_id={t1['id']}", headers=J1).json().get("total") == 1)
    tl = c.get(f"/api/trials/{t1['id']}/timeline", headers=J1).json()
    check("流程轨迹（审计记录）本部门可见", any(i["action"] == "trial_create" for i in tl.get("items", [])))
    db = SessionLocal()
    logs = db.query(AuditLog).filter(AuditLog.resource_type == "trial", AuditLog.resource_id == str(t1["id"])).all()
    check("审计记录归操作人部门", logs and all(lg.dept_id == by_code["JC1"]["id"] for lg in logs))
    db.close()
    # 申诉：部门内编号（不跨部门取号）
    with scoped("JC1") as s1, scoped("JC2") as s2:
        for s, tid in ((s1, t1["id"]), (s2, t2["id"])):
            s.get(Trial, tid).status = "已定稿"
            s.commit()
    a1 = c.post("/api/appeals", headers=J1, json={"trial_id": t1["id"], "appellant": "甲"}).json()
    a2 = c.post("/api/appeals", headers=J2, json={"trial_id": t2["id"], "appellant": "乙"}).json()
    check("申诉只对本部门可见", a1.get("id") not in ids(c.get("/api/appeals", headers=J2).json())
          and a1.get("id") in ids(c.get("/api/appeals", headers=J1).json()))
    check("申诉编号部门内递增（不暴露其他部门数量）", bool(a1.get("code")) and bool(a2.get("code")),
          f"一室 {a1.get('code')} / 二室 {a2.get('code')}")
    rv = c.get("/api/appeals/reviewers", headers=J1).json()
    check("复查承办人候选只有本部门账号", rv and all(x["name"] for x in rv)
          and {u["dept_id"] for u in users if u["id"] in {x["id"] for x in rv}} == {by_code["JC1"]["id"]})

    # ---------------- 5. 文书：草稿、版本、导出、模板 ----------------
    d1 = c.post("/api/nexent/save-document", headers=J1, json={"title": f"一室文书{TAG}", "content": "正文" * 40}).json()
    check("文书草稿只对本部门可见", d1["id"] in ids(c.get("/api/documents", headers=J1).json())
          and d1["id"] not in ids(c.get("/api/documents", headers=J2).json())
          and d1["id"] not in ids(c.get("/api/documents", headers=A).json()))
    check("其他部门不能导出 / 修改该文书",
          c.get(f"/api/documents/{d1['id']}/docx", headers=J2).status_code == 404
          and c.put(f"/api/documents/{d1['id']}", headers=J2, json={"content": "x" * 60}).status_code == 404)
    check("文书要素来源只列本部门审理事项", t1["id"] in {x["id"] for x in c.get("/api/documents/case-sources", headers=J1).json()}
          and t1["id"] not in {x["id"] for x in c.get("/api/documents/case-sources", headers=J2).json()})
    tpls = c.get("/api/documents/templates", headers=J1).json()
    shared_tpl = next(t for t in tpls if t["shared"])
    r = c.put(f"/api/documents/templates/{shared_tpl['id']}", headers=J1, json={"name": "改名"})
    check("平台模板对部门只读", r.status_code == 403, r.json().get("detail", ""))
    check("部门不能置顶平台模板（会影响其他部门）",
          c.post(f"/api/documents/templates/{shared_tpl['id']}/pin", headers=J1).status_code == 403)
    cp = c.post(f"/api/documents/templates/{shared_tpl['id']}/clone", headers=J1).json()
    own = c.post("/api/documents/templates", headers=J1, json={"name": f"一室模板{TAG}", "template": "{{姓名}}同志："}).json()
    j2_tpl = ids(c.get("/api/documents/templates", headers=J2).json())
    check("复制 / 新建的模板只对本部门可见", cp.get("id") and own.get("id") and cp["id"] not in j2_tpl
          and own["id"] not in j2_tpl and not cp.get("shared"))
    at = c.post("/api/documents/templates", headers=A, json={"name": f"平台模板{TAG}", "template": "{{单位}}："}).json()
    check("平台管理员新建的模板为平台共享", at.get("shared") is True and at["id"] in ids(c.get("/api/documents/templates", headers=J2).json()))

    # ---------------- 6. 文书校验：白名单、规则 ----------------
    kw = f"保密词{TAG}"
    r1 = c.post("/api/verify/keywords", headers=J1, json={"keyword": kw})
    r2 = c.post("/api/verify/keywords", headers=J2, json={"keyword": kw})
    check("白名单词条部门内唯一（他部门添加同一词不提示已存在）", r1.status_code == 200 and r2.status_code == 200,
          f"{r1.status_code}/{r2.status_code}")
    k1 = r1.json()["id"]
    check("白名单词条只对本部门可见", k1 not in ids(c.get("/api/verify/keywords", headers=J2).json())
          and c.delete(f"/api/verify/keywords/{k1}", headers=J2).status_code == 404)
    rr = c.post("/api/verify/rules", headers=J1, json={"category": "规范表述", "level": "warn", "term": f"词{TAG}",
                                                       "suggestion": "改"})
    rule_ok = rr.status_code == 200
    rid = rr.json().get("id") if rule_ok else None
    check("部门新建的校验规则只对本部门可见", rule_ok and rid not in ids(c.get("/api/verify/rules", headers=J2).json()))
    shared_rule = next(x for x in c.get("/api/verify/rules", headers=J1).json() if x["shared"])
    r = c.put(f"/api/verify/rules/{shared_rule['id']}", headers=J1, json={"enabled": False})
    check("平台校验规则对部门只读", r.status_code == 403, str(r.status_code))

    # ---------------- 7. 法规库：平台共享只读 ----------------
    r = c.post("/api/regulations/create", headers=J1, json={"title": "x", "text": "第一条 x"})
    check("部门不能改法规库", r.status_code == 403)

    # ---------------- 8. 数据碰撞：数据集 → 模型 → 命中 → 反馈 ----------------
    def upload_csv(h, rows, name):
        buf = io.BytesIO(("身份证号,姓名\n" + "\n".join(rows)).encode("utf-8"))
        return c.post(f"/api/datasets/upload?name={name}", headers=h, files={"file": ("d.csv", buf, "text/csv")}).json()

    rows = [f"1101011990010{i:05d},人员{i}" for i in range(5)]
    da, db_ = upload_csv(J1, rows, f"一室A{TAG}"), upload_csv(J1, rows[:3], f"一室B{TAG}")
    check("数据集只对本部门可见", da["id"] in ids(c.get("/api/datasets", headers=J1).json())
          and da["id"] not in ids(c.get("/api/datasets", headers=J2).json())
          and c.get(f"/api/datasets/{da['id']}", headers=J2).status_code == 404)
    mdl = c.post("/api/supervise/models/build", headers=J1, json={
        "name": f"一室碰撞{TAG}", "dataset_a": da["id"], "dataset_b": db_["id"], "join_key_a": "身份证号",
        "join_key_b": "身份证号", "rule": "intersection"}).json()
    key = mdl.get("key") or (mdl.get("model") or {}).get("key")
    run = c.post(f"/api/supervise/models/{key}/run", headers=J1).json()
    check("碰撞运行产生命中", run.get("total_hits") == 3, str(run.get("total_hits")))
    r = c.post(f"/api/supervise/models/{key}/run", headers=J2)
    check("其他部门不能运行 / 查看本部门模型", r.status_code == 404
          and key not in {m["key"] for m in c.get("/api/supervise/models", headers=J2).json()})
    r = c.post("/api/supervise/models/build", headers=J2, json={
        "name": "x", "dataset_a": da["id"], "dataset_b": db_["id"], "join_key_a": "身份证号", "rule": "intersection"})
    check("不能用其他部门的数据集建模", r.status_code in (400, 404), str(r.status_code))
    hits1 = c.get(f"/api/alerts?model_key={key}", headers=J1).json()
    hits2 = c.get(f"/api/alerts?model_key={key}", headers=J2).json()
    check("命中清单（结果数据）只对本部门可见", len(hits1) == 3 and len(hits2) == 0)
    hid = hits1[0]["id"]
    check("其他部门不能对命中做误报反馈", c.post(f"/api/alerts/{hid}/feedback", headers=J2,
                                           json={"verdict": "误报", "reason": "x"}).status_code == 404)
    c.post(f"/api/alerts/{hid}/feedback", headers=J1, json={"verdict": "误报", "reason": "演示"})
    fb1 = {f.get("alert_id") for f in c.get("/api/alerts/feedback", headers=J1).json()}
    fb2 = {f.get("alert_id") for f in c.get("/api/alerts/feedback", headers=J2).json()}
    check("误报反馈（过程数据）只在本部门", hid in fb1 and hid not in fb2)

    # ---------------- 9. 历史报告库：本部门上传 + 平台语料 ----------------
    body = f"关于某单位的审计报告{TAG}\n一、虚报冒领补助资金{TAG}问题\n经查，该单位虚报冒领补助资金12.5万元。".encode("utf-8")
    imp = c.post("/api/historical-reports/batch-import", headers=J1, data={"use_llm": "false"},
                 files=[("files", (f"r{TAG}.txt", body, "text/plain"))]).json()
    rid1 = next((x.get("report_id") for x in imp.get("results", []) if x.get("report_id")), None)
    check("部门上传报告", bool(rid1), str(imp.get("results", [{}])[0].get("status")))
    s1 = c.post("/api/historical-reports/search", headers=J1, json={"q": f"虚报冒领补助资金{TAG}", "top_k": 10}).json()
    s2 = c.post("/api/historical-reports/search", headers=J2, json={"q": f"虚报冒领补助资金{TAG}", "top_k": 10}).json()
    check("报告检索只含本部门上传 + 平台语料", rid1 in ids(s1) and rid1 not in ids(s2)
          and c.get(f"/api/historical-reports/{rid1}", headers=J2).status_code == 404)
    imp2 = c.post("/api/historical-reports/batch-import", headers=J2, data={"use_llm": "false"},
                  files=[("files", (f"r{TAG}.txt", body, "text/plain"))]).json()
    st2 = (imp2.get("results") or [{}])[0].get("status")
    check("同一文件在其他部门不提示重复（不泄露其他部门已有该报告）", st2 != "重复", st2 or "")
    b1 = ids(c.get("/api/historical-reports/batches", headers=J1).json())
    b2 = ids(c.get("/api/historical-reports/batches", headers=J2).json())
    check("导入批次（过程记录）只对本部门可见；批次号部门内各自编号", b1 and b2 and not (b1 & b2),
          f"一室 {imp.get('batch_no')} / 二室 {imp2.get('batch_no')}")
    shared_rep = next(iter(ids(c.get("/api/historical-reports?page=1&per_page=5", headers=J1).json()) - {rid1}), None)
    if shared_rep:
        r = c.delete(f"/api/historical-reports/{shared_rep}", headers=J1)
        check("平台报告语料对部门只读", r.status_code in (403, 404), str(r.status_code))

    # ---------------- 10. 录音转写 / 档案 / 流水 / 会话（夹具直接入库，验证读取隔离） ----------------
    with scoped("JC1") as s:
        tr = Transcript(filename=f"谈话{TAG}.wav", status="完成", text="问：……", segments=[], audio_path="")
        s.add(tr)
        u1 = s.query(User).filter(User.username == "jc1").first()
        conv = NexentConversation(nexent_conversation_id=900000000 + int(TAG), user_id=u1.id, username="jc1",
                                  agent_name="ctas_writer", title=f"会话{TAG}")
        s.add(conv)
        s.commit()
        tr_id, conv_cid = tr.id, conv.nexent_conversation_id
        check("系统写入时自动归属本部门", tr.dept_id == by_code["JC1"]["id"] and conv.dept_id == by_code["JC1"]["id"])
    check("录音转写稿只对本部门可见", tr_id in ids(c.get("/api/transcripts", headers=J1).json())
          and tr_id not in ids(c.get("/api/transcripts", headers=J2).json())
          and c.get(f"/api/transcripts/{tr_id}", headers=J2).status_code == 404
          and c.get(f"/api/transcripts/{tr_id}/audio", headers=J2).status_code == 404)
    check("智能体会话只对发起人可见", conv_cid not in {x["conversation_id"] for x in
                                             c.get("/api/nexent/conversations", headers=J2).json()["items"]})
    wb1, wb2 = c.get("/api/workbench", headers=J1).json(), c.get("/api/workbench", headers=J2).json()
    tot = lambda wb, k: next((t["total"] for t in wb["tools"] if t["key"] == k), 0)  # noqa: E731
    check("工作台只统计本部门数据", tot(wb1, "transcripts:transcripts") >= 1 and tot(wb2, "transcripts:transcripts") == 0
          and tot(wb1, "supervise:datasets") >= 2 and tot(wb2, "supervise:datasets") == 0)

    # ---------------- 11. ORM 层拦截（防止将来的代码绕过） ----------------
    with scoped("JC2") as s:
        n = s.query(Document).filter(Document.id == d1["id"]).update({Document.title: "被改"},
                                                                     synchronize_session=False)
        s.commit()
        check("批量更新碰不到其他部门的行", n == 0)
        n = s.query(Document).filter(Document.id == d1["id"]).delete(synchronize_session=False)
        s.commit()
        check("批量删除碰不到其他部门的行", n == 0)
        try:
            s.add(Document(title="越权", content="x", dept_id=by_code["JC1"]["id"]))
            s.commit()
            check("不能为其他部门创建数据", False)
        except HTTPException as e:
            s.rollback()
            check("不能为其他部门创建数据", e.status_code == 403)
        try:
            t = s.get(DocumentTemplate, shared_tpl["id"])
            t.name = "被改"
            s.commit()
            check("平台共享内容写入在 ORM 层拦截", False)
        except HTTPException as e:
            s.rollback()
            check("平台共享内容写入在 ORM 层拦截", e.status_code == 403)
    with scoped(None) as s:
        check("未分配部门只看得到平台共享内容", s.query(Trial).count() == 0 and s.query(DocumentTemplate).count() > 0)

    # ---------------- 12. 智能体数据凭证（MCP）与附件签名 ----------------
    j1_id, j2_id = by_code["JC1"]["id"], by_code["JC2"]["id"]
    tk1, tk2 = tenancy.issue_ticket(j1_me["id"], j1_id), tenancy.issue_ticket(j2_me["id"], j2_id)
    db = SessionLocal()
    bad = tk1[:-3] + ("AAA" if not tk1.endswith("AAA") else "BBB")
    check("凭证校验：有效 / 篡改 / 过期 / 系统部门",
          tenancy.scope_for_ticket(db, tk1).dept_id == j1_id and tenancy.scope_for_ticket(db, bad) is None
          and tenancy.scope_for_ticket(db, tenancy.issue_ticket(1, j1_id, ttl=-5)) is None
          and tenancy.scope_for_ticket(db, tenancy.issue_ticket(1, sys_id)) is None)
    db.close()
    from app import mcp_server as M  # noqa: E402
    r_none = M.search_trials(ticket="", keyword=TAG)
    r1 = M.search_trials(ticket=tk1, keyword=TAG)
    r2 = M.search_trials(ticket=tk2, keyword=TAG)
    check("MCP：不带凭证查不到任何部门数据", isinstance(r_none, dict) and "error" in r_none)
    check("MCP：凭证只返回本部门审理事项", {x["trial_id"] for x in r1["items"]} == {t1["id"]}
          and {x["trial_id"] for x in r2["items"]} == {t2["id"]})
    r3 = M.search_trials(ticket=tk1, keyword="不存在的关键词" + TAG)
    check("MCP：无结果时仍返回对象（列表会被 Nexent 拆段 / 空内容报错）", isinstance(r3, dict) and r3["total"] == 0)
    ctx = M.get_trial_context(ticket=tk2, trial_id=t1["id"])
    check("MCP：凭证不能取其他部门的审理上下文", "error" in ctx)
    check("MCP：量纪 / 证据校验同样受限", "error" in M.sentencing_reasoning(ticket=tk2, trial_id=t1["id"])
          and "error" in M.evidence_and_procedure_check(ticket=tk2, trial_id=t1["id"]))
    sr0 = {h["id"] for h in M.search_similar_reports(query=f"虚报冒领补助资金{TAG}", top_k=10)["hits"]}
    sr1 = {h["id"] for h in M.search_similar_reports(query=f"虚报冒领补助资金{TAG}", top_k=10, ticket=tk1)["hits"]}
    check("MCP：类案检索不带凭证只查平台语料，带凭证含本部门上传", rid1 not in sr0 and rid1 in sr1)
    reg = M.get_regulation_article(law="中国共产党纪律处分条例", article_no="第一条")
    check("MCP：法规库为共享内容，无需凭证", "error" not in reg)

    # 文书助手 / 数据分析助手的工具：同样只限凭证所属部门
    from app.models import BankStatement  # noqa: E402
    with scoped("JC1") as s:
        bs = BankStatement(filename=f"流水{TAG}.xlsx", account_name="一室测试户", row_count=2, total_in=100.0, total_out=250000.0,
                           cleaned=[{"date": "2026-01-02", "summary": "转账", "counterparty": f"对手{TAG}", "amount": 250000.0,
                                     "in": 0.0, "out": 250000.0},
                                    {"date": "2026-01-03", "summary": "利息", "counterparty": "银行", "amount": 100.0,
                                     "in": 100.0, "out": 0.0}], analysis={})
        s.add(bs)
        s.commit()
        bs_id = bs.id
    check("MCP 文书：模板列表含平台模板与本部门模板，不含其他部门模板",
          own["id"] in {x["template_id"] for x in M.list_doc_templates(ticket=tk1)["items"]}
          and own["id"] not in {x["template_id"] for x in M.list_doc_templates(ticket=tk2)["items"]})
    rd = M.render_doc_template(ticket=tk1, template_id=own["id"], fields={})
    check("MCP 文书：按模板起草，缺的要素标待补充", rd.get("pending", 0) >= 1 and "〔待补充〕" in rd.get("content", ""))
    check("MCP 文书：不能用其他部门的模板", "error" in M.render_doc_template(ticket=tk2, template_id=own["id"], fields={}))
    vr = M.verify_document_text(ticket=tk1, text="经查，张某某违反中央八项规定精神，再接再励。")
    check("MCP 文书：文书校验引擎可用", isinstance(vr.get("items"), list) and vr.get("score") is not None,
          f"{len(vr.get('items') or [])} 项")
    check("MCP 文书：文书库只查本部门", d1["id"] in {x["document_id"] for x in M.list_documents(ticket=tk1)["items"]}
          and d1["id"] not in {x["document_id"] for x in M.list_documents(ticket=tk2)["items"]}
          and "error" in M.get_document(ticket=tk2, document_id=d1["id"]))
    qb = M.query_bank_statement(ticket=tk1, statement_id=bs_id, min_amount=100000)
    check("MCP 数据：流水筛查只查本部门", qb.get("matched") == 1 and qb["transactions"][0]["direction"] == "流出"
          and bs_id not in {x["statement_id"] for x in M.list_bank_statements(ticket=tk2)["items"]}
          and "error" in M.query_bank_statement(ticket=tk2, statement_id=bs_id))
    pc = M.preview_collision(ticket=tk1, dataset_a=da["id"], dataset_b=db_["id"], key_a="身份证号")
    check("MCP 数据：碰撞试算（不写命中清单）", pc.get("total_hits") == 3 and "*" in pc["sample"][0]["key"])
    rb = (pc["sample"][0].get("rows_b") or [{}])[0]
    check("MCP 数据：碰撞返回命中对象在两表中的原始行（证件号脱敏）",
          bool(pc["sample"][0].get("rows_a")) and rb.get("姓名", "").startswith("人员") and "*" in str(rb.get("身份证号", "")))
    qd = M.query_dataset(ticket=tk1, dataset_id=da["id"], column="姓名", value="人员1")
    check("MCP 数据：按列查数据集行，只限本部门", qd.get("matched") == 1 and "*" in str(qd["rows"][0]["身份证号"])
          and "error" in M.query_dataset(ticket=tk2, dataset_id=da["id"]))
    check("MCP 数据：不能用其他部门的数据集试算", "error" in M.preview_collision(
        ticket=tk2, dataset_a=da["id"], dataset_b=db_["id"], key_a="身份证号"))
    check("MCP 数据：命中清单只查本部门", key in {m["model_key"] for m in M.list_collision_hits(ticket=tk1)["models"]}
          and key not in {m["model_key"] for m in M.list_collision_hits(ticket=tk2)["models"]})
    check("MCP 数据：不带凭证一律拒绝", all("error" in f(ticket="") for f in (M.list_bank_statements, M.list_datasets,
                                                                          M.list_documents, M.list_doc_templates)))
    cx1 = c.get(f"/api/nexent/context/document/{d1['id']}", headers=J1)
    cx2 = c.get(f"/api/nexent/context/bank/{bs_id}", headers=J2)
    check("页面上下文：本部门文书可附带，其他部门的流水 404", cx1.status_code == 200 and "document_id" in cx1.json().get("text", "")
          and cx2.status_code == 404)
    from app.routers.nexent import _strip_ticket  # noqa: E402
    check("会话历史不展示凭证", _strip_ticket(f"【数据凭证】{tk1}（…）\n问题") == "问题")
    sig = tenancy.sign_ref("nexent-attachment", "s3://x/a.pdf", j1_id)
    check("附件签名只对上传部门有效", tenancy.check_ref("nexent-attachment", "s3://x/a.pdf", j1_id, sig)
          and not tenancy.check_ref("nexent-attachment", "s3://x/a.pdf", j2_id, sig))
    r = c.post("/api/nexent/chat", headers=J2, json={"agent_name": "ctas_writer", "query": "x",
                                                     "attachments": ["s3://x/a.pdf"], "attachment_sigs": [sig]})
    check("引用其他部门上传的附件被拒绝", r.status_code in (403, 503), str(r.status_code))
    tok = c.post(f"/api/departments/{j1_id}/mcp-token", headers=A).json()["token"]
    db = SessionLocal()
    check("部门级 MCP 令牌限定到该部门", tenancy.scope_for_mcp_token(db, tok).dept_id == j1_id)
    db.close()
    c.delete(f"/api/departments/{j1_id}/mcp-token", headers=A)

    # ---------------- 13. 部门 Nexent 租户（每个部门一个租户） ----------------
    from app import nexent_client as nx  # noqa: E402
    saved_cfg = nx.SETTINGS_FILE.read_text(encoding="utf-8") if nx.SETTINGS_FILE.exists() else None
    try:
        nx.save_settings({"tenant_mode": "per_dept",
                          # 一室：测试 Key；二室：视为未开通（克隆库可能带着真实的部门租户配置）
                          "dept_tenants": {str(j1_id): {"api_key": "key-jc1-test", "email": "ctas-jc1@ctas.local"},
                                           str(j2_id): None}})
        c1, c2 = nx.settings_for_user(j1_me["id"]), nx.settings_for_user(j2_me["id"])
        ca, cs = nx.settings_for_user(admin_me["id"]), nx.settings_for_user(None)
        platform_key = nx.load_settings().get("api_key")
        check("部门租户：部门调用走本部门租户", c1["api_key"] == "key-jc1-test" and c1["tenant_ref"] == f"dept:{j1_id}")
        check("部门租户：未开通的部门不回落到共享租户", c2["api_key"] == "" and not nx.is_ready(c2)
              and "未开通" in c2.get("not_ready_reason", ""))
        check("部门租户：平台管理员与系统任务用平台租户", ca["api_key"] == platform_key and cs["api_key"] == platform_key
              and ca["tenant_ref"] == nx.PLATFORM)
        r = c.post("/api/nexent/chat", headers=J2, json={"agent_name": "ctas_writer", "query": "x"})
        check("部门租户：未开通部门发起对话返回 503 及原因", r.status_code == 503 and "未开通" in r.json().get("detail", ""),
              str(r.status_code))
        r = c.post("/api/nexent/chat", headers=J1, json={"agent_name": "ctas_writer", "query": "x",
                                                         "conversation_id": conv_cid})
        check("部门租户：旧租户里的会话只能查看、不能续聊", r.status_code == 409, str(r.status_code))
        from app.llm import provider  # noqa: E402
        check("部门租户：场景调用按部门判断可用性", not provider.llm_available("writing", j2_me["id"]))
        st = c.get("/api/nexent/tenants", headers=A).json()
        row = next(x for x in st["items"] if x["dept_id"] == j1_id)
        check("部门租户状态（管理员）：不回显 Key", st["tenant_mode"] == "per_dept" and row["email"] == "ctas-jc1@ctas.local"
              and "key-jc1-test" not in json.dumps(st))
        check("部门账号不能看租户状态", c.get("/api/nexent/tenants", headers=J1).status_code == 403)
    finally:
        if saved_cfg is None:
            nx.SETTINGS_FILE.unlink(missing_ok=True)
        else:
            nx.SETTINGS_FILE.write_text(saved_cfg, encoding="utf-8")
        nx.invalidate_status()

    # ---------------- 14. 平台管理员 ----------------
    check("平台管理员看不到各部门数据", t1["id"] not in ids(c.get("/api/trials?per_page=500", headers=A).json())
          and da["id"] not in ids(c.get("/api/datasets", headers=A).json()))
    au = c.get(f"/api/audit?dept_id={j1_id}&per_page=200", headers=A).json()
    check("审计页面（平台管理员）可按部门查看全量审计链", au["total"] > 0 and all(i["dept_name"] == "第一监督检查室" for i in au["items"]))
    check("部门账号不能看审计页面", c.get("/api/audit", headers=J1).status_code == 403)
    check("审计哈希链完整", c.get("/api/audit/verify", headers=A).json().get("valid") is True)

passed = sum(1 for _, ok, _n in RESULTS if ok)
print(f"\n部门隔离自检：{passed}/{len(RESULTS)} 通过")
sys.exit(0 if passed == len(RESULTS) else 1)
