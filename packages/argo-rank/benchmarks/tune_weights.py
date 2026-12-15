#!/usr/bin/env python3
"""Zero-dependency offline coordinate-descent weight calibrator for argo-rank profiles.

Uses simplex-projected coordinate descent with deterministic train/val split so weight
updates are accepted only when validation objective improves beyond a strict margin.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

BENCH_DIR = Path(__file__).resolve().parent
SRC = BENCH_DIR.parent / "src"
for p in (str(SRC), str(BENCH_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from argo_rank.rank import RANK_PROFILES, RankProfile, infer_rank_profile  # noqa: E402
from run_benchmarks import DATASET_PATH, prepare_end_to_end_items, score_end_to_end_case  # noqa: E402

WEIGHT_KEYS = ("relevance", "authority", "freshness", "completeness", "novelty")
MIN_WEIGHT = 0.02
MAX_WEIGHT = 0.65


def project_simplex(weights: Mapping[str, float]) -> dict[str, float]:
    """Clamp weights to [MIN_WEIGHT, MAX_WEIGHT] and renormalize to sum to 1.0."""
    clamped = {k: min(MAX_WEIGHT, max(MIN_WEIGHT, float(weights.get(k, MIN_WEIGHT)))) for k in WEIGHT_KEYS}
    total = sum(clamped.values())
    if total <= 0.0:
        eq = round(1.0 / len(WEIGHT_KEYS), 4)
        return {k: eq for k in WEIGHT_KEYS}
    normed = {k: round(v / total, 4) for k, v in clamped.items()}
    # Absorb 1e-4 rounding drift into the largest weight so sum == 1.0000 exactly.
    drift = round(1.0 - sum(normed.values()), 4)
    if drift != 0.0:
        lead = max(WEIGHT_KEYS, key=lambda k: normed[k])
        normed[lead] = round(normed[lead] + drift, 4)
    return normed


def evaluate_weights(
    cases: Sequence[Mapping[str, Any]],
    prepared_list: Sequence[list[dict[str, Any]]],
    profile_name: str,
    weights: Mapping[str, float],
) -> dict[str, float]:
    """Evaluate candidate 5-dim weights on a subset of cases."""
    if not cases:
        return {"objective": 0.0, "ndcg_at_5": 0.0, "mrr": 0.0, "unique_cluster_at_5": 0.0}
    base_profile = RANK_PROFILES[profile_name]
    cand_profile = RankProfile(
        name=base_profile.name,
        weights=dict(weights),
        prior_weight=base_profile.prior_weight,
        caliber_weights=base_profile.caliber_weights,
    )
    override = {profile_name: cand_profile}
    ndcg_sum = 0.0
    mrr_sum = 0.0
    uc_sum = 0.0
    for c, prep in zip(cases, prepared_list):
        r = score_end_to_end_case(c, prepared=prep, profile_override=override, v2_mode=True, fold_syndication=True)
        ndcg_sum += r["ndcg_at_5"]
        mrr_sum += r["mrr"]
        uc_sum += r["unique_cluster_at_5"]
    n = len(cases)
    ndcg = ndcg_sum / n
    mrr = mrr_sum / n
    uc = uc_sum / n
    obj = 0.55 * ndcg + 0.25 * mrr + 0.20 * uc
    return {
        "objective": round(obj, 5),
        "ndcg_at_5": round(ndcg, 4),
        "mrr": round(mrr, 4),
        "unique_cluster_at_5": round(uc, 4),
    }


def tune_profile(
    profile_name: str,
    cases: Sequence[Mapping[str, Any]],
    prepared_list: Sequence[list[dict[str, Any]]],
    *,
    steps: Sequence[float] = (0.06, 0.03, 0.015),
    min_val_gain: float = 0.005,
) -> dict[str, Any]:
    """Run deterministic train/val coordinate descent for one RankProfile."""
    # Deterministic 70/30 split; fall back to 2:1 modulo split for small profile buckets.
    train_pairs = [(c, p) for i, (c, p) in enumerate(zip(cases, prepared_list)) if (i % 10) < 7]
    val_pairs = [(c, p) for i, (c, p) in enumerate(zip(cases, prepared_list)) if (i % 10) >= 7]
    if not val_pairs and len(cases) >= 2:
        train_pairs = [(c, p) for i, (c, p) in enumerate(zip(cases, prepared_list)) if (i % 3) != 2]
        val_pairs = [(c, p) for i, (c, p) in enumerate(zip(cases, prepared_list)) if (i % 3) == 2]
    if not val_pairs:
        train_pairs = list(zip(cases, prepared_list))
        val_pairs = train_pairs

    train_c, train_p = [x[0] for x in train_pairs], [x[1] for x in train_pairs]
    val_c, val_p = [x[0] for x in val_pairs], [x[1] for x in val_pairs]

    init_w = project_simplex(RANK_PROFILES[profile_name].weights)
    init_train = evaluate_weights(train_c, train_p, profile_name, init_w)
    init_val = evaluate_weights(val_c, val_p, profile_name, init_w)

    best_w = dict(init_w)
    best_train = dict(init_train)

    for step in steps:
        improved = True
        while improved:
            improved = False
            for key in WEIGHT_KEYS:
                for delta in (step, -step):
                    cand = dict(best_w)
                    cand[key] = cand[key] + delta
                    cand = project_simplex(cand)
                    if cand == best_w:
                        continue
                    score = evaluate_weights(train_c, train_p, profile_name, cand)
                    if score["objective"] > best_train["objective"] + 1e-6:
                        best_w = cand
                        best_train = score
                        improved = True

    cand_val = evaluate_weights(val_c, val_p, profile_name, best_w)
    val_gain = round(cand_val["objective"] - init_val["objective"], 5)
    recommend = len(val_c) >= 3 and val_gain >= min_val_gain
    return {
        "profile": profile_name,
        "cases_total": len(cases),
        "cases_train": len(train_c),
        "cases_val": len(val_c),
        "current_weights": init_w,
        "tuned_weights": best_w,
        "train_before": init_train,
        "train_after": best_train,
        "val_before": init_val,
        "val_after": cand_val,
        "val_objective_gain": val_gain,
        "recommend_update": recommend,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline coordinate-descent weight calibrator for argo-rank.")
    parser.add_argument("--profile", default="all", help="Profile name or 'all'.")
    parser.add_argument("--min-val-gain", type=float, default=0.005, help="Min validation gain to recommend update.")
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    all_cases = data.get("end_to_end_ranking") or []
    grouped: dict[str, tuple[list[dict[str, Any]], list[list[dict[str, Any]]]]] = {}
    for c in all_cases:
        pname = infer_rank_profile(str(c["query"]), str(c.get("domain", "general"))).name
        prep = prepare_end_to_end_items(c)
        grouped.setdefault(pname, ([], []))
        grouped[pname][0].append(c)
        grouped[pname][1].append(prep)

    targets = list(RANK_PROFILES.keys()) if args.profile == "all" else [args.profile]
    results = []
    for pname in targets:
        if pname not in RANK_PROFILES:
            print(f"Unknown profile: {pname}", file=sys.stderr)
            return 2
        cases, preps = grouped.get(pname, ([], []))
        if not cases:
            continue
        results.append(tune_profile(pname, cases, preps, min_val_gain=args.min_val_gain))

    report = {
        "dataset_version": data.get("version"),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "profiles": results,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
