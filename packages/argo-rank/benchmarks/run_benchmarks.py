#!/usr/bin/env python3
"""Offline ablation & latency benchmark runner for argo-rank."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from argo_rank.local import activate_bridge_terms  # noqa: E402
from argo_rank.primitives import tokenize_cjk_latin  # noqa: E402
from argo_rank.rank import caliber_of, merge_by_caliber, refine_relevance_scores  # noqa: E402
from argo_rank.select import SourceView, select_order  # noqa: E402
from argo_rank.verify import cluster_sources  # noqa: E402

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "offline_suite.json"
BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"


def _precision_at_k(scores: list[float], rels: list[bool], k: int) -> float:
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:k]
    return sum(1 for i in order if rels[i]) / max(k, 1)


def bench_loop_rerank(cases: list[dict]) -> dict:
    p4_base_sum = 0.0
    p4_loop_sum = 0.0
    t0 = time.perf_counter()
    iters = 200
    for _ in range(iters):
        for c in cases:
            docs = [(d[0], d[1]) for d in c["docs"]]
            base = [float(d[2]) for d in c["docs"]]
            q_units = set(tokenize_cjk_latin(c["query"]))
            refined = refine_relevance_scores(docs, base, q_units, tokenize_cjk_latin)
            if _ == 0:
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
    for _ in range(iters):
        for c in cases:
            merged = merge_by_caliber(c["lists"], weighted=True)
            if _ == 0:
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
    for _ in range(iters):
        for c in cases:
            res = cluster_sources(c["sources"])
            if _ == 0:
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
    for _ in range(iters):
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
            if _ == 0:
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
    for _ in range(iters):
        for c in cases:
            bridges = activate_bridge_terms(c["query"], c["seeds"], max_terms=3)
            if _ == 0:
                if any(b["term"] == c["expected_bridge"] for b in bridges):
                    hits += 1
    elapsed_us = (time.perf_counter() - t0) * 1e6 / (iters * max(len(cases), 1))
    return {
        "cases": len(cases),
        "bridge_recall_at_3": round(hits / max(len(cases), 1), 4),
        "avg_latency_us": round(elapsed_us, 2),
    }


def main() -> int:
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
        },
    }
    BASELINE_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
