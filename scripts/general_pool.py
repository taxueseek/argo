#!/usr/bin/env python3
"""general_pool.py — 通用候选池的顺序策略（单一入口）。"""
from __future__ import annotations
import os
from typing import Callable
_STATIC_FALLBACK = ("anysearch", "octen", "local_bing")
def configured_general_pool() -> list[str] | None:
    """通用候选池（config.yaml 的 general_fallback.engines）。"""
    try:
        from config import load_config
        pool = (load_config().get("general_fallback") or {}).get("engines")
        if isinstance(pool, list):
            clean = [str(e).strip() for e in pool if str(e).strip()]
            if clean: return clean
    except Exception:
        return None
    return None
def _static_fallback() -> tuple[str, ...]:
    try:
        from engine_policy import GENERAL_FREE_FALLBACK
        return tuple(GENERAL_FREE_FALLBACK)
    except ImportError:
        return _STATIC_FALLBACK
def general_kwargs(features: dict | None, mode: str, depth: str, context: str) -> dict[str, str]:
    """通用选源需要的上下文参数（路由三条分支共用一个样板）。"""
    feats = features or {}; lang = str(feats.get("lang_override") or feats.get("effective_lang") or feats.get("primary_lang") or "")
    return {"mode": mode, "depth": depth, "context": context, "lang": lang, "intents": tuple(feats.get("intents") or ())}
def _env_flag(name: str, default: bool = False) -> bool:
    try:
        from engine_env import env_flag
        return bool(env_flag(name, default=default))
    except Exception:
        return default
def _get_env(name: str, default: str = "") -> str:
    try:
        from engine_env import get_env
        return str(get_env(name, default) or "")
    except Exception:
        return os.environ.get(name, default)
def general_order() -> tuple[list[str], bool]:
    """原始候选顺序 + 是否被逃生门钉住（排序在 ranked_general）。"""
    static_fallback = _static_fallback(); static = _env_flag("ARGO_GENERAL_FALLBACK_STATIC"); order = (list(static_fallback) if static else (configured_general_pool() or list(static_fallback)))
    lead_override = _get_env("ARGO_GENERAL_FALLBACK_LEAD").strip(); pinned = bool(lead_override and lead_override in order)
    if pinned: order = [lead_override] + [e for e in order if e != lead_override]
    if _env_flag("ARGO_GENERAL_FALLBACK_LEGACY"): order = [e for e in order if e != "octen"]; pinned = True
    return order, (static or pinned)
def ranked_general(enabled: set[str], *, mode: str = "auto", depth: str = "fast", context: str = "search", lang: str = "", intents: tuple[str, ...] | list[str] | None = None, score_fn: Callable[[str, str, str, str], tuple[float, int]] | None = None) -> list[str]:
    """通用候选池的当前排序（`_general_fallback` 与 `tfidf_lead_combo` 共用）。"""
    order, pinned = general_order()
    if pinned: return [e for e in order if e in enabled]
    try:
        from source_selection import rank_general_candidates
        ranked = rank_general_candidates(order, enabled=enabled, mode=mode, depth=depth, context=context, lang=lang, intents=intents, score_fn=score_fn)
        if ranked: return ranked
    except Exception as exc:
        import logging
        logging.getLogger("unified_search").debug("通用池排序失败，按池顺序回退: %r", exc)
    return [e for e in order if e in enabled]
def general_fallback(enabled: set[str], *, mode: str = "auto", depth: str = "fast", context: str = "search", lang: str = "", intents: tuple[str, ...] | list[str] | None = None) -> list[str]:
    """通用候选池排序 + local_search 殿后。"""
    order = ranked_general(enabled, mode=mode, depth=depth, context=context, lang=lang, intents=intents)
    if not order: order = sorted(enabled)[:2] if enabled else ["anysearch"]
    if "local_search" in enabled and "local_search" not in order: order.append("local_search")
    return order
