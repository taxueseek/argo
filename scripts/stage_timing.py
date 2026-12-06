#!/usr/bin/env python3
"""stage_timing.py — 阶段耗时计时器（--explain-timing 的载体）。"""
from __future__ import annotations
import time
from typing import Any
class StageTiming:
    """各阶段墙钟耗时（毫秒）。"""
    __slots__ = ("marks",)
    def __init__(self) -> None: self.marks: dict[str, float] = {}
    def add(self, stage: str, ms: float) -> None: self.marks[stage] = round(self.marks.get(stage, 0.0) + ms, 3)
    def summary(self, total_ms: int | None = None) -> dict[str, Any]:
        """按耗时降序返回，并附占比。"""
        total = float(total_ms) if total_ms else sum(self.marks.values())
        rows = [{"stage": k, "ms": v, "pct": (round(v * 100.0 / total, 1) if total else 0.0)} for k, v in sorted(self.marks.items(), key=lambda kv: -kv[1])]
        return {"stages_ms": round(total, 3), "stages": rows}
def tick(timing: StageTiming | None) -> float | None:
    """取时点；未开计时返回 None——关闭时连 perf_counter 都不调。"""
    return time.perf_counter() if timing is not None else None
def tock(timing: StageTiming | None, stage: str, t0: float | None) -> None:
    if timing is not None and t0 is not None: timing.add(stage, (time.perf_counter() - t0) * 1000.0)
