#!/usr/bin/env python3
"""bm25.py — local-search 的相关度打分（BM25Okapi + 中英混合切词）。"""
from __future__ import annotations
import math, re
from typing import Any, Iterable
_TOKEN_RE = re.compile(r"[A-Za-z0-9_+\-.#]+|[\u4e00-\u9fff]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_K1 = 1.5
_B = 0.75
_DELTA = 0.5          # BM25+ 下界 (Lv & Zhai 2011)：长文档命中词保底，消除过惩罚
_W_BM25 = 0.6
_PRIOR_BASE = 0.7
def tokenize(text: str) -> list[str]:
    """查询/文档统一切词（两侧必须同函数，否则 TF/IDF 对不上）。"""
    if not text: return []
    out: list[str] = []
    for m in _TOKEN_RE.finditer(text):
        tok = m.group(0)
        if _CJK_RE.fullmatch(tok):
            if len(tok) == 1: out.append(tok)
            else:
                out.extend(tok[i:i + 2] for i in range(len(tok) - 1))
        else:
            out.append(tok.lower())
    return out
def _position_prior(idx: int) -> float: return max(_PRIOR_BASE - idx * 0.05, 0.1)
class BM25:
    """一次搜索语料上的 BM25 打分器。"""
    def __init__(self, docs: list[list[str]], k1: float = _K1, b: float = _B, delta: float = _DELTA):
        self.k1 = k1; self.b = b; self.delta = delta; self.n_docs = len(docs); self.doc_len = [len(d) for d in docs]; self.avgdl = (sum(self.doc_len) / self.n_docs) if self.n_docs else 0.0
        self.tf: dict[str, dict[int, int]] = {}
        for i, d in enumerate(docs):
            for t in d: self.tf.setdefault(t, {}).setdefault(i, 0); self.tf[t][i] += 1
        self._idf_cache: dict[str, float] = {}
    def idf(self, term: str) -> float:
        cached = self._idf_cache.get(term)
        if cached is not None: return cached
        n = len(self.tf.get(term, {})); v = math.log(1.0 + (self.n_docs - n + 0.5) / (n + 0.5)); self._idf_cache[term] = v; return v
    def score(self, query_terms: list[str], doc_idx: int) -> float:
        if self.n_docs == 0 or not query_terms: return 0.0
        dl = self.doc_len[doc_idx] or 1; denom_norm = self.k1 * (1.0 - self.b + self.b * dl / (self.avgdl or 1.0)); total = 0.0
        for t in query_terms:
            f = self.tf.get(t, {}).get(doc_idx, 0)
            if not f: continue
            sat = (f * (self.k1 + 1.0)) / (f + denom_norm); total += self.idf(t) * (sat + self.delta)
        return total
_AUTHORITATIVE_DOMAINS: frozenset[str] = frozenset({"github.com", "gitlab.com", "stackoverflow.com", "wikipedia.org", "arxiv.org", "developer.mozilla.org", "docs.python.org", "python.org", "golang.org", "go.dev", "rust-lang.org", "kernel.org", "w3.org", "learn.microsoft.com", "pypi.org", "npmjs.com", "baike.baidu.com", "zhihu.com", "segmentfault.com", "juejin.cn", "v2ex.com", "nature.com", "science.org", "acm.org", "ieee.org"})
_NOISE_DOMAIN_PATTERNS: tuple[str, ...] = ("csdn.net", "jb51.net", "iteye.com")
def _domain_quality_prior(url: str) -> float:
    if not url or "://" not in url: return 0.0
    try:
        domain = url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0].lower()
    except Exception:
        return 0.0
    for auth in _AUTHORITATIVE_DOMAINS:
        if domain == auth or domain.endswith("." + auth): return 0.5
    for noise in _NOISE_DOMAIN_PATTERNS:
        if noise in domain: return -0.3
    return 0.0
def _url_tokens_text(url: str) -> str:
    if not url or "://" not in url: return ""
    try:
        path = url.split("://", 1)[1].split("?", 1)[0].split("#", 1)[0]
        slugs = re.findall(r"[A-Za-z0-9_-]{2,}", path); return " ".join(slugs)
    except Exception:
        return ""
def _phrase_proximity_bonus(query: str, title: str, snippet: str) -> float:
    q_low = (query or "").lower().strip()
    if not q_low or len(q_low) < 2: return 0.0
    t_low = (title or "").lower(); s_low = (snippet or "").lower()
    if q_low in t_low:
        return 1.0  # 标题完整覆盖查询短语
    if q_low in s_low:
        return 0.6  # 摘要完整覆盖查询短语
    sub_terms = [t for t in re.split(r"[\s\-_,.:;!?，。！？]+", q_low) if len(t) >= 2]
    if len(sub_terms) >= 2:
        if all(st in t_low for st in sub_terms):
            positions = [t_low.find(st) for st in sub_terms]
            if max(positions) - min(positions) <= 50: return 0.85
        if all(st in s_low for st in sub_terms):
            positions = [s_low.find(st) for st in sub_terms]
            if max(positions) - min(positions) <= 100: return 0.4
    return 0.0
def _doc_text(r: dict[str, Any]) -> str:
    title = (r.get("title") or "").strip(); snippet = (r.get("snippet") or "").strip(); url_slug = _url_tokens_text(r.get("url") or ""); parts = []
    if title: parts.extend([title, title, title])
    if snippet: parts.append(snippet)
    if url_slug: parts.append(url_slug)
    return " ".join(parts) if parts else ""
def rerank(by_engine: dict[str, list[dict[str, Any]]], query: str, w_bm25: float = _W_BM25) -> dict[str, list[dict[str, Any]]]:
    """按「BM25 相关度 × 引擎位次先验」混合分重排每个引擎的结果列表。"""
    q_terms = tokenize(query)
    flat: list[tuple[str, int, dict[str, Any]]] = []
    for eng, results in by_engine.items():
        for i, r in enumerate(results):
            if not isinstance(r, dict):
                continue  # 防御：单条畸形结果不应杀死整个重排
            flat.append((eng, i, r))
    if not flat: return by_engine
    docs = [tokenize(_doc_text(r)) for _, _, r in flat]; scorer = BM25(docs); raw = [scorer.score(q_terms, i) for i in range(len(flat))]; max_raw = max(raw) if raw else 0.0
    pos_raw = sorted(x for x in raw if x > 0); pivot = pos_raw[len(pos_raw) // 2] if pos_raw else 1.0; max_sat = (max_raw / (max_raw + pivot)) if max_raw > 0 else 1.0
    for (eng, idx, r), bm in zip(flat, raw):
        if bm > 0 and max_raw > 0: rel_max = bm / max_raw; sat_norm = (bm / (bm + pivot)) / max_sat; bm25_norm = 0.65 * rel_max + 0.35 * sat_norm
        else:
            bm25_norm = 0.0
        prior_norm = _position_prior(idx) / _PRIOR_BASE; prox_val = _phrase_proximity_bonus(query, r.get("title", ""), r.get("snippet", "")); domain_val = _domain_quality_prior(r.get("url", ""))
        rel_score = min(max(bm25_norm * 0.72 + prox_val * 0.18 + domain_val * 0.16, 0.0), 1.0) if bm25_norm > 0 else 0.0; r["score"] = round(w_bm25 * rel_score + (1.0 - w_bm25) * prior_norm, 3)
    for eng in by_engine: by_engine[eng].sort(key=lambda r: (r.get("score", 0.0) if isinstance(r, dict) else -1.0), reverse=True)
    return by_engine
