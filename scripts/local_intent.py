#!/usr/bin/env python3
"""local_intent.py — 查询是否值得检索本机文件的单点判据、局部目标词提取与自明解释。"""
from __future__ import annotations
import re
from typing import Any

_LOCAL_SIGNAL_RE = re.compile(
    r"(?i)(?:\b(?:def|class|function|fn|import|export|const|var|struct|enum)\b|"
    r"\.(?:py|js|ts|tsx|jsx|json|yaml|yml|toml|md|rs|go|c|cpp|h|hpp|sh|sql|conf|cfg|ini|log)\b|"
    r"(?:readme|config|package\.json|cargo\.toml|dockerfile|makefile|pyproject\.toml|tsconfig\.json|go\.mod|requirements\.txt|Cargo\.lock|\.gitignore|\.env)|"
    r"\b[A-Za-z0-9_]+(?:Error|Exception|Fault)\b|\b(?:User|Deprecation|Runtime|Future|Syntax|Resource|Import)Warning\b|"
    r"\b_[a-zA-Z0-9_]{2,}\b|"
    r"\b[a-zA-Z_][a-zA-Z0-9_]*\((?!\s*(?:[0-9]+|[a-zA-Z])\s*\))[^\)]*\)|"
    r"\b(?:in\s+)?(?:this|my|the)\s+(?:repo(?:sitory)?|codebase|project|workspace|directory|folder)\b|"
    r"\b(?:current|working)\s+(?:directory|folder|workspace|project|repo(?:sitory)?)\b|"
    r"\blocal\s+(?:file|files|note|notes|doc|docs|document|documents|repo|codebase|code|script|scripts|markdown|config|log|logs)\b|"
    r"\bmy\s+(?:local\s+)?(?:file|files|note|notes|doc|docs|code|repo|scripts|workspace)\b|"
    r"\bgrep\s+(?:for\s+)?\S+|"
    r"\b(?:where\s+is|find|locate)\b.{1,60}\b(?:defined|implemented|declared)\b|"
    r"(?:本工程|本项目|代码库|本地(?:的)?\s*(?:文件|脚本|代码|笔记|文档|目录|仓库|项目|工程|资料|日志|配置|markdown|md)|"
    r"脚本文件|架构实现|函数|方法|源码|接口定义|"
    r"本机(?:里|上)?|(?:我|本机|自己)?电脑(?:里|上)|我的文件|我的笔记|我的电脑|我的代码|"
    r"(?:当前|这个)(?:项目|工程|仓库|代码库|目录)|工作目录|"
    r"(?:仓库|工程|项目|代码|文档|笔记)(?:里|中)|\.agents/skills|\.obsidian))"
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
    if not query:
        return False
    return bool(_LOCAL_SIGNAL_RE.search(query))


def should_skip_local(domain: str | None, query: str) -> bool:
    """是否跳过本机检索。"""
    if not domain or domain not in _PUBLIC_ONLY_DOMAINS:
        return False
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
    r"\b(?:in\s+)?(?:this|my|the)\s+(?:repo(?:sitory)?|codebase|project|workspace|directory|folder)\b|"
    r"\b(?:current|working)\s+(?:directory|folder|workspace|project|repo(?:sitory)?)\b|"
    r"\blocal\s+(?:file|files|note|notes|doc|docs|document|documents|repo|codebase|code|script|scripts|markdown|config|log|logs)\b|"
    r"\bmy\s+(?:local\s+)?(?:file|files|note|notes|doc|docs|code|repo|scripts|workspace)\b|"
    r"\bgrep\s+(?:for\s+)?\S+|"
    r"\b(?:where\s+is|find|locate)\b.{1,60}\b(?:defined|implemented|declared)\b|"
    r"(?:\.agents/skills|\.obsidian|\.config/argo|"
    r"本机(?:里|上)?|(?:我|本机|自己)?电脑(?:里|上)|"
    r"本地(?:的)?\s*(?:文件|脚本|代码|笔记|文档|目录|仓库|项目|工程|资料|日志|配置|markdown|md)|"
    r"我的文件|我的笔记|我的电脑|我的代码|代码库|本工程|本项目|"
    r"(?:这个|当前)(?:仓库|工程|项目|代码库|目录)|工作目录|"
    r"(?:源码|仓库|工程|项目|代码|文档|笔记)(?:里|中))"
    r")"
)


def has_strong_local_signal(query: str) -> bool:
    """查询是否带**强**本地意图信号（命中即跑，优先于公域守卫）。"""
    if not query:
        return False
    return bool(_STRONG_LOCAL_SIGNAL_RE.search(query))


def should_run_local_by_signal(query: str, domain: str | None = None) -> bool:
    """信号驱动：查询带本地意图信号时才跑本机轨。"""
    if has_strong_local_signal(query):
        return True
    if domain and domain in _PUBLIC_ONLY_DOMAINS:
        return False
    if has_local_signal(query) and _has_cjk(query):
        return True
    return False


def _has_cjk(query: str) -> bool:
    return any('\u4e00' <= ch <= '\u9fff' for ch in query)


