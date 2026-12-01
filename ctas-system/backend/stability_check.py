"""对话稳定性自检：并发闸门、断线续跑、心跳、排队提示、报错说明、识别服务报错与 MinerU 备用。

不访问数据库，不调用 Nexent 与识别服务（用假的上游代替）。由 scripts/run_checks.sh 调用，也可单独运行：
  python stability_check.py
"""
from __future__ import annotations

import asyncio
import inspect
import os
import sys
import threading
import time

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/x")      # 不会真的连接
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import agent_gate, recognizer  # noqa: E402
from app import nexent_client as nx  # noqa: E402
from app.agent_gate import Gate  # noqa: E402
from app.routers import nexent as R  # noqa: E402

RESULTS: list[bool] = []


def check(name: str, cond: bool, note: str = "") -> None:
    RESULTS.append(bool(cond))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' · ' + note) if note else ''}", flush=True)


# ---------------- 1. 并发闸门
g = Gate(3, 2)
a1, a2, a3 = g.join(1), g.join(1), g.join(1)
check("闸门：单部门上限内放行，超出排队", g.try_enter(a1) and g.try_enter(a2) and not g.try_enter(a3) and g.ahead(a3) == 0)
b1 = g.join(2)
check("闸门：部门满额不挡住其他部门", g.try_enter(b1) and not g.try_enter(a3))
b2 = g.join(2)
check("闸门：全平台上限", not g.try_enter(b2) and g.snapshot()["running"] == 3 and g.snapshot()["waiting"] == 2)
g.leave(b1)
check("闸门：空出名额后先到先得（满额部门跳过）", not g.try_enter(a3) and g.try_enter(b2))
g.leave(a1); g.leave(a1)
check("闸门：重复释放不会多放名额", g.snapshot()["running"] == 2 and g.try_enter(a3) and g.snapshot()["running"] == 3)
g2 = Gate(1, 0)
t = g2.join(1); g2.try_enter(t)
t0 = time.monotonic()
check("闸门：同步等待超时返回空且不占位", g2.wait(2, 0.5) is None and time.monotonic() - t0 < 2 and g2.snapshot()["waiting"] == 0)
g3, peak, lock, now = Gate(4, 2), [0], threading.Lock(), [0]


def worker(k):
    tk = g3.wait(k, 20)
    with lock:
        now[0] += 1; peak[0] = max(peak[0], now[0])
    time.sleep(0.02)
    with lock:
        now[0] -= 1
    g3.leave(tk)


ths = [threading.Thread(target=worker, args=(i % 3,)) for i in range(40)]
[x.start() for x in ths]; [x.join() for x in ths]
check("闸门：40 个并发不超上限、全部完成", 1 < peak[0] <= 4 and g3.snapshot()["running"] == 0, f"峰值 {peak[0]}")
g4 = Gate(0, 0)
check("闸门：0 表示不限", all(g4.try_enter(g4.join(1)) for _ in range(100)))

# ---------------- 2. 对话流：断线续跑、心跳、排队
R.HEARTBEAT = 0.2


async def collect(gen, n=None, timeout=5):
    out = []
    async def run():
        async for x in gen:
            out.append(x)
            if n and len(out) >= n:
                break
    await asyncio.wait_for(run(), timeout)
    return out


