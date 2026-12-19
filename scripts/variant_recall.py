#!/usr/bin/env python3
"""variant_recall.py — multi-query 变体召回波（Step 1，argo 普适性改进）。"""
from __future__ import annotations
import re
from typing import Any
import engine_states
_VARIANT_MAX_QUERIES = 2
_VARIANT_MAX_ENGINES = 2
_VARIANT_TIMEOUT_CAP_S = 6.0
_WAVE_BUDGET_S = 8.0
try:
    from engine_budget import MIN_ATTEMPT_S as _WAVE_MIN_CALL_S
except ImportError:
    _WAVE_MIN_CALL_S = 0.2
_RESPONDED_OUTCOMES = frozenset({engine_states.OUTCOME_OK, engine_states.OUTCOME_OK_CACHED, engine_states.OUTCOME_PARTIAL, engine_states.OUTCOME_NO_RESULTS, engine_states.OUTCOME_NO_RESULTS_CACHED})
def responded_engines(engine_outcomes: Any, order: Any = None) -> list[str]:
    """主波里真的应答过的引擎（变体召回只补它们）。"""
    seen: list[str] = []
    for o in engine_outcomes or ():
        if not isinstance(o, dict): continue
        eng = o.get("engine")
        if not eng or eng in seen: continue
        if str(o.get("status") or "") in _RESPONDED_OUTCOMES: seen.append(eng)
    if order is None: return seen
    allowed = set(seen); return [e for e in order if e in allowed]
def should_variant_recall(req: Any, clean_lists: list, max_results: int, ok_engines: Any = None) -> bool:
    """是否触发 multi-query 变体召回波。

    学术专用管线（方案乙）下 decision 带 academic_pipe：变体词只许在学术源池内补跑，
    通用变体引擎（实测混入 yuanbao/uapi）不得借此绕过源池收窄——eng_pool 由
    variant_recall_wave 按 PUBLICATION_SOURCES 过滤，本门只决定是否触发。
    """
    try:
        from engine_env import env_flag
        if not env_flag("ARGO_MULTI_QUERY", default=True): return False
    except Exception:
        pass  # env_flag 不可用时按默认开启，不阻断搜索
    if req.mode in ("fast", "budget"): return False
    need = max_results; dec = getattr(req, "decision", None)
    if isinstance(dec, dict):
        m = dec.get("early_stop_min_results")
        if isinstance(m, int) and 0 < m <= max_results: need = m
    if sum(len(c) for c in clean_lists) >= need: return False
    if ok_engines is not None and not ok_engines: return False
    return True
