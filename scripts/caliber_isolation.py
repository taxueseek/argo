#!/usr/bin/env python3
"""caliber_isolation.py — 口径隔离：不同口径的引擎结果不直接 merge（桥接自 argo_rank.rank）。"""
from __future__ import annotations

from typing import Any

import _argo_rank_bridge  # noqa: F401
from argo_rank.rank.caliber import (
    CALIBER_GROUPS as _CALIBER_GROUPS,
    CALIBER_K as _CALIBER_K,
    CALIBER_PRIORITY as _CALIBER_PRIORITY,
    CALIBER_REDUNDANCY_DECAY as _CALIBER_REDUNDANCY_DECAY,
    _dedupe_key,
    _merge_evidence,
    caliber_of,
    group_by_caliber,
    merge_by_caliber as _ir_merge_by_caliber,
    merge_cross_caliber_duplicates as _ir_merge_cross_caliber_duplicates,
    merge_within_caliber as _ir_merge_within_caliber,
)


def merge_cross_caliber_duplicates(rows: list[dict[str, Any]], canonical_url=None) -> list[dict[str, Any]]:
    """按归一 URL 合并跨口径重复条；保留共识证据并叠加跨口径边际共振增益。"""
    return _ir_merge_cross_caliber_duplicates(rows, canonical_url_fn=canonical_url)


def merge_within_caliber(
    groups: list[list[dict[str, Any]]],
    k: int = 60,
    weighted: bool = True,
    lang: str | None = None,
    _canonical_url=None,
    _engine_weight=None,
    caliber: str = "general",
) -> list[dict[str, Any]]:
    """同口径内做 IASF 信息精算与子模 RRF 融合。"""
    if _engine_weight is None and weighted:
        from search_rank import _engine_weight as _engine_weight
    return _ir_merge_within_caliber(
        groups,
        k=k,
        weighted=weighted,
        lang=lang,
        canonical_url_fn=_canonical_url,
        engine_weight_fn=_engine_weight,
        caliber=caliber,
    )


def merge_by_caliber(
    ranked_lists: list[list[dict[str, Any]]],
    k: int = 60,
    weighted: bool = True,
    lang: str | None = None,
    _canonical_url=None,
    _engine_weight=None,
    caliber_priority=None,
    caliber_weights=None,
) -> list[dict[str, Any]]:
    """口径隔离的 RRF 融合：同口径内 merge，跨口径按优先级或意图权重交错输出。"""
    if _engine_weight is None and weighted:
        from search_rank import _engine_weight as _engine_weight
    return _ir_merge_by_caliber(
        ranked_lists,
        k=k,
        weighted=weighted,
        lang=lang,
        canonical_url_fn=_canonical_url,
        engine_weight_fn=_engine_weight,
        caliber_priority=caliber_priority,
        caliber_weights=caliber_weights,
    )


__all__ = [
    "_CALIBER_GROUPS",
    "_CALIBER_PRIORITY",
    "_CALIBER_K",
    "_CALIBER_REDUNDANCY_DECAY",
    "caliber_of",
    "group_by_caliber",
    "merge_cross_caliber_duplicates",
    "merge_within_caliber",
    "merge_by_caliber",
]
