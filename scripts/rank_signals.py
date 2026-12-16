#!/usr/bin/env python3
"""rank_signals.py — 相关性/完整性算子与 SEO 对抗信号（纯算子桥接自 argo_rank.rank.signals）。"""
from __future__ import annotations

import os
from typing import Any

import _argo_rank_bridge  # noqa: F401
from argo_rank.primitives.text_fingerprint import normalize_title_suffix
from argo_rank.rank.signals import (
    CJK_STOPCHARS,
    COMPLETENESS_IDEAL_TITLE_CHARS,
    DEFAULT_BM25_B as _DEFAULT_BM25_B,
    DEFAULT_BM25_K1 as _DEFAULT_BM25_K1,
    DEFAULT_BM25F_SNIPPET_WEIGHT as _BM25F_SNIPPET_WEIGHT,
    DEFAULT_BM25F_TITLE_WEIGHT as _BM25F_TITLE_WEIGHT,
    STUFFING_DENSITY_FLOOR,
    STUFFING_DENSITY_THRESHOLD,
    STUFFING_MIN_UNITS,
    _DOMAIN_PENALTY_CACHE,
    _DOMAIN_PENALTY_CACHE_MAX,
    _coverage,
    _is_low_specificity_unit,
    _looks_like_keyword_stream,
    _units_frozen,
    apply_bm25_relevance as _ir_apply_bm25_relevance,
    bm25_relevance_scores as _ir_bm25_relevance_scores,
    cross_domain_homogeneity_penalty as _ir_cross_domain_homogeneity_penalty,
    domain_concentration_penalty,
    host_of,
    keyword_density,
    relevance_and_penalty as _relevance_and_penalty,
    relevance_units,
    score_completeness,
    score_relevance,
    stuffing_density_penalty as _ir_stuffing_density_penalty,
    title_quality_term,
    title_stuffing_penalty,
    upstream_score_boost,
)

try:
    from engine_env import get_env
except ImportError:  # pragma: no cover - 独立导入时的兜底
    def get_env(name):
        if isinstance(name, str):
            return os.environ.get(name)
        for n in name:
            v = os.environ.get(n)
            if v:
                return v
        return None


def _env_flag(name: str, default: bool = True) -> bool:
    try:
        from engine_env import env_flag
        return env_flag(name, default=default)
    except ImportError:
        v = os.environ.get(name)
        if v is None or not v.strip():
            return default
        return v.strip().lower() not in ("0", "off", "no", "false", "disable", "disabled")


_BM25_K1 = _DEFAULT_BM25_K1
_BM25_B = _DEFAULT_BM25_B
_BM25_DEFAULT_DOMAINS = frozenset({"academic", "medical"})
# 旧别名保留兼容；配置里的实际域名为后半段的 *_deep / *_search / *_data 等。
_BM25_LONG_QUERY_DOMAINS = frozenset({
    "general", "tech", "docs", "code", "english_tech", "programming", "finance", "legal",
    "tech_deep", "chinese_tech_deep", "cn_tech_community", "code_search", "local_code",
    "stackoverflow_search", "web_docs", "rfc_search",
    "finance_data", "stock_query", "us_stock", "fund_query", "sec_filings",
    "futures_market", "us_legal", "law_text", "wenshu_query",
})
_BM25_LONG_QUERY_MIN_UNITS = 4


def stuffing_density_penalty(title: str, snippet: str, units: set[str]) -> float:
    """按整体关键词密度给堆砌折扣（≤1，只降不升），复用模块级 relevance_units。"""
    return _ir_stuffing_density_penalty(title, snippet, units, unit_fn=relevance_units)


def relevance_bm25_enabled(domain: str | None = None, *, query_units: set[str] | None = None) -> bool:
    """按域默认 + 环境变量覆盖：显式 =1/=0 优先；未设时 academic/medical 常开，技术/金融/法律长查询（>=4 单元）自启。"""
    try:
        raw = get_env("ARGO_RELEVANCE_BM25")
    except Exception:
        raw = os.environ.get("ARGO_RELEVANCE_BM25")
    if raw is not None and str(raw).strip() != "":
        return str(raw).strip().lower() not in ("0", "off", "no", "false", "disable", "disabled")
    dom = (domain or "general").strip().lower()
    if dom in _BM25_DEFAULT_DOMAINS:
        return True
    return dom in _BM25_LONG_QUERY_DOMAINS and query_units is not None and len(query_units) >= _BM25_LONG_QUERY_MIN_UNITS


def bm25_relevance_scores(
    query: str,
    docs: list[tuple[str, str]],
    *,
    query_units: set[str] | None = None,
) -> list[float]:
    """对一批文档算零拷贝字段加权 BM25F 相关度，归一化到 [0,1]。"""
    return _ir_bm25_relevance_scores(
        query,
        docs,
        query_units=query_units,
        k1=_BM25_K1,
        b=_BM25_B,
        title_weight=_BM25F_TITLE_WEIGHT,
        snippet_weight=_BM25F_SNIPPET_WEIGHT,
    )


def apply_bm25_relevance(
    query: str,
    docs: list[tuple[str, str]],
    *,
    query_units: set[str] | None = None,
    weight: float = 0.6,
) -> list[float]:
    """把 BM25F 分与覆盖率分混合；BM25 侧同受堆砌惩罚与 Anchor Gate 约束。"""
    return _ir_apply_bm25_relevance(
        query,
        docs,
        query_units=query_units,
        weight=weight,
        k1=_BM25_K1,
        b=_BM25_B,
    )


