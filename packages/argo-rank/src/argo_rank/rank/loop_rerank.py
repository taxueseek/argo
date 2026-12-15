# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""In-process two-pass contrastive reranking (Loop-Rerank + LoopCD, zero LLM)."""
from __future__ import annotations

import math
from collections import Counter
from typing import Callable, Sequence

__all__ = [
    "DEFAULT_K_TOP",
    "DEFAULT_M_TERMS",
    "DEFAULT_LAMBDA",
    "DEFAULT_BETA_NEG",
    "refine_relevance_scores",
]

DEFAULT_K_TOP = 3
DEFAULT_M_TERMS = 10
DEFAULT_LAMBDA = 0.22
DEFAULT_BETA_NEG = 0.70
_MIN_POOL = 4
_MAX_DF_RATIO = 0.60


def _is_informative_unit(unit: str) -> bool:
    if len(unit) < 2:
        return False
    if unit.isascii() and len(unit) <= 2:
        return False
    return True


def refine_relevance_scores(
    docs: Sequence[tuple[str, str]],
    base_scores: Sequence[float],
    query_units: set[str],
    unit_fn: Callable[[str], list[str]],
    *,
    k_top: int = DEFAULT_K_TOP,
    m_terms: int = DEFAULT_M_TERMS,
    lam: float = DEFAULT_LAMBDA,
    beta_neg: float = DEFAULT_BETA_NEG,
) -> list[float]:
    """Refine 1-pass relevance scores with in-process two-pass contrastive distillation (LoopCD).

    Extracts discriminative expansion terms from top-k pseudo-relevant documents,
    subtracts term weights from the bottom half (contrastive negative feedback),
    and blends normalized second-pass BM25-saturated scores back into base_scores.
    """
    n_docs = len(docs)
    if n_docs < _MIN_POOL or lam <= 0.0 or len(base_scores) != n_docs:
        return list(base_scores)
    order = sorted(range(n_docs), key=lambda i: base_scores[i], reverse=True)
    top_idx = [i for i in order[:k_top] if base_scores[i] > 0.0]
    if not top_idx:
        return list(base_scores)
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
        bot_idx = order[max(k_top, n_docs // 2) :]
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
