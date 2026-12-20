# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Query normalization, 8-lane MinHash signature, and near-duplicate query similarity."""
from __future__ import annotations

import functools
import re
import zlib

__all__ = [
    "MINHASH_PERM",
    "NGRAM_N",
    "FRESHNESS_QUERY_RE",
    "normalize_query",
    "minhash_signature",
    "minhash_signature_k",
    "query_similarity",
    "split_qualifiers",
    "is_freshness_sensitive_query",
]

NGRAM_N = 3
MINHASH_PERM = 8

_WS_RE = re.compile(r"\s+")
_QUALIFIER_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]*:[A-Za-z0-9_*.+-]+")
FRESHNESS_QUERY_RE = re.compile(
    r"(今日|今天|昨晚|昨夜|本周|本月|实时|即时|最新|刚刚|"
    r"盘中|盘前|盘后|快讯|直播|热点新闻|头条|"
    r"today|tonight|breaking|live\s*update|just\s*now|"
    r"right\s*now|this\s*(morning|week|month))",
    re.I,
)


@functools.lru_cache(maxsize=4096)
def normalize_query(query: str) -> str:
    """Fold whitespace (including full-width spaces), trim, and casefold."""
    if not query:
        return ""
    q = query.replace("\u3000", " ").strip()
    q = _WS_RE.sub(" ", q)
    return q.casefold()


def _ngrams(s: str, n: int = NGRAM_N) -> set[str]:
    s = _WS_RE.sub("", s)
    end = len(s) - n + 1
    if end <= 1:
        return {s[:n]}
    return {s[i : i + n] for i in range(end)}


def _hash_token(t: str, seed: int) -> int:
    h = seed * 1315423911
    if len(t) == 3:
        h = (h ^ ord(t[0])) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
        h = (h ^ ord(t[1])) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
        return (h ^ ord(t[2])) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
    for c in t:
        h = (h ^ ord(c)) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
    return h


_AFFINE_A = (
    0x9E3779B1, 0x85EBCA77, 0xC2B2AE3D, 0x27D4EB2F,
    0x165667B1, 0xD3A2646C, 0xFD7046C5, 0xB55A4F09,
    0x2C1B3C6D, 0x297A2D39, 0x7FEB352D, 0x846CA68B,
    0x45D9F3B,  0x119DE1F3, 0x5BF03635, 0x6C8E9CF5,
    0xA5A3564D, 0x3C6EF372, 0xBB67AE85, 0x510E527F,
    0x9B05688C, 0x1F83D9AB, 0x5BE0CD19, 0xA54FF53A,
    0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5,
    0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
)


@functools.lru_cache(maxsize=8192)
def minhash_signature_k(s: str, perms: int = 16) -> tuple[int, ...]:
    """Compute a fast configurable-lane MinHash signature via C-speed CRC32 + affine permutations."""
    k = max(1, int(perms))
    if k == MINHASH_PERM:
        return minhash_signature(s)
    grams = _ngrams(s)
    if not grams:
        return ()
    base_hashes = [zlib.crc32(g.encode("utf-8")) for g in grams]
    out: list[int] = []
    for seed in range(k):
        a = _AFFINE_A[seed % len(_AFFINE_A)] | 1
        b = ((seed + 1) * 0x27D4EB2D) & 0xFFFFFFFF
        out.append(min(((a * h + b) & 0xFFFFFFFF) for h in base_hashes))
    return tuple(out)


@functools.lru_cache(maxsize=8192)
def minhash_signature(s: str) -> tuple[int, ...]:
    """Compute an 8-lane character n-gram MinHash signature (cache-calibrated)."""
    grams = _ngrams(s)
    if not grams:
        return ()
    return tuple(min(_hash_token(t, seed) for t in grams) for seed in range(MINHASH_PERM))


def query_similarity(q1: str, q2: str) -> float:
    """Approximate Jaccard similarity in [0.0, 1.0] via 8-lane MinHash."""
    a = minhash_signature(q1)
    b = minhash_signature(q2)
    if not a or not b:
        return 0.0
    hits = (
        (a[0] == b[0]) + (a[1] == b[1]) + (a[2] == b[2]) + (a[3] == b[3])
        + (a[4] == b[4]) + (a[5] == b[5]) + (a[6] == b[6]) + (a[7] == b[7])
    )
    return hits / MINHASH_PERM


def split_qualifiers(query: str) -> tuple[frozenset[str], str]:
    """Split a query into (qualifiers_set, remaining_payload)."""
    text = query or ""
    quals = frozenset(q.lower() for q in _QUALIFIER_RE.findall(text))
    payload = _WS_RE.sub(" ", _QUALIFIER_RE.sub(" ", text)).strip()
    return quals, payload


def is_freshness_sensitive_query(query: str) -> bool:
    """Detect freshness-sensitive queries (today/breaking/live/etc.)."""
    return bool(FRESHNESS_QUERY_RE.search(query or ""))
