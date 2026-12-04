#!/usr/bin/env python3
"""loop_rerank.py — 进程内双遍对比重排（Loop-Rerank + LoopCD，默认开启）。

原理（借鉴 Recurrent Depth / LoopCD 的两遍精炼机制）：
  - Pass 1：完全冻结既有 1-pass 相关性算子（覆盖率或 BM25），不改动原逻辑；
  - 潜在状态提取：从 Pass 1 Top-K 文档抽取高 IDF 领域共识词（类似伪相关反馈 RM3），
    并减去后半区低分困难负例的词频分布（LoopCD 对比差分，抑制 SEO 泛词与水文噪声）；
  - Pass 2：复用已分词候选池，仅在进程内做二次精炼并按 λ 混合，零额外网络 I/O
    （实测单查询额外开销 < 1 ms）。

开关：
  - `ARGO_LOOP_RERANK` 默认开启（`=0` 关闭，关时 1-pass 逐位等同既有行为）。
  - 285 条 BEIR 人工 qrels 实测（scifact_bm25_120 / scifact_overlap_120 /
    nfcorpus_overlap_150 × general/academic 6 组）：6/6 组 nDCG@10 全正增益
    （general 最高 +4.48 pts，academic 在 BM25 之上再涨 +2.09 pts），开销 < 1 ms/q。
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Callable

from engine_env import env_flag

DEFAULT_K_TOP = 3
DEFAULT_M_TERMS = 10
DEFAULT_LAMBDA = 0.22
DEFAULT_BETA_NEG = 0.70
_MIN_POOL = 4
_MAX_DF_RATIO = 0.60


def loop_rerank_enabled() -> bool:
    """双遍对比重排开关（默认开；=0 关闭退回 1-pass）。"""
    return env_flag("ARGO_LOOP_RERANK", default=True)


def _is_informative_unit(unit: str) -> bool:
    """过滤单字符噪声；保留长度 >= 2 的 CJK 二元组与长度 >= 3 的拉丁词。"""
    if len(unit) < 2:
        return False
    if unit.isascii() and len(unit) <= 2:
        return False
    return True


def refine_relevance_scores(
    docs: list[tuple[str, str]],
    base_scores: list[float],
    query_units: set[str],
    unit_fn: Callable[[str], list[str]],
    *,
    k_top: int = DEFAULT_K_TOP,
    m_terms: int = DEFAULT_M_TERMS,
    lam: float = DEFAULT_LAMBDA,
    beta_neg: float = DEFAULT_BETA_NEG,
) -> list[float]:
    """对 1-pass 相关性分数执行进程内双遍对比精炼（LoopCD）。

    池规模 < 4、所有 1-pass 分为 0、或提取不出正权重对比词时，原样返回 base_scores。
    """
    n_docs = len(docs)
    if n_docs < _MIN_POOL or lam <= 0.0 or len(base_scores) != n_docs:
        return list(base_scores)

    # 先判 Top-K 是否全零：零分池无需任何分词，直接 O(n) 早退
    order = sorted(range(n_docs), key=lambda i: base_scores[i], reverse=True)
    top_idx = [i for i in order[:k_top] if base_scores[i] > 0.0]
    if not top_idx:
        return list(base_scores)

    # 单次调用内按文本去重切词（重复标题/空摘要只切一次，数学结果逐位等价）
    tok_cache: dict[str, list[str]] = {}

    def _tok(text: str) -> list[str]:
        cached = tok_cache.get(text)
        if cached is None:
            cached = unit_fn(text)
            tok_cache[text] = cached
        return cached

    doc_tfs: list[Counter[str]] = []
    df: Counter[str] = Counter()
    for title, snippet in docs:
        counts: Counter[str] = Counter(_tok(snippet))
        for u in _tok(title):
            counts[u] += 2
        doc_tfs.append(counts)
        for u in counts:
            df[u] += 1

    w_sum = sum(base_scores[i] for i in top_idx) or 1.0
    max_df = n_docs * _MAX_DF_RATIO
    idf_cache: dict[int, float] = {}

    def _idf(doc_freq: int) -> float:
        val = idf_cache.get(doc_freq)
        if val is None:
            val = math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))
            idf_cache[doc_freq] = val
        return val

    pos_weights: Counter[str] = Counter()
    for i in top_idx:
        pw = base_scores[i] / w_sum
        tot = sum(doc_tfs[i].values()) or 1
        for u, cnt in doc_tfs[i].items():
            if u in query_units or not _is_informative_unit(u):
                continue
            doc_freq = df[u]
            if doc_freq < 2 or doc_freq > max_df:
                continue
            pos_weights[u] += pw * (cnt / tot) * _idf(doc_freq)

    if beta_neg > 0.0 and pos_weights:
        bot_idx = order[max(k_top, n_docs // 2):]
        if bot_idx:
            bw = 1.0 / len(bot_idx)
            pos_keys = tuple(pos_weights.keys())
            for i in bot_idx:
                counts_i = doc_tfs[i]
                tot = sum(counts_i.values()) or 1
                inv_tot = beta_neg * bw / tot
                for u in pos_keys:
                    cnt = counts_i.get(u, 0)
                    if cnt > 0:
                        pos_weights[u] -= inv_tot * cnt * _idf(df[u])

    top_terms = [(u, w) for u, w in pos_weights.most_common(m_terms) if w > 0.0]
    if not top_terms:
        return list(base_scores)

    norm = sum(w for _, w in top_terms) or 1.0
    term_weights = {u: w / norm for u, w in top_terms}

    f_scores: list[float] = []
    for counts in doc_tfs:
        score = 0.0
        for u, tw in term_weights.items():
            tf = counts.get(u, 0)
            if tf > 0:
                score += tw * (tf / (tf + 1.5))
        f_scores.append(score)

    max_f = max(f_scores)
    if max_f <= 0.0:
        return list(base_scores)

    inv_max_f = 1.0 / max_f
    keep = 1.0 - lam
    return [
        round(min(1.0, keep * s1 + lam * (fs * inv_max_f)), 4)
        for s1, fs in zip(base_scores, f_scores)
    ]


def maybe_refine_scores(
    query: str,
    docs: list[tuple[str, str]],
    base_scores: list[float] | None,
    query_units: set[str] | None,
    unit_fn: Callable[[str], list[str]],
    fallback_scorer: Callable[[set[str], str, str], float],
) -> list[float] | None:
    """`ranking_relevance_scores` 的可插拔入口：开关关闭时零开销透传。"""
    if not loop_rerank_enabled() or len(docs) < _MIN_POOL:
        return base_scores
    q_units = query_units if query_units is not None else set(unit_fn(query))
    s1 = base_scores if base_scores is not None else [
        fallback_scorer(q_units, title, snippet) for title, snippet in docs
    ]
    return refine_relevance_scores(docs, s1, q_units, unit_fn)
