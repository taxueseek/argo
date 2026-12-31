#!/usr/bin/env python3
"""search_pipeline.py — 融合后加工：把「多引擎结果」变成「可交付结果」。"""
from __future__ import annotations
from search_types import slot_record as dataclass, slot_field as field, slot_replace as replace
from typing import Any
def _log(message: str) -> None:
    import logging
    logging.getLogger("unified_search").debug(message)
from bounded_run import run_bounded
from cache_guard import attempt_cache_write, should_record_adaptive
from engine_env import env_flag
from variant_recall import augment_with_variants, responded_engines
from phrase_filter import apply_phrase_filter, extract_phrases
from except_sets import OPT_IMPORT, SHAPE_BENIGN, STATE_BENIGN
from postprocess_signals import detect_number_conflict
from search_attribution import usage_log_attribution, is_synthetic_run
from search_output import _collect_errors, _slow_query_ttl, build_funnel
from serp_kill_log import clean_engine_lists
from search_rank import (_LANG_SCRIPT, _RERANK_DEGRADED_STATUSES, _align_facts_safe, _apply_consensus_and_sort, _attach_selection_signals, _lang_prefer_rerank, _rerank_pool_limit, deduplicate_by_url, local_five_dim_rerank, minhash_dedupe, rerank_results, rrf_merge)
from search_types import Stage
import engine_states
from stage_timing import tick as _tick, tock as _tock
from time_utils import apply_time_window as _apply_time_window
from time_utils import sort_results_by_time as _sort_results
from time_utils import weather_chronological
@dataclass(frozen=True)
class _SearchRequest:
    """请求侧输入：进入加工后不再改变（请求参数、派生查询、钩子、计时句柄）。"""
    query: str
    decision: dict[str, Any]
    engines: list[str]
    engines_combo: list[str]
    domain: str
    mode: str
    depth: str
    timeout: int
    max_results: int
    retrieval_query: str
    parallel: bool
    eff_timeout: float
    exclude_terms: list[str]
    qu: Any
    since_iso: str | None
    until_iso: str | None
    since_ts: float | None
    until_ts: float | None
    time_aware: bool
    skip_cache: bool
    timing: Any
    on_progress: Any
    sort: str
    cache: Any
    engine_label: str
    cache_engine_key: Any
    emit_usage_log: Any
    breaker: Any
    engine_domain: str | None = None
    engine_sub_domain: str | None = None
    engine_params: dict[str, Any] | None = None
    as_of: str | None = None
    offline_replay: bool = False
    # 离线重放（replay_eval）：引擎返回全部来自录制文件，噪声门兜底与
    # 恢复链会调用未录制的引擎并被误判为「路由变了」。开启后两条补搜
    # 路径整体跳过，只测加工逻辑本身；线上搜索默认 False 不受影响。
@dataclass(frozen=True)
class _SearchRun:
    """运行侧状态：被阶段逐步改写（`replace` 返回新实例）。"""
    raw_results: dict[str, list[dict[str, Any]]]
    engine_outcomes: list[dict[str, Any]]
    merged: list[dict[str, Any]]
    minhash_removed: int = 0
    image_dup_removed: int = 0
    image_dropped: dict[str, int] = field(default_factory=dict)
    excluded_count: int = 0
    time_filtered: int = 0
    time_filter_warning: str | None = None
    recovery_info: dict[str, Any] | None = None
    rank_method: str = "none"
    reranker_status: str = engine_states.RERANK_SKIPPED_SHORT
    local_rerank_on: bool = False
    fact_alignment: dict[str, Any] | None = None
    number_conflict: dict[str, Any] | None = None
    noise_dropped: list[dict[str, Any]] = field(default_factory=list)
    funnel: dict[str, Any] | None = None
    result_payload: dict[str, Any] | None = None
    quota_batch: Any = None
    tk_fusion: float = 0.0
    run_one: Any = None
    ingest: Any = None
    engine_latency: dict[str, float] = field(default_factory=dict)
    wasted_ms: int = 0
    useful_ms: int = 0
    dispatch_tail: dict[str, int] = field(default_factory=dict)
    early_stopped: bool = False
    stranded: tuple = ()
    budget_used_ms: int | None = None
    budget_total_ms: int | None = None
    elapsed: int = 0
    effect_row: dict[str, Any] | None = None
_FALLBACK_ENGINES: tuple[str, ...] = ("anysearch", "local_bing", "wikipedia", "octen")
def _fallback_candidates(already: set[str], available: set[str], breaker: Any = None, mode: str = "auto", lang: str = "") -> list[str]:
    try:
        from general_pool import ranked_general
        pool = ranked_general(available, mode=mode, lang=lang)
    except OPT_IMPORT + STATE_BENIGN:
        pool = []
    ordered = pool + [e for e in _FALLBACK_ENGINES if e not in pool]; cands = [e for e in ordered if e not in already and e in available]
    try:
        from recovery import order_candidates_by_health
        cands = order_candidates_by_health(cands, breaker=breaker)
    except OPT_IMPORT + STATE_BENIGN:
        return cands[:2]
    return cands[:2]
