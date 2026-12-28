#!/usr/bin/env python3
"""test_effect_policy.py — 代数沙箱策略（P1）门禁：default-deny / fail-closed / 错误不可吞。

三条硬规则各有一组反例钉住：
1. default-deny：默认预设 staged 放行只读与本地写，:world 一律拒绝；
2. fail-closed：未知预设、未知效果、未知环境变量值 → 拒绝（不是放行）；
3. 错误不可吞：EffectDenied 继承 BaseException，except Exception 抓不到它；
   经 engines.search 统一入口时也不会被吞成空 list。

另锁两处真实接线：dispatch 把拒绝转成可见的 skipped-policy 结局（引擎不被调用）；
recompute 的 :world 走同一张策略表（默认拒绝文案不变，--allow-exec 才放行）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engine_states as st  # noqa: E402
from effect_policy import (  # noqa: E402
    DEFAULT_PRESET, PRESETS, EffectDenied, check_effect, current_policy, effect_allowed,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("ARGO_EFFECT_PRESET", "ARGO_EFFECT_ALLOW", "ARGO_EFFECT_DENY"):
        monkeypatch.delenv(name, raising=False)


def test_default_preset_is_staged_and_matches_legacy_behavior():
    assert DEFAULT_PRESET == "staged"
    pol = current_policy()
    assert pol.preset == "staged"
    assert pol.allowed == frozenset({"pure", "read-net", "paid", "write-local"})
    assert "world" not in pol.allowed


def test_default_deny_world():
    with pytest.raises(EffectDenied) as ei:
        check_effect("world", op="recompute")
    assert ei.value.effect == "world" and ei.value.preset == "staged"
    assert "default-deny" in str(ei.value)


def test_fail_closed_unknown_effect():
    with pytest.raises(EffectDenied) as ei:
        check_effect("bogus", op="x")
    assert "fail-closed" in str(ei.value)


def test_fail_closed_unknown_preset(monkeypatch):
    monkeypatch.setenv("ARGO_EFFECT_PRESET", "whatever")
    with pytest.raises(EffectDenied) as ei:
        current_policy()
    assert "未知预设" in str(ei.value)


def test_fail_closed_unknown_effect_in_env(monkeypatch):
    monkeypatch.setenv("ARGO_EFFECT_ALLOW", "bogus")
    with pytest.raises(EffectDenied):
        current_policy()


def test_env_allow_and_deny_precedence(monkeypatch):
    monkeypatch.setenv("ARGO_EFFECT_ALLOW", "world")
    assert effect_allowed("world") is True
    monkeypatch.setenv("ARGO_EFFECT_DENY", "world")
    assert effect_allowed("world") is False  # DENY 优先于 ALLOW
    monkeypatch.setenv("ARGO_EFFECT_DENY", "paid")
    assert effect_allowed("paid") is False and effect_allowed("read-net") is True


def test_presets_are_ordered_subsets():
    assert PRESETS["read-only"] < PRESETS["staged"] < PRESETS["workspace"]
    assert PRESETS["workspace"] == frozenset({"pure", "read-net", "paid", "write-local", "world"})


def test_effect_denied_cannot_be_swallowed_by_except_exception():
    swallowed = False
    with pytest.raises(EffectDenied):
        try:
            check_effect("world", op="recompute")
        except Exception:  # noqa: BLE001 — 这正是被钉住的反模式
            swallowed = True
    assert swallowed is False, "except Exception 吞掉了 EffectDenied（违反「错误不可吞」）"
    assert issubclass(EffectDenied, BaseException) and not issubclass(EffectDenied, Exception)


def test_engines_search_propagates_denial_instead_of_empty_list(monkeypatch):
    """统一入口被拒时抛 EffectDenied，而不是返回空 list（空 list 会被上层当成「无结果」）。"""
    import engines
    monkeypatch.setenv("ARGO_EFFECT_DENY", "read-net")
    with pytest.raises(EffectDenied):
        engines.search("q", "local_wikipedia", n=1, timeout=1)


class _QuotaBatch:
    def add(self, *_a, **_k):
        pass


class _Cache:
    def get_engine(self, *_a, **_k):
        return None

    def set_engine(self, *_a, **_k):
        pass


def _run_dispatch(search_fn, *, specs):
    from engine_dispatch import classify_engine_outcome, run_dispatch
    return run_dispatch(
        query="q", retrieval_query="q", engines=["fake_eng"],
        decision={"early_stop_min_results": 99}, parallel=False,
        domain="general", mode="balanced", depth="balanced",
        max_results=5, timeout=10, net_timeout=5.0,
        skip_cache=True, cache=_Cache(), breaker=None,
        since_iso=None, until_iso=None, t0=time.time(), t0_mono=time.monotonic(),
        engine_search=search_fn, get_engines_fn=lambda: specs,
        get_execution_config_fn=lambda: {"retry_count": 0},
        missing_env_for=lambda _e: [], classify_outcome=classify_engine_outcome,
        quota_batch=_QuotaBatch(), note_quota_exhausted=lambda *_a: None,
        per_engine_budget_s=8.0, fast_budget_s=4.0, auto_budget_s=6.0,
        primary_grace_s=5.0,
    )


def test_dispatch_skips_policy_denied_engine_visibly(monkeypatch):
    """被拒引擎：不发起调用，结局是可见的 skipped-policy（带原因），不是静默消失。"""
    calls = []

    def search(q, eng, **kw):
        calls.append(eng)
        return [{"title": "t", "url": "https://example.com", "snippet": "s"}]

    monkeypatch.setenv("ARGO_EFFECT_DENY", "paid")
    res = _run_dispatch(search, specs={"fake_eng": {"type": "http", "cost_tier": "paid"}})
    assert calls == [], "策略拒绝后仍发起了引擎调用"
    outcome = res.engine_outcomes[0]
    assert outcome["status"] == st.OUTCOME_SKIPPED_POLICY
    assert "effect-denied" in outcome["detail"] and "paid" in outcome["detail"]


def test_dispatch_allows_same_engine_without_deny(monkeypatch):
    """正对照：同一引擎、同一策略默认值下照常调用（拒绝只来自显式 DENY，不是误杀）。"""
    calls = []

    def search(q, eng, **kw):
        calls.append(eng)
        return [{"title": "t", "url": "https://example.com", "snippet": "s"}]

    res = _run_dispatch(search, specs={"fake_eng": {"type": "http", "cost_tier": "paid"}})
    assert calls == ["fake_eng"]
    assert res.engine_outcomes[0]["status"] == st.OUTCOME_OK


def test_recompute_world_goes_through_policy(tmp_path, monkeypatch):
    from recompute import run_recompute
    f = tmp_path / "in.txt"
    f.write_text("1\n", encoding="utf-8")
    denied = run_recompute("print(1)", [{"path": str(f)}])
    assert denied["ok"] is False
    assert "未显式授权" in denied["skipped_reason"] and "effect-denied" in denied["skipped_reason"]
    # 显式授权位放行（即使预设是 read-only，授权位是显式信号）
    monkeypatch.setenv("ARGO_EFFECT_PRESET", "read-only")
    ok = run_recompute("print(1)", [{"path": str(f)}], allow_exec=True)
    assert ok["ok"] is True, ok


def test_output_transparency_maps_skipped_policy_to_actionable():
    from output_transparency import build_failures
    out = build_failures({"engine_outcomes": [
        {"engine": "e", "status": st.OUTCOME_SKIPPED_POLICY, "detail": "effect-denied: paid @ engine:e"},
    ]})
    assert out and out[0]["category"] == "policy" and out[0]["retryable"] is False
    assert out[0]["persistent"] is True



def test_bounded_run_does_not_swallow_effect_denied():
    """有界并发把异常包成 TaskError 值——但 EffectDenied 必须冒泡，不能被包成值吞掉。"""
    from bounded_run import run_bounded

    def worker(_item):
        check_effect("world", op="recompute")

    with pytest.raises(EffectDenied):
        run_bounded(["a"], worker, wait_s=1.0, max_workers=1)
