#!/usr/bin/env python3
"""route_log.py — 路由决策采样落日志（旁路，失败静默，仅本机）。"""
from __future__ import annotations
import os, random
from typing import Any
def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(str(os.environ.get(name, "")).strip() or default))
    except (TypeError, ValueError):
        return default
_DEFAULT_ROUTE_SAMPLE_RATE = 20
_ROUTE_SAMPLE_RATE = _DEFAULT_ROUTE_SAMPLE_RATE
_route_sample_counter = 0
def _resolve_rate() -> int:
    if _ROUTE_SAMPLE_RATE != _DEFAULT_ROUTE_SAMPLE_RATE: return _ROUTE_SAMPLE_RATE
    return _env_int("ARGO_ROUTE_SAMPLE_RATE", _DEFAULT_ROUTE_SAMPLE_RATE)
def sample_route(done: dict[str, Any], kw: dict[str, Any]) -> None:
    """按采样率把路由决策落一条使用日志记录。"""
    global _route_sample_counter
    if "features" not in kw or not kw.get("features"):
        return  # engine_override 直通等无语义分支不采样
    rate = max(1, int(_resolve_rate())); _route_sample_counter += 1
    if rate > 1:
        should_emit = (random.randrange(rate) == 0 if _route_sample_counter == 1 else (_route_sample_counter % rate == 0))
        if not should_emit: return
    f = kw.get("features") or {}
    try:
        from usage_log import emit
        emit("route", {"domain": kw.get("domain"), "engine": kw.get("engine"), "engines": kw.get("engines"), "confidence": kw.get("confidence"), "mode": kw.get("mode"), "lang_override": f.get("lang_override"), "primary_lang": f.get("primary_lang"), "effective_lang": f.get("effective_lang"), "script": f.get("script"), "has_compare": f.get("has_compare"), "has_technical": f.get("has_technical"), "chinese_ratio": f.get("chinese_ratio"), "intents": f.get("intents")})
    except Exception:
        pass
