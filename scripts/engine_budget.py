#!/usr/bin/env python3
"""engine_budget.py — 单次引擎调用的墙钟预算闸（唯一真源）。

## 解决什么问题

引擎构建器普遍把「调用方 timeout」当成「**每个** HTTP 请求的超时」，而不是
「**整次**调用的预算」。单请求型构建器两者等价，扇出型（多端点 / 多变体 /
多日回溯 / 重试）却会把预算乘上请求数：

  - thesportsdb：3 端点 × 最多 5 个变体（变体内还有一次瞬时重试），2s 预算
    实测发出 30 个请求、授予等待合计 60s（2026-11-30 实测）；
  - flk_law：两试各拿满声明值 25s，中间还有固定 `sleep(4)`；
  - shfe：交易日回溯最多 12 次，每次拿满声明值；
  - sec_companyfacts / defillama：`max(to, 10)` / `max(timeout, 20)` 主动
    把调用方预算抬高，调度层的收紧对它们完全不生效。

## 为什么不能只靠调度层兜

dispatch 用 daemon 线程 + 有界等待，**用户可见墙钟**确实收得住，但那条在飞
的线程会继续跑到自己的 socket 超时；而变体召回波与恢复链是**同步**调用引擎，
预算检查拦不住在飞的那一枪——变体波自设 8s 总闸，单引擎扇出仍可拖到分钟级。

## 做法

线程局部截止时间：`engines.search` 在调用构建器前 `bind_budget(call_to)`，
`engines_base.http_open` 在发出请求前按剩余量夹紧 timeout；剩余不足
`MIN_ATTEMPT_S` 时直接抛 `BudgetExhausted`（`TimeoutError` 子类：既有
`except Exception` 分支与 `classify_error_status` 都按超时处理，不需要每个
构建器各改一遍；`safe_search` 把 `TimeoutError` 记成 warning 而不是带堆栈的
error，预算用尽不该淹成每引擎一条告警风暴）。

没有绑定时 `clamp_timeout` 原样返回——fetch / research / 测试直调 builder
等非引擎路径行为零变化。
"""

from __future__ import annotations

import contextlib
import functools
import math
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

# 剩余预算低于这个数就不再发起请求：一次 HTTP 留不到 0.2s 只会多一条注定的
# 超时，并把「预算已尽」伪装成引擎自身的网络失败。
MIN_ATTEMPT_S = 0.2

_STATE = threading.local()


class BudgetExhausted(TimeoutError):
    """本次引擎调用的预算已用尽，请求未发出。"""


def _deadline() -> float | None:
    return getattr(_STATE, "deadline", None)


@contextlib.contextmanager
def bind_budget(seconds: float | None) -> Iterator[None]:
    """把当前调用线程的引擎预算设为 seconds 秒（None / 非正数 = 不设闸）。

    嵌套调用只收紧不放宽：已有外层预算时取 min(prev, new_dl)，
    内层传入 None / <=0 时保留外层预算而非清零。
    """
    prev = _deadline()
    try:
        budget = float(seconds) if seconds is not None else 0.0
    except (TypeError, ValueError):
        budget = 0.0
    if math.isfinite(budget) and budget > 0:
        new_dl = time.monotonic() + budget
        _STATE.deadline = min(prev, new_dl) if prev is not None else new_dl
    else:
        _STATE.deadline = prev
    try:
        yield
    finally:
        _STATE.deadline = prev


def remaining() -> float | None:
    """剩余预算秒数；未绑定预算时返回 None。"""
    dl = _deadline()
    if dl is None:
        return None
    return dl - time.monotonic()


def clamp_timeout(timeout: float | None, engine: str = "") -> float:
    """把单次请求超时夹到剩余预算内；预算已尽抛 BudgetExhausted。

    未绑定预算时原样返回 timeout（非引擎路径与测试直调不受影响）。
    已绑定预算时，timeout 为 None / 非有限值 / <=0 统一按剩余预算封顶，
    防止无限超时或非法值穿透预算闸。
    """
    left = remaining()
    if left is None:
        return timeout  # type: ignore[return-value]
    if left < MIN_ATTEMPT_S:
        raise BudgetExhausted(
            f"引擎调用预算已用尽（{engine or '?'}，剩余 {max(0.0, left):.2f}s）")
    try:
        to = float(timeout) if timeout is not None else float("inf")
    except (TypeError, ValueError):
        return left
    if not math.isfinite(to) or to <= 0:
        return left
    return min(to, left)


def sleep(seconds: float) -> None:
    """引擎内退避等待：越过剩余预算时截断到剩余量（未绑定预算=time.sleep）。"""
    left = remaining()
    if left is None:
        time.sleep(seconds)
        return
    time.sleep(max(0.0, min(float(seconds), left)))


def curl_proc_timeout(timeout: float) -> float:
    """curl 子进程外层硬上限。

    curl 自己按 ``--max-time timeout`` 收工，外层原本给 ``timeout + 5`` 的宽限；
    但引擎预算绑定时，这个 +5 秒在预算之外（预算 2s 最坏等 7s）。这里在有
    绑定预算时收敛到「剩余预算 + 1s」：既保留进程被杀所需的一点余量，又保证
    整次引擎调用不越过预算。未绑定预算时保持历史行为。
    """
    hard = float(timeout) + 5.0
    left = remaining()
    if left is None:
        return hard
    return max(0.2, min(hard, float(left) + 1.0))


@contextlib.contextmanager
def timeout_scope(client: Any) -> Iterator[None]:
    """临时把 `client.timeout` 夹到剩余预算，退出时恢复（无绑定预算=不动）。

    给持有 timeout 属性的客户端对象用（http_client.HttpClient）：一次调用里
    的 GET/指纹仿冒/重定向链/连接池都读它，夹一处即全覆盖。
    """
    base = client.timeout
    client.timeout = clamp_timeout(base)
    try:
        yield
    finally:
        client.timeout = base


def propagate(fn: Callable[..., Any]) -> Callable[..., Any]:
    """把当前线程的截止时间透传给子线程回调（ThreadPoolExecutor 不会继承 thread-local）。"""
    dl = _deadline()
    if dl is None:
        return fn

    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        prev = _deadline()
        _STATE.deadline = dl
        try:
            return fn(*args, **kwargs)
        finally:
            _STATE.deadline = prev

    return _wrapped
