# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""First-pass relevance, completeness, and anti-SEO / source-side penalty signals (pure stdlib)."""
from __future__ import annotations

import math
import operator
import re
from collections import Counter, OrderedDict
from functools import lru_cache
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

_EQ = operator.eq

from ..primitives.similarity import minhash_signature_k
from ..primitives.text_fingerprint import tokenize_cjk_latin

__all__ = [
    "CJK_STOPCHARS",
    "STUFFING_DENSITY_THRESHOLD",
    "STUFFING_DENSITY_FLOOR",
    "STUFFING_MIN_UNITS",
    "COMPLETENESS_IDEAL_TITLE_CHARS",
    "relevance_units",
    "keyword_density",
    "stuffing_density_penalty",
    "title_stuffing_penalty",
    "relevance_and_penalty",
    "score_relevance",
    "bm25_relevance_scores",
    "apply_bm25_relevance",
    "title_quality_term",
    "score_completeness",
    "host_of",
    "domain_concentration_penalty",
    "cross_domain_homogeneity_penalty",
    "upstream_score_boost",
]

CJK_STOPCHARS: frozenset[str] = frozenset(
    "的了是和与或在有为被把对从到就都也还很更最之其此这那一个"
    "个们我你他她它上下中里外前后时和及等所可能够会要"
    "怎幺么样如选哪个多少何呢吗吧啊哦呀嘛"
)

_LOW_SPECIFICITY_CHARS = frozenset(
    "官方面格价推荐怎么选择多少最新实测指南教程对比分析报告规模市场评测网载招岗哪何用行全别样书字"
)
_LOW_SPECIFICITY_WORDS = frozenset({
    "best", "guide", "review", "reviews", "price", "pricing", "tutorial",
    "official", "vs", "comparison", "download", "free", "salary", "hiring", "cost",
})

STUFFING_DENSITY_THRESHOLD = 0.22
STUFFING_DENSITY_FLOOR = 0.35
STUFFING_MIN_UNITS = 20
_KW_STREAM_MIN_SPACES = 2

DEFAULT_BM25_K1 = 1.5
DEFAULT_BM25_B = 0.0
DEFAULT_BM25F_TITLE_WEIGHT = 3.0
DEFAULT_BM25F_SNIPPET_WEIGHT = 1.0

COMPLETENESS_IDEAL_TITLE_CHARS = (8, 40)
_TITLE_SEP_RE = re.compile(r"[，,、|｜;；【】\[\]]")
_STRUCTURE_MARK_RE = re.compile(
    r"(?:^|\n)\s*(?:\d+[.、)]|[一二三四五六七八九十][.、)]|[-*•])"
    r"|(?:是指|定义为|包括|分为|例如|比如|综上|因此|however|defined as|such as)",
    re.I,
)
_PUNCT_RE = re.compile(r"[。，、！？；：,.!?;:]")


@lru_cache(maxsize=2048)
def _units_frozen(low: str) -> tuple[str, ...]:
    return tuple(tokenize_cjk_latin(low, stopwords=CJK_STOPCHARS, keep_single_cjk=True))


def relevance_units(text: str) -> list[str]:
    """Ordered relevance comparison units: stopchar-filtered CJK 2-grams + lowercase Latin/alnum words."""
    return list(_units_frozen((text or "").lower()))


def _is_low_specificity_unit(u: str) -> bool:
    if u in _LOW_SPECIFICITY_WORDS:
        return True
    if u.isdigit() and len(u) == 4 and (u.startswith("19") or u.startswith("20")):
        return True
    if len(u) >= 2 and all(c in _LOW_SPECIFICITY_CHARS for c in u):
        return True
    return False


def _coverage(units: set[str], title: str, snippet: str) -> tuple[float, float]:
    if not units:
        return 0.0, 0.0
    t_units = set(_units_frozen((title or "").lower()))
    s_units = set(_units_frozen((snippet or "").lower()))
    anchors = {u for u in units if not _is_low_specificity_unit(u)}
    if not anchors or len(anchors) == len(units):
        t_cov = len(units & t_units) / len(units)
        s_cov = len(units & s_units) / len(units)
        return t_cov, s_cov
    w_anchor = 1.0
    w_mod = 0.35
    total_w = len(anchors) * w_anchor + (len(units) - len(anchors)) * w_mod
    mods = units - anchors

    def _calc(doc_set: set[str]) -> float:
        a_hits = len(anchors & doc_set)
        m_hits = len(mods & doc_set)
        cov = (a_hits * w_anchor + m_hits * w_mod) / total_w
        if a_hits == 0:
            cov *= 0.25
        return min(1.0, cov)

    return _calc(t_units), _calc(s_units)


