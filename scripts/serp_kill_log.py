#!/usr/bin/env python3
"""serp_kill_log — serp_guard 整页误杀的运行内账本（2026-10-10 方案甲）。"""
from __future__ import annotations
import threading
from typing import Any
SERP_GUARD_ENGINES = frozenset({"local_bing", "local_baidu", "local_sogou", "people_daily"})
_LOCK = threading.Lock()
_KILLS: list[dict[str, Any]] = []
def serp_guard_apply(engine_name: str, query: str, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """守卫接线：命中引擎且整页判垃圾 → 记账后返回 []（诚实空语义不变）。"""
    if not results or not isinstance(results, list) or engine_name not in SERP_GUARD_ENGINES: return results
    try:
        from serp_guard import is_junk_serp
    except ImportError:
        return results  # fail-open：守卫自身故障不放大成搜索故障
    if is_junk_serp(query, results):
        with _LOCK: _KILLS.append({"engine": engine_name, "results": len(results)})
        return []
    return results
def drain_serp_guard_kills() -> list[dict[str, Any]]:
    """取走并清空本进程累计的整页击杀记录（search 层专用）。"""
    with _LOCK: kills = list(_KILLS); _KILLS.clear(); return kills
def clean_engine_lists(raw_results: dict[str, list[Any]], query: str) -> list[list[dict[str, Any]]]:
    """raw_results{engine → results} → 去 error + SERP 守卫后的非空列表。"""
    out: list[list[dict[str, Any]]] = []
    for eng, res in (raw_results or {}).items():
        goods = [r for r in (res or []) if isinstance(r, dict) and "error" not in r]
        if not goods: continue
        goods = serp_guard_apply(eng, query, goods)
        if goods: out.append(goods)
    return out
