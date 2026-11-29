#!/usr/bin/env python3
"""research_expand.py — 检索扩词（不是问题树）。

把原 decompose_query 的正则启发式收成扩词器。
Agent 的 MECE 问题树走 research_work_packages，不要把扩词当研究拆解。
"""

from __future__ import annotations

import math
import re
from typing import Any


def _english_anchor(query: str) -> str:
    """中英混合查询里的英文锚点；单 token 不足以独立成查询时返回空串。

    why（2026-10-22 实测）：「Rust 异步运行时怎么选」被扩成一条独立的
    `Rust` 子查询，抓回 Rust 游戏官网、语言首页、算法库，15 条来源里 3 条
    与问题无关；「AI 监管 新规」同理会扩成 `AI`。单 token 丢了中文里真正的
    限定语（异步运行时/监管），既浪费一次检索又污染引用。
    判据用「≥2 个词 或 单 token ≥5 字符」：`kubernetes`、`Python`、`Claude Code`
    这类本身可独立检索的保留；`Rust`/`AI`/`DSH`/纯数字年份与股票代码不单飞。
    """
    tokens = [w for w in query.split()
              if w.isascii() and len(w) > 1 and any(c.isalnum() for c in w)
              and not w.isdigit()]
    text = " ".join(tokens)
    if not text:
        return ""
    if len(tokens) >= 2:
        return text
    return text if len(text) >= 5 else ""


def expand_query(query: str, num_sub: int = 4) -> list[dict[str, str]]:
    """按关键词特征扩检索词。产出的是搜索变体，不是可验证子问题。"""
    sub_queries: list[dict[str, str]] = []

    has_chinese = any("\u4e00" <= c <= "\u9fff" for c in query)
    has_english = any(c.isascii() and c.isalpha() for c in query)

    if has_chinese and has_english:
        eng_words = _english_anchor(query)
        if eng_words:
            sub_queries.append({
                "query": eng_words,
                "intent": "英文核心概念搜索",
                "strategy": "english_focused",
            })

    # 「{query} {year} latest update」分支已删除：year_match 来自查询本身，
    # 查询必然已含该年份，拼出的变体对引擎就是原查询 + 噪声词（实测相对
    # 原查询新信息率仅 0.18，纯冗余且抢占子查询槽位）。年份限定语义已由
    # 原查询表达，时间窗过滤走 search 的 --since/--until。

    compare_match = re.search(r"(?:vs| versus |对比|比较|和|与|及)", query, re.I)
    if compare_match:
        parts = re.split(r"(?:vs| versus |对比|比较|和|与|及)", query, flags=re.I)
        for part in parts[:2]:
            part = part.strip()
            if part and len(part) > 2:
                sub_queries.append({
                    "query": part,
                    "intent": f"独立搜索：{part[:20]}",
                    "strategy": "split_compare",
                })

    how_match = re.search(r"(?:如何|怎么|how|why|为什么|最佳实践|best practice)", query, re.I)
    if how_match:
        sub_queries.append({
            "query": f"{query} tutorial guide best practices",
            "intent": "教程/最佳实践",
            "strategy": "tutorial",
        })

    bug_match = re.search(
        r"(?:bug|error|问题|报错|故障|issue|panic|crash|exception)", query, re.I
    )
    if bug_match:
        sub_queries.append({
            "query": f"{query} solution fix workaround community",
            "intent": "社区解决方案",
            "strategy": "community_fix",
        })

    academic_match = re.search(
        r"(?:论文|paper|arxiv|学术|综述|review|survey|研究)", query, re.I
    )
    if academic_match:
        sub_queries.append({
            "query": f"{query} arxiv semantic scholar 2024 2025",
            "intent": "学术文献补充",
            "strategy": "academic",
        })

    security_match = re.search(
        r"(?:CVE|漏洞|vulnerability|security|exploit|PoC)", query, re.I
    )
    if security_match:
        sub_queries.append({
            "query": f"{query} NVD exploit PoC advisory",
            "intent": "安全数据源补充",
            "strategy": "security",
        })

    finance_match = re.search(
        r"(?:股价|财报|年报|中报|季报|业绩|营收|利润|基金|股票|行情|金融"
        r"|financial|earnings|stock|revenue)", query, re.I
    )
    if finance_match:
        sub_queries.append({
            "query": f"{query} 东方财富 雪球 研报",
            "intent": "金融数据补充",
            "strategy": "finance",
        })

    # anchor：原查询本身永远占一席（唯一保证与用户意图对齐的子查询，
    # 也是 dossier 的 baseline）。模板产出不含原查询文本时补上。
    if len(sub_queries) < num_sub and all(
            sq["query"] != query for sq in sub_queries):
        sub_queries.append({
            "query": query,
            "intent": "综合搜索",
            "strategy": "general",
        })

    return _deduplicate_sub_queries(sub_queries[:num_sub])


