"""tail_completion.py — 早停后台补全：慢源交付从「丢弃」变「补齐」。"""
from __future__ import annotations
import atexit, os, threading
_LOCK = threading.Lock()
_JOBS: list[dict] = []
_WORKER: threading.Thread | None = None
_ATEXIT_REGISTERED = False
_STATS = {"salvaged": 0, "expired": 0, "recorded": 0}
_DAEMON_MODE = False
_POLL_INTERVAL_S = 0.05
def set_daemon_mode(enabled: bool = True) -> None:
    """标记当前进程为常驻 Daemon（仅 Daemon 退出时阻塞等后台收割，冷 CLI 不阻塞）。"""
    global _DAEMON_MODE
    _DAEMON_MODE = bool(enabled)
def grace_seconds() -> float:
    """收割宽限（ARGO_TAIL_COMPLETE_S，默认 3.0；<=0 禁用）。"""
    try:
        return float(os.environ.get("ARGO_TAIL_COMPLETE_S", "3.0") or 3.0)
    except ValueError:
        return 3.0
def _should_wait_on_exit() -> bool:
    """仅常驻 Daemon 退出时等待后台收割；冷 CLI 退出不阻塞，避免吐回早停省下的延迟。"""
    return _DAEMON_MODE
def _on_process_exit() -> None:
    """进程退出钩子：仅常驻 Daemon 阻塞收尾，冷 CLI 立即返回以保留早停延迟收益。"""
    if _should_wait_on_exit():
        wait_for_completion()
def hand_off(stranded, *, query, cache_engine_key, max_results, domain, mode, depth, decision, skip_cache=False, cache_instance=None, since_ts=None, until_ts=None, exclude_terms=None) -> None:
    """把早停弃置的引擎交给后台收割。"""
    grace = grace_seconds()
    if grace <= 0 or not stranded: return
    global _ATEXIT_REGISTERED
    with _LOCK:
        if not _ATEXIT_REGISTERED: atexit.register(_on_process_exit); _ATEXIT_REGISTERED = True
        _JOBS.append({"stranded": list(stranded), "deadline": _now_wall() + grace, "query": query, "cache_engine_key": cache_engine_key, "max_results": max_results, "domain": domain, "mode": mode, "depth": depth, "decision": decision or {}, "skip_cache": bool(skip_cache) or cache_instance is None, "cache": cache_instance, "since_ts": since_ts, "until_ts": until_ts, "exclude_terms": list(exclude_terms or [])})
        _start_worker_locked()
def wait_for_completion(timeout_s: float | None = None) -> None:
    """等收割线程收尾（atexit 出口 / 测试用）。宽限耗尽即返回，不无限等。"""
    t = _WORKER
    if t is not None and t.is_alive(): budget = timeout_s if timeout_s is not None else grace_seconds() + 0.5; t.join(timeout=budget)
def stats() -> dict:
    """收割计数（可观测口，供诊断；不改任何行为）。"""
    with _LOCK: return dict(_STATS)
def _now_wall() -> float:
    import time
    return time.time()
def _start_worker_locked() -> None:
    global _WORKER
    if _WORKER is not None and _WORKER.is_alive(): return
    _WORKER = threading.Thread(target=_worker, daemon=True, name="argo-tail-completion"); _WORKER.start()
def _worker() -> None:
    global _WORKER
    import time
    while True:
        with _LOCK:
            if not _JOBS:
                # 持锁清空 _WORKER 再退出，消除「旧线程未死但已离队」时新 hand_off 误以为存活而孤立任务的竞态。
                _WORKER = None
                return
            job = _JOBS.pop(0)
        for eng, holder, now_fn in job["stranded"]:
            remaining = job["deadline"] - _now_wall()
            while holder.get("r") is None and remaining > 0: time.sleep(min(_POLL_INTERVAL_S, remaining)); remaining = job["deadline"] - _now_wall()
            res = (holder.get("r") or (None,))[1] if holder.get("r") else None
            if res is None:
                with _LOCK: _STATS["expired"] += 1
                continue
            goods = [r for r in (res or []) if isinstance(r, dict) and "error" not in r]
            with _LOCK: _STATS["salvaged"] += 1
            # 先过请求边界（站点、短语、否定词、时间窗）再记学习器与合并缓存：越界迟到结果
            # 不是「这个引擎成功了」，此前先记 success=True 再过滤、且 skip_cache 时完全不过滤，
            # 与恢复链「先过召回边界再判成败」口径不一致。
            goods = _filter_goods(goods, job)
            try:
                _record_adaptive(eng, goods, holder, now_fn, job)
            except Exception:
                pass
            if not job["skip_cache"] and goods:
                try:
                    _merge_into_cache(eng, goods, job)
                except Exception:
                    pass
