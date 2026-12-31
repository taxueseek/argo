#!/usr/bin/env python3
"""search.py — Unified Search v2 CLI 主入口 & 执行调度"""
from __future__ import annotations
import time
_MODULE_T0 = time.perf_counter()
from engine_env import env_flag  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
from typing import Any, Callable, Optional, TYPE_CHECKING  # noqa: E402
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
if TYPE_CHECKING:  # pragma: no cover - 仅类型检查期
    from cache import SearchCache  # noqa: F401
def __getattr__(name: str):
    """按需转发 cache.SearchCache（模块级惰性属性，仅服务 `search.SearchCache`）。"""
    if name == "SearchCache":
        from cache import SearchCache
        globals()["SearchCache"] = SearchCache; return SearchCache
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
from config import get_cost_factor, get_execution_config, get_engines  # noqa: E402
from search_rank import (  # noqa: E402
    _RERANK_DEGRADED_STATUSES,
    _ENGINE_FUSION_WEIGHTS,
    _REL_FACTOR_TTL,
    _RERANK_BREAKER_KEY,
    _RERANK_POOL_FACTOR,
    _RERANK_POOL_MIN,
    _align_facts_safe,
    _apply_consensus_and_sort,
    _attach_selection_signals,
    _canonical_url,
    _content_sig,
    _content_similarity,
    _domain_matches,
    _domain_score_floors,
    _engine_weight,
    _lang_prefer_rerank,
    _note_rerank_failure,
    _rerank_breaker,
    _rerank_pool_limit,
    _rrf_weighted_default,
    _score_completeness,
    _score_relevance,
    _single_reliability,
    _weight_cache,
    deduplicate_by_url,
    filter_results_by_domains,
    invalidate_engine_weight_cache,
    local_five_dim_rerank,
    minhash_dedupe,
    rerank_results,
    rrf_merge,
)
from search_entry import _SearchHooks, dispatch, prepare  # noqa: E402
from search_pipeline import (  # noqa: E402
    _SearchRequest,
    _SearchRun,
    finalize,
    postprocess,
)
from search_output import (  # noqa: E402
    _ShapeContext,
    shape_response,
    _collect_errors,
    FUNNEL_STAGES,
    _AGENT_RESULT_FIELDS,
    _slow_query_ttl,
    _strip_for_agent,
    build_funnel,
    build_sources,
    describe_funnel,
    format_text_output,
    format_timing,
    funnel_collapse,
)
from anchors import (  # noqa: E402
    anchor_object_url as _anchor_object_url,
    detect_anchor as _detect_anchor,
    eval_calc_expression as _eval_calc_expression,
)
_IMPORTS_DONE = time.perf_counter()
def engine_search(*args, **kwargs):
    """惰性包装 engines.search（见上方说明）。"""
    from engines import search as _engine_search
    return _engine_search(*args, **kwargs)
def available_engines(*args, **kwargs):
    """惰性包装 engines.available_engines（见上方说明）。"""
    from engines import available_engines as _available_engines
    return _available_engines(*args, **kwargs)
from time_utils import (  # noqa: E402
    published_ts as _published_ts,
    normalize_time_window as _normalize_time_window,
    apply_time_window as _apply_time_window,
    sort_results_by_time as _sort_results,
    is_time_capable as _is_time_capable,
)
from query_signals import (  # noqa: E402
    apply_query_rewrite as _apply_query_rewrite,
    results_sufficient as _results_sufficient,
    cumulative_sufficient as _cumulative_sufficient,
    query_coverage_ok as _query_coverage_ok,
)
def _missing_env_for(eng: str) -> list[str]:
    try:
        from engine_env import missing_env_for as _missing
        spec = None
        try:
            from engines import get_engine_spec
            spec = get_engine_spec(eng)
        except Exception:
            spec = None
        return _missing(eng, spec)
    except Exception:
        return []
from engine_dispatch import (  # noqa: E402
    classify_engine_outcome as _classify_engine_outcome,
    run_dispatch,
)
from local_seek import (  # noqa: E402
    _run_local_seek,
    _LOCAL_SEEK_TIMEOUT_S,
    local_seek_accounting,
    local_seek_scope,
)
def _local_seek_grace_s() -> float:
    try:
        raw = os.environ.get("ARGO_LOCAL_SEEK_GRACE_S")
        if raw is not None and raw.strip() != "": return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    return 0.25
def _get_local_seek_executor():
    from local_seek import get_local_seek_executor
    return get_local_seek_executor()
def _note_remote_quota_exhausted(engine: str, detail: str) -> None:
    try:
        from quota import get_quota_manager
        get_quota_manager().mark_remote_exhausted(engine, reason=detail, category="quota_exhausted")
    except Exception:  # 侧信道：标记失败不得影响搜索主流程（规则见 except_sets）
        pass
from search_types import Stage  # noqa: E402
import engine_states  # noqa: E402
from url_canon import canonical_url as _canonical_url_impl  # noqa: E402
_FAST_TOTAL_BUDGET_S = 6.0
_AUTO_TOTAL_BUDGET_S = 10.0
_DEEP_TOTAL_BUDGET_S = 15.0
_PRIMARY_GRACE_S = 0.8
_STRAGGLER_GRACE_S = 1.5
def _straggler_grace() -> float:
    try:
        raw = os.environ.get("ARGO_STRAGGLER_GRACE_S")
        if raw is not None and raw.strip() != "": return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    return _STRAGGLER_GRACE_S
def _serial_stagger() -> float:
    try:
        raw = os.environ.get("ARGO_SERIAL_STAGGER_S")
        if raw is not None and raw.strip() != "": return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    return _PRIMARY_GRACE_S
def _deep_budget_s() -> float | None:
    try:
        raw = float(get_execution_config().get("deep_budget_s", _DEEP_TOTAL_BUDGET_S)); return raw if raw > 0 else None
    except (TypeError, ValueError):
        return _DEEP_TOTAL_BUDGET_S
_PER_ENGINE_BUDGET_S = 10.0
from stage_timing import (  # noqa: E402
    StageTiming,
    tick as _tick,
    tock as _tock,
)
def execute_search(query: str, decision: dict[str, Any], max_results: int, timeout: int, depth: str, cache: SearchCache, skip_cache: bool, mode: str = "auto", since: str | None = None, until: str | None = None, sort: str = "relevance", on_progress: Optional[Callable[[Stage, dict[str, Any]], None]] = None, engine_domain: str | None = None, engine_sub_domain: str | None = None, engine_params: dict[str, Any] | None = None, timing: StageTiming | None = None, as_of: str | None = None, offline_replay: bool = False) -> dict[str, Any]:
    hooks = _SearchHooks(
        engine_search=engine_search, available_engines=available_engines,
        get_cost_factor=get_cost_factor,
        get_engines=get_engines, get_execution_config=get_execution_config,
        missing_env_for=_missing_env_for,
        classify_outcome=_classify_engine_outcome,
        note_quota_exhausted=_note_remote_quota_exhausted,
        per_engine_budget_s=_PER_ENGINE_BUDGET_S,
        fast_budget_s=_FAST_TOTAL_BUDGET_S,
        auto_budget_s=_AUTO_TOTAL_BUDGET_S,
        deep_budget_s=_deep_budget_s(),
        primary_grace_s=_PRIMARY_GRACE_S,
        straggler_grace_s=_straggler_grace(),
        serial_stagger_s=_serial_stagger(),
    )
    prepared = prepare(query, decision, max_results, timeout, depth, cache, skip_cache, mode=mode, since=since, until=until, sort=sort, on_progress=on_progress, timing=timing, engine_domain=engine_domain, engine_sub_domain=engine_sub_domain, engine_params=engine_params, as_of=as_of, offline_replay=offline_replay, hooks=hooks)
    if prepared.cached is not None: return prepared.cached
    run = dispatch(prepared.req, prepared.run, hooks); run = postprocess(prepared.req, run, hooks); return finalize(prepared.req, run, hooks)
