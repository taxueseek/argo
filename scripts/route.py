#!/usr/bin/env python3
"""route.py — 路由**编排**（本模块只做决策调度，规则与策略各自成模块）"""
from __future__ import annotations
import re, sys, time
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
from search_types import slot_record as dataclass
from typing import Any, Callable
from cli_io import dumps
try:
    from config import (load_config, get_engines, get_domains, config_stamp)
    from quota import get_quota_manager
    from engine_families import (engines_demote_for_lang, engines_not_for_lang, engine_langs, family_of, lang_allows, lang_hint_from_query)
except ImportError:
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    from config import (load_config, get_engines, get_domains, config_stamp)
    from quota import get_quota_manager
    from engine_families import (engines_demote_for_lang, engines_not_for_lang, engine_langs, family_of, lang_allows, lang_hint_from_query)
from macro_countries import is_foreign_macro_query
from route_domains import (  # noqa: E402
    match_domains,
    match_domain,
    _get_compiled_domains,
    _social_domain_first,
    _intent_gate,
    _ZH_LANG_GATED_DOMAINS,
    _DIFFUSE_SIGNAL_RE,
    _INTENT_MIN_TOKENS,
    platform_native_engine,
    vetoed_domain_names,
)
from route_cache import (  # noqa: E402
    _ROUTE_CACHE_SCHEMA,
    _ROUTE_CACHE_TTL_S,
    _ROUTE_CACHE_MAX_ENTRIES,
    _route_cache_enabled,
    _route_cache_file,
    _route_state_fingerprint,
    _route_cache_key,
    _route_cache_read,
    _route_cache_prune,
    _route_cache_write,
    _route_cache_entry_valid,
    _route_cache_pack_entry,
    invalidate_route_cache,
)
from route_log import sample_route  # noqa: E402
from route_bangs import resolve_bangs  # noqa: E402
from route_lang import (  # noqa: E402
    extract_features,
    _detect_lang_override,
    _feature_labels,
    _lang_label,
    _enabled_local_engines,
    _route_specs,
    _specs_snapshot,
    _select_language_engines,
    _merge_language_engines,
    _add_language_engines,
    _inject_multilingual_backup,
    _lang_aware_combo_order,
    _lang_must_keep,
    _family_lang,
    _filter_lang_bound_family,
    apply_lang_override,
    _move_to_tail,
    _LANG_EXCLUSIVE_ENGINES,
    _LANG_PREFERRED_ENGINES,
    _SOCIAL_ZH_GENERAL,
    _get_registry,
)
from paid_policy import insert_hedge
from route_primary import promote_executable_primary
from engine_families import is_finance_domain
from route_combo import (  # noqa: E402
    _expand_local_search,
    _general_fallback,
    general_kwargs,
    _filter_breaker_blocked,
    _maybe_add_geo_engine,
    _apply_intent_parallelism,
    _select_sub_engines,
    _get_engines_combo,
    _NARROW_ENGINES,
    _INTENT_PARALLELISM,
    inject_strong_semantic,
    intent_squeeze,
    geo_lang_must_keep,
    breaker_filter,
    engine_is_dead,
    is_engine_routable,
    build_refill_pool,
    backfill_after_breaker,
    select_tfidf_best, tfidf_lead_combo, TFIDF_STRONG_SCORE,
)
from route_policy import (  # noqa: E402
    _VERTICAL_NEW_SOURCE,
    _VERTICAL_KEEP,
    _new_source_budget_extra,
    _apply_engine_policy,
    _apply_policy_with_new_source_slots,
    domain_lang_excluded,
    is_pure_combo_domain,
    apply_domain_combo_rules,
    resolve_pure_combo_fallback,
    build_domain_must_keep,
)
def _build_engine_names() -> dict[str, str]:
    try:
        engines = get_engines()
    except Exception:
        return {}
    return {name: spec.get("label") or name for name, spec in engines.items()}
_ENGINE_NAMES_CACHE: dict[str, str] | None = None
_ENGINE_NAMES_STAMP: float | None = None
def _engine_names_map() -> dict[str, str]:
    global _ENGINE_NAMES_CACHE, _ENGINE_NAMES_STAMP
    try:
        stamp: float | None = config_stamp()
    except Exception:
        stamp = None
    if _ENGINE_NAMES_CACHE is None or _ENGINE_NAMES_STAMP != stamp:
        built = _build_engine_names()
        # 注册表瞬时读不到时 _build_engine_names 返回空表：空表不落缓存，否则它会
        # 随当前时间戳常驻，引擎显示名一直退化成裸名，直到配置变更才恢复。
        if not built: return {}
        _ENGINE_NAMES_CACHE = built; _ENGINE_NAMES_STAMP = stamp
    return _ENGINE_NAMES_CACHE
def _engine_display(name: str) -> str: return _engine_names_map().get(name, name)
def __getattr__(name: str):
    if name == "_ENGINE_NAMES": return _engine_names_map()
    if name in ("semantic_route", "get_router"):
        from tfidf_router import get_router, semantic_route
        globals()["semantic_route"] = semantic_route; globals()["get_router"] = get_router; return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
