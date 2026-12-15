#!/usr/bin/env python3
"""text_fingerprint.py — 统一零依赖中英文分词、64-bit SimHash 与 Jaccard 指纹原语（桥接自 argo_rank.primitives）。"""
from __future__ import annotations

import _argo_rank_bridge  # noqa: F401
from argo_rank.primitives.text_fingerprint import (
    hamming64,
    jaccard_similarity,
    simhash64,
    tokenize_cjk_latin,
)

__all__ = [
    "tokenize_cjk_latin",
    "simhash64",
    "hamming64",
    "jaccard_similarity",
]
