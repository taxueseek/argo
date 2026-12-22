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
    "what", "how", "why", "when", "where", "which", "who", "whom", "whose", "with",
    "that", "this", "these", "those", "from", "into", "about", "after", "before",
    "during", "between", "around", "since", "until", "while", "through", "under",
    "over", "above", "below", "near", "within", "without", "among", "against",
    "identify", "find", "determine", "list", "name", "describe", "explain", "given",
    "consider", "figure", "out", "select", "choose", "specify", "locate", "guess",
    "satisfies", "satisfy", "following", "conditions", "condition", "criteria",
    "criterion", "clues", "clue", "facts", "fact", "statements", "statement",
    "based", "pertain", "pertains", "refer", "refers", "described", "matches",
    "match", "fulfills", "fulfill", "meets", "meet", "fits", "fit", "points", "point",
    "all", "the", "and", "for", "are", "was", "were", "been", "have", "has", "had",
    "not", "but", "can", "could", "would", "should", "may", "might", "must", "will",
    "same", "also", "early", "late", "mid", "each", "every", "some", "any", "both",
    "there", "here", "they", "them", "their", "its", "his", "her", "she", "him",
    "one", "two", "three", "four", "five", "first", "second", "third", "last", "next",
    "later", "earlier", "other", "another", "only", "most", "more", "many", "much",
    "such", "very", "just", "even", "still", "well", "then", "than", "once", "twice",
    "true", "false", "particular", "unique", "certain", "specific", "several",
    "various", "different", "similar", "known", "named", "called", "born", "died",
    "founded", "established", "created", "built", "opened", "closed", "released",
    "published", "featured", "features", "includes", "included", "contains",
    "appears", "appeared", "starred", "won", "served", "located", "adjacent",
    "person", "people", "entity", "object", "item", "thing", "place", "locality",
    "question", "answer", "form", "type", "kind", "part", "year", "years", "time",
    "century", "decade", "title", "album", "film", "movie", "book", "song", "horse",
    "suburb", "town", "city", "village", "district", "municipality", "commune",
    "neighborhood", "character", "taxon", "species", "award", "ceremony", "event",
    "building", "road", "river", "mountain", "island", "band", "group", "club",
    "company", "business", "organization", "agency", "festival", "school", "college",
    "university", "museum", "library", "station", "church", "park", "bridge",
})
_TECH_EXACT_DOMAINS = frozenset({
    "ai", "ml", "tech", "tool", "academic", "code", "security", "package", "rfc",
    "paper", "software", "developer", "engineering", "science",
})
_TECH_DOMAIN_SUBSTRS = (
    "academic", "tech", "code", "security", "package", "rfc", "ml_", "ai_",
    "paper", "software", "developer", "engineering", "science",
)
_TECH_QUERY_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:arxiv|biorxiv|medrxiv|openreview|preprint|rfc\s*\d+|cve-\d{4}-\d+|"
    r"github|gitlab|pypi|npm|cargo|docker|kubernetes|pytorch|tensorflow|"
    r"transformer|llm|rag|cuda|compiler|kernel|sdk|graphql|grpc|oauth|"
    r"research\s+paper|academic\s+paper|white\s*paper|scientific\s+paper|"
    r"language\s+model|neural\s+network|machine\s+learning|deep\s+learning|"
    r"software\s+(?:library|framework|architecture)|"
    r"open[- ]source\s+(?:repo|repository|library|framework)|"
    r"api\s+(?:spec|reference|endpoint|docs?|documentation|key)|rest\s+api|"
    r"benchmark\s+(?:suite|dataset|results?)|"
    r"algorithm(?:ic)?\s+(?:complexity|design|optimization)|network\s+protocol)\b"
    r"|(?:论文|源码|开源仓库|技术规范|通信协议|开发框架|深度学习|大模型|算法原理|基准测试)"
    r")"
)
_QUOTED_ENTITY_RE = re.compile(r'"([^"\n]{2,60})"|《([^》\n]{2,40})》|「([^」\n]{2,40})」')
_PROPER_PHRASE_RE = re.compile(r"\b[A-Z][A-Za-z0-9\-']{1,}(?:\s+(?:of|de|du|la|le|van|von|the)?\s*[A-Z][A-Za-z0-9\-']{1,}){0,3}\b")
_SENTENCE_START_RE = re.compile(r"(?:^|[\.\?!\n:]\s*|\b\d+[\.\)]\s+)$")


def _is_tech_or_academic(query: str, domain: str = "") -> bool:
    d_low = (domain or "").strip().lower()
    if d_low in _TECH_EXACT_DOMAINS or (d_low and any(tok in d_low for tok in _TECH_DOMAIN_SUBSTRS)):
        return True
    if d_low and d_low not in ("general", "general_search", "web", ""):
        return False
    return bool(_TECH_QUERY_RE.search(query or ""))


def _is_clean_phrase(phrase: str) -> bool:
    toks = [t.strip(".,;:!?()[]'\"") for t in phrase.split() if t.strip(".,;:!?()[]'\"")]
    if not toks:
        return False
    return any(t.lower() not in _IMPERATIVE_STOPWORDS and len(t) >= 2 for t in toks)


def _extract_core_entity(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return ""
    # 1. 优先取引号/书名号内的显式专名
    for qm in _QUOTED_ENTITY_RE.finditer(q):
        cand = next((g for g in qm.groups() if g), "").strip()
        if cand and _is_clean_phrase(cand):
            return cand
    # 2. 次优取句中专有名词短语（跳过句首/编号首词，防抽到 Based/Consider/Identify）
    proper_hits: list[str] = []
    seen_p: set[str] = set()
    for pm in _PROPER_PHRASE_RE.finditer(q):
        phrase = pm.group(0).strip()
        prefix = q[:pm.start()]
        is_sent_start = not prefix or bool(_SENTENCE_START_RE.search(prefix))
        words = phrase.split()
        # 句首单个普通词（如 "Based" / "Consider"）跳过；句首多词专名（如 "Mount Fuji"）需首词非停用词
        if is_sent_start and (len(words) == 1 or words[0].lower() in _IMPERATIVE_STOPWORDS):
            continue
        # 过滤纯占位符（如 "Film A" / "Event B" / "Horse C"）
        if len(words) == 2 and words[0].lower() in _IMPERATIVE_STOPWORDS and len(words[1]) == 1:
            continue
        if not _is_clean_phrase(phrase):
            continue
        key = phrase.lower()
        if key not in seen_p:
            seen_p.add(key)
            proper_hits.append(phrase)
            if len(proper_hits) >= 2:
                break
    if proper_hits:
        return " ".join(proper_hits)
    # 3. 兜底取非停用词内容词（剥除标点与编号）
    ascii_matches = re.findall(r"[A-Za-z0-9_\-\.\:\/]{3,}", q)
    if ascii_matches:
        seen_t: set[str] = set()
        clean_terms: list[str] = []
        for m in ascii_matches:
            tok = m.strip(".,;:!?()[]'\"")
            key = tok.lower()
            if len(key) < 3 or key in _IMPERATIVE_STOPWORDS or key in seen_t or key.isdigit():
                continue
            seen_t.add(key)
            clean_terms.append(tok)
            if len(clean_terms) >= 3:
                break
        if clean_terms:
            return " ".join(clean_terms)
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