def _deduplicate_sub_queries(sub_queries: list[dict[str, str]]) -> list[dict[str, str]]:
    """按「新信息率」去重子查询。

    旧判据（与已有集合 Jaccard>0.6 判重）与扩词目的相反：Jaccard 衡量
    重合度，扩词的价值恰恰是增量。实测（2026-09-20，char 粒度）：
      「{query} 2024 latest update」0.83 —— 杀掉了原查询本身（anchor）；
      「{query} arxiv semantic scholar ...」0.77 —— 杀掉了带 3 个英文
        新词的学术变体；
      「what is {query} and how does it work」套中文实体 0.59 —— 冗余
        壳反而存活。
    判据改为：子查询的新 token（未出现在已有集合）占比 <0.25 判冗余；
    direct/general（=原查询）是 anchor，永不剔除。

    token 粒度：英文按词、中文按双字组。旧实现的中文单字粒度下任意扩展
    都摊薄重合度（0.5-0.59 全在阈值下），判据对中文形同虚设。
    """
    def _tokens(q: str) -> set[str]:
        chars = re.findall(r"[\u4e00-\u9fff]", q.lower())
        words = re.findall(r"[a-zA-Z]+", q.lower())
        return set(words) | {chars[i] + chars[i + 1] for i in range(len(chars) - 1)}

    def _novelty(tokens: set[str], covered: set[str]) -> float:
        if not tokens:
            return 1.0
        return len(tokens - covered) / len(tokens)

    anchor = {"direct", "general"}
    unique: list[dict[str, str]] = []
    covered: set[str] = set()
    for sq in sub_queries:
        toks = _tokens(sq["query"])
        if unique and sq.get("strategy") not in anchor \
                and _novelty(toks, covered) < 0.25:
            continue
        unique.append(sq)
        covered |= toks
    return unique


# 旧名保留给测试与外部 import
decompose_query = expand_query


# ── 证据驱动两跳桥接扩词（借鉴 SAG2 §3.1 句级共现 + 稀缺度激活，零外部依赖）──────
_EN_STOPWORDS = frozenset({
    "on", "in", "at", "to", "of", "by", "as", "is", "be", "or", "an", "it",
    "we", "he", "us", "up", "so", "no", "if", "do", "go",
    "the", "and", "for", "that", "this", "with", "from", "have", "has", "had",
    "are", "was", "were", "been", "being", "will", "would", "could", "should",
    "can", "may", "might", "not", "but", "into", "onto", "over", "under",
    "about", "after", "before", "between", "through", "during", "without",
    "within", "also", "more", "most", "other", "some", "such", "than", "then",
    "them", "they", "their", "there", "these", "those", "when", "where",
    "which", "while", "who", "whom", "what", "how", "why", "all", "any",
    "both", "each", "few", "many", "much", "only", "own", "same", "very",
    "just", "http", "https", "www", "com", "org", "net", "html", "index",
    "uses", "using", "used", "relies", "rely", "based", "created", "create",
})