def keyword_density(
    text: str,
    units: set[str],
    doc_units: Sequence[str] | None = None,
) -> float:
    """Query term density in [0.0, 1.0]."""
    if not units or not text:
        return 0.0
    du = doc_units if doc_units is not None else _units_frozen((text or "").lower())
    if not du:
        return 0.0
    hits = sum(1 for u in du if u in units)
    return hits / len(du)


def _looks_like_keyword_stream(snippet: str) -> bool:
    if not snippet:
        return False
    if _PUNCT_RE.search(snippet):
        return False
    return snippet.count(" ") + snippet.count("　") >= _KW_STREAM_MIN_SPACES


def stuffing_density_penalty(
    title: str,
    snippet: str,
    units: set[str],
    *,
    unit_fn=None,
) -> float:
    """Multiplicative keyword-stuffing density discount in [STUFFING_DENSITY_FLOOR, 1.0]."""
    if not units or not (title or snippet):
        return 1.0
    if unit_fn is not None:
        t_u = unit_fn(title or "")
        s_u = unit_fn(snippet) if snippet else ()
    else:
        t_u = _units_frozen((title or "").lower())
        s_u = _units_frozen((snippet or "").lower()) if snippet else ()
    total_len = len(t_u) + len(s_u)
    if total_len < STUFFING_MIN_UNITS:
        return 1.0
    if _looks_like_keyword_stream(snippet or ""):
        return 1.0
    hits = sum(1 for u in t_u if u in units) + sum(1 for u in s_u if u in units)
    density = hits / total_len
    if density < STUFFING_DENSITY_THRESHOLD:
        return 1.0
    span = 0.60 - STUFFING_DENSITY_THRESHOLD
    severity = min(1.0, (density - STUFFING_DENSITY_THRESHOLD) / span)
    return round(1.0 - (1.0 - STUFFING_DENSITY_FLOOR) * severity, 4)


def title_stuffing_penalty(title: str, units: set[str]) -> float:
    """Multiplicative penalty when query units are repeated excessively in the title."""
    if not units or not title:
        return 1.0
    t_units = _units_frozen(title.lower())
    if not t_units:
        return 1.0
    hits = sum(1 for u in t_units if u in units)
    if hits <= len(units):
        return 1.0
    excess = hits / max(len(units), 1)
    return round(max(0.35, 1.0 - 0.30 * (excess - 1.0)), 4)


def relevance_and_penalty(query_units: set[str], title: str, snippet: str) -> tuple[float, float]:
    """Compute (coverage_score, stuffing_penalty) in a single pass."""
    if not query_units:
        return 0.5, 1.0
    t_cov, s_cov = _coverage(query_units, title, snippet)
    raw = 0.65 * t_cov + 0.35 * s_cov
    penalty = min(
        title_stuffing_penalty(title, query_units),
        stuffing_density_penalty(title, snippet, query_units),
    )
    return round(min(1.0, raw * penalty), 4), penalty


def score_relevance(query_units: set[str], title: str, snippet: str) -> float:
    """First-pass lexical coverage relevance with anti-stuffing discount."""
    return relevance_and_penalty(query_units, title, snippet)[0]


def bm25_relevance_scores(
    query: str,
    docs: Sequence[tuple[str, str]],
    *,
    query_units: set[str] | None = None,
    k1: float = DEFAULT_BM25_K1,
    b: float = DEFAULT_BM25_B,
    title_weight: float = DEFAULT_BM25F_TITLE_WEIGHT,
    snippet_weight: float = DEFAULT_BM25F_SNIPPET_WEIGHT,
) -> list[float]:
    """Zero-copy field-weighted BM25F relevance normalized to [0.0, 1.0]."""
    n_docs = len(docs)
    if n_docs == 0:
        return []
    units = query_units if query_units is not None else set(_units_frozen((query or "").lower()))
    if not units:
        return [0.0] * n_docs
    doc_tfs: list[dict[str, float]] = []
    doc_lens: list[float] = []
    df: dict[str, int] = {}
    for title, snippet in docs:
        t_u = _units_frozen((title or "").lower())
        s_u = _units_frozen((snippet or "").lower())
        dl = len(t_u) * title_weight + len(s_u) * snippet_weight
        doc_lens.append(dl)
        tf: dict[str, float] = {}
        for u in t_u:
            if u in units:
                tf[u] = tf.get(u, 0.0) + title_weight
        for u in s_u:
            if u in units:
                tf[u] = tf.get(u, 0.0) + snippet_weight
        for u in tf:
            df[u] = df.get(u, 0) + 1
        doc_tfs.append(tf)
    avgdl = sum(doc_lens) / n_docs
    if avgdl <= 0 or not df:
        return [0.0] * n_docs
    idf = {u: math.log(1.0 + (n_docs - n + 0.5) / (n + 0.5)) for u, n in df.items()}
    raw: list[float] = []
    for tf, dl in zip(doc_tfs, doc_lens):
        if not tf:
            raw.append(0.0)
            continue
        score = 0.0
        norm_base = k1 * (1.0 - b + b * dl / avgdl)
        for u, f in tf.items():
            w = idf.get(u)
            if w:
                score += w * (f * (k1 + 1.0)) / (f + norm_base)
        raw.append(score)
    peak = max(raw) if raw else 0.0
    if peak <= 0:
        return [0.0] * n_docs
    return [round(s / peak, 4) for s in raw]