async def main():
    R.GATE = Gate(2, 1)
    done = []

    async def slow():
        yield R._sse({"type": "a"})
        await asyncio.sleep(0.7)
        done.append(1)
        yield R._sse({"type": "ctas_done"})

    st = {"cid": 77}
    out = await collect(R._stream(slow, st, 1))
    check("对话流：空闲时有心跳、结果完整", any(b"keep-alive" in x for x in out) and b"ctas_done" in out[-1])
    check("对话流：结束后释放名额与会话标记", R.GATE.snapshot()["running"] == 0 and 77 not in R._active)

    done.clear()
    s = R._stream(slow, {"cid": 78}, 1)
    await collect(s, n=2)
    await s.aclose()                             # 浏览器断线
    await asyncio.sleep(0.1)
    check("对话流：断线后智能体仍在后台运行", R._active.get(78) == 1 and not done)
    await asyncio.sleep(1.0)
    check("对话流：断线后跑完并释放名额", done == [1] and 78 not in R._active and R.GATE.snapshot()["running"] == 0)

    hold = R._stream(slow, {"cid": None}, 1)
    await collect(hold, n=2)
    out2 = await collect(R._stream(slow, {"cid": None}, 1))
    check("对话流：超出部门名额时提示排队，轮到后正常作答",
          any(b"ctas_queue" in x for x in out2) and b"ctas_done" in out2[-1])
    await hold.aclose(); await asyncio.sleep(1.0)

    hold = R._stream(slow, {"cid": None}, 1)
    await collect(hold, n=2)
    w = R._stream(slow, {"cid": None}, 1)
    await collect(w, n=2)
    await w.aclose(); await asyncio.sleep(0.8)
    check("对话流：排队中离开页面即放弃排队", R.GATE.snapshot()["waiting"] == 0)
    await hold.aclose(); await asyncio.sleep(1.0)

    R.QUEUE_TIMEOUT = 0.3
    hold = R._stream(slow, {"cid": None}, 1)
    await collect(hold, n=2)
    out3 = await collect(R._stream(slow, {"cid": None}, 1))
    check("对话流：排队超时给出提示", any(agent_gate.BUSY.encode() in x for x in out3))
    await hold.aclose(); await asyncio.sleep(1.0)

    async def boom():
        yield R._sse({"type": "a"})
        raise ValueError("x")
    out4 = await collect(R._stream(boom, {"cid": 79}, 1))
    check("对话流：内部异常给出提示并释放名额", any(b"error" in x for x in out4) and R.GATE.snapshot()["running"] == 0 and 79 not in R._active)


asyncio.run(main())

# ---------------- 3. 上传类接口不得占住事件循环（识别 / 解析 / 调模型都在线程池里）
from app.main import app  # noqa: E402

blocking = sorted({r.path for r in app.routes if getattr(r, "endpoint", None) and inspect.iscoroutinefunction(r.endpoint)
                   and r.path.startswith("/api/")} - {"/api/nexent/attachments", "/api/nexent/chat", "/api/nexent/documents/{did}/review"})
check("接口：识别 / 解析 / 调模型的接口都不占住事件循环", not blocking, "、".join(blocking))

# ---------------- 4. 报错说明
fe = nx.friendly_error
check("报错：上下文超长", "超过了大模型" in fe("This model's maximum context length is 32768 tokens"))
check("报错：连接不上模型", "连接不上大模型服务" in fe("APIConnectionError: Connection error."))
check("报错：显存不足", "显存不足" in fe("NPU out of memory. Tried to allocate"))
check("报错：room 等普通单词不误判", "显存" not in fe("chat room closed"))
check("报错：中文原文保留", fe("该智能体已下线") == "该智能体已下线")
check("报错：空内容有兜底", "重试" in fe(""))

import httpx  # noqa: E402

ee = recognizer.explain_error
m = ee(httpx.ConnectError("[Errno -3] Temporary failure in name resolution"), "Nexent · Umi-OCR", "http://nexent-umi-ocr:1224")
check("识别报错：找不到主机", "找不到主机 nexent-umi-ocr" in m and "识别服务" in m and "Errno" not in m, m[:40])
check("识别报错：服务没启动", "可能没有启动" in ee(httpx.ConnectError("Connection refused"), "X", "http://h:1"))

from PIL import Image  # noqa: E402
import io  # noqa: E402

buf = io.BytesIO(); Image.new("RGB", (40, 20), "white").save(buf, "PNG")
base = {"ocr": {"provider": "umi_ocr", "pdf_mode": "mineru", "urls": {"umi_ocr": "http://u:1", "mineru": "http://m:1"}}}


def down(*_a, **_k):
    raise httpx.ConnectError("[Errno -3] Temporary failure in name resolution")


def broken(*_a, **_k):
    raise recognizer.RecognitionError("Umi-OCR 返回异常")


_r, _m, _run = recognizer.remote_ocr_image, recognizer._mineru_run, None
two = [[{"text": "第一行", "bbox": [100, 100, 500, 200]}, {"text": "第二行", "bbox": None}]]
recognizer.remote_ocr_image, recognizer._mineru_run = down, lambda *a, **k: two
boxes, engine, note = recognizer.recognize_image(buf.getvalue(), base)
check("识别备用：Umi-OCR 连不上时改用已配置的 MinerU，并如实标注", [b["text"] for b in boxes] == ["第一行", "第二行"]
      and "MinerU" in engine and "改用 MinerU" in note)
