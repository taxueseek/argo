#!/usr/bin/env python3
"""loop_rerank.py — 进程内双遍对比重排（Loop-Rerank + LoopCD，桥接自 argo_rank.rank）。"""
from __future__ import annotations

from typing import Callable

import _argo_rank_bridge  # noqa: F401
from argo_rank.rank.loop_rerank import (
    DEFAULT_BETA_NEG,
    DEFAULT_K_TOP,
    DEFAULT_LAMBDA,
    DEFAULT_M_TERMS,
    _MIN_POOL,
    refine_relevance_scores,
)
from engine_env import env_flag


def loop_rerank_enabled() -> bool:
    """双遍对比重排开关（默认开；=0 关闭退回 1-pass）。"""
    return env_flag("ARGO_LOOP_RERANK", default=True)


def maybe_refine_scores(
    query: str,
    docs: list[tuple[str, str]],
    base_scores: list[float] | None,
    query_units: set[str] | None,
    unit_fn: Callable[[str], list[str]],
    fallback_scorer: Callable[[set[str], str, str], float],
) -> list[float] | None:
    """`ranking_relevance_scores` 的可插拔入口：开关关闭时零开销透传。"""
    if not loop_rerank_enabled() or len(docs) < _MIN_POOL:
        return base_scores
    q_units = query_units if query_units is not None else set(unit_fn(query))
    s1 = (
        base_scores
        if base_scores is not None
        else [fallback_scorer(q_units, title, snippet) for title, snippet in docs]
    )
    return refine_relevance_scores(docs, s1, q_units, unit_fn)
