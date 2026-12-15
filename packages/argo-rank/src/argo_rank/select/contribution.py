# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Marginal contribution attribution and quality factor scaling for multi-source fusion."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

__all__ = [
    "QUALITY_FACTOR_MIN",
    "QUALITY_FACTOR_MAX",
    "quality_factor",
    "marginal_contribution",
]

QUALITY_FACTOR_MIN = 0.75
QUALITY_FACTOR_MAX = 1.25


def quality_factor(avg_quality: float | None, sum_quality: float | int | None) -> float:
    """Map windowed average relevance in [0, 1] to a +/-25% multiplier in [0.75, 1.25]."""
    if not sum_quality:
        return 1.0
    avg = float(avg_quality or 0.0)
    return max(QUALITY_FACTOR_MIN, min(QUALITY_FACTOR_MAX, 0.75 + 0.5 * avg))


def marginal_contribution(
    merged: Sequence[Mapping[str, Any]] | None,
    k: int,
    participants: Sequence[str],
) -> dict[str, float]:
    """Attribute top-k fused results back to participating sources (splitting consensus evenly)."""
    top = [r for r in (merged or [])[: max(int(k or 0), 1)] if isinstance(r, Mapping)]
    names = [e for e in dict.fromkeys(participants or ()) if e]
    if not top or not names:
        return {}
    share = dict.fromkeys(names, 0.0)
    for r in top:
        cons = [e for e in dict.fromkeys(r.get("consensus_engines") or ()) if e]
        if not cons:
            src = r.get("_engine") or r.get("source") or ""
            cons = [src] if src else []
        for e in cons:
            if e in share:
                share[e] += 1.0 / len(cons)
    scale = 0.5 * len(names) / len(top)
    return {e: round(max(0.01, min(1.0, v * scale)), 4) for e, v in share.items()}