check("识别备用：段落坐标换算成图片像素，没有坐标的给整页框",
      boxes[0]["box"] == [[4, 2], [20, 2], [20, 4], [4, 4]] and boxes[1]["box"] == [[0, 0], [40, 0], [40, 20], [0, 20]])


def err_of(cfg):
    try:
        recognizer.recognize_image(buf.getvalue(), cfg)
        return ""
    except recognizer.RecognitionError as e:
        return str(e)


check("识别备用：没有把扫描件交给 MinerU 的配置时不外发", "找不到主机" in err_of({"ocr": {**base["ocr"], "pdf_mode": "page_ocr"}}))
recognizer._mineru_run = down
check("识别备用：两个都连不上时说明两处原因", "备用的 MinerU" in err_of(base))
recognizer.remote_ocr_image, recognizer._mineru_run = broken, lambda *a, **k: [[{"text": "不该被调用", "bbox": None}]]
check("识别备用：服务本身返回错误时不换引擎", err_of(base) == "Umi-OCR 返回异常")
recognizer.remote_ocr_image, recognizer._mineru_run = _r, lambda *a, **k: two
only = {"ocr": {**base["ocr"], "provider": "mineru"}}
boxes, engine, note = recognizer.recognize_image(buf.getvalue(), only)
check("只有 MinerU：图片直接用 MinerU，不报 Umi-OCR 的错", len(boxes) == 2 and "MinerU" in engine and note == "")
recognizer._mineru_run = down
check("只有 MinerU：MinerU 连不上时只说 MinerU", "MinerU" in err_of(only) and "Umi" not in err_of(only) and "备用" not in err_of(only))
recognizer._mineru_run = _m

# 自动判断：跟随 Nexent（MinerU）而没有部署 Umi-OCR 时，图片用 MinerU；Umi-OCR 在就仍用它
_ls, _rc = recognizer.load_settings, recognizer._reachable
recognizer.load_settings = lambda: {"ocr": {"source": "manual", **base["ocr"]}, "asr": {"source": "manual", "provider": "paraformer", "urls": {}}}
recognizer._reachable = lambda u: False
e1 = recognizer.effective()["ocr"]
recognizer._reachable = lambda u: True
e2 = recognizer.effective()["ocr"]
check("自动判断：没有 Umi-OCR 时图片用 MinerU，有则仍用 Umi-OCR", e1["provider"] == "mineru" and e1.get("auto") is True and e2["provider"] == "umi_ocr")
recognizer.load_settings = lambda: {"ocr": {"source": "manual", **base["ocr"], "pdf_mode": "page_ocr"}, "asr": {"source": "manual", "provider": "paraformer", "urls": {}}}
recognizer._reachable = lambda u: False
check("自动判断：没有把扫描件交给 MinerU 的配置时不自动切换", recognizer.effective()["ocr"]["provider"] == "umi_ocr")
recognizer.load_settings, recognizer._reachable = _ls, _rc

mt = recognizer._mineru_text
check("MinerU 表格还原成文本", mt({"type": "table", "table_body": "<table><tr><td>姓名</td><td>金额</td></tr><tr><td>赵某</td><td>9,200 &amp; 其他</td></tr></table>"})
      == "姓名 | 金额\n赵某 | 9,200 & 其他")
check("MinerU 去掉 Markdown 转义", mt({"type": "text", "text": "电话138\\*\\*\\*\\*6721"}) == "电话138****6721")
from app.routers.ocr import _fix_punct  # noqa: E402
check("中文标点误识修正：只改汉字之间的", _fix_punct("工作人员°现就'反映如下°") == "工作人员。现就，反映如下。"
      and _fix_punct("气温30°左右") == "气温30°左右" and _fix_punct("纠治‘四风’问题") == "纠治‘四风’问题" and _fix_punct("it's") == "it's")

# 识别任务过多时不无限占用线程
import threading as _th  # noqa: E402
recognizer._mineru_slots = _th.BoundedSemaphore(1)
recognizer._mineru_slots.acquire()
_acq = recognizer._mineru_slots.acquire
recognizer._mineru_slots = type("S", (), {"acquire": lambda self, timeout=None: _acq(timeout=0.2), "release": lambda self: None})()
check("识别任务过多时给出提示", "任务较多" in err_of(only))

ok = sum(RESULTS)
print(f"对话稳定性自检：{ok}/{len(RESULTS)} 通过")
sys.exit(0 if ok == len(RESULTS) else 1)
