#!/usr/bin/env python3
"""evidence_grounding.py — 确定性原文摘录锚定、防编造数字门禁与量级单位归一化（桥接自 argo_rank.verify）。"""
from __future__ import annotations

import _argo_rank_bridge  # noqa: F401
from argo_rank.verify.grounding import (
    check_ungrounded_numbers,
    extract_anchored_context,
    fold_digits,
    normalize_magnitude_unit,
)

__all__ = [
    "fold_digits",
    "check_ungrounded_numbers",
    "extract_anchored_context",
    "normalize_magnitude_unit",
]
