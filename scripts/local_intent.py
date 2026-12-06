#!/usr/bin/env python3
"""local_intent.py — 查询是否值得检索本机文件的单点判据。"""
from __future__ import annotations
import re
_LOCAL_SIGNAL_RE = re.compile(
    r"(?i)(?:\b(?:def|class|function|fn|import|export|const|var|struct|enum)\b|"
    r"\.(?:py|js|ts|tsx|jsx|json|yaml|yml|toml|md|rs|go|c|cpp|h|hpp|sh|sql|conf|cfg|ini|log)\b|"
    r"(?:readme|config|package\.json|cargo\.toml|dockerfile|makefile|pyproject\.toml|tsconfig\.json|go\.mod|requirements\.txt|Cargo\.lock|\.gitignore|\.env)|"
    r"\b[A-Za-z0-9_]+(?:Error|Exception|Fault)\b|\b(?:User|Deprecation|Runtime|Future|Syntax|Resource|Import)Warning\b|"
    r"\b_[a-zA-Z0-9_]{2,}\b|"
    r"\b[a-zA-Z_][a-zA-Z0-9_]*\((?!\s*(?:[0-9]+|[a-zA-Z])\s*\))[^\)]*\)|"
    r"(?:本工程|本项目|代码库|本地文件|本地脚本|脚本文件|架构实现|函数|方法|源码|接口定义|"
    r"本机|本地代码|本地笔记|我的文件|我的笔记|我的电脑|我的代码|"
    r"仓库里|仓库中|工程里|项目里|当前目录|工作目录|\.agents/skills|\.obsidian))"
)
_PUBLIC_ONLY_DOMAINS = frozenset({
    "weather_query", "aviation_weather",
    "stock_query", "us_stock", "hk_filings", "sec_filings",
    "fund_query", "us_fundamentals", "futures_market",
    "fx_query", "macro_data", "crypto_search",
    "financial_news", "cls_telegraph_search", "em_news_search",
    "jin10_flash", "zhihu_hot_list", "hot_trending",
    "thsl_hot_search", "ths_hot_search",
    "law_text", "legal", "us_legal", "japan_law", "kor_law",
    "wenshu_query", "patent_search",
    "scholar_search", "medical", "outbreak_health",
    "astro_space", "earth_science", "energy_grid", "transport_rt",
    "trade_stats", "vehicle_data", "soil_agri", "standards",
    "dataset_search", "chem_search", "species_search", "protein_search",
    "rfc_search", "package_intel", "package_search",
})
def has_local_signal(query: str) -> bool:
    """查询是否带有本地工程/文件意图信号。"""
    if not query: return False
    return bool(_LOCAL_SIGNAL_RE.search(query))
def should_skip_local(domain: str | None, query: str) -> bool:
    """是否跳过本机检索。"""
    if not domain or domain not in _PUBLIC_ONLY_DOMAINS: return False
    return not has_local_signal(query)
_STRONG_LOCAL_SIGNAL_RE = re.compile(
    r"(?i)(?:"
    r"(?:^|[\s\"'`(])(?:~/|/Users/|/home/|file://|C:\\\\|\./|\.\./)|"
    r"\.(?:py|js|ts|tsx|jsx|json|yaml|yml|toml|md|rs|go|c|cpp|h|hpp|sh|"
    r"sql|docx|pptx|xlsx|pdf|csv|log|cfg|ini|conf)\b|"
    r"(?:readme|package\.json|cargo\.toml|dockerfile|makefile|"
    r"\.gitignore|\.env|pyproject\.toml|tsconfig\.json|"
    r"go\.mod|requirements\.txt|Cargo\.lock)|"
    r"\b[A-Za-z0-9_]+(?:Error|Exception|Fault)\b|\b(?:User|Deprecation|Runtime|Future|Syntax|Resource|Import)Warning\b|"
    r"\b_[a-zA-Z0-9_]{2,}\b|"
    r"\b[a-zA-Z_][a-zA-Z0-9_]*\((?!\s*(?:[0-9]+|[a-zA-Z])\s*\))[^\)]*\)|"
    r"(?:\.agents/skills|\.obsidian|\.config/argo|本机|本地文件|本地脚本|"
    r"本地代码|本地笔记|我的文件|我的笔记|我的电脑|我的代码|代码库|本工程|本项目|"
    r"这个仓库|这个工程|当前目录|工作目录|源码里|仓库里|仓库中|工程里|项目里)"
    r")"
)
def has_strong_local_signal(query: str) -> bool:
    """查询是否带**强**本地意图信号（命中即跑，优先于公域守卫）。"""
    if not query: return False
    return bool(_STRONG_LOCAL_SIGNAL_RE.search(query))
def should_run_local_by_signal(query: str, domain: str | None = None) -> bool:
    """信号驱动：查询带本地意图信号时才跑本机轨。"""
    if has_strong_local_signal(query): return True
    if domain and domain in _PUBLIC_ONLY_DOMAINS: return False
    if has_local_signal(query) and _has_cjk(query): return True
    return False
def _has_cjk(query: str) -> bool: return any('\u4e00' <= ch <= '\u9fff' for ch in query)
