#!/usr/bin/env python3
"""source_selection.py — 通用层候选源的统一排序。"""
from __future__ import annotations
from typing import Callable
from except_sets import IO_BENIGN, SHAPE_BENIGN  # 收窄词汇表（2026-11-13 裸吞收口）
GENERAL_PRIORS: dict[str, float] = {"yuanbao": 1.00, "tavily_free": 0.98, "parallel_free": 0.96, "firecrawl": 0.90, "anysearch": 0.86, "deepseek_search": 0.84, "uapi": 0.72, "local_bing": 0.62, "local_baidu": 0.10, "wikipedia": 0.10, "octen": 0.92}
DEFAULT_PRIOR = 0.50
PAID_GENERAL_CANDIDATES = frozenset({"deepseek_search"})
GENERAL_COVERAGE: dict[str, float] = {
    "yuanbao": 5.0,        # 5 条，但全是中文长摘要（见 GENERAL_BYTES 与语言门）
    "tavily_free": 2.0,    # 2 条：匿名通道交付薄，不能当领队
    "parallel_free": 5.0,
    "anysearch": 5.0,
    "deepseek_search": 5.0,
    "local_bing": 2.0,     # 单点实测 0 条，历史口径也不高；给保守值
}
COVERAGE_FLOOR = 3.0
GENERAL_BYTES: dict[str, int] = {"yuanbao": 12508, "tavily_free": 3993, "parallel_free": 6790, "anysearch": 5859, "deepseek_search": 7064}
_LANG_PAIR = {"zh": ("chinese", "english"), "en": ("english", "chinese")}
_COVERAGE_CACHE: dict[str, tuple[str, ...]] | None = None
def _coverage_of(engine: str) -> tuple[str, ...]:
    global _COVERAGE_CACHE
    if _COVERAGE_CACHE is None:
        try:
            from config import load_config
            engines = load_config().get("engines") or {}
            _COVERAGE_CACHE = {str(name): tuple((meta or {}).get("coverage") or ()) for name, meta in engines.items() if isinstance(meta, dict)}
        except Exception:
            _COVERAGE_CACHE = {}
    return _COVERAGE_CACHE.get(engine, ())
def _lang_misfit(engine: str, lang: str) -> bool:
    cov = {str(c).lower() for c in _coverage_of(engine)}; pair = _LANG_PAIR.get(lang)
    if pair: own, other = pair; return other in cov and own not in cov
    if lang and lang not in ("zh", "mixed", "other"): return "chinese" in cov and "english" not in cov and "multilingual" not in cov
    return False
_TIERED_LANGS = frozenset({"zh", "en", "mixed", "other", ""})
def _tier(engine: str, lang: str) -> int:
    if lang not in _TIERED_LANGS: return 1 if _lang_misfit(engine, lang) else 0
    if GENERAL_COVERAGE.get(engine, COVERAGE_FLOOR) < COVERAGE_FLOOR: return 2
    return 1 if _lang_misfit(engine, lang) else 0
_NON_LATIN_LANG_BOOST: dict[str, float] = {"anysearch": 0.35, "local_bing": 0.40}
_LATIN_OR_CN_LANGS = frozenset({"zh", "en", "mixed", "other", ""})
_INTENT_PRIOR_BOOST: dict[str, dict[str, float]] = {"news": {"anysearch": 0.08, "local_bing": 0.04}, "compare": {"parallel_free": 0.06, "tavily_free": 0.04, "uapi": 0.04}, "definition": {"parallel_free": 0.06, "tavily_free": 0.04, "uapi": 0.04}, "fact": {"parallel_free": 0.06, "tavily_free": 0.04}, "social": {"anysearch": 0.05}}
_PRIOR_STRENGTH = 3.0
def _shrunk_weight(prior: float, score: float, samples: int) -> float: n = max(0, int(samples or 0)); s = min(1.0, max(0.0, float(score))); return (float(prior) * _PRIOR_STRENGTH + s * n) / (_PRIOR_STRENGTH + n)
def _prior_for(engine: str, lang: str, intents: list[str] | tuple[str, ...] | None = None) -> float:
    prior = GENERAL_PRIORS.get(engine, DEFAULT_PRIOR)
    if lang not in _LATIN_OR_CN_LANGS: prior += _NON_LATIN_LANG_BOOST.get(engine, 0.0)
    if intents: bonus = max((_INTENT_PRIOR_BOOST.get(it, {}).get(engine, 0.0) for it in intents), default=0.0); prior += bonus
    return prior
