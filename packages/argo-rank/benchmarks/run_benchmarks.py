#!/usr/bin/env python3
"""Offline ablation, quality-gate, and latency benchmark runner for argo-rank."""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from argo_rank.local import activate_bridge_terms  # noqa: E402
from argo_rank.primitives import tokenize_cjk_latin  # noqa: E402
from argo_rank.rank import (  # noqa: E402
    PROFILE_GENERAL,
    RankProfile,
    apply_bm25_relevance,
    bm25_relevance_scores,
    caliber_of,
    cross_domain_homogeneity_penalty,
    detect_syndication_clusters,
    domain_concentration_penalty,
    five_dim_greedy_rerank,
    fold_syndicated_results,
    host_of,
    infer_rank_profile,
    merge_by_caliber,
    refine_relevance_scores,
    score_completeness,
)
from argo_rank.select import SourceView, select_order  # noqa: E402
from argo_rank.verify import cluster_sources  # noqa: E402

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "offline_suite.json"
BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"


def _precision_at_k(scores: list[float], rels: list[bool], k: int) -> float:
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:k]
    return sum(1 for i in order if rels[i]) / max(k, 1)


def ndcg_at_k(grades: Sequence[int], ideal_grades: Sequence[int], k: int = 5) -> float:
    """Compute nDCG@k using exponential gain (2^rel - 1) / log2(rank + 1)."""
    def _dcg(vals: Sequence[int]) -> float:
        return sum(((2 ** int(g)) - 1.0) / math.log2(idx + 2) for idx, g in enumerate(vals[:k]))

    idcg = _dcg(sorted(ideal_grades, reverse=True))
    if idcg <= 0.0:
        return 1.0
    return _dcg(grades) / idcg


def mrr_at_k(grades: Sequence[int], *, min_grade: int = 2, k: int = 5) -> float:
    """Reciprocal rank of the first item with grade >= min_grade within top-k."""
    for idx, g in enumerate(grades[:k], start=1):
        if int(g) >= min_grade:
            return 1.0 / idx
    return 0.0


def unique_cluster_ratio_at_k(clusters: Sequence[str], k: int = 5) -> float:
    """Ratio of distinct information clusters among the top-k results."""
    top = list(clusters[:k])
    if not top:
        return 1.0
    return len(set(top)) / len(top)


BOOTSTRAP_TRIALS = 2000
BOOTSTRAP_SEED = 20261217
CI_ALPHA = 0.05
CI_METRICS = ("ndcg_at_5", "mrr", "unique_cluster_at_5")
ADVERSARIAL_CATEGORIES = frozenset({"seo_stuffing", "syndication_flood", "edge_adversarial"})


