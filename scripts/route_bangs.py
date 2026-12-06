#!/usr/bin/env python3
"""route_bangs.py — DuckDuckGo Bangs 路由解析（!gh react → github 搜 react）。"""
from __future__ import annotations
_BANGS_MAP: dict[str, str] = {"!g": "local_bing", "!gh": "github", "!so": "stackoverflow", "!w": "wikipedia", "!gmaps": "local_openstreetmap"}
def resolve_bangs(query: str) -> tuple[str, str] | None:
    """解析首 token Bang：!gh react → ("github", "react")。"""
    if not query.startswith("!"): return None
    bang, sep, remainder = query.partition(" "); target = _BANGS_MAP.get(bang.lower())
    if not target: return None
    return target, (remainder.strip() if sep else "")
