#!/usr/bin/env python3
"""cross_lingual_trace.py — 跨语言长程搜索与多源任务溯源引擎。"""
from __future__ import annotations
import re
from typing import Any
_TRACING_KEYWORDS = ("溯源", "起源", "出处", "最初", "源头", "提出者", "发明", "草案", "原型", "首发", "首个", "第一篇", "历史沿革", "来龙去脉", "origin", "provenance", "root cause", "first proposed", "author of", "initial draft", "whitepaper", "specification", "cve-", "rfc ")
_SOURCE_TYPE_RANKS = {"official": 4, "academic": 4, "standard": 4, "repository": 3, "reference": 3, "news": 2, "community": 2, "general": 1}
def assess_cross_lingual_need(query: str, results: list[dict[str, Any]] | None, domain: str = "", min_sufficient_results: int = 3, force_trace: bool = False) -> dict[str, Any]:
    """评估是否需要启动跨语言长程搜索与任务溯源。"""
    q_low = (query or "").lower(); has_tracing_keyword = any(kw in q_low for kw in _TRACING_KEYWORDS); valid_results = [r for r in (results or []) if isinstance(r, dict)]
    res_count = len(valid_results); high_auth_count = sum(1 for r in valid_results if float(r.get("authority") or r.get("score") or 0.0) >= 0.7 or int(r.get("authority_level") or 0) >= 3)
    domain_low = (domain or "").lower(); is_cross_lingual_domain = any(d in domain_low for d in ("security", "academic", "package", "rfc", "macro", "us_stock"))
    is_sparse = res_count < min_sufficient_results; no_authoritative = (res_count > 0 and high_auth_count == 0)
    needed = force_trace or has_tracing_keyword or is_sparse or no_authoritative or (is_cross_lingual_domain and high_auth_count < 2)
    reasons: list[str] = []
    if force_trace: reasons.append("显式指定跨语言长程溯源")
    if has_tracing_keyword: reasons.append("命中溯源意图关键词")
    if is_sparse: reasons.append(f"原语言结果不足（仅 {res_count} 条，门槛 {min_sufficient_results}）")
    if no_authoritative: reasons.append("原语言缺乏高置信度一手权威信源")
    if is_cross_lingual_domain: reasons.append(f"领域「{domain}」天然具备跨语言溯源需求")
    target_langs = ["en"]
    if re.search(r"[\u3040-\u309f\u30a0-\u30ff]", query): target_langs = ["en", "zh"]
    elif re.search(r"(日企|日本|动漫|acg|丰田|索尼|任天堂)", query, re.I): target_langs = ["en", "ja"]
    return {"needed": bool(needed), "target_langs": target_langs, "is_tracing": bool(has_tracing_keyword or force_trace), "is_sparse": bool(is_sparse), "reasons": reasons, "high_auth_count": high_auth_count, "result_count": res_count}
_IMPERATIVE_STOPWORDS = frozenset({
    "what", "how", "why", "when", "where", "which", "who", "with", "that", "this",
    "these", "those", "from", "into", "about", "identify", "find", "determine",
    "list", "name", "describe", "explain", "given", "satisfies", "following",
    "conditions", "condition", "all", "the", "and", "for", "are", "was", "were",
    "been", "have", "has", "had", "same", "also", "early", "late", "mid",
})
_TECH_OR_ACADEMIC_DOMAINS = (
    "academic", "tech", "code", "security", "package", "rfc", "ml_", "ai_",
    "paper", "software", "developer", "engineering", "science",
)
_TECH_QUERY_HINTS = (
    "paper", "rfc", "cve-", "github", "repo", "repository", "library", "framework",
    "algorithm", "model", "transformer", "api", "sdk", "protocol", "benchmark",
    "论文", "源码", "仓库", "规范", "协议", "框架", "算法", "模型",
)
def _is_tech_or_academic(query: str, domain: str = "") -> bool:
    d_low = (domain or "").lower()
    if d_low and any(tok in d_low for tok in _TECH_OR_ACADEMIC_DOMAINS):
        return True
    if d_low and d_low not in ("general", "general_search", "web", ""):
        return False
    q_low = (query or "").lower()
    return any(h in q_low for h in _TECH_QUERY_HINTS)
def _extract_core_entity(query: str) -> str:
    q = (query or "").strip()
    ascii_matches = re.findall(r"[A-Za-z0-9_\-\.\:\/]{3,}", q)
    if ascii_matches:
        seen_t: set[str] = set()
        clean_terms: list[str] = []
        for m in ascii_matches:
            key = m.lower().strip(".:,;")
            if key in _IMPERATIVE_STOPWORDS or key in seen_t:
                continue
            seen_t.add(key)
            clean_terms.append(m)
            if len(clean_terms) >= 3:
                break
        if clean_terms: return " ".join(clean_terms)
    cleaned = re.sub(r"(如何|怎么|为什么|溯源|起源|出处|最初|源头|提出者|发明|的来历|是谁|什么时候|最新|评价)", " ", q).strip(); words = [w for w in re.split(r"\s+", cleaned) if len(w) >= 2]; return words[0] if words else q
