#!/usr/bin/env python3
"""url_canon.py — URL 规范化唯一来源（桥接自 argo_rank.primitives）。"""
from __future__ import annotations

import _argo_rank_bridge  # noqa: F401
from argo_rank.primitives.url_canon import (
    TRACKING_PARAMS,
    canonical_url,
    is_tracking_param,
)

__all__ = ["canonical_url", "TRACKING_PARAMS", "is_tracking_param"]
