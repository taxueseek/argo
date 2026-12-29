#!/usr/bin/env python3
"""route_combo.py — 引擎组合的装配与裁剪。"""
from __future__ import annotations
from typing import Any, Callable
from config import get_engines
from general_pool import (configured_general_pool as _configured_general_pool, general_fallback as _general_fallback, general_kwargs, ranked_general as _ranked_general)
from quota import get_quota_manager
from source_selection import candidate_allowed
from route_lang import (_enabled_local_engines, _filter_lang_bound_family, _get_registry, _lang_must_keep, _route_specs, _specs_snapshot, lang_allows)
_VERTICAL_FLOOR = 0.15
_UNRESOLVED: Any = object()
_adaptive_learner: Any = _UNRESOLVED
def _get_learner() -> Any:
    global _adaptive_learner
    if _adaptive_learner is _UNRESOLVED:
        try:
            from adaptive import get_learner
            _adaptive_learner = get_learner()
        except Exception:
            _adaptive_learner = None
    return _adaptive_learner
def _expand_local_search(engine_list: list[str], features: dict | None = None) -> list[str]:
    if "local_search" not in engine_list: return engine_list
    if _get_registry is None: return engine_list
    sub_engines = _enabled_local_engines()  # 内部自取注册表，此处不再重复加载
    if not sub_engines: return engine_list
    selected = _select_sub_engines(sub_engines, features); result = [e for e in engine_list if e != "local_search"]
    for eng in selected[:4]:
        if eng not in result: result.append(eng)
    return result
def _breaker_blocked(engine_id: str) -> bool:
    try:
        from router_select import current_session
        session = current_session()
    except Exception:
        session = None
    if session is not None and engine_id in session.combo_breakers:
        return session.combo_breakers[engine_id]
    try:
        from circuit_breaker import get_breaker
        breaker = get_breaker(); st = breaker.status(engine_id)
    except Exception as _exc:
        import logging
        logging.getLogger("unified_search").debug(f"breaker.status 读取失败，按健康处理: {_exc!r}")
        result = False
    else:
        import engine_states
        state = st.get("state")
        if not engine_states.is_breaker_routable(state):
            if state == engine_states.BREAKER_DISABLED:
                try:
                    if hasattr(breaker, "try_reenable_disabled"): breaker.try_reenable_disabled(engine_id)
                    else:
                        breaker.allow(engine_id)
                except Exception as _exc:  # 翻转失败不阻塞路由，但留痕（防再吞成静默）
                    import logging
                    logging.getLogger("unified_search").debug(f"breaker.allow({engine_id!r}) 探测翻转失败，按 disabled 处理: {_exc!r}")
            result = True
        else:
            result = int(st.get("cooldown_remain") or 0) > 0
    if session is not None:
        session.combo_breakers[engine_id] = result
    return result
def _filter_breaker_blocked(engine_list: list[str]) -> list[str]:
    if not engine_list: return engine_list
    return [e for e in engine_list if not _breaker_blocked(e)]
def engine_is_dead(engine_id: str) -> bool:
    """死源判定：自适应分 <_VERTICAL_FLOOR（已被证明失败）。"""
    learner = _get_learner()
    if learner is None: return False
    try:
        return learner.get_score(engine_id) < _VERTICAL_FLOOR
    except Exception:
        return False
def build_refill_pool(engines_combo: list[str], mode: str, depth: str, context: str) -> list[str]:
    """槽位回填池快照：策略（预算截断 + must_keep 腾位）之前的"""
    pool = list(engines_combo)
    try:
        from engine_policy import _tier_lookup, is_research_context
        if not is_research_context(mode=mode, depth=depth, context=context): _tier_of = _tier_lookup(); pool = [e for e in pool if _tier_of(e) != "research_only"]
    except ImportError:
        pass
    return pool
def _hard_down_blocked(engine_id: str) -> bool:
    try:
        from router_select import current_session, quota_state
        session = current_session()
        manager = get_quota_manager()
        if session is not None and (session.quota_manager is None or session.quota_manager is manager):
            if not session.quota_loaded:
                quota_state(manager)
            return engine_id in session.hard_down
        return bool(manager.is_hard_down(engine_id))
    except Exception:
        return False
def _dep_ready(engine_id: str, specs: dict | None = None) -> bool:
    spec = (specs or {}).get(engine_id)
    if not isinstance(spec, dict): return True
    requires = spec.get("requires")
    if not requires: return True
    try:
        from router_select import _dep_status, current_session
        if current_session() is not None:
            return _dep_status(spec, engine_id)[0]
        from engine_requires import requires_status
        return bool(requires_status(spec).get("dep_ready", True))
    except Exception:
        return True