def apply_bm25_relevance(
    query: str,
    docs: Sequence[tuple[str, str]],
    *,
    query_units: set[str] | None = None,
    weight: float = 0.6,
    k1: float = DEFAULT_BM25_K1,
    b: float = DEFAULT_BM25_B,
) -> list[float]:
    """Blend BM25F and coverage relevance; both honor anti-stuffing and Anchor Gate."""
    q_units = set(query_units) if query_units is not None else set(_units_frozen((query or "").lower()))
    scored = [relevance_and_penalty(q_units, t, s) for t, s in docs]
    from_coverage = [c for c, _p in scored]
    if weight <= 0:
        return from_coverage
    bm = bm25_relevance_scores(query, docs, query_units=q_units, k1=k1, b=b)
    if not any(v > 0 for v in bm):
        return from_coverage
    w = max(0.0, min(1.0, weight))
    anchors = {u for u in q_units if not _is_low_specificity_unit(u)}
    out: list[float] = []
    for (t, s), (c, pen), bm_val in zip(docs, scored, bm):
        if bm_val > 0:
            if anchors:
                t_u = _units_frozen((t or "").lower())
                s_u = _units_frozen((s or "").lower())
                if not any(u in anchors for u in t_u) and not any(u in anchors for u in s_u):
                    pen *= 0.25
            bm_val *= pen
        out.append(round(min(1.0, (1.0 - w) * c + w * bm_val), 4))
    return out


def title_quality_term(title: str) -> float:
    """Title quality score in [0.0, 1.0] (ideal length x separator stuffing discount)."""
    t = (title or "").strip()
    if not t:
        return 0.0
    tlen = len(t)
    lo, hi = COMPLETENESS_IDEAL_TITLE_CHARS
    if tlen < lo:
        length_term = tlen / lo
    elif tlen <= hi:
        length_term = 1.0
    else:
        length_term = max(0.2, 1.0 - 0.2 * ((tlen - hi) / 10.0))
    segs = len([s for s in _TITLE_SEP_RE.split(t) if s.strip()])
    sep_term = 1.0 if segs <= 2 else max(0.5, 1.0 - 0.12 * (segs - 2))
    return max(0.2, length_term * sep_term)


_ASCII_NON_ALNUM_RE = re.compile(r"[^0-9A-Za-z]+")
_ASCII_NON_DIGIT_RE = re.compile(r"[^0-9]+")


@lru_cache(maxsize=2048)
def score_completeness(title: str, snippet: str) -> float:
    """QSDM-style information/noise completeness score in [0.0, 1.0]."""
    s = snippet or ""
    title_term = title_quality_term(title)
    stripped = "".join(s.split())
    if not stripped:
        density_term = 0.0
        digit_term = 0.0
        struct_term = 0.0
    else:
        n_chars = len(stripped)
        if stripped.isascii():
            substantive = len(_ASCII_NON_ALNUM_RE.sub("", stripped))
            digits = len(_ASCII_NON_DIGIT_RE.sub("", stripped))
        else:
            substantive = sum(1 for c in stripped if c.isalnum())
            digits = sum(1 for c in stripped if c.isdigit())
        density_term = substantive / n_chars
        dr = digits / n_chars
        if dr == 0:
            digit_term = 0.35
        elif dr <= 0.15:
            digit_term = 1.0
        elif dr <= 0.30:
            digit_term = 0.7
        else:
            digit_term = 0.4
        struct_term = 1.0 if _STRUCTURE_MARK_RE.search(s) else 0.4
    return round(min(1.0, 0.35 * title_term + 0.30 * density_term + 0.20 * digit_term + 0.15 * struct_term), 4)