_ZH_FUNC_SPLIT = re.compile(
    r"(?:宣布|完成|正式|全资|收购|并购|任命|离职|加盟|加入|推出|发布|采用|独家|供应|供货|担任|位于|属于|成为|负责)"
    r"|[的了是在和与为对从被把由给让向于将及等或而也都就但这那个中上下内外之以所其并仍已曾又很更最可会要能想]"
)
_SENT_SPLIT_RE = re.compile(r"[。！？!?\n;；]+")
_EN_TERM_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]{1,}\b")
_ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_SERP_HOST_RE = re.compile(r"(?:baidu\.com/s|sogou\.com/link|bing\.com/search|google\.com/search)", re.I)


def _extract_bridge_terms(text: str) -> list[str]:
    """抽取候选实词（英文术语/缩写 + 中文实词短语），无第三方分词依赖。"""
    if not text:
        return []
    terms: list[str] = []
    for m in _EN_TERM_RE.finditer(text):
        tok = m.group(0).strip(".-_")
        low = tok.lower()
        if len(low) >= 2 and not low.isdigit() and low not in _EN_STOPWORDS:
            terms.append(tok)
    for run in _ZH_RUN_RE.findall(text):
        for seg in _ZH_FUNC_SPLIT.split(run):
            seg = seg.strip()
            if 2 <= len(seg) <= 8:
                terms.append(seg)
            elif len(seg) > 8:
                # 超长连续中文短语不丢弃，抽取首尾 4 字实词片兜底
                terms.append(seg[:4])
                terms.append(seg[-4:])
    return terms


def _term_key(term: str) -> str:
    return term.lower().strip()


def _query_match_units(text: str) -> set[str]:
    """用于计算句级与原问题重合度 g_q(t, d) 的原子单元（英文词 + 中文二元组）。"""
    if not text:
        return set()
    units: set[str] = set()
    for m in _EN_TERM_RE.finditer(text):
        low = m.group(0).strip(".-_").lower()
        if len(low) >= 2 and not low.isdigit() and low not in _EN_STOPWORDS:
            units.add(low)
    for run in _ZH_RUN_RE.findall(text):
        for seg in _ZH_FUNC_SPLIT.split(run):
            if len(seg) >= 2:
                units.add(seg)
                for i in range(len(seg) - 1):
                    units.add(seg[i:i + 2])
    return units


