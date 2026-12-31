#!/usr/bin/env python3
"""search_entry.py — 搜索的入口两段：准备（prepare）与调度（dispatch）。"""
from __future__ import annotations
import time
from search_types import slot_record as dataclass, slot_field as field, slot_replace as replace
from typing import Any, Callable, Optional
from engine_dispatch import run_dispatch
from usage_log import emit as _emit_usage
from search_pipeline import _SearchRequest, _SearchRun
from search_types import Stage
import engine_states
from stage_timing import StageTiming, tick as _tick, tock as _tock
from time_utils import (normalize_time_window as _normalize_time_window, sort_results_by_time as _sort_results)
def _log(message: str) -> None:
    import logging
    logging.getLogger("unified_search").debug(message)
@dataclass(frozen=True)
class _SearchHooks:
    """可打桩的入口与常量（按值传入，见模块 docstring）。"""
    engine_search: Any
    available_engines: Any
    get_cost_factor: Any
    get_engines: Any
    get_execution_config: Any
    missing_env_for: Any
    classify_outcome: Any
    note_quota_exhausted: Any
    per_engine_budget_s: float
    fast_budget_s: float
    auto_budget_s: float
    primary_grace_s: float
    straggler_grace_s: float
    serial_stagger_s: float
    deep_budget_s: float | None = None
@dataclass(frozen=True)
class _Prepared:
    """准备阶段的产出——两种结局显式分开，不用哨兵值："""
    cached: dict[str, Any] | None = None
    req: _SearchRequest | None = None
    run: _SearchRun | None = None
def _emit_cache_hit(query: str, payload: dict[str, Any]) -> None:
    q = query[:60] if isinstance(query, str) else ""
    used = payload.get("engines_used")
    record: dict[str, Any] = {"query": q, "elapsed_ms": payload.get("elapsed_ms"), "count": payload.get("count"), "engines_used": list(used)[:8] if isinstance(used, list) else [], "domain": payload.get("domain"), "mode": payload.get("mode"), "depth": payload.get("depth"), "cache_level": payload.get("cache_level"), "cached": True}
    if payload.get("semantic_hit"): record["semantic_hit"] = True
    _emit_usage("cache_hit", record)
