"""纪检监察业务辅助平台 · 全模块功能检查（在容器内、对一次性克隆库运行；不触碰业务库）。

v3 工具化平台：部门数据用演示部门（审查调查室，账号 scdc）检查，系统管理用平台管理员；
业务办理模块（信访 / 线索 / 案件 / 党风 / 巡察 / 预警督办 / 廉政档案）只检查已下线。

用法：由 scripts/run_checks.sh 调用（自动克隆 ctas → ctas_check、拷入 testdata、跑完删除克隆库）。
直接运行时 DATABASE_URL 必须指向非 ctas 的库，否则拒绝执行。

逐模块调用真实接口（含 OCR / ASR / Nexent 场景智能体等外部服务），输出：
  可用 / 部分可用 / 不可用 + 说明 + 耗时；末尾汇总，并把结果写入 /tmp/platform_check.json。
标注 [AI] 的项依赖 Nexent 场景智能体（开发环境为线上 API，部署后切本地模型）。
"""
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

_db = os.environ.get("DATABASE_URL", "")
if not _db or urllib.parse.urlparse(_db.replace("+psycopg", "")).path.strip("/") in ("", "ctas"):
    raise SystemExit("拒绝在业务库上运行：请用 scripts/run_checks.sh（自动克隆一次性检查库 ctas_check）")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.seed import USERS  # noqa: E402

TD = Path(os.environ.get("CTAS_TESTDATA", "/tmp/testdata"))
RESULTS: list[dict] = []
ONLY = set(filter(None, os.environ.get("CHECK_ONLY", "").split(",")))


def rec(group, feature, status, note, t0, ai=False):
    RESULTS.append({"group": group, "feature": feature, "status": status, "note": note, "ai": ai,
                    "ms": int((time.time() - t0) * 1000)})
    print(f"[{status}] {group} · {feature}{' [AI]' if ai else ''} · {note} ({RESULTS[-1]['ms']} ms)", flush=True)


def run(group, feature, fn, ai=False):
    if ONLY and group not in ONLY:
        return
    t0 = time.time()
    try:
        status, note = fn()
    except Exception as e:  # noqa: BLE001
        status, note = "不可用", f"{type(e).__name__}: {str(e)[:200]}"
    rec(group, feature, status, note, t0, ai)


def ok(r):
    return 200 <= r.status_code < 300


def grade(cond_full, cond_partial=True):
    return "可用" if cond_full else ("部分可用" if cond_partial else "不可用")


def up(c, path, rel, H, data=None, timeout=None):
    f = TD / rel
    return c.post(path, headers=H, files={"file": (f.name, f.read_bytes(), "application/octet-stream")}, data=data or {})


