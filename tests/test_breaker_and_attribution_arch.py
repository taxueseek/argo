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
    # 未配置返回值的 MagicMock 会让 remote_exhausted_marks() 对所有引擎都判真，
    # 污染 engine_status 的 1s routable 记忆并串味后续搜索用例。
    quota_stub = MagicMock()
    quota_stub.remote_exhausted_marks.return_value = {}
    quota_stub.is_hard_down.return_value = False
    monkeypatch.setattr(_quota, "get_quota_manager", lambda: quota_stub)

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


def test_consecutive_opens_stretch_probe_interval(tmp_path):
    """连续 open 的引擎把探测间隔逐级拉开（ENGINE_FAIL_COOLDOWNS 阶梯）。

    实测（2026-11-29）：本机不可达型源（octen/parallel_free）half_open 探测
    资格窗口一过就被 route 保留，每次搜索烧一次探测超时。阶梯让第 2 次 open
    起 cooldown_until 拉开探测间隔；探测成功转 closed 时 opens 清零即解除。
    """
    cb = circuit_breaker.CircuitBreaker(str(tmp_path / "cb.json"))
    kind = engine_states.BREAKER_KIND_TIMEOUT

    # opens 语义是「进入 open 的次数」：首败不开（<FAILURE_THRESHOLD），
    # 第 2 次失败 open#1，第 3 次（模拟探测再失败）open#2 → 阶梯 300s
    cb.record_failure("octen", kind=kind)
    cb.record_failure("octen", kind=kind)
    st = cb.status("octen")
    assert int(st.get("opens") or 0) == 1
    assert not st.get("cooldown_until"), "首次 open 不应进入阶梯"

    cb.record_failure("octen", kind=kind)
    st = cb.status("octen")
    assert int(st.get("opens") or 0) == 2
    remain = float(st.get("cooldown_remain") or 0)
    assert remain >= 295, f"第 2 次 open 后探测间隔未拉开（剩余 {remain:.0f}s）"
    # 拨老 opened_at 越过 OPEN_SECONDS：此时 is_dispatchable=False 必须由阶梯
    # cooldown_until 挡——60s 内 OPEN 态本来就不放行，曾造成单测假绿、
    # recovery 层 60s 后绕过阶梯反复真探测（2026-11-29 实测）
    cb._engines["octen"]["opened_at"] = time.time() - 120
    assert cb.is_dispatchable("octen") is False, "OPEN 态阶梯冷却未生效"

    # 阶梯递进：第 4 次失败 → open#3 → 900s
    cb.record_failure("octen", kind=kind)
    st = cb.status("octen")
    remain = float(st.get("cooldown_remain") or 0)
    assert remain >= 895, f"第 3 次 open 后阶梯未递进（剩余 {remain:.0f}s）"

    # 阶梯封顶：opens=4 → 1h，opens=5 → 6h，opens=6+ → 每日（与余额类 24h 同口径）
    for _expect_opens, _floor in ((4, 3595), (5, 21595), (6, 86395)):
        cb.record_failure("octen", kind=kind)
        st = cb.status("octen")
        assert int(st.get("opens") or 0) == _expect_opens
        remain = float(st.get("cooldown_remain") or 0)
        assert remain >= _floor, \
            f"opens={_expect_opens} 阶梯未到档（剩余 {remain:.0f}s，期望 ≥{_floor}s）"


def test_probe_success_resets_ladder(tmp_path):
    """探测成功转 closed 时 opens 清零，阶梯随之解除（恢复语义不变）。"""
    cb = circuit_breaker.CircuitBreaker(str(tmp_path / "cb.json"))
    kind = engine_states.BREAKER_KIND_TIMEOUT

    for _ in range(2):
        cb.record_failure("octen", kind=kind)
    assert cb.is_dispatchable("octen") is False

    cb.record_success("octen")
    st = cb.status("octen")
    assert int(st.get("opens") or 0) == 0
    assert cb.is_dispatchable("octen") is True, "探测成功后阶梯未解除"


def test_self_heal_overrides_cooldown_ladder_in_dispatchable_and_allow(tmp_path, monkeypatch):
    """环境/凭证指纹变更必须在路由层 is_dispatchable 与执行层 allow 同时穿透冷却阶梯，并清零残留冷却。"""
    import time
    cb = circuit_breaker.CircuitBreaker(str(tmp_path / "cb.json"))
    now = time.time()

    # 1. open + 6h 阶梯，切代理（env_fp 变更）→ is_dispatchable 必须立即返回 True
    cb._engines["octen"] = {
        "state": engine_states.BREAKER_OPEN,
        "opened_at": now - 10,
        "opens": 5,
        "cooldown_until": now + 21600,
        "env_fp": "old_env_fp",
    }
    monkeypatch.setattr(circuit_breaker, "_engine_env_fp_safe", lambda _e: "new_env_fp")
    assert cb.is_dispatchable("octen") is True, "env_fp 变更时 is_dispatchable 不应被阶梯拦死"
    ok, reason = cb.allow("octen")
    assert ok is True and reason == "env_fingerprint_changed"

    # 2. auth_disabled 带残留 cooldown_until，换 API Key → 不得被 cooldown_ladder 截胡，且自愈后清零冷却
    cb._engines["bocha"] = {
        "state": engine_states.BREAKER_DISABLED,
        "disabled_at": now - 10,
        "auth_disabled": True,
        "key_fp": "old_key_fp",
        "cooldown_until": now + 3600,
    }
    monkeypatch.setattr(circuit_breaker, "_engine_env_fp_safe", lambda _e: "")
    monkeypatch.setattr(circuit_breaker, "_engine_key_fp_safe", lambda _e: "new_key_fp")
    assert cb.is_dispatchable("bocha") is True, "换 Key 后 is_dispatchable 必须放行"
    ok2, reason2 = cb.allow("bocha")
    assert ok2 is True and reason2 == "auth_key_changed"
    # 自愈后残留 cooldown_until 已清除，后续调用不被 rate_limit_cooldown 挡住
    ok3, reason3 = cb.allow("bocha")
    assert ok3 is True and reason3 == engine_states.BREAKER_CLOSED


def test_breaker_attribution_redacts_secrets_before_disk(tmp_path, monkeypatch):
    """record_failure 与 record_note 写盘前必须脱敏 attribution 中的密钥明文。"""
    fake_key = "sk-breaker-guard-test-1234567890abcdef"
    monkeypatch.setenv("ARGO_BOCHA_API_KEY", fake_key)
    cb_file = tmp_path / "cb.json"
    cb = circuit_breaker.CircuitBreaker(str(cb_file))
    cb.record_note("bocha", attribution={"category": "auth", "reason": f"http-401 key={fake_key}"})
    raw = cb_file.read_text(encoding="utf-8")
    assert fake_key not in raw, "circuit_breaker.json 明文落盘了 API Key"
    assert "[REDACTED_API_KEY]" in raw
