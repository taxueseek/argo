# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Caliber-isolated submodular redundancy-decay RRF fusion with cross-caliber resonance."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from ..primitives.text_fingerprint import normalize_title_suffix
from ..primitives.url_canon import canonical_url as _default_canonical_url

__all__ = [
    "CALIBER_GROUPS",
    "CALIBER_PRIORITY",
    "CALIBER_K",
    "CALIBER_REDUNDANCY_DECAY",
    "caliber_of",
    "group_by_caliber",
    "merge_cross_caliber_duplicates",
    "merge_within_caliber",
    "merge_by_caliber",
]

CALIBER_GROUPS: dict[str, frozenset[str]] = {
    "financial_data": frozenset({
        "fred", "worldbank", "eurostat", "frankfurter", "fx_rate", "eastmoney",
        "sina_quote", "tencent_quote", "yahoo_finance", "sec_companyfacts",
        "finviz", "un_comtrade", "em_flow", "em_miaoxiang", "tencent_kline", "jin10",
    }),
    "encyclopedia": frozenset({
        "wikipedia", "baidu_baike", "wikidata", "wikisource", "wikimedia_commons", "dnb",
    }),
    "social": frozenset({
        "twitter", "weibo", "zhihu", "zhihu_global", "zhihu_user", "xiaohongshu",
        "wechat_sogou", "bilibili_hot", "douyin_hot", "weibo_hot", "toutiao_hot",
        "hackernews", "reddit",
    }),
    "code": frozenset({
        "github", "stackoverflow", "so", "local_gitlab", "deps_dev", "endoflife",
        "pypi", "npm", "crates",
    }),
    "news": frozenset({
        "google_news", "bing_rss", "cls_telegraph", "em_global_news", "people_daily",
    }),
    "academic": frozenset({
        "arxiv", "local_pubmed", "google_scholar", "semantic_scholar", "crossref",
        "openalex", "doaj", "core", "gdacs", "clinicaltrials", "openfda",
        "uniprot", "rcsb_pdb",
    }),
    "media": frozenset({
        "imdb", "tvmaze", "bangumi", "deezer", "itunes", "listenbrainz",
        "figshare", "met_museum",
    }),
    "reference": frozenset({
        "open_library", "weread", "douban_book", "gutenberg", "rfc_editor",
        "courtlistener", "hal", "eu_opendata",
    }),
}

CALIBER_PRIORITY: dict[str, int] = {
    "financial_data": 0,
    "academic": 1,
    "encyclopedia": 2,
    "news": 3,
    "social": 4,
    "code": 5,
    "media": 6,
    "reference": 7,
    "general": 8,
}

CALIBER_K: dict[str, int] = {
    "financial_data": 15,
    "academic": 20,
    "encyclopedia": 20,
    "code": 25,
    "reference": 25,
    "news": 45,
    "media": 50,
    "social": 60,
    "general": 60,
}

CALIBER_REDUNDANCY_DECAY: dict[str, float] = {
    "general": 0.75,
    "social": 0.80,
    "news": 0.85,
}


_DEFAULT_CALIBER_INDEX: dict[str, str] = {}
for _caliber, _engines in CALIBER_GROUPS.items():
    for _engine in _engines:
        _DEFAULT_CALIBER_INDEX.setdefault(_engine, _caliber)
del _caliber, _engines, _engine


def caliber_of(
    engine: str,
    *,
    caliber_groups: Mapping[str, frozenset[str]] | None = None,
) -> str:
    """Return the caliber group of an engine, defaulting to 'general'."""
    if caliber_groups is None:
        return _DEFAULT_CALIBER_INDEX.get(engine, "general")
    for caliber, engines in caliber_groups.items():
        if engine in engines:
            return caliber
    return "general"


