#!/usr/bin/env python3
"""cjk_tokens — 中英混排查询的信号切分（桥接自 argo_rank.primitives）。"""
from __future__ import annotations

import _argo_rank_bridge  # noqa: F401
from argo_rank.primitives.cjk_tokens import (
    CJK_RE,
    MIN_CJK,
    SIGNAL_RE,
    cjk_ngrams,
    cjk_term_grams,
    signal_tokens,
)

__all__ = ["CJK_RE", "SIGNAL_RE", "MIN_CJK", "cjk_ngrams", "cjk_term_grams", "signal_tokens"]