_LOGIN_STRONG_SIGNALS = ("我的关注", "我的收藏", "我的基金", "我的持仓", "我的订阅", "我的订单", "我的消息", "私密", "私有", "会员专享", "需要登录", "登录后", "关注列表", "收藏夹", "订阅列表")
_LOGIN_WEAK_SIGNALS = ("账号", "账户", "授权", "登录", "我的", "account", "login", "sign in", "members only", "subscription", "following", "favorites", "my ", "saved", "bookmarked", "private")
_LOGIN_SENSITIVE_DOMAINS = frozenset({"zhihu_content", "wechat_search", "social_search", "community", "user_profile"})
def _detect_login_intent(query: str, domain_name: str | None) -> dict[str, Any]:
    ql = query.lower()
    if any(s in query for s in _LOGIN_STRONG_SIGNALS): return {"needs_login": True, "reason": "含登录态强信号词（收藏/关注/持仓/私密等）"}
    if any(w in ql for w in _LOGIN_WEAK_SIGNALS):
        if domain_name in _LOGIN_SENSITIVE_DOMAINS: return {"needs_login": True, "reason": f"登录敏感域[{domain_name}] + 弱信号"}
    return {"needs_login": False, "reason": ""}
TFIDF_MIN_SCORE = 0.12
@dataclass(frozen=True)
class _RouteCtx:
    """route_query 三条分支的共享输入。done 是收尾闭包（负责 elapsed_ms 与采样）。"""
    query: str
    features: dict[str, Any]
    enabled: set[str]
    mode: str
    depth: str
    context: str
    engines_boost: list[str] | None
    lang_engines: list[str]
    tfidf_best: str | None
    tfidf_best_score: float
    tfidf_scores: list
    done: Callable[..., dict[str, Any]]
    narrow_domains_skipped: bool = False
def _build_route_trace(
    query: str,
    *,
    stage: str,
    domain: str | None,
    candidate_domains: list[str],
    features: dict[str, Any] | None,
    demoted_primary: str | None = None,
    semantic_rescue: dict[str, Any] | None = None,
    narrow_domains_skipped: bool = False,
) -> dict[str, Any]:
    """构造紧凑、确定性、可审计的自明路由追踪对象。"""
    feats = features or {}
    trace: dict[str, Any] = {
        "stage": stage,
        "primary_domain": domain,
        "candidate_domains": list(candidate_domains),
        "primary_lang": str(feats.get("primary_lang") or ""),
        "effective_lang": str(feats.get("effective_lang") or feats.get("primary_lang") or ""),
        "intents": list(feats.get("intents") or []),
    }
    if narrow_domains_skipped:
        trace["narrow_domains_skipped"] = True
    if demoted_primary:
        trace["demoted_primary"] = demoted_primary
    if semantic_rescue:
        trace["semantic_rescue"] = semantic_rescue
    try:
        from local_intent import explain_local_intent
    except ImportError:
        return trace
    li = explain_local_intent(query, domain)
    compact_li: dict[str, Any] = {
        "run_local": bool(li["run_local"]),
        "decision": str(li["decision"]),
        "score": float(li.get("score", 0.0)),
        "matched_signals": list(li["matched_signals"]),
    }
    if li.get("dampeners"):
        compact_li["dampeners"] = list(li["dampeners"])
    if li["run_local"] and li.get("cleaned_query") and li["cleaned_query"] != query.strip():
        compact_li["cleaned_query"] = str(li["cleaned_query"])
    trace["local_intent"] = compact_li
    return trace


