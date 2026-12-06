#!/usr/bin/env python3
"""postprocess_signals.py — 加工段的可选信号：数字交叉验证与查询词回声。"""
from __future__ import annotations
from typing import Any, Callable
def detect_number_conflict(query: str, merged: list[dict[str, Any]], mode: str, depth: str, log: Callable[[str], None] | None = None) -> dict[str, Any] | None:
    """多源同指标数值分歧信号（与 fact_alignment 并列的轻量核验提示）。"""
    if not merged or len(merged) < 3 or mode in ("fast", "budget") or depth == "fast": return None
    try:
        from engine_env import env_flag
        if not env_flag("ARGO_NUMBER_CROSSCHECK", True): return None
        from fact_crosscheck import crosscheck_numbers
        nc = crosscheck_numbers(query, merged[:10])
        if nc.get("has_conflict"): return {"has_conflict": True, "indicator": nc.get("indicator", ""), "values": nc.get("values", []), "sources": nc.get("sources", []), "suggestion": nc.get("suggestion", "")}
    except Exception as e:
        if log: log(f"数字交叉验证跳过: {type(e).__name__}")
    return None
_LIST_DOMAINS: frozenset[str] = frozenset({"hot_trending", "zhihu_hot_list", "ths_hot_search"})
def echo_recovery_needed(results: list[dict[str, Any]], query: str, *, domain: str | None = None) -> bool:
    """恢复链是否该因「查询词回声」触发——有结果、但整批是查询某一个词的"""
    if domain in _LIST_DOMAINS: return False
    try:
        from query_signals import is_query_echo
    except ImportError:
        return False  # 判据不可用不拦（fail-open）
    return bool(results) and is_query_echo(results, query)
def interleave_by_source(results: list[dict[str, Any]], max_results: int) -> list[dict[str, Any]]:
    """按平台轮询交错取样，保证全网热榜等横向聚合域各平台头部均衡露出。"""
    if not results or max_results <= 0: return []
    buckets: dict[str, list[dict[str, Any]]] = {}
    for r in results: src = str(r.get("source") or r.get("_engine") or "unknown"); buckets.setdefault(src, []).append(r)
    if len(buckets) <= 1: return results[:max_results]
    ordered = list(buckets.values())
    out: list[dict[str, Any]] = []
    idx = 0
    while len(out) < max_results:
        progressed = False
        for lst in ordered:
            if idx < len(lst):
                progressed = True; out.append(lst[idx])
                if len(out) >= max_results: break
        if not progressed: break
        idx += 1
    return out
def drop_echo_items(results: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """过滤查询词回声条目，让恢复链继续往「换引擎」走。"""
    if not results: return results
    try:
        from query_signals import is_query_echo
        from tfidf_router import tokenize
    except ImportError:
        return results  # 判据不可用不过滤（fail-open）
    if not is_query_echo(results, query): return results
    q_set = set(tokenize(query)); return [r for r in results if not (isinstance(r, dict) and 0 < len(q_set & set(tokenize(r.get("title") or ""))) <= 1)]