def _filter_goods(goods, job) -> list:
    """按请求边界与结果质量闸过滤迟到结果；与主流水线、恢复链共用同一套边界。"""
    from pipeline_stages import apply_request_filters, apply_result_guards
    ops = (job.get("decision") or {}).get("operators") or {}
    filtered, _ = apply_request_filters(
        goods,
        query=str(job.get("query") or ""),
        operators=ops if isinstance(ops, dict) else None,
        exclude_terms=job.get("exclude_terms") or None,
        since_ts=job.get("since_ts"),
        until_ts=job.get("until_ts"),
    )
    return apply_result_guards(filtered, decision=job.get("decision"))
def _record_adaptive(eng, goods, holder, now_fn, job) -> None:
    from adaptive import get_learner, scenario_of
    from query_signals import result_relevance
    success = bool(goods)
    rec = holder.get("r")
    lat_ms = 0.0
    if isinstance(rec, tuple) and len(rec) >= 4 and isinstance(rec[3], (int, float)) and rec[3] > 0:
        lat_ms = float(rec[3])
    else:
        try:
            lat_ms = float((now_fn() - holder.get("t0", now_fn())) * 1000.0)
        except (TypeError, ValueError):
            lat_ms = 0.0
    cost = 0.0
    try:
        from config import load_config
        spec = (load_config().get("engines") or {}).get(eng) or {}
        cost = float(spec.get("cost_per_call") or 0.0)
    except (ImportError, OSError, ValueError, TypeError, KeyError):
        cost = 0.0
    quality = None
    if success:
        try:
            quality = result_relevance(job["query"], goods)
        except (ValueError, TypeError, ZeroDivisionError):
            quality = None
    with _LOCK: _STATS["recorded"] += 1
    get_learner().record(eng, success=success, latency_ms=max(0.0, lat_ms), cost=cost, empty=not success, quality=quality, **scenario_of(job["decision"]))
def _canonical_url_key(url: object) -> str:
    s = str(url or "").strip()
    if not s: return ""
    try:
        from url_norm import canonicalize_url
        return canonicalize_url(s) or s
    except (ImportError, ValueError, TypeError):
        return s.rstrip("/").lower()
def _merge_into_cache(eng, goods, job) -> None:
    """把迟到结果并入缓存；入口再过一次 _filter_goods 守住直接调用方的请求边界（幂等）。"""
    from query_signals import result_relevance
    goods = _filter_goods(goods, job)
    if not goods: return
    cache = job["cache"]; cur = cache.get(job["query"], job["cache_engine_key"], job["max_results"], domain=job["domain"], mode=job["mode"], depth=job["depth"])
    if not cur or not isinstance(cur.get("results"), list): return
    existing_scores = [float(r["score"]) for r in cur["results"] if isinstance(r, dict) and isinstance(r.get("score"), (int, float))]
    # 迟到单源的结果分是引擎原始 0~1 分（rank_score），而既有结果可能是 RRF 尺度（~0.03）或五维精排尺度（~0.7）。
    # 直接按原分排序会让迟到源以 0.7 压过 RRF 榜首 0.032（2026-12-26 实测）；统一按「既有榜首的 95% 为天花板」
    # 等比缩放到既有尺度，且迟到结果永远不顶掉既有榜首。
    score_ceiling = max(existing_scores) if existing_scores else 1.0
    existing = {_canonical_url_key(r.get("url")) for r in cur["results"] if isinstance(r, dict)}
    incoming: list[tuple[dict, str, float]] = []
    new_keys: set[str] = set()
    for r in goods:
        if not isinstance(r, dict): continue
        ukey = _canonical_url_key(r.get("url"))
        if not ukey or ukey in existing: continue
        existing.add(ukey); new_keys.add(ukey)
        raw_score = r.get("score")
        if not isinstance(raw_score, (int, float)) or isinstance(raw_score, bool):
            try:
                raw_score = float(result_relevance(job["query"], [r]))
            except (ValueError, TypeError):
                raw_score = 0.3
        incoming.append((r, ukey, max(0.0, float(raw_score))))
    if not incoming: return
    max_in = max(s for _r, _u, s in incoming) or 1.0
    cap = score_ceiling * 0.95
    new: list[dict] = []
    for r, _ukey, raw_score in incoming:
        item = dict(r)
        item["score"] = round(min(raw_score / max_in * cap, cap), 4)
        new.append(item)
    if not new: return
    merged = list(cur["results"]) + new
    merged.sort(key=lambda r: float(r.get("score") or 0.0) if isinstance(r, dict) else 0.0, reverse=True)
    max_n = int(job.get("max_results") or 0)
    if max_n > 0: merged = merged[:max_n]
    # 仅当至少 1 条新收割结果进入最终结果集才更新缓存与 engines_used，避免归因失真
    if not any(_canonical_url_key(r.get("url")) in new_keys for r in merged if isinstance(r, dict)): return
    payload = dict(cur); payload["results"] = merged; payload["count"] = len(merged); payload["engines_used"] = sorted({*(cur.get("engines_used") or []), eng})
    cache.set(job["query"], job["cache_engine_key"], job["max_results"], payload, domain=job["domain"], mode=job["mode"], depth=job["depth"])