def _route_by_domain(ctx: _RouteCtx, domain: dict[str, Any], secondary: list[dict[str, Any]], semantic_rescue: dict[str, Any] | None = None) -> dict[str, Any]:
    query = ctx.query; features = ctx.features; enabled = ctx.enabled; mode, depth, context = ctx.mode, ctx.depth, ctx.context
    engines_boost, lang_engines = ctx.engines_boost, ctx.lang_engines; tfidf_best, tfidf_best_score = ctx.tfidf_best, ctx.tfidf_best_score; tfidf_scores = ctx.tfidf_scores; _done = ctx.done
    is_catch_all = not domain.get("patterns", []); engines_combo = _get_engines_combo(domain, enabled, mode, features, query=query)
    _dom_specs = _route_specs()
    try:
        from route_policy import pattern_seed_engines
        _pattern_seeds = pattern_seed_engines(query, str(domain.get("name") or ""), enabled, _dom_specs, mode=mode)
    except Exception:
        _pattern_seeds = []
    if features.get("primary_lang") in ("ja", "ko") and engines_combo:
        _drop = set(engines_not_for_lang(engines_combo, features.get("primary_lang") or "ja", _dom_specs)); _filtered = [e for e in engines_combo if e not in _drop]
        engines_combo = _filtered or [e for e in ["anysearch"] if e in enabled] or engines_combo
    engines_combo = apply_domain_combo_rules(domain, engines_combo, query, enabled, _dom_specs); _pure_combo = is_pure_combo_domain(domain)
    if not _pure_combo: engines_combo = _merge_language_engines(engines_combo, features, lang_engines); engines_combo = _lang_aware_combo_order(engines_combo, features, domain.get("name"), enabled, query)
    if not engines_combo:
        if _pure_combo: engines_combo = resolve_pure_combo_fallback(domain)
        if not engines_combo: engines_combo = _general_fallback(enabled, **general_kwargs(features, mode, depth, context)); engines_combo = _expand_local_search(engines_combo, features)
    if tfidf_best and tfidf_best in engines_combo: confidence = 0.95
    elif tfidf_best and tfidf_best != engines_combo[0]:
        confidence = 0.8
        if is_catch_all and tfidf_best_score > TFIDF_STRONG_SCORE and tfidf_best in enabled: engines_combo = [tfidf_best] + [e for e in engines_combo if e != tfidf_best]; confidence = 0.85
    else:
        confidence = 0.9
        if is_catch_all and tfidf_best and tfidf_best_score > TFIDF_STRONG_SCORE and tfidf_best in enabled: engines_combo.insert(0, tfidf_best); confidence = 0.8
    if not _pure_combo and not is_finance_domain(domain): engines_combo = _maybe_add_geo_engine(engines_combo, features, enabled)
    if secondary and not _pure_combo:
        try:
            # 必须读已验证引擎全表（selection_session 内 O(1) 命中缓存）；
            # _specs_snapshot() 在 engines 未加载时为空表，会导致 66 个引擎退化为 web_general 而误丢次域主源。
            _sec_specs = get_engines()
            if not isinstance(_sec_specs, dict): _sec_specs = {}
            fam_count: dict[str, int] = {}
            for _e in engines_combo: _f = family_of(_e, _sec_specs.get(_e)); fam_count[_f] = fam_count.get(_f, 0) + 1
        except Exception:
            fam_count = None
        for _sec in secondary:
            _sp = _sec.get("primary")
            if not _sp or _sp not in enabled or _sp in engines_combo: continue
            if fam_count is not None:
                _f = family_of(_sp, _sec_specs.get(_sp))
                if _f == "web_general" and fam_count.get(_f, 0) >= 2: continue
                fam_count[_f] = fam_count.get(_f, 0) + 1
            engines_combo.append(_sp)
            if len(engines_combo) >= 4: break
    parallel = bool(domain.get("parallel", False)) or len(engines_combo) > 2
    if mode == "fast": parallel = False
    engines_combo, parallel = _apply_intent_parallelism(engines_combo, features, domain, mode, parallel); must_keep = build_domain_must_keep(domain, features, enabled, _pure_combo, engine_is_dead)
    if not _pure_combo: must_keep.extend(_lang_must_keep(features, enabled, engines_combo, query))
    for _seed in _pattern_seeds:
        if _seed in engines_combo and _seed not in must_keep: must_keep.append(_seed)
    pre_policy_pool = build_refill_pool(engines_combo, mode, depth, context)
    _lang_excluded = domain_lang_excluded(domain, query, _dom_specs, extra_engines=engines_combo)
    engines_combo = _apply_policy_with_new_source_slots(domain, engines_combo, mode=mode, depth=depth, context=context, enabled=enabled, engines_boost=engines_boost, must_keep=must_keep, excluded=_lang_excluded)
    engines_combo = _filter_lang_bound_family(engines_combo, features, _dom_specs, query); engines_combo, parallel = intent_squeeze(engines_combo, features, domain, mode, parallel, must_keep)
    engines_combo = _inject_multilingual_backup(engines_combo, enabled, features); p = domain.get("primary"); _foreign_macro = (domain.get("name") == "macro_data" and is_foreign_macro_query(query) and not re.search(r"(?i)\bfred\b", query))
    _research_boost = bool(context == "research" and engines_boost)
    if (p and p in engines_combo and engines_combo[0] != p and not _foreign_macro and not _research_boost):
        try:
            from circuit_breaker import get_breaker
            st = get_breaker().status(p)
            if st.get("state") == engine_states.BREAKER_DISABLED or int(st.get("cooldown_remain") or 0) > 0: p = None
        except Exception as _exc:  # 侧信道：熔断状态只影响 primary 扶正提示（规则见 except_sets）
            import logging
            logging.getLogger("unified_search").debug(f"breaker.status({p!r}) 读取失败，按未熔断处理: {_exc!r}")
        if p and p in engines_combo: engines_combo = [p] + [e for e in engines_combo if e != p]
    _native = platform_native_engine(query) if domain.get("name") == "social" else None
    if _native and _native in enabled and engines_combo \
            and _native != engines_combo[0]:
        # 平台原生搜索排到前面时，不缩短后面的搜索方式列表：策略层已经为
        # _VERTICAL_NEW_SOURCE 登记的新搜索方式保留了位置，按原长度截断会
        # 把刚保留下来的搜索方式去掉（x_nitter 实测）。
        _pre_len = len(engines_combo); engines_combo = [_native] + [e for e in engines_combo if e != _native]
        _keep_new = [e for e in _VERTICAL_NEW_SOURCE.get(domain.get("name"), ()) if e in engines_combo]
        _truncated = engines_combo[:max(_pre_len, 1)]
        for _e in _keep_new:
            if _e not in _truncated: _truncated.append(_e)
        engines_combo = _truncated
    engines_combo, _strong = inject_strong_semantic(engines_combo, tfidf_best=tfidf_best, score=tfidf_best_score, is_catch_all=is_catch_all, enabled=enabled)
    if _strong: confidence = 0.9
    engines_combo = backfill_after_breaker(engines_combo, enabled, features=features, query=query, skip_aux=_pure_combo, refill_pool=pre_policy_pool)
    if (mode == "fast" and context != "research") or len(engines_combo) <= 1: parallel = False
    elif context == "research": parallel = True
    elif len(engines_combo) <= 2 and not domain.get("parallel", False): parallel = parallel and len(engines_combo) > 2
    engines_combo = insert_hedge(engines_combo, domain.get("name", ""), mode, enabled, lang=str((features or {}).get("primary_lang") or "")); engines_combo, _demoted = promote_executable_primary(engines_combo, enabled=enabled)
    return _done(
        engine=engines_combo[0],
        engines=engines_combo,
        engines_combo=engines_combo,
        engines_fallback=[e for e in (domain.get("engines_combo") or []) if e in enabled and e not in set(engines_combo)],
        reason=(f"{_feature_labels(features)} → " + (f"语义兜底命中域 [{domain.get('name', '?')}] (score={semantic_rescue['score']:.2f}, 词={','.join(semantic_rescue.get('matched_terms') or [])[:30]})" if semantic_rescue else f"命中域 [{domain.get('name', '?')}]") + (f" [TF-IDF→{tfidf_best}]" if tfidf_best and tfidf_best in engines_combo else "") + (" [TF-IDF覆写catch-all]" if is_catch_all and tfidf_best and tfidf_best_score > TFIDF_STRONG_SCORE and tfidf_best in engines_combo else "") + (f" [boost={engines_boost}]" if engines_boost else "") + f" → {_engine_display(engines_combo[0])}"),
        confidence=(min(confidence, 0.85) if semantic_rescue else confidence), features=features,
        domain=domain.get("name"), parallel=parallel,
        no_early_stop=bool(domain.get("no_early_stop", False)),
        early_stop_min_results=domain.get("early_stop_min_results"),
        tfidf_scores=([{"engine": n, "score": s} for n, s, _ in tfidf_scores] if tfidf_best and tfidf_best in engines_combo else []),
        mode=mode, depth=depth, context=context,
        login_hint=_detect_login_intent(query, domain.get("name")),
        route_trace=_build_route_trace(
            query,
            stage=("semantic_domain" if semantic_rescue else "domain_rule"),
            domain=domain.get("name"),
            candidate_domains=[str(d.get("name")) for d in ([domain] + list(secondary)) if d.get("name")],
            features=features,
            demoted_primary=_demoted,
            semantic_rescue=semantic_rescue,
            narrow_domains_skipped=bool(getattr(ctx, "narrow_domains_skipped", False)),
        ),
    )
