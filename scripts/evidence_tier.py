#!/usr/bin/env python3
"""evidence_tier.py — 证据分层系统（桥接自 argo_rank.verify）。"""
from __future__ import annotations

import _argo_rank_bridge  # noqa: F401
from argo_rank.verify.evidence_tier import (
    TIER_WEIGHTS,
    EvidenceAssessment,
    EvidenceTier,
    _extract_host,
    assess_evidence_tier,
)

__all__ = [
    "EvidenceTier",
    "TIER_WEIGHTS",
    "EvidenceAssessment",
    "assess_evidence_tier",
]
