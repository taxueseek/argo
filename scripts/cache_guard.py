#!/usr/bin/env python3
"""cache_guard.py — 公共缓存的写入守卫（登录态 + 上游退化）。"""
from __future__ import annotations
from collections.abc import Callable, Mapping
from typing import Any
from except_sets import OPT_IMPORT
import engine_env
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
def no_cache_enabled(skip_cache: bool = False, env: Mapping[str, Any] | None = None) -> bool:
    """统一无缓存开关（--no-cache / skip_cache=True / ARGO_NO_CACHE=1），供主缓存与旁路缓存共用。

    环境值的真值判定与 CLI `--no-cache` 的默认值同源（engine_env.env_flag）：此前 research、
    wide_research、daemon、mcp 各自手写一套真值集，`ARGO_NO_CACHE=ON` 时主搜索绕过缓存而
    它们照常命中（2026-12-26 实测）。daemon 按请求级环境判时传入 env，其余调用方读当前进程环境。"""
    if skip_cache:
        return True
    if env is not None:
        return engine_env.flag_value(env.get("ARGO_NO_CACHE"), False)
    return engine_env.env_flag("ARGO_NO_CACHE", False)
class DegradedCacheRejected(ValueError):
    """退化结果（低相关/查询词回声）禁止写入公共 SearchCache。"""
class FailedStateCacheRejected(ValueError):
    """配置/状态类失败（缺密钥/熔断/鉴权/配额）且无有效结果：不写负缓存。"""
_STATE_FAIL_STATUSES = frozenset({engine_states.OUTCOME_SKIPPED_MISSING_ENV, engine_states.OUTCOME_SKIPPED_CIRCUIT_OPEN, engine_states.OUTCOME_AUTH_FAILED, engine_states.OUTCOME_QUOTA_EXHAUSTED, engine_states.OUTCOME_SKIPPED_QUOTA, engine_states.OUTCOME_SKIPPED_BUDGET, engine_states.OUTCOME_SKIPPED_POLICY})
_QUOTA_ERROR_KEYWORDS = ("quota", "10406", "insufficient balance", "insufficient funds", "enough money", "余额不足", "额度不足", "配额耗尽",
                         # Keenable 额度耗尽的官方错误码是下划线形式（2026-12-25 实测被判成普通 error 且可重试）；
                         # HTTP 402 Payment Required 本身就是计费态，重试无意义。
                         "insufficient_credits", "insufficient credits", "insufficient credit", "out of credits", "http 402", "http-402")
_MISSING_ENV_DETAIL_KEYWORDS = ("未设置", "api_key", "api key", "apikey", "环境变量")
def is_state_failure_outcome(outcome: Any) -> bool:
    """单引擎结局是否「配置/状态类失败」（可修复，不该负缓存或记入学习器失败）。"""
    if not isinstance(outcome, dict): return False
    if outcome.get("non_engine_fault"): return True
    status = str(outcome.get("status") or "")
    if status in _STATE_FAIL_STATUSES: return True
    if status == engine_states.OUTCOME_ERROR: detail = str(outcome.get("detail") or "").lower(); return any(k in detail for k in _MISSING_ENV_DETAIL_KEYWORDS)
    return False
def should_record_adaptive(outcome: dict[str, Any] | None, res: list[dict[str, Any]]) -> bool:
    """单引擎结局是否应记入 adaptive 学习器（跳过早停弃置与配额/鉴权/缺密钥等状态类故障）。"""
    from engine_failure import non_engine_fault
    if non_engine_fault(outcome=outcome, res=res): return False
    st = str((outcome or {}).get("status") or "")
    if st.startswith((engine_states.OUTCOME_CANCELLED, engine_states.OUTCOME_SKIPPED_PREFIX)) \
            or is_state_failure_outcome(outcome):
        return False
    errors = [str(r.get("error", "")) for r in (res or ()) if isinstance(r, dict) and "error" in r]
    if errors and all(any(k in msg.lower() for k in (*_QUOTA_ERROR_KEYWORDS, "unauthorized", "api key", "forbidden", "401", "403")) for msg in errors): return False
    return True
def failed_state_reason(payload: object) -> str | None:
    """载荷是否「整体没搜成且原因可修复」——是则返回理由（否则 None）。"""
    if not isinstance(payload, dict): return None
    results = payload.get("results")
    if isinstance(results, list) and any(isinstance(r, dict) and "error" not in r for r in results): return None
    outcomes = payload.get("engine_outcomes")
    if isinstance(outcomes, dict):
        outcomes = [outcomes]  # 单引擎直写形态（CLI --engine 路径）
    if not isinstance(outcomes, list) or not outcomes: return None
    failed = [o for o in outcomes if is_state_failure_outcome(o)]
    if failed: kinds = sorted({str(o.get("status") or "?") for o in failed if isinstance(o, dict)}); return (f"{len(failed)}/{len(outcomes)} 个引擎为配置/状态类失败" f"（{'/'.join(kinds)}）且无有效结果，不写负缓存")
    return None
def assert_not_failed_state(payload: object, *, context: str) -> None:
    """配置/状态类失败硬拒绝：宁可下次重打，也不把「没配对」固化成「没答案」。"""
    reason = failed_state_reason(payload)
    if reason: raise FailedStateCacheRejected(f"{context}: {reason}")
def cache_write_rejections() -> tuple[type[Exception], ...]:
    """写入守卫会抛的全部异常类：退化 + 失败态（本模块）+ 登录态（cache.py）。"""
    try:
        from cache import LoginCacheRejected
    except OPT_IMPORT:
        return (DegradedCacheRejected, FailedStateCacheRejected)
    return (DegradedCacheRejected, FailedStateCacheRejected, LoginCacheRejected)
def attempt_cache_write(write: Callable[[], Any], *, context: str = "cache") -> str | None:
    """执行一次缓存写入；被写入守卫拒绝时返回异常类别名，而不是抛出。"""
    try:
        write()
    except cache_write_rejections() as exc:
        import logging
        logging.getLogger("unified_search").debug(f"{context}: 缓存写入跳过（{type(exc).__name__}）: {exc}")
        return type(exc).__name__
    return None
DEGRADED_RELEVANCE_FLOOR = 0.25
DEGRADED_BATCH_RATIO = 0.7
DEGRADED_MIN_SCORED = 3
RECOVERED_DEGRADED_TTL = 600
def _entry_relevance(item: Any) -> float | None:
    if not isinstance(item, dict): return None
    rel = item.get("relevance")
    if not isinstance(rel, (int, float)) or isinstance(rel, bool): dims = item.get("rerank_dims"); rel = dims.get("relevance") if isinstance(dims, dict) else None
    if isinstance(rel, (int, float)) and not isinstance(rel, bool): return float(rel)
    return None
def is_degraded_results(results: object) -> bool:
    """这批结果是否是「上游退化」——不完整命中查询词的回声。"""
    if not isinstance(results, list) or not results: return False
    scored = [v for v in (_entry_relevance(it) for it in results) if v is not None]
    if len(scored) < DEGRADED_MIN_SCORED: return False
    low = sum(1 for v in scored if v < DEGRADED_RELEVANCE_FLOOR); return (low / len(scored)) >= DEGRADED_BATCH_RATIO
def assert_not_degraded(results: object, *, context: str) -> None:
    """退化结果硬拒绝：宁可下次重打，也不要把上游抖动固化进缓存。"""
    if is_degraded_results(results): raise DegradedCacheRejected(f"{context}: 多数条目 relevance < {DEGRADED_RELEVANCE_FLOOR}，" f"判定为上游退化，不写入公共 SearchCache")
