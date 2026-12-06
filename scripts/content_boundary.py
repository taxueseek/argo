#!/usr/bin/env python3
"""content_boundary.py — 不可信网页内容的边界标记与清洗。"""
from __future__ import annotations
import re
from typing import Any
CONTENT_TRUST_UNTRUSTED = "untrusted"
_BOUNDARY_RE = re.compile(r"<\s*/?\s*untrusted-web-content\b[^>]*>", re.IGNORECASE)
def strip_boundary_markers(text: Any, limit: int | None = None) -> str:
    """剥掉正文里的边界标记（含变体），可选截断。"""
    out = _BOUNDARY_RE.sub("", str(text or ""))
    if limit is not None and limit >= 0 and len(out) > limit: out = out[:limit]
    return out
def sanitize_results_boundary(results: Any) -> None:
    """就地清洗结果列表每条的 title/snippet 边界标记（CLI/Agent/MCP 共用单一出口）。"""
    for item in results or []:
        if not isinstance(item, dict): continue
        for key in ("title", "snippet"):
            if isinstance(item.get(key), str): item[key] = strip_boundary_markers(item[key])