_EN_LOCAL_WRAPPER_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "where is class Foo defined in this repo" -> "Foo"
    re.compile(r"(?i)^\s*(?:please\s+)?where\s+(?:is|are)\s+"),
    re.compile(r"(?i)\s+(?:defined|implemented|declared|located)\b(?:\s+in\s+(?:this|my|the)\s+(?:local\s+)?(?:repo(?:sitory)?|codebase|project|workspace|directory|folder))?\s*[?.!]*$"),
    # "search my local notes for docker compose" / "check my workspace for TODO"
    re.compile(r"(?i)^\s*(?:please\s+)?(?:search|find|locate|check|look\s+up|grep)\s+(?:for\s+)?"),
    re.compile(r"(?i)\b(?:in|from|inside|under|across)\s+(?:this|my|the|current|working)\s+(?:local\s+)?(?:repo(?:sitory)?|codebase|project|workspace|directory|folder)\b"),
    re.compile(r"(?i)\b(?:my\s+)?(?:local\s+)?(?:files?|notes?|docs?|documents?|codebase|repo(?:sitory)?|workspace|scripts?|markdown)\s+(?:for|about|containing|with|on)\b"),
    re.compile(r"(?i)\b(?:my\s+)?(?:local\s+)?(?:files?|notes?|docs?|documents?|workspace|repo(?:sitory)?)\b\s+(?:for|about)\s+"),
    re.compile(r"(?i)\b(?:def|class|function|fn|struct|enum)\s+(?=[A-Za-z_][A-Za-z0-9_]*\b)"),
)

_ZH_LOCAL_WRAPPER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*(?:请)?(?:帮我)?(?:查一下|查找|搜一下|搜索|检索|看看|查看|找一下|找找|查查|查|搜|找)\s*"),
    re.compile(
        r"(?:我(?:的)?|本机|自己)?(?:本地|本机|电脑|当前|这个|本)"
        r"(?:的|里|上)?(?:文件|文档|笔记|代码|脚本|目录|仓库|项目|工程|资料|markdown|md)?"
        r"(?:的)?(?:文件|文档|笔记|代码|脚本|目录|仓库|项目|工程|资料|markdown|md)?"
        r"(?:里的|中的|里有没有|里|中|上|的)?"
    ),
    re.compile(r"(?:怎么写的|怎么实现的|在哪里|在哪儿|在哪|有哪些|有什么|吗|呢|[?？])+\s*$"),
)


def extract_local_search_query(query: str) -> str:
    """剥离自然语言中的「本地/仓库/查找」意图壳词，保留真实目标检索词。

    例：
      - "where is route_query defined in this repo" -> "route_query"
      - "search my local notes for docker compose"  -> "docker compose"
      - "帮我查本地代码里的超时配置"                -> "超时配置"
      - "查看本地文档里的会议纪要"                  -> "会议纪要"
    若剥离后为空或不足 2 个有效字符，安全回退为原查询。
    """
    raw = (query or "").strip()
    if not raw:
        return ""
    # 含路径字面量或已是紧凑标识符/文件名时不做自然语言拆壳
    if len(raw.split()) == 1 and not _has_cjk(raw):
        return raw
    if re.search(r"(?:^|[\s\"'`(])(?:~/|/Users/|/home/|file://|C:\\\\|\./|\.\./)", raw):
        return raw
    cleaned = raw
    for pat in _EN_LOCAL_WRAPPER_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    if _has_cjk(cleaned):
        for pat in _ZH_LOCAL_WRAPPER_PATTERNS:
            cleaned = pat.sub(" ", cleaned)
    cleaned = re.sub(r"[\s,，。:：;；]+", " ", cleaned).strip(" '\"`?？!！")
    # 剥离开头残留介词/助词
    cleaned = re.sub(r"^(?:的|了|里|中|上|for|about|in|on)\s+", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(r"^的+", "", cleaned).strip()
    compact_len = len(re.sub(r"\s+", "", cleaned))
    if compact_len < 2:
        return raw
    return cleaned


def explain_local_intent(query: str, domain: str | None = None) -> dict[str, Any]:
    """返回自明的本机检索判定理由（供 --explain 与 route_trace 消费）。"""
    q = (query or "").strip()
    if not q:
        return {"run_local": False, "decision": "no_signal", "matched_signals": [], "cleaned_query": ""}
    strong_hits = [m.group(0).strip() for m in _STRONG_LOCAL_SIGNAL_RE.finditer(q) if m.group(0).strip()]
    if strong_hits:
        uniq = list(dict.fromkeys(strong_hits))[:4]
        return {
            "run_local": True,
            "decision": "strong_signal",
            "matched_signals": uniq,
            "cleaned_query": extract_local_search_query(q),
        }
    if domain and domain in _PUBLIC_ONLY_DOMAINS:
        return {
            "run_local": False,
            "decision": "public_domain_skipped",
            "matched_signals": [],
            "cleaned_query": q,
        }
    weak_hits = [m.group(0).strip() for m in _LOCAL_SIGNAL_RE.finditer(q) if m.group(0).strip()]
    if weak_hits and _has_cjk(q):
        uniq = list(dict.fromkeys(weak_hits))[:4]
        return {
            "run_local": True,
            "decision": "cjk_signal",
            "matched_signals": uniq,
            "cleaned_query": extract_local_search_query(q),
        }
    return {
        "run_local": False,
        "decision": "no_signal",
        "matched_signals": [],
        "cleaned_query": q,
    }