def _is_quarantined(engine_id: str) -> bool:
    try:
        from router_select import current_session
        session = current_session()
    except Exception:
        session = None
    if session is not None:
        if session.quarantined is None:
            try:
                from source_lifecycle import quarantined_engines
                session.quarantined = set(quarantined_engines())
            except Exception:
                pass
        if session.quarantined is not None:
            return engine_id in session.quarantined
    from source_lifecycle import is_quarantined
    return is_quarantined(engine_id)
def is_engine_routable(engine_id: str, *, enabled: set[str] | None = None, check_breaker: bool = True, check_hard_down: bool = True, check_dead: bool = False, check_deps: bool = True, lang: str = "", specs: dict | None = None) -> bool:
    """单一引擎路由准入谓词：统一收口 enabled / 依赖 / 熔断 / 配额硬耗尽 / 死源 / 语言可达 / 源隔离。"""
    if enabled is not None and engine_id not in enabled: return False
    if check_deps and not _dep_ready(engine_id, specs): return False
    if lang and not lang_allows(engine_id, lang, (specs or {}).get(engine_id)): return False
    if check_dead and engine_is_dead(engine_id): return False
    if check_breaker and _breaker_blocked(engine_id): return False
    if check_hard_down and _hard_down_blocked(engine_id): return False
    return not _is_quarantined(engine_id)
def backfill_after_breaker(combo: list[str], enabled: set[str], features: dict | None = None, query: str = "", skip_aux: bool = False, refill_pool: list[str] | None = None) -> list[str]:
    """breaker_filter + 熔断槽位回填（combo 定稿的最后一道）。"""
    target_len = len(combo); combo = breaker_filter(combo, enabled, features=features, query=query, skip_aux=skip_aux)
    if refill_pool and len(combo) < target_len:
        for cand in refill_pool:
            if len(combo) >= target_len: break
            if cand in combo or not is_engine_routable(cand, enabled=enabled, check_hard_down=not skip_aux): continue
            if _filter_lang_bound_family([cand], features, _route_specs(), query) != [cand]: continue
            combo.append(cand)
    return combo
TFIDF_STRONG_SCORE = 0.15
def tfidf_lead_combo(tfidf_best: str | None, tfidf_best_score: float, enabled: set[str], *, mode: str = "auto", depth: str = "fast", context: str = "search", lang: str = "", intents: tuple[str, ...] | list[str] | None = None, score_fn: Callable[[str, str, str, str], tuple[float, int]] | None = None) -> list[str]:
    """TF-IDF 分支的初始 combo：强证据推荐领队 + 通用源对冲。"""
    strong = bool(tfidf_best and tfidf_best_score > TFIDF_STRONG_SCORE); generals = _ranked_general(enabled, mode=mode, depth=depth, context=context, lang=lang, intents=intents, score_fn=score_fn)
    lead: list[str] = []
    if strong:
        lead = [tfidf_best]
        for e in generals:
            if len(lead) >= 3: break
            if e not in lead: lead.append(e)
    else:
        lead = list(generals[:1])
        if tfidf_best and tfidf_best not in lead and tfidf_best in enabled: lead.append(tfidf_best)
        lead.extend(e for e in generals[1:] if e not in lead)
    out: list[str] = []
    for e in lead:
        if candidate_allowed(e, enabled, mode) and e not in out: out.append(e)
    return out
def select_tfidf_best(query: str, features: dict | None, specs: dict | None, semantic_route, min_score: float = 0.12, enabled: set[str] | None = None, vetoed: set[str] | None = None) -> tuple[str | None, float, list]:
    """TF-IDF 语义路由选源：返回 (最佳引擎, 分数, 候选表)。"""
    social_engines = {"twitter", "reddit", "xiaohongshu", "bilibili", "weibo", "zhihu", "hackernews", "v2ex"}
    tfidf_best: str | None = None
    tfidf_best_score = 0.0
    near_miss: tuple[str, float] | None = None
    tfidf_scores: list = semantic_route(query, top_k=3)
    for cand, score, _ in tfidf_scores:
        social_ok = True
        if cand in social_engines: ql = query.lower(); social_signals = ("微博", "小红书", "推特", "twitter", "reddit", "舆情", "讨论", "网友", "评论", "b站", "bilibili", "抖音"); social_ok = any(s in ql for s in social_signals)
        if score < min_score: break
        if not social_ok: continue
        _ql = (features or {}).get("primary_lang") or ""
        if not is_engine_routable(cand, check_breaker=True, check_dead=True, lang=_ql, specs=specs): continue
        if enabled is not None and cand not in enabled:
            if near_miss is None: near_miss = (cand, score)
            continue
        if vetoed and cand in vetoed: continue
        tfidf_best = cand; tfidf_best_score = score; break
    if tfidf_best is None and near_miss is not None: tfidf_best, tfidf_best_score = near_miss
    return tfidf_best, tfidf_best_score, tfidf_scores
