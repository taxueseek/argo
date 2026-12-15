#!/usr/bin/env python3
"""router_select.py — 选源代数：SourceView → 硬门禁 → 效用 → 家族 MMR。

设计约束（与 AGENTS.md 的工程纪律一致）：

- 纯计算，无网络。状态读取全部惰性导入，失败按「可用」降级（fail-open）。
- 排序确定性：相同输入得到相同顺序，不使用随机数；低样本探索用确定性 UCB。
- 默认启用（``ARGO_ROUTER_V2=on``）把选源代数顺序写回路由决策；
  ``ARGO_ROUTER_V2=shadow`` 退回只记影子差异，``=off`` 完全关闭。
- 影子日志只记引擎名与差异，不记查询词；写盘走 usage_log 的既有脱敏与轮转。

历史位置：`route_combo._get_engines_combo` 里的过滤是「按段落写 if」，
每加一个准入条件就多一段，且各段顺序本身就是隐式契约。本模块把同一批
事实收成一次视图，再用一个选择函数排序，供影子对比与后续切换使用。
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import math
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

import engine_states

_LOG = logging.getLogger("unified_search.router_select")

# 一次 build_views 期间读取失败的状态层。各层读取失败的兜底值都是「放行」
# （配额读不到 = 没有源耗尽，熔断读不到 = 全部可路由），shadow 模式下只影响对比记录，
# on 模式下却会把没过门禁的源排到前面，所以 on 模式遇到读取失败直接放弃本次重排。
_FAILED_READS: contextvars.ContextVar[set[str] | None] = contextvars.ContextVar("router_select_failed_reads", default=None)


class StateReadError(RuntimeError):
    """on 模式下有状态层读取失败：新顺序不可信，调用方保持原顺序。"""


def _note_failed_read(layer: str) -> None:
    bucket = _FAILED_READS.get()
    if bucket is not None:
        bucket.add(layer)


@dataclass
class _SelectionSession:
    """一次路由请求内的状态快照：同一引擎只读一次配额/熔断/评分/环境。

    没有会话时（单测、诊断入口）仍逐次读取，行为与旧版一致；路由入口
    `route_query` 用 `selection_session()` 建一个，`_get_engines_combo`
    的过滤与收尾排序共用同一批视图，不再各读一遍。
    """

    specs: dict[str, dict[str, Any]] | None = None
    quota_manager: Any = None
    quota_loaded: bool = False
    exhausted: set[str] = field(default_factory=set)
    hard_down: set[str] = field(default_factory=set)
    available: dict[tuple[str, str], bool] = field(default_factory=dict)
    breakers: dict[str, tuple[bool, str]] = field(default_factory=dict)
    scores: dict[tuple[str, str, str, str], tuple[float, int]] = field(default_factory=dict)
    p75: dict[str, float | None] = field(default_factory=dict)
    views: dict[tuple[str, str, str, str], SourceView] = field(default_factory=dict)
    env_allowed: dict[str, bool] = field(default_factory=dict)
    missing_env: dict[str, tuple[str, ...]] = field(default_factory=dict)
    deps: dict[str, tuple[bool, tuple[str, ...]]] = field(default_factory=dict)
    quarantined: set[str] | None = None
    combo_breakers: dict[str, bool] = field(default_factory=dict)
    families: dict[str, str] = field(default_factory=dict)
    langs: dict[tuple[str, str], bool] = field(default_factory=dict)
    costs: dict[str, float] = field(default_factory=dict)
    config_public: dict[str, Any] | None = None
    config_validated: dict[bool, tuple[dict[str, Any], dict[str, dict[str, Any]]]] = field(default_factory=dict)
    breaker_fresh_ids: set[int] = field(default_factory=set)


_ACTIVE_SESSION: contextvars.ContextVar[_SelectionSession | None] = contextvars.ContextVar(
    "router_select_session", default=None
)


@contextlib.contextmanager
def selection_session():
    """为一次路由请求建立共享状态快照的作用域。"""
    token = _ACTIVE_SESSION.set(_SelectionSession())
    try:
        yield _ACTIVE_SESSION.get()
    finally:
        _ACTIVE_SESSION.reset(token)


def current_session() -> _SelectionSession | None:
    return _ACTIVE_SESSION.get()


def _specs_for_session(specs: dict[str, dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    session = _ACTIVE_SESSION.get()
    if specs is not None:
        return specs
    if session is not None and session.specs is not None:
        return session.specs
    loaded = _safe_specs(None)
    if session is not None:
        session.specs = loaded
    return loaded


def quota_state(manager: Any = None) -> tuple[set[str], set[str]]:
    """批量读取 (远程耗尽, 硬降级)；同一路由会话内只真读一次。"""
    session = _ACTIVE_SESSION.get()
    if session is not None and session.quota_loaded:
        return session.exhausted, session.hard_down
    exhausted, hard_down = _quota_state(manager)
    if session is not None:
        session.exhausted = exhausted
        session.hard_down = hard_down
        session.quota_loaded = True
        if manager is not None:
            session.quota_manager = manager
    return exhausted, hard_down


def quota_available(engine: str, mode: str, manager: Any = None) -> bool:
    """配额可用性（同一会话按引擎缓存）；无 manager 时沿用全局单例。"""
    session = _ACTIVE_SESSION.get()
    key = (engine, mode)
    if session is not None and manager is None and session.quota_manager is not None:
        manager = session.quota_manager
    if session is not None and key in session.available:
        return session.available[key]
    try:
        if manager is None:
            from quota import get_quota_manager
            manager = get_quota_manager()
        ok = bool(manager.is_available(engine, mode=mode))
    except Exception:
        _note_failed_read("quota")
        ok = True
    if session is not None:
        session.available[key] = ok
    return ok


# 硬门禁原因：前四个复用 CLI 展示词表（engine_states），其余是本层新增的拒绝原因。
GATE_LANG_MISMATCH = "lang_mismatch"
GATE_EXPLICIT_ONLY = "explicit_only"
GATE_PAID_BLOCKED = "paid_blocked"
GATE_DEAD = "dead"
GATE_REASONS = frozenset(
    {
        engine_states.ENGINE_BLOCK_DISABLED,
        engine_states.ENGINE_BLOCK_MISSING_ENV,
        engine_states.ENGINE_BLOCK_MISSING_DEPS,
        engine_states.ENGINE_BLOCK_QUOTA_EXHAUSTED,
        engine_states.ENGINE_BLOCK_NOT_ROUTABLE,
        GATE_LANG_MISMATCH,
        GATE_EXPLICIT_ONLY,
        GATE_PAID_BLOCKED,
        GATE_DEAD,
    }
)

_DEFAULT_ROUTER_SHADOW_SAMPLE_RATE = 20
_ROUTER_MMR_LAMBDA = 0.15
_SELECT_UCB = 0.10
_DEAD_FLOOR = 0.15
_FAST_COST_FLOOR = 0.85

_shadow_counter = 0


@dataclass(frozen=True)
class SourceView:
    """单个源在本次请求下的事实快照（只读，不承载决策）。"""

    engine: str
    enabled: bool = True
    env_allowed: bool = True
    missing_env: tuple[str, ...] = ()
    missing_deps: tuple[str, ...] = ()
    quota_exhausted: bool = False
    hard_down: bool = False
    breaker_routable: bool = True
    quarantined: bool = False
    explicit_only: bool = False
    family: str = "web_general"
    lang_allowed: bool = True
    coverage: tuple[str, ...] = ()
    cost_factor: float = 1.0
    prior: float = 0.5
    score: float = 0.5
    samples: int = 0
    p75_ms: float | None = None


@dataclass(frozen=True)
class SelectionResult:
    """排序结果与逐源效用（供影子日志与测试使用）。"""

    order: tuple[str, ...]
    utility: dict[str, float] = field(default_factory=dict)


def router_mode() -> str:
    """解析 ``ARGO_ROUTER_V2``：on / shadow / off，默认 on。"""
    raw = os.environ.get("ARGO_ROUTER_V2", "").strip().lower()
    if raw in ("0", "off", "false", "no", "disable", "disabled"):
        return "off"
    if raw == "shadow":
        return "shadow"
    return "on"


def _shadow_sample_rate() -> int:
    try:
        return max(1, int(str(os.environ.get("ARGO_ROUTER_SHADOW_SAMPLE_RATE", "")).strip() or _DEFAULT_ROUTER_SHADOW_SAMPLE_RATE))
    except (TypeError, ValueError):
        return _DEFAULT_ROUTER_SHADOW_SAMPLE_RATE


def should_sample_shadow() -> bool:
    """影子对比按固定间隔采样，避免每次路由都付出视图构建成本。"""
    global _shadow_counter
    if router_mode() != "shadow":
        return False
    rate = _shadow_sample_rate()
    _shadow_counter += 1
    return rate <= 1 or _shadow_counter % rate == 0


def _mmr_lambda() -> float:
    try:
        value = float(str(os.environ.get("ARGO_ROUTER_MMR_LAMBDA", "")).strip() or _ROUTER_MMR_LAMBDA)
    except (TypeError, ValueError):
        return _ROUTER_MMR_LAMBDA
    return min(1.0, max(0.0, value))


def _ucb_bonus() -> float:
    try:
        value = float(str(os.environ.get("ARGO_SELECT_UCB", "")).strip() or _SELECT_UCB)
    except (TypeError, ValueError):
        return _SELECT_UCB
    return max(0.0, value)


def _safe_specs(specs: dict[str, dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    if specs is not None:
        return specs
    try:
        from config import get_engines

        loaded = get_engines()
        return {k: v for k, v in (loaded or {}).items() if isinstance(v, dict)}
    except Exception as exc:
        _LOG.debug("引擎声明读取失败，按空声明继续: %s", type(exc).__name__)
        return {}


def _missing_env(engine: str, spec: dict[str, Any]) -> tuple[str, ...]:
    session = _ACTIVE_SESSION.get()
    if session is not None and engine in session.missing_env:
        return session.missing_env[engine]
    try:
        from engine_env import missing_env_for

        result = tuple(str(x) for x in (missing_env_for(engine, spec) or ()))
    except Exception:
        _note_failed_read("env")
        result = ()
    if session is not None:
        session.missing_env[engine] = result
    return result


def _env_allowed(engine: str) -> bool:
    session = _ACTIVE_SESSION.get()
    if session is not None and engine in session.env_allowed:
        return session.env_allowed[engine]
    try:
        from engine_env import is_engine_allowed_by_env

        result = bool(is_engine_allowed_by_env(engine))
    except Exception:
        _note_failed_read("env")
        result = True
    if session is not None:
        session.env_allowed[engine] = result
    return result


def _dep_status(spec: dict[str, Any], engine: str = "") -> tuple[bool, tuple[str, ...]]:
    if not spec.get("requires"):
        return True, ()
    session = _ACTIVE_SESSION.get()
    if engine and session is not None and engine in session.deps:
        return session.deps[engine]
    try:
        from engine_requires import requires_status

        status = requires_status(spec)
        result = (bool(status.get("dep_ready", True)), tuple(str(x) for x in (status.get("missing_deps") or ())))
    except Exception:
        _note_failed_read("deps")
        result = (True, ())
    if engine and session is not None:
        session.deps[engine] = result
    return result


def _breaker_status(engine: str) -> tuple[bool, str]:
    session = _ACTIVE_SESSION.get()
    if session is not None and engine in session.breakers:
        return session.breakers[engine]
    try:
        from circuit_breaker import get_breaker

        breaker = get_breaker()
        status = breaker.status(engine)
        state = str(status.get("state") or engine_states.BREAKER_CLOSED)
        if hasattr(breaker, "is_dispatchable"):
            # 只读判定（不推进 half-open 探测槽）：与 route_combo 的选源准入同口径。
            routable = bool(breaker.is_dispatchable(engine))
        elif state in (engine_states.BREAKER_OPEN, engine_states.BREAKER_DISABLED):
            # 冷却到期即保留 half-open 探测资格；冷却中才剔除。
            routable = int(status.get("cooldown_remain") or 0) <= 0
        else:
            routable = engine_states.is_breaker_routable(state) and int(status.get("cooldown_remain") or 0) <= 0
        result = (routable, state)
    except Exception:
        _note_failed_read("breaker")
        result = (True, engine_states.BREAKER_CLOSED)
    if session is not None:
        session.breakers[engine] = result
    return result


def _quota_state(manager: Any = None) -> tuple[set[str], set[str]]:
    """返回 (远程耗尽集合, 硬降级集合)，一次读取供整批视图复用。"""
    try:
        if manager is None:
            from quota import get_quota_manager

            manager = get_quota_manager()
        exhausted: set[str] = set()
        try:
            exhausted = set((manager.remote_exhausted_marks() or {}).keys())
        except Exception:
            _note_failed_read("quota")
            exhausted = set()
        hard: set[str] = set()
        bulk = getattr(manager, "hard_down_engines", None)
        try:
            hard = set(bulk() or ()) if callable(bulk) else set()
        except Exception:
            _note_failed_read("hard_down")
            hard = set()
        return exhausted, hard
    except Exception:
        _note_failed_read("quota")
        return set(), set()


def _family(engine: str, spec: dict[str, Any]) -> str:
    session = _ACTIVE_SESSION.get()
    if session is not None and engine in session.families:
        return session.families[engine]
    try:
        from engine_families import family_of

        result = str(family_of(engine, spec) or "web_general")
    except Exception:
        _note_failed_read("family")
        result = str(spec.get("family") or "web_general")
    if session is not None:
        session.families[engine] = result
    return result


def _lang_allowed(engine: str, lang: str, spec: dict[str, Any]) -> bool:
    if not lang:
        return True
    session = _ACTIVE_SESSION.get()
    key = (engine, lang)
    if session is not None and key in session.langs:
        return session.langs[key]
    try:
        from engine_families import lang_allows

        result = bool(lang_allows(engine, lang, spec))
    except Exception:
        _note_failed_read("lang")
        result = True
    if session is not None:
        session.langs[key] = result
    return result


_COST_BY_TIER = {"free": 1.0, "low": 0.85, "api": 1.0, "paid": 0.6}


def _cost_factor(engine: str, spec: dict[str, Any] | None = None) -> float:
    session = _ACTIVE_SESSION.get()
    if session is not None and engine in session.costs:
        return session.costs[engine]
    tier = str((spec or {}).get("cost_tier") or "")
    if tier in _COST_BY_TIER:
        result = _COST_BY_TIER[tier]
    else:
        try:
            from config import get_cost_factor

            result = float(get_cost_factor(engine))
        except Exception:
            _note_failed_read("cost")
            result = 1.0
    if session is not None:
        session.costs[engine] = result
    return result


def build_views(
    engines: Iterable[str],
    *,
    specs: dict[str, dict[str, Any]] | None = None,
    enabled: set[str] | None = None,
    mode: str = "auto",
    lang: str = "",
    domain: str = "general_search",
    purpose: str = "daily",
    prior_fn: Callable[[str], float] | None = None,
    score_fn: Callable[[str, str, str, str], tuple[float, int]] | None = None,
    strict: bool = False,
) -> list[SourceView]:
    """把引擎名单收成只读视图；顺序与输入一致，重复项保留一次。

    strict=True（on 模式的重排路径）时，任一状态层读取失败即抛 StateReadError。
    """
    token = _FAILED_READS.set(set())
    try:
        views = _build_views(
            engines,
            specs=specs,
            enabled=enabled,
            mode=mode,
            lang=lang,
            domain=domain,
            purpose=purpose,
            prior_fn=prior_fn,
            score_fn=score_fn,
        )
        failed = set(_FAILED_READS.get() or ())
    finally:
        _FAILED_READS.reset(token)
    if failed:
        detail = ",".join(sorted(failed))
        if strict:
            _LOG.warning("选源代数：状态读取失败（%s），本次保持原顺序", detail)
            raise StateReadError(f"状态读取失败：{detail}")
        _LOG.debug("选源代数：状态读取失败（%s），按兜底值继续", detail)
    return views


def _session_quota(manager: Any) -> tuple[set[str], set[str]]:
    """按会话缓存 (远程耗尽, 硬降级)；兼容只实现部分方法的测试替身。"""
    session = _ACTIVE_SESSION.get()
    if session is not None and session.quota_loaded:
        return session.exhausted, session.hard_down
    if manager is None:
        try:
            from quota import get_quota_manager
            manager = get_quota_manager()
        except Exception:
            _note_failed_read("quota")
            return set(), set()
    exhausted: set[str] = set()
    marks = getattr(manager, "remote_exhausted_marks", None)
    if callable(marks):
        try:
            exhausted = set((marks() or {}).keys())
        except Exception:
            _note_failed_read("quota")
    hard: set[str] = set()
    bulk = getattr(manager, "hard_down_engines", None)
    if callable(bulk):
        try:
            hard = set(bulk() or ())
        except Exception:
            _note_failed_read("hard_down")
    elif hasattr(manager, "is_hard_down"):
        try:
            hard = {e for e in (_specs_for_session(None) or {}) if manager.is_hard_down(e)}
        except Exception:
            _note_failed_read("hard_down")
    if session is not None:
        session.exhausted = exhausted
        session.hard_down = hard
        session.quota_loaded = True
        session.quota_manager = manager
    return exhausted, hard


def _is_available(engine: str, mode: str, manager: Any) -> bool:
    session = _ACTIVE_SESSION.get()
    key = (engine, mode)
    if session is not None and key in session.available:
        return session.available[key]
    if manager is None:
        try:
            from quota import get_quota_manager
            manager = get_quota_manager()
        except Exception:
            return True
    try:
        ok = bool(manager.is_available(engine, mode=mode)) if hasattr(manager, "is_available") else True
    except Exception:
        ok = True
    if session is not None:
        session.available[key] = ok
    return ok


def filter_candidates(
    candidates: Iterable[str],
    *,
    enabled: set[str],
    mode: str = "auto",
    lang: str = "",
    domain: str = "general_search",
    purpose: str = "daily",
    quota_manager: Any = None,
    specs: dict[str, dict[str, Any]] | None = None,
    build_view_cache: bool = True,
) -> list[str]:
    """选源准入的唯一过滤入口：enabled → 配额 → 熔断，一步收口。

    `_get_engines_combo` 过去把这三层各写一遍、之后 `final_order` 再读一遍
    配额/熔断/自适应。现在同一路由会话里只构建一次 SourceView，过滤与
    收尾排序共用。测试或诊断直接调用（无会话）时仍即时读取，结果等价。
    """
    names = list(dict.fromkeys(str(e) for e in (candidates or ()) if str(e)))
    if not names:
        return []
    specs_map = _specs_for_session(specs)
    exhausted, hard_down = _session_quota(quota_manager)
    if build_view_cache:
        views = build_views(names, specs=specs_map, enabled=enabled, mode=mode, lang=lang, domain=domain, purpose=purpose)
        by_name = {v.engine: v for v in views}
    else:
        by_name = {}
    out = [e for e in names if e in enabled]
    if not out:
        return []
    alive = [e for e in out if e not in exhausted and e not in hard_down]
    if alive:
        out = alive
    available: list[str] = []
    for e in out:
        view = by_name.get(e)
        if quota_manager is None and view is not None:
            ok = not (view.quota_exhausted or view.hard_down)
        else:
            ok = _is_available(e, mode, quota_manager)
        if ok:
            available.append(e)
    if not available:
        return []
    usable: list[str] = []
    for e in available:
        view = by_name.get(e)
        if view is not None:
            routable = view.breaker_routable and not view.quarantined
        else:
            routable, _state = _breaker_status(e)
            routable = bool(routable)
        if routable:
            usable.append(e)
    return usable


def _build_views(
    engines: Iterable[str],
    *,
    specs: dict[str, dict[str, Any]] | None = None,
    enabled: set[str] | None = None,
    mode: str = "auto",
    lang: str = "",
    domain: str = "general_search",
    purpose: str = "daily",
    prior_fn: Callable[[str], float] | None = None,
    score_fn: Callable[[str, str, str, str], tuple[float, int]] | None = None,
) -> list[SourceView]:
    """把引擎名单收成只读视图；顺序与输入一致，重复项保留一次。"""
    specs_map = _specs_for_session(specs)
    names: list[str] = []
    seen: set[str] = set()
    for name in engines:
        engine = str(name or "").strip()
        if not engine or engine in seen:
            continue
        seen.add(engine)
        names.append(engine)
    if not names:
        return []
    enabled_set = set(names) if enabled is None else set(enabled)
    session = _ACTIVE_SESSION.get()
    if session is not None and session.quota_loaded:
        exhausted, hard_down = session.exhausted, session.hard_down
    else:
        if session is not None and session.quota_manager is not None:
            exhausted, hard_down = _quota_state(session.quota_manager)
            session.exhausted, session.hard_down, session.quota_loaded = exhausted, hard_down, True
        else:
            exhausted, hard_down = quota_state()
    view_session = _ACTIVE_SESSION.get()
    if view_session is not None and view_session.quarantined is not None:
        quarantined = view_session.quarantined
    else:
        try:
            from source_lifecycle import quarantined_engines

            quarantined = quarantined_engines()
        except Exception:
            _note_failed_read("quarantine")
            quarantined = set()
        if view_session is not None:
            view_session.quarantined = quarantined
    views: list[SourceView] = []
    for engine in names:
        vkey = (engine, mode, lang, domain, purpose)
        if view_session is not None and vkey in view_session.views and prior_fn is None and score_fn is None:
            cached_view = view_session.views[vkey]
            if (engine in enabled_set) == cached_view.enabled:
                views.append(cached_view)
                continue
        spec = specs_map.get(engine) or {}
        dep_ready, missing_deps = _dep_status(spec, engine)
        breaker_routable, _breaker_state = _breaker_status(engine)
        score, samples = 0.5, 0
        p75_ms: float | None = None
        skey = (engine, domain, lang, purpose)
        if session is not None and skey in session.scores:
            score, samples = session.scores[skey]
            p75_ms = session.p75.get(engine)
        else:
            try:
                if score_fn is not None:
                    score, samples = score_fn(engine, domain, lang, purpose)
                else:
                    from adaptive import get_learner
                    score, samples = get_learner().get_score_with_samples(engine, domain, lang, purpose)
                from engine_state_view import latency_p75
                p75_ms = latency_p75(engine)
            except Exception:
                _note_failed_read("score")
                score, samples = 0.5, 0
            if session is not None:
                session.scores[skey] = (float(score), int(samples or 0))
                session.p75[engine] = p75_ms
        prior = 0.5
        if prior_fn is not None:
            try:
                prior = float(prior_fn(engine))
            except Exception:
                _note_failed_read("prior")
                prior = 0.5
        view = SourceView(
            engine=engine,
            enabled=engine in enabled_set,
            env_allowed=_env_allowed(engine),
            missing_env=_missing_env(engine, spec),
            missing_deps=(() if dep_ready else missing_deps),
            quota_exhausted=engine in exhausted,
            hard_down=engine in hard_down,
            breaker_routable=breaker_routable,
            quarantined=engine in quarantined,
            explicit_only=bool(spec.get("explicit_only")),
            family=_family(engine, spec),
            lang_allowed=_lang_allowed(engine, lang, spec),
            coverage=tuple(str(x) for x in (spec.get("coverage") or ())),
            cost_factor=_cost_factor(engine, spec),
            prior=prior,
            score=float(score),
            samples=int(samples or 0),
            p75_ms=p75_ms,
        )
        if view_session is not None and prior_fn is None and score_fn is None:
            view_session.views[vkey] = view
        views.append(view)
    return views


def gate_reason(
    view: SourceView,
    *,
    mode: str = "auto",
    lang: str = "",
    seeds: Sequence[str] = (),
) -> str | None:
    """硬门禁：返回第一个拒绝原因；通过返回 None。顺序即契约。"""
    seeded = set(seeds)
    if not view.enabled:
        return engine_states.ENGINE_BLOCK_DISABLED
    if not view.env_allowed or view.missing_env:
        return engine_states.ENGINE_BLOCK_MISSING_ENV
    if view.missing_deps:
        return engine_states.ENGINE_BLOCK_MISSING_DEPS
    if view.quota_exhausted or view.hard_down:
        return engine_states.ENGINE_BLOCK_QUOTA_EXHAUSTED
    if view.quarantined or not view.breaker_routable:
        return engine_states.ENGINE_BLOCK_NOT_ROUTABLE
    if lang and not view.lang_allowed:
        return GATE_LANG_MISMATCH
    if view.explicit_only and view.engine not in seeded:
        return GATE_EXPLICIT_ONLY
    if mode in ("fast", "budget") and view.cost_factor < _FAST_COST_FLOOR and view.engine not in seeded:
        return GATE_PAID_BLOCKED
    if view.score < _DEAD_FLOOR and view.engine not in seeded:
        return GATE_DEAD
    return None


def utility(view: SourceView, *, ucb: float = 0.0, total_samples: int = 0) -> float:
    """质量后验 × 延迟折扣；低样本可选确定性 UCB 奖励。"""
    try:
        from engine_state_view import posterior_utility

        base = posterior_utility(view.prior, view.score, view.samples, p75_ms=view.p75_ms)
    except Exception:
        base = max(0.0, float(view.score))
    if ucb > 0 and view.samples < 3:
        base += ucb * math.sqrt(math.log1p(max(0, int(total_samples))) / (1.0 + max(0, view.samples)))
    return float(base)


def similarity(left: SourceView, right: SourceView) -> float:
    """同族视为完全相似；异族按覆盖词 Jaccard 计重叠。"""
    if left.family == right.family:
        return 1.0
    a, b = set(left.coverage), set(right.coverage)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def select_order(
    views: Sequence[SourceView],
    *,
    seeds: Sequence[str] = (),
    mmr_lambda: float | None = None,
    ucb: float | None = None,
) -> SelectionResult:
    """家族感知 MMR 排序：先放种子，再按效用减同族/同覆盖惩罚。"""
    unique: list[SourceView] = []
    by_engine: dict[str, SourceView] = {}
    for view in views:
        if view.engine in by_engine:
            continue
        by_engine[view.engine] = view
        unique.append(view)
    if not unique:
        return SelectionResult(order=())
    lam = _mmr_lambda() if mmr_lambda is None else max(0.0, min(1.0, float(mmr_lambda)))
    bonus = _ucb_bonus() if ucb is None else max(0.0, float(ucb))
    total_samples = sum(max(0, view.samples) for view in unique)
    scores = {view.engine: utility(view, ucb=bonus, total_samples=total_samples) for view in unique}
    index = {view.engine: pos for pos, view in enumerate(unique)}
    order: list[str] = []
    for seed in seeds:
        if seed in by_engine and seed not in order:
            order.append(seed)
    remaining = [view for view in unique if view.engine not in order]
    while remaining:
        best: SourceView | None = None
        best_key: tuple[float, int] | None = None
        for view in remaining:
            penalty = 0.0
            if order:
                penalty = max(similarity(view, by_engine[chosen]) for chosen in order)
            adjusted = scores[view.engine] - lam * penalty
            key = (adjusted, -index[view.engine])
            if best_key is None or key > best_key:
                best, best_key = view, key
        if best is None:
            break
        order.append(best.engine)
        remaining = [view for view in remaining if view.engine != best.engine]
    return SelectionResult(order=tuple(order), utility={name: round(scores[name], 6) for name in order})


def final_order(
    combo: Sequence[str],
    *,
    mode: str = "auto",
    lang: str = "",
    domain: str = "general_search",
    seeds: Sequence[str] = (),
) -> SelectionResult:
    """对已经过滤过的最终 combo 只做排序，不增删成员（切换期最小风险）。"""
    names = [str(x) for x in combo if str(x)]
    if len(names) <= 1:
        return SelectionResult(order=tuple(names))
    seed_list = tuple(seeds) if seeds else (names[0],)
    views = build_views(names, enabled=set(names), mode=mode, lang=lang, domain=domain, strict=(router_mode() == "on"))
    return select_order(views, seeds=seed_list)


def _diff(legacy: Sequence[str], candidate: Sequence[str]) -> dict[str, Any]:
    old, new = list(legacy), list(candidate)
    return {
        "legacy": old[:12],
        "candidate": new[:12],
        "same": old == new,
        "same_set": set(old) == set(new),
        "lead_changed": bool(old and new and old[0] != new[0]),
        "added": [x for x in new if x not in old][:8],
        "removed": [x for x in old if x not in new][:8],
    }


def record_shadow(
    *,
    domain: str | None,
    legacy: Sequence[str],
    candidate: Sequence[str],
    mode: str = "",
    lang: str = "",
) -> bool:
    """写一条影子对比记录。只含引擎名与差异，不含查询词。"""
    try:
        from usage_log import emit

        payload = {"domain": domain or "", "mode": mode, "lang": lang, **_diff(legacy, candidate)}
        return bool(emit("router_shadow", payload))
    except Exception:
        return False


def shadow_summary(n: int = 500, max_domains: int = 12) -> dict:
    """汇总最近的影子对比记录，回答「切换 on 之前新旧顺序差多少」。

    只读 router_shadow 日志（引擎名与差异，不含查询词）。记录按采样率写入，
    samples 是采样后的条数，不是路由总次数。
    """
    try:
        from usage_log import tail

        rows = [r for r in tail("router_shadow", n) if isinstance(r, dict) and "same" in r]
    except Exception:
        rows = []
    total = len(rows)

    def _rate(key: str) -> float | None:
        if not total:
            return None
        return round(sum(1 for r in rows if r.get(key)) / total, 3)

    by_domain: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("domain") or "")
        bucket = by_domain.setdefault(name, {"samples": 0, "same": 0, "lead_changed": 0})
        bucket["samples"] += 1
        bucket["same"] += 1 if row.get("same") else 0
        bucket["lead_changed"] += 1 if row.get("lead_changed") else 0
    ordered = sorted(by_domain.items(), key=lambda kv: (-kv[1]["samples"], kv[0]))[:max_domains]
    for bucket in by_domain.values():
        bucket["same_rate"] = round(bucket["same"] / bucket["samples"], 3)
    differing = [r for r in rows if not r.get("same")][-5:]
    return {
        "mode": router_mode(),
        "sample_rate": _shadow_sample_rate(),
        "samples": total,
        "same_rate": _rate("same"),
        "same_set_rate": _rate("same_set"),
        "lead_changed_rate": _rate("lead_changed"),
        "by_domain": {name: by_domain[name] for name, _ in ordered},
        "last_differences": [
            {
                "ts": r.get("ts"),
                "domain": r.get("domain"),
                "mode": r.get("mode"),
                "lang": r.get("lang"),
                "legacy": r.get("legacy"),
                "candidate": r.get("candidate"),
            }
            for r in differing
        ],
    }


def _domain_primary(domain: str) -> str | None:
    if not domain or domain == "general_search":
        return None
    try:
        from config import get_domains
        for cfg in get_domains() or ():
            if isinstance(cfg, dict) and cfg.get("name") == domain:
                prim = cfg.get("primary")
                return str(prim) if prim else None
    except Exception:
        return None
    return None


def _reorder_pinned(names: Sequence[str], *, mode: str, lang: str, domain: str) -> tuple[str, ...]:
    """只重排非 local_ 源，local_* 保持原位置（本机检索的顺序语义不变）。"""
    pinned = [name.startswith("local_") for name in names]
    movable = [name for name, is_pinned in zip(names, pinned) if not is_pinned]
    if len(movable) <= 1:
        return tuple(names)
    lead = names[0] if names[0] in movable else movable[0]
    seeds: list[str] = [lead]
    dom_primary = _domain_primary(domain)
    if dom_primary and dom_primary in movable and dom_primary not in seeds:
        seeds.append(dom_primary)
    result = final_order(movable, mode=mode, lang=lang, domain=domain, seeds=tuple(seeds))
    queue = iter(result.order)
    return tuple(name if is_pinned else next(queue) for name, is_pinned in zip(names, pinned))


def maybe_reorder_final(
    decision: dict[str, Any],
    *,
    request_mode: str = "auto",
    engine_override: str = "auto",
) -> dict[str, Any]:
    """路由收尾钩子：shadow 只记录，on 才写回顺序；任何异常保持原决策。"""
    mode = router_mode()
    if mode == "off":
        return decision
    if engine_override and engine_override != "auto":
        return decision
    # 研究档依赖 engines_boost 的显式前置顺序（topic profile 指定的取证源），
    # 重排会把它挤走；这一层不做任何干预。
    if decision.get("context") == "research":
        return decision
    combo = decision.get("engines_combo") or decision.get("engines") or []
    names = [str(x) for x in combo if str(x)]
    if len(names) <= 1:
        return decision
    features = decision.get("features") or {}
    lang = str(features.get("lang_override") or features.get("effective_lang") or features.get("primary_lang") or "")
    domain = str(decision.get("domain") or "general_search")
    shadow = mode == "shadow"
    if shadow and not should_sample_shadow():
        return decision
    try:
        candidate = _reorder_pinned(names, mode=request_mode, lang=lang, domain=domain)
    except Exception as exc:
        _LOG.debug("选源代数跳过（%s）", type(exc).__name__)
        return decision
    if shadow:
        record_shadow(domain=domain, legacy=names, candidate=candidate, mode=request_mode, lang=lang)
        return decision
    if candidate == tuple(names):
        return decision
    new = list(candidate)
    updated = dict(decision)
    updated["engines_combo"] = new
    if decision.get("engines") == names:
        updated["engines"] = new
    updated["engine"] = new[0]
    updated["engines_order_v2"] = {"legacy": names[:12], "order": new[:12]}
    reason = updated.get("reason")
    if isinstance(reason, str) and reason and "选源代数" not in reason:
        updated["reason"] = f"{reason} [选源代数重排]"
    return updated


def gate_reason_for(
    engine: str,
    *,
    spec: dict[str, Any] | None = None,
    mode: str = "auto",
    lang: str = "",
) -> str | None:
    """单引擎诊断入口：返回该源在当前模式下会被哪道硬门禁拦下。"""
    specs = {engine: spec} if isinstance(spec, dict) else None
    enabled = {engine} if not isinstance(spec, dict) or spec.get("enabled", True) else set()
    views = build_views([engine], specs=specs, enabled=enabled, mode=mode, lang=lang)
    if not views:
        return engine_states.ENGINE_BLOCK_NOT_ROUTABLE
    return gate_reason(views[0], mode=mode, lang=lang)
