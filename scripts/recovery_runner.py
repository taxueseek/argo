#!/usr/bin/env python3
"""recovery_runner.py — 搜索主管线错误恢复执行器与 L3 策略。

拆分自 search_pipeline.py：将零结果/异常退化恢复链与有界并发对冲执行器从主管线剥离。
"""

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
    # L0 入参（2026-12-05 接回）：early-stop 误判后补跑被跳过的同域引擎所需的
    # 调度闭包与预算账。不传 l0_run_one 即跳过 L0，行为与接回前逐位一致。
    l0_early_stopped: bool = False,
    l0_run_one: Any = None,
    l0_ingest: Any = None,
    l0_budget_used_ms: int | None = None,
    l0_stranded: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """执行恢复链（L0 补跑同域 / L1 放宽 / L2 变体 / L3 换引擎）：有界并发对冲跑候选引擎并复检壳。

    L0 排在最前：同域引擎比 L3 换跨域引擎更可能交付本域结果。这段调用在
    c9362c2 抽离本执行器时被带丢，L0 自 2026-10-22 起生产零调用（恢复流
    472 条里没有一条 L0）。死线 = 用户声明的整体超时扣掉 dispatch 已耗
    墙钟，补跑不得把总时长推出用户预算；仍在后台跑的 stranded 引擎不重发，
    交给 tail_completion 收割进缓存。
    """
    recovery_info = None
    if not merged and l0_early_stopped and l0_run_one is not None:
        try:
            import time as _time
            from recovery_l0 import maybe_retry_skipped
            try:
                _l0_deadline = _time.monotonic() + max(
                    0.0, float(timeout or 0)
                    - float(l0_budget_used_ms or 0) / 1000.0)
            except (TypeError, ValueError):
                _l0_deadline = None
            l0_merged, l0_info = maybe_retry_skipped(
                True,
                [e for e in engines if e not in l0_stranded],
                raw_results, available_engines_fn, query,
                l0_run_one, l0_ingest, max_results, emit_usage_fn,
                deadline=_l0_deadline)
        except SHAPE_BENIGN:
            l0_merged, l0_info = [], None
        if l0_merged and l0_info:
            return l0_merged, l0_info
    try:
        from recovery import run_recovery
        tried = list(raw_results.keys()) or list(engines)
        fallback_engines = decision.get("engines_fallback") or []

        import engine_states
        rec_level = max_rec_level
        l3_tier = engine_states.recovery_level_tier(engine_states.RECOVERY_LEVEL_L3) or 2
        cur_tier = engine_states.recovery_level_tier(rec_level) if rec_level else None
        if echo_triggered:
            rec_level = engine_states.RECOVERY_LEVEL_L3
        elif fallback_engines and decision.get("domain") not in (
                None, "", "general", "general_search") \
                and (cur_tier is None or cur_tier < l3_tier):
            rec_level = engine_states.RECOVERY_LEVEL_L3

        # routable_only=True：只要「当前可路由」的源。全量名单里含熔断、禁用、
        # 缺密钥的引擎，让它们进 L3 候选等于白跑一次注定失败的调用。
        # 旧调用方可能不收参数（历史 TypeError 陷阱）：单独兜 TypeError，
        # 回退全量而不是整个恢复链不跑。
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

        def _fire(eng: str, rq: str = query) -> list[dict[str, Any]]:
            if recovery_engines_set is not None:
                recovery_engines_set.add(eng)
            try:
                res = engine_search_fn(
                    rq, eng, n=max_results,
                    timeout=timeout, depth=depth, mode=mode,
                    since=since_iso, until=until_iso,
                    skip_cache=skip_cache, **dk,
                )
            except Exception as e:
                sys.stderr.write(f"[recovery] 恢复链异常（{type(e).__name__}）: {e}\n")
                res = []
            goods = [r for r in (res or []) if isinstance(r, dict) and "error" not in r]
            quota_batch.add(eng, bool(goods))
            if goods:
                for r in goods:
                    r.setdefault("_engine", eng)
                    r.setdefault("_recovered", True)
                try:
                    from postprocess_signals import drop_echo_items as _drop_echo
                    goods = _drop_echo(goods, query)
                except OPT_IMPORT + SHAPE_BENIGN:
                    pass
            return goods

        def _recovery_executor(rq: str, rengines: list[str]) -> list[dict[str, Any]]:
            if len(rengines) <= 1:
                return _fire(rengines[0], rq) if rengines else []
            grace = max(0.0, float(primary_grace_s or 0.0))
            wait_s = grace * (len(rengines) - 1) + max(1.0, float(timeout)) + 1.0

            def _enough(finished: list[tuple[str, Any]]) -> bool:
                return any(isinstance(v, list) and v for _i, v in finished)

            finished, _unfinished = run_bounded(
                rengines, lambda eng: _fire(eng, rq), wait_s, max_workers=3,
                enough=_enough, stagger_s=grace,
            )
            for _item, value in finished:
                if isinstance(value, list) and value:
                    return value
            return []

        try:
            from circuit_breaker import get_breaker
            _rec_breaker = get_breaker()
        except OPT_IMPORT + SHAPE_BENIGN + (OSError, RuntimeError):
            _rec_breaker = None

        rec_results, rec_result = run_recovery(
            query, tried, _recovery_executor,
            engines_fallback=fallback_engines, enabled=enabled_set, mode=mode,
            max_level=rec_level, breaker=_rec_breaker,
        )
        recovery_info = rec_result.to_dict()

        if emit_usage_fn is not None and recovery_info.get("steps_tried"):
            try:
                _steps = recovery_info.get("steps_tried") or []
                emit_usage_fn("recovery", {
                    "query": (query[:60] if query else query),
                    "triggered": recovery_info.get("triggered"),
                    "recovered": recovery_info.get("recovered"),
                    "level_used": recovery_info.get("level_used"),
                    "strategy_used": recovery_info.get("strategy_used"),
                    "steps_tried": len(_steps),
                    # 恢复链试过谁：此前 switch_engine 全部匿名，恢复质量
                    # 无法归因（2026-11-18 可观测性审计盲区修复）
                    "engines_tried": sorted({
                        str(e) for s in _steps if isinstance(s, dict)
                        for e in (s.get("engines") or [])
                    })[:8],
                    "final_query": (recovery_info.get("final_query") or "")[:60],
                    "note": recovery_info.get("note", ""),
                })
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
                if eng:
                    r.setdefault("consensus_engines", [eng])
                    rec_by_eng.setdefault(eng, []).append(r)
            for eng_name, lst in rec_by_eng.items():
                raw_results.setdefault(eng_name, lst)

    except ImportError:
        pass
    except Exception as e:
        sys.stderr.write(f"[recovery] 错误恢复跳过: {type(e).__name__}\n")

    return merged, recovery_info
