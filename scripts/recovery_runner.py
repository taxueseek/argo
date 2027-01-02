#!/usr/bin/env python3
"""recovery_runner.py — 搜索主管线错误恢复执行器与 L3 策略。"""
from __future__ import annotations
import sys
from typing import Any
from bounded_run import run_bounded
from except_sets import OPT_IMPORT, SHAPE_BENIGN
from search_rank import deduplicate_by_url
def run_pipeline_recovery(
    *,
    query: str,
    merged: list[dict[str, Any]],
    raw_results: dict[str, list],
    decision: dict[str, Any],
    engines: list[str],
    available_engines_fn: Any,
    max_results: int,
    max_rec_level: str | None,
    echo_triggered: bool,
    primary_grace_s: float,
    timeout: float,
    depth: str,
    mode: str,
    since_iso: str | None,
    until_iso: str | None,
    skip_cache: bool,
    quota_batch: Any,
    engine_search_fn: Any,
    emit_usage_fn: Any = None,
    recovery_engines_set: set[str] | None = None,
    engine_domain_extra: dict[str, Any] | None = None,
    l0_early_stopped: bool = False,
    l0_run_one: Any = None,
    l0_ingest: Any = None,
    l0_budget_used_ms: int | None = None,
    l0_stranded: frozenset[str] | set[str] = frozenset(),
    deterministic_engines: frozenset[str] | set[str] | None = None,
    recovery_deadline_s: float | None = None,
    tried_engines: frozenset[str] | set[str] | None = None,
    tried_query: str | None = None,
    exclude_terms: list[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """执行恢复链（L0 补跑同域 / L1 放宽 / L2 变体 / L3 换引擎）：有界并发对冲跑候选引擎并复检壳。"""
    # 请求时间窗与主管线走同一个归一化入口：since_iso / until_iso 既是下推给引擎的参数，
    # 也是恢复结果的过滤边界，不另设一套时间戳入参（漏传即静默不过滤）。无窗时两者皆 None。
    from time_utils import normalize_time_window
    _, _, since_ts, until_ts = normalize_time_window(since_iso, until_iso)
    def _keep_in_scope(rows: list[dict[str, Any]], *, q: str) -> list[dict[str, Any]]:
        """站点、否定词与时间窗是召回边界：恢复结果先过请求侧过滤再算「恢复成功」。

        不过滤的话，超窗或站外的条目会被记成恢复成功，随后在交付前被清零——调用方看到
        recovered=True 却拿到 0 条或过期条目（2026-12-26 实测：2024 年的条目在
        2026-12 的时间窗里被当作恢复成功返回）。"""
        ops = (engine_domain_extra or {}).get("operators")
        ops = ops if isinstance(ops, dict) else {}
        has_phrase = '"' in str(q or "") or "“" in str(q or "")
        has_boundary = bool(ops.get("sites") or ops.get("exclude_sites") or ops.get("exclude_terms")
                            or ops.get("filetypes") or ops.get("intitles") or ops.get("inurls")
                            or exclude_terms or has_phrase or since_ts is not None or until_ts is not None)
        from pipeline_stages import apply_request_filters, apply_result_guards
        if has_boundary:
            try:
                rows = apply_request_filters(
                    rows, query=q, operators=ops, exclude_terms=exclude_terms,
                    since_ts=since_ts, until_ts=until_ts,
                )[0]
            except OPT_IMPORT + SHAPE_BENIGN as e:
                # 过滤器自身出错不吞恢复结果（恢复链尽力而为）；交付前主管线还有站点/时间窗兜底。
                sys.stderr.write(f"[recovery] 恢复结果过滤跳过（{type(e).__name__}）\n")
        try:
            return apply_result_guards(rows, decision=decision)
        except OPT_IMPORT + SHAPE_BENIGN as e:
            sys.stderr.write(f"[recovery] 恢复结果质量闸跳过（{type(e).__name__}）\n")
            return rows
    recovery_info = None
    if not merged and l0_early_stopped and l0_run_one is not None:
        try:
            import time as _time
            from recovery_l0 import maybe_retry_skipped
            try:
                _l0_rem = max(0.0, float(timeout or 0) - float(l0_budget_used_ms or 0) / 1000.0)
                if recovery_deadline_s is not None:
                    _l0_rem = min(_l0_rem, max(0.0, float(recovery_deadline_s)))
                _l0_deadline = _time.monotonic() + _l0_rem
            except (TypeError, ValueError):
                _l0_deadline = None
            l0_merged, l0_info = maybe_retry_skipped(True, [e for e in engines if e not in l0_stranded], raw_results, available_engines_fn, query, l0_run_one, l0_ingest, max_results, emit_usage_fn, deadline=_l0_deadline)
        except SHAPE_BENIGN:
            l0_merged, l0_info = [], None
        if l0_merged and l0_info:
            l0_merged = _keep_in_scope(l0_merged, q=query)  # 补跑结果没走 run_filter_chain
            if l0_merged: return l0_merged, l0_info
    try:
        from recovery import run_recovery
        tried = list(raw_results.keys()) or list(engines); fallback_engines = decision.get("engines_fallback") or []
        import engine_states
        rec_level = max_rec_level; l3_tier = engine_states.recovery_level_tier(engine_states.RECOVERY_LEVEL_L3) or 2; cur_tier = engine_states.recovery_level_tier(rec_level) if rec_level else None
        # 收窄后的 engines_fallback 只含域声明成员（route.py 域分支），非空即允许
        # 在声明池内升 L3 换引擎；旧全集回退已拆除，不再因「声明存在」恒升 L3。
        if echo_triggered: rec_level = engine_states.RECOVERY_LEVEL_L3
        elif fallback_engines and decision.get("domain") not in (None, "", "general", "general_search") \
                and (cur_tier is None or cur_tier < l3_tier):
            rec_level = engine_states.RECOVERY_LEVEL_L3
        try:
            enabled_set = set(available_engines_fn(routable_only=True))
        except TypeError:
            try:
                enabled_set = set(available_engines_fn())
            except Exception:
                enabled_set = None
        except Exception:
            enabled_set = None
        dk = engine_domain_extra or {}
        _det = set(deterministic_engines or ())
        # 恢复链墙钟闸：主管线已用掉 l0_budget_used_ms，本轮总预算封顶时
        # 恢复只剩剩余量；无封顶（deep 等）时给 per-call timeout 上限内的量。
        # 此前恢复每次尝试从零起算 timeout=8，挂起引擎在恢复链再睡满一轮，
        # 墙钟突破单引擎预算（2026-12-18 修复预算组 4 条）。
        import time as _rtime
        _rec_start = _rtime.monotonic()
        if recovery_deadline_s is not None:
            _rec_budget_s = float(recovery_deadline_s)
        else:
            _rec_budget_s = float(timeout or 0) + 1.0
        _tried = set(tried_engines or ())
        _tried_q = query if tried_query is None else tried_query
        def _fire(eng: str, rq: str = query) -> list[dict[str, Any]]:
            # 已试引擎 + 原查询 = 同一次请求重打（2026-12-18）：恢复链的价值是
            # 换查询或换引擎， identical 重打只烧调用并突破墙钟预算。
            # 确定性失败同理：配额/鉴权/反爬已在主调度判过，identical 重打无新信息。
            if eng in _tried and rq == _tried_q: return []
            if eng in _det and rq == query: return []
            _remain_s = _rec_budget_s - (_rtime.monotonic() - _rec_start)
            if _remain_s < 0.2: return []
            _failed = False
            try:
                res = engine_search_fn(rq, eng, n=max_results, timeout=min(float(timeout or 0) or _remain_s, _remain_s), depth=depth, mode=mode, since=since_iso, until=until_iso, skip_cache=skip_cache, **dk)
            except Exception as e:
                sys.stderr.write(f"[recovery] 恢复链异常（{type(e).__name__}）: {e}\n")
                res = []; _failed = True
            _has_error_row = any(isinstance(r, dict) and "error" in r for r in (res or []))
            if recovery_engines_set is not None and not _failed and not _has_error_row:
                recovery_engines_set.add(eng)
            goods = [r for r in (res or []) if isinstance(r, dict) and "error" not in r]
            goods = _keep_in_scope(goods, q=rq)
            quota_batch.add(eng, bool(goods))
            if goods:
                for r in goods: r.setdefault("_engine", eng); r.setdefault("_recovered", True)
                try:
                    from postprocess_signals import drop_echo_items as _drop_echo
                    goods = _drop_echo(goods, query)
                except OPT_IMPORT + SHAPE_BENIGN:
                    pass
            return goods
        def _recovery_executor(rq: str, rengines: list[str]) -> list[dict[str, Any]]:
            if len(rengines) <= 1: return _fire(rengines[0], rq) if rengines else []
            grace = max(0.0, float(primary_grace_s or 0.0))
            _rem = max(0.2, _rec_budget_s - (_rtime.monotonic() - _rec_start))
            wait_s = min(grace * (len(rengines) - 1) + max(1.0, float(timeout)) + 1.0, _rem)
            def _enough(finished: list[tuple[str, Any]]) -> bool: return any(isinstance(v, list) and v for _i, v in finished)
            finished, _unfinished = run_bounded(rengines, lambda eng: _fire(eng, rq), wait_s, max_workers=3, enough=_enough, stagger_s=grace)
            for _item, value in finished:
                if isinstance(value, list) and value: return value
            return []
        try:
            from circuit_breaker import get_breaker
            _rec_breaker = get_breaker()
        except OPT_IMPORT + SHAPE_BENIGN + (OSError, RuntimeError):
            _rec_breaker = None
        rec_results, rec_result = run_recovery(query, tried, _recovery_executor, engines_fallback=fallback_engines, enabled=enabled_set, mode=mode, max_level=rec_level, breaker=_rec_breaker); recovery_info = rec_result.to_dict()
        if emit_usage_fn is not None and recovery_info.get("steps_tried"):
            try:
                _steps = recovery_info.get("steps_tried") or []
                emit_usage_fn("recovery", {"query": (query[:60] if query else query), "triggered": recovery_info.get("triggered"), "recovered": recovery_info.get("recovered"), "level_used": recovery_info.get("level_used"), "strategy_used": recovery_info.get("strategy_used"), "steps_tried": len(_steps), "engines_tried": sorted({str(e) for s in _steps if isinstance(s, dict) for e in (s.get("engines") or [])})[:8], "final_query": (recovery_info.get("final_query") or "")[:60], "note": recovery_info.get("note", "")})
            except SHAPE_BENIGN:
                pass
        if rec_results:
            try:
                from recovery_l0 import finalize_l3_results
                merged = finalize_l3_results(rec_results, max_results)
            except ImportError:
                merged = deduplicate_by_url(rec_results)[:max_results]
            rec_by_eng: dict[str, list] = {}
            for r in merged:
                eng = r.get("_engine") or r.get("source") or ""
                if eng: r.setdefault("consensus_engines", [eng]); rec_by_eng.setdefault(eng, []).append(r)
            for eng_name, lst in rec_by_eng.items(): raw_results.setdefault(eng_name, lst)
    except ImportError:
        pass
    except Exception as e:
        sys.stderr.write(f"[recovery] 错误恢复跳过: {type(e).__name__}\n")
    return merged, recovery_info