def _fusion_profile(query: str, domain: str) -> Any | None:
    """ARGO_RANK_V2 开启时返回意图口径画像，关闭时返回 None。"""
    if not env_flag("ARGO_RANK_V2", default=True):
        return None
    import _argo_rank_bridge  # noqa: F401
    from argo_rank.rank.profiles import infer_rank_profile
    return infer_rank_profile(query, domain)
def _fusion_rrf(lists: list[list[dict[str, Any]]], *, lang: str | None, profile: Any | None) -> list[dict[str, Any]]:
    """按意图口径权重执行 RRF 融合；无画像时退回等口径默认融合。"""
    if profile is None:
        return rrf_merge(lists, lang=lang)
    return rrf_merge(lists, lang=lang, caliber_weights=profile.caliber_weights)
def _is_narrow_pool_skip(decision: dict[str, Any] | None, domain: str | None) -> bool:
    """窄池契约唯一真源：噪声门兜底与恢复链共用，避免两处判据漂移。

    academic_pipe、带 entity_type 的学术/临床试验域、显式声明的窄意图
    （news/social/calc/image-reverse）或显式 narrow_pool 跳过通用兜底与恢复链。
    """
    dec = decision or {}
    return bool(
        dec.get("academic_pipe")
        or (domain in ("academic", "clinical_trials") and dec.get("entity_type"))
        or dec.get("declared_domain") in ("news", "social", "calc", "image-reverse")
        or dec.get("narrow_pool")
    )