with TestClient(app) as c:
    creds = {u[0]: u[1] for u in USERS}

    def login(username):
        r = c.post("/api/auth/login", json={"username": username, "password": creds[username]})
        r.raise_for_status()
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    A = login("admin")              # 平台管理员：系统管理、平台共享内容
    U = login("scdc")               # 演示部门（审查调查室）：各工具的部门数据
    H = login("shenli")             # 案件审理室：审理辅助
    _tl = c.get("/api/trials?per_page=50", headers=H).json()
    TID = next((t["id"] for t in (_tl.get("items") or []) if t.get("status") in ("已报告", "审理中", "已定稿")),
               ((_tl.get("items") or [{}])[0]).get("id") or 0)

    # ================= 工作台 =================
    def f_wb():
        out = []
        for name, h in (("平台管理员", A), ("审查调查室", U), ("案件审理室", H)):
            d = c.get("/api/workbench", headers=h).json()
            tools = d.get("tools") or []
            out.append(f"{name}：工具 {len(tools)} 个 / 本部门数据 {sum(t.get('total', 0) for t in tools)} 条 / 审理待办 {d['totals']['pending']}")
        return "可用", "；".join(out)
    run("工作台", "本部门工具数据 + 审理待办", f_wb)

    def f_retired():
        paths = ("/api/archives", "/api/petitions", "/api/clue", "/api/cases", "/api/conduct", "/api/inspections", "/api/integrity/list",
                 "/api/stats", "/api/data-intake/overview", "/api/alerts/hub", "/api/alerts/scan")
        codes = {p: (c.post(p, headers=A) if p.endswith("scan") else c.get(p, headers=A)).status_code for p in paths}
        bad = {k: v for k, v in codes.items() if v not in (404, 405)}
        return grade(not bad, False), f"{len(paths) - len(bad)}/{len(paths)} 个业务接口已下线{('；仍可访问 ' + str(bad)) if bad else ''}"
    run("工作台", "业务办理模块已下线", f_retired)

    def f_ctx():
        r = c.get(f"/api/nexent/context/trial/{TID}", headers=H)
        n = r.json().get("chars") if ok(r) else 0
        return grade(ok(r) and (n or 0) > 100), f"审理事项上下文 {n if ok(r) else r.status_code} 字"
    run("审理台账", "AI 协审上下文", f_ctx)

    # ================= 审理 =================
    def f_trial():
        tid = TID
        steps = []
        for path in ("summarize", "evidence-check", "procedure-check", "sentencing-ref"):
            r = c.post(f"/api/trials/{tid}/{path}", headers=H, json={})
            steps.append(f"{path}:{r.status_code}")
        r = c.get(f"/api/trials/{tid}/sentencing-reasoning", headers=H)
        steps.append(f"量纪说理:{r.status_code}")
        cat = r.json().get("category", "—") if ok(r) else "—"
        r = c.post(f"/api/trials/{tid}/report", headers=H, json={"note": "", "template_id": None, "refs": [], "light_keys": [], "heavy_keys": []})
        steps.append(f"报告:{r.status_code}")
        rep = c.get(f"/api/trials/{tid}/report", headers=H)
        content = rep.json().get("content", "") if ok(rep) else ""
        bad = [s for s in steps if not s.endswith(":200")]
        return grade(not bad and len(content) > 500, len(content) > 0), f"{'；'.join(steps)}；定性 {cat}；报告 {len(content)} 字"
    run("审理台账", "阅卷 → 证据链 → 程序 → 量纪 → 报告", f_trial)

    def f_trial_misc():
        a = c.get("/api/trials?per_page=50", headers=H)
        s = c.get("/api/trials/stats", headers=H)
        ap = c.get("/api/appeals", headers=H)
        return grade(ok(a) and ok(s) and ok(ap)), f"审理事项 {a.json().get('total') if ok(a) else a.status_code}；统计 {s.status_code}；申诉复查 {ap.json().get('total') if ok(ap) else ap.status_code} 件"
    run("审理台账", "台账 / 统计 / 申诉复查", f_trial_misc)

    def f_mat():
        ck = c.get("/api/trial-materials/checklist", headers=H).json()
        items = ck.get("required") if isinstance(ck, dict) else ck
        cat = (ck.get("categories") or ["审查调查报告"])[0] if isinstance(ck, dict) else "审查调查报告"
        r = c.post("/api/trial-materials", headers=H, json={"trial_id": TID, "category": cat, "name": "功能检查-材料"})
        if not ok(r):
            return "不可用", f"登记材料失败 {r.status_code} {r.text[:100]}"
        mid = r.json().get("id")
        r2 = up(c, f"/api/trial-materials/{mid}/ocr", "01_手写材料_OCR/打印件_公文_对照样张.png", H)
        if not ok(r2):
            return "部分可用", f"清单 {len(items or [])} 项；材料 OCR {r2.status_code} {r2.text[:120]}"
        n = r2.json().get("ocr_chars") or 0
        comp = c.post("/api/trial-materials/completeness", headers=H, json={"trial_id": TID})
        return grade(ok(r2) and n > 50 and ok(comp), ok(r2)), f"清单 {len(items or [])} 项；材料 OCR {r2.status_code}，{n} 字；完整度 {comp.status_code}"
    run("送审材料", "登记 + 材料 OCR + 完整度", f_mat)

    # ================= 数据分析（部门数据） =================
    DS = {}

    def f_datasets():
        out, good = [], 0
        for fname, expect in [("公职人员名册.xlsx", 8), ("惠民补贴发放明细.xlsx", 8), ("房产登记信息.xlsx", 6), ("工商登记_法人及股东.xlsx", 5)]:
            f = TD / "08_监督模型数据集" / fname
            r = c.post(f"/api/datasets/upload?name={urllib.parse.quote('检查-' + fname)}&note=TestData", headers=U,
                       files={"file": (fname, f.read_bytes(), "application/octet-stream")})
            rows = r.json().get("row_count") if ok(r) else None
            DS[fname] = r.json() if ok(r) else {}
            good += rows == expect
            out.append(f"{fname.split('.')[0]} {rows}/{expect}")
        return grade(good == 4, good > 0), "；".join(out)
    run("数据碰撞", "数据集接入（4 张表）", f_datasets)

    MODEL = {}

    def f_model():
        a, b = DS.get("公职人员名册.xlsx", {}), DS.get("惠民补贴发放明细.xlsx", {})
        if not a.get("id") or not b.get("id"):
            return "不可用", "数据集未接入"
        r = c.post("/api/supervise/models/build", headers=U, json={
            "name": "检查-公职人员违规领取惠民补贴", "dataset_a": a["id"], "dataset_b": b["id"],
            "join_key_a": "身份证号", "join_key_b": "身份证号", "rule": "intersection", "severity": "高"})
        if not ok(r):
            return "不可用", f"建模失败 {r.status_code} {r.text[:120]}"
        key = MODEL["key"] = r.json()["key"]
        run_ = c.post(f"/api/supervise/models/{key}/run", headers=U, json={})
        hits = run_.json().get("total_hits") if ok(run_) else run_.text[:80]
        made = run_.json().get("upserted") if ok(run_) else None
        return grade(hits == 5 and (made or 0) > 0, ok(run_)), f"名册∩补贴 命中 {hits}（期望 5）；写入命中清单 {made} 条"
    run("数据碰撞", "零代码碰撞建模 → 运行 → 命中", f_model)

    def f_hits():
        key = MODEL.get("key", "")
        lst = c.get(f"/api/alerts?model_key={key}", headers=U)
        hits = lst.json() if ok(lst) else []
        fb = c.post(f"/api/alerts/{hits[0]['id']}/feedback", headers=U, json={"verdict": "属实"}) if hits else None
        st = c.get("/api/alerts/feedback/stats", headers=U)
        return grade(ok(lst) and len(hits) == 5 and fb is not None and ok(fb) and ok(st)), \
            f"命中清单 {len(hits)} 条；反馈 {fb.status_code if fb else '—'}；误报统计 {st.status_code}"
    run("数据碰撞", "命中清单 / 误报反馈", f_hits)

    def f_bank():
        out, good = [], 0
        cases = [("工商银行_个人流水_2024.xlsx", 26), ("招商银行_个人流水_2024.csv", 10), ("建设银行_对公流水_多行抬头.xlsx", 9),
                 ("农业银行_流水_GBK编码.csv", 8), ("邮政储蓄银行_流水_收支两列.xlsx", 9)]
        for fname, expect in cases:
            r = up(c, "/api/bank/parse", f"02_银行流水/{fname}", U)
            rows = (r.json().get("qc") or {}).get("parsed_rows") if ok(r) else None
            good += rows == expect
            out.append(f"{fname[:4]} {rows}/{expect}")
        r = up(c, "/api/bank/parse", "02_银行流水/农商行_非标表头_需人工映射.xlsx", U)
        pend = r.json().get("pending") if ok(r) else None
        out.append(f"农商行待映射 {pend}")
        pr = up(c, "/api/bank/parse", "02_银行流水/工商银行_个人流水_2024.xlsx", U).json()
        cf = up(c, "/api/bank/confirm", "02_银行流水/工商银行_个人流水_2024.xlsx", U,
                data={"mapping": json.dumps(pr.get("suggested") or {}, ensure_ascii=False), "header_row": str(pr.get("header_row") or 0)})
        out.append(f"入库 {cf.status_code}{'' if ok(cf) else ' ' + cf.text[:100]}")
        return grade(good == len(cases) and ok(cf), good > 0), "；".join(out)
    run("资金分析", "6 家银行流水解析 + 入库分析", f_bank)

    # ================= 材料与文书 =================
    def f_ocr():
        out, good = [], 0
        for rel, need in (("01_手写材料_OCR/手写_检举控告信.jpg", 100), ("01_手写材料_OCR/打印件_公文_对照样张.png", 100),
                          ("01_手写材料_OCR/手写_谈话笔录_扫描件_2页.pdf", 150)):
            r = up(c, "/api/ocr", rel, A)
            n = len(r.json().get("text", "")) if ok(r) else 0
            good += n >= need
            out.append(f"{Path(rel).stem[:8]} {n}字{'' if ok(r) else '(' + str(r.status_code) + ')'}")
        return grade(good == 3, good > 0), "；".join(out)
    run("材料识别", "手写 / 打印 / 多页 PDF", f_ocr)

    def f_asr():
        out, good = [], 0
        for rel in ("06_录音转录/谈话录音_片段1.mp3", "06_录音转录/谈话录音_片段1.wav"):
            r = up(c, "/api/asr", rel, A)
            t = r.json().get("text", "") if ok(r) else ""
            good += len(t) > 20
            out.append(f"{Path(rel).suffix} {len(t)}字{'' if ok(r) else '(' + str(r.status_code) + ' ' + r.text[:60] + ')'}")
        return grade(good == 2, good > 0), "；".join(out)
    run("谈话录音", "音频转写（mp3 / wav）", f_asr)

    def f_minutes():
        r = up(c, "/api/transcripts/upload", "06_录音转录/谈话录音_片段2.mp3", U, data={"lang": "zh", "speaker_count": "0"})
        if not ok(r):
            return "不可用", f"上传 {r.status_code} {r.text[:80]}"
        tid = r.json()["id"]
        d = c.get(f"/api/transcripts/{tid}", headers=U).json()
        m = c.post(f"/api/transcripts/{tid}/minutes", headers=U)
        mm = c.get(f"/api/transcripts/{tid}/minutes", headers=U).json() if ok(m) else {}
        status = mm.get("minutes_status") or mm.get("status")
        body = json.dumps(mm.get("minutes") or mm, ensure_ascii=False)
        return grade(d.get("status") == "完成" and status == "完成" and len(body) > 100, d.get("status") == "完成"), \
            f"转写 {d.get('status')}（{len(d.get('text') or '')} 字）；纪要 {status}（{len(body)} 字符）"
    run("谈话录音", "转写任务 + 会议纪要", f_minutes, ai=True)

    def f_scan_pdf():
        r = up(c, "/api/ocr", "09_扫描件/归档文书_扫描件_3页.pdf", U)
        n = len(r.json().get("text", "")) if ok(r) else 0
        return grade(ok(r) and n > 50, ok(r)), f"识别 {r.status_code}（{r.json().get('engine', '') if ok(r) else r.text[:80]}，{n} 字）"
    run("材料识别", "多页扫描 PDF", f_scan_pdf)

    def f_tpl():
        r = up(c, "/api/documents/templates/upload", "04_文书模板/初步核实情况报告_模板.docx", U, data={"name": "检查-初核报告模板", "doc_type": "初核报告"})
        if not ok(r):
            return "不可用", f"上传 {r.status_code} {r.text[:100]}"
        tid, fields = r.json().get("id"), [x["key"] for x in r.json().get("fields", [])]
        sample = {"被反映人": "赵某", "线索来源": "审计移交", "承办部门": "第三纪检监察室", "日期": "2026年11月20日",
                  "核查组成员": "王某、刘某", "基本情况": "赵某，男，1978年生，某镇农业服务中心主任。",
                  "核实情况": "经核实，赵某在2024年惠农补贴发放中虚报种植面积，套取补贴资金9.2万元。",
                  "初核意见": "建议予以立案审查调查。"}
        g = c.post("/api/documents/generate", headers=U, json={"template_id": tid, "case_name": "功能检查",
                                                              "fields": {k: sample.get(k, f"{k}内容") for k in fields}})
        mode = g.json().get("mode") if ok(g) else g.text[:80]
        if ok(g) and g.json().get("llm_rejected"):
            mode = f"{mode}（润色改动了事实要素 {g.json().get('llm_missing_fields')}，已按事实保全弃用）"
        lst = c.get("/api/documents", headers=U)
        docs = lst.json() if ok(lst) else []
        docs = docs.get("items", []) if isinstance(docs, dict) else docs
        srcs = sorted({d.get("source") or "" for d in docs})
        return grade(len(fields) >= 8 and ok(g) and ("llm" in str(mode) or "事实保全" in str(mode)), ok(g)), \
            f"模板字段 {len(fields)} 个；生成 {g.status_code}（模式 {mode}）；文书库来源 {srcs}"
    run("文书库", "模板上传 → 智能生成", f_tpl, ai=True)

    def f_verify():
        out = []
        r = up(c, "/api/verify/file", "05_待校验文书/问题文书_初核报告_含错别字与标点错误.docx", A)
        items = r.json().get("items", []) if ok(r) else []
        out.append(f"错别字/标点 {len(items)} 项")
        r = up(c, "/api/verify/file", "05_待校验文书/问题文书_模板占位符未清理.txt", A)
        ph = [i for i in (r.json().get("items", []) if ok(r) else []) if i.get("category") == "占位符残留"]
        out.append(f"占位符 {len(ph)} 项")
        r = up(c, "/api/verify/file", "05_待校验文书/问题文书_条款引用存疑.docx", A)
        cite = [i for i in (r.json().get("items", []) if ok(r) else []) if i.get("category") == "条款引用"]
        out.append(f"条款引用 {len(cite)} 项")
        return grade(len(items) >= 5 and len(ph) >= 2 and len(cite) >= 2, len(items) > 0), "；".join(out)
    run("文书校验", "错别字 / 占位符 / 条款引用", f_verify)

    def f_standardize():
        """公文规范化工作台：导入不规范素材 → 要素识别 → 规范修正 → GB/T 9704 版式 Word → 修改说明 → 存入文书库。"""
        import io as _io
        import re as _re
        from docx import Document as _Docx
        from docx.oxml.ns import qn as _qn
        out, bad = [], []
        r = up(c, "/api/verify/standardize/import", "05_待校验文书/公文素材_通知_格式不规范.docx", U)
        if not ok(r):
            return "不可用", f"导入 {r.status_code} {r.text[:120]}"
        j = r.json()
        blocks = j["blocks"]
        roles = {b["role"] for b in blocks}
        need = {"title", "recipient", "h1", "h2", "attachment", "signature", "date", "note", "cc", "imprint", "table"}
        if need - roles:
            bad.append(f"未识别要素 {sorted(need - roles)}")
        texts = {b["role"]: b["text"] for b in blocks}
        expect = {"title": "关于开展2026年度廉洁文化建设“进机关”活动的通知",
                  "recipient": "各派驻纪检监察组，委机关各部门：", "date": "2026年11月27日",
                  "cc": "抄送：市委办公室，市政府办公室。"}
        for k, v in expect.items():
            if texts.get(k) != v:
                bad.append(f"{k}={texts.get(k)!r}")
        alltext = "\n".join(b["text"] for b in blocks)
        for want in ("一、总体要求", "（一）开展廉洁教育", "截至2026年12月31日", "1.逐项登记活动开展情况",
                     "附件：1.活动安排表", "必须及时处置", "日常监督……"):
            if want not in alltext:
                bad.append(f"缺「{want}」")
        out.append(f"识别 {len(blocks)} 段 / 要素 {len(roles)} 类；规范修正 {sum(x['count'] for x in j['fix_summary'])} 处；"
                   f"得分 {j['score_before']} → {j['check']['score']}；原稿排版问题 {len(j['style_issues'])} 项")
        if j["check"]["score"] <= j["score_before"] or not j["style_issues"]:
            bad.append("规范化后得分未提升或未检出原稿排版问题")
        # 改要素类型后按新类型重新规范
        bi = next(i for i, b in enumerate(blocks) if b["role"] == "body")
        b2 = [dict(b) for b in blocks]
        b2[bi] = dict(b2[bi], role="h3", text="1、测试三级标题", renorm=True)
        r = c.post("/api/verify/standardize/check", headers=U, json={"blocks": b2})
        if not ok(r) or r.json()["blocks"][bi]["text"] != "1.测试三级标题":
            bad.append(f"改类型重新规范失败 {r.status_code}")
        # 版式 Word：红头 + 加盖印章编排
        opts = {"layout": "redhead", "org_mark": "中共测试市纪律检查委员会文件", "doc_no": "测纪发〔2026〕12号",
                "seal": True, "fonts": "gb2312", "page_number": True}
        r = c.post("/api/verify/standardize/export", headers=U, json={"blocks": blocks, "options": opts})
        if not ok(r):
            return "不可用", f"导出 {r.status_code} {r.text[:120]}"
        d = _Docx(_io.BytesIO(r.content))
        sec = d.sections[0]
        mm = [round(v / 36000) for v in (sec.page_width, sec.page_height, sec.top_margin, sec.bottom_margin,
                                         sec.left_margin, sec.right_margin)]
        if mm != [210, 297, 37, 35, 28, 26]:
            bad.append(f"页面 {mm}")
        grid = sec._sectPr.find(_qn("w:docGrid"))
        if grid is None or grid.get(_qn("w:linePitch")) != "579":
            bad.append("文档网格不是每页 22 行")
        ps = [p for p in d.paragraphs if p.text.strip()]
        org = ps[0]
        if org.text != opts["org_mark"] or str(org.runs[0].font.color.rgb) != "FF0000":
            bad.append("发文机关标志不是红色")
        title = next(p for p in ps if p.text.startswith("关于"))
        tf = title.runs[0]._element.rPr.rFonts.get(_qn("w:eastAsia"))
        if tf != "方正小标宋简体" or title.runs[0].font.size.pt != 22 or title.alignment != 1:
            bad.append(f"标题 {tf} {title.runs[0].font.size}")
        h1 = next(p for p in ps if p.text.startswith("一、"))
        if h1.runs[0]._element.rPr.rFonts.get(_qn("w:eastAsia")) != "黑体":
            bad.append("一级标题不是黑体")
        h2 = next(p for p in ps if p.text.startswith("（一）"))
        if h2.runs[0]._element.rPr.rFonts.get(_qn("w:eastAsia")) != "楷体_GB2312" or len(h2.runs) < 2:
            bad.append("二级标题不是楷体或段中标题未拆分")
        body = next(p for p in ps if p.text.startswith("为深入"))
        ind = body._p.pPr.find(_qn("w:ind"))
        if ind is None or ind.get(_qn("w:firstLineChars")) != "200" or body.paragraph_format.line_spacing.pt != 28.95:
            bad.append("正文不是首行缩进 2 字 / 固定行距 28.95 磅")
        date = next(p for p in ps if p.text == "2026年11月27日")
        if date._p.pPr.find(_qn("w:ind")).get(_qn("w:rightChars")) != "400":
            bad.append("加盖印章时成文日期不是右空四字")
        footer_xml = sec.footer._element.xml
        if "PAGE" not in footer_xml or "— " not in "".join(p.text for p in sec.footer.paragraphs):
            bad.append("页码缺失")
        if not d.tables or len(d.tables) < 2:
            bad.append("表格或版记缺失")
        out.append(f"Word：A4 页边距 {mm[2:]}mm、22 行网格、红头、标题 / 层次字体、落款、页码、版记 {'通过' if not bad else '有问题'}")
        r = c.post("/api/verify/standardize/export", headers=U,
                   json={"blocks": blocks, "options": {"layout": "body", "seal": False}, "kind": "report",
                         "source": j["source"], "score_before": j["score_before"]})
        if not ok(r) or "公文规范化处理说明" not in "".join(p.text for p in _Docx(_io.BytesIO(r.content)).paragraphs):
            bad.append(f"修改说明 {r.status_code}")
        # 粘贴文本 + 存入文书库 + 文书库导出（同一版式引擎）
        r = c.post("/api/verify/standardize/import", headers=U,
                   data={"text": "关于报送2026年工作总结的通知\n各室:\n请于12月5日前报送.\n测试市纪委\n2026.12.01"})
        if not ok(r):
            bad.append(f"粘贴导入 {r.status_code}")
        else:
            pj = r.json()
            sv = c.post("/api/verify/standardize/save", headers=U, json={"blocks": pj["blocks"], "options": {}})
            ex = c.get(f"/api/documents/{sv.json().get('id')}/docx", headers=U) if ok(sv) else None
            if not (ok(sv) and ex is not None and ok(ex)
                    and round(_Docx(_io.BytesIO(ex.content)).sections[0].top_margin / 36000) == 37):
                bad.append("存入文书库 / 文书库导出失败")
            got = [(b["role"], b["text"]) for b in pj["blocks"]]
            if got[-2:] != [("signature", "测试市纪委"), ("date", "2026年12月1日")] or got[2][0] != "body":
                bad.append(f"粘贴文本要素识别 {got}")
        # 一键修正不得反复叠加省略号，不得改动「全面的分析」等正确用法
        fx = c.post("/api/verify/fix", headers=U, json={"content": "情况如下……开展全面的分析,认真的研究。"})
        if not ok(fx) or fx.json()["fixed"] != "情况如下……开展全面的分析，认真的研究。":
            bad.append(f"一键修正结果 {fx.json().get('fixed') if ok(fx) else fx.status_code}")
        if bad:
            out.append("问题：" + "；".join(bad))
        return grade(not bad, len(bad) <= 2), "；".join(out)
    run("文书校验", "公文规范化：导入素材 → GB/T 9704 版式 Word", f_standardize)

    def f_proofread():
        blocks = [{"kind": "p", "role": "title", "text": "关于给予张某某党内警告处份的决定"},
                  {"kind": "p", "role": "body", "text": "经查，张某某违反中央八项规定精神，在接待工作中超标准安排公务接待，造成不良影响。"},
                  {"kind": "p", "role": "body", "text": "希望全体党员干部引以为戒，再接再励，坚决防止类似问题发生。"}]
        r = c.post("/api/verify/standardize/proofread", headers=U, json={"blocks": blocks})
        if not ok(r):
            return "不可用", f"{r.status_code} {r.text[:120]}"
        j = r.json()
        if not j.get("ok"):
            return "部分可用", f"智能体不可用：{j.get('note')}"
        pairs = [f"{s['before']}→{s['after']}" for s in j["suggestions"]]
        hit = sum(1 for s in j["suggestions"] if "处分" in s["after"] or "再接再厉" in s["after"])
        return grade(hit >= 2, hit >= 1), f"建议 {len(pairs)} 条：{'；'.join(pairs[:4])}；{j.get('note')}"
    run("文书校验", "智能校对（文书审查智能体，锚定建议）", f_proofread, ai=True)

    # ================= 知识与智能 =================
    def f_nexent():
        st = c.get("/api/nexent/status", headers=A).json()
        ag = c.get("/api/nexent/agents", headers=A)
        names = [a["name"] for a in (ag.json().get("items") or [])] if ok(ag) else []
        need = {"ctas_extract", "ctas_writer", "ctas_law_qa", "ctas_analyst"}
        auth = bool(st.get("authorized"))
        return grade(auth and need <= set(names), auth), \
            f"连接 {'正常' if auth else st.get('error') or '未就绪'}；已发布智能体 {len(names)} 个；场景智能体齐全 {need <= set(names)}"
    run("智能体中心", "Nexent 连接 / 智能体", f_nexent)

    def f_qa():
        r = c.post("/api/qa/ask", headers=A, json={"question": "党员违规收受礼金应如何处分？"})
        d = r.json() if ok(r) else {}
        hit = "九十七" in (d.get("answer") or "")
        return grade(d.get("mode") == "llm" and hit, ok(r)), f"模式 {d.get('mode')}；引用第九十七条 {hit}；答案 {len(d.get('answer') or '')} 字"
    run("法规问答", "智能体作答（同源知识库 + 条文核对）", f_qa, ai=True)

    def f_regs():
        lst = c.get("/api/regulations", headers=A)
        arts = c.get("/api/regulations/articles?q=礼金", headers=A)
        r = up(c, "/api/regulations/ingest", "03_法规与知识库/纪检监察信访举报工作规范_样本语料.md", A, data={"category": "业务工作规范"})
        n = r.json().get("article_count") if ok(r) else None
        nreg = len(lst.json()) if ok(lst) and isinstance(lst.json(), list) else (lst.json().get("total") if ok(lst) else lst.status_code)
        # 样本语料入库后删掉：它按「现行有效」入库，留着会进入知识库导出，后面的检查（knowledge_base 成品比对）会对不上
        from app.database import SessionLocal
        from app.models import Regulation, RegulationArticle
        from app.rag import retrieve
        db = SessionLocal()
        try:
            for reg in db.query(Regulation).filter(Regulation.title == "纪检监察信访举报工作规范（试行）").all():
                db.query(RegulationArticle).filter(RegulationArticle.regulation_id == reg.id).delete()
                db.delete(reg)
            db.commit()
        finally:
            db.close()
        retrieve.invalidate_corpus()
        return grade(ok(lst) and ok(arts) and (n or 0) >= 16), f"法规 {nreg} 部；条文检索 {arts.status_code}；语料入库 {n} 条（检查后删除）"
    run("法规库", "浏览 / 检索 / 语料入库", f_regs)

    def f_regs_restart():
        # 重启时的法规相关启动步骤（残本去重 + 夹具加载）不得改动已有法规库：
        # 曾因误判《解释》与《解释（二）》为残本，叠加夹具整库重载，每次重启都用夹具覆盖法规库
        from app import demo_data, migrate
        from app.database import SessionLocal, engine
        from app.models import Regulation, RegulationArticle
        db = SessionLocal()
        try:
            snap = lambda: (sorted(i for (i,) in db.query(Regulation.id).all()),  # noqa: E731
                            db.query(RegulationArticle.id).count(),
                            max((i for (i,) in db.query(RegulationArticle.id).all()), default=0))
            before = snap()
            removed = migrate.dedup_partial_regulations(engine)
            loaded = demo_data.load_regulations(db)
            db.expire_all()
            after = snap()
        finally:
            db.close()
        same = before == after and not removed and loaded == 0
        return grade(same, False), (f"法规 {len(before[0])} 部 / 条文 {before[1]} 条，重启步骤后不变"
                                    if same else f"去重删除 {removed}；夹具重载 {loaded} 条；前 {before[1:]} 后 {after[1:]}")
    run("法规库", "重启不覆盖法规库（界面修改保留）", f_regs_restart)

    def f_hist():
        lst = c.get("/api/historical-reports", headers=U)
        s = c.post("/api/historical-reports/search", headers=U, json={"q": "违规发放津贴补贴", "top_k": 5})
        dims = c.get("/api/historical-reports/stats/dimensions", headers=U)
        hits = len(s.json().get("hits") or []) if ok(s) else 0
        return grade(ok(lst) and hits > 0 and ok(dims)), f"报告 {lst.json().get('total') if ok(lst) else lst.status_code} 份；类案检索命中 {hits}；维度统计 {dims.status_code}"
    run("历史报告库", "列表 / 类案检索 / 统计", f_hist)

    # ================= 系统管理 =================
    def f_sys():
        parts = {p: c.get(p, headers=A).status_code for p in
                 ("/api/audit", "/api/audit/verify", "/api/users", "/api/departments", "/api/system/runtime",
                  "/api/system/llm-mode", "/api/nexent/settings", "/api/recognition/status", "/api/recognition/settings")}
        bad = {k: v for k, v in parts.items() if not 200 <= v < 300}
        chain = c.get("/api/audit/verify", headers=A).json()
        return grade(not bad), f"{len(parts) - len(bad)}/{len(parts)} 接口正常{('；异常 ' + str(bad)) if bad else ''}；审计链校验 {chain.get('ok', chain.get('valid'))}"
    run("系统管理", "审计 / 用户 / 部门 / Nexent / 识别服务", f_sys)

    def f_recog():
        out = []
        for svc in ("ocr", "pdf", "asr"):
            r = c.post("/api/recognition/test", headers=A, json={"kind": svc})
            d = r.json() if ok(r) else {}
            out.append(f"{svc}:{'通' if d.get('ok') else (d.get('message') or d.get('detail') or r.status_code)}")
        return grade(all(x.endswith(":通") for x in out), any(x.endswith(":通") for x in out)), "；".join(out)
    run("系统管理", "识别服务连通（OCR / PDF / ASR）", f_recog)

    def f_mcp():
        import httpx
        r = httpx.get("http://ctas-mcp:8097/healthz", timeout=5, trust_env=False)
        r2 = httpx.get("http://ctas-mcp:8097/sse", timeout=5, trust_env=False)
        return grade(r.status_code == 200 and r2.status_code == 401), f"健康检查 {r.status_code}；未带令牌访问 {r2.status_code}（应为 401）"
    run("系统管理", "业务平台 MCP 服务（ctas_tools）", f_mcp)

total = len(RESULTS)
summary = {s: sum(1 for r in RESULTS if r["status"] == s) for s in ("可用", "部分可用", "不可用")}
print("\n==== 汇总 ====")
print(f"共 {total} 项：可用 {summary['可用']}，部分可用 {summary['部分可用']}，不可用 {summary['不可用']}")
for r in RESULTS:
    if r["status"] != "可用":
        print(f"  - [{r['status']}] {r['group']} · {r['feature']}：{r['note']}")
Path("/tmp/platform_check.json").write_text(json.dumps({"summary": summary, "results": RESULTS}, ensure_ascii=False, indent=1), encoding="utf-8")
