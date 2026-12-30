#!/usr/bin/env python3
"""research_expand.py — 检索扩词（不是问题树）。"""
from __future__ import annotations
import re
import time
from typing import Any

import _argo_rank_bridge  # noqa: F401
from argo_rank.local.multihop import activate_bridge_terms as _activate_bridge_terms
from argo_rank.local.multihop import extract_bridge_terms_from_text

_EXPLICIT_COMPARE_SPLIT_RE = re.compile(r"(?:\bvs\.?\b|\bversus\b|对比|比较|相比)", re.I)
_CONJ_COMPARE_INTENT_RE = re.compile(r"(?:对比|比较|区别|差异|哪个好|谁更|优缺点|选哪个)", re.I)
_CONJ_SPLIT_RE = re.compile(r"(?:和|与|及)")
# 覆盖角度子查询（与 wide_research_presets.build_general_tracks 的通用四轨同角度）：
# 平铺查询若只发一条综合查询，来源多样性只能靠下游缺口检测 / broaden / auto-hop 事后补救。
# 把「数据案例 / 质疑反例 / 一手出处」在生成阶段就补齐，覆盖约束左移到最左端。
_ANGLE_SUFFIXES_ZH = (("数据 报告 案例 最新", "数据与案例"), ("争议 风险 局限 问题 反例", "质疑与反例"), ("official report analysis", "英文一手视角"))
_ANGLE_SUFFIXES_EN = (("data report case study latest", "数据与案例"), ("criticism risk limitation counterexample", "质疑与反例"), ("official documentation primary source", "一手出处"))


def _split_compare_entities(query: str) -> list[str]:
    """只在真正对比语境下拆出实体子查询，避免把「A与B的市场规模」拆成失去主语的碎片。"""
    if _EXPLICIT_COMPARE_SPLIT_RE.search(query):
        raw_parts = _EXPLICIT_COMPARE_SPLIT_RE.split(query, maxsplit=1)
    elif _CONJ_COMPARE_INTENT_RE.search(query) and _CONJ_SPLIT_RE.search(query):
        cleaned = _CONJ_COMPARE_INTENT_RE.sub("", query).strip()
        raw_parts = _CONJ_SPLIT_RE.split(cleaned, maxsplit=1)
    else:
        return []
    parts: list[str] = []
    for p in raw_parts[:2]:
        p = re.sub(r"^(?:的|之|关于)\s*|\s*(?:对比|比较|区别|差异|深度对比|哪个好)$", "", p.strip()).strip()
        if p and len(p) > 2:
            parts.append(p)
    return parts if len(parts) == 2 else []


def _english_anchor(query: str) -> str:
    tokens = [w for w in query.split() if w.isascii() and len(w) > 1 and any(c.isalnum() for c in w) and not w.isdigit()]; text = " ".join(tokens)
    if not text: return ""
    if len(tokens) >= 2: return text
    return text if len(text) >= 5 else ""


_EN_Q = r"(?:what|who|why|how|when|where|which|is|are|was|were|does|do|did|can|could|should|would|will|has|have|had)"
_ZH_Q = r"(?:是否|为什么|为何|如何|怎么|怎样|谁|哪|哪个|哪些|多少|几)"
_CLAUSE_SPLIT_RE = re.compile(
    r"[?？;；]"
    r"|[,，]\s*(?=" + _EN_Q + r"\b|" + _ZH_Q + r")"
    r"|\s+and\s+(?=" + _EN_Q + r"\b)",
    re.I,
)
_LEAD_EN_RE = re.compile(
    r"^(?:what|who|why|how|when|where|which|is|are|was|were|does|do|did|can|could|should|would|will|has|have|had)\b\s*"
    r"(?:(?:is|are|was|were|does|do|did|can|could|should|would|will|has|have|had|there)\b\s*)?",
    re.I,
)
_LEAD_ZH_RE = re.compile(r"^(?:是否|为什么|为何|如何|怎么|怎样|谁|哪|哪个|哪些|多少|几)\s*")
_PRONOUN_ONLY = {"it", "this", "that", "they", "them", "he", "she", "we", "you"}
# 学术意图判据唯一真源（topic_research_profiles 共享此正则，避免双实现口径漂移）
ACADEMIC_INTENT_RE = re.compile(
    r"(?i)论文|\b(?:paper|arxiv|survey|meta-analysis|doi|preprint)\b|学术|综述|文献|临床试验|荟萃分析"
    r"|\b(?:systematic|literature|scoping|peer)\s+review\b"
)


def _question_clauses(query: str) -> list[str]:
    """把多问句查询拆成子句（按问号/分号/逗号+疑问词/and+疑问词）。"""
    parts = [p.strip(" ,，:：") for p in _CLAUSE_SPLIT_RE.split(query) if p and p.strip(" ,，:：")]
    return parts if len(parts) >= 2 else []


