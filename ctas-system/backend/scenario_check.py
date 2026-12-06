"""场景测试：用仿真附件和场景问题，从页面接口走一遍「本部门资料库 + 法规问答 + 部门智能体」。

两段（由 scripts/scenario_check.sh 调用，中间由宿主机把资料同步进各部门的 Nexent 租户）：
  python scenario_check.py prepare <testdata 目录>   各部门上传本部门资料（Word 段落 / 表格、GBK 文本、PDF），
                                                     核对正文抽取、部门隔离、同步导出
  python scenario_check.py ask <testdata 目录>       按 testdata/11_场景问题/场景问题.json 提问并判分（调用 Nexent 智能体）
只在一次性克隆库上运行（DATABASE_URL 指向 ctas 时拒绝执行）。附件与问题全部虚构。
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import time
from pathlib import Path

_db = os.environ.get("DATABASE_URL", "")
if not _db or _db.rstrip("/").endswith("/ctas"):
    raise SystemExit("拒绝在业务库上运行：请用 scripts/scenario_check.sh（自动克隆一次性检查库）")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.seed import USERS  # noqa: E402

RESULTS: list[dict] = []
CREDS = {u[0]: u[1] for u in USERS}

# 本部门资料：(上传账号, 文件, 分类, 正文里必须抽取到的内容)
DOCS = [
    ("xfs", "10_本部门资料/信访室_信访举报件三色分流处置工作细则（试行）.docx", "工作制度",
     ["XFS-ZD-2026-07", "红色件", "[表1]", "程雪"]),
    ("ajgl", "10_本部门资料/案件监督管理室_问题线索集中管理和动态更新工作规程.txt", "工作制度",
     ["XS2026JC10023", "180日"]),
    ("xcb", "10_本部门资料/巡察工作办公室_巡察工作底稿编制规范.pdf", "业务指引",
     ["XC-2026-03-015", "两名巡察组成员"]),
    ("dfzf", "10_本部门资料/党风政风监督室_第三季度违反中央八项规定精神问题典型案例通报.docx", "典型案例",
     ["2.36万元", "严重警告"]),
]


def check(name: str, ok: bool, note: str = "", **extra) -> bool:
    RESULTS.append({"name": name, "ok": bool(ok), "note": note, **extra})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' · ' + note) if note else ''}", flush=True)
    return bool(ok)


def login(c: TestClient, cache: dict, username: str) -> dict:
    if username not in cache:
        r = c.post("/api/auth/login", json={"username": username, "password": CREDS[username]})
        r.raise_for_status()
        cache[username] = {"Authorization": "Bearer " + r.json()["access_token"]}
    return cache[username]


def prepare(td: Path) -> None:
    from app import dept_kb
    from app.database import SessionLocal
    from app.models import Department
    with TestClient(app) as c:
        hs: dict = {}
        ids = {}
        for user, rel, cat, must in DOCS:
            p = td / rel
            r = c.post("/api/dept-kb/upload", headers=login(c, hs, user), data={"category": cat},
                       files=[("files", (p.name, io.BytesIO(p.read_bytes()), "application/octet-stream"))]).json()
            d = (r.get("added") or [{}])[0]
            text = c.get(f"/api/dept-kb/{d.get('id')}", headers=login(c, hs, user)).json().get("text", "") if d else ""
            miss = [m for m in must if m not in text]
            check(f"上传本部门资料（{p.suffix}）：{p.stem[:18]}", bool(d) and d.get("in_kb") and not miss,
                  f"{d.get('chars', 0)} 字；未抽到 {miss}" if miss or not d else f"{d.get('chars')} 字，{d.get('note', '')[:40]}")
            ids[user] = d.get("id")
        # 别的部门：列表、正文、原件下载都当不存在
        J2 = login(c, hs, "jc2")
        lst = {x["id"] for x in c.get("/api/dept-kb", headers=J2).json().get("items", [])}
        check("别的部门看不到这些资料（列表 / 正文 / 原件）",
              not (set(ids.values()) & lst) and all(c.get(f"/api/dept-kb/{i}", headers=J2).status_code == 404
                                                    and c.get(f"/api/dept-kb/{i}/file", headers=J2).status_code == 404
                                                    for i in ids.values()))
        adm = c.get("/api/dept-kb", headers=login(c, hs, "admin")).json()
        check("平台管理员只看到各部门数量，看不到资料内容", "items" not in adm
              and "XFS-ZD-2026-07" not in json.dumps(adm, ensure_ascii=False))
        # 同步导出：每个部门只导出自己的资料，带「本部门资料」标注
        db = SessionLocal()
        try:
            by_code = {d.code: d.id for d in db.query(Department)}
            for user, code in (("xfs", "XFS"), ("ajgl", "AJGL"), ("xcb", "XCB"), ("dfzf", "DFZF")):
                exp = dept_kb.build(db, by_code[code])
                mine = [v for v in exp.values() if v["doc_id"] == ids[user]]
                check(f"同步导出：{code} 只含本部门资料并带标注", len(mine) == 1 and len(exp) == 1
                      and "本部门资料" in mine[0]["text"], f"{len(exp)} 份")
        finally:
            db.close()
    _finish("场景测试（准备）", "/tmp/scenario_prepare.json")


def _sse_events(body: str) -> list[dict]:
    out = []
    for block in body.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                try:
                    out.append(json.loads(line[5:].strip()))
                except Exception:
                    pass
    return out


def _answer(events: list[dict]) -> tuple[str, str]:
    """按平台转发的口径取最终回答：answer_phase=complete 的整段优先，否则拼接增量；子智能体的不算。"""
    ans, err, subs = "", "", set()
    for ev in events:
        t = ev.get("type")
        if t == "subagent_start":
            inv = ev.get("invocation_id")
            if not inv:
                try:
                    inv = json.loads(ev.get("content") or "{}").get("invocation_id")
                except Exception:
                    inv = None
            subs.add(inv)
        if t == "final_answer" and not (ev.get("invocation_id") and ev.get("invocation_id") in subs):
            text = ev.get("content") or ""
            if isinstance(text, dict):
                text = str(text.get("content") or text.get("text") or "")
            if ev.get("answer_phase") == "complete":
                ans = text or ans
            else:
                ans += str(text)
        elif t == "ctas_qa_done":
            ans = (ev.get("content") or {}).get("answer") or ans
        elif t == "error":
            err = str(ev.get("content") or "")
    return ans, err


def _refs_bad(db, answer: str) -> list[str]:
    from app import refcheck
    return [f"《{x['law']}》{x['article_no']}" for x in refcheck.check_refs(db, refcheck.extract_refs(answer))
            if x["status"] == "bad"]


def ask(td: Path) -> None:
    from app.database import SessionLocal
    spec = json.loads((td / "11_场景问题" / "场景问题.json").read_text(encoding="utf-8"))
    only = set(filter(None, os.environ.get("SCENARIO_ONLY", "").split(",")))
    db = SessionLocal()
    with TestClient(app) as c:
        hs: dict = {}
        for s in spec["scenarios"]:
            if only and s["id"] not in only:
                continue
            H = login(c, hs, s["user"])
            t0 = time.time()
            raw, mode, err = "", "", ""
            if s["kind"] == "qa":
                r = c.post("/api/qa/ask", headers=H, json={"question": s["question"]})
                d = r.json() if r.status_code == 200 else {}
                answer, mode, raw = d.get("answer") or "", d.get("mode", ""), json.dumps(d, ensure_ascii=False)
                err = "" if r.status_code == 200 else f"HTTP {r.status_code}"
            else:
                body = {"agent_name": s["agent"], "query": s["question"]}
                if s.get("attachment"):
                    p = td / s["attachment"]
                    up = c.post("/api/nexent/attachments", headers=H,
                                files=[("files", (p.name, io.BytesIO(p.read_bytes()), "application/octet-stream"))])
                    f = (up.json().get("files") or [{}])[0] if up.status_code == 200 else {}
                    body.update(attachments=[f.get("s3_url")], attachment_sigs=[f.get("ctas_sig")])
                    if not f.get("s3_url"):
                        err = f"附件上传失败 HTTP {up.status_code} {up.text[:120]}"
                r = c.post("/api/nexent/chat", headers=H, json=body)
                raw = r.text
                answer, e2 = _answer(_sse_events(raw)) if r.status_code == 200 else ("", f"HTTP {r.status_code} {r.text[:120]}")
                err = err or e2
            secs = time.time() - t0
            # Nexent 转发的检索结果是内层 JSON 字符串，中文按 \uXXXX 转义，先还原再找文件名
            raw = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), raw)
            fails = []
            for pat in s.get("expect_all", []):
                if not re.search(pat, answer):
                    fails.append(f"缺「{pat}」")
            for pat in s.get("expect_none", []):
                if re.search(pat, answer):
                    fails.append(f"不应出现「{pat}」")
            for pat in s.get("expect_raw", []):
                if pat not in raw:
                    fails.append(f"未检索到「{pat}」")
            for pat in s.get("expect_none_raw", []):
                if pat in raw:
                    fails.append(f"检索到了别部门资料「{pat}」")
            if s.get("mode") and mode != s["mode"]:
                fails.append(f"模式 {mode}（应为 {s['mode']}）")
            bad = _refs_bad(db, answer) if s.get("refs_ok") else []
            if bad:
                fails.append(f"引用核对不上 {bad}")
            if err:
                fails.append(f"错误：{err}")
            if not answer.strip():
                fails.append("没有回答")
            check(f"{s['id']} {s['topic']}（{s['user']}）", not fails,
                  ("；".join(fails) + " ｜ " if fails else "") + f"{len(answer)} 字 {secs:.0f}s",
                  question=s["question"], answer=answer, seconds=round(secs, 1))
    db.close()
    _finish("场景测试（问答）", "/tmp/scenario_report.json")


def _finish(title: str, path: str) -> None:
    passed = sum(1 for r in RESULTS if r["ok"])
    Path(path).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{title}：{passed}/{len(RESULTS)} 通过")
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    root = Path(sys.argv[2] if len(sys.argv) > 2 else "/td")
    {"prepare": prepare, "ask": ask}.get(cmd, lambda _r: sys.exit(__doc__))(root)
