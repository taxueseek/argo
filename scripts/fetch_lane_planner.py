#!/usr/bin/env python3
"""fetch_lane_planner.py — Host 级抓取车道记忆、阶梯并发对冲（Hedged Fetch）与登录墙提示。"""
from __future__ import annotations

import atexit
import concurrent.futures
import json
import os
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import argo_paths as _paths
from except_sets import IO_BENIGN

LANE_MEMORY_TTL_S = 7 * 86400.0
MD_VARIANT_MISS_TTL_S = 86400.0
_MAX_HOSTS = 512
_FLUSH_INTERVAL_S = 30.0
_VALID_REMEMBERED_LANES = frozenset({
    "mobile", "md_variant", "tls_spoof", "jina", "tinyfish", "crawl4ai", "contextdev", "keenable", "browser",
})


@dataclass(frozen=True)
class LaneSpec:
    """声明式抓取车道规格：统一 L1/L2/L3 的成本、预算门禁与胜出判据。"""

    name: str
    tier: int
    cost: float
    fn: Callable[[], dict[str, Any] | None]
    min_budget_s: float = 0.0
    is_winner: Callable[[dict[str, Any]], bool] | None = None

_lock = threading.Lock()
_mem: dict[str, tuple[str, float]] = {}
_md_miss: dict[str, float] = {}
_stats: dict[str, dict[str, Any]] = {}
_loaded_path: str | None = None
_dirty = False
_last_flush = 0.0
_atexit_registered = False

_LANE_PRIORS: dict[int, float] = {1: 0.78, 2: 0.58, 3: 0.48, 4: 0.35}
_STATS_LATENCY_CAP = 20


# 声明式车道注册表：名称、层级、成本、最小预算（秒）；顺序即 L1 竞速先后。
# 云端 L1 顺序按无 Key 实测可靠性排列（keenable 5/5 -> jina 1/5 -> contextdev 0/5）；
# 运行时再由 order_l1_lanes 将有 Key 的云端车道排在无 Key 之前。
# 具体可用性与抓取函数由 fetch_v3 按请求上下文注入 build_lane_specs。
_LANE_DECLS: tuple[tuple[str, int, float, float], ...] = (
    ("mobile", 1, 0.10, 0.0),
    ("tls_spoof", 1, 0.05, 0.0),
    ("keenable", 1, 0.15, 0.0),
    ("jina", 1, 0.15, 0.0),
    ("firecrawl", 1, 0.15, 0.0),
    ("contextdev", 1, 0.15, 0.0),
    ("tinyfish", 2, 0.80, 0.0),
    ("crawl4ai", 2, 0.50, 10.0),
    ("browser", 3, 1.00, 0.0),
)
_LOCAL_L1_LANES = frozenset({"mobile", "tls_spoof"})


def order_l1_lanes(
    specs: dict[str, LaneSpec],
    *,
    keyed_by_lane: dict[str, bool] | None = None,
    skip_lane: str | None = None,
    skip_mobile: bool = False,
) -> list[tuple[str, Callable[[], dict[str, Any] | None]]]:
    """按三档阶梯排列 L1 备选车道：本地零成本 -> 有 Key 云端 -> 无 Key 云端。

    同档内保持 _LANE_DECLS 声明顺序；确保 race_hedged_lanes 的并发槽优先给
    低成本本地与自有配额车道，无 Key 时让高成功率的 keenable 先于 jina/contextdev。
    """
    keyed = keyed_by_lane or {}
    candidates: list[tuple[int, int, str, Callable[[], dict[str, Any] | None]]] = []
    for idx, spec in enumerate(specs.values()):
        if spec.tier != 1 or spec.name == skip_lane:
            continue
        if skip_mobile and spec.name == "mobile":
            continue
        if spec.name in _LOCAL_L1_LANES:
            rank = 0
        elif keyed.get(spec.name):
            rank = 1
        else:
            rank = 2
        candidates.append((rank, idx, spec.name, spec.fn))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [(name, fn) for _rank, _idx, name, fn in candidates]


