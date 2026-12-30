#!/usr/bin/env python3
"""research.py — 深度研究取证机（含社交舆情模式）"""
from __future__ import annotations
import copy
import hashlib
import json
import os
import re
import sys
import threading
import time
from bounded_run import run_bounded, TaskError
from typing import Any
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from search import super_search, rrf_merge, deduplicate_by_url
from research_strategy import resolve_route_strategy, should_use_local_first
from research_expand import (
    expand_query,
    decompose_query,
    _deduplicate_sub_queries,
    build_bridge_sub_queries,
)
from research_dossier import (
    detect_cross_references,
    build_dossier,
    synthesize_report,
)
from research_work_packages import (
    compile_work_packages,
    finalize_stage_cse,
    parse_work_packages,
    plan_stage_cse,
    stage_work_packages,
    packages_to_sub_queries,
)
from research_gates import evaluate_dossier_gates
from query_operators import attach_scope_to_items, query_scope_report, resolve_query_scope
_RESEARCH_EN_BOOSTS: tuple[str, ...] = ("octen", "anysearch", "github", "exa")
_RESEARCH_JA_KO_BOOSTS: tuple[str, ...] = ("anysearch", "local_bing")
_RESEARCH_ACADEMIC_BOOSTS: tuple[str, ...] = (
    "semantic_scholar", "arxiv", "openalex", "crossref", "google_scholar",
    "openreview", "biorxiv", "openaire",
)
_DOSSIER_CACHE_LOCK = threading.Lock()
_DOSSIER_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DOSSIER_INFLIGHT: dict[str, threading.Event] = {}
_DOSSIER_CACHE_TTL_S = 180.0
_DOSSIER_CACHE_MAX = 64

def clear_dossier_cache() -> None:
    """清空进程内深度研究 L1 缓存（测试或强制刷新用）。"""
    with _DOSSIER_CACHE_LOCK:
        _DOSSIER_CACHE.clear()

