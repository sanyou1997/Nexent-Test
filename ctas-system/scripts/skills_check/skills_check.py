"""清风智鉴 41 个技能的真实调用检查（由 scripts/skills_check.sh 调用，不打印密码）。
用前端打包出的技能定义（skills.bundle.mjs）生成每个技能的真实提问、按本部门实际可用的智能体选执行者，
逐个调用并按技能判分（导图层级、PPT 页数、修订稿、条款引用、翻译方向、日期换算、交给的智能体等）。
用法：python3 skills_check.py <seed.py> <API 地址> <账号> <输出目录> [只跑的技能 key，逗号分隔]
"""
import ast
import concurrent.futures as cf
import datetime as _dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

src = Path(sys.argv[1]).read_text(encoding="utf-8")
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8090/api"
USERS = {}
for node in ast.walk(ast.parse(src)):
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "USERS" for t in node.targets):
        for row in ast.literal_eval(node.value):
            USERS[row[0]] = row[1]


def req(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, None


def login(u):
    s, d = req("POST", "/auth/login", body={"username": u, "password": USERS[u]})
    assert s == 200, (u, s)
    return d["access_token"]


def chat(token, agent, query):
    """按广场的方式消费 SSE：跳过子智能体的 final_answer，complete 覆盖增量。"""
    r = urllib.request.Request(BASE + "/nexent/chat", method="POST",
                               data=json.dumps({"agent_name": agent, "query": query}).encode(),
                               headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    out, err, cid, subs, types, done = "", "", None, set(), {}, False
    t0 = time.time()
    try:
        with urllib.request.urlopen(r, timeout=600) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    e = json.loads(line[5:].strip())
                except Exception:
                    continue
                t = e.get("type")
                types[t] = types.get(t, 0) + 1
                inv = e.get("invocation_id")
                c = e.get("content")
                if t == "ctas_conversation":
                    cid = (c or {}).get("conversation_id")
                elif t == "subagent_start" and inv:
                    subs.add(inv)
                elif t == "final_answer" and not (inv and inv in subs):
                    s = c if isinstance(c, str) else str((c or {}).get("text", c) if isinstance(c, dict) else (c or ""))
                    out = (s or out) if e.get("answer_phase") == "complete" else out + s
                elif t == "error":
                    err = str(c)
                elif t in ("ctas_done", "ctas_qa_done"):
                    done = True
    except urllib.error.HTTPError as e:
        err = f"HTTP {e.code} {e.read()[:200]!r}"
    return {"out": out, "err": err, "cid": cid, "types": types, "done": done, "secs": round(time.time() - t0, 1)}


def parse_outline(md):
    root = {"name": "", "children": []}
    stack = [(-1, root)]
    for raw in re.sub(r"```[a-z]*\n?", "", md).split("\n"):
        h = re.match(r"^(#{1,6})\s+(.+)$", raw.strip())
        li = re.match(r"^(\s*)(?:[-*+]|\d+[.)、])\s+(.+)$", raw)
        if h:
            level, name = len(h.group(1)) - 1, h.group(2)
        elif li:
            level, name = 6 + len(li.group(1).replace("\t", "  ")) // 2, li.group(2)
        else:
            continue
        name = re.sub(r"\*\*|__|`", "", name).strip()
        if not name:
            continue
        while len(stack) > 1 and stack[-1][0] >= level:
            stack.pop()
        node = {"name": name, "children": []}
        stack[-1][1]["children"].append(node)
        stack.append((level, node))
    return root["children"][0] if len(root["children"]) == 1 else {"name": "思维导图", "children": root["children"]}


def count(n):
    return 1 + sum(count(c) for c in n["children"])


def depth(n):
    return 1 + max((depth(c) for c in n["children"]), default=0)


OUT = sys.argv[4]
os.makedirs(OUT, exist_ok=True)
tok = login(sys.argv[3])
s, ags = req("GET", "/nexent/agents", tok)
names = [a["name"] for a in ags["items"] if a.get("available", True)]
json.dump(names, open(f"{OUT}/agents.json", "w", encoding="utf-8"), ensure_ascii=False)
print("可用智能体：", names, flush=True)
here = os.path.dirname(os.path.abspath(__file__))
bundle_dir = os.path.abspath(OUT)
jobs_path = f"{OUT}/jobs.json"
cmd = ["docker", "run", "--rm", "-v", f"{here}:/t:ro", "-v", f"{bundle_dir}:/o", "node:20-alpine",
       "sh", "-c", "node /t/gen.mjs /o/skills.bundle.mjs /t/samples.json /o/agents.json > /o/jobs.json"]
r = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
assert r.returncode == 0, r.stderr
jobs = json.load(open(jobs_path, encoding="utf-8"))
only = set(sys.argv[5].split(",")) if len(sys.argv) > 5 and sys.argv[5] else None
if only:
    jobs = [j for j in jobs if j["key"] in only]


def strip_cit(t):
    return re.sub(r"\[\[[^\]]*\]\]", "", t)


def grade(j, out):
    t = strip_cit(out).strip()
    probs = []
    if len(t) < 40:
        probs.append("回答过短")
    if re.search(r"s3://|/workspace/|已生成文件|文件已保存", t) and len(t) < 400:
        probs.append("只给了文件链接")
    v = j["view"]
    if v == "mindmap":
        n = parse_outline(t)
        if count(n) < 8 or depth(n) < 3:
            probs.append(f"导图结构不足（节点 {count(n)}，层级 {depth(n)}）")
    if v == "slides":
        pages = re.findall(r"^\s*#{1,3}\s+", t, re.M)
        if len(pages) < 4:
            probs.append(f"PPT 页数不足（{len(pages)}）")
    if v == "revise":
        body = re.sub(r"^```[a-z]*\n?|```$", "", t).strip()
        if len(body) > len(j["original"]) * 2.2 or "影向" in body:
            probs.append("修订结果不是改后全文或未改错字")
    if j["key"] == "tool_dev" and "```" not in t:
        probs.append("没有代码块")
    if j["key"] in ("lianzhi", "basis", "law_read") and not re.search(r"第[一二三四五六七八九十百零〇\d]+条", t):
        probs.append("没有引用条款")
    if j["key"] == "translate" and len(re.findall(r"[A-Za-z]", t)) < len(t) * 0.4:
        probs.append("没有译成英文")
    if j["key"] == "todo":     # 样例写「周五前」：应换算成最近的周五（按北京时间；周五当天算当天）
        d = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).date()
        fri = d + _dt.timedelta(days=(4 - d.weekday()) % 7)
        cands = {f"{fri.month}月{fri.day}日", f"{fri.month:02d}-{fri.day:02d}", f"{fri.month}/{fri.day}"}
        if not any(c in t.replace(" ", "") for c in cands):
            probs.append(f"「周五」没换算成 {fri.month} 月 {fri.day} 日")
    if j["key"] in ("lesson", "policy") and not re.search(r"第[一二三四五六七八九十百零〇\d]+条", t):
        probs.append("宣教文稿没有引用条款")
    if j["key"] in ("lesson", "warning", "policy") and j["agent"] != "ctas_edu_writer":
        probs.append("没交给宣教写作助手")
    if j["key"] in ("translate", "prompt", "regex", "todo", "formula", "chart", "data_report", "excel", "tool_dev", "ppt")             and j["agent"] not in ("ctas_office",) and not j["agent"].startswith("office_"):
        probs.append("没交给办公助手")
    return probs


def run(j):
    r = chat(tok, j["agent"], j["query"])
    return j, r


res = []
with cf.ThreadPoolExecutor(int(os.environ.get("PAR", "4"))) as ex:
    for j, r in ex.map(run, jobs):
        probs = ([f"出错：{r['err'][:160]}"] if r["err"] else []) + grade(j, r["out"])
        ok_ = not probs
        res.append(dict(key=j["key"], name=j["name"], agent=j["agent"], exact=j["exact"], secs=r["secs"], ok=ok_, probs=probs,
                        out=r["out"]))
        print(f"{'✓' if ok_ else '✗'} {j['name']:<10} → {j['agent']:<22}{'' if j['exact'] else '（通用）'} {r['secs']:>6}s {'；'.join(probs)}", flush=True)
json.dump(res, open(f"{OUT}/result.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
bad = [x for x in res if not x["ok"]]
print(f"\n通过 {len(res) - len(bad)}/{len(res)}；平均 {sum(x['secs'] for x in res) / max(len(res), 1):.1f}s；最慢 {max((x['secs'] for x in res), default=0)}s")
sys.exit(1 if bad else 0)
