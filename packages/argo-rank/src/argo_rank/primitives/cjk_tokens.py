# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Mixed CJK/Latin signal tokenization with overlapping CJK n-grams."""
from __future__ import annotations

import re

__all__ = ["CJK_RE", "SIGNAL_RE", "MIN_CJK", "cjk_ngrams", "cjk_term_grams", "signal_tokens"]

SIGNAL_RE = re.compile(r"[A-Z]{2,}|[a-zA-Z]{3,}|[\u4e00-\u9fff]+")
CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
MIN_CJK = 2


def cjk_ngrams(run: str, n: int = MIN_CJK) -> list[str]:
    """Expand a CJK run into overlapping n-grams; return as-is when len(run) <= n."""
    if len(run) <= n:
        return [run]
    return [run[i : i + n] for i in range(len(run) - n + 1)]


def cjk_term_grams(text: str, n: int = MIN_CJK) -> list[str]:
    """Extract overlapping n-grams from CJK runs of length >= MIN_CJK."""
    return [
        g
        for run in CJK_RE.findall(text or "")
        if len(run) >= MIN_CJK
        for g in cjk_ngrams(run, n)
    ]


def signal_tokens(text: str, stop: "frozenset[str] | set[str] | None" = None, n: int = MIN_CJK) -> list[str]:
    """Extract lowercase signal tokens filtered by optional stop set."""
    stop = stop or frozenset()
    out: list[str] = []
    for tok in SIGNAL_RE.findall(text or ""):
        if CJK_RE.fullmatch(tok):
            if len(tok) < MIN_CJK:
                continue
            out.extend(g for g in cjk_ngrams(tok, n) if g not in stop)
            continue
        low = tok.lower()
        if (tok.isupper() and len(tok) >= 2) or low not in stop:
            out.append(low)
    return out