def build_lane_specs(
    eligibility: dict[str, bool],
    fns: dict[str, Callable[[], dict[str, Any] | None]],
    default_is_winner: Callable[[dict[str, Any]], bool],
    winner_by_lane: dict[str, Callable[[dict[str, Any]], bool]] | None = None,
) -> dict[str, LaneSpec]:
    """按声明表装配本次请求可用的车道：只登记 eligibility 为真的车道。"""
    overrides = winner_by_lane or {}
    specs: dict[str, LaneSpec] = {}
    for name, tier, cost, min_budget_s in _LANE_DECLS:
        if not eligibility.get(name):
            continue
        specs[name] = LaneSpec(
            name, tier, cost, fns[name],
            min_budget_s=min_budget_s,
            is_winner=overrides.get(name, default_is_winner),
        )
    return specs


def _memory_path() -> Path:
    return _paths.state_path("fetch-lane-memory.json")


def _load_locked() -> None:
    global _loaded_path, _mem, _md_miss
    p = _memory_path()
    p_str = str(p)
    if _loaded_path == p_str:
        return
    _loaded_path = p_str
    now = time.time()
    global _stats
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            _mem = {
                str(h): (str(v[0]), float(v[1]))
                for h, v in raw.items()
                if not str(h).startswith("_")
                and isinstance(v, (list, tuple))
                and len(v) == 2
                and str(v[0]) in _VALID_REMEMBERED_LANES
                and float(v[1]) > now
            }
            raw_md_miss = raw.get("_md_miss")
            _md_miss = (
                {str(h): float(exp) for h, exp in raw_md_miss.items() if isinstance(exp, (int, float)) and float(exp) > now}
                if isinstance(raw_md_miss, dict) else {}
            )
            raw_stats = raw.get("_stats")
            _stats = {}
            if isinstance(raw_stats, dict):
                for lane, row in raw_stats.items():
                    if not isinstance(row, dict):
                        continue
                    n = int(row.get("n") or 0)
                    ok = int(row.get("ok") or 0)
                    lats = [float(x) for x in (row.get("latencies") or []) if isinstance(x, (int, float)) and float(x) >= 0]
                    if n > 0 and str(lane):
                        _stats[str(lane)] = {"n": max(n, ok), "ok": max(0, min(ok, n)), "latencies": lats[-_STATS_LATENCY_CAP:]}
            return
    except (*IO_BENIGN, ValueError, TypeError):
        pass
    _mem = {}
    _md_miss = {}
    _stats = {}


def flush_lane_memory() -> None:
    global _dirty, _last_flush
    with _lock:
        if not _dirty:
            return
        snap = dict(_mem)
        md_miss_snap = dict(_md_miss)
        stat_snap = {k: {"n": v["n"], "ok": v["ok"], "latencies": list(v.get("latencies") or [])} for k, v in _stats.items()}
        p = _memory_path()
        _dirty = False
        _last_flush = time.monotonic()
    try:
        now = time.time()
        with _paths.file_lock(p):
            merged: dict[str, Any] = {}
            old_stats: dict[str, Any] = {}
            old_md_miss: dict[str, float] = {}
            if p.exists():
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for h, v in raw.items():
                        if str(h).startswith("_"):
                            continue
                        if isinstance(v, list) and len(v) == 2 and float(v[1]) > now:
                            merged[str(h)] = v
                    if isinstance(raw.get("_stats"), dict):
                        old_stats = raw["_stats"]
                    if isinstance(raw.get("_md_miss"), dict):
                        old_md_miss = {str(h): float(exp) for h, exp in raw["_md_miss"].items() if isinstance(exp, (int, float)) and float(exp) > now}
            for h, (lane, exp) in snap.items():
                if exp > now:
                    merged[h] = [lane, exp]
            for h, exp in md_miss_snap.items():
                if exp > now:
                    old_md_miss[h] = exp
            if old_md_miss:
                merged["_md_miss"] = old_md_miss
            new_stats = {k: v for k, v in old_stats.items() if isinstance(v, dict)}
            for lane, row in stat_snap.items():
                new_stats[lane] = row
            if new_stats:
                merged["_stats"] = new_stats
            _paths.atomic_write_json(p, merged, indent=None)
    except (*IO_BENIGN, ValueError, TypeError):
        pass


def reset_lane_memory() -> None:
    """清空进程内车道记忆与统计缓存（供测试隔离使用）。"""
    global _loaded_path, _dirty, _stats
    with _lock:
        _mem.clear()
        _md_miss.clear()
        _stats = {}
        _loaded_path = None
        _dirty = False


