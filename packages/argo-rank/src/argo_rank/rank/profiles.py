# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Intent-aware MECE ranking profiles for dynamic weights and caliber routing."""
from __future__ import annotations

import re
from typing import Mapping

from ..primitives.similarity import is_freshness_sensitive_query

__all__ = [
    "RankProfile",
    "PROFILE_GENERAL",
    "PROFILE_FRESH_NEWS",
    "PROFILE_TECH_CODE",
    "PROFILE_FACT_DATA",
    "RANK_PROFILES",
    "infer_rank_profile",
]


class RankProfile:
    """Self-evident immutable ranking profile: 5-dim weights, prior weight, and intent caliber weights."""

    __slots__ = ("name", "weights", "prior_weight", "caliber_weights")

    def __init__(
        self,
        name: str,
        weights: Mapping[str, float],
        prior_weight: float,
        caliber_weights: Mapping[str, float],
    ) -> None:
        self.name = name
        self.weights = weights
        self.prior_weight = prior_weight
        self.caliber_weights = caliber_weights

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RankProfile):
            return NotImplemented
        return (
            self.name == other.name
            and self.weights == other.weights
            and self.prior_weight == other.prior_weight
            and self.caliber_weights == other.caliber_weights
        )

    def __repr__(self) -> str:
        return f"RankProfile(name={self.name!r}, prior_weight={self.prior_weight!r})"

    def scaled_weights(self) -> dict[str, float]:
        """Return 5-dim weights scaled by (1 - prior_weight) for five_dim_greedy_rerank."""
        base = 1.0 - self.prior_weight
        return {k: round(float(v) * base, 6) for k, v in self.weights.items()}


PROFILE_GENERAL = RankProfile(
    name="general",
    weights={
        "relevance": 0.30,
        "authority": 0.30,
        "freshness": 0.20,
        "completeness": 0.15,
        "novelty": 0.05,
    },
    prior_weight=0.12,
    caliber_weights={
        "financial_data": 1.05,
        "academic": 1.05,
        "encyclopedia": 1.02,
        "news": 1.00,
        "code": 1.00,
        "reference": 0.98,
        "general": 1.00,
        "media": 0.92,
        "social": 0.88,
    },
)

PROFILE_FRESH_NEWS = RankProfile(
    name="fresh_news",
    weights={
        "relevance": 0.30,
        "authority": 0.20,
        "freshness": 0.35,
        "completeness": 0.10,
        "novelty": 0.05,
    },
    prior_weight=0.12,
    caliber_weights={
        "news": 1.25,
        "financial_data": 1.15,
        "general": 1.00,
        "social": 0.95,
        "code": 0.85,
        "academic": 0.80,
        "encyclopedia": 0.72,
        "reference": 0.72,
        "media": 0.85,
    },
)

PROFILE_TECH_CODE = RankProfile(
    name="tech_code",
    weights={
        "relevance": 0.40,
        "authority": 0.20,
        "freshness": 0.20,
        "completeness": 0.15,
        "novelty": 0.05,
    },
    prior_weight=0.12,
    caliber_weights={
        "code": 1.25,
        "academic": 1.10,
        "reference": 1.08,
        "general": 1.00,
        "encyclopedia": 0.88,
        "social": 0.85,
        "news": 0.82,
        "financial_data": 0.70,
        "media": 0.70,
    },
)

PROFILE_FACT_DATA = RankProfile(
    name="fact_data",
    weights={
        "relevance": 0.28,
        "authority": 0.37,
        "freshness": 0.15,
        "completeness": 0.15,
        "novelty": 0.05,
    },
    prior_weight=0.12,
    caliber_weights={
        "financial_data": 1.25,
        "academic": 1.22,
        "encyclopedia": 1.15,
        "reference": 1.10,
        "general": 0.95,
        "news": 0.92,
        "code": 0.85,
        "media": 0.80,
        "social": 0.72,
    },
)