def _route_by_tfidf(ctx: _RouteCtx) -> dict[str, Any]:
    query = ctx.query; features = ctx.features; enabled = ctx.enabled; mode, depth, context = ctx.mode, ctx.depth, ctx.context
    engines_boost, lang_engines = ctx.engines_boost, ctx.lang_engines; tfidf_best, tfidf_best_score = ctx.tfidf_best, ctx.tfidf_best_score; tfidf_scores = ctx.tfidf_scores; _done = ctx.done
    domain = None  # 能走到这里说明没有域命中（含兜底域）
    engines_combo = tfidf_lead_combo(tfidf_best, tfidf_best_score, enabled, **general_kwargs(features, mode, depth, context)); engines_combo = _expand_local_search(engines_combo, features)
    engines_combo = _merge_language_engines(engines_combo, features, lang_engines); engines_combo = _maybe_add_geo_engine(engines_combo, features, enabled)
    try:
        from route_policy import insert_pattern_seeds, pattern_seed_engines
        _pattern_seeds = pattern_seed_engines(query, "general_search", enabled, get_engines(), mode=mode)
        engines_combo = insert_pattern_seeds(engines_combo, _pattern_seeds)
    except Exception:
        _pattern_seeds = []
    if mode == "fast": parallel = False
    else:
        parallel = len(engines_combo) > 1
    engines_combo, parallel = _apply_intent_parallelism(engines_combo, features, None, mode, parallel); must_keep = geo_lang_must_keep(features, enabled, engines_combo, query)
    for _seed in _pattern_seeds:
        if _seed in engines_combo and _seed not in must_keep: must_keep.append(_seed)
    engines_combo = _apply_policy_with_new_source_slots(domain, engines_combo, mode=mode, depth=depth, context=context, enabled=enabled, engines_boost=engines_boost, must_keep=must_keep)
    engines_combo = _filter_lang_bound_family(engines_combo, features, _route_specs(), query); engines_combo, parallel = intent_squeeze(engines_combo, features, None, mode, parallel, must_keep)
    engines_combo = _inject_multilingual_backup(engines_combo, enabled, features); engines_combo = breaker_filter(engines_combo, enabled, features=features, query=query)
    engines_combo, _demoted = promote_executable_primary(engines_combo, enabled=enabled)
    if mode == "fast": parallel = False
    else:
        parallel = len(engines_combo) > 1
    return _done(
        engine=engines_combo[0],
        engines=engines_combo,
        engines_combo=engines_combo,
        reason=((f"TF-IDF 语义路由 → {_engine_display(engines_combo[0])}" if tfidf_best == engines_combo[0] else f"TF-IDF 低分辅源 → {_engine_display(tfidf_best)}（通用保底领队）" if tfidf_best in engines_combo else f"TF-IDF 回退通用保底 → {_engine_display(engines_combo[0])}") + f" (score={tfidf_best_score:.3f}, 正则未命中)" + (f" [boost={engines_boost}]" if engines_boost else "")),
        confidence=0.85, features=features, domain="general_search",
        parallel=parallel,
        tfidf_scores=[{"engine": n, "score": s} for n, s, _ in tfidf_scores],
        mode=mode, depth=depth, context=context,
        login_hint=_detect_login_intent(query, None),
        route_trace=_build_route_trace(
            query,
            stage="tfidf",
            domain="general_search",
            candidate_domains=[],
            features=features,
            demoted_primary=_demoted,
            narrow_domains_skipped=bool(getattr(ctx, "narrow_domains_skipped", False)),
        ),
    )