def _md_miss_key(host: str, url: str = "") -> str:
    """负缓存键取「host/一级路径段」。

    .md 变体常按栏目分布（/blog 下没有、/docs 下有）；此前整 Host 一刀切，任一路径
    的 404 都会封死同站其他栏目 24h（2026-12-25 实测 /blog/post 的 404 让 /docs/guide
    不再探测）。同栏目二次抓取仍命中负缓存，提速收益保留。
    """
    h = (host or "").lower().strip()
    path = str(url or "")
    if "://" in path:
        try:
            path = urllib.parse.urlsplit(path).path or ""
        except ValueError:
            path = ""
    seg = next((p for p in path.split("/") if p), "")
    return f"{h}/{seg.lower()}"


def md_probe_confirms_miss(state: Any) -> bool:
    """一次 .md 探测是否足以断言「该栏目无 .md」：确实发出过探测且全程非瞬时失败。

    ``state`` 是 fetch_v3._MD_PROBE_STATE：``probed`` 为 False 表示该 URL 没有候选
    （带扩展名或查询串），零探测不能断言整站无 .md；``transient`` 为 True 表示遇到
    网络异常、超时或 401/403/408/429/5xx。此前两者都被记成 24h 负缓存。
    """
    return bool(getattr(state, "probed", False) and not getattr(state, "transient", False))


def is_md_variant_miss(host: str, url: str = "") -> bool:
    """该 host 同栏目近 24 小时是否已确认无 .md/llms.txt 变体（避免重复无效探测 RTT）。"""
    if not host:
        return False
    key = _md_miss_key(host, url)
    with _lock:
        _load_locked()
        exp = _md_miss.get(key)
        if exp is None:
            return False
        if exp <= time.time():
            _md_miss.pop(key, None)
            return False
        return True


def _mark_dirty_and_need_flush_locked() -> bool:
    """标记脏状态、注册 atexit 兜底并返回本次是否需要立即落盘（调用方已持 _lock）。"""
    global _dirty, _atexit_registered
    _dirty = True
    if not _atexit_registered:
        atexit.register(flush_lane_memory)
        _atexit_registered = True
    return _last_flush == 0.0 or (time.monotonic() - _last_flush) >= _FLUSH_INTERVAL_S


def remember_md_variant_miss(host: str, url: str = "") -> None:
    """记录该 host 同栏目无 .md/llms.txt 变体（TTL 24h，随车道记忆惰性落盘）。"""
    if not host:
        return
    key = _md_miss_key(host, url)
    with _lock:
        _load_locked()
        if len(_md_miss) >= _MAX_HOSTS and key not in _md_miss:
            _md_miss.pop(next(iter(_md_miss)), None)
        _md_miss[key] = time.time() + MD_VARIANT_MISS_TTL_S
        need_flush = _mark_dirty_and_need_flush_locked()
    if need_flush and not os.environ.get("PYTEST_CURRENT_TEST"):
        flush_lane_memory()


def best_lane(host: str) -> str | None:
    """返回该 host 近 7 天内历史胜出车道；未命中或过期返回 None。"""
    if not host:
        return None
    h = host.lower().strip()
    with _lock:
        _load_locked()
        rec = _mem.get(h)
        if rec is None:
            return None
        if rec[1] <= time.time():
            _mem.pop(h, None)
            return None
        return rec[0]


def remember_lane(host: str, lane: str) -> None:
    """记住该 host 的胜出抓取车道（最多每 30s 写盘 + atexit 兜底）。"""
    if not host or lane not in _VALID_REMEMBERED_LANES:
        return
    h = host.lower().strip()
    with _lock:
        _load_locked()
        if len(_mem) >= _MAX_HOSTS and h not in _mem:
            _mem.pop(next(iter(_mem)), None)
        _mem[h] = (lane, time.time() + LANE_MEMORY_TTL_S)
        need_flush = _mark_dirty_and_need_flush_locked()
    if need_flush and not os.environ.get("PYTEST_CURRENT_TEST"):
        flush_lane_memory()


def forget_lane(host: str, lane: str | None = None) -> None:
    """当已记忆车道失败时即时淘汰，防止陈旧策略拖慢后续抓取。"""
    global _dirty
    if not host:
        return
    h = host.lower().strip()
    with _lock:
        _load_locked()
        cur = _mem.get(h)
        if cur is not None and (lane is None or cur[0] == lane):
            _mem.pop(h, None)
            _dirty = True


