#!/usr/bin/env python3
"""source_selection.py — 通用层候选源的统一排序。"""
from __future__ import annotations
from typing import Callable
from except_sets import IO_BENIGN, SHAPE_BENIGN  # 收窄词汇表（2026-11-13 裸吞收口）
GENERAL_PRIORS: dict[str, float] = {"yuanbao": 1.00, "tavily_free": 0.98, "parallel_free": 0.96, "firecrawl": 0.90, "contextdev": 0.88, "anysearch": 0.86, "deepseek_search": 0.84, "uapi": 0.72, "local_bing": 0.62, "local_baidu": 0.10, "wikipedia": 0.10, "octen": 0.92}
DEFAULT_PRIOR = 0.50
PAID_GENERAL_CANDIDATES = frozenset({"deepseek_search"})
GENERAL_COVERAGE: dict[str, float] = {
    "yuanbao": 5.0,        # 5 条，但全是中文长摘要（见 GENERAL_BYTES 与语言门）
    "tavily_free": 2.0,    # 2 条：匿名通道交付薄，不能当领队
    "parallel_free": 5.0,
    "contextdev": 5.0,     # 配 Key 时每结果最多 600 字符 highlights；免 Key 10 条
    "anysearch": 5.0,
    "deepseek_search": 5.0,
    "local_bing": 2.0,     # 单点实测 0 条，历史口径也不高；给保守值
}
COVERAGE_FLOOR = 3.0
GENERAL_BYTES: dict[str, int] = {"yuanbao": 12508, "tavily_free": 3993, "parallel_free": 6790, "contextdev": 3600, "anysearch": 5859, "deepseek_search": 7064}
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
def _shrunk_weight(prior: float, score: float, samples: int, *, p75_ms: float | None = None) -> float:
    # 乙：通用池用慢源封顶版折扣；自定义 score_fn（离线测）不传 p75，行为不变。
    from engine_state_view import slow_capped_utility
    return slow_capped_utility(prior, score, samples, p75_ms=p75_ms, prior_strength=_PRIOR_STRENGTH)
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
    from engine_state_view import filter_usable_candidates
    return filter_usable_candidates(candidates, enabled=set(candidates), mode=mode)
def _paid_search_enabled() -> bool:
    try:
        from engine_env import get_env
        raw = str(get_env("ARGO_PAID_SEARCH", "auto") or "auto")
    except Exception:
        import os
        raw = os.environ.get("ARGO_PAID_SEARCH", "auto")
    return raw.strip().lower() not in ("off", "0", "false", "no")
def _paid_candidate_allowed(engine: str, mode: str) -> bool:
    from engine_state_view import check_paid_gate
    ok, _ = check_paid_gate(engine, mode=mode, paid_candidates=PAID_GENERAL_CANDIDATES, paid_enabled=_paid_search_enabled())
    return ok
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
    """按「统一状态视图 × Beta 后验延迟效用 × (语言/意图分化)」排序通用候选源。"""
    from engine_state_view import latency_p75
    pool = [e for e in _usable(candidates, mode=mode) if candidate_allowed(e, enabled, mode)]
    if not pool: return []
    purpose = "research" if _is_research(mode, depth, context) else "daily"
    custom_scorer = score_fn is not None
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
        p75 = None if custom_scorer else latency_p75(engine)
        weight = _shrunk_weight(prior, adaptive_score, samples, p75_ms=p75); ranked.append((_tier(engine, lang), -weight, idx, engine))
    ranked.sort(); return [engine for _t, _w, _i, engine in ranked]
