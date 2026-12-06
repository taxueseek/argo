#!/usr/bin/env python3
"""cache_similarity.py — 缓存侧的查询归一化与近重复判定（2026-10-16 从 cache.py 拆出）"""
from __future__ import annotations
import functools, re
__all__ = ["normalize_query", "query_similarity", "split_qualifiers", "is_freshness_sensitive_query", "FRESHNESS_QUERY_RE"]
@functools.lru_cache(maxsize=4096)
def normalize_query(query: str) -> str:
    """缓存键用查询归一化：折叠空白、全半角空格、两端 trim、小写英文字母。"""
    if not query: return ""
    q = query.replace("\u3000", " ").strip(); q = re.sub(r"\s+", " ", q); return q.casefold()
_NGRAM_N = 3
_MINHASH_PERM = 8  # 置换数（越多越准，越少越快；8 对查询级足够）
def _ngrams(s: str, n: int = _NGRAM_N) -> set[str]:
    s = re.sub(r"\s+", "", s)
    return {s[i:i + n] for i in range(max(len(s) - n + 1, 1))}
def _hash_token(t: str, seed: int) -> int:
    h = seed * 1315423911
    for c in t: h = (h ^ ord(c)) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
    return h
@functools.lru_cache(maxsize=8192)
def _signature(s: str) -> tuple[int, ...]:
    grams = _ngrams(s)
    if not grams: return ()
    return tuple(min(_hash_token(t, seed) for t in grams) for seed in range(_MINHASH_PERM))
def query_similarity(q1: str, q2: str) -> float:
    """两查询的字符 n-gram minhash 近似 Jaccard 相似度（0-1）。"""
    a = _signature(q1); b = _signature(q2)
    if not a or not b: return 0.0
    hits = sum(1 for x, y in zip(a, b) if x == y); return hits / _MINHASH_PERM
_QUALIFIER_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]*:[A-Za-z0-9_*.+-]+")
def split_qualifiers(query: str) -> tuple[frozenset[str], str]:
    """把查询拆成（限定符集合，载荷）。"""
    text = query or ""; quals = frozenset(q.lower() for q in _QUALIFIER_RE.findall(text)); payload = re.sub(r"\s+", " ", _QUALIFIER_RE.sub(" ", text)).strip(); return quals, payload
FRESHNESS_QUERY_RE = None
def is_freshness_sensitive_query(query: str) -> bool:
    """检测查询是否时效敏感（今日/实时/盘中/快讯等）。"""
    global FRESHNESS_QUERY_RE
    if FRESHNESS_QUERY_RE is None: FRESHNESS_QUERY_RE = re.compile(r"(今日|今天|昨晚|昨夜|本周|本月|实时|即时|最新|刚刚|" r"盘中|盘前|盘后|快讯|直播|热点新闻|头条|" r"today|tonight|breaking|live\s*update|just\s*now|" r"right\s*now|this\s*(morning|week|month))", re.I)
    return bool(FRESHNESS_QUERY_RE.search(query or ""))
