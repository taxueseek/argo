#!/usr/bin/env python3
"""engine_dispatch.py — 一次搜索的引擎编排。"""
from __future__ import annotations
import os, sys, threading, time
from typing import Any, Callable
from cache_guard import (attempt_cache_write, is_state_failure_outcome, no_cache_enabled)
from budget import over_budget_error
from query_operators import PUSHED_OPERATOR_KEYS, engine_operator_support, operator_cache_suffix
from dispatch_result import DispatchResult, summarize_dispatch
from query_signals import (cumulative_sufficient, query_coverage_ok)
from retry_policy import (NON_RETRYABLE_STATUS as _NON_RETRYABLE_STATUS, classify_error_status, is_retryable_failure, record_attempts)
from engine_failure import NOTE_STATUS as _NOTE_STATUS
from search_outcome import make_error_outcome, normalize_engine_rows
from engine_budget import propagate as _budget_propagate
from effect_policy import EffectDenied, check_effect, current_policy
from effect_stamp import effect_of, effect_row
import engine_states as _s
_CONTRIBUTING_STATUS = _s.CONTRIBUTING_OUTCOMES
_BREAKER_FAIL_KIND = dict(_s.OUTCOME_TO_BREAKER_KIND)
_DEFAULT_MAX_PARALLEL = 3
_DEEP_MAX_PARALLEL = 5
_MAX_PARALLEL_ENV = "ARGO_MAX_PARALLEL_ENGINES"
def _configured_max_parallel() -> int:
    try:
        import os
        raw = os.environ.get(_MAX_PARALLEL_ENV, "").strip()
        if raw:
            n = int(raw)
            if n >= 1: return n
    except (ValueError, TypeError):
        pass
    try:
        from config import get_execution_config
        n = int(get_execution_config().get("max_parallel_engines", _DEFAULT_MAX_PARALLEL))
    except Exception:
        return _DEFAULT_MAX_PARALLEL
    return n if n >= 1 else _DEFAULT_MAX_PARALLEL
def _max_parallel_engines(*, depth: str | None = None) -> int:
    n = _configured_max_parallel()
    if depth == "deep": return max(_DEEP_MAX_PARALLEL, n)
    return n
def _adaptive_grace(engine: str, base_grace_s: float) -> float:
    try:
        from engine_env import env_flag
        if not env_flag("ARGO_ADAPTIVE_GRACE", True): return base_grace_s
    except Exception:
        return base_grace_s
    try:
        base = float(base_grace_s)
    except (TypeError, ValueError):
        return base_grace_s
    if base <= 0.3 or not engine: return base_grace_s
    try:
        from adaptive import get_learner
        learner = get_learner(); p75_ms = learner.latency_percentile(engine, 0.75)
        rel = getattr(learner, "get_score", lambda _e: 0.5)(engine)
    except Exception:
        return base_grace_s
    cand = base
    if isinstance(p75_ms, (int, float)) and p75_ms > 0: cand = min(cand, float(p75_ms) / 1000.0)
    if isinstance(rel, (int, float)) and not isinstance(rel, bool) and 0.0 < rel < 0.45: cand = min(cand, round(base * (0.55 + float(rel)), 4))
    return max(0.3, cand) if cand < base else base_grace_s
def classify_engine_outcome(eng: str, res: list[dict[str, Any]], latency_ms: int, status_hint: str | None = None) -> dict[str, Any]:
    """将单引擎结果归类为可观测 outcome。"""
    if status_hint: return {"engine": eng, "status": status_hint, "results_count": 0, "latency_ms": latency_ms}
    if not res: return {"engine": eng, "status": _s.OUTCOME_NO_RESULTS, "results_count": 0, "latency_ms": latency_ms}
    errors = [r for r in res if isinstance(r, dict) and "error" in r]; goods = [r for r in res if isinstance(r, dict) and "error" not in r]
    if errors and not goods:
        st = classify_error_status(errors[0].get("error"))
        return {"engine": eng, "status": st, "results_count": 0, "latency_ms": latency_ms, "detail": str(errors[0].get("error", ""))[:200]}
    if goods and errors: return {"engine": eng, "status": _s.OUTCOME_PARTIAL, "results_count": len(goods), "latency_ms": latency_ms}
    return {"engine": eng, "status": _s.OUTCOME_OK, "results_count": len(goods), "latency_ms": latency_ms}
