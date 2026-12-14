#!/usr/bin/env python3
"""paid_policy.py — 付费搜索的自动对冲位（2026-10-21，方案一）。"""
from __future__ import annotations
import os
__all__ = ["PAID_DOMAIN_HEDGES", "hedge_for", "insert_hedge"]
PAID_DOMAIN_HEDGES: dict[str, str] = {"english_tech": "deepseek_search", "intl_news_flash": "deepseek_search", "global_event": "deepseek_search"}
_DEFER_DOMAINS = frozenset({"english_tech", "general_search"})
_FREE_FALLBACK = "tinyfish"
def _flag(name: str, default: bool = False) -> bool:
    try:
        from engine_env import env_flag
        return bool(env_flag(name, default=default))
    except Exception:
        raw = os.environ.get(name)
        if raw is None: return default
        return raw.strip().lower() not in ("", "0", "false", "no", "off")
def _budget_tight(engine: str = "deepseek_search", threshold: float = 0.25) -> bool:
    """付费源剩余预算比例低于阈值时返回 True（读失败按不紧张处理）。"""
    try:
        from quota import get_quota_manager
        return float(get_quota_manager().get_remaining_ratio(engine)) < float(threshold)
    except Exception:
        return False


def _hedge_position(domain: str) -> int:
    """付费对冲位：显式 1 立即降位；显式 0 禁止自动降位；未设置时预算紧张自动降位。"""
    if str(domain or "") not in _DEFER_DOMAINS:
        return 1
    try:
        from engine_env import get_env
        raw = str(get_env("ARGO_PAID_HEDGE_DEFER") or "").strip().lower()
    except Exception:
        raw = str(os.environ.get("ARGO_PAID_HEDGE_DEFER") or "").strip().lower()
    if raw:
        return 2 if raw in ("1", "true", "yes", "on") else 1
    if _flag("ARGO_PAID_HEDGE_DEFER"):
        return 2
    return 2 if _budget_tight("deepseek_search") else 1
def _enabled() -> bool:
    try:
        from engine_env import get_env
        raw = get_env("ARGO_PAID_SEARCH", "auto")
    except Exception:
        raw = os.environ.get("ARGO_PAID_SEARCH", "auto")
    return raw.strip().lower() not in ("off", "0", "false", "no")
def _key_ready(engine: str) -> bool:
    try:
        from engine_env import missing_env_for
        return not missing_env_for(engine)
    except Exception:
        return False
def _budget_ok(engine: str) -> bool:
    try:
        from quota import get_quota_manager
        return not get_quota_manager().is_hard_down(engine)
    except Exception:
        return False
def _healthy_and_enabled(engine: str, enabled: set[str] | None) -> bool:
    if enabled is not None and engine not in enabled: return False
    try:
        from route_combo import _breaker_blocked
        if _breaker_blocked(engine): return False
    except Exception:
        pass
    return True
def _env_allowed(engine: str) -> bool:
    try:
        from engine_env import is_engine_allowed_by_env
        return bool(is_engine_allowed_by_env(engine))
    except Exception:
        return True
def _admission_ok(engine: str) -> bool:
    try:
        from engine_admission import is_blocked
        return not is_blocked(engine)
    except Exception:
        return True
def _paid_hedge_ready(engine: str) -> bool:
    if not _env_allowed(engine) or not _admission_ok(engine): return False
    try:
        from route_combo import _breaker_blocked
        if _breaker_blocked(engine): return False
    except Exception:
        pass
    return _key_ready(engine) and _budget_ok(engine)
def hedge_for(domain: str, mode: str = "auto", enabled: set[str] | None = None, lang: str = "") -> list[str]:
    """返回该域应插入的付费/回落引擎（0 或 1 个）。永不抛异常。"""
    if not _enabled() or mode in ("fast", "budget"): return []
    domain = str(domain or ""); engine = PAID_DOMAIN_HEDGES.get(domain)
    if not engine and domain == "general_search" and str(lang or "") == "en": engine = "deepseek_search"
    if not engine: return []
    try:
        if _paid_hedge_ready(engine): return [engine]
        if (_healthy_and_enabled(_FREE_FALLBACK, enabled) and _key_ready(_FREE_FALLBACK) and _budget_ok(_FREE_FALLBACK)): return [_FREE_FALLBACK]
    except Exception:
        return []
    return []
def insert_hedge(combo: list[str], domain: str, mode: str = "auto", enabled: set[str] | None = None, lang: str = "") -> list[str]:
    """把付费/回落引擎插到该域声明的位置（原地改并返回）。"""
    position = _hedge_position(domain)
    for engine in reversed(hedge_for(domain, mode, enabled=enabled, lang=lang)):
        if engine not in combo: combo.insert(min(max(0, position), len(combo)), engine)
    return combo
