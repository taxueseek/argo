# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Upper-bound-pruned five-dimensional MMR reranking with syndication awareness and self-evidence."""
from __future__ import annotations

import math
from collections import Counter
from functools import lru_cache
from typing import Any, Callable, Mapping, Sequence

from ..primitives.text_fingerprint import normalize_title_suffix, tokenize_cjk_latin
from .caliber import caliber_of
from .profiles import RankProfile

__all__ = [
    "calibrate_semantic_scores",
    "consensus_prior",
    "detect_syndication_clusters",
    "fold_syndicated_results",
    "five_dim_greedy_rerank",
]

_SYNDICATION_REPEAT_FACTOR = 0.82
_SYNDICATION_MIN_SIM = 0.90
_REP_QUALITY_MARGIN = 0.03  # ignore sub-noise quality gaps when picking the original


@lru_cache(maxsize=2048)
def _novelty_tokens(title: str, snippet: str = "") -> frozenset[str]:
    """Unified token set from suffix-stripped title + compact snippet prefix for MMR novelty."""
    clean_title = normalize_title_suffix(title or "")
    toks = tokenize_cjk_latin(clean_title)
    if snippet and len(toks) < 12:
        toks.extend(tokenize_cjk_latin(snippet[:96]))
    return frozenset(toks)


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / (len(a) + len(b) - inter)


def detect_syndication_clusters(
    items: Sequence[Mapping[str, Any]],
) -> dict[int, tuple[int, int]]:
    """Map item index -> (cluster_id, cluster_size) for multi-member syndication clusters."""
    if len(items) < 3:
        return {}
    proxies: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        url = str(item.get("url") or "")
        if not url:
            continue
        title = normalize_title_suffix(str(item.get("title") or ""))
        snippet = str(item.get("snippet") or "")
        proxies.append({
            "key": str(idx),
            "url": url,
            "claim": title,
            "excerpt": snippet,
        })
    if len(proxies) < 3:
        return {}
    from ..verify.independence import cluster_sources

    clustered = cluster_sources(proxies)
    out: dict[int, tuple[int, int]] = {}
    for cl in clustered.get("clusters") or []:
        members = cl.get("members") or []
        size = len(members)
        if size < 2:
            continue
        cid = int(cl["id"])
        for m in members:
            out[int(m)] = (cid, size)
    return out


