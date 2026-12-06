#!/usr/bin/env python3
"""video_route.py — `--video` 的强制路由决策。"""
from __future__ import annotations
from typing import Any
_FALLBACK = ("bilibili", "parallel_free", "anysearch")
def _video_domain() -> dict[str, Any]:
    try:
        from config import get_domains
        for domain in get_domains() or []:
            if isinstance(domain, dict) and domain.get("name") == "video": return domain
    except Exception:
        pass
    return {}
def video_decision(min_duration: int | None = None, max_duration: int | None = None) -> dict[str, Any]:
    """构造 `--video` 的路由决策（形状对齐 route_query 的返回值）。"""
    domain = _video_domain(); combo = [str(e) for e in (domain.get("engines_combo") or _FALLBACK) if e]
    try:
        from config import get_engines
        specs = get_engines() or {}; combo = [e for e in combo if (specs.get(e) or {}).get("enabled", True)]
    except Exception:
        pass
    combo = combo or list(_FALLBACK); primary = domain.get("primary")
    if primary not in combo: primary = combo[0]
    return {"engine": primary, "engines": list(combo), "engines_combo": list(combo), "domain": "video", "parallel": True, "no_early_stop": True, "reason": "用户指定 --video：视频源优先（B站 + anysearch），只保留视频结果", "confidence": 1.0, "engine_request": "--video", "video_only": True, "min_duration": min_duration, "max_duration": max_duration}
