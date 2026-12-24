"""tail_completion.py — 早停后台补全：慢源交付从「丢弃」变「补齐」。"""
from __future__ import annotations
import atexit, os, threading
_LOCK = threading.Lock()
_JOBS: list[dict] = []
_WORKER: threading.Thread | None = None
_ATEXIT_REGISTERED = False
_STATS = {"salvaged": 0, "expired": 0, "recorded": 0}
_POLL_INTERVAL_S = 0.05
def grace_seconds() -> float:
    """收割宽限（ARGO_TAIL_COMPLETE_S，默认 3.0；<=0 禁用）。"""
    try:
        return float(os.environ.get("ARGO_TAIL_COMPLETE_S", "3.0") or 3.0)
    except ValueError:
        return 3.0
def hand_off(stranded, *, query, cache_engine_key, max_results, domain, mode, depth, decision, skip_cache=False, cache_instance=None) -> None:
    """把早停弃置的引擎交给后台收割。"""
    grace = grace_seconds()
    if grace <= 0 or not stranded: return
    global _ATEXIT_REGISTERED
    with _LOCK:
        if not _ATEXIT_REGISTERED: atexit.register(wait_for_completion); _ATEXIT_REGISTERED = True
        _JOBS.append({"stranded": list(stranded), "deadline": _now_wall() + grace, "query": query, "cache_engine_key": cache_engine_key, "max_results": max_results, "domain": domain, "mode": mode, "depth": depth, "decision": decision or {}, "skip_cache": bool(skip_cache) or cache_instance is None, "cache": cache_instance})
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
    import time
    while True:
        with _LOCK:
            if not _JOBS: return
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
            try:
                _record_adaptive(eng, goods, holder, now_fn, job)
            except Exception:
                pass
            if not job["skip_cache"]:
                try:
                    _merge_into_cache(eng, goods, job)
                except Exception:
                    pass
def _record_adaptive(eng, goods, holder, now_fn, job) -> None:
    from adaptive import get_learner, scenario_of
    from query_signals import result_relevance
    success = bool(goods)
    try:
        lat_ms = float((now_fn() - holder.get("t0", now_fn())) * 1000.0)
    except Exception:
        lat_ms = 0.0
    quality = None
    if success:
        try:
            quality = result_relevance(job["query"], goods)
        except Exception:
            quality = None
    with _LOCK: _STATS["recorded"] += 1
    get_learner().record(eng, success=success, latency_ms=max(0.0, lat_ms), cost=0.001, empty=not success, quality=quality, **scenario_of(job["decision"]))
def _merge_into_cache(eng, goods, job) -> None:
    from query_operators import filter_results_by_sites
    from query_signals import result_relevance
    ops = (job.get("decision") or {}).get("operators") or {}
    if isinstance(ops, dict) and (ops.get("sites") or ops.get("exclude_sites")):
        goods, _ = filter_results_by_sites(goods, ops.get("sites"), ops.get("exclude_sites"))
    cache = job["cache"]; cur = cache.get(job["query"], job["cache_engine_key"], job["max_results"], domain=job["domain"], mode=job["mode"], depth=job["depth"])
    if not cur or not isinstance(cur.get("results"), list) or not goods: return
    existing = {r.get("url") for r in cur["results"] if isinstance(r, dict)}
    new: list[dict] = []
    for r in goods:
        if not isinstance(r, dict) or r.get("url") in existing: continue
        item = dict(r)
        if "score" not in item:
            try:
                item["score"] = round(float(result_relevance(job["query"], [r])), 4)
            except Exception:
                item["score"] = 0.3
        new.append(item)
    if not new: return
    payload = dict(cur); payload["results"] = list(cur["results"]) + new; payload["engines_used"] = sorted({*(cur.get("engines_used") or []), eng})
    cache.set(job["query"], job["cache_engine_key"], job["max_results"], payload, domain=job["domain"], mode=job["mode"], depth=job["depth"])
