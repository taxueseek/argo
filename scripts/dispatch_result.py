#!/usr/bin/env python3
"""dispatch_result.py — 引擎编排的产出对象与墙钟记账（2026-10-21 从 engine_dispatch 拆出）。"""
from __future__ import annotations
from typing import Any
__all__ = ["DispatchResult", "summarize_dispatch"]
class DispatchResult:
    """编排产出 + 两个钩子（融合后仍要补搜的路径用）。"""
    __slots__ = ("raw_results", "engine_outcomes", "engine_latency", "wasted_ms", "early_stopped", "run_one", "ingest", "budget_used_ms", "budget_total_ms", "useful_ms", "first_sufficient_ms", "tail_wait_ms", "abandoned_engine_ms", "stranded", "effect_row")
    def __init__(self, raw_results: Any, engine_outcomes: Any, engine_latency: Any, wasted_ms: int, early_stopped: bool, run_one: Any, ingest: Any, budget_used_ms: int | None = None, budget_total_ms: int | None = None, useful_ms: int = 0, first_sufficient_ms: int = 0, tail_wait_ms: int = 0, abandoned_engine_ms: int | None = None, stranded: Any = (), effect_row: Any = None) -> None:
        self.raw_results = raw_results; self.engine_outcomes = engine_outcomes; self.engine_latency = engine_latency; self.wasted_ms = wasted_ms
        self.early_stopped = early_stopped; self.run_one = run_one; self.ingest = ingest; self.budget_used_ms = budget_used_ms
        self.budget_total_ms = budget_total_ms; self.useful_ms = useful_ms; self.first_sufficient_ms = first_sufficient_ms; self.tail_wait_ms = tail_wait_ms
        self.abandoned_engine_ms = (wasted_ms if abandoned_engine_ms is None else abandoned_engine_ms); self.stranded = tuple(stranded or ()); self.effect_row = effect_row
def summarize_dispatch(*, wall_ms: int, contributed_ms: list[float], first_result_at: float | None, first_sufficient_at: float | None, base: float, abandoned_ms: list[float]) -> dict[str, int]:
    """把调度器的事件时刻折算成对外记账字段（纯函数，便于单测）。"""
    useful_ms = int(min(max(contributed_ms), wall_ms)) if contributed_ms else 0
    def _rel(at: float | None) -> int:
        if at is None: return 0
        return int(min(max(at - base, 0.0), wall_ms / 1000.0) * 1000)
    first_result_ms = _rel(first_result_at); first_sufficient_ms = _rel(first_sufficient_at); anchor = first_sufficient_ms or first_result_ms
    return {"useful_ms": useful_ms, "first_result_ms": first_result_ms, "first_sufficient_ms": first_sufficient_ms, "tail_wait_ms": max(0, wall_ms - anchor) if anchor else 0, "abandoned_engine_ms": int(sum(abandoned_ms))}