def prepare(query: str, decision: dict[str, Any], max_results: int, timeout: int, depth: str, cache: Any, skip_cache: bool, *, mode: str = "auto", since: str | None = None, until: str | None = None, sort: str = "relevance", on_progress: Optional[Callable[[Stage, dict[str, Any]], None]] = None, engine_domain: str | None = None, engine_sub_domain: str | None = None, engine_params: dict[str, Any] | None = None, timing: StageTiming | None = None, as_of: str | None = None, offline_replay: bool = False, hooks: _SearchHooks) -> _Prepared:
    """请求侧整理 + 缓存查询；命中时 `cached` 非空（调用方直接返回它）。"""
    domain = decision.get("domain") or "general"; engine_label = decision.get("engine", "auto"); engines_combo = decision.get("engines_combo", decision.get("engines", [engine_label]))
    _acad_pipe = bool(decision.get("academic_pipe"))
    engines = [e for e in engines_combo if e]
    if not engines and not _acad_pipe:
        engines = ["anysearch"]
    parallel = decision.get("parallel", False) and len(engines) > 1
    if on_progress: on_progress(Stage.START, {"query": query})
    since_iso, until_iso, since_ts, until_ts = _normalize_time_window(since, until); cache_engine_key = decision.get("engine_request") or "auto"
    if _acad_pipe: cache_engine_key += "|acad=1"
    _decl_intent = (decision or {}).get("declared_domain")
    if _decl_intent: cache_engine_key += f"|intent={_decl_intent}"
    if engine_domain: cache_engine_key += f"|ed={engine_domain}"
    if engine_sub_domain: cache_engine_key += f"|esd={engine_sub_domain}"
    if engine_params:
        from cache_key_vdom import cache_key_vdom as _cache_key_vdom
        for _tag, _val in _cache_key_vdom({"engine_params": engine_params}): cache_engine_key += f"|{_tag}={_val}"
    try:
        from query_operators import operator_cache_suffix
        cache_engine_key += operator_cache_suffix((decision or {}).get("operators"))
    except ImportError:
        pass
    has_time_window = bool(since_iso or until_iso)
    # 带时间窗就对结果里有 published_at 的行做后过滤，无日期的行保留。不再按引擎声明
    # （is_time_capable）门控：声明表只认 spec 里的 feed / output_map，手写 builder 回传
    # published_at 的 25 个引擎（arxiv、github、youtube、keenable_free 等）不在表里，单独
    # 选用时 --since/--until 被静默忽略且无告警（2026-12-26 实测）。缓存键照旧忠实记录
    # 请求侧日期窗，与 Exa/Tavily/Keenable 等服务端过滤但不回传 published_at 无关。
    time_aware = has_time_window
    if since_iso: cache_engine_key += f"|since={since_iso}"
    if until_iso: cache_engine_key += f"|until={until_iso}"
    if as_of: cache_engine_key += f"|as_of={as_of}"
    if (decision or {}).get("video_only"): cache_engine_key += "|video=1"
    _min_d = (decision or {}).get("min_duration"); _max_d = (decision or {}).get("max_duration")
    if _min_d is not None or _max_d is not None: cache_engine_key += f"|dur={_min_d or 0}-{_max_d or 0}"
    from effect_policy import current_policy
    current_policy()  # fail-closed：非法预设/效果必须在读缓存前拒绝，不得被旧缓存绕过
    from cache_guard import no_cache_enabled
    _bypass_cache = no_cache_enabled(skip_cache)
    if on_progress: on_progress(Stage.ROUTING, {"domain": domain, "engine": engine_label, "engines": engines})
    if not _bypass_cache:
        t_cache_start = time.time(); _tk_cache = _tick(timing); hit = cache.get(query, cache_engine_key, max_results, domain=domain, mode=mode, depth=depth); _tock(timing, "cache_lookup", _tk_cache)
        if hit:
            cache_elapsed = int((time.time() - t_cache_start) * 1000)
            if on_progress: on_progress(Stage.CACHE_HIT, {"cache_level": hit.get("_cache_level", engine_states.CACHE_LEVEL_UNKNOWN)})
            tfidf_scores = decision.get("tfidf_scores", [])
            if tfidf_scores and all(s.get("score", 0) == 0 for s in tfidf_scores): tfidf_scores = []
            hit_results = _sort_results(hit.get("results", []), sort); cached_combo = (hit.get("engines_combo") or hit.get("engines") or engines)
            _hit = {
                "query": query, "engine": (cached_combo or engines)[0],
                "engines": cached_combo,
                "engines_combo": cached_combo, "cached": True,
                "cache_level": hit.get("_cache_level", engine_states.CACHE_LEVEL_UNKNOWN),
                "domain": domain, "elapsed_ms": cache_elapsed,
                "tfidf_scores": tfidf_scores,
                "route_reason": hit.get("route_reason") or decision.get("reason"),
                **({"route_trace": decision["route_trace"]} if isinstance(decision.get("route_trace"), dict) else {}),
                "login_hint": decision.get("login_hint"),
                "results": hit_results,
                "count": len(hit_results),
                "engines_used": hit.get("engines_used") or engines,
                "mode": mode, "depth": depth,
                "reranker": engine_states.RERANK_SKIPPED_CACHE,
                "engine_outcomes": hit.get("engine_outcomes") or [],
                "errors": [],
                "time_filtered": 0,
            }
            if as_of: _hit["as_of"] = as_of
            # 缓存命中必须透传操作符与站点过滤回显（agent 契约）：否则首次有 operators /
            # site_filter，命中缓存后静默消失，同一请求两次结果自相矛盾（2026-12-31 修）。
            for _extra in ("operators", "site_filter", "site_filtered", "video_filtered",
                           "duration_filtered", "duration_unknown", "syndication_folded",
                           "title_recalled", "variant_recalled", "phrase_dropped"):
                if hit.get(_extra) is not None: _hit[_extra] = hit[_extra]
            if hit.get("_semantic_hit"): _hit["semantic_hit"] = True; _hit["semantic_query"] = hit.get("_semantic_query"); _hit["semantic_similarity"] = hit.get("_semantic_similarity")
            if hit.get("funnel") is not None: _hit["funnel"] = hit["funnel"]
            if timing is not None: _hit["timing"] = timing.summary()
            if on_progress: on_progress(Stage.DONE, {"count": len(hit_results), "elapsed_ms": cache_elapsed, "cached": True})
            _emit_cache_hit(query, _hit); return _Prepared(cached=_hit)
    exclude_terms: list[str] = []
    retrieval_query = query; qu = None
    try:
        from query_understanding import _understand_cached as understand
        qu = understand(query); exclude_terms = list(qu.exclude_terms or [])
        if qu.clean_query and qu.clean_query.strip(): retrieval_query = qu.clean_query
    except ImportError:
        pass
    except Exception as e:
        _log(f"查询理解跳过: {type(e).__name__}")
    # 显式 `-term` 操作符独立于 query_understanding，避免理解模块异常时静默吞掉用户排除词。
    _op_excl = ((decision or {}).get("operators") or {}).get("exclude_terms") or []
    for t in _op_excl:
        if t and t not in exclude_terms: exclude_terms.append(t)
    try:
        from query_enhance import normalize_query
        retrieval_query = normalize_query(retrieval_query)
    except ImportError:
        pass
    _eff_timeout = timeout
    try:
        from network_aware import adjusted_timeout, network_profile
        _eff_timeout = adjusted_timeout(timeout, engines)
        if _eff_timeout != timeout: _log(f"网络感知超时: {timeout}s → {_eff_timeout}s " f"({network_profile(engines).get('network')})")
    except ImportError:
        pass
    try:
        from circuit_breaker import get_breaker
        breaker = get_breaker()
    except ImportError:
        breaker = None
    return _Prepared(req=_SearchRequest(
        query=query, decision=decision, engines=engines,
        engines_combo=engines_combo, domain=domain, mode=mode, depth=depth,
        timeout=timeout, max_results=max_results, retrieval_query=retrieval_query,
        parallel=parallel, eff_timeout=_eff_timeout,
        exclude_terms=exclude_terms, qu=qu, since_iso=since_iso,
        until_iso=until_iso, since_ts=since_ts, until_ts=until_ts,
        time_aware=time_aware, skip_cache=skip_cache, timing=timing,
        on_progress=on_progress, sort=sort, cache=cache,
        engine_label=engine_label, cache_engine_key=cache_engine_key,
        emit_usage_log=_emit_usage, breaker=breaker,
        engine_domain=engine_domain, engine_sub_domain=engine_sub_domain,
        engine_params=engine_params, as_of=as_of, offline_replay=offline_replay,
    ), run=_SearchRun(raw_results={}, engine_outcomes=[], merged=[]))