def _route_academic(ctx: _RouteCtx, domain: dict[str, Any], entity_type: str) -> dict[str, Any]:
    """学术专用路由（方案乙）：源池收窄 + 预算窗 + 诚实缺口。

    - 选源：academic_pipeline.narrow_academic_combo（论文池/试验台账），
      显式 --engine 已在上层分流（本函数只处理 auto 路径）。
    - 预算：deep/research 不截断；auto/balanced 取前 7；fast 取前 3——
      与通用预算窗同口径，但成员恒学术（禁语言合并拉入 local_bing 等通用源）。
    - 缺口：源池全缺席时 engines_combo 为空并在 reason 标缺口，由执行层诚实
      返回空结果 + failures，不补通用源冒充学术（MECE 实体隔离）。
    - 语言：zh_filter_en_only 既有规则经 apply_domain_combo_rules 保留
      （中文查询过滤 en-only 源），但不再经 _merge_language_engines 拉通用源。
    """
    query = ctx.query; features = ctx.features; enabled = ctx.enabled; mode, depth, context = ctx.mode, ctx.depth, ctx.context
    engines_boost = ctx.engines_boost; _done = ctx.done
    try:
        from academic_pipeline import narrow_academic_combo
        declared = list((domain or {}).get("engines_combo") or [])
        combo = narrow_academic_combo(declared, enabled, entity_type=entity_type)
    except ImportError:
        combo = [e for e in ((domain or {}).get("engines_combo") or []) if e in enabled]
    # 中文查询过滤 en-only 源（既有域规则，保持；空回退严禁混入通用源）
    try:
        combo = apply_domain_combo_rules(domain or {"name": "academic"}, list(combo), query, enabled, get_engines())
        if entity_type == "trial":
            from academic_pipeline import TRIAL_SOURCES
            combo = [e for e in combo if e in TRIAL_SOURCES]
        else:
            from academic_pipeline import PUBLICATION_SOURCES
            _pub_set = set(PUBLICATION_SOURCES)
            combo = [e for e in combo if e in _pub_set]
    except (ImportError, TypeError, ValueError, KeyError, AttributeError) as _ce:
        import logging as _lgc
        _lgc.getLogger("unified_search.route").debug(f"学术域规则跳过: {type(_ce).__name__}")
    # 显式 engines_boost 仅在学术源池内生效（前置保序，禁越池注入通用源）
    _applied_boost: list[str] = []
    if engines_boost and combo:
        _combo_set = set(combo)
        _applied_boost = [e for e in dict.fromkeys(engines_boost) if e in _combo_set]
        if _applied_boost:
            combo = _applied_boost + [e for e in combo if e not in set(_applied_boost)]
    # 预算窗（与 engine_policy 同口径的近似）：fast 3、auto/balanced 7、deep/research 不截断
    try:
        from engine_policy import combo_budget
        _budget = combo_budget(mode=mode, depth=depth, context=context)
    except Exception:
        _budget = None
    if _budget is None:
        _budget = 3 if mode in ("fast", "budget") else 7
        if depth == "deep" or context == "research":
            _budget = max(len(combo), 1)
    kept = combo[:max(int(_budget), 1)] if combo else []
    if kept:
        kept, _demoted_acad = promote_executable_primary(kept, enabled=enabled)
    else:
        _demoted_acad = None
    if not kept:
        reason = f"学术管线（entity={entity_type}）：学术源池无可用引擎（缺口诚实上报，不回落通用源）"
        _ad = "academic" if entity_type == "publication" else "clinical_trials"
        return _done(engine="none", engines=[], engines_combo=[], engines_fallback=[], reason=reason, confidence=0.0, features=features, domain=_ad, parallel=False, mode=mode, depth=depth, context=context, login_hint=_detect_login_intent(query, "academic"), entity_type=entity_type, academic_pipe=True, sources_gap=["academic_pool_empty"], route_trace=_build_route_trace(query, stage="academic_pipe", domain=_ad, candidate_domains=[_ad], features=features))
    parallel = len(kept) > 1 and mode != "fast"
    reason = f"学术专用管线（entity={entity_type}，源池收窄 {len(combo)}→{len(kept)}）→ {_engine_display(kept[0])}" + (f" [boost={_applied_boost}]" if _applied_boost else "")
    _ad = "academic" if entity_type == "publication" else "clinical_trials"
    return _done(engine=kept[0], engines=kept, engines_combo=kept, engines_fallback=[e for e in combo if e not in kept], reason=reason, confidence=0.9, features=features, domain=_ad, parallel=parallel, no_early_stop=(depth == "deep" or context == "research"), mode=mode, depth=depth, context=context, login_hint=_detect_login_intent(query, "academic"), entity_type=entity_type, academic_pipe=True, route_trace=_build_route_trace(query, stage="academic_pipe", domain=_ad, candidate_domains=[_ad], features=features, demoted_primary=_demoted_acad))