def _is_research(mode: str, depth: str, context: str) -> bool:
    try:
        from engine_policy import is_research_context
        return is_research_context(mode=mode, depth=depth, context=context)
    except Exception:
        return mode == "deep" or depth == "deep" or context == "research"
def _usable(candidates: list[str], *, mode: str) -> list[str]:
    out = list(candidates)
    try:
        from quota import get_quota_manager
        qm = get_quota_manager()
        try:
            exhausted = qm.remote_exhausted_marks(); out = [e for e in out if e not in exhausted]
        except IO_BENIGN + SHAPE_BENIGN:
            pass
        if mode in ("fast", "budget"): out = [e for e in out if qm.is_available(e, mode=mode)]
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"quota 可用性过滤跳过（fail-open）: {type(e).__name__}")
    return out
def _paid_search_enabled() -> bool:
    try:
        from engine_env import get_env
        raw = str(get_env("ARGO_PAID_SEARCH", "auto") or "auto")
    except Exception:
        import os
        raw = os.environ.get("ARGO_PAID_SEARCH", "auto")
    return raw.strip().lower() not in ("off", "0", "false", "no")
def _paid_candidate_allowed(engine: str, mode: str) -> bool:
    if engine not in PAID_GENERAL_CANDIDATES or mode in ("fast", "budget"): return False
    if not _paid_search_enabled(): return False
    try:
        from engine_env import missing_env_for
        if missing_env_for(engine): return False
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"引擎 key 检查异常按禁止处理: {type(e).__name__}")
        return False
    try:
        from engine_env import is_engine_allowed_by_env
        if not is_engine_allowed_by_env(engine): return False
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"引擎 env 准入检查异常按禁止处理: {type(e).__name__}")
        return False
    try:
        from engine_admission import is_blocked
        if is_blocked(engine): return False
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"引擎准入 is_blocked 检查异常按禁止处理: {type(e).__name__}")
        return False
    try:
        from quota import get_quota_manager
        return not get_quota_manager().is_hard_down(engine)
    except Exception:
        return False
def candidate_allowed(engine: str, enabled: set[str], mode: str) -> bool:
    """通用候选是否允许参与：enabled 成员，或预算内的白名单付费源。"""
    if engine in enabled: return True
    if not _paid_candidate_allowed(engine, mode): return False
    try:
        from source_lifecycle import is_quarantined
        return not is_quarantined(engine)
    except Exception:
        return True
def rank_general_candidates(candidates: list[str], *, enabled: set[str], mode: str = "auto", depth: str = "fast", context: str = "search", lang: str = "", intents: list[str] | tuple[str, ...] | None = None, score_fn: Callable[[str, str, str, str], tuple[float, int]] | None = None) -> list[str]:
    """按「先验收缩 × 用途 × (语言/意图分化)」排序通用候选源。"""
    pool = _usable(candidates, mode=mode); pool = [e for e in pool if candidate_allowed(e, enabled, mode)]
    if not pool: return []
    purpose = "research" if _is_research(mode, depth, context) else "daily"
    if score_fn is None:
        def score_fn(engine: str, domain: str, q_lang: str, use: str) -> tuple[float, int]:
            from adaptive import get_learner
            return get_learner().get_score_with_samples(engine, domain, q_lang, use)
    ranked: list[tuple[int, float, int, str]] = []
    for idx, engine in enumerate(pool):
        prior = _prior_for(engine, lang, intents=intents)
        try:
            adaptive_score, samples = score_fn(engine, "general_search", lang, purpose)
        except Exception:
            adaptive_score, samples = 0.5, 0
        weight = _shrunk_weight(prior, adaptive_score, samples); ranked.append((_tier(engine, lang), -weight, idx, engine))
    ranked.sort(); return [engine for _t, _w, _i, engine in ranked]