def _maybe_add_geo_engine(engine_list: list[str], features: dict | None, enabled: set[str]) -> list[str]:
    if not features or not features.get("has_geo"): return engine_list
    if "local_openstreetmap" not in enabled: return engine_list
    if "local_openstreetmap" in engine_list: return engine_list
    return engine_list + ["local_openstreetmap"]
_INTENT_PARALLELISM: dict[str, tuple[int, bool]] = {"definition": (1, False), "fact": (1, False), "news": (2, True), "compare": (3, True), "social": (3, True)}
# 窄源：只覆盖单一垂直面，definition/fact 意图下若排首位需保留第二个通用源
# （github 只搜仓库/issue，中文项目问句「X 是什么项目」不能只剩它一个）。
_NARROW_ENGINES = frozenset({"mdn", "models_dev", "huggingface", "devto", "wikipedia", "baidu_baike", "openalex", "europepmc", "github"})
def _apply_intent_parallelism(engine_list: list[str], features: dict | None, domain: dict | None, mode: str, default_parallel: bool) -> tuple[list[str], bool]:
    if not engine_list: return engine_list, default_parallel
    intents = (features or {}).get("intents") or []; is_research = bool((features or {}).get("has_depth_word"))
    target_n: int | None = None
    want_parallel = default_parallel
    if is_research or "compare" in intents: target_n, want_parallel = 3, True
    elif "social" in intents: target_n, want_parallel = 3, True
    elif "news" in intents: target_n, want_parallel = 2, True
    elif "definition" in intents or "fact" in intents:
        target_n, want_parallel = 1, False
        if engine_list and engine_list[0] in _NARROW_ENGINES and len(engine_list) > 1: target_n, want_parallel = 2, True
    if target_n is None: return engine_list, default_parallel
    trimmed = engine_list[:target_n]
    if mode == "fast": want_parallel = False
    if len(trimmed) <= 1: want_parallel = False
    return trimmed, want_parallel
def _select_sub_engines(sub_engines: list[str], features: dict | None = None) -> list[str]:
    if not features: return [e for e in ["local_bing", "local_brave", "local_yahoo"] if e in sub_engines]
    primary_lang = features.get("primary_lang", ""); chinese_ratio = features.get("chinese_ratio", 0)
    if primary_lang == "ja": return [e for e in ["local_bing"] if e in sub_engines]
    if primary_lang == "ko": return [e for e in ["local_bing"] if e in sub_engines]
    if chinese_ratio > 0.1: return [e for e in ["local_bing"] if e in sub_engines]
    elif features.get("has_technical"): return [e for e in ["local_github", "local_stackoverflow", "local_bing"] if e in sub_engines]
    elif features.get("has_depth_word"): return [e for e in ["local_arxiv", "local_semantic_scholar", "local_bing"] if e in sub_engines]
    else:
        try:
            from engines import available_engines
            _available = set(available_engines())
        except Exception:
            _available = set()
        return [e for e in ["local_bing", "marginalia", "wiby", "searchmysite"] if e in sub_engines or e in _available]
