#!/usr/bin/env python3
"""rrf_classic.py — 经典 RRF 融合（weighted=False 路径）。"""
from __future__ import annotations
from typing import Any
from caliber_isolation import _dedupe_key, _merge_evidence
def rrf_classic(ranked_lists: list[list[dict[str, Any]]], k: int = 60, lang: str | None = None, _canonical_url=None) -> list[dict[str, Any]]:
    """经典 RRF：所有结果在同一个池中竞争，不分组。"""
    if _canonical_url is None: from url_canon import canonical_url as _canonical_url
    scores: dict[str, float] = {}
    items: dict[str, dict[str, Any]] = {}
    for _li, results in enumerate(ranked_lists):
        for i, r in enumerate(results):
            key = _dedupe_key(r, _canonical_url, f"__idx__:{_li}:{i}")
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + i + 1); eng = r.get("_engine") or r.get("source", "") or ""
            if key not in items: item = dict(r); item["_rrf_score"] = 0.0; item["consensus_engines"] = [eng] if eng else []; items[key] = item
            else:
                _merge_evidence(items[key], r, extra_eng=eng)
    ranked = sorted(scores.items(), key=lambda x: -x[1])
    out = []
    for key, _ in ranked: item = items[key]; item["_rrf_score"] = round(scores[key], 6); out.append(item)
    return out