from local_seek import resolve_include_local as _resolve_include_local

def _identifier_fastpath(original_query, *, engine, local_first, video_only, grok, force_search, input_kind, n, mode, depth, tier, kind, cache, timing, envelope):
    """纯强标识符查询的 Resolve 快路径（方案甲）：整串即 DOI/arXiv/PMID 等时，
    直接回权威记录，不进关键词管线。何时不拦截：显式 --engine、local-first、视频、
    grok、force-search、known-url（URL 交接在先）、plan-only（调用方已在此前处理）。
    本地文件语义下纯数字 PMID 会与文件名撞形态——触发条件已要求 5 位以上且经
    detect_identifier 白名单核验，普通关键词（含空格）永不命中。
    失败策略：解析失败（查无/网络）也不回退关键词噪声，诚实返回 not_found 结果
    并把失败写进 errors——「查无」与「搜偏了」必须可区分。
    """
    if local_first or video_only or grok or force_search: return None
    if engine and str(engine).strip() not in ("", "auto"): return None
    if kind == "known-url": return None
    if input_kind and str(input_kind) not in ("auto", "keyword"): return None
    try:
        from identifier import detect_identifier, resolve_identifier, stable_record_id
    except ImportError:
        return None
    det = detect_identifier(original_query)
    if det is None: return None
    import logging as _logging
    _logging.getLogger("unified_search").debug(f"identifier fastpath: {det['type']}:{det['canonical']}")
    started = time.monotonic()
    try:
        record = resolve_identifier(det["type"], det["value"])
        err_text = ""
    except Exception as e:  # CiteError（查无）与网络错误同路：诚实交付，不回退噪声
        record = None; err_text = str(e)
    elapsed_ms = round((time.monotonic() - started) * 1000)
    entity_type = (record or {}).get("entity_type") or ("trial" if det["type"] == "nct" else "publication")
    if record is None:
        row: dict[str, Any] = {"title": f"{det['type']}:{det['canonical']}（权威库未查到）", "url": "", "snippet": "", "source": "identifier_resolve", "score": 0.0, "entity_type": entity_type, "identifier": det}
        results: list[dict[str, Any]] = []
        errors = [f"identifier_resolve: {err_text}"]
        outcome_status = "error"
    else:
        title = str(record.get("title") or "")
        authors = record.get("authors") or []
        def _author_name(a: Any) -> str:
            if isinstance(a, dict): return " ".join(p for p in (a.get("given") or "", a.get("family") or "") if p).strip()
            return str(a or "")
        row = {
            "title": title,
            "url": str(record.get("url") or ""),
            "snippet": str(record.get("abstract") or "")[:600],
            "source": str(record.get("source") or "identifier_resolve"),
            "score": 1.0,
            "entity_type": entity_type,
            "identifier": det,
            "record_id": stable_record_id(record),
            "authors": authors,
            "author": ", ".join(_author_name(a) for a in authors[:5]),
            "published_at": str(record.get("year") or ""),
            "journal": str(record.get("journal") or ""),
            "doi": str(record.get("doi") or ""),
            "pmid": str(record.get("pmid") or ""),
            "pmcid": str(record.get("pmcid") or ""),
            "arxiv_id": str(record.get("arxiv_id") or ""),
            "openalex_id": str(record.get("openalex_id") or ""),
            "nct_id": str(record.get("nct_id") or ""),
            "preprint_server": record.get("preprint_server"),
            "type": str(record.get("type") or ""),
        }
        results = [row]; errors = []; outcome_status = "completed"
    out: dict[str, Any] = {
        "query": original_query, "engine": "identifier_resolve", "engines": [],
        "engines_combo": [], "engines_used": [str(record.get("source"))] if record else ["identifier_resolve"],
        "cached": False, "domain": "academic" if entity_type == "publication" else "clinical_trials",
        "elapsed_ms": elapsed_ms, "results": results, "count": len(results),
        "errors": errors, "engine_outcomes": [], "wasted_engine_ms": 0,
        "early_stopped": False, "mode": mode, "depth": depth, "status": outcome_status,
        "input_kind": kind, "execution_tier": tier, "requires_confirmation": False,
        "schema_version": "1.0", "candidates": [], "coverage": [],
        "funnel": {"routed": 1, "called": 1, "returned": len(results), "deduped": len(results), "filtered": len(results), "kept": len(results)},
        "identifier_resolve": {"type": det["type"], "canonical": det["canonical"], "entity_type": entity_type, "status": "resolved" if record else "not_found"},
        "route_trace": {"stage": "identifier_fastpath", "primary_domain": "academic" if entity_type == "publication" else "clinical_trials", "candidate_domains": [], "identifier_type": det["type"]},
        "outcome": "ok" if record else "error", "truncated": False,
        "limitations": [] if record else ["纯标识符权威解析未命中（查无或网络失败）：" + err_text + "；未回退关键词搜索以免噪声冒充结果，如需全文模糊搜用 --force-search"],
        "fetch_required": False,
        "evidence_loop": {"high_consequence_domain": None, "suggested": [], "verified_count": 0, "pending_count": 0},
        "login_hint": {"needs_login": False, "reason": ""},
    }
    try:
        from search_output import build_next_actions as _bna
        _na = _bna(out)
        if _na: out["next_actions"] = _na
    except (ImportError, TypeError, ValueError, KeyError, AttributeError) as _be:
        import logging as _lg3
        _lg3.getLogger("unified_search").debug(f"identifier fastpath next_actions 跳过: {type(_be).__name__}")
    if envelope:
        try:
            from candidate_envelope import attach_envelope as _attach
            _attach(out, query=original_query, input_kind=kind, route_reason="identifier_resolve", extra_limitations=out["limitations"])
        except (ImportError, TypeError, ValueError, KeyError, AttributeError, OSError) as _ee:
            import logging as _lg4
            _lg4.getLogger("unified_search").debug(f"identifier fastpath envelope 跳过: {type(_ee).__name__}")
    return out