def _get_engines_combo(domain: dict[str, Any], enabled: set[str], mode: str = "auto", features: dict | None = None, query: str = "") -> list[str]:
    _adaptive_learner = _get_learner(); _dom_name = str(domain.get("name") or ""); _feats = features or {}; _q_lang = str(_feats.get("lang_override") or _feats.get("effective_lang") or _feats.get("primary_lang") or "")
    _score_memo: dict[str, float] = {}
    def _score_of(e: str) -> float:
        cached_s = _score_memo.get(e)
        if cached_s is not None: return cached_s
        try:
            s = float(_adaptive_learner.get_score(e, _dom_name, _q_lang))
        except TypeError:
            s = float(_adaptive_learner.get_score(e))
        _score_memo[e] = s; return s
    def _ucb_of(e: str) -> float:
        s = _score_of(e)
        if s < _VERTICAL_FLOOR or s >= 0.3: return s
        try:
            _, n = _adaptive_learner.get_score_with_samples(e, _dom_name, _q_lang)
            if isinstance(n, int):
                from adaptive import AdaptiveLearner
                return AdaptiveLearner.heb_ucb_score(s, n, floor=_VERTICAL_FLOOR)
        except Exception:
            pass
        return s
    combo = domain.get("engines_combo", []); primary = domain.get("primary", "anysearch"); fallback = domain.get("fallback")
    if combo: filtered = [e for e in combo if e in enabled]
    else:
        engines = [primary]
        if fallback and fallback != primary: engines.append(fallback)
        filtered = [e for e in engines if e in enabled]
    if fallback and fallback != primary and fallback in enabled and fallback not in filtered: filtered.append(fallback)
    if "local_search" in filtered: filtered = _expand_local_search(filtered, features)
    if filtered:
        # 选源准入统一走 router_select：enabled → 配额 → 熔断一次收口，
        # 同一路由会话内 SourceView 只建一次，收尾排序直接复用。
        from router_select import filter_candidates
        filtered = filter_candidates(
            filtered, enabled=enabled, mode=mode, lang=_q_lang, domain=_dom_name,
            quota_manager=get_quota_manager(),
        )
    if mode in ("fast", "budget"): free_locals = [e for e in filtered if e.startswith("local_")]; others = [e for e in filtered if not e.startswith("local_")]; filtered = free_locals + others
    _VERTICAL_PROTECT = frozenset({"film_search", "sports_search", "geo_places", "org_entity", "media_search", "modal_card", "video", "zhihu_content", "soil_agri", "world_news"})
    primary = domain.get("primary"); domain_name = domain.get("name")
    protect: set[str] = set()
    if primary and (_adaptive_learner is None or _score_of(primary) >= _VERTICAL_FLOOR): protect.add(primary)
    if domain_name == "modal_card": protect.update(filtered); protect.update(domain.get("engines_combo") or [])
    if mode == "fast":
        from config import get_cost_factor
        filtered = [e for e in filtered if e in protect or get_cost_factor(e) >= 0.85]
    if _adaptive_learner is not None and len(filtered) > 1:
        original = filtered[:]
        if domain_name in _VERTICAL_PROTECT: protect = {e for e in original if _score_of(e) >= _VERTICAL_FLOOR} | protect
        filtered = [e for e in filtered if e in protect or (e == primary and _score_of(e) >= _VERTICAL_FLOOR) or _ucb_of(e) >= 0.3]
        if not filtered: filtered = original
    if _adaptive_learner is not None and len(filtered) > 1:
        primary = domain.get("primary")
        try:
            from engine_families import family_of
            _specs = get_engines()
            if not isinstance(_specs, dict): _specs = {}
        except ImportError:
            family_of = None; _specs = {}
        def _fam(e: str) -> str:
            try:
                return family_of(e, _specs.get(e)) if family_of else "?"
            except Exception:
                return "?"
        if primary and primary in filtered: primary_eng, rest = primary, [e for e in filtered if e != primary]
        else:
            primary_eng, rest = None, list(filtered)
        if len(rest) > 1 and family_of is not None:
            grouped: list[str] = []
            seen_fam: set[str] = set()
            for e in rest:
                f = _fam(e)
                if f not in seen_fam:
                    seen_fam.add(f); members = [x for x in rest if _fam(x) == f]
                    if len(members) > 1:
                        scored = [(x, _score_of(x)) for x in members]; top_score = max(s for _, s in scored); laggards = [x for x, s in scored if top_score - s >= 0.15]
                        if laggards and len(laggards) < len(scored): fast = [x for x, s in scored if top_score - s < 0.15]
                        else:
                            fast, laggards = list(members), []
                        if len(fast) > 1 and _specs: fast = sorted(fast, key=lambda x: (0 if (_specs.get(x) or {}).get("recommended") else 1, int((_specs.get(x) or {}).get("latency_ms") or 2000)))
                        grouped.extend(fast + laggards)
                    else:
                        grouped.extend(members)
            rest = grouped
        filtered = ([primary_eng] if primary_eng else []) + rest
    try:
        from health_check import is_available as _hc_available
        healthy = [e for e in filtered if not e.startswith("local_") or _hc_available(e)]
        if healthy: filtered = healthy
    except Exception:
        pass
    try:
        from engine_families import dedupe_by_family, complement_refill
        specs = get_engines()
        if isinstance(specs, dict):
            deduped = dedupe_by_family(filtered, max_per_family=2, spec_lookup=specs, limit_families=frozenset({"web_general"})); removed = len(filtered) - len(deduped)
            if removed > 0: filtered = complement_refill(deduped, enabled=enabled, spec_lookup=specs, domain_primary=domain.get("primary"), max_slots=min(2, removed))
            else:
                filtered = deduped
    except ImportError:
        pass
    if query:
        try:
            from route_policy import pattern_seed_engines
            for _seed in reversed(pattern_seed_engines(query, _dom_name, enabled, get_engines(), mode=mode)):
                if _seed in filtered:
                    continue
                _pos = 1 if filtered else 0
                filtered.insert(min(_pos, len(filtered)), _seed)
        except Exception:
            pass
    return filtered