def _question_topic(clauses: list[str]) -> str:
    """首个疑问子句之前的主题短语（如 'X project: what is it' → 'X project'；疑问词开头不误判为主题）。"""
    first = clauses[0]
    if _LEAD_EN_RE.match(first) or _LEAD_ZH_RE.match(first):
        return ""
    m = re.search(r"(?:[:：]|\s)(?=" + _EN_Q + r"\b|" + _ZH_Q + r")", first, re.I)
    return first[:m.start()].strip(" ,，:：") if m else ""


def _strip_question_lead(clause: str) -> str:
    body = _LEAD_EN_RE.sub("", clause, count=1)
    body = _LEAD_ZH_RE.sub("", body, count=1)
    body = re.sub(r"^(?:it|this|that|they)\s+", "", body, count=1, flags=re.I)
    return body.strip(" ,，:：?")


def expand_query(query: str, num_sub: int = 4) -> list[dict[str, str]]:
    """按关键词特征扩检索词。产出的是搜索变体，不是可验证子问题。"""
    sub_queries: list[dict[str, str]] = []
    has_chinese = any("\u4e00" <= c <= "\u9fff" for c in query); has_english = any(c.isascii() and c.isalpha() for c in query)
    if has_chinese and has_english:
        eng_words = _english_anchor(query)
        if eng_words: sub_queries.append({"query": eng_words, "intent": "英文核心概念搜索", "strategy": "english_focused"})
    for part in _split_compare_entities(query):
        sub_queries.append({"query": part, "intent": f"独立搜索：{part[:20]}", "strategy": "split_compare"})
    clauses = _question_clauses(query)
    how_match = re.search(r"(?:如何|怎么|how|why|为什么|最佳实践|best practice)", query, re.I)
    # 多问句查询按子句拆分即可，不再把整条多问句硬拼 tutorial 后缀挤占子查询配额
    if how_match and not clauses: sub_queries.append({"query": f"{query} tutorial guide best practices", "intent": "教程/最佳实践", "strategy": "tutorial"})
    bug_match = re.search(r"(?:bug|error|问题|报错|故障|issue|panic|crash|exception)", query, re.I)
    if bug_match: sub_queries.append({"query": f"{query} solution fix workaround community", "intent": "社区解决方案", "strategy": "community_fix"})
    academic_match = ACADEMIC_INTENT_RE.search(query)
    if academic_match:
        yr = time.localtime().tm_year
        sub_queries.append({"query": f"{query} arxiv semantic scholar {yr - 1} {yr}", "intent": "学术文献补充", "strategy": "academic"})
    security_match = re.search(r"(?:CVE|漏洞|vulnerability|security|exploit|PoC)", query, re.I)
    if security_match: sub_queries.append({"query": f"{query} NVD exploit PoC advisory", "intent": "安全数据源补充", "strategy": "security"})
    industry_match = re.search(r"(?:产业链|市场规模|竞争格局|渗透率|上下游|行业研究|赛道|行业报告)", query, re.I)
    if industry_match: sub_queries.append({"query": f"{query} 行业报告 市场份额 龙头企业", "intent": "行业与产业链数据补充", "strategy": "industry"})
    finance_match = re.search(r"(?:股价|财报|年报|中报|季报|业绩|营收|利润|基金|股票|行情|金融|美联储|降息|美债|股息|红利|ETF" r"|financial|earnings|stock|revenue)", query, re.I)
    if finance_match: sub_queries.append({"query": f"{query} 东方财富 雪球 研报", "intent": "金融数据补充", "strategy": "finance"})
    if clauses:
        topic = _question_topic(clauses)
        for clause in clauses:
            stripped_clause = clause
            if topic and stripped_clause.lower().startswith(topic.lower()):
                rest = stripped_clause[len(topic):].lstrip(" ,，:：")
                if rest and (_LEAD_EN_RE.match(rest) or _LEAD_ZH_RE.match(rest)):
                    stripped_clause = rest
            body = _strip_question_lead(stripped_clause)
            if not body or body.lower() in _PRONOUN_ONLY:
                sq = topic or clause
            elif topic and topic.lower() not in body.lower():
                sq = f"{topic} {body}".strip()
            else:
                sq = body
            if sq and sq != query:
                sub_queries.append({"query": sq, "intent": f"子问题：{body[:20]}", "strategy": "question_clause"})
    if len(sub_queries) < num_sub and all(sq["query"] != query for sq in sub_queries): sub_queries.append({"query": query, "intent": "综合搜索", "strategy": "general"})
    if query.strip():
        for suffix, label in (_ANGLE_SUFFIXES_EN if (has_english and not has_chinese) else _ANGLE_SUFFIXES_ZH):
            if len(sub_queries) >= num_sub: break
            cand = f"{query} {suffix}"
            if all(sq["query"] != cand for sq in sub_queries): sub_queries.append({"query": cand, "intent": f"{label}补充", "strategy": "angle"})
    return _deduplicate_sub_queries(sub_queries)[:num_sub]
