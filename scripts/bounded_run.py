#!/usr/bin/env python3
"""bounded_run.py — 有界并发执行：总墙钟时间一到就返回，不被慢任务拖住。"""
from __future__ import annotations
import contextlib, math, threading, time
from typing import Any, Callable, Generic, TypeVar
try:  # 测试域由 tests/_measure 注入虚拟时钟；运行期退回真实时间
    from _measure import clock, fetch_sleep, poll_wait, task_deadline  # type: ignore
except ImportError:  # pragma: no cover - 生产路径
    clock = time.monotonic; fetch_sleep = time.sleep
    def poll_wait(seconds: float, evt: threading.Event | None = None) -> None: (evt.wait(seconds) if evt is not None else time.sleep(seconds))
    @contextlib.contextmanager
    def task_deadline(_deadline: float | None = None, *, budget_s: float | None = None): yield
I = TypeVar("I")
O = TypeVar("O")
class TaskError(Generic[I]):
    """单个任务执行时抛了异常。用对象而非魔法字符串承载，避免和任务正常返回值混淆。"""
    __slots__ = ("exc", "item")
    def __init__(self, item: I, exc: BaseException): self.item = item; self.exc = exc
    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"TaskError(item={self.item!r}, exc={self.exc!r})"
def run_bounded(items: list[I], worker: Callable[[I], O], wait_s: float, max_workers: int = 3, *, enough: Callable[[list[tuple[I, Any]]], bool] | None = None, stagger_s: float = 0.0, poll: float = 0.01, quorum_ratio: float | None = None, straggler_grace_s: float | None = None) -> tuple[list[tuple[I, Any]], list[I]]:
    """并发执行 ``worker(item)``，总等待不超过 ``wait_s`` 秒。"""
    queue = list(items)
    running: list[tuple[threading.Thread, I, dict]] = []
    finished: list[tuple[I, Any]] = []
    t0 = clock(); deadline = t0 + max(0.0, float(wait_s))
    last_start: float | None = None
    done_evt = threading.Event(); total_items = len(items)
    quorum_target = (math.ceil(total_items * min(1.0, max(0.5, float(quorum_ratio)))) if (quorum_ratio is not None and straggler_grace_s is not None and float(straggler_grace_s) > 0 and total_items >= 2) else None); quorum_armed = False
    def _start(item: I) -> None:
        holder: dict = {}
        def _work() -> None:
            try:
                with task_deadline(budget_s=max(0.0, deadline - t0)): holder["v"] = worker(item)
            except BaseException as exc:  # noqa: BLE001 - 任意任务异常都要隔离
                holder["v"] = TaskError(item, exc)
            finally:
                holder["done"] = True; done_evt.set()
        th = threading.Thread(target=_work, daemon=True); th.start(); running.append((th, item, holder))
    def _harvest() -> bool:
        got = False
        for entry in list(running):
            th, item, holder = entry
            if not holder.get("done"): continue
            running.remove(entry); finished.append((item, holder.get("v", TaskError(item, RuntimeError("任务结束但没有返回值"))))); got = True
        return got
    while queue or running:
        done_evt.clear()
        while queue and len(running) < max(1, int(max_workers)):
            if (stagger_s > 0 and running and last_start is not None and (clock() - last_start) < stagger_s):
                break  # 起步节流：等满 stagger 再补发（对冲）
            _start(queue.pop(0)); last_start = clock()
        _harvest()
        if (quorum_target is not None and not quorum_armed and len(finished) >= quorum_target and (queue or running)): quorum_armed = True; deadline = min(deadline, clock() + float(straggler_grace_s))
        if enough is not None and enough(finished): queue.clear(); break
        if clock() >= deadline: _harvest(); break
        if not queue and not running: break
        remain = deadline - clock(); wait_step = remain
        if queue and stagger_s > 0 and last_start is not None: wait_step = min(wait_step, max(0.0, stagger_s - (clock() - last_start)))
        step = min(poll, wait_step) if poll > 0 else wait_step; poll_wait(step, done_evt)
    _harvest()
    _reraise_policy_denied(finished)
    unfinished: list[I] = list(queue) + [item for _th, item, _h in running]
    return finished, unfinished


def _reraise_policy_denied(finished: list[tuple[Any, Any]]) -> None:
    """策略拒绝不可被有界并发吞掉：EffectDenied 必须冒泡（对应「cannot swallow sandbox error」）。"""
    from effect_policy import EffectDenied
    for _item, value in finished:
        if isinstance(value, TaskError) and isinstance(value.exc, EffectDenied):
            raise value.exc
