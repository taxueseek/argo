#!/usr/bin/env python3
"""test_breaker_and_attribution_arch.py — 熔断半开自锁与归因退化架构门禁。

锁住 2026-11-28 架构复审定位并根治的两类日志高频顽疾：
1. 路由/兜底候选筛选层与执行层混用带写副作用的 breaker.allow()，导致同一引擎
   在 half_open / open 到期 / disabled 翻转时自我锁死为 half_open_probe_busy；
   以及 half_open 探测收到 empty 响应后未释放 half_open_probe_at。
2. engine_failure.py 产出的标准瞬时网络/5xx 码（connection-failed / http-5xx）
   经过 retry_policy / engine_dispatch 后退化为 error → unknown / unattributed。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import circuit_breaker  # noqa: E402
import engine_dispatch  # noqa: E402
import engine_states  # noqa: E402
import engines_base  # noqa: E402
import output_transparency  # noqa: E402
import retry_policy  # noqa: E402
import search_pipeline  # noqa: E402


def _write_cb(cb: circuit_breaker.CircuitBreaker, engines: dict) -> None:
    Path(cb._path).write_text(json.dumps({"engines": engines}), encoding="utf-8")
    cb._sig = None
    cb._fresh_locked()


def test_retry_policy_recognizes_engine_failure_transient_codes():
    """engine_failure 产出的标准网络/5xx 码必须归类为 timeout(transient)，不得退化为 error。"""
    for msg in (
        "connection-failed 未收到 HTTP 响应",
        "http-500",
        "http-502 HTTP 502",
        "http-503 Service Unavailable",
        "http-504 Gateway Timeout",
        "http-408",
    ):
        assert retry_policy.classify_error_status(msg) == engine_states.OUTCOME_TIMEOUT, msg


def test_engine_dispatch_network_note_maps_to_transient_not_unknown(monkeypatch):
    """engine_failure 记为 category=network / connection-failed 时，最终 failures 必须是 transient。"""
    from unittest.mock import MagicMock
    import search
    from cache import SearchCache

    class _AllowBreaker:
        def allow(self, eng): return True, "closed"
        def get_negative(self, *a, **k): return None
        def status(self, eng): return {"state": "closed"}
        def record_success(self, *a, **k): pass
        def record_failure(self, *a, **k): pass
        def record_note(self, *a, **k): pass
        def set_negative(self, *a, **k): pass
        def clear_negative(self, *a, **k): pass

    monkeypatch.setattr(search, "engine_search", lambda *a, **k: [])
    monkeypatch.setattr(circuit_breaker, "get_breaker", lambda: _AllowBreaker())
    monkeypatch.setattr(
        engines_base,
        "pop_failure_note",
        lambda eng: {
            "category": engine_states.FAILURE_NETWORK,
            "reason": "connection-failed",
            "detail": "未收到 HTTP 响应",
        },
    )
    import quota as _quota
    monkeypatch.setattr(_quota, "get_quota_manager", lambda: MagicMock())

    decision = {
        "engines_combo": ["hackernews"],
        "engines": ["hackernews"],
        "parallel": False,
        "domain": "english_tech",
        "engine": "hackernews",
    }
    out = search.execute_search(
        "test query", decision, max_results=5, timeout=5, depth="fast",
        cache=SearchCache(db_path=":memory:"), skip_cache=True, mode="fast",
    )
    outcomes = out.get("engine_outcomes") or []
    assert outcomes and outcomes[0]["status"] == engine_states.OUTCOME_TIMEOUT
    failures = output_transparency.build_failures(out)
    assert failures and failures[0]["category"] == "transient"


def test_fallback_candidates_do_not_consume_half_open_probe_token(tmp_path):
    """search_pipeline._fallback_candidates 筛选候选必须是纯读，不得抢占执行层的 half_open 探测槽。"""
    cb = circuit_breaker.CircuitBreaker(str(tmp_path / "cb.json"))
    _write_cb(cb, {
        "anysearch": {
            "state": engine_states.BREAKER_OPEN,
            "failures": 2,
            "opens": 1,
            "opened_at": time.time() - circuit_breaker.OPEN_SECONDS - 5,
        }
    })

    cands = search_pipeline._fallback_candidates(
        already=set(), available={"anysearch"}, breaker=cb
    )
    assert cands == ["anysearch"]
    allowed, reason = cb.allow("anysearch")
    assert allowed is True, f"expected probe allowed, got ({allowed}, {reason})"
    assert reason in ("half_open_probe", engine_states.BREAKER_HALF_OPEN)


def test_try_reenable_disabled_flips_state_without_locking_probe_slot(tmp_path):
    """disabled 冷却到期翻转到 half_open 不应预占 half_open_probe_at，下次真实 allow() 应立即放行。"""
    cb = circuit_breaker.CircuitBreaker(str(tmp_path / "cb.json"))
    _write_cb(cb, {
        "arxiv": {
            "state": engine_states.BREAKER_DISABLED,
            "failures": 4,
            "opens": 3,
            "disabled_at": time.time() - circuit_breaker.DISABLE_COOLDOWN_SECONDS - 10,
        }
    })

    flipped = cb.try_reenable_disabled("arxiv")
    assert flipped is True
    assert cb.status("arxiv")["state"] == engine_states.BREAKER_HALF_OPEN
    allowed, reason = cb.allow("arxiv")
    assert allowed is True, f"expected immediate probe after reenable flip, got ({allowed}, {reason})"


def test_half_open_empty_response_releases_probe_slot(tmp_path):
    """half_open 探测返回 empty（网络已通、只是该查询无结果）必须释放 half_open_probe_at。"""
    cb = circuit_breaker.CircuitBreaker(str(tmp_path / "cb.json"))
    _write_cb(cb, {
        "local_bing": {
            "state": engine_states.BREAKER_HALF_OPEN,
            "failures": 2,
            "opens": 1,
            "half_open_probe_at": time.time(),
        }
    })

    cb.record_failure("local_bing", kind=engine_states.BREAKER_KIND_EMPTY, query="rare query")
    allowed, reason = cb.allow("local_bing")
    assert allowed is True, f"expected probe slot released after empty, got ({allowed}, {reason})"
