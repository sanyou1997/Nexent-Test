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

# 部门资料库的原件与同步记录放临时目录：检查在 ctas 容器里跑，/app/data 是业务数据卷
import tempfile  # noqa: E402
_DKB_TMP = tempfile.mkdtemp(prefix="dept_kb_check_")
os.environ["CTAS_DEPT_KB_DIR"] = os.path.join(_DKB_TMP, "files")
os.environ["CTAS_DEPT_KB_SYNC_FILE"] = os.path.join(_DKB_TMP, "sync.json")
os.environ["CTAS_KB_SYNC_FILE"] = os.path.join(_DKB_TMP, "kb_sync.json")                   # 法规库同步记录
os.environ["CTAS_KB_SYNC_REQUEST_FILE"] = os.path.join(_DKB_TMP, "kb_sync_request.json")   # 同步到全部租户的请求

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
    # 平台管理员可以自行增加部门，所以只要求默认部门齐全
    want = {d["code"]: d["name"] for d in tenancy.DEFAULT_DEPTS}
    check("九个业务部门 + 系统管理部门（默认部门齐全）", set(want) <= set(by_code),
          "、".join(d["name"] for d in depts))
    check("部门名称", all(by_code[k]["name"] == v for k, v in want.items() if k in by_code),
          "、".join(f"{k}={by_code[k]['name']}" for k in want if k in by_code and by_code[k]["name"] != want[k]))
    new_depts = ("XFS", "AJGL", "DFZF", "XCB")
    nd_me = {u: hdr(u)[1] for u in ("xfs", "ajgl", "dfzf", "xcb")}
    check("新增业务部门各有演示账号，默认开通工具、不含审理模块",
          all(nd_me[u]["dept_name"] == want[k] and "ocr" in (nd_me[u]["modules"] or [])
              and not (set(nd_me[u]["modules"] or []) & tenancy.TRIAL_MODULES)
              for u, k in zip(("xfs", "ajgl", "dfzf", "xcb"), new_depts)),
          "；".join(f"{u}:{m['dept_name']}" for u, m in nd_me.items()))
    users = c.get("/api/users", headers=A).json()
    check("账号都已归属部门，角色只有平台管理员 / 业务人员",
          all(u["dept_id"] for u in users) and {u["role"] for u in users} <= {"admin", "leader", "staff"}, f"{len(users)} 个账号")
    sys_id = by_code["SYS"]["id"]
    check("系统管理部门只有平台管理员与委领导", all((u["dept_id"] == sys_id) == (u["role"] in ("admin", "leader")) for u in users))
    # 下面第 2–14 组检查部门之间的隔离：先给一室、二室临时开通审理模块（第 15 组恢复默认后再查默认权限）
    put_dept = lambda d, mods: c.put(f"/api/departments/{d['id']}", headers=A, json={  # noqa: E731
        **{k: d[k] for k in ("code", "name", "description", "enabled", "sort")}, "modules": mods})
    j1_mods, j2_mods = by_code["JC1"]["modules"], by_code["JC2"]["modules"]
    for d in (by_code["JC1"], by_code["JC2"]):
        put_dept(d, d["modules"] + ["trials", "ctas-materials"])
    J1, j1_me = hdr("jc1")
    J2, j2_me = hdr("jc2")
    check("登录返回本部门与工具模块", j1_me["dept_name"] == "第一监督检查室" and "trials" in (j1_me["modules"] or [])
          and "bank" in (j1_me["modules"] or []) and j1_me["data_scope"] == "self")
    db = SessionLocal()
    check("移交授权已清空（部门之间无数据授权）", db.query(DataGrant).count() == 0)
    db.close()
    r = c.post("/api/users", headers=A, json={"username": f"tmp{TAG}", "password": "Tmp@123456", "role": "admin",
                                             "dept_id": by_code["JC1"]["id"]})
    check("平台管理员不能放进业务部门", r.status_code == 400, r.json().get("detail", ""))

    # ---------------- 2. 旧业务办理模块下线；十一个板块的辅助工具按部门开通 ----------------
    mods = set(j1_me["modules"] or [])
    retired = {"petitions", "cases", "inspections", "data-intake", "archives"}
    check("目录里没有旧业务办理模块；监督检查室默认开通线索研判、廉政画像、监督预警、清风智鉴",
          not (mods & retired) and {"trials", "ctas-materials", "ocr", "transcripts", "documents", "verify", "supervise",
                                    "clue", "integrity", "alerts", "kb"} <= mods
          and not (mods & {"petition", "case-mgmt", "conduct", "inspection"}), "、".join(sorted(mods)))
    gone = ["/api/archives", "/api/archives/stats/summary", "/api/petitions", "/api/cases", "/api/clue", "/api/conduct", "/api/inspections", "/api/integrity/list",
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

    # 文书起草不依赖审理：未开通审理模块的部门照样按模板生成、定稿（业务人员即可定稿）
    put3 = lambda mods: c.put(f"/api/departments/{j3['id']}", headers=A, json={  # noqa: E731
        **{k: j3[k] for k in ("code", "name", "description", "enabled", "sort")}, "modules": mods})
    put3([m for m in j3["modules"] if m not in ("trials", "ctas-materials")])
    gt = next(t for t in c.get("/api/documents/templates", headers=J3).json() if t["name"] == "通知")
    from app.llm import provider as _prov  # noqa: E402
    _chat, _prov.chat = _prov.chat, (lambda *a, **k: None)      # 不调智能体
    dg = c.post("/api/documents/generate", headers=J3, json={"template_id": gt["id"], "fields": {"通知事项": f"检查{TAG}"}})
    _prov.chat = _chat
    dj = dg.json() if dg.status_code == 200 else {}
    check("文书起草：未开通审理的部门可按通用模板生成（不填所属事项）", dg.status_code == 200 and dj.get("title", "").startswith("通知"),
          dj.get("title", "") or dg.text[:80])
    check("文书起草：没有审理模块时不提供审理事项来源", c.get("/api/documents/case-sources", headers=J3).json() == []
          and c.get("/api/trials", headers=J3).status_code == 403)
    cf = c.post(f"/api/documents/{dj.get('id')}/confirm", headers=J3)
    check("文书起草：业务人员可定稿，其他部门不能", cf.status_code == 200 and cf.json().get("status") == "已定稿"
          and c.post(f"/api/documents/{dj.get('id')}/confirm", headers=J2).status_code == 404
          and c.post(f"/api/documents/{dj.get('id')}/confirm", headers=J3).status_code == 400)
    put3(j3["modules"])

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

    # ---------------- 10. 录音转写 / 流水 / 会话（夹具直接入库，验证读取隔离） ----------------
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
    check("凭证校验：有效 / 篡改 / 过期",
          tenancy.scope_for_ticket(db, tk1).dept_id == j1_id and tenancy.scope_for_ticket(db, bad) is None
          and tenancy.scope_for_ticket(db, tenancy.issue_ticket(1, j1_id, ttl=-5)) is None)
    # 平台管理员：凭证绑定系统管理部门，按普通部门限定，不带管理员权限
    from app.routers.nexent import _ticket_line  # noqa: E402

    def ticket_of(u: User, dept_id, admin: bool) -> str:
        with SessionLocal() as s:
            tenancy.apply_scope(s, tenancy.Scope(u.id, dept_id, None, "", admin=admin))
            line = _ticket_line(u, s)
        return line.split("】", 1)[1].split("（", 1)[0] if line else ""

    adm = db.get(User, admin_me["id"])
    tk_sys = ticket_of(adm, sys_id, True)
    sc = tenancy.scope_for_ticket(db, tk_sys)
    check("凭证：平台管理员取得系统管理部门的凭证，且不带管理员权限",
          sc is not None and sc.dept_id == sys_id and not sc.admin)
    check("凭证：管理员挂在业务部门时不附带该部门的凭证；未分配部门不附带",
          ticket_of(adm, j1_id, True) == "" and ticket_of(adm, None, True) == "")
    db.close()
    from app import mcp_server as M  # noqa: E402
    ra = M.search_trials(ticket=tk_sys, keyword=TAG)
    check("MCP：管理员凭证查不到各部门审理事项", "error" not in ra and ra["total"] == 0
          and "error" in M.get_trial_context(ticket=tk_sys, trial_id=t1["id"]))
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
    tpl_sys = {x["template_id"]: x["owner"] for x in M.list_doc_templates(ticket=tk_sys)["items"]}
    check("MCP 文书：管理员凭证可用平台模板，看不到各部门的模板与文书、流水",
          tpl_sys.get(shared_tpl["id"]) == "平台模板" and own["id"] not in tpl_sys
          and "error" not in M.render_doc_template(ticket=tk_sys, template_id=shared_tpl["id"], fields={})
          and "error" in M.render_doc_template(ticket=tk_sys, template_id=own["id"], fields={})
          and d1["id"] not in {x["document_id"] for x in M.list_documents(ticket=tk_sys)["items"]}
          and "error" in M.get_document(ticket=tk_sys, document_id=d1["id"])
          and bs_id not in {x["statement_id"] for x in M.list_bank_statements(ticket=tk_sys)["items"]}
          and "error" in M.query_bank_statement(ticket=tk_sys, statement_id=bs_id))
    lt = {h: {x["transcript_id"] for x in M.list_transcripts(ticket=h)["items"]} for h in (tk1, tk2, tk_sys)}
    check("MCP 录音：转写稿只查本部门（管理员凭证也看不到）", tr_id in lt[tk1] and tr_id not in lt[tk2] and tr_id not in lt[tk_sys]
          and "error" not in M.get_transcript(ticket=tk1, transcript_id=tr_id)
          and "error" in M.get_transcript(ticket=tk2, transcript_id=tr_id)
          and "error" in M.get_transcript(ticket=tk_sys, transcript_id=tr_id)
          and "error" in M.list_transcripts(ticket=""))
    ct1 = c.get(f"/api/nexent/context/transcript/{tr_id}", headers=J1)
    check("页面上下文：本部门转写稿可附带，其他部门 404", ct1.status_code == 200 and "transcript_id" in ct1.json().get("text", "")
          and c.get(f"/api/nexent/context/transcript/{tr_id}", headers=J2).status_code == 404)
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

    # 办公专区产物（office-service）：下载 / 预览按部门取；没有部门的账号直接拒绝，不带空部门转给办公服务
    from app.routers import office as OF  # noqa: E402
    from app.security import hash_password  # noqa: E402
    db = SessionLocal()
    nd_user = User(username=f"nodept{TAG}", real_name="未分配部门", role="staff", is_active=True,
                   password_hash=hash_password("Nodept@123456"), dept_id=None)
    db.add(nd_user)
    db.commit()
    nd_id = nd_user.id
    db.close()
    creds[f"nodept{TAG}"] = "Nodept@123456"
    ND, _ = hdr(f"nodept{TAG}")
    calls, orig_fetch = [], OF._fetch
    OF._fetch = lambda path, dept: calls.append(dept) or type("R", (), {"status_code": 404})()
    try:
        nd = [c.get(u, headers=ND).status_code
              for u in ("/api/office/download/abcdef123456", "/api/office/preview/abcdef123456/1")]
        j1_office = c.get("/api/office/download/abcdef123456", headers=J1).status_code
    finally:
        OF._fetch = orig_fetch
    check("办公产物：未分配部门的账号下载 / 预览直接拒绝；部门账号按本部门编号去取",
          nd == [403, 403] and calls == [j1_me["dept_id"]] and j1_office == 404, f"{nd} {calls}")
    db = SessionLocal()
    db.query(User).filter(User.id == nd_id).delete()
    db.commit()
    db.close()

    # ---------------- 15. 审理辅助收归案件审理室；委领导与平台管理员只读 ----------------
    put_dept(by_code["JC1"], j1_mods)
    put_dept(by_code["JC2"], j2_mods)
    J1, j1_now = hdr("jc1")
    TRIAL_GETS = ["/api/trials", "/api/trials/stats", "/api/trial-materials", "/api/appeals", "/api/trial-dashboard",
                  "/api/trial-data/overview", "/api/trial-data/trials", "/api/trial-data/materials",
                  "/api/trial-data/documents", "/api/trial-data/logs", "/api/trial-data/trials/export"]
    check("默认：业务部门没有审理模块", not (set(j1_now["modules"]) & tenancy.TRIAL_MODULES)
          and not j1_now["trial_readonly"], "、".join(sorted(j1_now["modules"])))
    for who in ("jc1", "jc2", "jc3", "scdc", "xfs", "ajgl", "dfzf", "xcb"):
        h, _m = hdr(who)
        codes = {p: c.get(p, headers=h).status_code for p in TRIAL_GETS}
        check(f"{who}：审理接口全部 403", set(codes.values()) == {403}, str({k: v for k, v in codes.items() if v != 403}))
    SL, sl_me = hdr("shenli")
    check("审理室账号归案件审理室、可办理", sl_me["dept_name"] == "案件审理室" and tenancy.TRIAL_MODULES <= set(sl_me["modules"])
          and not sl_me["trial_readonly"])
    r = c.post("/api/users", headers=A, json={"username": f"lead{TAG}", "password": "Lead@123456", "real_name": "领导",
                                              "role": "leader", "dept_id": by_code["JC1"]["id"]})
    check("委领导账号不能放进业务部门", r.status_code == 400, r.json().get("detail", ""))
    r = c.post("/api/users", headers=A, json={"username": f"lead{TAG}", "password": "Lead@123456", "real_name": "领导",
                                              "role": "leader", "dept_id": sys_id})
    check("委领导账号建在系统管理部门", r.status_code == 200, r.text[:80])
    LD = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": f"lead{TAG}", "password": "Lead@123456"}).json()["access_token"]}
    ld_me = c.get("/api/auth/me", headers=LD).json()
    check("委领导：只读标记与模块", ld_me["trial_readonly"] and set(ld_me["modules"]) == set(tenancy.LEADER_MODULES)
          and ld_me["data_scope"] == "self", ld_me["data_scope_label"])
    check("委领导没有系统管理权限", all(c.get(p, headers=LD).status_code == 403 for p in (
        "/api/users", "/api/departments", "/api/audit", "/api/nexent/tenants")))
    check("委领导不能用其他业务工具的接口", all(c.get(p, headers=LD).status_code == 403 for p in (
        "/api/bank", "/api/transcripts", "/api/datasets")))

    # 审理室办理：建档、材料、文书、申诉、归档、导入导出
    t9 = c.post("/api/trials", headers=SL, json={"subject": f"审理丁{TAG}", "title": f"审理室审理{TAG}"}).json()
    tid9 = t9["id"]
    m9 = c.post("/api/trial-materials", headers=SL, json={"trial_id": tid9, "name": f"审理材料{TAG}", "category": "证据卷宗"}).json()
    with scoped("AJSL") as s9:
        d9 = Document(title=f"审理报告{TAG}", content="正文" * 60, source="流程生成")
        other9 = Document(title=f"审理室普通文书{TAG}", content="正文" * 60, source="模板生成")
        s9.add_all([d9, other9])
        s9.flush()
        s9.get(Trial, tid9).report_doc_id = d9.id
        s9.commit()
        did9, oid9 = d9.id, other9.id
    for label, h in (("委领导", LD), ("平台管理员", A)):
        rows = ids(c.get("/api/trials?per_page=200", headers=h).json())
        check(f"{label}：可查看案件审理室的审理事项，看不到其他部门的", tid9 in rows and t1["id"] not in rows and t2["id"] not in rows)
        check(f"{label}：可看事项详情、材料、报告、轨迹、统计、数据管理",
              c.get(f"/api/trials/{tid9}", headers=h).status_code == 200
              and m9["id"] in ids(c.get(f"/api/trial-materials?trial_id={tid9}", headers=h).json())
              and c.get(f"/api/trials/{tid9}/report", headers=h).json().get("id") == did9
              and any(i["action"] == "trial_create" for i in c.get(f"/api/trials/{tid9}/timeline", headers=h).json()["items"])
              and c.get("/api/trial-dashboard", headers=h).json()["readonly"] is True
              and tid9 in ids(c.get("/api/trial-data/trials?per_page=200", headers=h).json())
              and m9["id"] in ids(c.get("/api/trial-data/materials?per_page=200", headers=h).json())
              and c.get(f"/api/trial-data/documents/{did9}", headers=h).status_code == 200
              and c.get(f"/api/trial-data/documents/{did9}/docx", headers=h).status_code == 200
              and c.get("/api/trial-data/logs", headers=h).json()["total"] > 0)
        check(f"{label}：案件审理室的其他文书看不到", oid9 not in ids(c.get("/api/documents", headers=h).json())
              and did9 not in ids(c.get("/api/documents", headers=h).json())
              and c.get(f"/api/documents/{did9}", headers=h).status_code in (404, 405)
              and c.get(f"/api/trial-data/documents/{oid9}", headers=h).status_code == 404)
        writes = {
            "新建审理": c.post("/api/trials", headers=h, json={"subject": "x"}),
            "受理": c.post(f"/api/trials/{tid9}/accept", headers=h, json={"decision": "受理"}),
            "阅卷摘要": c.post(f"/api/trials/{tid9}/summarize", headers=h),
            "生成报告": c.post(f"/api/trials/{tid9}/report", headers=h, json={}),
            "定稿": c.post(f"/api/trials/{tid9}/confirm", headers=h, json={"note": ""}),
            "登记材料": c.post("/api/trial-materials", headers=h, json={"trial_id": tid9, "category": "其他"}),
            "改材料": c.put(f"/api/trial-materials/{m9['id']}", headers=h, json={"trial_id": tid9, "category": "其他"}),
            "删材料": c.delete(f"/api/trial-materials/{m9['id']}", headers=h),
            "发起申诉": c.post("/api/appeals", headers=h, json={"trial_id": tid9, "appellant": "x"}),
            "改建档信息": c.put(f"/api/trial-data/trials/{tid9}", headers=h, json={"unit": "x"}),
            "归档": c.post(f"/api/trial-data/trials/{tid9}/archive", headers=h, json={"archived": True}),
            "批量导入": c.post("/api/trial-data/trials/import", headers=h, files={"file": ("a.xlsx", b"x")}),
            "AI 协审上下文": c.get(f"/api/nexent/trial-context/{tid9}", headers=h),
            "带入文书": c.get(f"/api/documents/case-sources/trial/{tid9}/fields", headers=h),
        }
        bad = {k: v.status_code for k, v in writes.items() if v.status_code not in (403, 404, 405)}
        check(f"{label}：审理数据一律不能改", not bad, str(bad or ""))
        check(f"{label}：文书要素来源不列审理事项", c.get("/api/documents/case-sources", headers=h).json() == [])
        check(f"{label}：材料完整度核对可用（只读计算）",
              c.post("/api/trial-materials/completeness", headers=h, json={"trial_id": tid9}).status_code == 200)
    # 绕过接口直接用 ORM 会话：查看范围同样不能写
    dl = SessionLocal()
    ajsl = tenancy.dept_id_by_code(dl, "AJSL")
    for label, adm_flag in (("委领导", False), ("平台管理员", True)):
        with SessionLocal() as sx:
            tenancy.apply_scope(sx, tenancy.Scope(None, sys_id, None, label, admin=adm_flag, trial_depts=frozenset([ajsl])))
            obj = sx.get(Trial, tid9)
            ok_read = obj is not None
            blocked = []
            for op in ("update", "delete", "add", "bulk"):
                try:
                    obj = sx.get(Trial, tid9)
                    if op == "update":
                        obj.brief = "越权"
                        sx.flush()
                        blocked.append(False)
                    elif op == "delete":
                        sx.delete(obj)
                        sx.flush()
                        blocked.append(False)
                    elif op == "add":
                        sx.add(Trial(title="越权"))
                        sx.flush()
                        blocked.append(False)
                    else:
                        n9 = sx.query(Trial).filter(Trial.id == tid9).update({Trial.brief: "越权"}, synchronize_session=False)
                        blocked.append(n9 == 0)
                except HTTPException as e:
                    blocked.append(e.status_code == 403)
                sx.rollback()
            check(f"{label}：ORM 层可读不可写（改 / 删 / 增 / 批量改）", ok_read and all(blocked), str(blocked))
    check("越权写入没有落库", (dl.get(Trial, tid9).brief or "") != "越权")
    dl.close()

    # 移交：已有审理数据归案件审理室并保留原部门；其他部门读不到
    db = SessionLocal()
    sc_id = by_code["SC"]["id"]
    old = Trial(title=f"旧审理{TAG}", subject="旧", dept_id=sc_id)
    db.add(old)
    db.flush()
    odoc = Document(title=f"旧报告{TAG}", content="x" * 50, dept_id=sc_id)
    keep = Document(title=f"本室文书{TAG}", content="x" * 50, dept_id=sc_id)
    db.add_all([odoc, keep])
    db.flush()
    old.report_doc_id = odoc.id
    from app.models import PlatformMeta, TrialMaterial  # noqa: E402
    omat = TrialMaterial(trial_id=old.id, name="旧材料", category="其他", dept_id=sc_id)
    db.add(omat)
    db.delete(db.get(PlatformMeta, tenancy.TRIAL_OFFICE_KEY))
    db.commit()
    info = tenancy.bootstrap(db)
    db.expire_all()
    check("移交：事项、材料、审理文书归案件审理室，原部门可查", all(
        x.dept_id == ajsl and x.origin_dept_id == sc_id for x in (db.get(Trial, old.id), db.get(TrialMaterial, omat.id), db.get(Document, odoc.id))),
        str(info.get("trial_office", {}).get("moved")))
    check("移交：不动原部门的其他文书", db.get(Document, keep.id).dept_id == sc_id)
    check("移交：只执行一次", "trial_office" not in tenancy.bootstrap(db))
    check("移交：有审计记录", db.query(AuditLog).filter(AuditLog.action == "trial_office_migrate").count() >= 1)
    # 默认部门只建一次：管理员改了编码，重启（bootstrap）不再按旧编码补建出重名部门
    xcb = db.query(Department).filter(Department.code == "XCB").one()
    xcb.code = f"XCBT{TAG[-4:]}"
    db.commit()
    n_before = db.query(Department).count()
    tenancy.bootstrap(db)
    check("默认部门改编码后重启不补建", db.query(Department).count() == n_before
          and db.query(Department).filter(Department.code == "XCB").count() == 0)
    xcb.code = "XCB"
    db.commit()
    old_id, odoc_id = old.id, odoc.id
    db.close()
    check("移交后原部门读不到", c.get(f"/api/trials/{old_id}", headers=SC).status_code == 403
          and odoc_id not in ids(c.get("/api/documents", headers=SC).json()))

    # 数据管理：编辑、归档、导入导出
    e1 = c.put(f"/api/trial-data/trials/{tid9}", headers=SL, json={"unit": "某局", "problem_type": "违反廉洁纪律", "opened_at": "2026-10-08"})
    check("数据管理：修改建档信息", e1.status_code == 200 and e1.json()["unit"] == "某局" and e1.json()["opened_at"] == "2026-10-08")
    check("数据管理：日期格式错误 400", c.put(f"/api/trial-data/trials/{tid9}", headers=SL, json={"opened_at": "abc"}).status_code == 400)
    with scoped("AJSL") as s9:
        s9.get(Trial, tid9).status = "已定稿"
        s9.commit()
    check("数据管理：已定稿事项不能改已有内容，可补空项",
          c.put(f"/api/trial-data/trials/{tid9}", headers=SL, json={"unit": "改"}).status_code == 400
          and c.put(f"/api/trial-data/trials/{tid9}", headers=SL, json={"rank": "正科级"}).status_code == 200)
    n0 = c.get("/api/trial-dashboard", headers=SL).json()["kpi"]
    check("数据管理：归档后台账与统计不计，可恢复",
          c.post(f"/api/trial-data/trials/{tid9}/archive", headers=SL, json={"archived": True}).status_code == 200
          and tid9 not in ids(c.get("/api/trials?per_page=200", headers=SL).json())
          and c.get("/api/trial-dashboard", headers=SL).json()["kpi"]["total"] == n0["total"] - 1
          and tid9 in ids(c.get("/api/trial-data/trials?archived=1&per_page=200", headers=SL).json())
          and c.post(f"/api/trial-data/trials/{tid9}/archive", headers=SL, json={"archived": False}).status_code == 200
          and tid9 in ids(c.get("/api/trials?per_page=200", headers=SL).json()))
    from openpyxl import Workbook, load_workbook  # noqa: E402
    x = load_workbook(io.BytesIO(c.get("/api/trial-data/trials/export?archived=all", headers=SL).content)).active
    check("数据管理：导出 Excel", x.max_row >= 2 and x.cell(1, 1).value == "事项名称", f"{x.max_row - 1} 行")
    wb = Workbook()
    ws = wb.active
    ws.append(["事项名称", "被审查调查人", "单位职务", "立案时间"])
    ws.append(["", f"导入甲{TAG}", "某单位", "2026/9/1"])
    ws.append(["=1+1", f"导入乙{TAG}", "", "不是日期"])
    ws.append([f"审理室审理{TAG}", f"审理丁{TAG}", "", ""])
    ws.append(["", "", "只有单位", ""])
    buf = io.BytesIO()
    wb.save(buf)
    im = c.post("/api/trial-data/trials/import", headers=SL, files={"file": ("导入.xlsx", buf.getvalue())}).json()
    check("数据管理：批量导入逐行校验（错误日期 / 重复 / 缺名称跳过）", im.get("created") == 1 and im.get("skipped_total") == 3, str(im)[:200])
    check("数据管理：非 Excel 文件 400", c.post("/api/trial-data/trials/import", headers=SL, files={"file": ("a.xlsx", b"abc")}).status_code == 400)
    tp = load_workbook(io.BytesIO(c.get("/api/trial-data/trials/template", headers=SL).content)).active
    check("数据管理：导入模板", tp.cell(1, 2).value == "被审查调查人")
    dash = c.get("/api/trial-dashboard", headers=SL).json()
    check("统计面板：口径自洽", sum(x["count"] for x in dash["by_status"]) == dash["kpi"]["total"] == sum(
        x["count"] for x in dash["by_accept"]) and len(dash["monthly"]) == 12 and dash["readonly"] is False)

    # ---------------- 16. 证据指引：进入问答与知识库，带标注 ----------------
    from app import kb_export  # noqa: E402
    from app.rag import retrieve  # noqa: E402
    db = SessionLocal()
    kb = kb_export.build(db)
    g = {k: v for k, v in kb.items() if "证据指引" in k}
    check("证据指引：5 部进入知识库同步清单", len(g) == 5, "、".join(g))
    check("证据指引：文首标注不作定性量纪依据", all("不作为定性量纪的条款依据" in v["text"] and "业务指引" in v["text"] for v in g.values()))
    link = [v for k, v in kb.items() if "衔接" in k]
    ref = [v for k, v in kb.items() if "取证要点" in k or "构成要件与量刑" in k]
    check("原系统的衔接文件、实务整理进入知识库并带标注", len(link) == 2 and len(ref) == 2
          and all("必须核对原件" in v["text"] and "（待核对原件）" in v["text"] for v in link)
          and all("不得作为依据引用" in v["text"] and "（参考资料）" in v["text"] for v in ref), f"共 {len(kb)} 部")
    check("证据指引：现行有效法规不带该标注", "不作为定性量纪" not in kb["中国共产党纪律处分条例.md"]["text"])
    hits = retrieve.retrieve(db, "认定受礼行为应当收集哪些主体身份证据")["hits"]
    check("证据指引：法规问答能检索到并带标注", any(h["status"] == "业务指引" and "受礼" in h["regulation"] and h["note"] for h in hits),
          "；".join(f"{h['regulation'][:24]} {h['article_no']}" for h in hits[:3]))
    check("不完整的 1997 年《刑法》不进问答与知识库", not any(k.startswith("中华人民共和国刑法") for k in kb) and not any(
        h["regulation"] == "中华人民共和国刑法" for h in retrieve.retrieve(db, "刑法第二十五条 共同犯罪是指二人以上共同故意犯罪")["hits"]))
    h0 = retrieve.retrieve(db, "党员受到警告处分一年内")["hits"]
    check("正式条款优先于参考资料", h0 and h0[0]["status"] == "现行有效", f"{h0[0]['regulation']} {h0[0]['article_no']}" if h0 else "")
    db.close()
    # 升级补齐：老库缺的法规按夹具补入一次；管理员改过的状态、已有条文不动
    from app import demo_data  # noqa: E402
    from app.models import Regulation, RegulationArticle  # noqa: E402
    db = SessionLocal()
    wz = db.query(Regulation).filter(Regulation.title == "中国共产党问责条例").one()
    n_art = db.query(RegulationArticle).filter(RegulationArticle.regulation_id == wz.id).count()
    db.query(RegulationArticle).filter(RegulationArticle.regulation_id == wz.id).delete()
    db.delete(wz)
    gd = db.query(Regulation).filter(Regulation.status == "业务指引").first()
    gd_id, gd.status = gd.id, "未核实"
    total = db.query(Regulation).count()
    dirty = (db.query(RegulationArticle).join(Regulation, Regulation.id == RegulationArticle.regulation_id)
             .filter(Regulation.title.contains("衔接办法")).order_by(RegulationArticle.id.desc()).first())
    clean_text, dirty_id = dirty.content, dirty.id
    dirty.content = clean_text + "程思律师简介……工作电话"
    db.get(PlatformMeta, demo_data.GUIDES_KEY).value = "v2"
    db.commit()
    n_add = demo_data.ensure_guides(db)
    wz2 = db.query(Regulation).filter(Regulation.title == "中国共产党问责条例").one_or_none()
    check("升级补齐：缺的法规按夹具补入（条文齐全），管理员改过的状态不覆盖", n_add == 2 and wz2 is not None
          and db.query(RegulationArticle).filter(RegulationArticle.regulation_id == wz2.id).count() == n_art
          and db.get(Regulation, gd_id).status == "未核实" and db.query(Regulation).count() == total, f"补入 {n_add} 部")
    check("升级补齐：条文末尾的网页残留被清掉，正文不变", db.get(RegulationArticle, dirty_id).content == clean_text)
    left = [a.id for a in db.query(RegulationArticle).all() if any(j in a.content for j in demo_data._JUNK)]
    check("法规库里没有网页残留", not left, str(left[:5]))
    check("升级补齐：只执行一次", demo_data.ensure_guides(db) == 0)
    db.get(Regulation, gd_id).status = "业务指引"
    db.commit()
    db.close()
    # 党纪法规库补入：客户法规包里核对为现行有效（问答库 + 清风智鉴）、平台还没有的法规
    from app import refcheck  # noqa: E402
    db = SessionLocal()
    SRC = "中央纪委国家监委网站党纪法规库"
    ccdi = db.query(Regulation).filter(Regulation.source.startswith(SRC)).all()
    n_ccdi_art = db.query(RegulationArticle).filter(RegulationArticle.regulation_id.in_([r.id for r in ccdi])).count()
    titles = [t for (t,) in db.query(Regulation.title).all()]
    dup = [(a, b) for i, a in enumerate(titles) for b in titles[i + 1:] if kb_export.same_law(a, b)]
    check("党纪法规库补入：95 部现行有效法规、3632 条/段，与平台已有法规不重复",
          len(ccdi) == 95 and n_ccdi_art == 3632 and all(r.status == "现行有效" and r.is_official for r in ccdi) and not dup,
          f"{len(ccdi)} 部 {n_ccdi_art} 条；重复 {dup[:2]}")
    kb = kb_export.build(db)
    jd = kb.get("党政机关国内公务接待管理规定.md", {})
    check("补入的法规进入知识库同步清单（按简称命名、带来源）", len(kb) >= 28 + 95 and "第二十六条" in jd.get("text", "")
          and "中国共产党党务公开条例（试行）.md" in kb
          and not any(k.startswith("中华人民共和国刑法") for k in kb), f"共 {len(kb)} 部")
    hits = retrieve.retrieve(db, "国内公务接待应当坚持有利公务、务实节俭、严格标准、简化礼仪的原则")["hits"]
    check("补入的法规能在法规问答里检索到", any(h["regulation"] == "党政机关国内公务接待管理规定" and h["article_no"] == "第三条"
                                    for h in hits), "；".join(f"{h['regulation'][:20]} {h['article_no']}" for h in hits[:3]))
    seg_bad = []
    for r in ccdi:
        nos = [no for (no,) in db.query(RegulationArticle.article_no).filter(RegulationArticle.regulation_id == r.id)
               .order_by(RegulationArticle.id)]
        body = [n for n in nos if n != "序言"]
        if nos and nos[-1].endswith("段") and body != [f"第{i}段" for i in range(1, len(body) + 1)]:
            seg_bad.append(r.title[:20])
    check("意见、决定类按段拆分，段号连续", not seg_bad, "、".join(seg_bad[:3]))
    rc = refcheck.check_refs(db, [{"law": "监察法", "article_no": "第十一条"}, {"law": "中国共产党党务公开条例（试行）", "article_no": "第五条"},
                                  {"law": "宪法", "article_no": "第一百二十七条"}, {"law": "信访工作条例", "article_no": "第九十条"}])
    mon = db.get(RegulationArticle, rc[0]["matched_article_id"]) if rc[0]["matched_article_id"] else None
    check("条款引用核对：新补入的法规可核对，《监察法》不会落到《监察法实施条例》",
          [x["status"] for x in rc] == ["ok", "ok", "ok", "bad"] and mon is not None
          and db.get(Regulation, mon.regulation_id).title == "中华人民共和国监察法", "；".join(f"{x['law']} {x['status']}" for x in rc))
    # 升级补齐：缺的补入一次，之后不再执行
    xf = db.query(Regulation).filter(Regulation.title == "信访工作条例").one()
    n_xf = db.query(RegulationArticle).filter(RegulationArticle.regulation_id == xf.id).count()
    db.query(RegulationArticle).filter(RegulationArticle.regulation_id == xf.id).delete()
    db.delete(xf)
    db.get(PlatformMeta, demo_data.CCDI_KEY).value = "v0"
    db.commit()
    n_add = demo_data.ensure_ccdi(db)
    xf2 = db.query(Regulation).filter(Regulation.title == "信访工作条例").one_or_none()
    check("党纪法规库升级补齐：缺的补入（条文齐全），已有的不重复", n_add == 1 and xf2 is not None and db.query(RegulationArticle)
          .filter(RegulationArticle.regulation_id == xf2.id).count() == n_xf == 50
          and db.query(Regulation).filter(Regulation.source.startswith(SRC)).count() == 95, f"补入 {n_add} 部")
    check("党纪法规库升级补齐：只执行一次", demo_data.ensure_ccdi(db) == 0)
    db.close()
    # 随代码提供的知识库成品与当前导出一致（CTAS_KB_SNAPSHOT 指向 knowledge_base 目录时检查）
    snap = os.environ.get("CTAS_KB_SNAPSHOT", "")
    if snap and os.path.isdir(snap):
        db = SessionLocal()
        cur = kb_export.build(db)
        db.close()
        man = json.load(open(os.path.join(snap, "manifest.json"), encoding="utf-8"))
        check("knowledge_base 成品与法规库一致", set(man) == set(cur) and all(
            open(os.path.join(snap, f), encoding="utf-8").read() == v["text"] for f, v in cur.items()), f"{len(man)} 部")
    # 法规库同步到全部租户：平台租户入库一次、复制到各部门租户；按租户记录与比对；管理员请求同步（模拟配置，不改真实设置）
    from app import kb_sync, nexent_client as nx  # noqa: E402
    k1, k2 = by_code["JC1"]["id"], by_code["JC2"]["id"]
    E1, E2 = "ctas-jc1@ctas.local", "ctas-jc2@ctas.local"
    real = nx.load_settings
    nx.load_settings = lambda: {**real(), "tenant_mode": "per_dept", "dept_tenants": {
        str(k1): {"api_key": "k", "email": E1}, str(k2): {"api_key": "k", "email": E2}}}
    db = SessionLocal()
    try:
        cur = kb_export.build(db)
        man = {f: {"fingerprint": v["fingerprint"], "title": v["title"]} for f, v in cur.items()}
        st0 = kb_sync.status(db)
        check("租户同步状态：未同步时平台与已开通的部门租户都待同步", not st0["configured"]
              and sorted(t["dept_id"] for t in st0["tenants"]) == sorted([k1, k2])
              and not any(t["ever"] or t["in_sync"] for t in st0["tenants"])
              and sorted(kb_sync.pending(db)) == sorted(["platform", f"dept:{k1}", f"dept:{k2}"]))
        ok = {"kb": kb_sync.KB_NAME, "index": "i", "still_processing": [], "skipped": 0, "removed": []}
        t0 = time.time()
        res = {**ok, "tenant": "p", "uploaded": len(man), "started": t0, "copies": [
            {**ok, "email": E1, "tenant": "t1", "mode": "copy", "copied": len(man)},
            {"email": E2, "error": "向量模型不一致，按标准流水线入库也失败"}]}
        lines, rc = kb_sync.summary(res)
        check("同步摘要：每个租户一行，有租户失败时返回码 4", rc == 4 and len(lines) == 3 and "失败" in lines[2]
              and kb_sync.summary({**res, "copies": res["copies"][:1]})[1] == 0, " / ".join(x.strip() for x in lines))
        kb_sync.record(res, man, email="platform@ctas.local", all_run=True)
        st1 = kb_sync.status(db)
        s1, s2 = (next(t for t in st1["tenants"] if t["dept_id"] == d) for d in (k1, k2))
        check("记录同步结果：平台与复制成功的部门已同步，失败的部门标出原因", st1["in_sync"] and s1["in_sync"]
              and s1["mode"] == "copy" and s1["synced"] == len(man) and not s2["in_sync"] and "不一致" in s2["error"]
              and st1["tenants_in_sync"] == 1 and not st1["all_in_sync"] and kb_sync.pending(db) == [f"dept:{k2}"])
        r403 = c.post("/api/regulations/kb-sync/request", headers=J1).status_code
        rq = c.post("/api/regulations/kb-sync/request", headers=A)
        st2 = c.get("/api/regulations/kb-sync", headers=J1).json()
        check("同步到全部租户：只有平台管理员能请求，请求待执行并留痕", r403 == 403 and rq.status_code == 200
              and st2["request"] and not st2["request"]["stale"] and "request" in kb_sync.pending(db)
              and db.query(AuditLog).filter(AuditLog.action == "regulation_kb_sync_request").count() >= 1)
        fixed = {**res, "copies": [res["copies"][0], {**ok, "email": E2, "tenant": "t2", "mode": "upload",
                                                       "uploaded": len(man), "note": "向量模型不同，按标准流水线入库"}]}
        kb_sync.record({**fixed, "started": t0}, man, all_run=True)          # 请求之前就开始的那一轮：请求保留
        kept = bool(kb_sync.load_request())
        kb_sync.record({**fixed, "started": time.time()}, man, all_run=True)
        st3 = kb_sync.status(db)
        check("请求之后开始的全量同步跑完才清除请求；全部租户已同步", kept and st3["request"] is None and st3["all_in_sync"]
              and next(t for t in st3["tenants"] if t["dept_id"] == k2)["mode"] == "upload" and kb_sync.pending(db) == [])
        art = (db.query(RegulationArticle).join(Regulation, Regulation.id == RegulationArticle.regulation_id)
               .filter(Regulation.title == "信访工作条例").order_by(RegulationArticle.id).first())
        old_text = art.content
        art.content = old_text + "（自检临时修改）"
        db.commit()
        st4 = kb_sync.status(db)
        check("法规改动后：平台与每个部门租户都列为有更新待同步", st4["changed"] == 1 and not st4["in_sync"]
              and all(t["pending"] == 1 and not t["in_sync"] for t in st4["tenants"])
              and sorted(kb_sync.pending(db)) == sorted(["platform", f"dept:{k1}", f"dept:{k2}"]))
        art.content = old_text
        db.commit()
        kb_sync.record({**ok, "tenant": "t1", "index": "i9", "uploaded": 3}, man, email=E1.upper())
        st5 = kb_sync.load_state()
        check("单独同步某个部门租户：记在该部门名下，平台记录不变", st5["tenants"][str(k1)]["index"] == "i9"
              and st5["tenants"][str(k1)]["mode"] == "upload" and st5["platform"]["index"] == "i")
        kb_sync.STATE_FILE.write_text(json.dumps({"kb": kb_sync.KB_NAME, "synced_at": "2026-12-01 10:00", "files": {
            f: m["fingerprint"] for f, m in man.items()}}, ensure_ascii=False), encoding="utf-8")
        st6 = kb_sync.status(db)
        check("旧版同步记录（只记一个租户）按平台租户读取", st6["configured"] and st6["in_sync"]
              and not any(t["ever"] for t in st6["tenants"]))
    finally:
        nx.load_settings = real
        kb_sync.STATE_FILE.unlink(missing_ok=True)
        kb_sync.REQUEST_FILE.unlink(missing_ok=True)
        db.close()
    regs = c.get("/api/regulations", headers=A).json()
    rg = next(r for r in regs if r["status"] == "历史文本")
    check("法规状态：管理员可调整，其他账号不能", c.put(f"/api/regulations/{rg['id']}/status", headers=J1, json={"status": "业务指引"}).status_code == 403
          and c.put(f"/api/regulations/{rg['id']}/status", headers=LD, json={"status": "业务指引"}).status_code == 403
          and c.put(f"/api/regulations/{rg['id']}/status", headers=A, json={"status": "随便"}).status_code == 400
          and c.put(f"/api/regulations/{rg['id']}/status", headers=A, json={"status": "业务指引"}).status_code == 200
          and c.put(f"/api/regulations/{rg['id']}/status", headers=A, json={"status": "历史文本"}).status_code == 200)
    check("审计哈希链完整（移交后）", c.get("/api/audit/verify", headers=A).json().get("valid") is True)

    # ---------------- 部门资料库（公共法规库 + 部门私有库） ----------------
    from app import dept_kb, nexent_client as nx
    from app.models import DeptKbDoc
    J1, j1_me = hdr("jc1")
    J2, _ = hdr("jc2")
    XF, xf_me = hdr("xfs")
    check("部门资料库模块：业务部门默认开通（含已有部门的一次性补开）",
          all("dept-kb" in (m or []) for m in (j1_me["modules"], xf_me["modules"])))
    body = f"信访件受理工作细则{TAG}\n第一条 为规范信访件受理……\n" + "受理时应当核对来信要素。" * 200
    up = lambda h, name, text=body, cat="工作制度": c.post(  # noqa: E731
        "/api/dept-kb/upload", headers=h, data={"category": cat},
        files=[("files", (name, io.BytesIO(text.encode("utf-8")), "text/plain"))]).json()
    r1 = up(J1, f"受理细则{TAG}.txt")
    d1 = (r1.get("added") or [{}])[0]
    check("上传本部门资料：抽取正文入库、默认进入智能体", d1.get("chars", 0) > 1000 and d1.get("in_kb") is True
          and d1.get("category") == "工作制度", json.dumps(r1, ensure_ascii=False)[:160])
    check("同一部门重复上传同一文件：跳过不重复入库", len(up(J1, "副本.txt")["skipped"]) == 1)
    check("不支持的格式给出原因", "仅支持" in (up(J1, "a.exe")["failed"] or [{}])[0].get("error", ""))
    rid = d1.get("id")
    j2_list = c.get("/api/dept-kb", headers=J2).json()
    check("别部门看不到：列表、正文、改、删、下载原件一律当不存在",
          rid not in ids(j2_list) and c.get(f"/api/dept-kb/{rid}", headers=J2).status_code == 404
          and c.patch(f"/api/dept-kb/{rid}", headers=J2, json={"in_kb": False}).status_code == 404
          and c.delete(f"/api/dept-kb/{rid}", headers=J2).status_code == 404
          and c.get(f"/api/dept-kb/{rid}/file", headers=J2).status_code == 404)
    r2 = up(J2, f"受理细则{TAG}.txt")
    check("同一文件别的部门可以各自上传（去重只在本部门内）", len(r2["added"]) == 1)
    own = c.get("/api/dept-kb", headers=J1).json()
    check("本部门能查看正文、下载原件", c.get(f"/api/dept-kb/{rid}", headers=J1).json().get("text", "").startswith("信访件受理")
          and c.get(f"/api/dept-kb/{rid}/file", headers=J1).content == body.encode("utf-8") and rid in ids(own))
    check("页面同时给出公共库（法规库）情况", own["public"]["regulations"] > 0 and own["dept"]["name"] == "第一监督检查室")
    adm = c.get("/api/dept-kb", headers=A).json()
    row = next((x for x in adm.get("depts") or [] if x["name"] == "第一监督检查室"), {})
    check("平台管理员：看不到资料，只有各部门数量与同步方式", adm["dept"] is None and adm["admin"] is True
          and row.get("docs", 0) >= 1 and "items" not in adm and f"受理细则{TAG}" not in json.dumps(adm, ensure_ascii=False)
          and c.get(f"/api/dept-kb/{rid}", headers=A).status_code == 403
          and c.post("/api/dept-kb/upload", headers=A, files=[("files", ("x.txt", b"abc", "text/plain"))]).status_code == 403)
    check("委领导：未开通部门资料库模块", c.get("/api/dept-kb", headers=LD).status_code == 403)
    # 同步导出：只含本部门、进入智能体的资料；每段带「本部门资料」标注与同步指纹
    db = SessionLocal()
    jc1_id, jc2_id = by_code["JC1"]["id"], by_code["JC2"]["id"]
    exp1, exp2 = dept_kb.build(db, jc1_id), dept_kb.build(db, jc2_id)
    f1 = next((f for f, v in exp1.items() if v["doc_id"] == rid), "")
    t1 = exp1.get(f1, {}).get("text", "")
    check("同步导出只含本部门资料", f1 and all(v["doc_id"] != rid for v in exp2.values())
          and {v["doc_id"] for v in exp1.values()} == {x.id for x in db.query(DeptKbDoc).filter(DeptKbDoc.dept_id == jc1_id,
                                                                                         DeptKbDoc.in_kb.is_(True))
                                                       .execution_options(tenancy_bypass=True)})
    check("导出内容：每段带「本部门资料」标注、文首有性质说明与同步指纹",
          "（本部门资料）第1段" in t1 and "不是法规依据" in t1 and f"同步指纹 {exp1[f1]['fingerprint']}" in t1
          and t1.count("## ") >= 3, f"{t1.count('## ')} 段")
    db.close()
    # 同步状态：未同步 → 记录后已同步 → 改标题后旧文件待移除、新文件待同步 → 移出智能体
    man = {f: {"fingerprint": v["fingerprint"], "title": v["title"], "doc_id": v["doc_id"]} for f, v in exp1.items()}
    dept_kb.record(jc1_id, {"kb": dept_kb.KB_NAME, "index": "t", "still_processing": []}, man)
    st = c.get("/api/dept-kb", headers=J1).json()
    check("记录同步结果后显示已同步", st["sync"]["in_sync"] and next(x for x in st["items"] if x["id"] == rid)["sync"] == "synced")
    c.patch(f"/api/dept-kb/{rid}", headers=J1, json={"title": f"受理细则（修订）{TAG}"})
    st = c.get("/api/dept-kb", headers=J1).json()
    check("改标题：新文件待同步，旧文件列为待移除", next(x for x in st["items"] if x["id"] == rid)["sync"] == "new"
          and f"受理细则{TAG}" in st["sync"]["removed"] and not st["sync"]["in_sync"])
    c.patch(f"/api/dept-kb/{rid}", headers=J1, json={"in_kb": False})
    db = SessionLocal()
    check("移出智能体：不再导出，资料仍在库里", all(v["doc_id"] != rid for v in dept_kb.build(db, jc1_id).values())
          and c.get(f"/api/dept-kb/{rid}", headers=J1).status_code == 200)
    # 待同步部门：只列已开通本部门租户的部门（模拟配置，不改真实设置）
    real = nx.load_settings
    nx.load_settings = lambda: {**real(), "tenant_mode": "per_dept",
                                "dept_tenants": {str(jc1_id): {"api_key": "k", "email": "ctas-jc1@ctas.local"}}}
    try:
        rows = dept_kb.pending(db)
        check("定时同步只挑有变化、且已开通租户的部门", rows == [f"{jc1_id}:JC1:ctas-jc1@ctas.local"], str(rows))
        check("联动状态：开通的部门已联动，未开通的提示", dept_kb.agent_link(jc1_id) == "linked"
              and dept_kb.agent_link(jc2_id) == "not_opened")
    finally:
        nx.load_settings = real
    db.close()
    check("删除资料：原件一并删除", c.delete(f"/api/dept-kb/{rid}", headers=J1).status_code == 200
          and not os.path.exists(os.path.join(os.environ["CTAS_DEPT_KB_DIR"], str(jc1_id), f"{rid}.txt"))
          and c.get(f"/api/dept-kb/{rid}", headers=J1).status_code == 404)
    j1d = next(d for d in c.get("/api/departments", headers=A).json()["items"] if d["code"] == "JC1")
    put_dept(j1d, [m for m in j1d["modules"] if m != "dept-kb"])
    J1, _ = hdr("jc1")
    check("部门未开通资料库模块：接口 403", c.get("/api/dept-kb", headers=J1).status_code == 403)
    put_dept(j1d, j1d["modules"])
    check("审计哈希链完整（部门资料库）", c.get("/api/audit/verify", headers=A).json().get("valid") is True)

    # ---------------- 17. 十一个业务板块：数据只在本部门 ----------------
    XF, xf_me = hdr("xfs")
    AG, _ = hdr("ajgl")
    check("板块按部门开通：信访室有智慧信访、没有巡察和案管", {"petition", "kb"} <= set(xf_me["modules"] or [])
          and not ({"inspection", "case-mgmt", "conduct"} & set(xf_me["modules"] or [])))
    pid = c.post("/api/petition/items", headers=XF, json={"content": f"反映某县某局张某某{TAG}收受礼金两万元", "channel": "来信"}).json().get("id")
    xf_items = c.get("/api/petition/items", params={"q": TAG}, headers=XF).json()
    check("信访件保存在本部门、编号为 XF+日期+序号", pid in ids(xf_items)
          and str(next((x for x in xf_items["items"] if x["id"] == pid), {}).get("code", "")).startswith("XF"))
    check("未开通智慧信访的部门：接口 403", c.get("/api/petition/items", headers=J1).status_code == 403
          and c.post("/api/petition/extract", headers=AG, json={"text": "反映张某某收受礼金"}).status_code == 403)
    check("平台管理员看不到部门信访件", pid not in ids(c.get("/api/petition/items", params={"q": TAG}, headers=A).json()))
    check("别部门不能删本部门的信访件", c.delete(f"/api/petition/items/{pid}", headers=A).status_code == 404)
    rel = c.post("/api/integrity/relations", headers=J1, json={"person": f"测{TAG}", "related_name": f"亲{TAG}", "relation_type": "亲属"}).json().get("id")
    p2 = c.get("/api/integrity/profile", params={"name": f"测{TAG}"}, headers=SC).json()
    check("廉政画像的关系只在本部门（审查调查室看不到第一监督检查室录入的）", rel and not p2.get("relations")
          and c.delete(f"/api/integrity/relations/{rel}", headers=SC).status_code == 404)
    check("线索研判只关联本部门记录", all(r["kind"] in ("案件线索", "信访件") for r in c.post(
        "/api/clue/analyze", headers=J1, json={"text": f"反映张某某{TAG}收受礼金两万元，有转账记录"}).json().get("related", [])))
    c.delete(f"/api/integrity/relations/{rel}", headers=J1)
    c.delete(f"/api/petition/items/{pid}", headers=XF)
    check("工作台按开通的板块显示台账", "petition" in {t["module"] for t in c.get("/api/workbench", headers=XF).json()["tools"]}
          and "petition" not in {t["module"] for t in c.get("/api/workbench", headers=J1).json()["tools"]})

    # ---------------- 18. 清风智鉴：公共库管理员维护、全部门可查；本部门资料只本部门可见 ----------------
    def kb_up(h, name, text):
        return c.post("/api/kb/import", headers=h, files=[("files", (name, text.encode("utf-8"), "text/plain"))],
                      data={"doc_type": "auto", "line": "", "source": "自检"}).json()
    pub = kb_up(A, f"关于严肃换届纪律的通知{TAG}.txt", f"为严肃换届纪律{TAG}，严禁拉票贿选，严禁买官卖官。违者依照纪律处分条例严肃处理。")
    pub_id = (pub.get("added") or [{}])[0].get("id")
    check("管理员导入进公共库、自动编号与打标", pub_id and (pub["added"][0]["code"] or "").startswith("KB-")
          and pub["added"][0]["tags"], json.dumps(pub.get("added"), ensure_ascii=False)[:160])
    mine = kb_up(XF, f"信访受理工作细则{TAG}.txt", f"信访件受理{TAG}：实名举报应在十五个工作日内告知受理情况。")
    mid = (mine.get("added") or [{}])[0].get("id")
    check("部门导入进本部门资料（KB-BM）", mid and "-BM-" in (mine["added"][0]["code"] or ""))
    seen = lambda h: ids(c.get("/api/kb/docs", params={"q": TAG, "size": 50}, headers=h).json())  # noqa: E731
    check("公共库全部门可查；本部门资料别部门、平台管理员都看不到", pub_id in seen(J1) and pub_id in seen(XF)
          and mid in seen(XF) and mid not in seen(J1) and mid not in seen(A)
          and c.get(f"/api/kb/docs/{mid}", headers=J1).status_code == 404)
    r = c.post("/api/kb/batch", headers=XF, json={"ids": [pub_id], "action": "delete"}).json()
    check("部门不能删改公共库（批量操作跳过并说明原因）", r.get("done") == 0 and r.get("skipped")
          and c.put(f"/api/kb/docs/{pub_id}", headers=XF, json={"tags": ["x"]}).status_code == 403)
    r = c.post("/api/kb/batch", headers=J1, json={"ids": [mid], "action": "delete"}).json()
    check("别部门批量删除本部门资料：当作不存在", r.get("done") == 0 and r.get("missing") == 1 and mid in seen(XF))
    b = c.post("/api/kb/brief", headers=XF, json={"ids": [pub_id, mid]}).json()
    check("删除前核对清单标出能删的与会跳过的", {x["id"]: x["writable"] for x in b["items"]} == {pub_id: False, mid: True})
    check("委领导只读：能查、不能导入", LD and c.get("/api/kb/docs", headers=LD).status_code == 200
          and c.post("/api/kb/import", headers=LD, files=[("files", ("x.txt", b"abc", "text/plain"))]).status_code == 403)
    again = kb_up(XF, f"信访受理工作细则{TAG}.txt", f"信访件受理{TAG}：实名举报应在十五个工作日内告知受理情况。")
    check("重复导入先暂存待确认，不直接入库", not again.get("added") and again.get("duplicates"))
    c.post("/api/kb/import/confirm", headers=XF, json={"items": [{"token": d["token"], "action": "skip"} for d in again["duplicates"]]})

    # ---------------- 19. 知识库管理工具：星链云图、下钻、标签规范、导出、重建索引 ----------------
    g = c.get("/api/kb/graph", params={"mode": "tag"}, headers=XF).json()
    check("星链云图：热度最高的节点居中（不写死），节点带至多 3 篇证据文档", bool(g["nodes"])
          and next(n for n in g["nodes"] if n["key"] == g["center"])["heat"] == max(n["heat"] for n in g["nodes"])
          and all(len(n["docs"]) <= 3 for n in g["nodes"]))
    ge = c.get("/api/kb/graph", params={"mode": "entity"}, headers=XF).json()
    check("实体模式如实给出识别率与噪声数，节点只有人物 / 机构 / 法规", {"entity_rate", "entity_noise", "docs_with_entities"} <= set(ge["quality"])
          and all(n["type"] in ("人物", "机构", "法规") for n in ge["nodes"]))
    check("实体下钻：键格式不对返回 400", c.get("/api/kb/entity/detail", params={"key": "张三"}, headers=XF).status_code == 400)
    auto = [t for t in (mine["added"][0].get("tags") or []) if t]
    if auto:
        X, X2 = auto[0], f"{auto[0]}{TAG}"[:30]
        c.post("/api/kb/tags/rename", headers=XF, json={"tag": X, "new": X2})
        nd = kb_up(XF, f"信访受理补充说明{TAG}.txt", f"信访件受理补充{TAG}：实名举报应在十五个工作日内告知受理情况，匿名举报按规定处理。")
        nt = (nd.get("added") or [{}])[0].get("tags") or []
        check("标签规范在新导入时自动套用（只在本部门）", X2 in nt and X not in nt, f"{X}→{X2}：{nt}")
        c.post("/api/kb/batch", headers=XF, json={"ids": [x["id"] for x in nd.get("added") or []], "action": "delete"})
    T1, T2 = f"标{TAG}", f"规{TAG}"
    c.put(f"/api/kb/docs/{mid}", headers=XF, json={"tags": [T1]})
    c.post("/api/kb/tags/click", headers=XF, json={"key": T1})
    td = lambda h: c.get("/api/kb/tags/detail", params={"tag": T1}, headers=h).json()  # noqa: E731
    check("标签下钻：本部门看得到证据文档和点击热度，别部门看不到", mid in ids(td(XF)["docs"]) and td(XF)["clicks"] == 1
          and td(J1)["doc_count"] == 0 and td(J1)["clicks"] == 0)
    r = c.post("/api/kb/tags/rename", headers=XF, json={"tag": T1, "new": T2}).json()
    al = lambda h: c.get("/api/kb/tags/stats", headers=h).json()["aliases"]  # noqa: E731
    check("标签规范：只改本部门文档并留下别名，别部门看不到这条别名", r.get("count") == 1
          and any(a["alias"] == T1 and a["canonical"] == T2 and a["scope"] == "本部门" for a in al(XF))
          and not any(a["alias"] == T1 for a in al(J1)))
    check("只读账号不能做标签规范、导出、重建索引", c.post("/api/kb/tags/rename", headers=LD, json={"tag": T2, "new": T1}).status_code == 403
          and c.get("/api/kb/export", headers=LD).status_code == 403 and c.post("/api/kb/reindex", headers=LD).status_code == 403)
    ex = lambda h: {x["编号"] for x in c.get("/api/kb/export", params={"fmt": "json"}, headers=h).json()["rows"]}  # noqa: E731
    mcode = mine["added"][0]["code"]
    check("数据导出只含当前账号看得到的条目（不含正文）", mcode in ex(XF) and mcode not in ex(J1) and mcode not in ex(A)
          and "正文" not in c.get("/api/kb/export", params={"fmt": "json"}, headers=XF).json()["columns"])
    check("CSV 导出带 BOM（Excel 直接打开不乱码）", c.get("/api/kb/export", params={"fmt": "csv"}, headers=XF).content.startswith("﻿".encode()))
    check("重建索引只处理自己维护的文档", c.post("/api/kb/reindex", headers=XF).json().get("count", 0) >= 1
          and c.post("/api/kb/reindex", headers=J1).json().get("count") == c.get("/api/kb/docs", params={"scope": "dept"}, headers=J1).json()["total"])
    check("纯文本正文下载：本部门可下，别部门 404", TAG in c.get(f"/api/kb/docs/{mid}/text", headers=XF).text
          and c.get(f"/api/kb/docs/{mid}/text", headers=J1).status_code == 404)
    check("版本关联填不存在的编号：明确报错", c.put(f"/api/kb/docs/{mid}", headers=XF, json={"supersedes_code": f"KB-NO-{TAG}"}).status_code == 400)
    check("知识库操作写入审计（标签规范、导出、重建索引）", {"kb_tag_rename", "kb_export", "kb_reindex"} <= {x["action"] for x in c.get(
        "/api/kb/governance/audit", headers=XF).json()["items"]})
    for a in al(XF):
        if a["writable"] and TAG in a["canonical"]:
            c.delete(f"/api/kb/tags/aliases/{a['id']}", headers=XF)
    check("删除标签规范（只能删自己维护的）", not any(TAG in a["canonical"] for a in al(XF)))
    check("本部门批量删除自己的资料", c.post("/api/kb/batch", headers=XF, json={"ids": [mid], "action": "delete"}).json().get("done") == 1
          and mid not in seen(XF))
    check("管理员删除公共库条目", c.post("/api/kb/batch", headers=A, json={"ids": [pub_id], "action": "delete"}).json().get("done") == 1)
    check("知识库操作写入审计（导入、删除）", {"kb_import", "kb_delete"} <= {x["action"] for x in c.get(
        "/api/kb/governance/audit", headers=A).json()["items"]})
    check("审计哈希链完整（板块与清风智鉴）", c.get("/api/audit/verify", headers=A).json().get("valid") is True)

passed = sum(1 for _, ok, _n in RESULTS if ok)
print(f"\n部门隔离自检：{passed}/{len(RESULTS)} 通过")
sys.exit(0 if passed == len(RESULTS) else 1)