def fold_syndicated_results(
    items: Sequence[dict[str, Any]],
    *,
    clusters: Mapping[int, tuple[int, int]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Fold syndicated wire duplicates into compact metadata on the top-ranked cluster representative.

    Keeps the first (highest-ranked) item per multi-member syndication cluster and attaches
    `syndicated_count` and `also_seen_on` (up to 4 unique hosts), eliminating redundant output tokens
    without losing provenance visibility.
    """
    if len(items) < 3:
        return list(items), 0
    cl_map = detect_syndication_clusters(items) if clusters is None else clusters
    if not cl_map:
        return list(items), 0
    from .signals import host_of

    from ..verify.independence import _has_repost_marker

    counts = Counter(info[0] for info in cl_map.values())
    # Representative = the original. Prefer: no repost marker,
    # then clearly higher intrinsic quality
    # (relevance x completeness, ignoring cluster-wide penalties), else the best-ranked member.
    def _prefer(new: int, cur: int) -> bool:
        n_it, c_it = items[new], items[cur]
        n_mark = _has_repost_marker(str(n_it.get("title") or ""))
        c_mark = _has_repost_marker(str(c_it.get("title") or ""))
        if n_mark != c_mark:
            return c_mark
        def _q(it: Mapping[str, Any]) -> float:
            return float(it.get("relevance") or 0.0) * float(it.get("completeness") or 0.0)
        return _q(n_it) > _q(c_it) + _REP_QUALITY_MARGIN

    best_idx: dict[int, int] = {}
    for idx in sorted(cl_map):
        cid = cl_map[idx][0]
        if cid not in best_idx or _prefer(idx, best_idx[cid]):
            best_idx[cid] = idx
    kept: list[dict[str, Any]] = []
    rep_by_cid: dict[int, dict[str, Any]] = {}
    hosts_by_cid: dict[int, list[str]] = {}
    folded = 0
    for idx, item in enumerate(items):
        info = cl_map.get(idx)
        if info is None:
            kept.append(item)
            continue
        cid, _csize = info
        if cid not in rep_by_cid:
            rep = dict(items[best_idx[cid]])
            rep_by_cid[cid] = rep
            hosts_by_cid[cid] = []
            kept.append(rep)
        if idx == best_idx[cid]:
            continue
        folded += 1
        host = host_of(str(item.get("url") or ""))
        rep_host = host_of(str(rep_by_cid[cid].get("url") or ""))
        seen = hosts_by_cid[cid]
        if host and host != rep_host and host not in seen and len(seen) < 4:
            seen.append(host)
    for cid, rep in rep_by_cid.items():
        extra_hosts = hosts_by_cid[cid]
        extra_n = counts[cid]
        if extra_n >= 2:
            rep["syndicated_count"] = extra_n
            if extra_hosts:
                rep["also_seen_on"] = extra_hosts
    return kept, folded


def calibrate_semantic_scores(
    scores: Sequence[float | None],
) -> list[float | None]:
    """Calibrate heterogeneous external semantic reranker scores into [0, 1].

    Supports both probability-like [0, 1] scores (e.g. gte-rerank) and unbounded logits
    (mapped via logistic sigmoid). Blends absolute confidence (0.5) with in-batch min-max
    contrast (0.5) so all-irrelevant batches are not inflated to 1.0 while relevant gaps remain sharp.
    """
    raw: list[float | None] = []
    valid_vals: list[float] = []
    out_of_unit = False
    for s in scores:
        if s is None:
            raw.append(None)
            continue
        try:
            v = float(s)
        except (TypeError, ValueError):
            raw.append(None)
            continue
        if not math.isfinite(v):
            raw.append(None)
            continue
        if v < 0.0 or v > 1.0:
            out_of_unit = True
        raw.append(v)
        valid_vals.append(v)
    if not valid_vals:
        return [None] * len(scores)

    mapped: list[float | None] = []
    mapped_valid: list[float] = []
    for v in raw:
        if v is None:
            mapped.append(None)
            continue
        if out_of_unit:
            clamped = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, v))))
        else:
            clamped = max(0.0, min(1.0, v))
        mapped.append(clamped)
        mapped_valid.append(clamped)

    lo = min(mapped_valid)
    hi = max(mapped_valid)
    span = hi - lo
    if len(mapped_valid) < 2 or span <= 1e-6:
        return [round(v, 6) if v is not None else None for v in mapped]
    return [
        round(0.5 * v + 0.5 * ((v - lo) / span), 6) if v is not None else None
        for v in mapped
    ]


def consensus_prior(
    results: Sequence[Mapping[str, Any]],
    *,
    caliber_fn: Callable[[str], str] = caliber_of,
    cluster_sizes: Mapping[int, int] | None = None,
) -> list[float]:
    """Compute normalized [0, 1] fusion + multi-engine/cross-caliber consensus prior."""
    raw = [float(r.get("_rrf_score", 0.0) or 0.0) for r in results]
    peak = max(raw) if raw else 0.0
    priors: list[float] = []
    caliber_cache: dict[str, str] = {}
    for idx, (r, rrf) in enumerate(zip(results, raw)):
        rrf_norm = (rrf / peak) if peak > 0 else 0.0
        cons_engs = r.get("consensus_engines") or []
        cons = len(cons_engs)
        cons_norm = min(max(cons - 1, 0), 3) / 3.0
        if cons >= 2:
            calibers = set()
            for e in cons_engs:
                if not e:
                    continue
                if e not in caliber_cache:
                    caliber_cache[e] = caliber_fn(e)
                calibers.add(caliber_cache[e])
            if len(calibers) >= 2:
                cons_norm = min(1.0, cons_norm + 0.15)
        if cluster_sizes is not None:
            csize = cluster_sizes.get(idx, 1)
            if csize >= 2 and cons_norm > 0.0:
                cons_norm = round(cons_norm / math.sqrt(csize), 6)
        priors.append(0.5 * rrf_norm + 0.5 * cons_norm)
    return priors


def five_dim_greedy_rerank(
    items: Sequence[dict[str, Any]],
    *,
    top_n: int = 10,
    weights: Mapping[str, float] | None = None,
    prior_weight: float = 0.12,
    profile: RankProfile | None = None,
    syndication_aware: bool = True,
    precomputed_clusters: Mapping[int, tuple[int, int]] | None = None,
    syndication_clusters_out: dict[int, tuple[int, int]] | None = None,
    semantic_blend: float = 0.65,
    explain: bool = False,
) -> list[dict[str, Any]]:
    """Greedy MMR five-dimensional rerank with upper-bound pruning, syndication folding, and explain trace.

    Each item dict is expected to carry numeric scores for `relevance`, `authority`,
    `freshness`, `completeness`, optional `prior` (defaults to 0.0), optional
    `semantic_score` (calibrated and blended into relevance when present), optional
    `upstream_boost` (defaults to 0.0), optional `penalty_factor` (defaults to 1.0),
    optional `penalty_details` (mapping of penalty name -> factor), `title`, and `snippet`.
    Returns shallow copies with `score`, `rerank_dims`, and (when explain=True) `rank_explain`.
    """
    if not items:
        return []
    eff_prior_w = profile.prior_weight if (profile is not None and weights is None) else prior_weight
    base_scale = 1.0 - eff_prior_w
    if weights is not None:
        w = dict(weights)
    elif profile is not None:
        w = profile.scaled_weights()
    else:
        w = {
            "relevance": 0.30 * base_scale,
            "authority": 0.30 * base_scale,
            "freshness": 0.20 * base_scale,
            "completeness": 0.15 * base_scale,
            "novelty": 0.05 * base_scale,
        }
    w_nov = float(w.get("novelty", 0.0))
    if precomputed_clusters is not None:
        clusters: Mapping[int, tuple[int, int]] = precomputed_clusters
    elif syndication_aware:
        clusters = detect_syndication_clusters(items)
    else:
        clusters = {}
    has_clusters = bool(clusters)
    raw_sem = [r.get("semantic_score") for r in items]
    sem_scores = calibrate_semantic_scores(raw_sem) if any(s is not None for s in raw_sem) else None
    blend = max(0.0, min(1.0, float(semantic_blend)))

    pool: list[dict[str, Any]] = []
    for idx, r in enumerate(items):
        lex_rel = float(r.get("relevance", 0.0))
        sem_val = sem_scores[idx] if sem_scores is not None else None
        rel = round((1.0 - blend) * lex_rel + blend * sem_val, 6) if sem_val is not None else lex_rel
        auth = float(r.get("authority", 0.5))
        fresh = float(r.get("freshness", 0.5))
        comp = float(r.get("completeness", 0.5))
        prior = float(r.get("prior", 0.0))
        boost = float(r.get("upstream_boost", 0.0))
        penalty = float(r.get("penalty_factor", 1.0))
        static4 = (
            float(w.get("relevance", 0.0)) * rel
            + float(w.get("authority", 0.0)) * auth
            + float(w.get("freshness", 0.0)) * fresh
            + float(w.get("completeness", 0.0)) * comp
            + boost
        ) * penalty
        ub = static4 + w_nov + eff_prior_w * prior
        lb = (static4 * _SYNDICATION_REPEAT_FACTOR if has_clusters else static4) + eff_prior_w * prior
        cid_info = clusters.get(idx)
        pool.append({
            "r": r,
            "relevance": rel,
            "lexical_relevance": lex_rel,
            "semantic": sem_val,
            "authority": auth,
            "freshness": fresh,
            "completeness": comp,
            "prior": prior,
            "penalty": penalty,
            "penalty_details": r.get("penalty_details"),
            "toks": _novelty_tokens(str(r.get("title", "") or ""), str(r.get("snippet", "") or "")),
            "label": str(r.get("url") or r.get("title") or idx),
            "cluster_id": cid_info[0] if cid_info else None,
            "cluster_size": cid_info[1] if cid_info else 1,
            "_static4": static4,
            "_ub": ub,
            "_lb": lb,
        })

    if 0 < top_n < len(pool):
        l_k = sorted((e["_lb"] for e in pool), reverse=True)[top_n - 1]
        kept = [e for e in pool if e["_ub"] >= l_k]
        if len(kept) < len(pool):
            pool = kept

    ranked: list[dict[str, Any]] = []
    selected_clusters: set[int] = set()
    target_n = top_n if top_n > 0 else len(pool)
    # Incremental max-similarity cache: each remaining candidate keeps its strongest
    # jaccard overlap with the selected set, updated once per selection (O(n^2) total
    # instead of re-scoring against every selected item on every round).
    for e in pool:
        e["_max_sim"] = 0.0
        e["_sim_ref"] = None

    while pool and len(ranked) < target_n:
        best_idx = 0
        best_score = -math.inf
        best_novelty = 1.0
        best_sim_ref: str | None = None
        best_synd_repeat = False

        for i, e in enumerate(pool):
            if e["_ub"] <= best_score:
                continue
            max_sim = e["_max_sim"]
            sim_ref = e["_sim_ref"]
            cid = e["cluster_id"]
            synd_repeat = cid is not None and cid in selected_clusters
            if synd_repeat and max_sim < _SYNDICATION_MIN_SIM:
                max_sim = _SYNDICATION_MIN_SIM
            novelty = 1.0 - max_sim
            repeat_factor = _SYNDICATION_REPEAT_FACTOR if synd_repeat else 1.0
            score = e["_static4"] * repeat_factor + w_nov * novelty + eff_prior_w * e["prior"]
            if score > best_score:
                best_idx = i
                best_score = score
                best_novelty = novelty
                best_sim_ref = sim_ref
                best_synd_repeat = synd_repeat

        chosen = pool.pop(best_idx)
        out_item = dict(chosen["r"])
        out_item.pop("penalty_details", None)
        out_item["score"] = round(best_score, 4)
        dims: dict[str, Any] = {
            "relevance": chosen["relevance"],
            "authority": round(chosen["authority"], 4),
            "freshness": round(chosen["freshness"], 4),
            "completeness": chosen["completeness"],
            "novelty": round(best_novelty, 4),
            "prior": round(chosen["prior"], 4),
        }
        if chosen["semantic"] is not None:
            dims["semantic"] = round(chosen["semantic"], 4)
        if isinstance(chosen["penalty_details"], Mapping):
            for pk, pv in chosen["penalty_details"].items():
                dims[pk] = pv
        if best_synd_repeat:
            dims["syndication_repeat"] = _SYNDICATION_REPEAT_FACTOR
        out_item["rerank_dims"] = dims
        if explain:
            explain_obj: dict[str, Any] = {
                "profile": profile.name if profile is not None else "custom",
                "static4": round(chosen["_static4"], 4),
                "novelty_contrib": round(w_nov * best_novelty, 4),
                "prior_contrib": round(eff_prior_w * chosen["prior"], 4),
                "novelty_vs": best_sim_ref,
                "cluster_id": chosen["cluster_id"],
                "cluster_size": chosen["cluster_size"],
                "syndication_repeat": best_synd_repeat,
                "penalty_factor": round(chosen["penalty"], 4),
            }
            if chosen["semantic"] is not None:
                explain_obj["lexical_relevance"] = round(chosen["lexical_relevance"], 4)
                explain_obj["semantic_calibrated"] = round(chosen["semantic"], 4)
            out_item["rank_explain"] = explain_obj
        chosen_toks = chosen["toks"]
        if chosen_toks:
            chosen_label = chosen["label"]
            for e in pool:
                toks = e["toks"]
                if toks:
                    sim = _jaccard(toks, chosen_toks)
                    if sim > e["_max_sim"]:
                        e["_max_sim"] = sim
                        e["_sim_ref"] = chosen_label
        if chosen["cluster_id"] is not None:
            selected_clusters.add(chosen["cluster_id"])
            if syndication_clusters_out is not None:
                syndication_clusters_out[len(ranked)] = (chosen["cluster_id"], chosen["cluster_size"])
        ranked.append(out_item)

    return ranked[:target_n]
