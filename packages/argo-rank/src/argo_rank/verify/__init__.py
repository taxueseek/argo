# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Evidence verification: source independence clustering, numeric grounding, and tiering."""
from __future__ import annotations

from .evidence_tier import EvidenceAssessment, EvidenceTier, TIER_WEIGHTS, assess_evidence_tier
from .grounding import (
    check_ungrounded_numbers,
    extract_anchored_context,
    fold_digits,
    normalize_magnitude_unit,
)
from .independence import (
    EXACT_MIN_LENGTH,
    MIN_TEXT_LENGTH,
    SIMILARITY_THRESHOLD,
    WIRE_THRESHOLD,
    cluster_sources,
)

__all__ = [
    "EvidenceAssessment",
    "EvidenceTier",
    "TIER_WEIGHTS",
    "assess_evidence_tier",
    "check_ungrounded_numbers",
    "extract_anchored_context",
    "fold_digits",
    "normalize_magnitude_unit",
    "EXACT_MIN_LENGTH",
    "MIN_TEXT_LENGTH",
    "SIMILARITY_THRESHOLD",
    "WIRE_THRESHOLD",
    "cluster_sources",
]