def _ensure_loaded() -> None:
    with _lock:
        _load_locked()


def record_lane_outcome(lane: str, success: bool, elapsed_ms: float = 0.0) -> None:
    """记录一次车道结果（成功/失败 + 耗时），供期望效用排序使用。"""
    global _dirty
    if not lane:
        return
    with _lock:
        _load_locked()
        row = _stats.get(lane) or {"n": 0, "ok": 0, "latencies": []}
        row["n"] = int(row.get("n") or 0) + 1
        row["ok"] = int(row.get("ok") or 0) + (1 if success else 0)
        lats = list(row.get("latencies") or [])
        if elapsed_ms > 0:
            lats.append(round(float(elapsed_ms), 1))
            lats = lats[-_STATS_LATENCY_CAP:]
        row["latencies"] = lats
        _stats[lane] = row
        _dirty = True


def _lane_p75(row: dict[str, Any]) -> float | None:
    lats = sorted(float(x) for x in (row.get("latencies") or []) if isinstance(x, (int, float)))
    if len(lats) < 2:
        return lats[0] if lats else None
    return lats[min(len(lats) - 1, int(round(0.75 * (len(lats) - 1))))]


def lane_utility(spec: "LaneSpec") -> float:
    """期望效用：Beta 后验成功率 × 延迟折扣 ÷ (成本 × 层级惩罚)。

    无样本时与旧的 ``(tier, cost)`` 静态顺序一致（低层低成本在前）；
    一旦有样本，连续失败的贵车道会被可靠/低成本车道反超，慢车道被
    延迟折扣压低。与选源共用 engine_state_view.posterior_utility。
    """
    with _lock:
        _load_locked()
        row = dict(_stats.get(spec.name) or {})
    n = int(row.get("n") or 0)
    ok = int(row.get("ok") or 0)
    prior = _LANE_PRIORS.get(int(spec.tier), 0.5)
    score = (ok / n) if n else prior
    p75 = _lane_p75(row) if n else None
    try:
        from engine_state_view import posterior_utility
        base = posterior_utility(prior, score, n, p75_ms=p75, prior_strength=2.0)
    except Exception:
        base = score
    cost_penalty = 1.0 + max(0.0, float(spec.cost))
    tier_penalty = 1.0 + 0.25 * max(0, int(spec.tier) - 1)
    return float(base) / (cost_penalty * tier_penalty)


