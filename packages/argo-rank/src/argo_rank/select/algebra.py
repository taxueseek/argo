# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Deterministic source selection algebra: posterior utility, UCB, and family-aware MMR."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Sequence

__all__ = [
    "SourceView",
    "SelectionResult",
    "posterior_utility",
    "ucb_utility",
    "family_similarity",
    "select_order",
]


@dataclass(frozen=True)
class SourceView:
    """Pure read-only snapshot of a candidate retrieval source for selection algebra."""

    engine: str
    family: str = ""
    coverage: tuple[str, ...] = ()
    prior: float = 0.5
    score: float = 0.5
    samples: int = 0
    p75_ms: float | None = None
    cost_factor: float = 1.0


@dataclass(frozen=True)
class SelectionResult:
    """Deterministic ordering and utility map produced by family-aware MMR."""

    order: tuple[str, ...] = ()
    utility: dict[str, float] = field(default_factory=dict)


def posterior_utility(
    prior: float,
    score: float,
    samples: int,
    *,
    p75_ms: float | None = None,
    prior_strength: float = 3.0,
    latency_lambda: float = 0.04,
    explore: bool = False,
    rng: random.Random | None = None,
) -> float:
    """Beta-Bernoulli posterior quality multiplied by a bounded latency discount.

    - explore=False (default): deterministic posterior mean.
    - explore=True: Beta(alpha, beta) Thompson Sampling.
    - When p75_ms > 0: applies 1 / (1 + latency_lambda * min(p75_ms, 10000) / 1000).
    """
    n = max(0, int(samples or 0))
    p = max(0.0, float(prior))
    s = min(1.0, max(0.0, float(score)))
    if explore:
        p_unit = min(1.0, p)
        alpha = max(1e-3, p_unit * prior_strength + s * n)
        beta = max(1e-3, (1.0 - p_unit) * prior_strength + (1.0 - s) * n)
        sampler = rng.betavariate if rng is not None else random.betavariate
        quality = sampler(alpha, beta)
    else:
        quality = (p * prior_strength + s * n) / (prior_strength + n)
    if p75_ms is not None and p75_ms > 0 and latency_lambda > 0:
        capped_s = min(float(p75_ms), 10000.0) / 1000.0
        quality = quality / (1.0 + latency_lambda * capped_s)
    return float(quality)


def ucb_utility(
    view: SourceView,
    *,
    ucb: float = 0.0,
    total_samples: int = 0,
    prior_strength: float = 3.0,
    latency_lambda: float = 0.04,
) -> float:
    """Posterior utility with an optional deterministic UCB bonus for low-sample sources."""
    base = posterior_utility(
        view.prior,
        view.score,
        view.samples,
        p75_ms=view.p75_ms,
        prior_strength=prior_strength,
        latency_lambda=latency_lambda,
    )
    if ucb > 0 and view.samples < 3:
        base += ucb * math.sqrt(math.log1p(max(0, int(total_samples))) / (1.0 + max(0, view.samples)))
    return float(base)


def family_similarity(left: SourceView, right: SourceView) -> float:
    """Same family -> 1.0; distinct families -> Jaccard overlap over coverage tags."""
    if left.family and left.family == right.family:
        return 1.0
    a, b = set(left.coverage), set(right.coverage)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def select_order(
    views: Sequence[SourceView],
    *,
    seeds: Sequence[str] = (),
    mmr_lambda: float = 0.15,
    ucb: float = 0.0,
) -> SelectionResult:
    """Family-aware MMR ordering: keep seeds first, then greedily maximize utility - lambda * max_sim."""
    unique: list[SourceView] = []
    by_engine: dict[str, SourceView] = {}
    for view in views:
        if view.engine in by_engine:
            continue
        by_engine[view.engine] = view
        unique.append(view)
    if not unique:
        return SelectionResult(order=())
    lam = max(0.0, min(1.0, float(mmr_lambda)))
    bonus = max(0.0, float(ucb))
    total_samples = sum(max(0, view.samples) for view in unique)
    scores = {
        view.engine: ucb_utility(view, ucb=bonus, total_samples=total_samples)
        for view in unique
    }
    index = {view.engine: pos for pos, view in enumerate(unique)}
    order: list[str] = []
    for seed in seeds:
        if seed in by_engine and seed not in order:
            order.append(seed)
    remaining = [view for view in unique if view.engine not in order]
    while remaining:
        best: SourceView | None = None
        best_key: tuple[float, int] | None = None
        for view in remaining:
            penalty = 0.0
            if order:
                penalty = max(family_similarity(view, by_engine[chosen]) for chosen in order)
            adjusted = scores[view.engine] - lam * penalty
            key = (adjusted, -index[view.engine])
            if best_key is None or key > best_key:
                best, best_key = view, key
        if best is None:
            break
        order.append(best.engine)
        remaining = [view for view in remaining if view.engine != best.engine]
    return SelectionResult(order=tuple(order), utility={name: round(scores[name], 6) for name in order})