def group_by_caliber(
    ranked_lists: list[list[dict[str, Any]]],
    *,
    caliber_groups: Mapping[str, frozenset[str]] | None = None,
) -> dict[str, list[list[dict[str, Any]]]]:
    """Partition ranked lists by caliber so heterogeneous calibers are not blindly merged."""
    caliber_map: dict[str, list[list[dict[str, Any]]]] = {}
    for results in ranked_lists:
        if not results:
            continue
        by_caliber: dict[str, list[dict[str, Any]]] = {}
        for r in results:
            if not isinstance(r, dict):
                continue
            eng = r.get("_engine") or r.get("source", "") or ""
            by_caliber.setdefault(caliber_of(eng, caliber_groups=caliber_groups), []).append(r)
        for cal, group in by_caliber.items():
            if group:
                caliber_map.setdefault(cal, []).append(group)
    return caliber_map


def _dedupe_key(r: dict[str, Any], canonical_url_fn: Callable[[str], str], fallback: str) -> str:
    norm_title = normalize_title_suffix(str(r.get("title", "") or "")).strip()
    return (
        canonical_url_fn(r.get("url", ""))
        or (f"__title__:{norm_title}" if norm_title else "")
        or (f"__card__:{r.get('card_type', '')}" if r.get("card_type") else "")
        or fallback
    )


def _merge_evidence(cur: dict[str, Any], r: dict[str, Any], extra_eng: str | None = None) -> None:
    new_txt = f"{r.get('title', '')} {r.get('snippet', '')}"
    cur_txt = f"{cur.get('title', '')} {cur.get('snippet', '')}"
    if len(new_txt) > len(cur_txt):
        cur["title"] = r.get("title", cur.get("title"))
        cur["snippet"] = r.get("snippet", cur.get("snippet"))
    sources = {cur.get("source", ""), r.get("source", "")}
    cur["source"] = "/".join(s for s in sources if s)
    cons = list(cur.get("consensus_engines") or [])
    incoming = [extra_eng] if extra_eng is not None else list(r.get("consensus_engines") or [])
    for eng in incoming:
        if eng and eng not in cons:
            cons.append(eng)
    cur["consensus_engines"] = cons


def merge_cross_caliber_duplicates(
    rows: list[dict[str, Any]],
    canonical_url_fn: Callable[[str], str] | None = None,
    *,
    resonance_alpha: float = 0.35,
) -> list[dict[str, Any]]:
    """Merge duplicates across calibers with marginal cross-caliber resonance boost."""
    if not rows or len(rows) <= 1:
        return rows
    canon = _default_canonical_url if canonical_url_fn is None else canonical_url_fn
    index: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        key = _dedupe_key(r, canon, f"__idx__:{id(r)}")
        cur = index.get(key)
        if cur is None:
            index[key] = r
            out.append(r)
            continue
        s_cur = float(cur.get("_rrf_score") or 0.0)
        s_new = float(r.get("_rrf_score") or 0.0)
        cur["_rrf_score"] = round(max(s_cur, s_new) + resonance_alpha * min(s_cur, s_new), 6)
        if "_caliber_blend" in cur or "_caliber_blend" in r:
            b_cur = float(cur.get("_caliber_blend") or 0.0)
            b_new = float(r.get("_caliber_blend") or 0.0)
            cur["_caliber_blend"] = round(max(b_cur, b_new) + resonance_alpha * min(b_cur, b_new), 6)
        _merge_evidence(cur, r)
    return out


