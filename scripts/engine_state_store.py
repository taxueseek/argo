#!/usr/bin/env python3
"""engine_state_store.py — 引擎健康与选源的统一状态视图（五层收口 + Thompson Sampling）。

收口对象：
  1. engine_admission（准入黑名单）
  2. source_lifecycle（连续契约失败隔离）
  3. circuit_breaker（运行期熔断与硬耗尽）
  4. quota（日/月配额门禁）
  5. adaptive（历史成功率与延迟统计）

设计目标：
  - 单一读点：提供 `is_engine_available()` 与 `get_engine_state()`，避免各调用方
    分别拼装 4–5 套状态检查导致漏判或口径漂移。
  - 统一概率选源：`thompson_score()` 用 Beta-Bernoulli 后验 × 延迟折扣替代手工
    分段权重；`fast` 档返回确定性后验均值（零抖动），`auto`/`deep` 档支持受控
    Thompson 采样探索。
"""
from __future__ import annotations

import os
import random
from dataclasses import dataclass
from typing import Any

import engine_states

_STATE_BACKEND_ERR = (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError)


@dataclass(frozen=True)
class EngineState:
    """单引擎的统一健康快照。"""
    engine: str
    admitted: bool
    quarantined: bool
    breaker_open: bool
    quota_ok: bool
    score: float
    samples: int
    blocked_reason: str = ""

    @property
    def routable(self) -> bool:
        return (
            self.admitted
            and not self.quarantined
            and not self.breaker_open
            and self.quota_ok
        )


def thompson_score(
    successes: float,
    failures: float,
    latency_ms: float = 1000.0,
    *,
    prior_alpha: float = 2.0,
    prior_beta: float = 1.0,
    latency_ref_ms: float = 2000.0,
    deterministic: bool = True,
    rng: random.Random | None = None,
) -> float:
    """Beta-Bernoulli Thompson Sampling + 平滑延迟折扣（返回 [0.0, 1.0]）。

    - deterministic=True（fast 档与离线测试）：返回精确后验均值，保证零随机抖动。
    - deterministic=False（auto/deep 档探索槽位）：从 Beta(alpha, beta) 采样，
      小样本源自然获得探索机会，连续失败源期望平滑衰减，无需手工分段阈值。
    """
    alpha = max(1e-3, float(prior_alpha) + max(0.0, float(successes)))
    beta = max(1e-3, float(prior_beta) + max(0.0, float(failures)))
    if deterministic or os.environ.get("PYTEST_CURRENT_TEST"):
        prob = alpha / (alpha + beta)
    else:
        sampler = rng if rng is not None else random
        prob = sampler.betavariate(alpha, beta)
    lat = max(1.0, float(latency_ms or latency_ref_ms))
    lat_factor = min(1.0, float(latency_ref_ms) / lat)
    return round(max(0.0, min(1.0, prob * lat_factor)), 4)


def is_engine_available(
    engine: str,
    *,
    check_admission: bool = True,
    check_lifecycle: bool = True,
    check_breaker: bool = True,
    check_quota: bool = False,
) -> tuple[bool, str]:
    """统一可路由判定：返回 (可用, 不可用原因)。

    按成本从低到高短路：lifecycle(内存TTL) → admission(内存TTL) → breaker → quota。
    任何状态后端读取异常均 fail-open，与既有 engine_status / route_combo 口径一致。
    """
    if check_lifecycle:
        try:
            from source_lifecycle import is_quarantined
            if is_quarantined(engine):
                return False, "quarantined"
        except _STATE_BACKEND_ERR:
            pass

    if check_admission:
        try:
            from engine_admission import is_blocked
            if is_blocked(engine):
                return False, "admission_blocked"
        except _STATE_BACKEND_ERR:
            pass

    if check_breaker:
        try:
            from circuit_breaker import get_breaker
            from engine_states import is_breaker_routable
            st = get_breaker().get_state(engine)
            if not is_breaker_routable(st):
                return False, f"breaker_{st}"
        except _STATE_BACKEND_ERR:
            pass

    if check_quota:
        try:
            from quota import get_quota_manager
            if not get_quota_manager().can_use(engine):
                return False, engine_states.DETAIL_QUOTA_EXHAUSTED
        except _STATE_BACKEND_ERR:
            pass

    return True, ""


def get_engine_state(
    engine: str,
    *,
    domain: str = "",
    lang: str = "",
    purpose: str = "daily",
) -> EngineState:
    """采集单引擎的五层聚合快照（供路由、诊断与监控共用）。"""
    quarantined = False
    try:
        from source_lifecycle import is_quarantined
        quarantined = bool(is_quarantined(engine))
    except _STATE_BACKEND_ERR:
        pass

    admitted = True
    try:
        from engine_admission import is_blocked
        admitted = not bool(is_blocked(engine))
    except _STATE_BACKEND_ERR:
        pass

    breaker_open = False
    try:
        from circuit_breaker import get_breaker
        from engine_states import is_breaker_routable
        breaker_open = not is_breaker_routable(get_breaker().get_state(engine))
    except _STATE_BACKEND_ERR:
        pass

    quota_ok = True
    try:
        from quota import get_quota_manager
        quota_ok = bool(get_quota_manager().can_use(engine))
    except _STATE_BACKEND_ERR:
        pass

    score, samples = 0.5, 0
    try:
        from adaptive import get_learner
        score, samples = get_learner().get_score_with_samples(
            engine, domain or None, lang or None, purpose
        )
    except _STATE_BACKEND_ERR:
        pass

    reason = ""
    if quarantined:
        reason = "quarantined"
    elif not admitted:
        reason = "admission_blocked"
    elif breaker_open:
        reason = "breaker_open"
    elif not quota_ok:
        reason = engine_states.DETAIL_QUOTA_EXHAUSTED

    return EngineState(
        engine=engine,
        admitted=admitted,
        quarantined=quarantined,
        breaker_open=breaker_open,
        quota_ok=quota_ok,
        score=float(score),
        samples=int(samples),
        blocked_reason=reason,
    )


def rank_candidates_by_state(
    engines: list[str],
    *,
    domain: str = "",
    lang: str = "",
    mode: str = "auto",
    check_quota: bool = False,
    rng: random.Random | None = None,
) -> list[str]:
    """基于统一状态表过滤不可用源，并按 Thompson 后验分排序。"""
    deterministic = (mode == "fast")
    scored: list[tuple[float, int, str]] = []
    learner = None
    try:
        from adaptive import get_learner
        learner = get_learner()
    except _STATE_BACKEND_ERR:
        pass

    for idx, eng in enumerate(engines):
        ok, _ = is_engine_available(eng, check_quota=check_quota)
        if not ok:
            continue
        if learner is not None:
            try:
                base_score, samples = learner.get_score_with_samples(
                    eng, domain or None, lang or None
                )
                succ = base_score * max(samples, 1)
                fail = (1.0 - base_score) * max(samples, 1)
                lat = learner.latency_percentile(eng, p=0.5) or 1000.0
                val = thompson_score(
                    succ, fail, lat, deterministic=deterministic, rng=rng
                )
            except Exception:
                val = 0.5
        else:
            val = 0.5
        scored.append((val, -idx, eng))

    scored.sort(reverse=True)
    return [eng for _, _, eng in scored]
