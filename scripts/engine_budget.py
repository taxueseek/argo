#!/usr/bin/env python3
"""engine_budget.py — 单次引擎调用的墙钟预算闸（唯一真源）。"""
from __future__ import annotations
import contextlib, functools, math, threading, time
from collections.abc import Callable, Iterator
from typing import Any
MIN_ATTEMPT_S = 0.2
_STATE = threading.local()
class BudgetExhausted(TimeoutError):
    """本次引擎调用的预算已用尽，请求未发出。"""
def _deadline() -> float | None: return getattr(_STATE, "deadline", None)
@contextlib.contextmanager
def bind_budget(seconds: float | None) -> Iterator[None]:
    """把当前调用线程的引擎预算设为 seconds 秒（None / 非正数 = 不设闸）。"""
    prev = _deadline()
    try:
        budget = float(seconds) if seconds is not None else 0.0
    except (TypeError, ValueError):
        budget = 0.0
    if math.isfinite(budget) and budget > 0: new_dl = time.monotonic() + budget; _STATE.deadline = min(prev, new_dl) if prev is not None else new_dl
    else:
        _STATE.deadline = prev
    try:
        yield
    finally:
        _STATE.deadline = prev
def remaining() -> float | None:
    """剩余预算秒数；未绑定预算时返回 None。"""
    dl = _deadline()
    if dl is None: return None
    return dl - time.monotonic()
def clamp_timeout(timeout: float | None, engine: str = "") -> float:
    """把单次请求超时夹到剩余预算内；预算已尽抛 BudgetExhausted。"""
    left = remaining()
    if left is None:
        return timeout  # type: ignore[return-value]
    if left < MIN_ATTEMPT_S: raise BudgetExhausted(f"引擎调用预算已用尽（{engine or '?'}，剩余 {max(0.0, left):.2f}s）")
    try:
        to = float(timeout) if timeout is not None else float("inf")
    except (TypeError, ValueError):
        return left
    if not math.isfinite(to) or to <= 0: return left
    return min(to, left)
def sleep(seconds: float) -> None:
    """引擎内退避等待：越过剩余预算时截断到剩余量（未绑定预算=time.sleep）。"""
    left = remaining()
    if left is None: time.sleep(seconds); return
    time.sleep(max(0.0, min(float(seconds), left)))
def curl_proc_timeout(timeout: float) -> float:
    """curl 子进程外层硬上限。"""
    hard = float(timeout) + 5.0; left = remaining()
    if left is None: return hard
    return max(0.2, min(hard, float(left) + 1.0))
@contextlib.contextmanager
def timeout_scope(client: Any) -> Iterator[None]:
    """临时把 `client.timeout` 夹到剩余预算，退出时恢复（无绑定预算=不动）。"""
    base = client.timeout; client.timeout = clamp_timeout(base)
    try:
        yield
    finally:
        client.timeout = base
def propagate(fn: Callable[..., Any]) -> Callable[..., Any]:
    """把当前线程的截止时间透传给子线程回调（ThreadPoolExecutor 不会继承 thread-local）。"""
    dl = _deadline()
    if dl is None: return fn
    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        prev = _deadline(); _STATE.deadline = dl
        try:
            return fn(*args, **kwargs)
        finally:
            _STATE.deadline = prev
    return _wrapped