def _route_by_fallback(ctx: _RouteCtx) -> dict[str, Any]:
    query = ctx.query; features = ctx.features; enabled = ctx.enabled; mode, depth, context = ctx.mode, ctx.depth, ctx.context
    engines_boost, lang_engines = ctx.engines_boost, ctx.lang_engines; tfidf_best, tfidf_best_score = ctx.tfidf_best, ctx.tfidf_best_score; tfidf_scores = ctx.tfidf_scores; _done = ctx.done
    fallback_combo = _general_fallback(enabled, **general_kwargs(features, mode, depth, context))
    if features.get("primary_lang") in ("ja", "ko") and _get_registry is not None:
        lang_combo = _select_sub_engines(_enabled_local_engines(), features); non_local = [e for e in fallback_combo if not e.startswith("local_")]
        if "anysearch" in non_local: non_local = ["anysearch"] + [e for e in non_local if e != "anysearch"]
        if lang_combo: fallback_combo = (non_local + lang_combo) if non_local else lang_combo
        else:
            fallback_combo = non_local or fallback_combo
    else:
        fallback_combo = _expand_local_search(fallback_combo, features)
    fallback_combo = _merge_language_engines(fallback_combo, features, lang_engines); fallback_combo = _maybe_add_geo_engine(fallback_combo, features, enabled)
    try:
        from route_policy import insert_pattern_seeds, pattern_seed_engines
        _seed_fb = pattern_seed_engines(query, "general_search", enabled, _route_specs(), mode=mode)
        fallback_combo = insert_pattern_seeds(fallback_combo, _seed_fb)
    except Exception:
        _seed_fb = []
    must_keep_fb = geo_lang_must_keep(features, enabled, fallback_combo, query)
    for _seed in _seed_fb:
        if _seed in fallback_combo and _seed not in must_keep_fb: must_keep_fb.append(_seed)
    fallback_combo = _apply_engine_policy(fallback_combo, mode=mode, depth=depth, context=context, engines_boost=engines_boost, enabled=enabled, must_keep=must_keep_fb)
    fallback_combo = breaker_filter(fallback_combo, enabled, empty=("anysearch",)); fallback_combo, _demoted = promote_executable_primary(fallback_combo, enabled=enabled)
    low = tfidf_scores and all(s[1] < TFIDF_MIN_SCORE for s in tfidf_scores); reason = (f"TF-IDF 低分回退通用引擎 → {_engine_display(fallback_combo[0])}" if low else f"无匹配域，回退 {_engine_display(fallback_combo[0])}")
    return _done(engine=fallback_combo[0], engines=fallback_combo, engines_combo=fallback_combo, engines_fallback=[], reason=reason, confidence=0.35 if low else 0.3, features=features, domain="general_search", parallel=False if mode == "fast" else len(fallback_combo) > 1, tfidf_scores=[{"engine": n, "score": s} for n, s, _ in tfidf_scores] if tfidf_best else [], mode=mode, depth=depth, context=context, login_hint=_detect_login_intent(query, None), route_trace=_build_route_trace(query, stage="fallback", domain="general_search", candidate_domains=[], features=features, demoted_primary=_demoted, narrow_domains_skipped=bool(getattr(ctx, "narrow_domains_skipped", False))))
def route_query(query: str, engine_override: str = "auto", mode: str = "auto", depth: str = "fast", context: str = "search", engines_boost: list[str] | None = None, lang_override: list[str] | None = None, academic_pipe: bool = False, sites: list[str] | None = None, filetypes: list[str] | None = None, intitles: list[str] | None = None, inurls: list[str] | None = None) -> dict[str, Any]:
    """路由决策主函数（一次请求共享同一份选源状态快照）。

    academic_pipe=True（--intent academic / --academic-deep 触发）走学术专用管线：
    域命中时 combo 只收学术源池，且跳过语言合并/geo/通用种子；未命中学术域也只以
    学术源池回退，禁回落 general_search（基线实测三靶落 general_search 的堵口）。
    """
    from router_select import selection_session
    with selection_session():
        return _route_query_impl(query, engine_override=engine_override, mode=mode, depth=depth, context=context, engines_boost=engines_boost, lang_override=lang_override, academic_pipe=academic_pipe, sites=sites, filetypes=filetypes, intitles=intitles, inurls=inurls)