def _anchor_fastpath(original_query, *, engine, local_first, video_only, grok, force_search, input_kind, n, mode, depth, tier, kind, timing, envelope, intent=None):
    """跨域锚点快路径（方案乙）：带前缀强形态（CVE/专利号/ISBN/LEI）直达一手源
    对象行；算式本地安全求值；坐标回 OSM 对象；纯数字码多候选并列消歧。
    门控与 _identifier_fastpath 同口径（显式引擎/local-first/视频/grok/强制搜/
    known-url 不拦截）。学术强标识已由 _identifier_fastpath 在先拦截，本函数只
    消费 _detect_anchor 判定的跨域锚（其学术族交 identifier，防双真源）。

    诚实策略：direct 锚一手源查无时返回 not_found 零结果（仍把对象 URL 置顶为
    待人工核验线索，outcome 空结果语义由 count=0 与 anchor 头表达），绝不回退
    关键词噪声冒充本体。disambiguate 锚不拦截计算与强形态：学术 fastpath 已
    在先处理纯数字时本函数不重复判读（普通查询纯数字交回管线，由路由决定）。
    """
    if local_first or video_only or grok or force_search: return None
    if engine and str(engine).strip() not in ("", "auto"): return None
    if kind == "known-url": return None
    if input_kind and str(input_kind) not in ("auto", "keyword"): return None
    try:
        anchor = _detect_anchor(original_query, intent=intent)
    except (ImportError, ValueError, TypeError, AttributeError) as _ae:
        import logging as _alg
        _alg.getLogger("unified_search").debug(f"anchor fastpath 跳过: {type(_ae).__name__}")
        return None
    if anchor is None: return None
    mode_kind = str(anchor.get("resolve_mode") or "")
    if mode_kind == "disambiguate":
        # 纯数字多义消歧（禁单义拦截的落地）：候选含 ashare 时先探行情一手源，
        # 命中即并列回显（行情行 + 其余候选待消歧注记），未命中回 None 交原管线。
        # 不据此直达 PMID——Europe PMC 对任意长数字串恒回论文（实测 600519/070000
        # 均命中无关论文），纯数字的学术判读只认显式 academic 意图（见 detect_anchor）。
        _cands = anchor.get("candidates") or []
        if any(str(c.get("kind") or "") == "ashare" for c in _cands if isinstance(c, dict)):
            _digits = str(anchor.get("canonical") or "")
            try:
                _raw = engine_search(_digits, "sina_quote", n=2, timeout=8, depth="fast", mode=mode)
            except Exception:
                _raw = []
            _hits = [r for r in (_raw or []) if isinstance(r, dict) and "error" not in r]
            if _hits:
                _row = dict(_hits[0]); _row.setdefault("anchor", anchor)
                _row.setdefault("entity_type", "quote")
                _others = [str(c.get("kind") or "") for c in _cands if isinstance(c, dict) and str(c.get("kind") or "") != "ashare"]
                _note = f"纯数字 {_digits} 多义候选已并列：行情源命中（ashare）；" + (f"其余候选 {('/'.join(_others))} 未探（任意长数字串在学术库恒回无关论文，不据此直达）；如需按 PMID 查用 --intent academic" if _others else "如需按 PMID 查用 --intent academic")
                return {
                    "query": original_query, "engine": "anchor_resolve", "engines": [],
                    "engines_combo": [], "engines_used": ["sina_quote"],
                    "cached": False, "domain": "stock_query",
                    "elapsed_ms": 0, "results": [_row], "count": 1,
                    "errors": [], "engine_outcomes": [], "wasted_engine_ms": 0,
                    "early_stopped": False, "mode": mode, "depth": depth,
                    "status": "completed", "input_kind": kind, "execution_tier": tier,
                    "requires_confirmation": False, "schema_version": "1.0",
                    "candidates": [], "coverage": [],
                    "funnel": {"routed": 1, "called": 1, "returned": 1, "deduped": 1, "filtered": 1, "kept": 1},
                    "anchor_resolve": {"kind": "numeric_code", "canonical": _digits, "resolve_mode": "disambiguate",
                                       "status": "resolved", "engine_hint": "sina_quote", "object_url": str(_row.get("url") or ""),
                                       "candidates": _cands},
                    "route_trace": {"stage": "anchor_fastpath", "primary_domain": "stock_query", "candidate_domains": [], "anchor_kind": "numeric_code", "resolve_mode": "disambiguate"},
                    "outcome": "ok", "truncated": False, "limitations": [_note],
                    "fetch_required": False,
                    "evidence_loop": {"high_consequence_domain": None, "suggested": [], "verified_count": 0, "pending_count": 0},
                    "login_hint": {"needs_login": False, "reason": ""},
                }
        return None  # 其余多义（裸代码/无 ashare 候选）：不拦截，交原管线
    import logging as _logging
    _logging.getLogger("unified_search").debug(f"anchor fastpath: {anchor.get('kind')}:{anchor.get('canonical')}")
    started = time.monotonic()
    kind_name = str(anchor.get("kind") or "")
    canon = str(anchor.get("canonical") or "")
    hint = str(anchor.get("engine_hint") or "")
    obj_url = _anchor_object_url(anchor)
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    outcome_status = "ok"
    domain_name = {"cve": "security_search", "ghsa": "security_search",
                   "patent": "patent_search", "isbn": "book_search",
                   "lei": "company_search", "coordinate": "geo_places",
                   "nct": "clinical_trials", "doi": "academic",
                   "calc": "calc"}.get(kind_name, "anchor")
    if mode_kind == "compute":
        try:
            value = _eval_calc_expression(str(anchor.get("value") or ""))
            pretty = f"{value:.10g}"
            rows = [{"title": f"{anchor.get('value')} = {pretty}",
                     "url": obj_url,
                     "snippet": f"本地安全求值（AST 白名单）：{anchor.get('value')} = {pretty}（与 WolframAlpha 同口径的精确计算；如需符号化请显式 --engine wolframalpha）",
                     "source": "anchor_calc", "score": 1.0,
                     "entity_type": "calculation", "anchor": anchor,
                     "answer": pretty}]
            domain_name = "calc"
        except (ValueError, ZeroDivisionError, OverflowError) as _ce:
            errors = [f"anchor_calc: {_ce}"]
            rows = []
            outcome_status = "error"
    elif mode_kind == "object":
        rows = [{"title": canon, "url": obj_url,
                 "snippet": f"坐标锚：{canon}（经纬度对象页，逆地理地名请查 OSM 标注）",
                 "source": "anchor_object", "score": 1.0,
                 "entity_type": "coordinate", "anchor": anchor}]
    elif mode_kind == "direct" and kind_name == "doi":
        # 句中单 DOI 锚：走学术字段核验路（整串 DOI 已由 identifier 快路径在先拦截，
        # 本分支只处理「请核查…10.xxxx/… 是否真实」类含句查询）。解析成功回本体行，
        # 查无诚实零结果，绝不以关键词仿题冒充本体（实测仿题恒占首位）。
        try:
            from identifier import resolve_identifier as _resolve_id
            _rec = _resolve_id("doi", canon)
        except Exception as _de:
            _rec = None; errors = [f"doi_resolve: {type(_de).__name__}: {str(_de)[:120]}"]
        if _rec:
            rows = [{"title": str(_rec.get("title") or canon), "url": str(_rec.get("url") or obj_url),
                     "snippet": str((_rec.get("abstract") or _rec.get("snippet") or ""))[:600],
                     "source": str(_rec.get("source") or "identifier_resolve"), "score": 1.0,
                     "entity_type": "publication", "anchor": anchor, "doi": canon}]
            outcome_status = "ok"
        else:
            rows = []; outcome_status = "error"
            if not errors:
                errors = [f"doi_resolve: 未查到 {canon}（权威源无此记录）"]
    elif mode_kind == "direct":
        # 一手源按号直查：只跑 hint 引擎一跳，命中回显本体；查无诚实零结果，
        # 对象 URL 仍回显（标注待人工核验），不以关键词噪声冒充。
        # NCT 锚例外：clinicaltrials 引擎是关键词检索而非按号直查（实测伪造号回近邻
        # 试验），故 NCT 改走 ClinicalTrials.gov 按号 API（identifier._resolve_nct 同源），
        # 查无即诚实 not_found，与整串 NCT 的 identifier 快路径同口径。
        fetched: list[dict[str, Any]] = []
        if kind_name == "nct":
            try:
                from identifier import resolve_identifier as _resolve_nct_id
                _nrec = _resolve_nct_id("nct", canon)
            except Exception as _ne:
                _nrec = None; errors = [f"clinicaltrials: {type(_ne).__name__}: {str(_ne)[:120]}"]
            if _nrec:
                fetched = [{"title": str(_nrec.get("title") or canon), "url": str(_nrec.get("url") or obj_url),
                            "snippet": (f"登记号 {canon} · 状态 {_nrec.get('status') or _nrec.get('overall_status') or ''} · 申办方 {_nrec.get('sponsor') or ''}").strip(" ·"),
                            "source": "clinicaltrials_gov", "score": 1.0, "nct_id": canon}]
                hint = "clinicaltrials"
            else:
                fetched = []
                if not errors:
                    errors = [f"clinicaltrials: 未查到 {canon}（注册库无此试验号）"]
        if hint:
            try:
                # 专利号一手源按号本体查（实测带种类码 B1 查无、去码命中本体）
                lookup_q = canon
                if kind_name == "patent":
                    import re as _re
                    lookup_q = _re.sub(r"[A-Z][0-9]*$", "", canon.upper())
                raw = engine_search(lookup_q, hint, n=3, timeout=8, depth="fast", mode=mode)
                fetched = [r for r in (raw or []) if isinstance(r, dict) and "error" not in r]
                if fetched:
                    # 只留号本体命中行（publication_number/URL 含号本体），防近邻冒充本体
                    needle = lookup_q.upper()
                    exact = [r for r in fetched if needle in str(r.get("publication_number") or r.get("url") or "").upper()]
                    fetched = exact or fetched[:1]
            except Exception as _fe:  # 引擎调用异常不得反噬快路径：记错后走诚实零结果
                errors = [f"{hint}: {type(_fe).__name__}"]
                fetched = []
        if fetched:
            for r in fetched:
                r = dict(r)
                r.setdefault("anchor", anchor)
                r.setdefault("entity_type", {"cve": "vulnerability", "ghsa": "vulnerability",
                                              "patent": "patent", "isbn": "book",
                                              "lei": "company", "nct": "trial"}.get(kind_name, "record"))
                rows.append(r)
            outcome_status = "ok"
        else:
            rows = []
            outcome_status = "error"
            if not errors:
                errors = [f"{hint or 'anchor'}: 未查到 {canon}（权威源无此记录）"]
    else:
        return None
    elapsed_ms = round((time.monotonic() - started) * 1000)
    used = ([hint] if hint and rows else []) or (["anchor_calc"] if kind_name == "calc" else ["anchor_object"])
    out: dict[str, Any] = {
        "query": original_query, "engine": "anchor_resolve", "engines": [],
        "engines_combo": [], "engines_used": used,
        "cached": False, "domain": domain_name,
        "elapsed_ms": elapsed_ms, "results": rows, "count": len(rows),
        "errors": errors, "engine_outcomes": [], "wasted_engine_ms": 0,
        "early_stopped": False, "mode": mode, "depth": depth,
        "status": "completed" if rows else "error",
        "input_kind": kind, "execution_tier": tier, "requires_confirmation": False,
        "schema_version": "1.0", "candidates": [], "coverage": [],
        "funnel": {"routed": 1, "called": 1, "returned": len(rows), "deduped": len(rows), "filtered": len(rows), "kept": len(rows)},
        "anchor_resolve": {"kind": kind_name, "canonical": canon, "resolve_mode": mode_kind,
                           "status": "resolved" if rows else "not_found",
                           "engine_hint": hint, "object_url": obj_url},
        "route_trace": {"stage": "anchor_fastpath", "primary_domain": domain_name, "candidate_domains": [], "anchor_kind": kind_name, "resolve_mode": mode_kind},
        "outcome": "ok" if rows else "empty" if mode_kind != "compute" else "error",
        "truncated": False,
        "limitations": ([] if rows else [
            f"锚点 {kind_name}:{canon} 一手源未查到，未回退关键词搜索以免噪声冒充本体；"
            f"对象页供人工核验：{obj_url}；如需模糊搜用 --force-search"]),
        "fetch_required": False,
        "evidence_loop": {"high_consequence_domain": None, "suggested": [], "verified_count": 0, "pending_count": 0},
        "login_hint": {"needs_login": False, "reason": ""},
    }
    try:
        from search_output import build_next_actions as _bna
        _na = _bna(out)
        if _na: out["next_actions"] = _na
    except (ImportError, TypeError, ValueError, KeyError, AttributeError) as _be:
        import logging as _lg3
        _lg3.getLogger("unified_search").debug(f"anchor fastpath next_actions 跳过: {type(_be).__name__}")
    if envelope:
        try:
            from candidate_envelope import attach_envelope as _attach
            _attach(out, query=original_query, input_kind=kind, route_reason="anchor_resolve", extra_limitations=out["limitations"])
        except (ImportError, TypeError, ValueError, KeyError, AttributeError, OSError) as _ee:
            import logging as _lg4
            _lg4.getLogger("unified_search").debug(f"anchor fastpath envelope 跳过: {type(_ee).__name__}")
    return out


