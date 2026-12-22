#!/usr/bin/env python3
"""stop_control.py — 停止/继续判据的唯一决策表。

搜索、研究、站点爬取原先把「什么时候停」写在三个地方，原因词也各自一套。
本模块只收敛**判据与词表**，不改变各执行器的预算与质量门槛：

- 研究：两个独立一手源一致 / 步数用尽无一手 / 只有转述；
- 爬取：覆盖达标 / 连续零增益 / 页数上限；
- 搜索：结果足量与查询覆盖（委托 query_signals，保持原判据）。

执行器负责收集增量，本模块负责给出 ``StopDecision``。这样影子日志、
诊断输出和测试可以引用同一组原因，不再靠字符串对齐。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Sequence

STOP_TWO_PRIMARY_AGREE = "two_primary_agree"
STOP_BUDGET_EXHAUSTED = "budget_exhausted"
STOP_ONLY_RETELLINGS = "only_retellings"
STOP_COVERED = "covered"
STOP_NO_GAIN = "no_gain"
STOP_MAX_PAGES = "max_pages"
STOP_SUFFICIENT = "sufficient"
CONTINUE_NO_RESULTS = "no_results"
CONTINUE_INSUFFICIENT = "insufficient"

STOP_REASONS = frozenset(
    {
        STOP_TWO_PRIMARY_AGREE,
        STOP_BUDGET_EXHAUSTED,
        STOP_ONLY_RETELLINGS,
        STOP_COVERED,
        STOP_NO_GAIN,
        STOP_MAX_PAGES,
        STOP_SUFFICIENT,
    }
)


@dataclass(frozen=True)
class StopDecision:
    """一次停机判定：action 只允许 stop / continue。"""

    action: Literal["stop", "continue"]
    reason: str
    detail: str = ""
    streak: int = 0


def _stop(reason: str, detail: str = "", streak: int = 0) -> StopDecision:
    if reason not in STOP_REASONS:
        raise ValueError(f"未登记的停机原因: {reason!r}")
    return StopDecision("stop", reason, detail, streak)


def _continue(reason: str, detail: str = "", streak: int = 0) -> StopDecision:
    return StopDecision("continue", reason, detail, streak)


def research_decision(
    results: Sequence[dict[str, Any]],
    ran_outcomes: Sequence[dict[str, Any]],
    source_grades: dict[str, Any] | None = None,
) -> StopDecision:
    """研究阶段的三条停止条件，顺序与原有 decide_stop 完全一致。"""
    from research_control import independent_primaries_agree, only_retellings

    if independent_primaries_agree(list(results), source_grades):
        return _stop(STOP_TWO_PRIMARY_AGREE)
    if any(isinstance(o, dict) and o.get("exhausted") and not o.get("has_primary") for o in ran_outcomes):
        return _stop(STOP_BUDGET_EXHAUSTED)
    if only_retellings(list(results), source_grades):
        return _stop(STOP_ONLY_RETELLINGS)
    return _continue(CONTINUE_INSUFFICIENT)


def crawl_decision(
    *,
    pages: int,
    max_pages: int,
    adaptive: bool,
    covered_blocks: int = 0,
    covered_goal: int = 0,
    gain: int = 0,
    no_gain_streak: int = 0,
    stall_limit: int = 2,
) -> StopDecision:
    """站点爬取的停机判定；覆盖优先于零增益，与 crawl._crawl 原顺序一致。"""
    if pages >= max_pages:
        return _stop(STOP_MAX_PAGES)
    if not adaptive:
        return _continue(CONTINUE_INSUFFICIENT, streak=no_gain_streak)
    if covered_goal > 0 and covered_blocks >= covered_goal:
        return _stop(STOP_COVERED, detail=f"{covered_blocks}/{covered_goal}")
    if gain <= 0:
        streak = no_gain_streak + 1
        if streak >= max(1, stall_limit):
            return _stop(STOP_NO_GAIN, detail=f"连续 {streak} 批零增益", streak=streak)
        return _continue(CONTINUE_INSUFFICIENT, detail=f"零增益 {streak}/{stall_limit}", streak=streak)
    return _continue(CONTINUE_INSUFFICIENT, streak=0)


def search_decision(
    results: Sequence[dict[str, Any]],
    *,
    mode: str = "auto",
    min_results: int | None = None,
    query: str = "",
    domain: str | None = None,
) -> StopDecision:
    """搜索足量判据委托 query_signals，保持原有质量门槛。"""
    goods = [r for r in results if isinstance(r, dict) and "error" not in r]
    if not goods:
        return _continue(CONTINUE_NO_RESULTS)
    from query_signals import results_sufficient

    if results_sufficient(goods, mode=mode, min_results=min_results, query=query, domain=domain):
        return _stop(STOP_SUFFICIENT)
    return _continue(CONTINUE_INSUFFICIENT)