def _dossier_cache_key(
    query: str, num_sub_queries: int, max_results: int, depth: str, mode: str,
    profile: dict[str, Any] | None, budget: int | None, route_strategy: str | None,
    work_packages: Any, broaden: bool, cross_lingual_trace: bool, adaptive_hop: bool,
    use_cache: bool | None = None,
) -> str | None:
    from cache_guard import no_cache_enabled
    if use_cache is False or no_cache_enabled():
        return None
    if use_cache is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    prof_key = (profile or {}).get("key") or (profile or {}).get("name") or ""
    wp_sig = ""
    if work_packages:
        try:
            wp_sig = hashlib.sha1(
                json.dumps(work_packages, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
            ).hexdigest()[:16]
        except Exception:
            return None
    hop_key = "auto" if adaptive_hop is None else bool(adaptive_hop)
    # 画像层版本入键：ARGO_ACADEMIC_PROFILE 开关变化或画像规则升级时旧缓存自然失效
    try:
        from academic_profile import PROFILE_VERSION as _PV
    except ImportError:
        _PV = "none"
    _prof_flag = os.environ.get("ARGO_ACADEMIC_PROFILE", "1")
    raw = json.dumps([
        (query or "").strip().lower(), num_sub_queries, max_results, depth, mode,
        prof_key, budget, route_strategy or "", wp_sig,
        bool(broaden), bool(cross_lingual_trace), hop_key, _PV, _prof_flag,
    ], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()
_ACADEMIC_QUERY_RE = re.compile(
    r"(?i)(论文|文献|综述|引用网络|预印本|学术|期刊|会议论文|研究现状"
    r"|arxiv|semantic\s*scholar|literature( review)?|survey\b|preprint|"
    r"citation|doi\b|state.of.the.art)")

def _subquery_lang(query: str) -> str:
    """子查询主语言：ja/ko 按假名/谚文，en 看拉丁字符占比，其余 zh。"""
    q = query or ""
    if re.search(r"[\u3040-\u309f\u30a0-\u30ff]", q):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", q):
        return "ko"
    cjk = sum(1 for ch in q if "\u4e00" <= ch <= "\u9fff"); latin = sum(1 for ch in q if ch.isascii() and ch.isalpha())
    if cjk == 0 and latin > 0:
        return "en"
    if cjk > 0 and latin >= cjk * 2:
        return "en"
    return "zh"

def _subquery_lang_boosts(query: str,
                          profile: dict[str, Any] | None) -> list[str]:
    """子查询语言/学术意图 → 引擎前置清单（空 = 不干预）。"""
    if _ACADEMIC_QUERY_RE.search(query or "") or (
            profile or {}).get("key") == "academic":
        return list(_RESEARCH_ACADEMIC_BOOSTS)
    lang = _subquery_lang(query)
    if lang == "en":
        return list(_RESEARCH_EN_BOOSTS)
    if lang in ("ja", "ko"):
        return list(_RESEARCH_JA_KO_BOOSTS)
    return []

def collect_sources(sub_queries: list[dict[str, str]], max_results: int = 5,
                    timeout: int = 15, depth: str = "balanced",
                    mode: str = "auto",
                    engines_priority: list[str] | None = None,
                    profile: dict[str, Any] | None = None,
                    budget: int | None = None,
                    route_strategy: str | None = None,
                    straggler_grace_s: float = 5.0,
                    bound_s: float | None = None) -> dict[str, Any]:
    """对每个子查询并行执行搜索，返回聚合结果。"""
    all_results = []; engines_used = set(); sub_results = []; t0 = time.time()
    try:
        from cache import get_shared_cache
        shared_cache = get_shared_cache()
    except Exception:
        shared_cache = None
    try:
        from engine_policy import research_engine_hints
    except ImportError:
        research_engine_hints = None  # type: ignore
    prio = [e for e in (engines_priority or []) if e]
    def _boost_for(idx: int, sq: dict[str, str]) -> list[str]:
        boosts: list[str] = []
        if research_engine_hints and profile:
            boosts = list(research_engine_hints(profile, idx) or [])
        elif prio:
            if idx <= 0:
                boosts = prio[:3]
            else:
                n = len(prio); start = (idx - 1) % n; boosts = [prio[(start + i) % n] for i in range(min(2, n))]
        prefs_all = sq.get("preferred_engines") or []
        if not prefs_all:
            pref = sq.get("preferred_engine")
            if pref and pref != "auto":
                prefs_all = [pref]
        if prefs_all:
            return list(prefs_all) + [e for e in boosts if e not in prefs_all]
        lang_boosts = _subquery_lang_boosts(sq.get("query") or "", profile)
        if lang_boosts:
            boosts = list(lang_boosts) + [e for e in boosts
                                          if e not in lang_boosts]
        return boosts
    def _search_one(sq: dict[str, str], idx: int = 0) -> dict[str, Any]:
        boosts = _boost_for(idx, sq); strategy = resolve_route_strategy(route_strategy, mode); use_local_first = should_use_local_first(strategy)
        prof_key = (profile or {}).get("key") or ""
        sq_strat = str(sq.get("strategy") or "")
        if prof_key == "academic" or sq_strat == "academic" or _ACADEMIC_QUERY_RE.search(sq.get("query") or ""):
            sq_intent: str | None = "academic"
        elif prof_key == "social" or sq_strat == "social":
            sq_intent = "social"
        else:
            sq_intent = None
        def _run(engine_override: str | None, boost_override: list[str] | None) -> dict:
            corpus_dir = os.environ.get("ARGO_RESEARCH_CORPUS") or ""
            if corpus_dir:
                from corpus_search import search as corpus_search
                hits = corpus_search(sq["query"], corpus_dir, max_results)
                return {
                    "results": hits,
                    "engines_used": ["corpus"] if hits else [],
                    "elapsed_ms": 0,
                    "cached": False,
                    "domain": "corpus",
                    "route_reason": "corpus_mode",
                }
            return super_search(
                sq["query"], n=max_results, timeout=timeout,
                depth=depth, mode=mode, skip_cache=False,
                cache=shared_cache,
                engine=engine_override or "auto",
                context="research",
                local_first=engine_override == "local_search",
                engines_boost=boost_override or boosts,
                academic_pipe=(sq_intent == "academic"),
                declared_intent=sq_intent,
                envelope=False,
            )
        result = None; upgraded = False
        if use_local_first:
            result = _run("local_search", None)
            if len(result.get("results", [])) < min(3, max_results):
                result = _run(None, None); upgraded = True
        if result is None:
            result = _run(None, None)
        out = {
            "sub_query": sq["query"],
            "intent": sq["intent"],
            "strategy": sq["strategy"],
            "engine_hint": "auto",
            "engines_boost": boosts,
            "declared_intent": sq_intent,
            "results": result.get("results", []),
            "engines_used": result.get("engines_used", []),
            "elapsed_ms": result.get("elapsed_ms", 0),
            "cached": result.get("cached", False),
            "upgraded_to_full": upgraded,
            "route_strategy": strategy,
            "domain": result.get("domain") or "",
            "route_reason": result.get("route_reason") or "",
        }
        if not out["results"]:
            raw_errs = result.get("errors")
            if raw_errs:
                if isinstance(raw_errs, dict):
                    parts = [f"{k}: {v}" for k, v in raw_errs.items() if v]
                elif isinstance(raw_errs, (list, tuple)):
                    parts = [str(e) for e in raw_errs if e]
                else:
                    parts = [str(raw_errs)]
                if parts:
                    out["error"] = "; ".join(parts[:3])
        if sq.get("package_id"):
            out["package_id"] = sq["package_id"]
        return out
    active_queries = sub_queries; budget_exhausted = False
    if budget is not None and budget > 0 and len(sub_queries) > budget:
        active_queries = sub_queries[:budget]
        budget_exhausted = True
    if not active_queries:
        return {
            "merged_results": [],
            "sub_results": [],
            "engines_used": [],
            "total_results": 0,
            "elapsed_ms": int((time.time() - t0) * 1000),
            "budget_exhausted": budget_exhausted,
            "budget_limit": budget,
        }
    def _fail_sub(sq: dict, message: str) -> dict:
        fail = {
            "sub_query": sq["query"],
            "intent": sq["intent"],
            "strategy": sq["strategy"],
            "results": [],
            "engines_used": [],
            "error": message,
            "elapsed_ms": 0,
        }
        if sq.get("package_id"):
            fail["package_id"] = sq["package_id"]
        return fail
    import math
    items = list(enumerate(active_queries)); bound = float(bound_s) if bound_s is not None else float(timeout * 2 + 5); grace = max(0.0, float(straggler_grace_s or 0.0))
    finished, unfinished = run_bounded(
        items, lambda pair: _search_one(pair[1], pair[0]),
        bound, max_workers=min(len(items), 8),
        quorum_ratio=0.75 if grace > 0 else None,
        straggler_grace_s=grace if grace > 0 else None,
    )
    quorum_reached = (
        grace > 0 and len(items) >= 2
        and len(finished) >= math.ceil(len(items) * 0.75)
    )
    for (_i, sq), value in finished:
        if isinstance(value, TaskError):
            sub_results.append(_fail_sub(sq, str(value.exc))); continue
        sub_results.append(value); all_results.extend(value["results"]); engines_used.update(value["engines_used"])
    for _i, sq in unfinished:
        if quorum_reached:
            fail = _fail_sub(sq, f"cancelled_straggler (grace {grace:.1f}s)")
            fail["status"] = "cancelled_straggler"; sub_results.append(fail)
        else:
            sub_results.append(_fail_sub(sq, f"timeout (>{bound:.0f}s)"))
    result_lists = [sr["results"] for sr in sub_results if sr["results"]]
    _q_hint = (sub_queries[0].get("query") or "") if sub_queries else ""
    _dom_hint = (profile or {}).get("key") or "general"
    merged, syndication_folded = _merge_research_results(
        result_lists, query=_q_hint, domain=_dom_hint, fold_syndication=True,
    )
    out_coll = {
        "merged_results": merged[:max_results * 3],
        "sub_results": sub_results,
        "engines_used": sorted(engines_used),
        "total_results": len(merged),
        "elapsed_ms": int((time.time() - t0) * 1000),
        "budget_exhausted": budget_exhausted,
        "budget_limit": budget,
    }
    if syndication_folded > 0:
        out_coll["syndication_folded"] = syndication_folded
    return out_coll

def _merge_research_results(
    result_lists: list[list[dict[str, Any]]],
    *,
    query: str = "",
    domain: str = "general",
    fold_syndication: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """合并多子查询结果：启用 ARGO_RANK_V2 时按意图口径加权融合并折叠跨子查询通稿。"""
    from engine_env import env_flag
    v2_on = env_flag("ARGO_RANK_V2", default=True)
    if len(result_lists) > 1:
        if v2_on:
            import _argo_rank_bridge  # noqa: F401
            from argo_rank.rank.profiles import infer_rank_profile
            rp = infer_rank_profile(query, domain)
            merged = rrf_merge(result_lists, caliber_weights=rp.caliber_weights)
        else:
            merged = rrf_merge(result_lists)
    elif result_lists:
        merged = deduplicate_by_url(result_lists[0])
    else:
        return [], 0
    folded = 0
    if fold_syndication and v2_on and len(merged) >= 3 and env_flag("ARGO_SYNDICATION_FOLD", default=True):
        import _argo_rank_bridge  # noqa: F401
        from argo_rank.rank.five_dim import fold_syndicated_results
        merged, folded = fold_syndicated_results(merged)
    return merged, folded


def _backfill_collection_counts(collection: dict[str, Any], hop: dict[str, Any], total_results: int) -> None:
    """二轮（桥接/溯源）后回填三计数。

    total_results 由调用方在截断之前数好，与一轮 collect_sources 的
    total_results=len(merged) 同口径。merged_results 仍是截断后的交付列表。
    """
    collection["total_results"] = int(total_results)
    engines = set(collection.get("engines_used") or [])
    engines.update(hop.get("engines_used") or [])
    collection["engines_used"] = sorted(str(e) for e in engines)
    collection["elapsed_ms"] = int(collection.get("elapsed_ms") or 0) + int(hop.get("elapsed_ms") or 0)

def _format_gap_error(raw: Any, limit: int = 80) -> str:
    """将子查询错误收敛为单行脱敏摘要，防止多行异常破坏报告或泄露凭据。"""
    text = " ".join(str(raw or "").split())
    if not text:
        return ""
    try:
        from secret_guard import redact_text
        text = redact_text(text)
    except ImportError:
        pass
    return text[:limit]

def identify_gaps(sub_results: list[dict[str, Any]], query: str) -> list[str]:
    """识别搜索结果中的知识缺口。"""
    import re
    gaps = []
    for sr in sub_results:
        if not sr["results"]:
            err = _format_gap_error(sr.get("error"))
            if err:
                gaps.append(f"子查询「{sr['intent']}」失败（{err}）：{sr['sub_query'][:40]}")
            else:
                gaps.append(f"子查询「{sr['intent']}」无结果：{sr['sub_query'][:40]}")
        elif len(sr["results"]) < 2:
            gaps.append(f"子查询「{sr['intent']}」结果稀少（仅 {len(sr['results'])} 条）")
    all_sources = set()
    for sr in sub_results:
        for r in sr["results"]:
            src = r.get("source", "")
            if src:
                all_sources.add(src)
    if len(all_sources) < 3:
        gaps.append(
            f"来源多样性不足：仅 {len(all_sources)} 个引擎有结果"
            f"（{', '.join(all_sources)}）"
        )
    year_match = re.search(r"20\d{2}", query)
    if year_match:
        target_year = year_match.group()
        has_recent = any(
            target_year in (r.get("title", "") + r.get("snippet", ""))
            for sr in sub_results
            for r in sr["results"]
        )
        if not has_recent:
            gaps.append(f"未找到 {target_year} 年的直接相关内容")
    return gaps

def merge_collections(parts: list[dict[str, Any]], max_results: int) -> dict[str, Any]:
    """合并分阶段采集结果。"""
    sub_results: list[dict[str, Any]] = []
    engines: set[str] = set()
    elapsed = 0; budget_exhausted = False; budget_limit = None
    lists: list[list[dict[str, Any]]] = []
    for p in parts:
        sub_results.extend(p.get("sub_results") or []); engines.update(p.get("engines_used") or []); elapsed += int(p.get("elapsed_ms") or 0); budget_exhausted = budget_exhausted or bool(p.get("budget_exhausted"))
        if p.get("budget_limit") is not None:
            budget_limit = p.get("budget_limit")
        if p.get("merged_results"):
            lists.append(p["merged_results"])
    _q_hint = (sub_results[0].get("sub_query") or "") if sub_results else ""
    _dom_hint = (sub_results[0].get("domain") or "general") if sub_results else "general"
    merged, syndication_folded = _merge_research_results(
        lists, query=_q_hint, domain=_dom_hint, fold_syndication=True,
    )
    out_coll = {
        "merged_results": merged[: max_results * 3],
        "sub_results": sub_results,
        "engines_used": sorted(engines),
        "total_results": len(merged),
        "elapsed_ms": elapsed,
        "budget_exhausted": budget_exhausted,
        "budget_limit": budget_limit,
    }
    if syndication_folded > 0:
        out_coll["syndication_folded"] = syndication_folded
    return out_coll

def _expand_sub_queries(
    query: str,
    num_sub_queries: int,
    profile: dict[str, Any] | None,
) -> list[dict[str, str]]:
    sub_queries: list[dict[str, str]] = []
    if profile:
        try:
            from topic_research_profiles import build_profile_sub_queries
            sub_queries = build_profile_sub_queries(query, profile, num_sub_queries)
        except Exception:
            sub_queries = []
    heuristic = expand_query(query, num_sub_queries); seen_q = {sq["query"] for sq in sub_queries}
    for sq in heuristic:
        if len(sub_queries) >= num_sub_queries:
            break
        if sq["query"] not in seen_q:
            sub_queries.append(sq); seen_q.add(sq["query"])
    if not sub_queries:
        sub_queries = heuristic
    return _deduplicate_sub_queries(sub_queries[:num_sub_queries])

def _hits_by_package(part: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for sr in part.get("sub_results") or []:
        pid = str(sr.get("package_id") or ""); bucket = grouped.setdefault(pid, [])
        for hit in sr.get("results") or []:
            if isinstance(hit, dict):
                bucket.append(hit)
    return grouped

def _collect_work_packages(
    packages: list[dict[str, Any]],
    max_results: int,
    timeout: int,
    depth: str,
    mode: str,
    engines_priority: list[str] | None,
    profile: dict[str, Any] | None,
    budget: int | None,
    route_strategy: str | None,
    straggler_grace_s: float = 5.0,
    deadline: float | None = None,
    allow_recompute: bool = False, scope_suffix: str = "",
) -> tuple[dict[str, Any], list[list[str]], list[str]]:
    """按阶段取证。budget 仍是包个数上限；search_budget 是包内检索步数。"""
    from research_control import (
        decide_stop,
        ensure_counter_package,
        package_outcome,
        package_search_plan,
        skipped_outcome,
    )
    packages = ensure_counter_package(packages)
    compiled = compile_work_packages(packages, allow_recompute=allow_recompute)
    stages = compiled["stages"]
    warnings = compiled["warnings"]
    source_grades = (profile or {}).get("source_grades") if profile else None; remaining = budget
    parts: list[dict[str, Any]] = []
    exhausted = False
    stage_ids: list[list[str]] = []
    outcomes: list[dict[str, Any]] = []
    seen: set[str] = set()
    accumulated: list[dict[str, Any]] = []
    stop_reason = ""
    skipped_ids: list[str] = []
    cse_cache: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    runtime_dedup_saved = 0
    stage_deadline = (deadline if deadline is not None
                      else time.time() + float(timeout) * 3)
    def _record_skipped(pending: list[dict[str, Any]], reason: str) -> None:
        for pkg in pending:
            pid = pkg["id"]
            if pid in seen:
                continue
            seen.add(pid); outcomes.append(skipped_outcome(pkg, reason)); skipped_ids.append(pid)
    for idx, stage in enumerate(stages):
        if stop_reason:
            _record_skipped(stage, stop_reason); continue
        left_s = stage_deadline - time.time()
        if left_s <= 0:
            stop_reason = "stage_budget"; _record_skipped(stage, "stage_budget"); continue
        if remaining is not None and remaining <= 0:
            exhausted = True; _record_skipped(stage, "package_budget"); continue
        take = stage if remaining is None else stage[:remaining]
        left_out = [] if remaining is None else stage[len(take):]
        if remaining is not None:
            remaining -= len(take)
            if left_out:
                exhausted = True
        logical_queries: list[dict[str, str]] = []
        plans: list[tuple[dict[str, Any], list[dict[str, str]], bool]] = []
        for pkg in take:
            executed, truncated = package_search_plan(pkg); executed = attach_scope_to_items(executed, scope_suffix); plans.append((pkg, executed, truncated)); logical_queries.extend(executed)
        physical_queries, exec_key_buckets, stage_aliases, reused_sub_results, saved = plan_stage_cse(logical_queries, cse_cache)
        runtime_dedup_saved += saved
        stage_ids.append([pkg["id"] for pkg in take])
        raw_part = collect_sources(
            physical_queries,
            max_results, max(1, min(int(timeout), int(left_s))), depth, mode,
            engines_priority=engines_priority,
            profile=profile,
            budget=None,
            route_strategy=route_strategy,
            straggler_grace_s=straggler_grace_s,
            bound_s=max(1.0, left_s),
        ) if physical_queries else None
        part = finalize_stage_cse(
            raw_part, exec_key_buckets, stage_aliases, reused_sub_results, cse_cache,
            max_results=max_results, deduplicate_fn=deduplicate_by_url,
        )
        parts.append(part); grouped = _hits_by_package(part)
        for pkg, executed, truncated in plans:
            outcome = package_outcome(
                pkg, executed, truncated, grouped.get(pkg["id"], []), source_grades,
            )
            outcomes.append(outcome); seen.add(pkg["id"]); accumulated.extend(grouped.get(pkg["id"], []))
        if left_out:
            _record_skipped(left_out, "package_budget")
        ran = [item for item in outcomes if item.get("execution") == "ran"]; reason = decide_stop(accumulated, ran, source_grades)
        pending_counter = any(
            p.get("role") == "counter"
            for later in stages[idx + 1:] for p in later
        )
        if reason in ("only_retellings", "budget_exhausted") and pending_counter:
            reason = ""
        stop_reason = reason or stop_reason
        if not stop_reason and time.time() >= stage_deadline:
            stop_reason = "stage_budget"
    collection = merge_collections(parts, max_results) if parts else {
        "merged_results": [], "sub_results": [], "engines_used": [],
        "total_results": 0, "elapsed_ms": 0,
        "budget_exhausted": True, "budget_limit": budget,
    }
    if exhausted:
        collection["budget_exhausted"] = True; collection["budget_limit"] = budget
    collection["work_packages_effective"] = packages
    plan_summary = {
        "effects": compiled["effects"],
        "preflight_issues": compiled["preflight_issues"],
        "rewrites": compiled["rewrites"],
        "stats": {**compiled["stats"], "runtime_dedup_saved": runtime_dedup_saved},
    }
    collection["work_package_plan"] = plan_summary
    collection["search_control"] = {
        "stop_reason": stop_reason,
        "skipped_package_ids": skipped_ids,
        "packages": outcomes,
    }
    return collection, stage_ids, warnings

def _attach_profile_and_plan(
    report: dict[str, Any],
    profile: dict[str, Any] | None,
    engines_priority: list[str],
    vertical_engines: list[str],
    plan_info: dict[str, Any] | None,
    rewrite_result: dict[str, Any] | None,
) -> None:
    if profile:
        try:
            from topic_research_profiles import profile_meta
            meta = profile_meta(profile)
        except Exception:
            meta = {
                "name": profile.get("name"),
                "discipline": profile.get("discipline"),
                "quality_gates": profile.get("quality_gates") or [],
                "report_sections": profile.get("report_sections") or [],
                "source_grades": profile.get("source_grades") or {},
                "engines_priority": engines_priority,
                "vertical_engines": vertical_engines,
            }
        report["topic_profile"] = meta.get("name"); report["topic_profile_key"] = profile.get("key"); report["discipline"] = meta.get("discipline"); report["quality_gates"] = meta.get("quality_gates") or []
        report["report_sections"] = meta.get("report_sections") or []; report["source_grades"] = meta.get("source_grades") or {}; report["engines_priority"] = meta.get("engines_priority") or engines_priority
        report["vertical_engines"] = meta.get("vertical_engines") or vertical_engines
        if meta.get("discipline") == "finance":
            report["disclaimer"] = (
                "本输出基于公开检索结果整理，供研究线索与信息核验，"
                "不构成投资建议；关键数据请回源核对。"
            )
        if meta.get("discipline") == "academic":
            report["academic_discipline"] = {
                "no_fabricated_doi": True,
                "separate_evidence_layers": True,
                "note": "公开摘要≠已审稿结论；DOI/期刊要求须回官方核验",
            }
    if plan_info is not None:
        report["plan"] = plan_info; plan_lims = plan_info.get("limitations") or []
        if plan_lims:
            report.setdefault("plan_limitations", plan_lims)
    if rewrite_result and rewrite_result.get("rewritten"):
        report["rewritten_query"] = {
            "original": rewrite_result["original"],
            "rewritten": rewrite_result["rewritten"],
            "confidence": rewrite_result["confidence"],
            "reason": rewrite_result["reason"],
        }

def _attach_evidence_loop(report: dict[str, Any], collection: dict[str, Any]) -> None:
    try:
        from evidence_loop import gate_results
        all_results: list[dict[str, Any]] = []
        sub_results = collection.get("sub_results") or []
        domain_counts: dict[str, int] = {}
        for sr in sub_results:
            sr_domain = (sr.get("domain") or "").strip()
            if sr_domain:
                domain_counts[sr_domain] = domain_counts.get(sr_domain, 0) + 1
            for r in (sr.get("results") or [])[:3]:
                if isinstance(r, dict):
                    all_results.append(r); d = (r.get("domain") or "").strip()
                    if d:
                        domain_counts[d] = domain_counts.get(d, 0) + 1
        domain = max(domain_counts, key=domain_counts.get) if domain_counts else ""; gate = gate_results(all_results, domain or None); report["fetch_required"] = gate["fetch_required"]; pending = []
        for sr in sub_results:
            for r in (sr.get("results") or [])[:3]:
                if isinstance(r, dict) and r.get("fetch_suggested"):
                    pending.append({
                        "sub_query": sr.get("sub_query") or sr.get("query") or sr.get("intent") or "",
                        "title": (r.get("title") or "")[:120],
                        "url": r.get("url"),
                        "snippet": (r.get("snippet") or "")[:160],
                    })
        report["evidence_loop"] = {
            "high_consequence_domain": gate["high_consequence_domain"],
            "pending_fetch": pending,
            "verified_count": gate["verified_count"],
            "pending_count": gate["pending_count"],
            "note": (
                "高后果研究建议先核验 pending_fetch 中的信源再下结论；"
                "可用 --verify 对本报告 top 结果执行 fetch 回填。"
                if gate["fetch_required"] and pending else
                "日常研究：结果已含证据分，关键主张仍建议回源核对。"
            ),
        }
    except Exception as e:
        import logging
        logging.getLogger("unified_search").warning(
            "研究证据门控跳过: %s（fetch_required/pending_fetch 本次不可用）",
            type(e).__name__)

def _auto_hop_wanted(collection: dict[str, Any], mode: str, depth: str) -> bool:
    """未显式指定 adaptive_hop 时的自动判据：常规档且首轮证据稀疏/有失败子查询。"""
    raw = os.environ.get("ARGO_RESEARCH_AUTO_HOP", "").strip().lower()
    if raw in ("0", "false", "no", "off", "disable", "disabled"):
        return False
    if str(mode or "").lower() in ("fast", "budget") or str(depth or "").lower() == "fast":
        return False
    merged = collection.get("merged_results") or []
    if not merged:
        return False
    subs = collection.get("sub_results") or []
    sparse = len(merged) < 3 or any(len(sr.get("results") or []) < 2 for sr in subs)
    failed = any(not (sr.get("results") or []) and sr.get("error") for sr in subs)
    return bool(sparse or failed)


def deep_research(query: str, num_sub_queries: int = 4, max_results: int = 5,
                  timeout: int = 15, depth: str = "balanced",
                  mode: str = "auto",
                  profile: dict[str, Any] | None = None,
                  budget: int | None = None,
                  route_strategy: str | None = None,
                  work_packages: Any = None,
                  allow_recompute: bool = False,
                  broaden: bool = False,
                  cross_lingual_trace: bool = False,
                  straggler_grace_s: float = 5.0,
                  adaptive_hop: bool | None = None,
                  use_cache: bool | None = None) -> dict[str, Any]:
    """执行取证。有工作包则按依赖分阶段；否则扩词检索。产出 dossier。"""
    ckey = None if allow_recompute else _dossier_cache_key(
        query, num_sub_queries, max_results, depth, mode,
        profile, budget, route_strategy, work_packages,
        broaden, cross_lingual_trace, adaptive_hop, use_cache=use_cache,
    )
    inflight_ev: threading.Event | None = None
    if ckey is not None:
        while True:
            with _DOSSIER_CACHE_LOCK:
                hit = _DOSSIER_CACHE.get(ckey)
                if hit is not None and (time.monotonic() - hit[0]) < _DOSSIER_CACHE_TTL_S:
                    out = copy.deepcopy(hit[1])
                    out["dossier_cached"] = True
                    return out
                wait_ev = _DOSSIER_INFLIGHT.get(ckey)
                if wait_ev is None:
                    inflight_ev = threading.Event()
                    _DOSSIER_INFLIGHT[ckey] = inflight_ev
                    break
            wait_ev.wait(timeout=max(5.0, float(timeout)))
    try:
        report = _deep_research_impl(
            query, num_sub_queries=num_sub_queries, max_results=max_results,
            timeout=timeout, depth=depth, mode=mode, profile=profile,
            budget=budget, route_strategy=route_strategy,
            work_packages=work_packages, allow_recompute=allow_recompute,
            broaden=broaden, cross_lingual_trace=cross_lingual_trace,
            straggler_grace_s=straggler_grace_s, adaptive_hop=adaptive_hop,
        )
        if ckey is not None and not report.get("recompute_expected"):
            with _DOSSIER_CACHE_LOCK:
                if len(_DOSSIER_CACHE) >= _DOSSIER_CACHE_MAX:
                    _DOSSIER_CACHE.pop(next(iter(_DOSSIER_CACHE)), None)
                _DOSSIER_CACHE[ckey] = (time.monotonic(), copy.deepcopy(report))
        return report
    finally:
        if ckey is not None and inflight_ev is not None:
            with _DOSSIER_CACHE_LOCK:
                _DOSSIER_INFLIGHT.pop(ckey, None)
            inflight_ev.set()

def _deep_research_impl(query: str, num_sub_queries: int = 4, max_results: int = 5,
                        timeout: int = 15, depth: str = "balanced",
                        mode: str = "auto",
                        profile: dict[str, Any] | None = None,
                        budget: int | None = None,
                        route_strategy: str | None = None,
                        work_packages: Any = None,
                        allow_recompute: bool = False,
                        broaden: bool = False,
                        cross_lingual_trace: bool = False,
                        straggler_grace_s: float = 5.0,
                        adaptive_hop: bool | None = None) -> dict[str, Any]:
    """deep_research 内部实现（由 L1 缓存与单飞去重包裹）。"""
    import time as _time
    _deadline = _time.time() + timeout * 3; original_query = query; engines_priority = list((profile or {}).get("engines_priority") or []); vertical_engines = list((profile or {}).get("vertical_engines") or [])
    _topic, _scope_suffix, _query_ops = resolve_query_scope(original_query)  # shift-left：入口解析一次，扩词/桥接/跨语言/工作包统一继承
    plan_info: dict[str, Any] | None = None
    try:
        if _time.time() < _deadline:
            from plan import build_plan
            plan_info = build_plan(
                _topic, mode=mode, depth=depth, max_results=max_results,
                context="research",
            )
    except Exception:
        plan_info = None
    rewrite_result = None
    try:
        if _time.time() < _deadline:
            from query_rewriter import rewrite_query as do_rewrite
            rewrite_result = do_rewrite(_topic)
            if rewrite_result["rewritten"] and rewrite_result["confidence"] >= 0.7:
                _topic = rewrite_result["rewritten"]
    except Exception:
        pass
    packages: list[dict[str, Any]] = []
    if work_packages:
        packages = parse_work_packages(work_packages)
    stage_ids: list[list[str]] = []
    package_warnings: list[str] = []
    if packages:
        collection, stage_ids, package_warnings = _collect_work_packages(
            packages, max_results, timeout, depth, mode,
            engines_priority or None, profile, budget, route_strategy,
            straggler_grace_s=straggler_grace_s,
            deadline=_deadline,
            allow_recompute=allow_recompute,
            scope_suffix=_scope_suffix,
        )
        packages = collection.get("work_packages_effective") or packages
        sub_queries = [
            {
                "query": sr.get("sub_query") or "",
                "intent": sr.get("intent") or "",
                "strategy": sr.get("strategy") or "work_package",
            }
            for sr in (collection.get("sub_results") or [])
        ]
        if not sub_queries:
            sub_queries = packages_to_sub_queries(packages)
    else:
        sub_queries = _expand_sub_queries(_topic, num_sub_queries, profile)
        collection = collect_sources(
            attach_scope_to_items(sub_queries, _scope_suffix), max_results, timeout, depth, mode,
            engines_priority=engines_priority or None,
            profile=profile,
            budget=budget,
            route_strategy=route_strategy,
            straggler_grace_s=straggler_grace_s,
        )
    hop_auto = adaptive_hop is None
    if hop_auto:
        adaptive_hop = _auto_hop_wanted(collection, mode, depth)
    bridge_hop_info: dict[str, Any] | None = None
    if adaptive_hop and not packages and _time.time() < _deadline and collection.get("merged_results"):
        existing_qs = {sq["query"] for sq in sub_queries}
        bridge_subs, bridge_terms = build_bridge_sub_queries(
            _topic,
            collection["merged_results"],
            max_sub=2,
            existing_queries=existing_qs,
        )
        added_count = 0
        if bridge_subs:
            hop_collection = collect_sources(
                attach_scope_to_items(bridge_subs, _scope_suffix), max_results, timeout, depth, mode,
                engines_priority=engines_priority or None,
                profile=profile,
                budget=budget,
                route_strategy=route_strategy,
                straggler_grace_s=straggler_grace_s,
            )
            collection["sub_results"].extend(hop_collection["sub_results"])
            sub_queries.extend(bridge_subs); added_count = len(hop_collection.get("merged_results", [])); result_lists = [sr["results"] for sr in collection["sub_results"] if sr.get("results")]
            from search_rank import local_five_dim_rerank
            _hop_dom = (profile or {}).get("key") or "general"
            if result_lists:
                merged_full, _ = _merge_research_results(
                    result_lists, query=_topic, domain=_hop_dom, fold_syndication=True,
                )
                total_before_cap = len(merged_full)
                merged_hop = merged_full[:max_results * 3]
            else:
                merged_hop = []
                total_before_cap = int(collection.get("total_results") or 0)
            if merged_hop and bridge_terms:
                ctx_terms = [t["term"] for t in bridge_terms if t.get("term")]
                merged_hop = local_five_dim_rerank(
                    _topic, merged_hop,
                    domain=(profile or {}).get("key") or "general",
                    top_n=max_results * 3,
                    context_terms=ctx_terms,
                )
            collection["merged_results"] = merged_hop
            _backfill_collection_counts(collection, hop_collection, total_before_cap)
        bridge_hop_info = {
            "enabled": True,
            "auto": hop_auto,
            "triggered": bool(bridge_subs),
            "bridge_terms": bridge_terms,
            "sub_queries_added": [sq["query"] for sq in attach_scope_to_items(bridge_subs, _scope_suffix)],
            "added_results": added_count,
        }
    trace_report: dict[str, Any] | None = None
    try:
        from cross_lingual_trace import (
            assess_cross_lingual_need,
            build_cross_lingual_trace_queries,
            synthesize_cross_lingual_evidence,
        )
        assess = assess_cross_lingual_need(
            _topic,
            collection.get("merged_results", []),
            domain=(profile or {}).get("key") or "",
            force_trace=bool(cross_lingual_trace or broaden),
        )
        should_trace = cross_lingual_trace or (not packages and (broaden or assess["needed"]))
        if should_trace and _time.time() < _deadline:
            trace_subs = []
            _trace_domain = str((profile or {}).get("key") or "")
            for t_lang in assess.get("target_langs", ["en"])[:2]:
                trace_subs.extend(build_cross_lingual_trace_queries(_topic, target_lang=t_lang, domain=_trace_domain))
            existing_queries = {sq["query"] for sq in sub_queries}; trace_subs = [sq for sq in trace_subs if sq["query"] not in existing_queries]
            if trace_subs:
                _left_s = max(1.0, _deadline - _time.time())
                trace_collection = collect_sources(
                    attach_scope_to_items(trace_subs, _scope_suffix), max_results, max(1, min(timeout, int(_left_s))), depth, mode,
                    engines_priority=engines_priority or None,
                    profile=profile, budget=budget, route_strategy=route_strategy,
                    bound_s=_left_s,
                )
                collection["sub_results"].extend(trace_collection["sub_results"])
                sub_queries.extend(trace_subs)
                trace_report = synthesize_cross_lingual_evidence(
                    collection.get("merged_results", []),
                    trace_collection.get("merged_results", []),
                    _topic,
                )
                result_lists = [sr["results"] for sr in collection["sub_results"] if sr.get("results")]
                if result_lists:
                    merged_full, _ = _merge_research_results(
                        result_lists,
                        query=_topic,
                        domain=(profile or {}).get("key") or "general",
                        fold_syndication=True,
                    )
                    total_before_cap = len(merged_full)
                    collection["merged_results"] = merged_full[:max_results * 3]
                else:
                    total_before_cap = int(collection.get("total_results") or 0)
                _backfill_collection_counts(collection, trace_collection, total_before_cap)
    except Exception as _trace_err:
        import logging
        logging.getLogger("unified_search").warning("跨语言长程溯源跳过: %s", _trace_err)
    gaps = identify_gaps(collection["sub_results"], _topic); source_grades = (profile or {}).get("source_grades") if profile else None
    all_file_inputs: list[dict[str, Any]] = []
    recompute_results: list[dict[str, Any]] = []
    recompute_expected = False
    if packages:
        for p in packages:
            if _time.time() >= _deadline:
                break
            all_file_inputs.extend(p.get("file_inputs") or []); rec = p.get("recompute")
            if rec:
                recompute_expected = True
                try:
                    if rec.get("sql"):
                        from recompute import run_recompute_sql
                        res = run_recompute_sql(
                            rec["sql"],
                            p.get("file_inputs") or [],
                            limit=rec.get("limit", 200),
                            all_varchar=bool(rec.get("all_varchar")),
                            max_mem_mb=rec["budget"]["max_mem_mb"],
                            allow_exec=allow_recompute,
                        )
                    else:
                        from recompute import run_recompute
                        res = run_recompute(
                            rec["script"],
                            p.get("file_inputs") or [],
                            timeout_s=rec["budget"]["timeout_s"],
                            max_mem_mb=rec["budget"]["max_mem_mb"],
                            allow_exec=allow_recompute,
                        )
                except Exception as e:  # 执行器自身异常不入账为失败
                    res = {"ok": False, "skipped_reason": f"执行器异常: {e}"}
                res["package_id"] = p.get("id") or ""; recompute_results.append(res)
    report = build_dossier(
        original_query, collection, gaps,
        source_grades=source_grades, mode=mode, depth=depth,
        file_inputs=all_file_inputs or None,
        recompute_results=recompute_results or None,
    )
    report["recompute_expected"] = recompute_expected; report["execution_tier"] = "deep_research"; report["requires_confirmation"] = False; report["query_original"] = original_query
    report["sub_queries"] = [
        {"query": sq["query"], "intent": sq["intent"], "strategy": sq["strategy"]}
        for sq in attach_scope_to_items(sub_queries, _scope_suffix)
    ]
    if _scope_suffix: report["query_scope"] = query_scope_report(_scope_suffix, _query_ops)
    if packages:
        report["work_packages"] = packages; report["work_package_stages"] = stage_ids
        if collection.get("work_package_plan"):
            report["work_package_plan"] = collection["work_package_plan"]
        if collection.get("search_control"):
            report["search_control"] = collection["search_control"]
        if package_warnings:
            report["work_package_warnings"] = package_warnings
    else:
        report["query_expansion"] = report["sub_queries"]
    if collection.get("budget_exhausted"):
        report["budget"] = {
            "limit": collection.get("budget_limit"),
            "exhausted": True,
            "note": (
                f"工具预算 {collection.get('budget_limit')} 已用尽，"
                "仅覆盖部分子查询，以下为基于已完成查询的最佳部分答案，"
                "剩余维度见 blind_spots / gaps"
            ),
        }
    elif budget is not None:
        report["budget"] = {"limit": budget, "exhausted": False}
    if route_strategy:
        report["route_strategy"] = route_strategy
    _attach_profile_and_plan(
        report, profile, engines_priority, vertical_engines,
        plan_info, rewrite_result,
    )
    _attach_evidence_loop(report, collection)
    if bridge_hop_info is not None:
        report["bridge_hop"] = bridge_hop_info
    if trace_report is not None:
        report["cross_lingual_trace"] = trace_report
    report["quality_gate_results"] = evaluate_dossier_gates(report); report["conclusion_cap"] = report["quality_gate_results"]["conclusion_cap"]; return report
from social_research import (  # noqa: E402
    social_sentiment_research,
    aggregate_social_sentiment,
    _extract_topics,
    _print_social_report,
)
if __name__ == "__main__":
    from research_cli import main
    main()
