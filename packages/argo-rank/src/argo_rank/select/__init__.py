# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Multi-source selection algebra and top-k marginal contribution attribution."""
from __future__ import annotations

from .algebra import (
    SelectionResult,
    SourceView,
    family_similarity,
    posterior_utility,
    select_order,
    ucb_utility,
)
from .contribution import (
    QUALITY_FACTOR_MAX,
    QUALITY_FACTOR_MIN,
    marginal_contribution,
    quality_factor,
)

__all__ = [
    "SourceView",
    "SelectionResult",
    "posterior_utility",
    "ucb_utility",
    "family_similarity",
    "select_order",
    "QUALITY_FACTOR_MIN",
    "QUALITY_FACTOR_MAX",
    "quality_factor",
    "marginal_contribution",
]
