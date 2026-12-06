#!/usr/bin/env python3
"""research_strategy.py — 深度研究路由策略解析（从 research.py 拆分）"""
from __future__ import annotations
from functools import lru_cache
@lru_cache(maxsize=8)
def resolve_route_strategy(route_strategy: str | None, mode: str) -> str:
    """把显式策略 + mode 解析为实际生效策略（local_first / cost_aware / full）。"""
    if route_strategy in ("local_first", "full"): return route_strategy
    if route_strategy == "cost_aware": return "cost_aware"
    if mode == "fast": return "local_first"
    return "cost_aware"
def should_use_local_first(strategy: str) -> bool:
    """该策略是否走「先本地、不足升级」的两段式。"""
    return strategy == "local_first"