def _route_query_impl(query: str, engine_override: str = "auto", mode: str = "auto", depth: str = "fast", context: str = "search", engines_boost: list[str] | None = None, lang_override: list[str] | None = None, academic_pipe: bool = False, sites: list[str] | None = None, filetypes: list[str] | None = None, intitles: list[str] | None = None, inurls: list[str] | None = None) -> dict[str, Any]:
    start = time.perf_counter()
    def _done(**kw: Any) -> dict[str, Any]:
        try:
            from router_select import maybe_reorder_final
            kw = maybe_reorder_final(kw, request_mode=mode, engine_override=engine_override)
        except Exception as _exc:  # 选源代数是增强层，失败必须保持原决策
            import logging
            logging.getLogger("unified_search.route").debug(f"router_select 跳过: {type(_exc).__name__}")
        base = {"elapsed_ms": round((time.perf_counter() - start) * 1000, 3), "engine_request": (engine_override or "auto")}
        base.update(kw); sample_route(base, kw); return base
    _bangs = resolve_bangs(query)
    if _bangs: engine_override, query = _bangs
    if engine_override and engine_override != "auto":
        engines = [e.strip() for e in engine_override.split(",") if e.strip()]
        if not engines: engines = ["anysearch"]
        _feats = extract_features(query)
        if lang_override: _feats = apply_lang_override(_feats, lang_override)
        _hits = match_domains(query, max_n=1, primary_lang=_feats.get("primary_lang"), intents=_feats.get("intents")); _domain = _hits[0].get("name") if _hits else None
        return _done(engine=engines[0], engines=engines, engines_combo=engines, reason=f"用户指定: {', '.join(engines)}", confidence=1.0, features=_feats, domain=_domain, parallel=False, mode=mode, depth=depth, context=context, login_hint=_detect_login_intent(query, _domain), route_trace=_build_route_trace(query, stage="bang" if _bangs else "explicit", domain=_domain, candidate_domains=[_domain] if _domain else [], features=_feats))
    features = extract_features(query)
    if lang_override: features = apply_lang_override(features, lang_override)
    lang_engines = _select_language_engines(features); enabled = set(get_engines(routable_only=True).keys())
    if not enabled:
        from source_lifecycle import quarantined_engines
        quarantined = quarantined_engines(); enabled = {k for k, s in get_engines().items() if not s.get("explicit_only") and k not in quarantined}
    quota_mgr = get_quota_manager()  # 预算过滤 + auto/deep 硬耗尽剔除（fail-open）
    try:
        from router_select import quota_available, quota_state
        _exhausted, hard_down = quota_state(quota_mgr)
        if mode in ("fast", "budget"):
            enabled = {e for e in enabled if quota_available(e, mode, quota_mgr)}
        elif hard_down:
            enabled = (enabled - hard_down) or enabled
    except Exception:
        if mode in ("fast", "budget"): enabled = {e for e in enabled if quota_mgr.is_available(e, mode=mode)}
        else:
            try:
                bulk_hard_down = getattr(quota_mgr, "hard_down_engines", None)
                hard_down = bulk_hard_down() if callable(bulk_hard_down) else {e for e in enabled if quota_mgr.is_hard_down(e)}
            except Exception:
                hard_down = {e for e in enabled if quota_mgr.is_hard_down(e)}
            if hard_down: enabled = (enabled - hard_down) or enabled
    domains_cfg = get_domains()
    if academic_pipe:
        # 学术专用管线：一律钉 academic 域语义（源池收窄在 _route_by_domain 内完成），
        # 不吃 TF-IDF 通用覆写与次域拉入；试验实体由源池分流（见 academic_pipeline）。
        _acad_domain = next((d for d in domains_cfg if d.get("name") == "academic"), None) or {}
        _domain_hits = [_acad_domain] if _acad_domain else []
        domain = _acad_domain if _acad_domain else None
        secondary = []
        try:
            from academic_pipeline import entity_type_for_query as _etq
            _entity_type = _etq(query)
        except ImportError:
            _entity_type = "publication"
    else:
        _domain_hits = match_domains(query, domains_cfg, primary_lang=features.get("primary_lang"), intents=features.get("intents")); domain = _domain_hits[0] if _domain_hits else None
        secondary = _domain_hits[1:] if len(_domain_hits) > 1 else []
        _entity_type = "publication"
    from route_domains import _is_long_multi_condition_query
    _narrow_skipped = (not academic_pipe) and _is_long_multi_condition_query(query)
    semantic_rescue: dict[str, Any] | None = None
    _is_catchall_domain = domain is None or domain.get("name") == "chinese_general" or not domain.get("patterns")
    if not academic_pipe and not _narrow_skipped and _is_catchall_domain:
        try:
            from semantic_classifier import classify_daily_domain
        except ImportError:
            classify_daily_domain = None  # type: ignore
        if classify_daily_domain is not None:
            _vetoed_doms = vetoed_domain_names(query, domains_cfg)
            # 口语对比/通用咨询句若已出现比较词，禁止语义兜底把其拉回学术或单点模型目录
            if features.get("has_compare"):
                _vetoed_doms.update({"academic", "ai_model"})
            _sem_res = classify_daily_domain(
                query,
                primary_lang=features.get("primary_lang"),
                vetoed_domains=_vetoed_doms,
            )
            _rescued_name = _sem_res.get("label")
            if _rescued_name:
                _rescued_dom = next((d for d in domains_cfg if d.get("name") == _rescued_name), None)
                if _rescued_dom is not None:
                    if domain is not None and domain.get("name") != _rescued_name:
                        secondary = [domain] + [s for s in secondary if s.get("name") != _rescued_name]
                    domain = _rescued_dom
                    semantic_rescue = {
                        "domain": _rescued_name,
                        "score": _sem_res["score"],
                        "margin": _sem_res["margin"],
                        "matched_terms": _sem_res["matched_terms"],
                        "top_candidates": _sem_res["top_candidates"],
                    }
    hard_domain = bool(domain and domain.get("patterns") and domain.get("name") != "chinese_general"); tfidf_best = None; tfidf_best_score = 0.0
    tfidf_scores: list = []
    # 长多条件查询同步抑制 TF-IDF，防止域守卫让位后又被窄垂直源（musicbrainz/imdb/opensky 等）抢领队
    skip_tfidf = academic_pipe or _narrow_skipped or (mode == "fast" and hard_domain)
    if not skip_tfidf:
        try:
            _semantic_route = sys.modules[__name__].semantic_route
            _vetoed: set[str] = set()
            if not hard_domain:
                try:
                    from route_primary import domain_vetoed_engines
                    _vetoed = domain_vetoed_engines(query, domains_cfg)
                except Exception:
                    _vetoed = set()
            tfidf_best, tfidf_best_score, tfidf_scores = select_tfidf_best(query, features, _route_specs(), _semantic_route, min_score=TFIDF_MIN_SCORE, enabled=enabled, vetoed=_vetoed)
        except ImportError:
            pass
        except Exception as e:
            import logging
            logging.getLogger("unified_search.route").debug(f"TF-IDF 路由跳过: {type(e).__name__}")
    ctx = _RouteCtx(query=query, features=features, enabled=enabled, mode=mode, depth=depth, context=context, engines_boost=engines_boost, lang_engines=lang_engines, tfidf_best=tfidf_best, tfidf_best_score=tfidf_best_score, tfidf_scores=tfidf_scores, done=_done, narrow_domains_skipped=_narrow_skipped)
    if academic_pipe:
        return _route_academic(ctx, domain or {}, _entity_type)
    if engine_override in ("", "auto"):
        _op_kinds: list[str] = []
        if (sites is not None and any(str(s).strip() for s in sites)) or (
            sites is None and re.search(r"(?<![\w-])site:\s*[a-zA-Z0-9.\-]+", query or "", re.I)
        ):
            _op_kinds.append("site")
        if filetypes and any(str(f).strip() for f in filetypes):
            _op_kinds.append("filetype")
        if intitles and any(str(t).strip() for t in intitles):
            _op_kinds.append("intitle")
        if inurls and any(str(u).strip() for u in inurls):
            _op_kinds.append("inurl")
        # site:/filetype: 锁原生单源有既有契约；intitle:/inurl: 有结果侧标题/URL 过滤兜底，
        # 叠在自带专有数据源池的垂直域上时，保留原垂直源池而非劫持成通用单源。
        _specialist_domains = {"academic", "wechat_search", "job", "code_search"}
        _has_site_or_ft = bool({"site", "filetype"} & set(_op_kinds))
        if _op_kinds and (_has_site_or_ft or (domain or {}).get("name") not in _specialist_domains):
            from route_domains import operator_scoped_engine, operator_scoped_fallbacks
            _op_eng = operator_scoped_engine(_op_kinds, enabled=enabled)
            if _op_eng and _op_eng in enabled:
                _sd = domain or {}
                _stage = "site_scope" if "site" in _op_kinds else ("filetype_scope" if "filetype" in _op_kinds else "operator_scope")
                _label = "+".join(f"{k}:" for k in _op_kinds)
                return _done(engine=_op_eng, engines=[_op_eng], engines_combo=[_op_eng], engines_fallback=operator_scoped_fallbacks(_op_eng, _op_kinds, enabled), reason=f"{_label} 限定 → {_engine_display(_op_eng)}（结构化约束需原生下推）", confidence=0.9, features=features, domain=_sd.get("name"), parallel=False, mode=mode, depth=depth, context=context, login_hint=_detect_login_intent(query, _sd.get("name")), route_trace=_build_route_trace(query, stage=_stage, domain=_sd.get("name"), candidate_domains=[str(d.get("name")) for d in ([_sd] + list(secondary)) if d.get("name")], features=features))
    if domain: return _route_by_domain(ctx, domain, secondary, semantic_rescue=semantic_rescue)
    if tfidf_best and tfidf_best in enabled: return _route_by_tfidf(ctx)
    return _route_by_fallback(ctx)
