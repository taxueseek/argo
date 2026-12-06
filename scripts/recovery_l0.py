#!/usr/bin/env python3
"""recovery_l0 — 恢复链 L0：early-stop 误判时补跑被跳过的同域引擎。"""
from __future__ import annotations
import engine_states, time
from typing import Any, Callable
from search_rank import deduplicate_by_url, rrf_merge
_MIN_USEFUL_SLICE_S = 1.5
def _deliverable(res: list[dict[str, Any]]) -> list[dict[str, Any]]:
    goods = [r for r in res if isinstance(r, dict) and "error" not in r]
    try:
        from serp_guard import drop_shell_urls
    except ImportError:
        return goods  # 守卫不可用 → 壳不过滤（fail-open，与模块容错一致）
    return drop_shell_urls(goods)
def finalize_l3_results(rec_results: list[dict[str, Any]], max_results: int) -> list[dict[str, Any]]:
    """L3 恢复结果收口：去重 → 壳过滤 → 截断。"""
    merged = deduplicate_by_url(rec_results)
    try:
        from serp_guard import drop_shell_urls
    except ImportError:
        pass
    else:
        merged = drop_shell_urls(merged)
    return merged[:max_results]
def maybe_retry_skipped(early_stopped: bool, engines_combo: list[str], raw_results: dict[str, list[dict[str, Any]]], available_engines: Callable[[], list[str] | set[str]], query: str, run_one: Callable[..., tuple[str, list[dict[str, Any]], Any, float]], ingest: Callable[..., None], max_results: int, emit_usage: Callable[[str, dict[str, Any]], bool] | None, deadline: float | None = None) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """early-stop 误判后的 L0 恢复：补跑被跳过的同域引擎。"""
    if not early_stopped: return [], None
    skipped = [e for e in engines_combo if e not in raw_results]
    if not skipped: return [], None
    try:
        available = set(available_engines())
    except Exception:
        available = None
    lists: list[list[dict[str, Any]]] = []
    for eng in skipped:
        if deadline is not None:
            remain = deadline - time.monotonic()
            if remain <= 0 or remain < _MIN_USEFUL_SLICE_S: break
        if available is not None and eng not in available: continue
        try:
            _e, res, _out, _lat = run_one(eng); ingest(_e, res, _out, _lat); goods = _deliverable(res)
            if goods:
                for r in goods: r.setdefault("_engine", eng)
                lists.append(goods)
        except Exception:
            continue
    if not lists: return [], None
    merged = (rrf_merge(lists) if len(lists) > 1 else deduplicate_by_url(lists[0]))
    merged = merged[:max_results]
    if not merged: return [], None
    by_eng: dict[str, list[dict[str, Any]]] = {}
    for r in merged:
        eng = r.get("_engine") or r.get("source") or ""
        if eng: r.setdefault("consensus_engines", [eng]); by_eng.setdefault(eng, []).append(r)
    for eng, lst in by_eng.items(): raw_results.setdefault(eng, lst)
    info = {"triggered": True, "recovered": True, "level_used": engine_states.RECOVERY_LEVEL_L0, "strategy_used": "retry_skipped", "steps_tried": [{"level": engine_states.RECOVERY_LEVEL_L0, "strategy": "retry_skipped", "query": query, "engines": skipped, "outcome": f"{len(merged)} results"}], "final_query": query, "note": "early-stop 误判后补跑 skipped 引擎成功"}
    if emit_usage is not None:
        try:
            emit_usage("recovery", {"query": (query[:60] if query else query), "triggered": True, "recovered": True, "level_used": engine_states.RECOVERY_LEVEL_L0, "strategy_used": "retry_skipped", "steps_tried": 1, "final_query": (query[:60] if query else query), "note": info["note"]})
        except Exception:
            pass
    return merged, info
