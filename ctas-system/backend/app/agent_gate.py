"""智能体并发闸门：限制平台同时交给 Nexent 的智能体运行数，超出的排队，避免把推理服务的显存挤爆。

多个部门共用同一套模型服务。没有闸门时，任何一个部门的集中使用都会把 KV Cache 占满，表现为全平台卡顿、
模型服务报错甚至 OOM。平台侧两道上限（环境变量，0 = 不限）：
- CTAS_AGENT_MAX_CONCURRENT  全平台同时运行数，应不大于模型服务的 --max-num-seqs（压测拐点的八成）；
- CTAS_AGENT_MAX_PER_DEPT    单个部门同时运行数，保证一个部门不会占满全部名额。
同一部门内先来先服务；某部门已到上限时，不挡住后面其他部门的请求。

对话（流式）与场景调用（抽取、润色、校对…）共用同一个闸门。平台是单进程，计数放在内存里。
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, "") or default))
    except ValueError:
        return default


@dataclass(eq=False)
class Ticket:
    key: int
    entered: bool = False


class Gate:
    def __init__(self, total: int, per_key: int):
        self.total, self.per_key = total, per_key
        self._lock = threading.Lock()
        self._waiting: list[Ticket] = []
        self._running: dict[int, int] = {}

    def join(self, key: int | None) -> Ticket:
        t = Ticket(int(key or 0))
        with self._lock:
            self._waiting.append(t)
        return t

    def _has_room(self, key: int, running: dict[int, int]) -> bool:
        if self.total and sum(running.values()) >= self.total:
            return False
        return not (self.per_key and running.get(key, 0) >= self.per_key)

    def try_enter(self, t: Ticket) -> bool:
        """轮到自己且有名额时进入。排在前面、但受本部门上限所限的请求不挡住其他部门。"""
        with self._lock:
            if t.entered:
                return True
            for w in self._waiting:
                if self._has_room(w.key, self._running):
                    if w is not t:
                        return False          # 前面有人现在就能进：让他先进
                    self._waiting.remove(t)
                    self._running[t.key] = self._running.get(t.key, 0) + 1
                    t.entered = True
                    return True
                if w is t:
                    return False
            return False

    def ahead(self, t: Ticket) -> int:
        with self._lock:
            return self._waiting.index(t) if t in self._waiting else 0

    def leave(self, t: Ticket) -> None:
        """离开（运行结束或放弃排队），可重复调用。"""
        with self._lock:
            if t.entered:
                t.entered = False
                n = self._running.get(t.key, 0) - 1
                if n > 0:
                    self._running[t.key] = n
                else:
                    self._running.pop(t.key, None)
            elif t in self._waiting:
                self._waiting.remove(t)

    def wait(self, key: int | None, timeout: float) -> Ticket | None:
        """同步等待名额（场景调用用）；超时返回 None。"""
        t = self.join(key)
        end = time.monotonic() + timeout
        while not self.try_enter(t):
            if time.monotonic() > end:
                self.leave(t)
                return None
            time.sleep(0.2)
        return t

    def snapshot(self) -> dict:
        with self._lock:
            return {"max_total": self.total, "max_per_dept": self.per_key,
                    "running": sum(self._running.values()), "waiting": len(self._waiting)}


GATE = Gate(_int("CTAS_AGENT_MAX_CONCURRENT", 32), _int("CTAS_AGENT_MAX_PER_DEPT", 12))
QUEUE_TIMEOUT = _int("CTAS_AGENT_QUEUE_TIMEOUT", 180)      # 排队最长等待（秒），超时提示稍后再试
BUSY = "当前使用智能体的人较多，排队超时，请稍后再试"
