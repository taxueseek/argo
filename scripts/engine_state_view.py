#!/usr/bin/env python3
"""engine_state_view.py — 六层引擎状态统一只读视图 + 衰减 Beta-Thompson 延迟效用。

准入闸门（2026-12-29 收口）：
  - check_paid_gate：付费候选源闸门（白名单/模式/开关 + env/admission/quota/lifecycle/breaker）；
  - check_engine_gate：单引擎统一闸门（付费候选走 check_paid_gate，其余走 enabled + 五层硬门禁）；
  - evaluate_candidates：逐候选 (engine, 可用, 原因码)，filter 与诊断共用同一份判定。
配额层失败语义：计费档（cost_tier ∈ paid/api）fail-closed（quota_error 拒绝，不花钱）；
免费档 fail-open（配额模块不可读不阻断可用性，只记 debug 日志）。
"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Callable, Iterable

import _argo_rank_bridge  # noqa: F401
import engine_states
from argo_rank.select.algebra import posterior_utility as _posterior_utility

_LOG = logging.getLogger("unified_search")
_REL_CACHE: dict[str, tuple[float, float]] = {}
_REL_TTL_S = 30.0
_REL_MAX = 256


@dataclass(frozen=True)
class EngineStateSnapshot:
    engine: str
    admissible: bool
    block_reason: str = ""
    reliability: float = 1.0
    score: float = 0.5
    samples: int = 0
    p75_ms: float | None = None


def invalidate_reliability_cache() -> None:
    _REL_CACHE.clear()


def breaker_reliability(engine: str) -> float:
    """从熔断器读取引擎可靠度系数（带 30s 进程内缓存）。"""
    now = time.time()
    cached = _REL_CACHE.get(engine)
    if cached and cached[1] > now:
        return cached[0]
    factor = 1.0
    try:
        from circuit_breaker import get_breaker
        st = get_breaker().status(engine)
        state = st.get("state")
        if state == engine_states.BREAKER_DISABLED:
            factor = 0.5
        elif state == engine_states.BREAKER_OPEN:
            factor = 0.7
        elif state == engine_states.BREAKER_HALF_OPEN:
            factor = 0.85
        if int(st.get("failures") or 0) >= 5:
            factor = min(factor, 0.8)
        if st.get("suspected_stale"):
            factor = min(factor, 0.7)
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        factor = 1.0
    if len(_REL_CACHE) >= _REL_MAX:
        expired = [k for k, v in _REL_CACHE.items() if v[1] <= now]
        for k in expired:
            _REL_CACHE.pop(k, None)
        if len(_REL_CACHE) >= _REL_MAX:
            _REL_CACHE.pop(next(iter(_REL_CACHE)), None)
    _REL_CACHE[engine] = (factor, now + _REL_TTL_S)
    return factor


def latency_p75(engine: str, *, min_samples: int = 5) -> float | None:
    """查询引擎历史 P75 延迟（ms），样本不足返回 None。"""
    try:
        from adaptive import get_learner
        val = get_learner().latency_percentile(engine, p=0.75, min_samples=min_samples)
        return float(val) if val is not None and val > 0 else None
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        return None


# 乙：慢源延迟折扣封顶。通用池排序原 λ=0.04 使 p75=6000ms 仅折扣约两成，
# 实测 x_trending p50≈4.9s、firecrawl/uapi/exa 均在 1.5s 以上；抬到 0.12 后
# 6s 折扣约六成、2s 约两成，健康快源（yuanbao p75≈0.6s）几乎不受影响。
# 仅作用于通用池排序（source_selection）；router_select 与 argo-rank 真源
# 保持默认 0.04 不动，垂类显式/确定性源不经此路径，天然护栏。
_LATENCY_LAMBDA_SLOW_CAP = 0.12


def posterior_utility(
    prior: float,
    score: float,
    samples: int,
    *,
    p75_ms: float | None = None,
    prior_strength: float = 3.0,
    latency_lambda: float = 0.04,
    explore: bool = False,
    rng: random.Random | None = None,
) -> float:
    """Beta-Bernoulli 后验质量 × 延迟折扣效用（真源 argo_rank.select.algebra）。"""
    return _posterior_utility(
        prior,
        score,
        samples,
        p75_ms=p75_ms,
        prior_strength=prior_strength,
        latency_lambda=latency_lambda,
        explore=explore,
        rng=rng,
    )


def slow_capped_utility(
    prior: float,
    score: float,
    samples: int,
    *,
    p75_ms: float | None = None,
    prior_strength: float = 3.0,
) -> float:
    """通用池专用：慢源封顶版后验效用（健康分化 + 更高延迟折扣）。"""
    return posterior_utility(
        prior,
        score,
        samples,
        p75_ms=p75_ms,
        prior_strength=prior_strength,
        latency_lambda=_LATENCY_LAMBDA_SLOW_CAP,
    )


def _breaker_blocked_readonly(engine: str) -> bool:
    """只读熔断判据（不推进 half-open 探测槽、不翻转 disabled）。"""
    try:
        from circuit_breaker import get_breaker
        st = get_breaker().status(engine)
    except Exception:
        return False
    if not engine_states.is_breaker_routable(st.get("state")):
        return True
    return int(st.get("cooldown_remain") or 0) > 0


def _is_paid_tier(engine: str) -> bool:
    """引擎是否计费档（cost_tier ∈ paid/api）——配额不可读时决定 fail-closed/fail-open。"""
    try:
        from config import cost_tier_of
        return cost_tier_of(engine) in ("paid", "api")
    except Exception:
        return False


def _check_layers(engine: str) -> tuple[bool, str]:
    """env / admission / quota / lifecycle / breaker 五层硬门禁（原因码逐层可辨）。

    配额层失败语义：计费档（cost_tier ∈ paid/api）fail-closed（quota_error 拒绝），
    免费档 fail-open（配额模块不可读不阻断可用性，只记 debug 日志）。
    """
    try:
        from engine_env import is_engine_allowed_by_env, missing_env_for
        if missing_env_for(engine):
            return False, "missing_env"
        if not is_engine_allowed_by_env(engine):
            return False, "env_disabled"
    except Exception as exc:
        _LOG.debug("引擎 env 准入检查异常按禁止处理: %s", type(exc).__name__)
        return False, "env_error"
    try:
        from engine_admission import is_blocked
        if is_blocked(engine):
            return False, "admission_blocked"
    except Exception as exc:
        _LOG.debug("引擎准入 is_blocked 检查异常按禁止处理: %s", type(exc).__name__)
        return False, "admission_error"
    try:
        from quota import get_quota_manager
        if get_quota_manager().is_hard_down(engine):
            return False, "hard_down"
    except Exception as exc:
        _LOG.debug("配额检查异常（计费档 fail-closed，免费档 fail-open）: %s", type(exc).__name__)
        if _is_paid_tier(engine):
            return False, "quota_error"
    try:
        from source_lifecycle import is_quarantined
        if is_quarantined(engine):
            return False, "quarantined"
    except Exception:
        pass
    if _breaker_blocked_readonly(engine):
        return False, "breaker_open"
    return True, ""


def check_paid_gate(engine: str, *, mode: str, paid_candidates: frozenset[str], paid_enabled: bool) -> tuple[bool, str]:
    """付费候选源的统一准入闸门（白名单/模式/开关 + env/admission/quota/lifecycle/breaker）。"""
    if engine not in paid_candidates or mode in ("fast", "budget"):
        return False, "mode_or_not_paid"
    if not paid_enabled:
        return False, "paid_disabled"
    return _check_layers(engine)


def check_engine_gate(
    engine: str,
    *,
    mode: str = "auto",
    enabled: set[str] | None = None,
    paid_candidates: frozenset[str] = frozenset(),
    paid_enabled: bool = True,
) -> tuple[bool, str]:
    """单引擎统一准入闸门：付费候选走 check_paid_gate，其余走 enabled + 五层硬门禁。"""
    if engine in paid_candidates:
        return check_paid_gate(engine, mode=mode, paid_candidates=paid_candidates, paid_enabled=paid_enabled)
    if enabled is not None and engine not in enabled:
        return False, "disabled"
    return _check_layers(engine)


def evaluate_candidates(
    candidates: Iterable[str],
    *,
    enabled: set[str],
    mode: str = "auto",
    paid_candidates: frozenset[str] = frozenset(),
    paid_enabled: bool = True,
) -> list[tuple[str, bool, str]]:
    """逐候选给出 (engine, 可用, 原因码)——filter 与诊断共用同一份判定。"""
    out: list[tuple[str, bool, str]] = []
    qm = None
    quota_broken = False
    try:
        from quota import get_quota_manager
        qm = get_quota_manager()
    except Exception as exc:
        quota_broken = True
        _LOG.debug("quota 管理器不可读（计费档 fail-closed，免费档 fail-open）: %s", type(exc).__name__)
    exhausted: set[str] = set()
    if qm is not None:
        try:
            exhausted = set(qm.remote_exhausted_marks())
        except Exception as exc:
            quota_broken = True
            _LOG.debug("quota 远端耗尽标记不可读（计费档 fail-closed，免费档 fail-open）: %s", type(exc).__name__)
    for eng in candidates:
        if eng in enabled:
            if eng in exhausted:
                out.append((eng, False, "quota_exhausted"))
                continue
            if quota_broken and _is_paid_tier(eng):
                out.append((eng, False, "quota_error"))
                continue
            if mode in ("fast", "budget") and qm is not None:
                try:
                    if not qm.is_available(eng, mode=mode):
                        out.append((eng, False, "quota_unavailable"))
                        continue
                except Exception as exc:
                    _LOG.debug("quota 可用性过滤异常（计费档 fail-closed，免费档 fail-open）: %s", type(exc).__name__)
                    if _is_paid_tier(eng):
                        out.append((eng, False, "quota_error"))
                        continue
            out.append((eng, True, ""))
            continue
        ok, reason = check_engine_gate(
            eng, mode=mode, enabled=enabled, paid_candidates=paid_candidates, paid_enabled=paid_enabled
        )
        out.append((eng, ok, reason))
    return out


def filter_usable_candidates(
    candidates: Iterable[str],
    *,
    enabled: set[str],
    mode: str = "auto",
    paid_candidates: frozenset[str] = frozenset(),
    paid_enabled: bool = True,
) -> list[str]:
    """统一收口配额耗尽、fast/budget 配额门禁与付费白名单准入（原因码见 evaluate_candidates）。"""
    rows = evaluate_candidates(
        candidates, enabled=enabled, mode=mode, paid_candidates=paid_candidates, paid_enabled=paid_enabled
    )
    return [eng for eng, ok, _ in rows if ok]


def snapshot_engine(
    engine: str,
    *,
    enabled: set[str],
    mode: str = "auto",
    domain: str = "general_search",
    lang: str = "",
    purpose: str = "daily",
    paid_candidates: frozenset[str] = frozenset(),
    paid_enabled: bool = True,
    score_fn: Callable[[str, str, str, str], tuple[float, int]] | None = None,
) -> EngineStateSnapshot:
    """返回单个引擎的六层统一只读快照（供路由与诊断复用）。"""
    rows = evaluate_candidates(
        [engine], enabled=enabled, mode=mode, paid_candidates=paid_candidates, paid_enabled=paid_enabled
    )
    admissible = bool(rows and rows[0][1])
    reason = "" if admissible else (rows[0][2] if rows else "")
    if score_fn is None:
        try:
            from adaptive import get_learner
            score, samples = get_learner().get_score_with_samples(engine, domain, lang, purpose)
        except Exception:
            score, samples = 0.5, 0
    else:
        try:
            score, samples = score_fn(engine, domain, lang, purpose)
        except Exception:
            score, samples = 0.5, 0
    return EngineStateSnapshot(
        engine=engine,
        admissible=admissible,
        block_reason=reason,
        reliability=breaker_reliability(engine),
        score=float(score),
        samples=int(samples or 0),
        p75_ms=latency_p75(engine),
    )