def _deduplicate_sub_queries(sub_queries: list[dict[str, str]]) -> list[dict[str, str]]:
    def _tokens(q: str) -> set[str]: chars = re.findall(r"[\u4e00-\u9fff]", q.lower()); words = re.findall(r"[a-zA-Z0-9]+", q.lower()); return set(words) | {chars[i] + chars[i + 1] for i in range(len(chars) - 1)}
    def _novelty(tokens: set[str], covered: set[str]) -> float:
        if not tokens: return 1.0
        return len(tokens - covered) / len(tokens)
    anchor = {"direct", "general", "question_clause", "angle"}  # angle 是显式选定的覆盖维度，不做新信息率淘汰
    unique: list[dict[str, str]] = []
    covered: set[str] = set()
    seen_exact: set[str] = set()
    for sq in sub_queries:
        norm = " ".join(sq["query"].lower().split())
        if norm and norm in seen_exact:
            continue
        toks = _tokens(sq["query"])
        if unique and sq.get("strategy") not in anchor \
                and _novelty(toks, covered) < 0.25:
            continue
        seen_exact.add(norm)
        unique.append(sq)
        covered |= toks
    return unique
decompose_query = expand_query
_SERP_HOST_RE = re.compile(r"(?:baidu\.com/s|sogou\.com/link|bing\.com/search|google\.com/search)", re.I)


def _extract_bridge_terms(text: str) -> list[str]:
    return extract_bridge_terms_from_text(text or "")


def _term_key(term: str) -> str:
    return term.lower().strip()


def activate_bridge_terms(query: str, seed_results: list[dict[str, Any]], max_terms: int = 3, max_seeds: int = 5) -> list[dict[str, Any]]:
    """从首轮高置信种子结果中激活第 2 跳桥接词（核心算法在 argo_rank.local.multihop）。"""
    if not query or not seed_results or max_terms <= 0:
        return []
    seeds: list[dict[str, Any]] = []
    for r in seed_results:
        if not isinstance(r, dict):
            continue
        url = str(r.get("url") or "")
        if url and _SERP_HOST_RE.search(url):
            continue
        body = f"{r.get('title') or ''}。{r.get('snippet') or r.get('content') or ''}".strip("。")
        if len(body) < 8:
            continue
        raw_score = r.get("final") or r.get("score") or r.get("rrf_score") or 0.0
        try:
            score_val = max(0.0, float(raw_score))
        except (TypeError, ValueError):
            score_val = 0.0
        seeds.append({"text": body, "score": score_val, "path": url})
        if len(seeds) >= max_seeds:
            break
    if not seeds:
        return []
    ranked = _activate_bridge_terms(query, seeds, max_terms=max_terms)
    return [
        {
            "term": item["term"],
            "priority": item["priority"],
            "cooccur": item["cooccur"],
            "seed_url": item.get("seed_path", ""),
        }
        for item in ranked
    ]
def build_bridge_sub_queries(query: str, seed_results: list[dict[str, Any]], max_sub: int = 2, existing_queries: set[str] | None = None) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """基于首轮种子证据生成第 2 跳桥接子查询（零模型、有界防单飞）。"""
    activated = activate_bridge_terms(query, seed_results, max_terms=max_sub + 2)
    if not activated: return [], []
    q_terms = _extract_bridge_terms(query)
    anchor_parts: list[str] = []
    seen_a: set[str] = set()
    for t in sorted(q_terms, key=len, reverse=True):
        k = _term_key(t)
        if k not in seen_a: seen_a.add(k); anchor_parts.append(t)
        if len(anchor_parts) >= 2: break
    anchor = " ".join(anchor_parts) if anchor_parts else query.strip()[:24]
    existing = {q.strip().lower() for q in (existing_queries or set())}; existing.add(query.strip().lower())
    candidates: list[dict[str, str]] = []
    term_by_query: dict[str, dict[str, Any]] = {}
    for item in activated:
        term = item["term"]; sub_q = f"{anchor} {term}".strip()
        if sub_q.lower() in existing: continue
        existing.add(sub_q.lower())
        candidates.append({"query": sub_q, "intent": f"证据链两跳扩展：{term}", "strategy": "bridge_hop"})
        term_by_query[sub_q] = item
        if len(candidates) >= max_sub: break
    deduped = _deduplicate_sub_queries(candidates)[:max_sub]
    used_terms = [term_by_query[sq["query"]] for sq in deduped if sq["query"] in term_by_query]; return deduped, used_terms