def race_hedged_lanes(
    lanes: list[tuple[str, Callable[[], dict[str, Any] | None]]],
    *,
    is_winner: Callable[[dict[str, Any]], bool],
    hedge_delay_s: float = 0.45,
) -> tuple[str | None, dict[str, Any] | None, bool]:
    """阶梯并发对冲执行备选抓取车道。

    策略：
    1. 单车道时在当前线程直接运行（零线程池开销）；
    2. 多车道时先启动首车道；若其在 hedge_delay_s 内返回胜出结果或 stop_signal，
       不触发后续车道（省连接与配额）；
    3. 首车道失败或超时未回时，并发拉起剩余车道竞速，首个胜出者即刻返回并放弃慢车道。

    返回 (winning_lane, result, hit_stop_signal)。
    """
    if not lanes:
        return None, None, False
    if len(lanes) == 1:
        name, fn = lanes[0]
        res = fn()
        if isinstance(res, dict):
            if res.get("stop_signal"):
                return name, res, True
            if is_winner(res):
                return name, res, False
        return None, None, False

    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=min(len(lanes), 3), thread_name_prefix="argo-fetch-hedge"
    )
    fut_to_lane: dict[concurrent.futures.Future, str] = {}
    start_times: dict[concurrent.futures.Future, float] = {}
    try:
        first_name, first_fn = lanes[0]
        first_fut = pool.submit(first_fn)
        fut_to_lane[first_fut] = first_name
        start_times[first_fut] = time.monotonic()

        done, _ = concurrent.futures.wait([first_fut], timeout=max(0.0, hedge_delay_s))
        if first_fut in done:
            try:
                res = first_fut.result()
            except Exception:
                res = None
            won = isinstance(res, dict) and (bool(res.get("stop_signal")) or is_winner(res))
            record_lane_outcome(first_name, won, (time.monotonic() - start_times[first_fut]) * 1000.0)
            if isinstance(res, dict):
                if res.get("stop_signal"):
                    return first_name, res, True
                if is_winner(res):
                    return first_name, res, False
            fut_to_lane.pop(first_fut, None)

        for name, fn in lanes[1:]:
            fut = pool.submit(fn)
            fut_to_lane[fut] = name
            start_times[fut] = time.monotonic()

        pending = set(fut_to_lane.keys())
        stop_result: tuple[str, dict[str, Any]] | None = None
        while pending:
            done_set, pending = concurrent.futures.wait(
                pending, return_when=concurrent.futures.FIRST_COMPLETED
            )
            for fut in done_set:
                lane_name = fut_to_lane.get(fut, "")
                try:
                    res = fut.result()
                except Exception:
                    record_lane_outcome(lane_name, False, (time.monotonic() - start_times.get(fut, time.monotonic())) * 1000.0)
                    continue
                won = isinstance(res, dict) and (bool(res.get("stop_signal")) or is_winner(res))
                record_lane_outcome(lane_name, won, (time.monotonic() - start_times.get(fut, time.monotonic())) * 1000.0)
                if not isinstance(res, dict):
                    continue
                if res.get("stop_signal") and stop_result is None:
                    stop_result = (lane_name, res)
                    continue
                if is_winner(res):
                    for p in pending:
                        p.cancel()
                    return lane_name, res, False
        if stop_result is not None:
            return stop_result[0], stop_result[1], True
        return None, None, False
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def try_remembered_lane(
    host: str,
    specs_by_name: dict[str, LaneSpec],
    *,
    budget_left: Callable[[], float],
    default_is_winner: Callable[[dict[str, Any]], bool],
) -> tuple[str | None, dict[str, Any] | None]:
    """若 host 命中历史胜出车道（含 L1/L2/L3），直接跳级尝试；失败即时淘汰。"""
    lane_name = best_lane(host)
    if not lane_name or lane_name not in specs_by_name:
        return None, None
    spec = specs_by_name[lane_name]
    left = budget_left()
    if left <= 0 or (spec.min_budget_s > 0 and left < spec.min_budget_s):
        return None, None
    t0 = time.monotonic()
    cand = spec.fn()
    check = spec.is_winner or default_is_winner
    elapsed = (time.monotonic() - t0) * 1000.0
    if isinstance(cand, dict):
        if cand.get("stop_signal"):
            record_lane_outcome(lane_name, True, elapsed)
            return lane_name, cand
        if check(cand):
            record_lane_outcome(lane_name, True, elapsed)
            cand["lane_memory_hit"] = lane_name
            return lane_name, cand
    record_lane_outcome(lane_name, False, elapsed)
    forget_lane(host, lane_name)
    return None, None