def _search_grok_web(query, n, timeout, since, until, include_domains, exclude_domains):
    """单次计费：不进入多源管线的补搜、重试和恢复链。"""
    from engines import get_registry
    from search_outcome import make_error_outcome, normalize_engine_rows
    start = time.monotonic()
    handler = get_registry().get("grok_web")
    if handler is None:
        rows = make_error_outcome("grok_web", "grok_web not enabled or available", error_kind=engine_states.PLUGIN_UNAVAILABLE)
    else:
        rows = handler(query, n, timeout=timeout, since=since, until=until, grok_explicit=True,
                       include_domains=include_domains, exclude_domains=exclude_domains)
    elapsed = round((time.monotonic() - start) * 1000)
    outcome = _classify_engine_outcome("grok_web", rows, elapsed)
    norm = normalize_engine_rows("grok_web", rows)
    if norm["errors"] and norm["errors"][0].get("error_kind"):
        outcome["error_kind"] = norm["errors"][0]["error_kind"]
    hits = norm["items"][:n]
    errors = [f"grok_web: {e['error']}" for e in norm["errors"]]
    return {"engine": "grok_web", "engines_used": ["grok_web"], "domain": "web", "results": hits,
            "count": len(hits), "errors": errors,
            "engine_outcomes": [outcome], "elapsed_ms": elapsed}