def activate_bridge_terms(
    query: str,
    seed_results: list[dict[str, Any]],
    max_terms: int = 3,
    max_seeds: int = 5,
) -> list[dict[str, Any]]:
    """从首轮高置信种子结果中按 SAG2 公式激活第 2 跳桥接词。

    priority(t) = max_{d in S} w(d) * (1 + log(tf(t, d))) * IDF(t) * (1 + g_q(t, d))
      - w(d) = 0.5 + 0.5 * score(d) / max_score（无分时取 0.5）
      - g_q(t, d) = 包含 t 的句子与原 query 共享词元的 IDF 之和最大值
    """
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
        seeds.append({"text": body, "url": url, "score": score_val})
        if len(seeds) >= max_seeds:
            break

    if not seeds:
        return []

    q_units = _query_match_units(query)
    q_low = query.lower()
    n_docs = len(seeds)
    max_score = max((s["score"] for s in seeds), default=0.0)

    # 统计每个种子的句子、词频与跨种子文档频率
    doc_terms: list[dict[str, int]] = []
    doc_display: dict[str, str] = {}
    doc_sents: list[list[tuple[set[str], set[str]]]] = []
    df: dict[str, int] = {}
    q_df: dict[str, int] = {}

    for s in seeds:
        tf: dict[str, int] = {}
        for term in _extract_bridge_terms(s["text"]):
            k = _term_key(term)
            tf[k] = tf.get(k, 0) + 1
            # 优先保留含大写字母的原样形式（如 Namics / HBM3）
            if k not in doc_display or (any(c.isupper() for c in term) and not any(c.isupper() for c in doc_display[k])):
                doc_display[k] = term
        doc_terms.append(tf)
        for k in tf:
            df[k] = df.get(k, 0) + 1

        sent_pairs: list[tuple[set[str], set[str]]] = []
        seen_q_in_doc: set[str] = set()
        for sent in _SENT_SPLIT_RE.split(s["text"]):
            sent = sent.strip()
            if not sent:
                continue
            st_keys = {_term_key(t) for t in _extract_bridge_terms(sent)}
            su_units = _query_match_units(sent)
            seen_q_in_doc |= (su_units & q_units)
            sent_pairs.append((st_keys, su_units))
        doc_sents.append(sent_pairs)
        for u in seen_q_in_doc:
            q_df[u] = q_df.get(u, 0) + 1

    def _idf(count: int) -> float:
        return math.log((n_docs - count + 0.5) / (count + 0.5) + 1.0)

    best: dict[str, dict[str, Any]] = {}
    for idx, s in enumerate(seeds):
        w_d = 0.5 + 0.5 * (s["score"] / max_score) if max_score > 0 else 0.5
        tf = doc_terms[idx]
        sent_pairs = doc_sents[idx]
        for k, freq in tf.items():
            # 跳过已在原 query 中出现的词
            if k in q_units or k in q_low:
                continue
            idf_t = _idf(df.get(k, 1))
            g_q = 0.0
            for st_keys, su_units in sent_pairs:
                if k in st_keys:
                    overlap = su_units & q_units
                    if overlap:
                        g_q = max(g_q, sum(_idf(q_df.get(u, 1)) for u in overlap))
            prio = w_d * (1.0 + math.log(freq)) * idf_t * (1.0 + g_q)
            prev = best.get(k)
            if prev is None or prio > prev["priority"]:
                best[k] = {
                    "term": doc_display.get(k, k),
                    "priority": round(prio, 4),
                    "cooccur": round(g_q, 4),
                    "seed_url": s["url"],
                }

    ranked = sorted(
        best.values(),
        key=lambda x: (x["priority"], x["cooccur"], len(x["term"])),
        reverse=True,
    )
    return ranked[:max_terms]


def build_bridge_sub_queries(
    query: str,
    seed_results: list[dict[str, Any]],
    max_sub: int = 2,
    existing_queries: set[str] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """基于首轮种子证据生成第 2 跳桥接子查询（零模型、有界防单飞）。"""
    activated = activate_bridge_terms(query, seed_results, max_terms=max_sub + 2)
    if not activated:
        return [], []

    # 取原查询中最具信息量的锚点短语（防止桥接词单飞导致主题漂移）
    q_terms = _extract_bridge_terms(query)
    anchor_parts: list[str] = []
    seen_a: set[str] = set()
    for t in sorted(q_terms, key=len, reverse=True):
        k = _term_key(t)
        if k not in seen_a:
            seen_a.add(k)
            anchor_parts.append(t)
        if len(anchor_parts) >= 2:
            break
    anchor = " ".join(anchor_parts) if anchor_parts else query.strip()[:24]

    existing = {q.strip().lower() for q in (existing_queries or set())}
    existing.add(query.strip().lower())

    candidates: list[dict[str, str]] = []
    term_by_query: dict[str, dict[str, Any]] = {}
    for item in activated:
        term = item["term"]
        sub_q = f"{anchor} {term}".strip()
        if sub_q.lower() in existing:
            continue
        existing.add(sub_q.lower())
        candidates.append({
            "query": sub_q,
            "intent": f"证据链两跳扩展：{term}",
            "strategy": "bridge_hop",
        })
        term_by_query[sub_q] = item
        if len(candidates) >= max_sub:
            break

    deduped = _deduplicate_sub_queries(candidates)[:max_sub]
    used_terms = [term_by_query[sq["query"]] for sq in deduped if sq["query"] in term_by_query]
    return deduped, used_terms