def _clone_json_val(v: Any) -> Any:
    if isinstance(v, dict): return {k: _clone_json_val(val) for k, val in v.items()}
    if isinstance(v, list): return [_clone_json_val(item) for item in v]
    return v
def route_query_cached(query: str, engine_override: str = "auto", mode: str = "auto", depth: str = "fast", context: str = "search", engines_boost: list[str] | None = None, lang_override: list[str] | None = None, academic_pipe: bool = False, sites: list[str] | None = None, filetypes: list[str] | None = None, intitles: list[str] | None = None, inurls: list[str] | None = None) -> dict[str, Any]:
    """route_query 的跨进程缓存包装：按文件 mtime/size 复用内存解析结果，跳过重复读盘与反序列化。

    lang_override / academic_pipe / sites / filetypes / intitles / inurls 均不在跨进程缓存键里；
    命中任一即旁路，且旁路时必须把全部参数原样透传，避免分支各传一部分导致参数丢失。
    """
    import json
    if lang_override or sites or filetypes or intitles or inurls or academic_pipe: return route_query(query, engine_override=engine_override, mode=mode, depth=depth, context=context, engines_boost=engines_boost, lang_override=lang_override, academic_pipe=academic_pipe, sites=sites, filetypes=filetypes, intitles=intitles, inurls=inurls)
    if not _route_cache_enabled(): return route_query(query, engine_override=engine_override, mode=mode, depth=depth, context=context, engines_boost=engines_boost)
    fingerprint = _route_state_fingerprint()
    if not fingerprint: return route_query(query, engine_override=engine_override, mode=mode, depth=depth, context=context, engines_boost=engines_boost)
    t0 = time.time(); key = _route_cache_key(query, engine_override, mode, depth, context, engines_boost, fingerprint)
    if key is None: return route_query(query, engine_override=engine_override, mode=mode, depth=depth, context=context, engines_boost=engines_boost)  # 键函数防线：空指纹不查不写
    entries = _route_cache_read(); hit = entries.get(key)
    if _route_cache_entry_valid(hit, _ROUTE_CACHE_TTL_S):
        decision = _clone_json_val(hit["decision"]); decision["route_cached"] = True; decision["elapsed_ms"] = round((time.time() - t0) * 1000, 2); sample_route(decision, decision); return decision
    decision = route_query(query, engine_override=engine_override, mode=mode, depth=depth, context=context, engines_boost=engines_boost); decision["route_cached"] = False
    try:
        if json.loads(json.dumps(decision, ensure_ascii=False)) == decision:
            entries = dict(entries)
            entries[key] = _route_cache_pack_entry(decision); _route_cache_write(_route_cache_prune(entries))
    except (TypeError, ValueError):
        pass
    return decision
def _cli():
    import argparse
    parser = argparse.ArgumentParser(description="Unified Search v2 路由器"); parser.add_argument("query"); parser.add_argument("--engine", default="auto")
    parser.add_argument("--mode", default="auto", choices=["fast", "auto", "deep", "budget"]); parser.add_argument("--json", action="store_true")
    args = parser.parse_args(); decision = route_query(args.query, engine_override=args.engine, mode=args.mode)
    if args.json: print(dumps(decision))
    else:
        print(f"引擎: {decision['engine']}")
        print(f"组合: {decision.get('engines_combo', decision['engines'])}")
        print(f"原因: {decision['reason']}")
        print(f"置信度: {decision['confidence']:.2f}")
        print(f"耗时: {decision.get('elapsed_ms', 0):.3f} ms")
if __name__ == "__main__": _cli()