def build_cross_lingual_trace_queries(query: str, target_lang: str = "en", focus: str = "comprehensive", domain: str = "") -> list[dict[str, str]]:
    """生成分阶段跨语言长程溯源子查询（按域区分技术/学术与通用事实核查模板）。"""
    entity = _extract_core_entity(query)
    is_tech = _is_tech_or_academic(query, domain)
    subs: list[dict[str, str]] = []
    if target_lang == "en":
        if is_tech:
            subs.append({"query": f"{entity} original paper first proposed inception origin", "intent": "原始论文/源头提出者与发布背景溯源", "strategy": "origin_trace", "lang": "en"})
            subs.append({"query": f"{entity} official repository documentation specification RFC", "intent": "官方规范、权威仓库与技术标准追踪", "strategy": "primary_spec", "lang": "en"})
            subs.append({"query": f"{entity} milestone evolution history benchmark analysis", "intent": "历史演进里程碑与事实交叉考证", "strategy": "cross_check", "lang": "en"})
        else:
            subs.append({"query": f"{entity} facts history overview", "intent": "通用事实背景与时间线核查", "strategy": "origin_trace", "lang": "en"})
            subs.append({"query": f"{entity} wikipedia britannica official record", "intent": "百科与权威记录交叉印证", "strategy": "primary_spec", "lang": "en"})
            subs.append({"query": f"{entity} primary source chronology", "intent": "一手来源与事件先后关系核对", "strategy": "cross_check", "lang": "en"})
    elif target_lang == "ja":
        subs.append({"query": f"{entity} 開発経緯 歴史 初出 仕様", "intent": "日文原始出处与开发历史溯源", "strategy": "origin_trace", "lang": "ja"})
        subs.append({"query": f"{entity} 公式ドキュメント 仕様書 論文", "intent": "日文官方规范与文档追踪", "strategy": "primary_spec", "lang": "ja"})
    else:
        subs.append({"query": f"{entity} origin official source history", "intent": f"{target_lang} 语种源头与官方文档追踪", "strategy": "origin_trace", "lang": target_lang})
    return subs
def _classify_source_nature(url: str, title: str) -> str:
    u_low = (url or "").lower(); t_low = (title or "").lower()
    if any(h in u_low for h in ("arxiv.org", "doi.org", "acm.org", "ieee.org", "biorxiv.org", "semanticscholar.org")): return "academic"
    if any(h in u_low for h in ("github.com", "gitlab.com", "bitbucket.org", "git.kernel.org")): return "repository"
    if any(h in u_low for h in ("rfc-editor.org", "w3.org", "iso.org", "ecma-international.org", "cve.mitre.org", "nvd.nist.gov")): return "standard"
    if any(h in u_low for h in (".gov", ".edu", "europa.eu", "who.int", "un.org")): return "official"
    if any(h in u_low for h in ("wikipedia.org", "wikidata.org", "baike.baidu.com")): return "reference"
    if any(k in t_low for k in ("official", "announcement", "release note", "white paper", "specification")): return "official"
    return "general"
def synthesize_cross_lingual_evidence(primary_results: list[dict[str, Any]], cross_results: list[dict[str, Any]], query: str) -> dict[str, Any]:
    """将原语言与跨语言长程检索证据进行交叉对账。"""
    seen_urls: set[str] = set()
    primary_origins: list[dict[str, Any]] = []
    complements: list[dict[str, Any]] = []
    disagreements: list[str] = []
    all_cross = [r for r in cross_results if isinstance(r, dict)]
    for r in all_cross:
        u = r.get("url") or ""
        if not u or u in seen_urls: continue
        seen_urls.add(u); t = r.get("title") or ""; nature = _classify_source_nature(u, t)
        entry = {"title": t, "url": u, "snippet": r.get("snippet") or "", "nature": nature, "source": r.get("source") or "", "authority_rank": _SOURCE_TYPE_RANKS.get(nature, 1)}
        if nature in ("academic", "standard", "official", "repository"): primary_origins.append(entry)
        else:
            complements.append(entry)
    primary_origins.sort(key=lambda x: x["authority_rank"], reverse=True)
    year_re = re.compile(r"\b(19\d{2}|20\d{2})\b"); prim_years = set()
    for r in primary_results: text = f"{r.get('title', '')} {r.get('snippet', '')}"; prim_years.update(year_re.findall(text))
    cross_years = set()
    for r in all_cross: text = f"{r.get('title', '')} {r.get('snippet', '')}"; cross_years.update(year_re.findall(text))
    if prim_years and cross_years and not (prim_years & cross_years): disagreements.append(f"跨语言时间线存在差异：原语言提及时段 {sorted(prim_years)}，而外文一手源提及时段 {sorted(cross_years)}")
    provenance_chain: list[dict[str, str]] = []
    for origin in primary_origins[:4]: provenance_chain.append({"stage": "一手信源定位", "source_type": origin["nature"], "title": origin["title"][:80], "url": origin["url"], "evidence": origin["snippet"][:140]})
    return {"status": "completed" if (primary_origins or complements) else "no_incremental_evidence", "primary_origins": primary_origins[:6], "complements_count": len(complements), "complements": complements[:6], "disagreements": disagreements, "provenance_chain": provenance_chain, "total_cross_sources": len(all_cross)}