def run_dispatch(*, query: str, retrieval_query: str, engines: list[str],
                 decision: dict[str, Any], parallel: bool,
                 domain: str, mode: str, depth: str,
                 max_results: int, timeout: int, net_timeout: float,
                 skip_cache: bool, cache: Any, breaker: Any,
                 since_iso: str | None, until_iso: str | None,
                 t0: float,
                 t0_mono: float | None = None,
                 engine_search: Callable,
                 get_engines_fn: Callable,
                 get_execution_config_fn: Callable,
                 missing_env_for: Callable,
                 classify_outcome: Callable,
                 quota_batch: Any,
                 note_quota_exhausted: Callable,
                 per_engine_budget_s: float,
                 fast_budget_s: float,
                 auto_budget_s: float,
                 deep_budget_s: float | None = None,
                 primary_grace_s: float,
                 straggler_grace_s: float = 1.5,
                 serial_stagger_s: float = 0.8,
                 engine_domain: str | None = None,
                 engine_sub_domain: str | None = None,
                 engine_params: dict[str, Any] | None = None,
                 as_of: str | None = None) -> DispatchResult:
    """把 engines 跑完并收账：并发/串行调度 → 结局分类 → 熔断与配额记账。"""
    raw_results: dict[str, list[dict[str, Any]]] = {}
    engine_outcomes: list[dict[str, Any]] = []
    engine_latency: dict[str, int] = {}
    request_operators = decision.get("operators") if isinstance(decision, dict) else None
    if not isinstance(request_operators, dict):
        request_operators = {}
    # 基础签名不含 exclude_terms；支持 exclude_term 原生下推的引擎在 _run_one 里按能力表补入。
    _video_parts: list[str] = []
    if (decision or {}).get("video_only") or (decision or {}).get("domain") == "video":
        _video_parts.append("video=1")
    for _vk in ("min_duration", "max_duration"):
        _vv = (decision or {}).get(_vk)
        if _vv is not None:
            _video_parts.append(f"{_vk}={_vv}")
    _video_sig = ("|" + "|".join(_video_parts)) if _video_parts else ""
    def _scope_sig(include_excl: bool) -> str:
        return operator_cache_suffix(request_operators, include_exclude_terms=include_excl) + _video_sig
    pushed_op_sig = _scope_sig(False)
    # 熔断器负缓存与引擎缓存同维度：查询文本、模式/深度/返回数/域、时间窗、下推参数与
    # 操作符签名。漏掉任一维度，同一查询换个 n=20 或 deep 就会在 45 秒内被上一次空结果
    # 毒成「已缓存的无结果」而不再调用引擎（2027-01-02 实测 n/deep 均命中污染）。
    from cache_key_vdom import cache_key_vdom
    def _neg_query_for(op_sig: str) -> str:
        return "\x1f".join((
            query, mode, depth, str(max_results), domain or "",
            since_iso or "", until_iso or "",
            *(f"{k}={v}" for k, v in cache_key_vdom({
                "engine_domain": engine_domain, "engine_sub_domain": engine_sub_domain,
                "engine_params": engine_params, "as_of": as_of, "op_sig": op_sig,
            })),
        ))
    neg_query = _neg_query_for(pushed_op_sig)
    _attempt_counts: dict[str, int] = {}
    try:
        from quota import get_quota_manager
        _exhausted_marks = get_quota_manager().remote_exhausted_marks()
    except Exception:
        _exhausted_marks = {}
    exec_cfg = get_execution_config_fn(); retry_count = exec_cfg.get("retry_count", 0)
    try:
        _budget_cfg = float(exec_cfg.get("per_engine_budget_s", per_engine_budget_s))
    except (TypeError, ValueError):
        _budget_cfg = per_engine_budget_s
    if _budget_cfg <= 0: _budget_cfg = per_engine_budget_s
    try:
        _engine_specs = get_engines_fn()
    except Exception as e:
        sys.stderr.write(f"[dispatch] 引擎规格加载失败（{type(e).__name__}），" f"本次按无声明超时/重试\n"); _engine_specs = {}
    def _declared_timeout(eng: str) -> float | None:
        spec = (_engine_specs or {}).get(eng) or {}
        if not isinstance(spec, dict): return None
        t = spec.get("timeout")
        if isinstance(t, bool) or not isinstance(t, (int, float)): return None
        return float(t) if t > 0 else None
    def _engine_retries(eng: str) -> int:
        eng_timeout = _declared_timeout(eng)
        if eng_timeout is not None and eng_timeout >= 8.0: return 0
        return retry_count
    def _engine_query(eng: str, base: str | None = None) -> str:
        """对不支持 intitle 原生下推的引擎，将 intitles 词补回检索词以保召回，再由结果侧标题过滤收口。"""
        text = retrieval_query if base is None else base
        if "intitle" not in engine_operator_support(eng):
            intitles = [str(t).strip() for t in (request_operators.get("intitles") or []) if str(t).strip()]
            lowered = text.lower()
            missing = [t for t in intitles if t.lower() not in lowered]
            if missing:
                text = f"{text} {' '.join(missing)}".strip()
        return text
    def _engine_domain_kwargs(eng: str = "") -> dict[str, Any]:
        out: dict[str, Any] = {}
        if engine_domain: out["domain"] = engine_domain
        if engine_sub_domain: out["sub_domain"] = engine_sub_domain
        if engine_params: out["engine_params"] = engine_params
        if as_of: out["as_of"] = as_of
        for key in ("min_duration", "max_duration"):
            value = (decision or {}).get(key)
            if value is not None: out[key] = value
        if (decision or {}).get("video_only") or (decision or {}).get("domain") == "video": out["video_only"] = True
        if any(request_operators.get(k) for k in PUSHED_OPERATOR_KEYS) or ("exclude_term" in engine_operator_support(eng) and request_operators.get("exclude_terms")):
            out["operators"] = request_operators
        if eng in ("deepseek_search", "deepseek_image", "deepseek_visual", "wechat_mp"):
            # wechat_mp：查询改写会追加「微信/小程序/支付/腾讯」等扩展词，站点限定检索必须用原问句，
            # 否则 固态电池 被扩成杂词、整组被判低相关。
            eff_q = _engine_query(eng)
            ori_q = _engine_query(eng, str((decision or {}).get("ori_question") or query or "").strip())
            if ori_q and ori_q != eff_q.strip():
                out["ori_question"] = ori_q
        return out
    def _exec_engine(eng: str, retries: int | None = None, eff_timeout: float | None = None) -> list[dict[str, Any]]:
        if retries is None: retries = _engine_retries(eng)
        to = eff_timeout if eff_timeout is not None else net_timeout; _eng_budget = _budget_cfg
        if mode == "fast": _eng_budget = min(_eng_budget, fast_budget_s)
        _t_eng_start = _now()
        eff_q = _engine_query(eng)
        last_result: list[dict[str, Any]] = []
        for _attempt in range(retries + 1):
            _remain = _eng_budget - (_now() - _t_eng_start)
            if _attempt > 0 and _remain <= 0.5: break
            attempt_to = min(to, max(0.5, _remain))
            last_result = engine_search(eff_q, eng, n=max_results, timeout=attempt_to, depth=depth, mode=mode, since=since_iso, until=until_iso, skip_cache=skip_cache, **_engine_domain_kwargs(eng))
            _attempt_counts[eng] = _attempt_counts.get(eng, 0) + 1
            if last_result and any("error" not in r for r in last_result): return last_result
            from engines_base import peek_failure_note
            if not is_retryable_failure(last_result, failure_note=peek_failure_note(eng)): return last_result
        if retries > 0 and depth != "balanced":
            _remain = _eng_budget - (_now() - _t_eng_start)
            # 补跑与重试同规：确定性失败不补跑（配额/鉴权/反爬补跑仍是同样结果，
            # 只多烧一次并推迟切备选——与循环内 is_retryable_failure 同源）；
            # 预算耗尽不跑（此前补跑用 eff_timeout=8 而非剩余预算，10s 墙钟就是这么来的）。
            from engines_base import peek_failure_note as _peek_note
            if _remain > 0.5 and is_retryable_failure(last_result, failure_note=_peek_note(eng)):
                last_result = engine_search(eff_q, eng, n=max_results, timeout=min(to, max(0.5, _remain)), depth="balanced", mode=mode, since=since_iso, until=until_iso, skip_cache=skip_cache, **_engine_domain_kwargs(eng))
                _attempt_counts[eng] = _attempt_counts.get(eng, 0) + 1
        return last_result
    def _run_one(eng: str) -> tuple[str, list[dict[str, Any]], dict[str, Any], int]:
        from engines_base import pop_failure_note
        t_eng = _now(); missing_env = missing_env_for(eng)
        if missing_env: lat = int((_now() - t_eng) * 1000); outcome = classify_outcome(eng, [], lat, status_hint=_s.OUTCOME_SKIPPED_MISSING_ENV); outcome["detail"] = (f"缺少环境变量：{' / '.join(missing_env)}（配置后重试）"); return eng, [], outcome, lat
        # 效果策略（Algebraic Sandbox）：执行前挂在效果上，default-deny；拒绝必须可见、不可吞。
        try:
            check_effect(effect_of((_engine_specs or {}).get(eng) or {}), op=f"engine:{eng}", policy=_active_policy)
        except EffectDenied as denied:
            lat = int((_now() - t_eng) * 1000); outcome = classify_outcome(eng, [], lat, status_hint=_s.OUTCOME_SKIPPED_POLICY); outcome["detail"] = str(denied); return eng, [], outcome, lat
        # 缓存键记录实际请求的时间窗；引擎是否回传 published_at 只影响结果后过滤。
        cache_since = since_iso if (since_iso or until_iso) else None
        cache_until = until_iso if (since_iso or until_iso) else None
        if eng in _exhausted_marks:
            lat = int((_now() - t_eng) * 1000); outcome = classify_outcome(eng, [], lat, status_hint=_s.OUTCOME_SKIPPED_QUOTA); _mark = _exhausted_marks.get(eng) or {}; _until = float(_mark.get("until") or 0)
            _until_s = (time.strftime("%m-%d %H:%M", time.localtime(_until)) if _until else "未知")
            outcome["detail"] = (f"远端配额耗尽，跳过调用（自愈至 {_until_s}；已充值或换 Key 可执行 " f"`quota.py reset {eng}` 立即恢复）：" f"{str(_mark.get('reason') or '')[:80]}")
            return eng, [], outcome, lat
        _allow_reason = ""
        _bypass_cache = no_cache_enabled(skip_cache)
        eng_op_sig = _scope_sig("exclude_term" in engine_operator_support(eng))
        eng_neg_query = neg_query if eng_op_sig == pushed_op_sig else _neg_query_for(eng_op_sig)
        if breaker is not None:
            allowed, _allow_reason = breaker.allow(eng)
            if not allowed: lat = int((_now() - t_eng) * 1000); outcome = classify_outcome(eng, [], lat, _s.OUTCOME_SKIPPED_CIRCUIT_OPEN); outcome["detail"] = _allow_reason; return eng, [], outcome, lat
            if not _bypass_cache:
                neg = breaker.get_negative(eng_neg_query, eng)
                if neg: lat = int((_now() - t_eng) * 1000); outcome = classify_outcome(eng, [], lat, _s.OUTCOME_NO_RESULTS_CACHED); outcome["detail"] = neg.get("status", _s.OUTCOME_NO_RESULTS); return eng, [], outcome, lat
        if not _bypass_cache:
            eng_hit = cache.get_engine(retrieval_query, eng, max_results, domain=domain, mode=mode, depth=depth, since=cache_since, until=cache_until, engine_domain=engine_domain, engine_sub_domain=engine_sub_domain, engine_params=engine_params, as_of=as_of, op_sig=eng_op_sig)
            if eng_hit is not None:
                lat = int((_now() - t_eng) * 1000)
                for r in eng_hit:
                    if isinstance(r, dict): r.setdefault("_engine", eng)
                outcome = classify_outcome(eng, eng_hit, lat); outcome["status"] = (_s.OUTCOME_OK_CACHED if eng_hit else _s.OUTCOME_NO_RESULTS_CACHED); return eng, eng_hit, outcome, lat
        _budget_err = over_budget_error(eng)
        if _budget_err: lat = int((_now() - t_eng) * 1000); outcome = classify_outcome(eng, [], lat, _s.OUTCOME_SKIPPED_BUDGET); outcome["detail"] = _budget_err; return eng, [], outcome, lat
        eff_to: float | None = None
        _tighten = (early_min is not None) or (mode in ("fast", "auto", "budget") and depth != "deep")
        if _tighten:
            eng_to = _declared_timeout(eng); cap = 5.0 if early_min is not None else 6.0
            if _allow_reason in ("half_open_probe", "half_open_reenable", _s.BREAKER_HALF_OPEN, "env_fingerprint_changed"): cap = min(cap, 2.0)
            if eng_to is not None and eng_to >= 8.0: eff_to = min(float(timeout), cap)
        try:
            raw_res = _exec_engine(eng, eff_timeout=eff_to)
        except EffectDenied as denied:
            lat = int((_now() - t_eng) * 1000); outcome = classify_outcome(eng, [], lat, status_hint=_s.OUTCOME_SKIPPED_POLICY); outcome["detail"] = str(denied); return eng, [], outcome, lat
        except Exception as e:
            raw_res = make_error_outcome(eng, str(e), source=eng)
        normalized = normalize_engine_rows(eng, raw_res); res = normalized["items"] + normalized["errors"]; lat = int((_now() - t_eng) * 1000)
        for r in normalized["items"]: r.setdefault("_engine", eng); r.setdefault("_elapsed", lat / 1000.0)
        outcome = classify_outcome(eng, res, lat)
        if normalized["errors"]: outcome["errors"] = normalized["errors"]
        record_attempts(outcome, {"n": _attempt_counts.get(eng, 1)})
        _note = pop_failure_note(eng)
        _attr: dict[str, Any] | None = None
        if _note and outcome["status"] in (_s.OUTCOME_NO_RESULTS, _s.OUTCOME_ERROR, _s.OUTCOME_AUTH_FAILED):
            _text = f"{_note.get('reason', '')} {_note.get('detail', '')}".strip(); _note_cat = str(_note.get("category") or ""); _mapped = _NOTE_STATUS.get(_note_cat, _s.OUTCOME_ERROR)
            if _mapped == _s.OUTCOME_ERROR and (_note_cat == _s.FAILURE_NETWORK or classify_error_status(_text) == _s.OUTCOME_TIMEOUT): _mapped = _s.OUTCOME_TIMEOUT
            if not (_mapped == _s.OUTCOME_AUTH_FAILED and outcome["status"] != _s.OUTCOME_NO_RESULTS): outcome["status"] = _mapped
            outcome["detail"] = _text or outcome.get("detail")
        if _note and outcome["status"] != _s.OUTCOME_OK:
            if _note.get("status"): outcome["http_status"] = int(_note["status"])
            try:
                from engine_failure import from_note
                _attr = from_note(_note, eng)
            except ImportError:
                _attr = None
        goods = normalized["items"]; quota_batch.add(eng, bool(goods))
        if outcome["status"] == _s.OUTCOME_QUOTA_EXHAUSTED: note_quota_exhausted(eng, outcome.get("detail") or "")
        # 非引擎健康故障（查询超长 query_limit、本机调度预算耗尽 local_budget）不驱动熔断，
        # 不写负缓存/公共缓存，仍写 last_attribution 保留诊断自明性（见 engine_failure.non_engine_fault）。
        from engine_failure import non_engine_fault, _ACTIONS as _FAIL_ACTIONS
        _non_fault = non_engine_fault(_note, outcome, res)
        if _non_fault:
            outcome["non_engine_fault"] = _non_fault
            _reason = str((_note or {}).get("reason") or "") or ("budget-exhausted" if _non_fault == _s.FAILURE_LOCAL_BUDGET else "query-limit")
            _attr = {"category": _non_fault, "reason": _reason, "evidence": str(outcome.get("detail") or (_note or {}).get("detail") or "")[:200], "action": _FAIL_ACTIONS.get(_non_fault, ""), "confidence": "high", "engine_id": eng}
        if breaker is not None:
            st = outcome["status"]
            if st in _CONTRIBUTING_STATUS: breaker.record_success(eng); breaker.clear_negative(eng_neg_query, eng)
            elif st == _s.OUTCOME_QUOTA_EXHAUSTED or _non_fault: breaker.record_note(eng, _attr)
            elif st != _s.OUTCOME_SKIPPED_QUOTA:
                breaker.record_failure(eng, kind=_BREAKER_FAIL_KIND.get(st, _s.BREAKER_KIND_ERROR), attribution=_attr, query=retrieval_query)
                if not is_state_failure_outcome(outcome): breaker.set_negative(eng_neg_query, eng, status=st)
        if not _bypass_cache and not is_state_failure_outcome(outcome): attempt_cache_write(lambda: cache.set_engine(retrieval_query, eng, max_results, goods if goods else [], domain=domain, mode=mode, depth=depth, since=cache_since, until=cache_until, engine_domain=engine_domain, engine_sub_domain=engine_sub_domain, engine_params=engine_params, as_of=as_of, op_sig=eng_op_sig), context=f"dispatch.cache_set_engine({eng})")
        return eng, goods, outcome, lat
    def _ingest(eng: str, res: list, outcome: dict, lat: int) -> None:
        raw_results[eng] = res; engine_outcomes.append(outcome); engine_latency[eng] = lat; engine_done_ms[eng] = (_now() - _budget_base) * 1000.0
        if outcome["status"] in _CONTRIBUTING_STATUS: contributed_ms.append(engine_done_ms[eng])
    engine_done_ms: dict[str, float] = {}
    contributed_ms: list[float] = []
    abandoned_ms: list[float] = []
    stranded: list[tuple[str, dict[str, Any], Any]] = []
    first_result_at: float | None = None
    first_sufficient_at: float | None = None
    _now = time.monotonic if t0_mono is not None else time.time; _budget_base = t0_mono if t0_mono is not None else t0; early_stopped = False
    to_run = [e for e in engines if e not in _exhausted_marks] + [e for e in engines if e in _exhausted_marks]; allow_early = mode in ("fast", "auto", "budget") and depth != "deep"
    # 策略优先（fail-closed）：先校验全局策略，再按效果拒绝不允许的引擎，最后才做预算预检。
    # 这样：① 非法预设直接 fail-closed 抛 EffectDenied（不被吞成逐引擎 skipped-policy）；
    # ② 被策略禁止的付费引擎记为 skipped-policy，不会因预算也紧而被错标成 skipped-budget。
    _active_policy = current_policy()
    _plan_effect_row = effect_row(effect_of((_engine_specs or {}).get(e) or {}) for e in to_run)
    for _eng in list(to_run):
        try:
            check_effect(effect_of((_engine_specs or {}).get(_eng) or {}), op=f"engine:{_eng}", policy=_active_policy)
        except EffectDenied as _denied:
            to_run.remove(_eng)
            _ingest(_eng, [], {**classify_outcome(_eng, [], 0, _s.OUTCOME_SKIPPED_POLICY), "detail": str(_denied)}, 0)
    # 计划级预算预检（P2-lite）：对策略放行的引擎按剩余预算剔除付不起单次的付费引擎。
    # 拒绝可见（skipped-budget + 计划级 detail），不是静默消失；逐次 over_budget_error 仍保留作兜底。
    from budget import plan_budget_preflight
    _preflight = plan_budget_preflight(to_run, _engine_specs)
    for _eng, _note_txt in (_preflight.get("notes") or {}).items():
        sys.stderr.write(f"[dispatch] budget preflight note ({_eng}): {_note_txt}\n")
    for _eng, _why in (_preflight.get("drop") or {}).items():
        if _eng in to_run:
            to_run.remove(_eng)
            _ingest(_eng, [], {**classify_outcome(_eng, [], 0, _s.OUTCOME_SKIPPED_BUDGET), "detail": _why}, 0)
    budget_s = {"fast": fast_budget_s, "auto": auto_budget_s, "budget": auto_budget_s}.get(mode)
    if budget_s is None and mode == "deep" and deep_budget_s: budget_s = deep_budget_s
    _deadline = _budget_base + (budget_s if budget_s is not None else float("inf")); early_min = decision.get("early_stop_min_results"); no_early = bool(decision.get("no_early_stop", False))
    # 把调度总截止时间同步进线程本地预算：工作线程经 propagate 继承后，
    # engines.search 内的 bind_budget 只会收紧不重置，退避睡眠与请求超时
    # 夹到调度剩余时间（此前每次尝试从零起算，墙钟可超过总量预算）。
    _sched_deadline_mono = (_budget_base + budget_s) if (budget_s is not None and t0_mono is not None) else None
    def _cumulative_stop(eng: str, goods: list[dict[str, Any]]) -> bool: return (not no_early) and cumulative_sufficient(raw_results, mode=mode, min_results=early_min, query=query, domain=(decision or {}).get("domain"))
    def _daemon_start(eng: str, done_evt: threading.Event | None = None):
        holder: dict[str, Any] = {"t0": _now()}
        def _work() -> None:
            try:
                holder["r"] = _run_one(eng)
            except EffectDenied as denied:
                outcome = classify_outcome(eng, [], 0, status_hint=_s.OUTCOME_SKIPPED_POLICY); outcome["detail"] = str(denied); holder["r"] = (eng, [], outcome, 0)
            except Exception as exc:
                normalized = make_error_outcome(eng, str(exc), source=eng)
                outcome = classify_outcome(eng, normalized["errors"], 0); outcome["errors"] = normalized["errors"]; holder["r"] = (eng, normalized["items"], outcome, 0)
            finally:
                if done_evt is not None: done_evt.set()
        _target = _work
        if _sched_deadline_mono is not None:
            from engine_budget import bind_budget as _bind_sched
            def _work_bounded() -> None:
                _remain_s = _sched_deadline_mono - time.monotonic()
                with _bind_sched(max(_remain_s, 0.01)):
                    _work()
            _target = _budget_propagate(_work_bounded)
        t = threading.Thread(target=_target, daemon=True); t.start(); return holder, t
    def _ingest_holder(holder: dict[str, Any]) -> None:
        r = holder.get("r")
        if r: _ingest(r[0], r[1], r[2], r[3])
    def _holder_goods(holder: dict[str, Any]) -> list[dict[str, Any]]:
        r = holder.get("r")
        if not r: return []
        return [x for x in r[1] if isinstance(x, dict) and "error" not in x]
    def _settle_pending(pending: list[tuple[dict[str, Any], Any, str]], *, status: str) -> None:
        for holder, th, eng in pending:
            lat_ms = int((_now() - holder.get("t0", _now())) * 1000)
            if th.is_alive():
                if status == _s.OUTCOME_CANCELLED: abandoned_ms.append(lat_ms); stranded.append((eng, holder, _now)); _ingest(eng, [], classify_outcome(eng, [], lat_ms, _s.OUTCOME_CANCELLED), lat_ms)
                else:
                    normalized = make_error_outcome(eng, _s.OUTCOME_TIMEOUT, source=eng)
                    outcome = classify_outcome(eng, normalized["errors"], lat_ms, _s.OUTCOME_TIMEOUT); outcome["errors"] = normalized["errors"]; _ingest(eng, normalized["items"], outcome, lat_ms)
            else:
                _ingest_holder(holder)
    def _run_engines_bounded(engs: list[str], wait_s: float, stop: Callable[[str, list[dict[str, Any]]], bool] | None = None, stagger_s: float = 0.0, start_before_s: float | None = None, tail_grace_s: float = 0.0, max_concurrency_cap: int | None = None) -> bool:
        if not engs: return False
        nonlocal first_result_at, first_sufficient_at
        _weather_leader_floor: list[float | None] = [None]
        queue = list(engs)
        pending: list[tuple[dict[str, Any], Any, str]] = []
        deadline = _now() + max(0.0, wait_s); gate = None if start_before_s is None else _now() + max(0.0, start_before_s)
        last_start: float | None = None
        done_evt = threading.Event(); max_concurrency = _max_parallel_engines(depth=depth)
        if max_concurrency_cap is not None: max_concurrency = min(max_concurrency, max(1, int(max_concurrency_cap)))
        while (queue or pending) and _now() < deadline:
            done_evt.clear(); started = False
            while queue and len(pending) < max_concurrency:
                if gate is not None and _now() >= gate:
                    break  # 预算耗尽：不再起新引擎（既有 fast 契约）
                if (pending and stagger_s > 0.0 and last_start is not None and (_now() - last_start) < stagger_s):
                    break  # 起步节流：等满 stagger 再补发（串行路径的对冲）
                eng = queue.pop(0); holder, th = _daemon_start(eng, done_evt); pending.append((holder, th, eng)); last_start = _now(); started = True
            progressed = False
            for item in list(pending):
                holder, th, eng = item
                if th.is_alive(): continue
                _ingest_holder(holder); pending.remove(item); progressed = True; goods = _holder_goods(holder)
                if goods and first_result_at is None: first_result_at = _now()
                # 结构化领队地板（仅天气域）：全局首位为已注册结构化源且仍在飞时，
                # 截止不得早于其起跑+单引擎预算。只认全局首位（to_run[0]）与天气域
                # （decision.domain）：wave2 的 engs[0] 不是领队、其余域维持原早停，
                # 避免通用查询被本保护拖慢（tail_completion 合成用例即为反例）。
                # 地板值在首见领队时按起跑时刻一次算定并缓存，轮询中不重算——
                # get_engines() 全表加载在热循环里会吃掉早停窗口（实测每次 ingest
                # 调用全表 ~0.3s，足够把 1.0s 的 fast_primary 拖过截止）。
                _leader_floor = None
                if to_run and (decision or {}).get("domain") == "weather_query":
                    _lh = next((h for h, _, pe in pending if pe == to_run[0]), None)
                    if _lh is not None:
                        if _weather_leader_floor[0] is None:
                            try:
                                from engine_families import family_of as _fam_of
                                from config import get_engines as _get_engs
                                _specs_all = _get_engs() or {}
                                _leader_spec = _specs_all.get(to_run[0])
                                if isinstance(_leader_spec, dict) and _fam_of(to_run[0], _leader_spec) in ("structured_card", "finance_market", "misc_vertical"):
                                    _weather_leader_floor[0] = float((_lh or {}).get("t0") or _now()) + float(_budget_cfg or 10.0)
                            except Exception:
                                _weather_leader_floor[0] = float((_lh or {}).get("t0") or _now()) + float(_budget_cfg or 10.0)
                        _leader_floor = _weather_leader_floor[0]
                if stop is not None and stop(eng, goods):
                    # 结构化领队未归不可取消：次引擎的「足量」不能取消领队——实测泰语
                    # 天气 open_meteo 领队、byted 次引擎先回，取消使天气行全丢。
                    # 通用领队维持原早停，避免拖慢全体。
                    if _leader_floor is not None:
                        deadline = max(deadline, min(_leader_floor, _deadline))
                        continue
                    first_sufficient_at = _now(); _settle_pending(pending, status=_s.OUTCOME_CANCELLED); return True
                if goods and tail_grace_s > 0.0:
                    deadline = min(deadline, _now() + max(0.0, tail_grace_s))
                    # tail 宽限的 min 收缩不得跌破领队地板：否则 race_wait 的长窗口
                    # 会被次引擎首批结果收回到 ~2.4s，领队线程 2.83s 归队仍被误判
                    # timeout（2026-12-22 泰语天气实测链）。
                    if _leader_floor is not None:
                        deadline = max(deadline, min(_leader_floor, _deadline))
            if not progressed and not started:
                if not pending:
                    break  # 队列里还有引擎，但起步闸门已关：没有下一步了
                remain = deadline - _now(); wait_step = min(0.02, remain / 10) if remain > 0 else 0.005
                if queue and stagger_s > 0.0 and last_start is not None: stagger_rem = max(0.0, stagger_s - (_now() - last_start)); wait_step = min(wait_step, stagger_rem)
                done_evt.wait(max(0.0, wait_step))
        _settle_pending(pending, status=_s.OUTCOME_TIMEOUT); return False
    if mode == "fast" and not os.environ.get("ARGO_STRAGGLER_GRACE_S") and straggler_grace_s == 1.5: straggler_grace_s = 0.5
    # fast 档默认串行错峰窗（0.8s）在首位慢/限流时会造成 fast 反慢于并发的 auto/deep：
    # 收紧至 0.35s（与上方 straggler_grace_s 同规，显式 ARGO_SERIAL_STAGGER_S 或非默认值不变），
    # 快首位仍只付 1 次调用，慢首位提早 450ms 启动对冲次席。
    if mode == "fast" and not os.environ.get("ARGO_SERIAL_STAGGER_S") and serial_stagger_s == 0.8: serial_stagger_s = 0.35
    if parallel and to_run and allow_early and len(to_run) > 1:
        grace = max(0.3, min(primary_grace_s, net_timeout * 0.25)); grace = _adaptive_grace(to_run[0], grace)
        if _now() + grace > _deadline: grace = max(0.0, _deadline - _now())
        def _wave1_stop(eng: str, goods: list[dict[str, Any]]) -> bool:
            if no_early or not goods: return False
            from stop_control import search_decision
            if search_decision(goods, mode=mode, min_results=early_min, query=query, domain=(decision or {}).get("domain")).action == "stop": return True
            return cumulative_sufficient(raw_results, mode=mode, min_results=early_min, query=query, domain=(decision or {}).get("domain"))
        race_wait = grace + min(net_timeout + 2, max(0.1, _deadline - _now() - grace))
        # no_early（域声明不早停，如 social）时尾部宽限不适用：它按「已有交付即可
        # 收尾」设计，套在 no_early 上会在第二个源返回后截断第一个，直接违背
        # 域名契约。2026-12 全量回归实测：slow primary 永远收不到。
        if _run_engines_bounded(to_run[:2], race_wait, stop=None if no_early else _wave1_stop, stagger_s=grace, tail_grace_s=0.0 if no_early else straggler_grace_s): early_stopped = True
        rest = to_run[2:]
        if (not early_stopped and rest and not (budget_s is not None and _now() >= _deadline)):
            w2_wait = min(net_timeout + 2, max(0.1, _deadline - _now()))
            if _run_engines_bounded(rest, w2_wait, stop=_cumulative_stop, tail_grace_s=0.0 if no_early else straggler_grace_s): early_stopped = True
    elif parallel and to_run:
        _wait = net_timeout + 2
        if budget_s is not None: _wait = min(_wait, max(0.1, _deadline - _now()))
        if no_early:
            _run_engines_bounded(to_run, _wait, tail_grace_s=0.0)
        else:
            _run_engines_bounded(to_run, _wait, tail_grace_s=straggler_grace_s)
    else:
        if to_run:
            def _serial_stop(eng: str, goods: list[dict[str, Any]]) -> bool:
                if not allow_early or no_early or not goods: return False
                from stop_control import search_decision
                if search_decision(goods, mode=mode, min_results=early_min, query=query, domain=(decision or {}).get("domain")).action == "stop": return True
                return early_min is None and query_coverage_ok(goods, query)
            stagger = max(0.0, serial_stagger_s)
            if stagger <= primary_grace_s: stagger = _adaptive_grace(to_run[0], stagger)
            _serial_wait = (len(to_run) - 1) * stagger + _budget_cfg; _start_before = max(0.0, _deadline - _now()) if budget_s is not None else None
            if _run_engines_bounded(to_run, _serial_wait, stop=_serial_stop if allow_early else None, stagger_s=stagger, start_before_s=_start_before, tail_grace_s=0.0 if no_early else straggler_grace_s, max_concurrency_cap=_DEFAULT_MAX_PARALLEL): early_stopped = True
    budget_total_ms = int(budget_s * 1000) if budget_s is not None else None; wall_ms = int((_now() - _budget_base) * 1000)
    _acc = summarize_dispatch(wall_ms=wall_ms, contributed_ms=contributed_ms, first_result_at=first_result_at, first_sufficient_at=first_sufficient_at, base=_budget_base, abandoned_ms=abandoned_ms)
    return DispatchResult(raw_results, engine_outcomes, engine_latency, _acc["abandoned_engine_ms"], early_stopped, _run_one, _ingest, budget_used_ms=wall_ms, budget_total_ms=budget_total_ms, useful_ms=_acc["useful_ms"], first_sufficient_ms=_acc["first_sufficient_ms"], tail_wait_ms=_acc["tail_wait_ms"], abandoned_engine_ms=_acc["abandoned_engine_ms"], stranded=stranded, effect_row=_plan_effect_row)