def merge_within_caliber(
    groups: list[list[dict[str, Any]]],
    k: int = 60,
    weighted: bool = True,
    lang: str | None = None,
    canonical_url_fn: Callable[[str], str] | None = None,
    engine_weight_fn: Callable[..., float] | None = None,
    caliber: str = "general",
) -> list[dict[str, Any]]:
    """Submodular redundancy-decay RRF fusion within a single caliber."""
    canon = _default_canonical_url if canonical_url_fn is None else canonical_url_fn
    k_eff = CALIBER_K.get(caliber, k) if (weighted and k == 60) else k
    decay = CALIBER_REDUNDANCY_DECAY.get(caliber, 0.90) if weighted else 1.0
    scores: dict[str, float] = {}
    items: dict[str, dict[str, Any]] = {}
    for group in groups:
        for i, r in enumerate(group):
            key = _dedupe_key(r, canon, f"__idx__:{id(r)}")
            eng = r.get("_engine") or r.get("source", "") or ""
            w = engine_weight_fn(eng, lang=lang) if (weighted and engine_weight_fn is not None) else 1.0
            m = len(items[key].get("consensus_engines") or []) if key in items else 0
            disc = (
                (decay ** m)
                if (m > 0 and eng not in (items[key].get("consensus_engines") or []))
                else 1.0
            )
            scores[key] = scores.get(key, 0.0) + disc * (w / (k_eff + i + 1))
            if key not in items:
                item = dict(r)
                item["_rrf_score"] = 0.0
                item["consensus_engines"] = [eng] if eng else []
                items[key] = item
            else:
                _merge_evidence(items[key], r, extra_eng=eng)
    ranked = sorted(scores.items(), key=lambda x: -x[1])
    out: list[dict[str, Any]] = []
    for key, _ in ranked:
        item = items[key]
        item["_rrf_score"] = round(scores[key], 6)
        item.setdefault("_caliber", caliber)
        out.append(item)
    return out


def merge_by_caliber(
    ranked_lists: list[list[dict[str, Any]]],
    k: int = 60,
    weighted: bool = True,
    lang: str | None = None,
    canonical_url_fn: Callable[[str], str] | None = None,
    engine_weight_fn: Callable[..., float] | None = None,
    caliber_groups: Mapping[str, frozenset[str]] | None = None,
    caliber_priority: Mapping[str, int] | None = None,
    caliber_weights: Mapping[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Caliber-isolated RRF: merge within each caliber, then order or intent-interleave across calibers."""
    if not weighted:
        return merge_within_caliber(
            ranked_lists,
            k=k,
            weighted=False,
            lang=lang,
            canonical_url_fn=canonical_url_fn,
            engine_weight_fn=engine_weight_fn,
        )
    grouped = group_by_caliber(ranked_lists, caliber_groups=caliber_groups)
    merged_by_caliber: dict[str, list[dict[str, Any]]] = {}
    for cal, groups in grouped.items():
        merged_by_caliber[cal] = merge_within_caliber(
            groups,
            k=k,
            weighted=weighted,
            lang=lang,
            canonical_url_fn=canonical_url_fn,
            engine_weight_fn=engine_weight_fn,
            caliber=cal,
        )
    prio = CALIBER_PRIORITY if caliber_priority is None else caliber_priority
    if caliber_weights is not None:
        interleaved: list[dict[str, Any]] = []
        for cal, rows in merged_by_caliber.items():
            if not rows:
                continue
            peak = max((float(r.get("_rrf_score") or 0.0) for r in rows), default=0.0)
            cw = float(caliber_weights.get(cal, 1.0))
            for r in rows:
                norm_s = (float(r.get("_rrf_score") or 0.0) / peak) if peak > 0 else 0.0
                r["_caliber_blend"] = round(norm_s * cw, 6)
                interleaved.append(r)
        deduped = merge_cross_caliber_duplicates(interleaved, canonical_url_fn=canonical_url_fn)
        deduped.sort(
            key=lambda r: (
                float(r.get("_caliber_blend") or 0.0),
                float(r.get("_rrf_score") or 0.0),
            ),
            reverse=True,
        )
        for r in deduped:
            r.pop("_caliber_blend", None)
        return deduped
    out: list[dict[str, Any]] = []
    for cal in sorted(merged_by_caliber.keys(), key=lambda c: prio.get(c, 8)):
        out.extend(merged_by_caliber[cal])
    return merge_cross_caliber_duplicates(out, canonical_url_fn=canonical_url_fn)