def ranking_relevance_scores(
    query: str,
    docs: list[tuple[str, str]],
    *,
    query_units: set[str] | None = None,
    domain: str = "general",
) -> list[float] | None:
    """精排相关性维度单一取值入口：BM25 关返回 None（回退覆盖率），再走 LoopCD 精修。"""
    q_units = query_units if query_units is not None else set(_units_frozen((query or "").lower()))
    base = apply_bm25_relevance(query, docs, query_units=q_units) if relevance_bm25_enabled(domain, query_units=q_units) else None
    from loop_rerank import maybe_refine_scores
    return maybe_refine_scores(query, docs, base, q_units, relevance_units, lambda qu, t, s: score_relevance(qu, t, s))


def domain_penalty_enabled() -> bool:
    """域级聚合惩罚开关：ARGO_DOMAIN_CONCENTRATION=0 关闭。"""
    return _env_flag("ARGO_DOMAIN_CONCENTRATION")


def cross_domain_homogeneity_enabled() -> bool:
    """跨域同质惩罚开关：ARGO_CROSS_DOMAIN_HOMOGENEITY=0 关闭。"""
    return _env_flag("ARGO_CROSS_DOMAIN_HOMOGENEITY")


def _result_content_sig(r: dict[str, Any]) -> str:
    parts = [str(r.get("title") or ""), str(r.get("snippet") or "")]
    return " ".join(p for p in parts if p).strip()


def cross_domain_homogeneity_penalty(
    results: list[dict[str, Any]],
    similarity_threshold: float = 0.82,
    min_cluster: int = 3,
) -> dict[str, float]:
    """同质内容簇降权系数（按 url 索引，乘子 ∈ [0.45, 1.0]，与 cache_similarity 8 路标定对齐）。"""
    return _ir_cross_domain_homogeneity_penalty(
        results,
        similarity_threshold=similarity_threshold,
        min_cluster=min_cluster,
        perms=8,
    )


def combined_source_penalties(results: list[dict[str, Any]]) -> tuple[dict[str, float], dict[str, float]]:
    """两个来源侧惩罚的合取：返回 (按 host 的域级系数, 按 url 的跨域同质系数)。"""
    domain_pen: dict[str, float] = domain_concentration_penalty(results) if domain_penalty_enabled() else {}
    cross_pen: dict[str, float] = cross_domain_homogeneity_penalty(results) if cross_domain_homogeneity_enabled() else {}
    return domain_pen, cross_pen


_SCORE_FLOORS_CACHE: dict[str, dict[str, dict[str, float]]] | None = None


def domain_score_floors() -> dict[str, dict[str, dict[str, float]]]:
    """域级源保底分（config.yaml 各域的 score_floors），进程内缓存。"""
    global _SCORE_FLOORS_CACHE
    if _SCORE_FLOORS_CACHE is None:
        try:
            from config import load_config
            floors: dict[str, dict[str, dict[str, float]]] = {}
            for d in (load_config().get("domains") or []):
                if isinstance(d, dict) and d.get("score_floors"):
                    floors[d["name"]] = {
                        str(src): dict(fl)
                        for src, fl in d["score_floors"].items()
                        if isinstance(fl, dict)
                    }
            _SCORE_FLOORS_CACHE = floors
        except Exception:
            _SCORE_FLOORS_CACHE = {}
    return _SCORE_FLOORS_CACHE


def authority_level(authority_score: Any, upstream_authority: Any = None) -> int:
    """0-4 离散权威等级；上游原生 0-4 优先，-1/不可解析回退自有映射。"""
    if upstream_authority not in (None, ""):
        try:
            v = int(float(str(upstream_authority).strip()))
            if 0 <= v <= 4:
                return v
        except (TypeError, ValueError):
            pass
    try:
        s = float(authority_score)
    except (TypeError, ValueError):
        return 0
    if s >= 0.85:
        return 4
    if s >= 0.7:
        return 3
    if s >= 0.5:
        return 2
    if s >= 0.3:
        return 1
    return 0


_RF_FUZZ: Any = None
_RF_TRIED = False


def _rf_token_set_ratio(a: str, b: str) -> float:
    global _RF_FUZZ, _RF_TRIED
    if not _RF_TRIED:
        _RF_TRIED = True
        try:
            from rapidfuzz import fuzz as _fuzz
            _RF_FUZZ = _fuzz.token_set_ratio
        except Exception:
            _RF_FUZZ = None
    if _RF_FUZZ is None:
        return -1.0
    try:
        return float(_RF_FUZZ(a, b)) / 100.0
    except Exception:
        return -1.0


def fuzzy_dedupe_config(band_lo: float = 0.55, threshold: float = 0.88) -> tuple[bool, float, float]:
    """一次解析模糊去重配置，供整个候选池复用，避免内层循环反复读环境文件。"""
    if not _env_flag("ARGO_DEDUP_FUZZY"):
        return False, band_lo, threshold
    try:
        band = float(get_env("ARGO_DEDUP_FUZZY_BAND") or band_lo)
        thr = float(get_env("ARGO_DEDUP_FUZZY_THR") or threshold)
    except (TypeError, ValueError):
        band, thr = band_lo, threshold
    return True, band, thr


def fuzzy_near_dup(
    sig_a: str,
    sig_b: str,
    minhash_sim: float,
    band_lo: float = 0.55,
    threshold: float = 0.88,
    *,
    config: tuple[bool, float, float] | None = None,
) -> bool:
    """近似命中带内的模糊近重复判定（minhash 未过阈值时的第二判据）。"""
    if not sig_a or not sig_b:
        return False
    enabled, band, thr = config if config is not None else fuzzy_dedupe_config(band_lo, threshold)
    if not enabled or not (band <= minhash_sim < thr):
        return False
    return _rf_token_set_ratio(sig_a, sig_b) >= thr