def postprocess(req: _SearchRequest, run: _SearchRun, hooks: Any) -> _SearchRun:
    """融合后加工：13 个阶段，顺序即契约（过滤 → 去重 → 软排 → 精排 → 标注）。"""
    engine_search = hooks.engine_search; available_engines = hooks.available_engines; query = req.query; decision = req.decision; engines = req.engines; engines_combo = req.engines_combo; domain = req.domain; mode = req.mode
    depth = req.depth; timeout = req.timeout; max_results = req.max_results; exclude_terms = req.exclude_terms; qu = req.qu; since_iso = req.since_iso; until_iso = req.until_iso; since_ts = req.since_ts
    until_ts = req.until_ts; time_aware = req.time_aware; skip_cache = req.skip_cache; timing = req.timing; on_progress = req.on_progress; _tk_fusion = run.tk_fusion; _run_one = run.run_one; _ingest = run.ingest
    _emit_usage = req.emit_usage_log; quota_batch = run.quota_batch; breaker = req.breaker; raw_results = run.raw_results; engine_outcomes = run.engine_outcomes; merged = run.merged; clean_lists = clean_engine_lists(raw_results, query)
    _q_lang_for_fusion = (((decision or {}).get("features") or {}).get("primary_lang") or None)
    _noise_dropped: list[dict[str, Any]] = []
    try:
        from result_lang import assess_results as _assess_lang
        from lang_pref import WEAK_QUERY_LANGS
        _q_lang = _q_lang_for_fusion
        # 噪声门覆盖全部可判定语言（含基线 zh/en）：基线语言的「语言不符」分支
        # 本就不会触发，但「相关度极低 → 静默降级」分支对 en/zh 同样成立。
        # 此前 `not in BASELINE` 把 en/zh 整段跳过，导致英文学术查询
        # （如 "DeepSeek-AI arXiv 2026" 经 arxiv 引擎返回竞赛论文噪声）
        # 完整放行。弱语言（mixed/other/空）仍跳过：期望语言本身不可靠。
        if _q_lang and _q_lang not in WEAK_QUERY_LANGS:
            from engine_capabilities import REVERSE_IMAGE_ENGINES as _REV_IMG_ENGINES
            _kept = []
            for _lst in clean_lists:
                if not _lst: continue
                _eng = _lst[0].get("_engine") or _lst[0].get("source") or "?"
                # 反搜图引擎以图片 URL / 本地路径作输入，结果是视觉相似页，不应按 URL/文件名做词面相关度噪声过滤。
                if _eng in _REV_IMG_ENGINES:
                    _kept.append(_lst)
                    continue
                _a = _assess_lang(query, _lst, expected_lang=_q_lang)
                if _a["verdict"] == "noise":
                    _noise_dropped.append({"engine": _eng, "lang": _a["lang"], "relevance": _a["relevance"], "reason": (_a["reasons"][0] if _a.get("reasons") else "low relevance")})
                    continue
                _kept.append(_lst)
            clean_lists = _kept
    except Exception as _e:  # 噪声门是质量增强，失败不得拖垮主流程
        import logging as _lg
        _lg.getLogger("unified_search.search").debug(f"噪声门跳过: {_e}")
    from engine_capabilities import REVERSE_IMAGE_ENGINES as _REV_IMG_FOR_SKIP
    _narrow_pool_skip = _is_narrow_pool_skip(decision, domain) or (bool(engines) and set(engines) <= _REV_IMG_FOR_SKIP)
    if not clean_lists and _noise_dropped and not _narrow_pool_skip and not getattr(req, "as_of", None) and not getattr(req, "offline_replay", False):
        try:
            _fb = _fallback_candidates(already=set(raw_results.keys()), available=set(available_engines()), breaker=breaker, mode=mode)
            if len(_fb) > 1:
                from concurrent.futures import ThreadPoolExecutor as _TPE
                with _TPE(max_workers=len(_fb)) as _ex:
                    for _e2, _res2, _out2, _lat2 in _ex.map(_run_one, _fb):
                        _ingest(_e2, _res2, _out2, _lat2); _goods2 = [r for r in _res2 if isinstance(r, dict) and "error" not in r]
                        if _goods2: clean_lists.append(_goods2)
            else:
                for _eng in _fb:
                    _e2, _res2, _out2, _lat2 = _run_one(_eng); _ingest(_e2, _res2, _out2, _lat2); _goods2 = [r for r in _res2 if isinstance(r, dict) and "error" not in r]
                    if _goods2: clean_lists.append(_goods2)
        except Exception as _e2:  # 兜底是最后一道保底，失败不得反噬主流程
            import logging as _lg2
            _lg2.getLogger("unified_search.search").debug(f"噪声门兜底跳过: {_e2}")
    clean_lists, _variant_recalled = augment_with_variants(req, engine_search, clean_lists, max_results, ok_engines=responded_engines(engine_outcomes, engines))
    # 精确标题补召（方案甲）：arXiv 裸词按时间序召不回经典原文（实测
    # "attention is all you need transformer" 前十无 1706.03762），学术管线
    # 下用 ti:"标题" 在 arxiv/openalex/crossref 标题通道补一波并合并。
    _title_recalled = 0
    try:
        from academic_pipeline import title_channel_queries as _tcq
        _tc = _tcq(req.retrieval_query or query)
        if _tc and (decision or {}).get("academic_pipe"):
            _tc_lug = []
            for _eng, _tq in _tc.items():
                if _eng.startswith("_") or _eng not in engines:
                    continue
                # 标题通道只补 arxiv（实测 Crossref query.title 需 spec 模板
                # 改造，未落地前重复原文裸查只增噪声）；其余库走主波原查询。
                if _eng != "arxiv":
                    continue
                try:
                    _tres = engine_search(_tq, _eng, n=max_results, timeout=min(float(req.eff_timeout or 6.0), 6.0), depth=depth, mode=mode, since=since_iso, until=until_iso, skip_cache=True)
                except Exception as _te:  # 单引擎失败可见于日志，主波结果不受影响
                    _log(f"标题通道 {_eng} 失败: {type(_te).__name__}")
                    continue
                from search_outcome import is_search_outcome as _isso
                _trows = _tres.get("items") if _isso(_tres) else _tres
                _tgoods = [r for r in (_trows or []) if isinstance(r, dict) and "error" not in r]
                for r in _tgoods:
                    r.setdefault("_engine", _eng)
                    r.setdefault("_title_channel", True)
                if _tgoods:
                    _tc_lug.append(_tgoods)
            if _tc_lug:
                clean_lists = clean_lists + _tc_lug
                _title_recalled = sum(len(x) for x in _tc_lug)
    except Exception as _tce:
        import logging as _tlg
        _tlg.getLogger("unified_search.search").debug(f"标题通道补召跳过: {_tce}")
    if len(clean_lists) > 1:
        _rp = _fusion_profile(query, domain)
        merged = _fusion_rrf(clean_lists, lang=_q_lang_for_fusion, profile=_rp)
    elif clean_lists:
        _rp = None
        merged = deduplicate_by_url(clean_lists[0])
        for r in merged:
            eng = r.get("_engine") or r.get("source") or ""
            if eng: r.setdefault("consensus_engines", [eng])
    else:
        _rp = None
        merged = []
    merged, _phrase_dropped = apply_phrase_filter(merged, extract_phrases(query))  # Step 3 短语精确过滤（仅查询含引号短语时触发）
    if (domain == "macro_data" and merged and len(merged) < 2 and depth == "deep"):
        _done = set(raw_results.keys())
        _cands = [e for e in ("anysearch", "local_bing") if e not in _done and e in set(available_engines()) and (breaker is None or (breaker.is_dispatchable(e) if hasattr(breaker, "is_dispatchable") else breaker.allow(e)[0]))]
        _extra_lists = []
        _mc = _cands[:2]
        if len(_mc) > 1:
            from concurrent.futures import ThreadPoolExecutor as _TPE
            with _TPE(max_workers=len(_mc)) as _ex:
                for _e, _res, _out, _lat in _ex.map(_run_one, _mc):
                    _ingest(_e, _res, _out, _lat); _goods = [r for r in _res if isinstance(r, dict) and "error" not in r]
                    if _goods: _extra_lists.append(_goods)
        else:
            for _eng in _mc:
                _e, _res, _out, _lat = _run_one(_eng); _ingest(_e, _res, _out, _lat); _goods = [r for r in _res if isinstance(r, dict) and "error" not in r]
                if _goods: _extra_lists.append(_goods)
        if _extra_lists:
            if _rp is None:
                _rp = _fusion_profile(query, domain)
            merged = _fusion_rrf([merged] + _extra_lists, lang=_q_lang_for_fusion, profile=_rp)
    _tock(timing, "fusion", _tk_fusion)
    from pipeline_stages import run_filter_chain, run_serp_and_dedupe
    _pool_limit = _rerank_pool_limit(max_results)
    _tk_filter = _tick(timing)
    merged, _frep, _video_scope = run_filter_chain(merged, decision=decision, pool_limit=None, exclude_terms=exclude_terms, time_aware=time_aware, since_ts=since_ts, until_ts=until_ts, since_iso=since_iso, until_iso=until_iso, domain=domain, engines=engines, lang_script=_LANG_SCRIPT, lang_prefer_rerank_fn=_lang_prefer_rerank, apply_time_window_fn=_apply_time_window, log_fn=_log)
    _early_site_filtered = _frep.site_filtered
    video_filtered = _frep.video_filtered; duration_filtered = _frep.duration_filtered; duration_unknown = _frep.duration_unknown; excluded_count = _frep.excluded_count
    time_filtered = _frep.time_filtered; image_dropped = _frep.image_dropped; time_filter_warning = _frep.time_filter_warning; _tock(timing, "filter", _tk_filter)
    _tk_dedupe = _tick(timing)
    (merged, _funnel_deduped, _funnel_serp_dropped, minhash_removed, image_dup_removed) = run_serp_and_dedupe(merged, pool_limit=_pool_limit, minhash_dedupe_fn=minhash_dedupe, log_fn=_log)
    try:
        _p_lang = ((decision or {}).get("features") or {}).get("primary_lang")
        if _p_lang in _LANG_SCRIPT and merged:
            merged = _lang_prefer_rerank(merged, _p_lang)
    except (ImportError, TypeError, ValueError, KeyError, AttributeError):
        pass
    _funnel_filtered = len(merged)
    _tock(timing, "dedupe", _tk_dedupe)
    from plan import URL_INPUT_ENGINES  # plan 模块级拖 argparse，热路径外导入
    recovery_info: dict[str, Any] | None = None
    _max_rec_level: str | None = None
    try:
        from query_enhance import complexity_gate
        if qu is not None and complexity_gate(query, qu) == "low": _max_rec_level = "L2"
    except OPT_IMPORT + SHAPE_BENIGN:
        pass
    _tk_recovery = _tick(timing)
    _recovery_engines: set[str] = set()
    try:
        from postprocess_signals import echo_recovery_needed as _echo_needed
        _echo_triggered = _echo_needed(merged, query, domain=domain)
    except OPT_IMPORT + SHAPE_BENIGN:
        _echo_triggered = False
    _url_extract_only = bool(engines) and set(engines) <= URL_INPUT_ENGINES
    # 窄池契约（复用上方单一 _narrow_pool_skip 真源）：恢复链按通用池补位，与源池收窄互斥。
    _recovered_returned = 0
    if (not merged or _echo_triggered) and not _video_scope and not _url_extract_only and not _narrow_pool_skip and not getattr(req, "as_of", None) and not getattr(req, "offline_replay", False):
        from recovery_runner import run_pipeline_recovery
        _dk = {k: v for k in ("domain", "sub_domain") if (v := getattr(req, "engine_" + k, None))}
        if getattr(req, "engine_params", None): _dk["engine_params"] = req.engine_params
        # 恢复链必须与主调度同一份操作符（含 PUSHED_OPERATOR_KEYS 与 exclude_terms）：
        # 此前漏传 exclude_terms 致纯 `-词` 查询进恢复链后跳过过滤且 deepseek_search 丢下推。
        from query_operators import PUSHED_OPERATOR_KEYS
        _ops = (decision or {}).get("operators")
        if isinstance(_ops, dict) and any(_ops.get(k) for k in (*PUSHED_OPERATOR_KEYS, "exclude_terms")):
            _dk["operators"] = _ops
        merged, _rec_info = run_pipeline_recovery(
            query=query,
            merged=merged,
            raw_results=raw_results,
            decision=decision,
            engines=engines,
            available_engines_fn=available_engines,
            max_results=max_results,
            max_rec_level=_max_rec_level,
            echo_triggered=_echo_triggered,
            primary_grace_s=float(hooks.primary_grace_s or 0.0),
            timeout=timeout,
            depth=depth,
            mode=mode,
            since_iso=since_iso,
            until_iso=until_iso,
            skip_cache=skip_cache,
            quota_batch=quota_batch,
            engine_search_fn=engine_search,
            emit_usage_fn=_emit_usage,
            recovery_engines_set=_recovery_engines,
            engine_domain_extra=_dk,
            l0_early_stopped=run.early_stopped, l0_run_one=_run_one,
            l0_ingest=_ingest, l0_budget_used_ms=run.budget_used_ms,
            l0_stranded={s[0] for s in (run.stranded or ()) if s},
            deterministic_engines={o.get("engine") for o in engine_outcomes if isinstance(o, dict) and o.get("status") in engine_states.NON_RETRYABLE_OUTCOMES and o.get("engine")},
            recovery_deadline_s=((run.budget_total_ms - (run.budget_used_ms or 0)) / 1000.0 if getattr(run, "budget_total_ms", None) is not None else None),
            tried_engines=set(raw_results.keys()) | {o.get("engine") for o in engine_outcomes if isinstance(o, dict) and o.get("engine")},
            tried_query=req.retrieval_query,
            exclude_terms=exclude_terms,
        )
        if _rec_info:
            recovery_info = _rec_info
            # 恢复链召回结果不写入 raw_results，须同步刷新漏斗快照，保证单调性
            # returned >= deduped >= filtered >= kept，避免 funnel_collapse 误报在 deduped 归零。
            _recovered_returned = len(merged)
            if _recovered_returned > _funnel_deduped:
                _funnel_deduped = _recovered_returned
            if _recovered_returned > _funnel_filtered:
                _funnel_filtered = _recovered_returned
    quota_batch.flush(); _tock(timing, "recovery", _tk_recovery); _tk_rerank = _tick(timing); local_rerank_on = env_flag("ARGO_LOCAL_RERANK"); reranker_status = engine_states.RERANK_SKIPPED_SHORT; rank_method = "none"
    if mode == "fast" or depth == "fast" or domain == "hot_trending": reranker_status = engine_states.RERANK_SKIPPED_FAST
    elif merged and len(merged) > 1:
        merged, reranker_status = rerank_results(query, merged, top_n=len(merged))
        if reranker_status == engine_states.RERANK_OK: rank_method = "bocha"
    _rank_v2_on = env_flag("ARGO_RANK_V2", default=True)
    _fold_on = (
        _rank_v2_on and mode != "fast" and depth != "fast"
        and domain != "hot_trending" and env_flag("ARGO_SYNDICATION_FOLD", default=True)
    )
    _reranked_clusters: dict[int, tuple[int, int]] | None = None
    if local_rerank_on and domain != "hot_trending" and merged and len(merged) > 1 and (
            reranker_status in _RERANK_DEGRADED_STATUSES
            or (_rank_v2_on and reranker_status == engine_states.RERANK_OK)):
        try:
            _rerank_top_n = len(merged) if _fold_on else max_results
            _cl_out: dict[int, tuple[int, int]] = {}
            merged = local_five_dim_rerank(
                query, merged, domain=domain, top_n=_rerank_top_n,
                syndication_clusters_out=_cl_out,
            )
            _reranked_clusters = _cl_out
            rank_method = "bocha_five_dim" if reranker_status == engine_states.RERANK_OK else "local_five_dim"
        except Exception as e:
            _log(f"本地五维 rerank 跳过: {type(e).__name__}")
    for _r in merged:
        if isinstance(_r, dict):
            _r.pop("_semantic_score", None)
    _syndication_folded = 0
    if merged and len(merged) >= 3 and _fold_on:
        try:
            import _argo_rank_bridge  # noqa: F401
            from argo_rank.rank.five_dim import fold_syndicated_results
            merged, _syndication_folded = fold_syndicated_results(merged, clusters=_reranked_clusters)
        except Exception as e:
            _log(f"通稿折叠跳过: {type(e).__name__}")
    if _fold_on and len(merged) > max_results:
        merged = merged[:max_results]
    _tock(timing, "rerank", _tk_rerank); _tk_signals = _tick(timing); site_filtered = _early_site_filtered; _site_ops = (decision or {}).get("operators") or {}; _site_include = list(_site_ops.get("sites") or [])
    _site_exclude = list(_site_ops.get("exclude_sites") or [])
    # 恢复召回的结果没走 run_filter_chain：交付前统一过一次请求侧过滤（站点、短语、否定词、时间窗）。
    if recovery_info and merged:
        try:
            from pipeline_stages import apply_request_filters
            merged, _rec_fcounts = apply_request_filters(
                merged,
                query=query,
                operators=_site_ops if isinstance(_site_ops, dict) else None,
                exclude_terms=exclude_terms,
                since_ts=since_ts if time_aware else None,
                until_ts=until_ts if time_aware else None,
                apply_time_window_fn=_apply_time_window,
            )
            site_filtered += _rec_fcounts["site_filtered"]
            _phrase_dropped += _rec_fcounts["phrase_dropped"]
            excluded_count += _rec_fcounts["excluded_count"]
            time_filtered += _rec_fcounts["time_filtered"]
        except OPT_IMPORT + SHAPE_BENIGN:
            pass
    if merged:
        if domain == "hot_trending":
            from postprocess_signals import interleave_by_source
            merged = interleave_by_source(merged, max_results)
        else:
            merged = _apply_consensus_and_sort(merged, max_results)
        _weather_scope = (domain == "weather_query" or "open_meteo" in (engines or []) or (bool(merged) and all(r.get("source") == "open_meteo" for r in merged)))
        if _weather_scope: merged = weather_chronological(merged)
    _attach_selection_signals(merged, mode, depth)
    fact_alignment: dict[str, Any] | None = _align_facts_safe(merged, mode, depth)
    number_conflict = detect_number_conflict(query, merged, mode, depth, _log); _tock(timing, "signals", _tk_signals)
    if on_progress: on_progress(Stage.MERGING, {"count": len(merged)})
    _raw_returned = sum(1 for items in raw_results.values() if isinstance(items, list) for it in items if isinstance(it, dict) and "error" not in it)
    _funnel_returned = max(
        _raw_returned + int(_variant_recalled or 0) + int(_title_recalled or 0) + _recovered_returned,
        _funnel_deduped, _funnel_filtered, len(merged),
    )
    funnel = build_funnel(len(engines), len({o.get("engine") for o in engine_outcomes if o.get("engine")} | set(raw_results) | _recovery_engines), _funnel_returned, _funnel_deduped, _funnel_filtered, len(merged), serp_dropped=_funnel_serp_dropped)
    result_payload = {"results": merged, "engines_used": list(raw_results.keys()), "engines": list(engines), "engines_combo": list(engines_combo), "route_reason": decision.get("reason"), "domain": domain, "engine_outcomes": engine_outcomes, "time_filtered": time_filtered, "time_filter_warning": time_filter_warning, "noise_dropped": _noise_dropped, "funnel": funnel}
    if _video_scope: result_payload.update(video_filtered=video_filtered, duration_filtered=duration_filtered, duration_unknown=duration_unknown)
    if _site_include or _site_exclude:
        result_payload["site_filter"] = {"sites": _site_include, "exclude_sites": _site_exclude}
        result_payload["site_filtered"] = site_filtered
    _ops_block = decision.get("operators") if isinstance(decision, dict) else None
    if _ops_block:
        from query_operators import describe_operators
        # 基于实际完成调用的引擎计算 pushed_down（排除报错/超时/限流/跳过等未完成引擎，
        # 并纳入恢复链实际召回的引擎，防止失败源虚报下推或恢复源漏报）。
        _completed_statuses = engine_states.CONTRIBUTING_OUTCOMES | {
            engine_states.OUTCOME_NO_RESULTS,
            engine_states.OUTCOME_NO_RESULTS_CACHED,
        }
        _outcome_status = {
            str(o.get("engine")): str(o.get("status") or "")
            for o in engine_outcomes
            if isinstance(o, dict) and o.get("engine")
        }
        _executed_engines: list[str] = []
        for _eng, _rows in raw_results.items():
            _has_valid = isinstance(_rows, list) and any(isinstance(r, dict) and "error" not in r for r in _rows)
            if _has_valid or _outcome_status.get(_eng) in _completed_statuses:
                if _eng not in _executed_engines:
                    _executed_engines.append(_eng)
        for _eng in sorted(_recovery_engines):
            if _eng not in _executed_engines:
                _executed_engines.append(_eng)
        if not _executed_engines:
            _executed_engines = [
                str(o.get("engine")) for o in engine_outcomes
                if isinstance(o, dict) and o.get("engine")
                and str(o.get("status") or "") in _completed_statuses
            ]
        _ops_desc = describe_operators(_ops_block, engines=_executed_engines)
        if _ops_desc:
            result_payload["operators"] = _ops_desc
    result_payload.update(variant_recalled=_variant_recalled, phrase_dropped=_phrase_dropped, title_recalled=_title_recalled)  # 观测补账：变体/标题补召已计入漏斗 returned，此处留存分项明细
    if _syndication_folded > 0:
        result_payload["syndication_folded"] = _syndication_folded
    # 回显字段一次存全：缓存命中路径直接继承这份载荷（search_entry._hit），少存一个字段
    # 同一请求两次响应就会自相矛盾（实测丢 early_stopped 会让 truncated 由 true 翻 false）。
    # 运行期字段（elapsed_ms / timing / reranker / cache_write_skip）不在此列。
    result_payload.update(
        exclude_terms=list(exclude_terms or []), excluded_count=excluded_count,
        rank_method=rank_method, minhash_removed=minhash_removed,
        image_dup_removed=image_dup_removed, image_dropped=image_dropped or None,
        local_rerank_on=local_rerank_on, fact_alignment=fact_alignment,
        number_conflict=number_conflict, recovery=recovery_info,
        wasted_engine_ms=run.wasted_ms, early_stopped=run.early_stopped,
    )
    return replace(run, merged=merged, minhash_removed=minhash_removed, image_dup_removed=image_dup_removed, image_dropped=image_dropped, excluded_count=excluded_count, time_filtered=time_filtered, time_filter_warning=time_filter_warning, recovery_info=recovery_info, rank_method=rank_method, reranker_status=reranker_status, local_rerank_on=local_rerank_on, fact_alignment=fact_alignment, number_conflict=number_conflict, noise_dropped=_noise_dropped, funnel=funnel, result_payload=result_payload)