@lru_cache(maxsize=4096)
def host_of(url: str) -> str:
    """Return normalized lowercase host with leading 'www.' folded."""
    if not url:
        return ""
    sep = url.find("://")
    if sep > 0 and "[" not in url:
        scheme = url[:sep]
        if scheme[0].isalpha() and all(c.isalnum() or c in "+-." for c in scheme):
            rest = url[sep + 3 :]
            end = len(rest)
            for delim in ("/", "?", "#"):
                pos = rest.find(delim)
                if pos != -1 and pos < end:
                    end = pos
            netloc = rest[:end]
            if "@" in netloc:
                netloc = netloc.rsplit("@", 1)[1]
            host = netloc.lower().split(":", 1)[0]
            return host[4:] if host.startswith("www.") else host
    try:
        netloc = urlparse(url).netloc
        if "@" in netloc:
            netloc = netloc.rsplit("@", 1)[1]
        host = netloc.lower().split(":", 1)[0]
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


_DOMAIN_PENALTY_CACHE: OrderedDict[tuple[str, ...], dict[str, float]] = OrderedDict()
_DOMAIN_PENALTY_CACHE_MAX = 128


def domain_concentration_penalty(results: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """Discount factor (<=1.0) per host when a single host exceeds 50% of a multi-host pool."""
    if not results:
        return {}
    cache_key = tuple(str(r.get("url") or "") for r in results if isinstance(r, Mapping))
    if not cache_key:
        return {}
    cached = _DOMAIN_PENALTY_CACHE.get(cache_key)
    if cached is not None:
        _DOMAIN_PENALTY_CACHE.move_to_end(cache_key)
        return cached
    counts: Counter[str] = Counter()
    for url in cache_key:
        host = host_of(url)
        if host:
            counts[host] += 1
    total = sum(counts.values())
    if total < 3 or len(counts) <= 1:
        penalty: dict[str, float] = {}
    else:
        penalty = {}
        for host, n in counts.items():
            share = n / total
            if share > 0.5:
                penalty[host] = round(1.0 - 0.25 * (share - 0.5) / 0.5, 4)
    if len(_DOMAIN_PENALTY_CACHE) >= _DOMAIN_PENALTY_CACHE_MAX:
        _DOMAIN_PENALTY_CACHE.popitem(last=False)
    _DOMAIN_PENALTY_CACHE[cache_key] = penalty
    return penalty


def cross_domain_homogeneity_penalty(
    results: Sequence[Mapping[str, Any]],
    similarity_threshold: float = 0.82,
    min_cluster: int = 3,
    *,
    perms: int = 16,
) -> dict[str, float]:
    """Discount factor in [0.45, 1.0] per URL for syndicated homogeneous clusters across >=2 hosts."""
    if not results:
        return {}
    try:
        similarity_threshold = float(similarity_threshold)
        min_cluster = int(min_cluster)
    except (TypeError, ValueError):
        return {}
    if not (0.0 < similarity_threshold <= 1.0) or min_cluster < 2:
        return {}
    k = max(8, int(perms))
    rows: list[tuple[str, tuple[int, ...], str]] = []
    for r in results:
        if not isinstance(r, Mapping):
            continue
        host = host_of(str(r.get("url") or ""))
        title = str(r.get("title") or "")
        snippet = str(r.get("snippet") or "")
        sig_text = f"{title} {snippet}".strip()
        if not host or len(sig_text) < 40:
            continue
        mh = minhash_signature_k(sig_text, k)
        if mh:
            rows.append((host, mh, str(r.get("url") or "")))
    n = len(rows)
    if n < min_cluster:
        return {}
    min_hits = math.ceil(similarity_threshold * k - 1e-12)
    index_slots = max(1, min(k, k - min_hits + 1))
    buckets: list[dict[int, list[int]]] = [{} for _ in range(index_slots)]
    for idx, (_, mh, _) in enumerate(rows):
        for s in range(index_slots):
            buckets[s].setdefault(mh[s], []).append(idx)
    mates = [0] * n
    for i in range(n):
        host_i, mh_i, _ = rows[i]
        cands: set[int] = set()
        for s in range(index_slots):
            for j in buckets[s][mh_i[s]]:
                if j > i:
                    cands.add(j)
        for j in cands:
            if rows[j][0] == host_i:
                continue
            mh_j = rows[j][1]
            if sum(map(_EQ, mh_i, mh_j)) >= min_hits:
                mates[i] += 1
                mates[j] += 1
    penalty: dict[str, float] = {}
    for i, (_, _, aurl) in enumerate(rows):
        if mates[i] + 1 < min_cluster:
            continue
        severity = min(1.0, (mates[i] + 1 - min_cluster) / float(max(min_cluster, 1)))
        penalty[aurl] = round(1.0 - 0.55 * severity, 4)
    return penalty


def upstream_score_boost(row: Mapping[str, Any]) -> float:
    """Small bounded boost (<= 0.05) when an item carries a positive numeric upstream_score."""
    us = row.get("upstream_score")
    if isinstance(us, (int, float)) and not isinstance(us, bool) and us > 0:
        return min(0.05, math.log10(float(us) + 1.0) * 0.015)
    return 0.0
