# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Low-level text, tokenization, MinHash, SimHash, and URL canonicalization primitives."""
from __future__ import annotations

from .cjk_tokens import CJK_RE, MIN_CJK, SIGNAL_RE, cjk_ngrams, cjk_term_grams, signal_tokens
from .similarity import (
    FRESHNESS_QUERY_RE,
    MINHASH_PERM,
    NGRAM_N,
    is_freshness_sensitive_query,
    minhash_signature,
    minhash_signature_k,
    normalize_query,
    query_similarity,
    split_qualifiers,
)
from .text_fingerprint import (
    hamming64,
    jaccard_similarity,
    normalize_title_suffix,
    simhash64,
    tokenize_cjk_latin,
)
from .url_canon import TRACKING_PARAMS, canonical_url, is_tracking_param

__all__ = [
    "CJK_RE",
    "MIN_CJK",
    "SIGNAL_RE",
    "cjk_ngrams",
    "cjk_term_grams",
    "signal_tokens",
    "FRESHNESS_QUERY_RE",
    "MINHASH_PERM",
    "NGRAM_N",
    "is_freshness_sensitive_query",
    "minhash_signature",
    "minhash_signature_k",
    "normalize_query",
    "query_similarity",
    "split_qualifiers",
    "hamming64",
    "jaccard_similarity",
    "normalize_title_suffix",
    "simhash64",
    "tokenize_cjk_latin",
    "TRACKING_PARAMS",
    "canonical_url",
    "is_tracking_param",
]