def finalize(req: _SearchRequest, run: _SearchRun, hooks: Any) -> dict[str, Any]:
    """收尾：语言偏好 → 写缓存（含回显字段）→ 自适应记账 → 装配对外响应。"""
    get_cost_factor = hooks.get_cost_factor; query = req.query; decision = req.decision; engines = req.engines; engines_combo = req.engines_combo; domain = req.domain; mode, depth = req.mode, req.depth; max_results = req.max_results
    timing, on_progress = req.timing, req.on_progress; sort, cache = req.sort, req.cache; engine_label, cache_engine_key = req.engine_label, req.cache_engine_key; skip_cache = req.skip_cache
    merged = run.merged; raw_results = run.raw_results; engine_outcomes = run.engine_outcomes; engine_latency = run.engine_latency
    minhash_removed = run.minhash_removed; image_dup_removed = run.image_dup_removed; image_dropped = run.image_dropped; excluded_count = run.excluded_count
    time_filtered = run.time_filtered; time_filter_warning = run.time_filter_warning; recovery_info = run.recovery_info; rank_method = run.rank_method
    reranker_status = run.reranker_status; local_rerank_on = run.local_rerank_on; fact_alignment = run.fact_alignment; number_conflict = run.number_conflict
    _noise_dropped = run.noise_dropped; funnel = run.funnel; result_payload = run.result_payload; wasted_ms, useful_ms = run.wasted_ms, run.useful_ms
    dispatch_tail = run.dispatch_tail; early_stopped = run.early_stopped; budget_used_ms, budget_total_ms = run.budget_used_ms, run.budget_total_ms; elapsed = run.elapsed; exclude_terms = req.exclude_terms; _tk_cache_write = _tick(timing)
    # 语言偏好快照先算出并随载荷入缓存：缓存命中路径不再进 finalize，不存会少 lang_pref 回显。
    lang_pref_info: dict[str, Any] | None = None
    try:
        from lang_pref import record_query_lang, lang_pref_snapshot
        feats = decision.get("features") or {}; q_lang = feats.get("primary_lang") or ""
        if not q_lang:
            try:
                from lang_detect import detect_language
                q_lang = detect_language(query)
            except ImportError:
                q_lang = ""
        if q_lang: record_query_lang(q_lang)
        lang_pref_info = lang_pref_snapshot(query_lang=q_lang)
    except ImportError:
        pass
    except Exception as e:
        _log(f"语言偏好记录跳过: {type(e).__name__}")
    if lang_pref_info is not None: result_payload["lang_pref"] = lang_pref_info
    from cache_guard import no_cache_enabled
    _bypass_cache = no_cache_enabled(skip_cache)
    cache_write_skip: str | None = None
    if not _bypass_cache:
        effective_ttl = None
        if merged and elapsed > 2000: effective_ttl = _slow_query_ttl(cache.resolve_ttl(domain, query=query), elapsed)
        cache_write_skip = attempt_cache_write(lambda: cache.set(query, cache_engine_key, max_results, result_payload, domain=domain, ttl=effective_ttl, mode=mode, depth=depth, recovered=bool((recovery_info or {}).get("recovered"))), context="finalize.cache_set")
    _tock(timing, "cache_write", _tk_cache_write)
    try:
        import contextlib
        from adaptive import get_learner, marginal_contribution, scenario_of
        learner = get_learner()
        _outcome_of = {o.get("engine"): o for o in engine_outcomes if isinstance(o, dict)}
        _batch_ctx = learner.batch() if hasattr(learner, "batch") else contextlib.nullcontext()
        _shares = marginal_contribution(merged, max_results, [e for e, r in raw_results.items() if r])  # 终榜边际贡献，见 adaptive
        with _batch_ctx:
            for eng, res in raw_results.items():
                outcome = _outcome_of.get(eng)
                if not should_record_adaptive(outcome, res): continue
                st = (outcome or {}).get("status"); success = bool(res and any(isinstance(r, dict) and "error" not in r for r in res))
                empty = (not success) and st in (engine_states.OUTCOME_NO_RESULTS, engine_states.OUTCOME_NO_RESULTS_CACHED); latency = engine_latency.get(eng, elapsed / max(len(raw_results), 1))
                cost = get_cost_factor(eng); quality = _shares.get(eng) if success else None
                learner.record(eng, success=success, latency_ms=latency, cost=0.0 if cost >= 0.85 else 0.001, empty=empty, quality=quality, **scenario_of(decision))
    except ImportError:
        pass
    except Exception as e:
        _log(f"自适应学习记录跳过: {type(e).__name__}")
    if run.stranded:
        try:
            from tail_completion import hand_off
            hand_off(run.stranded, query=query, cache_engine_key=cache_engine_key, max_results=max_results, domain=domain, mode=mode, depth=depth, decision=decision, skip_cache=_bypass_cache, cache_instance=cache, since_ts=req.since_ts, until_ts=req.until_ts, exclude_terms=exclude_terms)
        except Exception as e:
            _log(f"后台补全移交跳过: {type(e).__name__}")
    if on_progress: on_progress(Stage.DONE, {"count": len(merged), "elapsed_ms": elapsed})
    if req.emit_usage_log is not None and not is_synthetic_run(raw_results):
        try:
            req.emit_usage_log("query", {"query": (query[:60] if query else query), "count": len(merged), "elapsed_ms": round(elapsed), "engines_used": list(raw_results.keys())[:8], **usage_log_attribution(engine_latency, engine_outcomes=engine_outcomes, decision=decision), "recovered": bool(recovery_info.get("recovered")) if recovery_info else False, "early_stopped": bool(early_stopped), "depth": depth, "mode": mode, "domain": domain, "max_results": max_results, "skip_cache": bool(skip_cache), **({"effect_row": run.effect_row} if run.effect_row else {})})
        except SHAPE_BENIGN:
            pass
    tfidf_scores = decision.get("tfidf_scores", [])
    if tfidf_scores and all(s.get("score", 0) == 0 for s in tfidf_scores): tfidf_scores = []
    out_results = _sort_results(merged, sort)
    out: dict[str, Any] = {
        "query": query, "engine": engine_label, "engines": engines,
        "engines_combo": engines_combo, "cached": False,
        "domain": domain, "elapsed_ms": elapsed,
        "tfidf_scores": tfidf_scores,
        "route_reason": decision.get("reason"),
        **({"route_trace": decision["route_trace"]} if isinstance(decision.get("route_trace"), dict) else {}),
        "results": out_results,
        "count": len(out_results), "engines_used": list(raw_results.keys()),
        "errors": _collect_errors(raw_results, engine_outcomes),
        "engine_outcomes": engine_outcomes,
        "funnel": funnel,
        "noise_dropped": _noise_dropped,
        "wasted_engine_ms": wasted_ms,
        "early_stopped": early_stopped,
        "reranker": reranker_status,
        "rank_method": rank_method,
        "minhash_removed": minhash_removed,
        "image_dup_removed": image_dup_removed,
        "image_dropped": image_dropped or None,
        "local_rerank_on": local_rerank_on,
        "recovery": recovery_info,
        "fact_alignment": fact_alignment,
        "number_conflict": number_conflict,
        "exclude_terms": exclude_terms,
        "excluded_count": excluded_count,
        "time_filtered": time_filtered,
        "time_filter_warning": time_filter_warning,
        **({"as_of": req.as_of} if req.as_of else {}),
        "cache_write_skip": cache_write_skip,
        "mode": mode, "depth": depth,
        "login_hint": decision.get("login_hint"),
    }
    if result_payload.get("site_filter") is not None: out["site_filter"] = result_payload["site_filter"]; out["site_filtered"] = result_payload.get("site_filtered", 0)
    for _key in ("operators", "video_filtered", "duration_filtered", "duration_unknown", "syndication_folded", "title_recalled", "variant_recalled", "phrase_dropped"):
        if _key in result_payload: out[_key] = result_payload[_key]
    if lang_pref_info is not None: out["lang_pref"] = lang_pref_info
    if timing is not None:
        eng_sum = sum(engine_latency.values()); out["timing"] = timing.summary(); out["timing"]["elapsed_ms"] = elapsed
        out["timing"]["dispatch"] = {"wall_ms": budget_used_ms, "engines_run": len(engine_latency), "engine_sum_ms": eng_sum, "parallel_efficiency": (round(eng_sum / budget_used_ms, 2) if budget_used_ms else None), "useful_ms": useful_ms, "wasted_ms": wasted_ms, **dispatch_tail, "early_stopped": early_stopped}
        if budget_total_ms is not None: out["timing"]["budget"] = {"used_ms": budget_used_ms, "total_ms": budget_total_ms}
    return out
