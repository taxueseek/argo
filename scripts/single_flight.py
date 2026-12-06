#!/usr/bin/env python3
"""single_flight.py — 进程内单飞合并：并发相同引擎调用只打一次上游。"""
from __future__ import annotations
import os, threading, time
from typing import Any, Callable, TypeVar
T = TypeVar("T")
_DEFAULT_WAIT_TIMEOUT_S = 60.0
def _enabled() -> bool:
    from engine_env import env_flag
    return env_flag("ARGO_TOOL_CALL_COALESCE", default=True)
class SingleFlightCoalescer:
    """线程版单飞合并器（供引擎执行层复用）。"""
    def __init__(self, name: str = "") -> None:
        self.name = name; self._cond = threading.Condition()
        self._inflight: dict[str, tuple[threading.Event, list, float]] = {}
        self._lock = threading.Lock(); self.leaders = 0; self.coalesced = 0
    def _register_leader(self, key: str) -> None:
        with self._lock: self._inflight[key] = (threading.Event(), [], time.time()); self.leaders += 1
    def _deregister(self, key: str) -> None:
        with self._lock: self._inflight.pop(key, None)
    def run(self, key: str, fn: Callable[[], T], *, wait_timeout: float = _DEFAULT_WAIT_TIMEOUT_S) -> T:
        if not key or not _enabled(): return fn()
        with self._cond:
            entry = self._inflight.get(key); leader = entry is None
            if leader: self._register_leader(key)
            else:
                self.coalesced += 1
        if not leader:
            event, slots, started = entry  # type: ignore[assignment]
            waited = 0.0
            while not event.is_set():
                if waited >= wait_timeout:
                    break  # 超时：降级独立调用
                step = min(1.0, wait_timeout - waited); event.wait(timeout=step); waited += step
            if event.is_set() and slots and not isinstance(slots[0], BaseException):
                return slots[0]  # type: ignore[return-value]
            return fn()
        try:
            result = fn()
        except BaseException as exc:  # noqa: BLE001
            self._publish(key, exc); self._deregister(key); raise
        self._publish(key, result); self._deregister(key); return result
    def _publish(self, key: str, value: Any) -> None:
        with self._cond:
            entry = self._inflight.get(key)
            if entry is None: return
            event, slots, _ = entry
            with self._lock:
                if slots: slots[0] = value
                else:
                    slots.append(value)
            event.set(); self._cond.notify_all()
    def stats(self) -> dict[str, int]:
        with self._lock: return {"leaders": self.leaders, "coalesced": self.coalesced, "inflight": len(self._inflight)}
_engine_coalescer = SingleFlightCoalescer("engines")
def engine_coalescer() -> SingleFlightCoalescer: return _engine_coalescer