RANK_PROFILES: dict[str, RankProfile] = {
    PROFILE_GENERAL.name: PROFILE_GENERAL,
    PROFILE_FRESH_NEWS.name: PROFILE_FRESH_NEWS,
    PROFILE_TECH_CODE.name: PROFILE_TECH_CODE,
    PROFILE_FACT_DATA.name: PROFILE_FACT_DATA,
}

_FRESH_DOMAINS = frozenset({
    "news", "realtime", "trending", "hot", "breaking", "current_events",
    "sports", "sports_search", "hotspot", "hot_trending",
    "intl_news_flash", "financial_news", "cn_ai_news", "news_current",
    # 配置中的实际新闻/实时域（旧别名保留兼容）
    "news_realtime", "world_news", "global_event", "jin10_flash",
    "ths_hot_search", "cls_telegraph_search", "em_news_search",
    "zhihu_hot_list", "local_news",
})
_TECH_DOMAINS = frozenset({
    "tech_deep", "chinese_tech_deep", "cn_tech_community",
    "code_search", "local_code", "tech", "code",
    "programming", "docs", "english_tech", "academic", "academic_paper",
    "package_search", "security_search", "dataset_search", "skill_search",
    "compare", "plugin",
    # 配置中的实际技术/文档/学术域 + 研究选题键
    "stackoverflow_search", "hackernews_search", "v2ex_search",
    "web_docs", "ml_models", "ai_model", "rfc_search",
    "package_intel", "lifecycle_search", "dsh_plugin_search",
    "scholar_search", "local_academic", "ai", "tool",
})
_FACT_DOMAINS = frozenset({
    "finance", "finance_data", "macro", "macro_data",
    "stock", "stock_query", "medical", "legal",
    "fact_check", "claim_check", "verify",
    "company", "company_info", "org_entity", "industry",
    "regulation", "policy",
    # 配置中的实际金融/法律/公司/核验域 + 研究选题键
    "fund_query", "sec_filings", "hk_filings", "futures_market",
    "us_fundamentals", "us_stock", "fx_query", "crypto_search",
    "trade_stats", "us_legal", "law_text", "wenshu_query",
    "japan_law", "kor_law", "standards", "outbreak_health",
    "company_search", "investment",
})

# High-precision intent cues that prevent generic freshness words (e.g. "最新")
# from hijacking academic surveys, technical comparisons, or official fact verification.
_ACADEMIC_TECH_CUE_RE = re.compile(
    r"(?:研究综述|学术综述|文献综述|论文|实验对比|消融|选型对比|架构与安全|沙箱隔离|"
    r"\b(?:arxiv|survey|ablation|benchmark|vs\.?|claude\s+code|cursor|windsurf)\b)",
    re.IGNORECASE,
)
_FACT_VERIFY_CUE_RE = re.compile(
    r"(?:官方原文|官方出处|真假核验|事实核验|核验|是否属实|辟谣|出口管制规则|"
    r"市场规模|毛利率|竞争格局|产业链|深度行研|财报|年报|"
    r"\b(?:fact[- ]?check|official\s+text|verify\s+primary)\b)",
    re.IGNORECASE,
)


def infer_rank_profile(query: str, domain: str = "general") -> RankProfile:
    """Deterministically map (query, domain) to one of 4 MECE RankProfiles."""
    dom = (domain or "general").strip().lower()
    if dom in _FRESH_DOMAINS:
        return PROFILE_FRESH_NEWS
    if dom in _TECH_DOMAINS:
        return PROFILE_TECH_CODE
    if dom in _FACT_DOMAINS:
        return PROFILE_FACT_DATA
    if _FACT_VERIFY_CUE_RE.search(query or ""):
        return PROFILE_FACT_DATA
    if _ACADEMIC_TECH_CUE_RE.search(query or ""):
        return PROFILE_TECH_CODE
    if is_freshness_sensitive_query(query):
        return PROFILE_FRESH_NEWS
    return PROFILE_GENERAL