def dispatch(req: _SearchRequest, run: _SearchRun, hooks: _SearchHooks) -> _SearchRun:
    """引擎编排：打网络、记账、返回填好 dispatch 字段的运行状态。"""
    query = req.query; decision = req.decision; engines = req.engines; domain = req.domain
    mode, depth = req.mode, req.depth; max_results, timeout = req.max_results, req.timeout; skip_cache, cache = req.skip_cache, req.cache; since_iso, until_iso = req.since_iso, req.until_iso
    timing, on_progress = req.timing, req.on_progress; retrieval_query = req.retrieval_query; parallel = req.parallel; _eff_timeout = req.eff_timeout
    if on_progress: on_progress(Stage.SEARCHING, {"engines": engines})
    t0 = time.time(); t0_mono = time.monotonic(); _tk_dispatch = _tick(timing)
    from quota import _QuotaBatch
    quota_batch = _QuotaBatch()
    _dispatch = run_dispatch(
        query=query, retrieval_query=retrieval_query, engines=engines,
        decision=decision, parallel=parallel,
        domain=domain, mode=mode, depth=depth,
        max_results=max_results, timeout=timeout, net_timeout=_eff_timeout,
        skip_cache=skip_cache, cache=cache, breaker=req.breaker,
        since_iso=since_iso, until_iso=until_iso, t0=t0, t0_mono=t0_mono,
        engine_search=hooks.engine_search,
        get_engines_fn=hooks.get_engines,
        get_execution_config_fn=hooks.get_execution_config,
        missing_env_for=hooks.missing_env_for,
        classify_outcome=hooks.classify_outcome,
        quota_batch=quota_batch,
        note_quota_exhausted=hooks.note_quota_exhausted,
        per_engine_budget_s=hooks.per_engine_budget_s,
        fast_budget_s=hooks.fast_budget_s,
        auto_budget_s=hooks.auto_budget_s,
        deep_budget_s=hooks.deep_budget_s,
        primary_grace_s=hooks.primary_grace_s,
        straggler_grace_s=hooks.straggler_grace_s,
        serial_stagger_s=hooks.serial_stagger_s,
        engine_domain=req.engine_domain,
        engine_sub_domain=req.engine_sub_domain,
        engine_params=req.engine_params,
        as_of=req.as_of,
    )
    raw_results = _dispatch.raw_results; engine_outcomes = _dispatch.engine_outcomes; engine_latency = _dispatch.engine_latency; wasted_ms = _dispatch.wasted_ms; useful_ms = _dispatch.useful_ms
    dispatch_tail = {"first_sufficient_ms": _dispatch.first_sufficient_ms, "tail_wait_ms": _dispatch.tail_wait_ms, "abandoned_engine_ms": _dispatch.abandoned_engine_ms}
    early_stopped = _dispatch.early_stopped; budget_used_ms = _dispatch.budget_used_ms; budget_total_ms = _dispatch.budget_total_ms; _run_one = _dispatch.run_one; _ingest = _dispatch.ingest; elapsed = int((time.time() - t0) * 1000)
    _tock(timing, "dispatch", _tk_dispatch); _tk_fusion = _tick(timing)
    return replace(run, raw_results=raw_results, engine_outcomes=engine_outcomes, engine_latency=engine_latency, wasted_ms=wasted_ms, useful_ms=useful_ms, dispatch_tail=dispatch_tail, early_stopped=early_stopped, budget_used_ms=budget_used_ms, budget_total_ms=budget_total_ms, elapsed=elapsed, tk_fusion=_tk_fusion, quota_batch=quota_batch, run_one=_run_one, ingest=_ingest, stranded=_dispatch.stranded, effect_row=_dispatch.effect_row)