def intent_squeeze(combo: list[str], features: dict | None, domain: dict | None, mode: str, parallel: bool, must_keep: list[str]) -> tuple[list[str], bool]:
    """definition/fact 意图下收紧 combo（幂等二次施加）。"""
    intents = (features or {}).get("intents") or []
    if "definition" not in intents and "fact" not in intents: return combo, parallel
    keep = set(must_keep); rest = [e for e in combo if e not in keep]
    if len(rest) != len(combo): rest, parallel = _apply_intent_parallelism(rest, features, domain, mode, parallel); return rest + [e for e in combo if e in keep and e not in rest], parallel
    return _apply_intent_parallelism(combo, features, domain, mode, parallel)
def geo_lang_must_keep(features: dict | None, enabled: set[str], combo: list[str], query: str) -> list[str]:
    """must_keep 的公共部分：geo 主源 + 语言保护（三条分支都要）。"""
    out: list[str] = []
    if (features or {}).get("has_geo") and "local_openstreetmap" in enabled: out.append("local_openstreetmap")
    out.extend(_lang_must_keep(features, enabled, combo, query)); return out
def lang_aux_engines(features: dict | None, enabled: set[str], query: str) -> list[str]:
    """语言查询的补充引擎：预算定稿后**追加**到 combo 末尾，不进 must_keep。"""
    if not features or not enabled: return []
    from route_lang import _LANG_AUX_ENGINES, _family_lang
    lang = _family_lang(features, query)
    if not lang: return []
    return [e for e in _LANG_AUX_ENGINES.get(lang, []) if e in enabled]
def apply_lang_aux(combo: list[str], features: dict | None, enabled: set[str], query: str, skip: bool = False) -> list[str]:
    """把语言补充源追加到 combo 末尾（幂等）。"""
    if skip: return combo
    for e in lang_aux_engines(features, enabled, query):
        if e not in combo and e in enabled: combo.append(e)
    return combo
def breaker_filter(combo: list[str], enabled: set[str], empty: tuple[str, ...] = ("anysearch", "local_bing"), features: dict | None = None, query: str = "", skip_aux: bool = False) -> list[str]:
    """熔断统一处理 + 空回退 + 语言补充源追加（combo 定稿的最后一道）。"""
    combo = apply_lang_aux(combo, features, enabled, query, skip=skip_aux); combo = [e for e in combo if is_engine_routable(e, check_hard_down=not skip_aux)]
    if not combo: combo = ([e for e in empty if is_engine_routable(e, enabled=enabled, check_breaker=False)] or [e for e in empty if e in enabled] or ["anysearch"])
    return combo
_GENERAL_ENGINES = frozenset({"anysearch", "byted", "bocha", "octen", "local_search", "zhihu", "wechat_sogou", "uapi", "tavily", "brave", "bocha_ai", "google_scholar", "arxiv", "wikipedia"})
def inject_strong_semantic(combo: list[str], *, tfidf_best: str | None, score: float, is_catch_all: bool, enabled: set[str]) -> tuple[list[str], bool]:
    """TF-IDF 强匹配时把推荐引擎前置（v2.7.10）。返回 (combo, 是否注入)。"""
    if not (tfidf_best and score >= 0.6 and not is_catch_all and tfidf_best not in _GENERAL_ENGINES and tfidf_best in enabled): return combo, False
    # 推荐源已在组合里但不在首位（域声明的顺序把它排在后面）时同样前置；此前直接跳过，
    # 决策原因写着「TF-IDF→X」而首引擎是别的源。
    if tfidf_best in combo and combo[0] == tfidf_best: return combo, False
    return [tfidf_best] + [e for e in combo if e != tfidf_best], True