def paired_bootstrap_ci(
    v2_values: Sequence[float],
    v1_values: Sequence[float],
    *,
    trials: int = BOOTSTRAP_TRIALS,
    alpha: float = CI_ALPHA,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """按题成对重采样，返回 (v2 − v1) 均值的百分位置信区间。

    同一道题同时抽 v2 与 v1，差值抵消题目难度差异；95% 区间下界 > 0 才算真提升。
    """
    n = len(v2_values)
    if n == 0 or n != len(v1_values) or trials <= 0:
        return {"delta": 0.0, "ci_low": 0.0, "ci_high": 0.0, "excludes_zero": False, "trials": 0, "alpha": alpha}
    diffs = [float(a) - float(b) for a, b in zip(v2_values, v1_values)]
    observed = sum(diffs) / n
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(trials):
        total = 0.0
        for _ in range(n):
            total += diffs[rng.randrange(n)]
        means.append(total / n)
    means.sort()
    lo = means[max(0, min(trials - 1, int((alpha / 2) * trials)))]
    hi = means[max(0, min(trials - 1, int((1 - alpha / 2) * trials)))]
    return {
        "delta": round(observed, 4),
        "ci_low": round(lo, 4),
        "ci_high": round(hi, 4),
        "excludes_zero": lo > 0.0,
        "trials": trials,
        "alpha": alpha,
    }


def claim_gate(ci: Mapping[str, Any] | None) -> str | None:
    """默认开启的排序改动：声称的提升必须 95% 置信区间整体 > 0；跨 0 只能留作开关。"""
    if not isinstance(ci, Mapping):
        return "缺少置信区间"
    low = ci.get("ci_low")
    if low is None:
        return "缺少置信区间下界"
    if float(low) <= 0.0:
        return f"95% CI 跨 0（下界 {low}，上界 {ci.get('ci_high')}）"
    return None


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return ordered[idx]


def prepare_end_to_end_items(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Compute deterministic first-pass pure signals for an offline end-to-end case."""
    items = case["items"]
    query = str(case["query"])
    q_units = set(tokenize_cjk_latin(query))
    docs = [(str(it.get("title", "")), str(it.get("snippet", ""))) for it in items]
    rel_scores = apply_bm25_relevance(query, docs, query_units=q_units)
    dom_pen = domain_concentration_penalty(items)
    cross_pen = cross_domain_homogeneity_penalty(items)

    prepared: list[dict[str, Any]] = []
    for idx, it in enumerate(items):
        url = str(it.get("url", ""))
        title = str(it.get("title", ""))
        snippet = str(it.get("snippet", ""))
        penalty = 1.0
        df = dom_pen.get(host_of(url))
        if df is not None and df < 1.0:
            penalty *= df
        xf = cross_pen.get(url)
        if xf is not None and xf < 1.0:
            penalty *= xf
        entry = dict(it)
        entry["relevance"] = rel_scores[idx]
        entry["completeness"] = score_completeness(title, snippet)
        entry["penalty_factor"] = penalty
        prepared.append(entry)
    return prepared


def score_end_to_end_case(
    case: Mapping[str, Any],
    *,
    prepared: Sequence[dict[str, Any]] | None = None,
    profile_override: Mapping[str, RankProfile] | None = None,
    v2_mode: bool = True,
    fold_syndication: bool = True,
    top_n: int = 5,
) -> dict[str, Any]:
    """Run ranking for one case and return NDCG@5, MRR, Unique-Cluster@5, and profile match."""
    items_pre = list(prepared) if prepared is not None else prepare_end_to_end_items(case)
    query = str(case["query"])
    domain = str(case.get("domain", "general"))
    inferred = infer_rank_profile(query, domain)
    if v2_mode:
        profile = (profile_override or {}).get(inferred.name, inferred)
        clusters = detect_syndication_clusters(items_pre)
        ranked = five_dim_greedy_rerank(
            items_pre,
            top_n=max(top_n, len(items_pre)),
            profile=profile,
            syndication_aware=True,
            precomputed_clusters=clusters,
        )
        if fold_syndication:
            ranked, _folded = fold_syndicated_results(ranked)
        ranked = ranked[:top_n]
    else:
        ranked = five_dim_greedy_rerank(
            items_pre,
            top_n=top_n,
            profile=PROFILE_GENERAL,
            syndication_aware=False,
        )

    ideal_grades = [int(it["grade"]) for it in case["items"]]
    got_grades = [int(it["grade"]) for it in ranked]
    got_clusters = [str(it["cluster"]) for it in ranked]
    return {
        "ndcg_at_5": ndcg_at_k(got_grades, ideal_grades, k=top_n),
        "mrr": mrr_at_k(got_grades, min_grade=2, k=top_n),
        "unique_cluster_at_5": unique_cluster_ratio_at_k(got_clusters, k=top_n),
        "profile_matched": inferred.name == str(case.get("expected_profile", inferred.name)),
        "profile_name": inferred.name,
    }


def bench_end_to_end(cases: list[dict[str, Any]], *, bootstrap_trials: int = BOOTSTRAP_TRIALS) -> dict[str, Any]:
    if not cases:
        return {"cases": 0}
    prepared_all = [prepare_end_to_end_items(c) for c in cases]
    by_cat: dict[str, list[dict[str, Any]]] = {}
    v2_rows: list[dict[str, Any]] = []
    v1_rows: list[dict[str, Any]] = []
    latencies_us: list[float] = []

    for c, prep in zip(cases, prepared_all):
        v1_rows.append(score_end_to_end_case(c, prepared=prep, v2_mode=False, fold_syndication=False))
        # Warm-up once, then time 5 runs per case for stable P50/P95.
        res = score_end_to_end_case(c, prepared=prep, v2_mode=True, fold_syndication=True)
        v2_rows.append(res)
        by_cat.setdefault(c["category"], []).append(res)
        t0 = time.perf_counter()
        reps = 5
        for _ in range(reps):
            score_end_to_end_case(c, prepared=prep, v2_mode=True, fold_syndication=True)
        latencies_us.append((time.perf_counter() - t0) * 1e6 / reps)

    def _avg(rows: Sequence[Mapping[str, Any]], key: str) -> float:
        return round(sum(float(r[key]) for r in rows) / max(len(rows), 1), 4)

    v2_ndcg = _avg(v2_rows, "ndcg_at_5")
    v2_mrr = _avg(v2_rows, "mrr")
    v2_uc = _avg(v2_rows, "unique_cluster_at_5")
    v1_ndcg = _avg(v1_rows, "ndcg_at_5")
    v1_mrr = _avg(v1_rows, "mrr")
    v1_uc = _avg(v1_rows, "unique_cluster_at_5")
    cat_summary = {
        cat: {
            "cases": len(rows),
            "ndcg_at_5": _avg(rows, "ndcg_at_5"),
            "mrr": _avg(rows, "mrr"),
            "unique_cluster_at_5": _avg(rows, "unique_cluster_at_5"),
        }
        for cat, rows in sorted(by_cat.items())
    }
    adv_cases = sum(1 for c in cases if c.get("category") in ADVERSARIAL_CATEGORIES)
    delta_ci = {
        metric: paired_bootstrap_ci(
            [float(r[metric]) for r in v2_rows],
            [float(r[metric]) for r in v1_rows],
            trials=bootstrap_trials,
        )
        for metric in CI_METRICS
    }
    return {
        "cases": len(cases),
        "adversarial_cases": adv_cases,
        "adversarial_share": round(adv_cases / len(cases), 4),
        "ndcg_at_5": v2_ndcg,
        "mrr": v2_mrr,
        "unique_cluster_at_5": v2_uc,
        "profile_routing_acc": round(sum(1 for r in v2_rows if r["profile_matched"]) / len(v2_rows), 4),
        "p50_latency_us": round(_percentile(latencies_us, 50.0), 2),
        "p95_latency_us": round(_percentile(latencies_us, 95.0), 2),
        "v1_baseline": {
            "ndcg_at_5": v1_ndcg,
            "mrr": v1_mrr,
            "unique_cluster_at_5": v1_uc,
        },
        "delta_vs_v1": {
            "ndcg_at_5": round(v2_ndcg - v1_ndcg, 4),
            "mrr": round(v2_mrr - v1_mrr, 4),
            "unique_cluster_at_5": round(v2_uc - v1_uc, 4),
        },
        "delta_ci_vs_v1": delta_ci,
        "by_category": cat_summary,
    }


def bench_loop_rerank(cases: list[dict]) -> dict:
    p4_base_sum = 0.0
    p4_loop_sum = 0.0
    t0 = time.perf_counter()
    iters = 200
    for it in range(iters):
        for c in cases:
            docs = [(d[0], d[1]) for d in c["docs"]]
            base = [float(d[2]) for d in c["docs"]]
            q_units = set(tokenize_cjk_latin(c["query"]))
            refined = refine_relevance_scores(docs, base, q_units, tokenize_cjk_latin)
            if it == 0:
                rels = [bool(d[3]) for d in c["docs"]]
                p4_base_sum += _precision_at_k(base, rels, 4)
                p4_loop_sum += _precision_at_k(refined, rels, 4)
    elapsed_us = (time.perf_counter() - t0) * 1e6 / (iters * max(len(cases), 1))
    n = max(len(cases), 1)
    return {
        "cases": len(cases),
        "p_at_4_base": round(p4_base_sum / n, 4),
        "p_at_4_loopcd": round(p4_loop_sum / n, 4),
        "delta_p_at_4": round((p4_loop_sum - p4_base_sum) / n, 4),
        "avg_latency_us": round(elapsed_us, 2),
    }


def bench_caliber(cases: list[dict]) -> dict:
    passed = 0
    t0 = time.perf_counter()
    iters = 200
    for it in range(iters):
        for c in cases:
            merged = merge_by_caliber(c["lists"], weighted=True)
            if it == 0:
                top_eng = merged[0].get("_engine") or merged[0].get("source", "")
                if caliber_of(top_eng) == c["expected_top_caliber"] and len(merged) == c["expected_unique_count"]:
                    passed += 1
    elapsed_us = (time.perf_counter() - t0) * 1e6 / (iters * max(len(cases), 1))
    return {
        "cases": len(cases),
        "exact_pass": passed,
        "avg_latency_us": round(elapsed_us, 2),
    }


def bench_independence(cases: list[dict]) -> dict:
    exact = 0
    total_raw = 0
    total_clusters = 0
    t0 = time.perf_counter()
    iters = 200
    for it in range(iters):
        for c in cases:
            res = cluster_sources(c["sources"])
            if it == 0:
                total_raw += len(c["sources"])
                total_clusters += res["independent_cluster_count"]
                if res["independent_cluster_count"] == c["expected_clusters"]:
                    exact += 1
    elapsed_us = (time.perf_counter() - t0) * 1e6 / (iters * max(len(cases), 1))
    return {
        "cases": len(cases),
        "exact_cluster_match": exact,
        "syndication_compression_ratio": round(1.0 - (total_clusters / max(total_raw, 1)), 4),
        "avg_latency_us": round(elapsed_us, 2),
    }


def bench_select(cases: list[dict]) -> dict:
    top3_families_no_mmr = 0
    top3_families_mmr = 0
    t0 = time.perf_counter()
    iters = 500
    for it in range(iters):
        for c in cases:
            views = [
                SourceView(
                    engine=v["engine"],
                    family=v["family"],
                    coverage=tuple(v["coverage"]),
                    prior=v["prior"],
                    score=v["score"],
                    samples=v["samples"],
                    p75_ms=v["p75_ms"],
                )
                for v in c["views"]
            ]
            by_eng = {v.engine: v.family for v in views}
            res_mmr = select_order(views, seeds=(c["seed"],), mmr_lambda=0.25)
            if it == 0:
                res_plain = select_order(views, seeds=(c["seed"],), mmr_lambda=0.0)
                top3_families_no_mmr += len({by_eng[e] for e in res_plain.order[:3]})
                top3_families_mmr += len({by_eng[e] for e in res_mmr.order[:3]})
    elapsed_us = (time.perf_counter() - t0) * 1e6 / (iters * max(len(cases), 1))
    n = max(len(cases), 1)
    return {
        "cases": len(cases),
        "top3_unique_families_plain": round(top3_families_no_mmr / n, 2),
        "top3_unique_families_mmr": round(top3_families_mmr / n, 2),
        "avg_latency_us": round(elapsed_us, 2),
    }


def bench_multihop(cases: list[dict]) -> dict:
    hits = 0
    t0 = time.perf_counter()
    iters = 200
    for it in range(iters):
        for c in cases:
            bridges = activate_bridge_terms(c["query"], c["seeds"], max_terms=3)
            if it == 0:
                if any(b["term"] == c["expected_bridge"] for b in bridges):
                    hits += 1
    elapsed_us = (time.perf_counter() - t0) * 1e6 / (iters * max(len(cases), 1))
    return {
        "cases": len(cases),
        "bridge_recall_at_3": round(hits / max(len(cases), 1), 4),
        "avg_latency_us": round(elapsed_us, 2),
    }


def check_gates(report: Mapping[str, Any]) -> list[str]:
    """Return list of failed CI gate descriptions (empty means PASS)."""
    failures: list[str] = []
    e2e = report["benchmarks"].get("end_to_end_ranking") or {}
    if e2e.get("cases", 0) < 300:
        failures.append(f"end_to_end_ranking cases={e2e.get('cases', 0)} < 300")
    if float(e2e.get("adversarial_share", 0.0)) < 0.30:
        failures.append(f"adversarial_share={e2e.get('adversarial_share')} < 0.30")
    if float(e2e.get("ndcg_at_5", 0.0)) < 0.85:
        failures.append(f"ndcg_at_5={e2e.get('ndcg_at_5')} < 0.85")
    if float(e2e.get("mrr", 0.0)) < 0.88:
        failures.append(f"mrr={e2e.get('mrr')} < 0.88")
    if float(e2e.get("unique_cluster_at_5", 0.0)) < 0.85:
        failures.append(f"unique_cluster_at_5={e2e.get('unique_cluster_at_5')} < 0.85")
    if float(e2e.get("profile_routing_acc", 0.0)) < 0.95:
        failures.append(f"profile_routing_acc={e2e.get('profile_routing_acc')} < 0.95")
    if float(e2e.get("p95_latency_us", 1e9)) > 5000.0:
        failures.append(f"p95_latency_us={e2e.get('p95_latency_us')} > 5000.0")
    delta = e2e.get("delta_vs_v1") or {}
    if float(delta.get("ndcg_at_5", -1.0)) < 0.0:
        failures.append(f"v2 regressed ndcg_at_5 vs v1: {delta.get('ndcg_at_5')}")
    if float(delta.get("unique_cluster_at_5", -1.0)) < 0.0:
        failures.append(f"v2 regressed unique_cluster_at_5 vs v1: {delta.get('unique_cluster_at_5')}")
    # 默认开启的排序改动必须拿出统计上站得住的提升：三项指标的 95% 置信区间下界都要 > 0。
    # 区间跨 0（含负）说明提升可能是噪声，只能留作开关，不许默认发。
    ci = e2e.get("delta_ci_vs_v1") or {}
    for metric in CI_METRICS:
        why = claim_gate(ci.get(metric))
        if why:
            failures.append(f"v2 default-on claim not significant on {metric}: {why}")
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run argo-rank offline benchmarks and optional CI gates.")
    parser.add_argument("--gate", action="store_true", help="Enforce CI quality & latency gates (non-zero exit on fail).")
    parser.add_argument("--no-write-baseline", action="store_true", help="Do not overwrite baseline.json.")
    parser.add_argument("--bootstrap-trials", type=int, default=BOOTSTRAP_TRIALS, help="Paired bootstrap resamples for the 95%% CI of delta (v2 − v1).")
    args = parser.parse_args(argv)

    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    report = {
        "package": "argo-rank",
        "dataset_version": data["version"],
        "benchmarks": {
            "loop_rerank": bench_loop_rerank(data["loop_rerank"]),
            "caliber_fusion": bench_caliber(data["caliber_fusion"]),
            "source_independence": bench_independence(data["source_independence"]),
            "select_algebra": bench_select(data["select_algebra"]),
            "multihop_bridge": bench_multihop(data["multihop_bridge"]),
            "end_to_end_ranking": bench_end_to_end(data.get("end_to_end_ranking") or [], bootstrap_trials=args.bootstrap_trials),
        },
    }
    if not args.no_write_baseline:
        BASELINE_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.gate:
        failures = check_gates(report)
        if failures:
            print("GATE FAILED:", "; ".join(failures), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