def run_cost_ordered_lanes(
    host: str,
    specs: list[LaneSpec],
    *,
    budget_left: Callable[[], float],
    default_is_winner: Callable[[dict[str, Any]], bool],
    skip_lane: str | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """按期望效用降序执行降级车道，首个胜出者即写入 Host 记忆并返回。

    效用 = Beta 后验成功率(含延迟折扣) ÷ (成本 × 层级惩罚)。无样本时
    退化回 (tier, cost) 静态顺序；有失败/耗时样本时自动让位给更可靠、
    更快的车道。函数名保留以兼容既有调用与测试。
    """
    ordered = sorted(
        (s for s in specs if s.name != skip_lane),
        key=lambda s: (-lane_utility(s), s.tier, s.cost, s.name),
    )
    fallback_last: tuple[str, dict[str, Any]] | None = None
    for spec in ordered:
        left = budget_left()
        if left <= 0:
            break
        if spec.min_budget_s > 0 and left < spec.min_budget_s:
            continue
        t0 = time.monotonic()
        cand = spec.fn()
        elapsed = (time.monotonic() - t0) * 1000.0
        if not isinstance(cand, dict):
            record_lane_outcome(spec.name, False, elapsed)
            continue
        if cand.get("stop_signal"):
            record_lane_outcome(spec.name, True, elapsed)
            return spec.name, cand
        check = spec.is_winner or default_is_winner
        if check(cand):
            record_lane_outcome(spec.name, True, elapsed)
            remember_lane(host, spec.name)
            return spec.name, cand
        record_lane_outcome(spec.name, False, elapsed)
        fallback_last = (spec.name, cand)
    if fallback_last is not None:
        return fallback_last[0], fallback_last[1]
    return None, None


def attach_cached_schema(url: str, result: dict[str, Any]) -> None:
    """命中同 Host 已缓存 extract_schema 时，零网络开销自动挂载 structured 字段。"""
    if not result.get("success") or not result.get("html"):
        return
    try:
        import extract_schema as _ext_schema
        cached_schema = _ext_schema.load_schema(url)
        if not cached_schema:
            return
        structured = _ext_schema.apply_schema(result["html"], cached_schema)
        hit = _ext_schema.schema_hit(structured)
        _ext_schema.record_outcome(url, hit)
        if hit:
            result["structured"] = structured
    except (ImportError, KeyError, TypeError, ValueError, AttributeError):
        pass


_AUTH_WALL_MARKERS = ("401", "403", "unauthorized", "login required", "sign in", "请登录", "需要登录")


def detect_auth_upgrade_hint(result: dict[str, Any]) -> bool:
    """判断失败抓取是否命中登录墙，可由 argo auth / ego-search 登录态解锁。"""
    if not isinstance(result, dict) or result.get("success"):
        return False
    status = result.get("status_code") or result.get("http_status")
    if status in (401, 403):
        return True
    err = f"{result.get('error') or ''} {result.get('content') or ''[:300]}".lower()
    return any(m in err for m in _AUTH_WALL_MARKERS)


def run_parallel_wayback_race(
    parallel_fn: Callable[[], dict[str, Any]] | None,
    wayback_fn: Callable[[], dict[str, Any]] | None,
    *,
    is_parallel_winner: Callable[[dict[str, Any]], bool],
) -> dict[str, Any] | None:
    """L1 失败后在 Parallel 与 Wayback 间错峰竞速；单路可用时直接执行。"""
    if parallel_fn is not None and wayback_fn is not None:
        win_name, win_res, hit_stop = race_hedged_lanes(
            [("parallel", parallel_fn), ("wayback", wayback_fn)],
            is_winner=lambda r: bool(r.get("success")) and (r.get("fetch_method") == "wayback" or is_parallel_winner(r)),
        )
        if hit_stop and win_res is not None:
            return win_res
        if win_res is not None and win_name is not None:
            win_res["http_fallback"] = True
            return win_res
        return None
    if parallel_fn is not None:
        pm = parallel_fn()
        if is_parallel_winner(pm):
            pm["http_fallback"] = True
            return pm
    elif wayback_fn is not None:
        wb = wayback_fn()
        if wb.get("success"):
            wb["http_fallback"] = True
            return wb
    return None


class LazyModule:
    """惰性模块代理：冷启动 `import fetch_v3` 不急切加载重型云端抓取模块，同时兼容 patch.object。"""

    def __init__(self, mod_name: str) -> None:
        object.__setattr__(self, "_mod_name", mod_name)
        object.__setattr__(self, "_mod", None)

    def _load(self):
        mod = object.__getattribute__(self, "_mod")
        if mod is None:
            import importlib
            mod = importlib.import_module(object.__getattribute__(self, "_mod_name"))
            object.__setattr__(self, "_mod", mod)
        return mod

    def __getattr__(self, name: str):
        return getattr(self._load(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._load(), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self._load(), name)


def parse_sse_json(text: str) -> Any:
    """解析 JSON 或 text/event-stream（提取最后一条非 [DONE] data 帧）。"""
    import json as _json
    raw = (text or "").strip()
    if raw.startswith(("event:", "data:")):
        sse_json = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                cand = line[5:].strip()
                if cand and cand != "[DONE]":
                    sse_json = cand
        if sse_json is not None:
            raw = sse_json
    return _json.loads(raw)


def emit_fetch_usage(url: str, result: dict[str, Any], elapsed_ms: int, cached: bool) -> None:
    """统一抓取日志记账（含缓存命中与耗时，旁路失败不影响主链路）。"""
    try:
        from usage_log import emit as _emit_fetch_log
        if url:
            from output_tokens import estimate_tokens
            _emit_fetch_log("fetch", {
                "url": url,
                "fetch_method": str(result.get("fetch_method") or ""),
                "length": result.get("length", 0),
                "token_estimate": estimate_tokens(str(result.get("content") or "")),
                "revalidated": bool(result.get("revalidated")),
                "cached": bool(cached),
                "elapsed_ms": int(elapsed_ms),
            })
    except (ImportError, OSError, ValueError, TypeError):
        pass