def variant_recall_wave(req: Any, engine_search: Any, ok_engines: Any = None) -> list[list[dict[str, Any]]]:
    """主 query 召回不足时的 multi-query 补充波；返回要追加的 ranked lists。"""
    try:
        from query_enhance import retrieval_variants
    except ImportError:
        return []
    base = req.retrieval_query
    if not base: return []
    pool = (retrieval_variants(base, max_n=_VARIANT_MAX_QUERIES + 1)[1:] + structural_variants(base))
    # 学术管线中文补召（方案乙）：中文课题在学术英文源池直搜常零召回，
    # 用同义词表推导的英文式在同一学术池内增量补跑（不引入通用源）。
    _dec2 = getattr(req, "decision", None)
    if isinstance(_dec2, dict) and _dec2.get("academic_pipe"):
        try:
            from academic_pipeline import english_expansion_for_query as _exp
            _en_q = _exp(base)
            if _en_q and _en_q != base:
                pool = [_en_q] + list(pool)
        except ImportError:
            pass
    seen: set[str] = set()
    variants: list[str] = []
    for v in pool:
        k = v.strip().lower()
        if v.strip() and v != base and k not in seen: seen.add(k); variants.append(v)
    if not variants: return []
    eng_pool = list(req.engines)
    if ok_engines is not None: allowed = set(ok_engines); eng_pool = [e for e in eng_pool if e in allowed]
    _dec = getattr(req, "decision", None)
    if isinstance(_dec, dict) and _dec.get("academic_pipe"):
        try:
            from academic_pipeline import PUBLICATION_SOURCES as _ACAD_POOL
            eng_pool = [e for e in eng_pool if e in set(_ACAD_POOL)]
        except ImportError:
            pass
    engines = (eng_pool[:_VARIANT_MAX_ENGINES] if len(eng_pool) > _VARIANT_MAX_ENGINES else eng_pool)
    if not engines: return []
    try:
        timeout = min(float(req.eff_timeout or _VARIANT_TIMEOUT_CAP_S), _VARIANT_TIMEOUT_CAP_S)
    except (TypeError, ValueError):
        timeout = _VARIANT_TIMEOUT_CAP_S
    import time as _time
    deadline = _time.monotonic() + _WAVE_BUDGET_S
    dom_kwargs: dict[str, Any] = {}
    _d = getattr(req, "engine_domain", None); _sd = getattr(req, "engine_sub_domain", None)
    if _d: dom_kwargs["domain"] = _d
    if _sd: dom_kwargs["sub_domain"] = _sd
    if getattr(req, "engine_params", None): dom_kwargs["engine_params"] = req.engine_params
    if getattr(req, "as_of", None): dom_kwargs["as_of"] = req.as_of
    extra: list[list[dict[str, Any]]] = []
    for v in variants[:_VARIANT_MAX_QUERIES]:
        for eng in engines:
            left = deadline - _time.monotonic()
            if left < _WAVE_MIN_CALL_S: break
            try:
                res = engine_search(v, eng, n=req.max_results, timeout=min(timeout, left), depth=req.depth, mode=req.mode, since=req.since_iso, until=req.until_iso, skip_cache=True, **dom_kwargs)
            except Exception:
                continue  # 单条变体/单引擎失败不影响主结果
            from search_outcome import is_search_outcome
            rows = res.get("items") if is_search_outcome(res) else res
            goods = [r for r in (rows or []) if isinstance(r, dict) and "error" not in r]
            for r in goods: r.setdefault("_engine", eng)
            if goods: extra.append(goods)
    return extra
_ERR_SHAPE = re.compile(r"\b(E\d{3,5}|ERR_[A-Z0-9_]+|[A-Z][A-Za-z]*Error)\b")
_COMPOUND_SHAPE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*[-_][A-Za-z0-9][A-Za-z0-9_-]*\b")
def structural_variants(query: str, max_n: int = _VARIANT_MAX_QUERIES) -> list[str]:
    """结构信号变体：错误裸 token + 复合词引号短语。无词典、零依赖、确定性。"""
    if not query or not isinstance(query, str): return []
    out: list[str] = []
    for m in _ERR_SHAPE.finditer(query):
        tok = m.group(1)
        if tok and tok.lower() != query.lower(): out.append(tok)
    for m in _COMPOUND_SHAPE.finditer(query):
        tok = m.group(0)
        if ("-" in tok or "_" in tok) and f'"{tok}"' not in out: out.append(f'"{tok}"')
    seen: set[str] = set()
    uniq: list[str] = []
    for v in out:
        k = v.lower()
        if k not in seen: seen.add(k); uniq.append(v)
    return uniq[:max_n]
def augment_with_variants(req: Any, engine_search: Any, clean_lists: list, max_results: int, ok_engines: Any = None) -> tuple[list, int]:
    """按 gate 决定是否补变体召回；返回 (clean_lists, 变体补回条数)。"""
    if not should_variant_recall(req, clean_lists, max_results, ok_engines=ok_engines): return clean_lists, 0
    try:
        extra = variant_recall_wave(req, engine_search, ok_engines=ok_engines)
    except Exception:
        return clean_lists, 0
    if not extra: return clean_lists, 0
    return clean_lists + extra, sum(len(c) for c in extra)