def _annotate_academic_result(result, query, decision):
    """学术管线后处理：实体标注、相关性单义分、来源账、MeSH 前置头（方案乙）。

    - entity_type 按路由决策写入每行（trial 行缺 NCT 时保留空并计数进头）；
    - relevance_score 单义标注（不改融合分 score），按分稳定排序并截 n；
    - sources_queried/succeeded/skipped/errors 按引擎 outcome 汇总（诚实四态）；
    - query_analysis + mesh_hint 写进头：含 CJK 且未核词时 outcome 保持但
      limitations 追加明示（降级措辞，不改 outcome 状态机值）。
    """
    from academic_pipeline import analyze_query, annotate_academic_rows, lookup_mesh_hint
    entity_type = str((decision or {}).get("entity_type") or "publication")
    rows = [r for r in (result.get("results") or []) if isinstance(r, dict)]
    for r in rows:
        r.setdefault("entity_type", entity_type)
    rows = annotate_academic_rows(rows, query)
    # 画像层（方案 A）：补 venue/引用速度/paper_type/难度并合并版本链。
    # 开关 ARGO_ACADEMIC_PROFILE 默认开，=0 回退原行为（零污染）。
    if entity_type == "publication" and __import__("os").environ.get("ARGO_ACADEMIC_PROFILE", "1") not in ("0", "false", "off"):
        try:
            from academic_profile import annotate_profile_rows, merge_version_chains
            annotate_profile_rows(rows)
            rows, _folded = merge_version_chains(rows)
            if _folded:
                result["version_folded"] = _folded
        except (ImportError, TypeError, ValueError, AttributeError) as _pe:
            import logging as _plg
            _plg.getLogger("unified_search.academic").debug(f"画像后处理跳过: {type(_pe).__name__}")
    # 联合排序键（方案甲）：相关性主序不变，画像分作同分破平局，附件双重降权。
    # profile_score 已含附件 0.3 折与 venue/velocity 先验；is_attachment 再 -50
    # 确保附件行不靠词项同分压过正文行（CRISPR .s001 案例）。
    def _acad_sort_key(r: dict[str, Any]) -> tuple[float, float, str]:
        rel = float(r.get("relevance_score") or 0)
        if r.get("is_attachment"):
            rel -= 50.0
        prof = float(r.get("profile_score") or 0)
        return (-rel, -prof, str(r.get("record_id") or ""))
    rows.sort(key=_acad_sort_key)
    # 分项评分表（方案乙 B）：每条汇总已有维度为 score_breakdown，
    # 与 callers 已有 rerank_dims/profile_components 并列，不另算一套分。
    for r in rows:
        if not isinstance(r, dict):
            continue
        _bd: dict[str, Any] = {}
        if r.get("relevance_score") is not None:
            _bd["relevance"] = r.get("relevance_score")
        if r.get("profile_score") is not None:
            _bd["profile"] = r.get("profile_score")
        _pc = r.get("profile_components") if isinstance(r.get("profile_components"), dict) else {}
        for _k in ("venue", "velocity", "read_first", "evidence"):
            if _pc.get(_k) is not None:
                _bd[f"profile_{_k}"] = _pc[_k]
        if r.get("citations") is not None:
            _bd["citations"] = r.get("citations")
        if r.get("citation_velocity") is not None:
            _bd["citation_velocity"] = r.get("citation_velocity")
        if r.get("evidence_strength") is not None:
            _bd["evidence_strength"] = r.get("evidence_strength")
        _rd = r.get("rerank_dims") if isinstance(r.get("rerank_dims"), dict) else {}
        for _k in ("authority", "freshness", "completeness"):
            if _rd.get(_k) is not None:
                _bd[_k] = _rd[_k]
        if r.get("is_attachment"):
            _bd["attachment_penalty"] = -50
        if r.get("ranking_reasons"):
            _bd["reasons"] = list(r["ranking_reasons"])[:8]
        if _bd:
            r["score_breakdown"] = _bd
    result["results"] = rows
    result["count"] = len(rows)
    analysis = analyze_query(query)
    result["query_analysis"] = analysis
    hint = lookup_mesh_hint(query)
    result["mesh_hint"] = hint
    result["entity_type"] = entity_type
    # 来源四态：以 engine_outcomes 为准（适配器存在 ≠ 本次已查）
    outcomes = result.get("engine_outcomes") or []
    queried: list[str] = []
    succeeded: list[str] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for o in outcomes:
        if not isinstance(o, dict):
            continue
        eng = str(o.get("engine") or "")
        if not eng:
            continue
        queried.append(eng)
        st = str(o.get("status") or "")
        if st in ("ok", "ok-cached", "partial", "no-results", "no-results-cached"):
            succeeded.append(eng)
        elif str(st).startswith("skipped"):
            skipped.append({"engine": eng, "reason": st})
        else:
            errors.append({"engine": eng, "status": st, "error": str(o.get("error") or o.get("detail") or "")[:200]})
    if not queried:
        queried = list(result.get("engines_used") or [])
        succeeded = list(queried)
    result["sources_queried"] = list(dict.fromkeys(queried))
    result["sources_succeeded"] = list(dict.fromkeys(succeeded))
    result["sources_skipped"] = skipped
    result["sources_errors"] = errors
    # trial 行完整性：缺 NCT 的行计数（实体隔离的审计痕）
    if entity_type == "trial":
        missing_nct = sum(1 for r in rows if not (r.get("nct_id") or "NCT" in str(r.get("url") or "").upper()))
        result["trial_rows_missing_nct"] = missing_nct
    if analysis.get("mesh_required") and not hint.get("checked"):
        lims = result.setdefault("limitations", [])
        lims.append("含中文查询未核 MeSH 词：英文源召回不可靠（mesh_required=true），建议先核主题词或扩英文式；当前结果仅供线索")
    if entity_type == "trial":
        result.setdefault("limitations", []).append("试验台账与论文发现隔离：本结果为 ClinicalTrials.gov 注册记录，不是已发表论文，不得当疗效证据引用")
    return result


