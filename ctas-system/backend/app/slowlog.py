"""慢请求记录：接口从收到请求到发出响应头的耗时超过阈值（CTAS_SLOW_MS，默认 3000 毫秒）的，记入内存环形缓冲，
供「管理控制台 → 数据库管理」的性能面板统计。只记方法、路径模板（数字段替换为 {id}）、耗时、状态码，不记参数与内容；
进程重启后清空。流式接口（智能体对话）在响应头发出时即计时结束，不会因对话时长被误记为慢请求。
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import Counter, deque
from datetime import datetime

SLOW_MS = max(200, int(os.getenv("CTAS_SLOW_MS", "3000") or 3000))
STARTED_AT = datetime.now()
_buf: deque = deque(maxlen=2000)
_lock = threading.Lock()
_NUM = re.compile(r"/\d+(?=/|$)")
# 本身就慢、且慢是预期的接口（识别、转写、备份、维护操作）：照记，但在面板里单独标注
EXPECTED_SLOW = ("/api/ocr", "/api/asr", "/api/transcripts", "/api/recognition", "/api/admin/db",
                 "/api/admin/content/reindex", "/api/regulations/ingest", "/api/historical-reports/import")


def _template(path: str) -> str:
    return _NUM.sub("/{id}", path)


def record(method: str, path: str, ms: int, status: int) -> None:
    with _lock:
        _buf.append((time.time(), method, _template(path), ms, status))


def summary(hours: int = 24, top: int = 10) -> dict:
    since = time.time() - hours * 3600
    with _lock:
        rows = [r for r in _buf if r[0] >= since]
    by_path: dict[str, list[int]] = {}
    for _t, m, p, ms, _s in rows:
        by_path.setdefault(f"{m} {p}", []).append(ms)
    top_rows = sorted(
        ({"path": k, "count": len(v), "max_ms": max(v), "avg_ms": int(sum(v) / len(v)),
          "expected": any(k.split(" ", 1)[1].startswith(x) for x in EXPECTED_SLOW)} for k, v in by_path.items()),
        key=lambda x: (-x["count"], -x["max_ms"]))[:top]
    status = Counter(s for *_x, s in rows)
    return {
        "threshold_ms": SLOW_MS, "hours": hours, "count": len(rows),
        "unexpected": sum(1 for r in rows if not any(r[2].startswith(x) for x in EXPECTED_SLOW)),
        "errors": sum(n for s, n in status.items() if s >= 500),
        "top": top_rows,
        "since": max(STARTED_AT, datetime.fromtimestamp(since)).strftime("%Y-%m-%d %H:%M"),
    }


class SlowRequestMiddleware:
    """纯 ASGI 中间件（不用 BaseHTTPMiddleware，避免干扰流式响应与后台任务）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not str(scope.get("path", "")).startswith("/api/"):
            await self.app(scope, receive, send)
            return
        t0 = time.perf_counter()

        async def _send(msg):
            if msg.get("type") == "http.response.start":
                ms = int((time.perf_counter() - t0) * 1000)
                if ms >= SLOW_MS:
                    record(scope.get("method", ""), scope["path"], ms, int(msg.get("status") or 0))
            await send(msg)

        await self.app(scope, receive, _send)
