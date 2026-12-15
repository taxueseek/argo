#!/usr/bin/env python3
"""cache_similarity.py — 缓存侧的查询归一化与近重复判定（桥接自 argo_rank.primitives）。"""
from __future__ import annotations

import _argo_rank_bridge  # noqa: F401
from argo_rank.primitives.similarity import (
    FRESHNESS_QUERY_RE,
    MINHASH_PERM as _MINHASH_PERM,
    NGRAM_N as _NGRAM_N,
    _hash_token,
    _ngrams,
    is_freshness_sensitive_query,
    minhash_signature as _signature,
    normalize_query,
    query_similarity,
    split_qualifiers,
)

__all__ = [
    "normalize_query",
    "query_similarity",
    "split_qualifiers",
    "is_freshness_sensitive_query",
    "FRESHNESS_QUERY_RE",
    "_MINHASH_PERM",
    "_NGRAM_N",
    "_hash_token",
    "_ngrams",
    "_signature",
]