def super_search(query: str, engine: str = "auto", n: int = 5, explain: bool = False,
                 skip_cache: bool = False, timeout: int | None = None,
                 depth: str = "fast", mode: str = "auto", local_first: bool = False,
                 rewrite: bool = True, cache: Any = None,
                 on_progress: Optional[Callable[[Stage, dict[str, Any]], None]] = None,
                 input_kind: str = "auto",
                 plan_only: bool = False,
                 force_search: bool = False,
                 envelope: bool = True,
                 context: str = "search",
                 engines_boost: list[str] | None = None,
                 since: str | None = None,
                 until: str | None = None,
                 as_of: str | None = None,
                 sort: str = "relevance",
                 video_only: bool = False,
                 min_duration: int | None = None,
                 max_duration: int | None = None,
                 include_local: bool | None = None,
                 include_domains: list[str] | None = None,
                 exclude_domains: list[str] | None = None,
                 engine_domain: str | None = None,
                 engine_sub_domain: str | None = None,
                 engine_params: dict[str, Any] | None = None,
                 quiet: bool = False,
                 academic_pipe: bool = False,
                 declared_intent: str | None = None,
                 timing: StageTiming | None = None) -> dict[str, Any]:
    """统一搜索便捷入口。"""
    from route_policy import GROK_ENGINES, GROK_TIMEOUT_CAP, grok_route_error
    grok = engine in GROK_ENGINES
    error = grok_route_error(engine)
    if grok and (local_first or video_only):
        error = f"{engine} 不支持 --local-first 或 --video"
    if not error and as_of:
        from time_utils import normalize_as_of
        try:
            as_of = normalize_as_of(as_of)
        except ValueError as e:
            error = str(e)
    if not error:
        from engine_capabilities import validate_request as _validate_cap_request
        error = _validate_cap_request(engine, as_of, local_first=local_first, video_only=video_only)
    if error:
        return {"query": query, "engine": engine, "engines_used": [], "results": [], "count": 0, "errors": [error], "status": "error"}
    if timeout is None:
        timeout = GROK_TIMEOUT_CAP if grok else 10
    elif grok:
        timeout = min(timeout, GROK_TIMEOUT_CAP)
    original_query = query
    try:
        from query_operators import fallback_query_from_operators, parse_query_operators
        _op_clean, _operators = parse_query_operators(original_query)
        _effective_clean = _op_clean or fallback_query_from_operators(_operators)
        if _effective_clean and _effective_clean != original_query:
            original_query = _effective_clean
        decision_operators = _operators
    except ImportError:
        decision_operators = None
    if include_domains or exclude_domains:
        from query_operators import _empty_ops, site_parts
        if not isinstance(decision_operators, dict):
            decision_operators = _empty_ops()
        from query_operators import _append_unique_ci
        for d in (include_domains or []):
            _h, ds, _p = site_parts(d)
            if ds: _append_unique_ci(decision_operators["sites"], ds)
        for d in (exclude_domains or []):
            _h, ds, _p = site_parts(d)
            if ds: _append_unique_ci(decision_operators["exclude_sites"], ds)
    rewrite_result = None; search_query = original_query; kind = "keyword"; tier = "daily"
    plan_info: dict[str, Any] | None = None
    try:
        from plan import (URL_INPUT_ENGINES, build_plan, classify_input_kind, execution_tier, should_attach_plan)
        kind = classify_input_kind(query, input_kind); tier = execution_tier(mode, depth, context)
        if plan_only: return build_plan(query, mode=mode, depth=depth, max_results=n, engine=engine if not local_first else "local_search", input_kind=input_kind, context=context, timing=timing)
        _eng_parts = [e.strip() for e in (engine or "").split(",") if e.strip()]
        _all_url_input = bool(_eng_parts) and all(e in URL_INPUT_ENGINES for e in _eng_parts)
        if kind == "known-url" and not grok and not force_search and not _all_url_input:
            plan_info = build_plan(query, mode=mode, depth=depth, max_results=n, engine=engine, input_kind="known-url", context=context)
            out = {
                "query": query,
                "engine": None,
                "engines": [],
                "engines_combo": [],
                "cached": False,
                "domain": None,
                "elapsed_ms": 0,
                "results": [],
                "count": 0,
                "errors": [], "engine_outcomes": [], "wasted_engine_ms": 0,
                "early_stopped": False, "mode": mode, "depth": depth,
                "status": engine_states.PLAN_HANDOFF_REQUIRED,
                "input_kind": "known-url",
                "execution_tier": tier,
                "requires_confirmation": False,
                "plan": plan_info,
                "handoff": plan_info.get("handoff"),
                "limitations": plan_info.get("limitations") or [],
                "schema_version": "1.0", "candidates": [], "coverage": [],
            }
            from search_output import build_next_actions
            _na = build_next_actions(out)
            if _na: out["next_actions"] = _na
            return out
    except ImportError:
        kind = "keyword"; tier = "daily"
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"plan 分流跳过: {type(e).__name__}")
    _id_fastpath = _identifier_fastpath(original_query, engine=engine, local_first=local_first, video_only=video_only, grok=grok, force_search=force_search, input_kind=input_kind, n=n, mode=mode, depth=depth, tier=tier, kind=kind, cache=cache, timing=timing, envelope=envelope)
    if _id_fastpath is not None: return _id_fastpath
    # 显式 --intent calc 优先本地求值：归一为算式才拦截（普通中文句回 None 走原管线），
    # 避免缺 wolfram 密钥时降级成网页问答冒充计算（诚实缺口：算不出就明说，不搜偏题）。
    _calc_intent_anchor = None
    if declared_intent == "calc" and str(engine or "").strip() in ("", "auto") and not (local_first or video_only or grok or force_search):
        try:
            from anchors import normalize_chinese_calc as _norm_zh_calc
            _calc_intent_anchor = _norm_zh_calc(original_query)
        except Exception:
            _calc_intent_anchor = None
    _anchor_out = _anchor_fastpath(original_query, engine=engine, local_first=local_first, video_only=video_only, grok=grok, force_search=force_search, input_kind=input_kind, n=n, mode=mode, depth=depth, tier=tier, kind=kind, timing=timing, envelope=envelope, intent=("academic" if academic_pipe else None))
    if _anchor_out is None and _calc_intent_anchor is not None:
        # intent=calc 但整串未被锚层判为算式（如含空格中文句已由 detect_anchor 覆盖时不至此）：
        # 此处仅兜底归一成功的式子，直接合成计算行，避免绕回 wolfram 缺密钥降级。
        try:
            _val = _eval_calc_expression(_calc_intent_anchor, )
            _pretty = f"{_val:.10g}"
            _anchor_out = {
                "query": original_query, "engine": "anchor_resolve", "engines": [],
                "engines_combo": [], "engines_used": ["anchor_calc"],
                "cached": False, "domain": "calc", "elapsed_ms": 0,
                "results": [{"title": f"{original_query} = {_pretty}", "url": _anchor_object_url({"kind": "calc", "value": original_query}),
                             "snippet": f"本地安全求值（AST 白名单）：{original_query} = {_pretty}（--intent calc 本地直算，未降级网页搜索）",
                             "source": "anchor_calc", "score": 1.0, "entity_type": "calculation", "answer": _pretty}],
                "count": 1, "errors": [], "engine_outcomes": [], "wasted_engine_ms": 0,
                "early_stopped": False, "mode": mode, "depth": depth, "status": "completed",
                "input_kind": kind, "execution_tier": tier, "requires_confirmation": False,
                "schema_version": "1.0", "candidates": [], "coverage": [],
                "funnel": {"routed": 1, "called": 1, "returned": 1, "deduped": 1, "filtered": 1, "kept": 1},
                "anchor_resolve": {"kind": "calc", "canonical": _calc_intent_anchor, "resolve_mode": "compute", "status": "resolved", "engine_hint": "wolframalpha", "object_url": _anchor_object_url({"kind": "calc", "value": original_query})},
                "route_trace": {"stage": "anchor_fastpath", "primary_domain": "calc", "candidate_domains": [], "anchor_kind": "calc", "resolve_mode": "compute"},
                "outcome": "ok", "truncated": False, "limitations": [], "fetch_required": False,
                "evidence_loop": {"high_consequence_domain": None, "suggested": [], "verified_count": 0, "pending_count": 0},
                "login_hint": {"needs_login": False, "reason": ""},
            }
        except Exception:
            _anchor_out = None
    if _anchor_out is not None: return _anchor_out
    if (engine == "auto" and not local_first and not re.search(r"\w", original_query)):
        out = {
            "query": original_query,
            "engine": "none", "engines": [], "engines_used": [],
            "domain": "general", "count": 0, "mode": mode, "depth": depth,
            "status": "completed", "fetch_required": False,
            "evidence_loop": {"high_consequence_domain": None, "suggested": [], "verified_count": 0, "pending_count": 0},
            "errors": [], "login_hint": {"needs_login": False, "reason": ""},
            "funnel": {"routed": 0, "called": 0, "returned": 0, "deduped": 0, "filtered": 0, "kept": 0},
            "limitations": ["query has no word tokens (letters/digits/CJK); " "no engine can recall it, network dispatch skipped"],
            "results": [],
            "schema_version": "1.0",
            "input_kind": kind, "execution_tier": tier,
        }
        if timing is not None: out["timing"] = timing.summary()
        return out
    rewrite_result = None; original_query = search_query if decision_operators else query
    if rewrite and not local_first and not grok:
        rewritten, rewrite_result = _apply_query_rewrite(original_query)
        if rewrite_result and rewrite_result.get("rewritten"): search_query = rewritten
    if decision_operators: since = since or (str(decision_operators["after"]) if decision_operators.get("after") else since); until = until or (str(decision_operators["before"]) if decision_operators.get("before") else until)
    # 操作符 after:/before: 在 parse_query_operators 已按 is_valid_time_window 校验（非法值
    # 记 dropped、不写 ops）；这里兜底 CLI --since/--until 与旧调用方直接传入的非法日历值
    # （2026-02-30 / 2026-13-01）：不归零会被 normalize_time_window 判成 ts=None 而静默不
    # 后过滤、且原样回显。汇合点按同一判据把非法侧归零，让「没给窗」与「给错了」同形。
    if decision_operators:
        from time_utils import is_valid_time_window as _valid_window
        if since and not _valid_window(since): since = None
        if until and not _valid_window(until): until = None
    from route import route_query_cached
    _op_langs = (decision_operators or {}).get("langs") or None
    _op_sites = (decision_operators or {}).get("sites") or None
    _op_filetypes = (decision_operators or {}).get("filetypes") or None
    _op_intitles = (decision_operators or {}).get("intitles") or None
    _op_inurls = (decision_operators or {}).get("inurls") or None
    if video_only and not local_first and engine == "auto":
        from video_route import video_decision
        decision = video_decision(min_duration, max_duration)
    elif local_first:
        _tk_route = _tick(timing); decision = route_query_cached(original_query, engine_override="local_search", mode=mode, depth=depth, context=context, engines_boost=engines_boost, lang_override=_op_langs)
        _tock(timing, "route", _tk_route)
    else:
        _tk_route = _tick(timing); decision = route_query_cached(original_query, engine_override=engine, mode=mode, depth=depth, context=context, engines_boost=engines_boost, lang_override=_op_langs, academic_pipe=academic_pipe and engine in (None, "auto"), sites=_op_sites, filetypes=_op_filetypes, intitles=_op_intitles, inurls=_op_inurls); _tock(timing, "route", _tk_route)
    decision.update(video_only=video_only, min_duration=min_duration, max_duration=max_duration)
    if declared_intent: decision["declared_domain"] = declared_intent
    if decision_operators: decision["operators"] = decision_operators
    if original_query and original_query.strip() and original_query.strip() != (search_query or "").strip():
        decision["ori_question"] = original_query.strip()
    if context == "research": decision["no_early_stop"] = True
    if explain:
        combo = decision.get('engines_combo', decision.get('engines', []))
        print(f"[路由] {decision['reason']} → engine={decision['engine']} " f"combo={combo} domain={decision.get('domain')} " f"tfidf={decision.get('tfidf_scores', [])} mode={mode} kind={kind} tier={tier}", file=sys.stderr)
        _trace = decision.get("route_trace")
        if isinstance(_trace, dict):
            _li = _trace.get("local_intent") or {}
            _li_txt = f"{_li.get('decision')}({_li.get('matched_signals')})" + (f"→{_li['cleaned_query']!r}" if _li.get("cleaned_query") else "") if _li else "none"
            _guard_txt = " guard=long_multi_cond_skip_narrow" if _trace.get("narrow_domains_skipped") else ""
            print(f"[选源详情] stage={_trace.get('stage')} candidates={_trace.get('candidate_domains')} lang={_trace.get('effective_lang')} intents={_trace.get('intents')} local={_li_txt}{_guard_txt}", file=sys.stderr)
        if decision_operators and decision_operators.get("dropped"): _o = decision_operators; print(f"[操作符] 剥离 {_o['dropped']} 排除词 {_o['exclude_terms']} " f"语言 {_o['langs']} 时间窗 {_o['after']}~{_o['before']}", file=sys.stderr)
        if search_query != original_query: print(f"[改写] {original_query} → {search_query}", file=sys.stderr)
    if cache is None:
        from cache import get_shared_cache  # 进程级单例，跨请求复用 L1 缓存
        cache = get_shared_cache()
    _local_seek_explicit = include_local is not None; _include_local_requested = include_local is not False; include_local = _resolve_include_local(include_local, mode, query, decision.get("domain"))
    if academic_pipe and engine in (None, "auto"):
        # 学术管线关闭本地文件混入：local_files 行不是论文，不得与 trial/publication 同列
        include_local = False; _local_seek_explicit = True; _include_local_requested = True
    _local_seek_intent_skipped = (_include_local_requested and not include_local)
    from x_keyword_route import is_x_request, search_x_keywords
    x_route = not local_first and not video_only and is_x_request(engine, query, decision)
    if x_route or grok or as_of:
        include_local = _local_seek_intent_skipped = False
    import contextvars as _contextvars
    with local_seek_scope():
        _local_seek_future = None
        if include_local:
            _ls_ctx = _contextvars.copy_context()
            _local_seek_future = _get_local_seek_executor().submit(_ls_ctx.run, _run_local_seek, original_query or query, n, warn=_local_seek_explicit, echo=not quiet)
        if x_route or engine == "grok_web":
            if x_route:
                result = search_x_keywords(query, n, engine=engine, since=since, until=until, timeout=timeout)
            else:
                result = _search_grok_web(query, n, timeout, since, until, include_domains, exclude_domains)
            from time_utils import sort_results_by_time
            result['results'] = sort_results_by_time(result['results'], sort); result.update(mode=mode, depth=depth)
        else:
            result = execute_search(query=search_query, decision=decision, max_results=n, timeout=timeout, depth=depth, cache=cache, skip_cache=skip_cache, mode=mode, on_progress=on_progress, since=since, until=until, sort=sort, timing=timing, engine_domain=engine_domain, engine_sub_domain=engine_sub_domain, engine_params=engine_params, as_of=as_of)
        _local_wait_cached = isinstance(result, dict) and bool(result.get("cached")); _local_deadline = time.monotonic() + (_local_seek_grace_s() if _local_wait_cached else _LOCAL_SEEK_TIMEOUT_S)
        _local_seek_results: list | None = None
        if _local_seek_future is not None:
            try:
                _local_seek_results = _local_seek_future.result(timeout=max(_local_deadline - time.monotonic(), 0))
            except Exception:
                _local_seek_results = []  # 本地搜索失败不影响主结果
        result["query"] = original_query
        if since: result["since"] = since
        if until: result["until"] = until
        if as_of: result["as_of"] = as_of
        if sort and sort != "relevance": result["sort"] = sort
        if rewrite_result and rewrite_result.get("rewritten"): result["rewritten_query"] = {"original": rewrite_result["original"], "rewritten": rewrite_result["rewritten"], "confidence": rewrite_result["confidence"], "reason": rewrite_result["reason"]}
        result["input_kind"] = kind; result["status"] = "completed"; result["execution_tier"] = tier
        result["requires_confirmation"] = False  # 日常/专业热路径永不阻塞等确认
        if search_query != original_query: result["query_original"] = original_query
        try:
            from plan import build_plan, should_attach_plan
            if should_attach_plan(mode, depth, context, plan_only=False): result["plan"] = build_plan(original_query, mode=mode, depth=depth, max_results=n, engine=engine if not local_first else "local_search", input_kind=kind if kind != "auto" else "auto", context=context, decision=decision)
        except (OSError, ValueError, TypeError, KeyError):
            pass
        extra_lim: list[str] = []
        if kind == "url-seed": extra_lim.append("url-seed: seed URL was not fetched; results are related discovery only")
        _rec_info = result.get("recovery") or {}
        from search_attribution import zero_result_recovery_note
        _rec_note = zero_result_recovery_note(_rec_info, result.get("engine_outcomes"))
        if _rec_note is not None: extra_lim.append(_rec_note)
        elif result.get("recovery"): extra_lim.append("recovery used; engine fallback may differ from primary route")
        _fn = result.get("funnel")
        if isinstance(_fn, dict):
            _routed, _called = _fn.get("routed"), _fn.get("called")
            if isinstance(_routed, int) and isinstance(_called, int) \
                    and _called < _routed:
                extra_lim.append(f"early_stopped: only {_called} of {_routed} routed engines " "were queried; coverage may be narrower than the route implies")
            if result.get("count") == 0:
                _stage = funnel_collapse(_fn)
                if _stage: extra_lim.append(f"no results: pipeline emptied at '{_stage}' " f"[{describe_funnel(_fn)}]")
        _unknown_engines: list[str] = []
        if not local_first and engine and engine != "auto":
            from engines import unknown_requested_engines as _unknown_requested
            _unknown_engines = _unknown_requested(engine)
        if _unknown_engines: extra_lim.append("unknown engine name(s) requested: " + ", ".join(_unknown_engines) + "; results may come only from the remaining engines")
        def _local_seek_wrapper(q, max_n, search_dir=None):
            if _local_seek_results is not None:
                return _local_seek_results
            return _run_local_seek(q, max_n, search_dir, echo=not quiet)
        if academic_pipe and engine in (None, "auto"):
            try:
                result = _annotate_academic_result(result, original_query, decision)
            except Exception as _ae:
                import logging as _lg2
                _lg2.getLogger("unified_search").debug(f"学术后处理跳过: {type(_ae).__name__}")
        result = shape_response(_ShapeContext(query=original_query, kind=kind, tier=tier, envelope=envelope, decision=decision, extra_lim=extra_lim, cache=cache, include_domains=include_domains, exclude_domains=exclude_domains, include_local=include_local, n=n, run_local_seek=_local_seek_wrapper), result)
        try:
            from serp_kill_log import drain_serp_guard_kills
            for _kill in drain_serp_guard_kills(): result.setdefault("errors", []).append(f"serp_guard: {_kill['engine']} 头部结果均未覆盖 20% 查询词，" f"整页按答非所问丢弃（{_kill['results']} 条）——" "如需复核可设 ARGO_SERP_GUARD=0 重跑")
        except ImportError:
            pass
        for _name in _unknown_engines: result.setdefault("errors", []).append(f"{_name}: registry 查无此引擎（拼写错误，或该源未随本版发布）")
        try:
            if _local_seek_intent_skipped:
                _li_trace = ((decision.get("route_trace") or {}).get("local_intent") or {}) if isinstance(decision, dict) else {}
                _skip_reason = "academic_pipe" if (academic_pipe and engine in (None, "auto")) else (str(_li_trace.get("decision") or "") or "public_domain_intent")
                _ls_acct = {"local_seek_skipped": True, "local_seek_skip_reason": _skip_reason, "skip_reason": _skip_reason}
            else:
                _ls_acct = local_seek_accounting()
            result.update(_ls_acct)
            from usage_log import emit as _emit_usage_log
            from search_attribution import is_synthetic_run as _is_syn
            if include_local and not _local_seek_intent_skipped \
                    and not _is_syn(result.get("engines_used")):
                _ls_acct.update(query=(original_query or "")[:60], elapsed_ms=result.get("elapsed_ms"), count=result.get("count"))
                _emit_usage_log("local_seek", _ls_acct)
        except Exception:
            pass
        return result
def main():
    """CLI 入口：供 daemon 直接调用，避免每次 search 触发 runpy.run_module 重执行。"""
    from search_cli import main as _cli_main  # 反向导入放这里：CLI 依赖本模块，模块级会成环
    import search_cli as _cli_mod  # noqa: E402
    # 常驻进程（daemon）只导入本模块一次，_MODULE_T0 停在进程启动那一刻；daemon 会在每次
    # 请求前把起点拨好，这里只在没有起点时（一次性进程）才用导入时刻。
    if _cli_mod._TRUE_IMPORT_T0 is None:
        _cli_mod._TRUE_IMPORT_T0 = _MODULE_T0; _cli_mod._TRUE_IMPORTS_DONE = _IMPORTS_DONE
    return _cli_main()

if __name__ == "__main__":
    main()
