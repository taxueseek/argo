#!/usr/bin/env python3
"""test_state_gate_consolidation.py — 统一状态闸门收口门禁（2026-12-29）。

锁三件事（对应 2026-12-12 cfc9b0de 遗留的三处缺口）：
1. 付费判定单入口：paid_policy 不再自持 _key_ready/_budget_ok/_env_allowed/
   _admission_ok/_healthy_and_enabled/_paid_hedge_ready，就绪判据统一走
   engine_state_view.check_engine_gate；
2. 诊断原因码不折叠：snapshot_engine 的 block_reason 逐层可辨（disabled /
   quota_exhausted / quota_unavailable / missing_env / quarantined / breaker_open），
   不再一律写成 quota_or_exhausted；
3. 配额失败语义统一：计费档（cost_tier ∈ paid/api）fail-closed（quota_error 拒绝），
   免费档 fail-open（配额模块不可读不阻断可用性）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


class _FakeQuota:
    """最小配额替身：按引擎返回耗尽/可用，boom=True 模拟配额模块不可读。"""

    def __init__(self, *, hard_down=(), exhausted=(), unavailable=(), boom=False):
        self.hard_down = set(hard_down)
        self.exhausted = set(exhausted)
        self.unavailable = set(unavailable)
        self.boom = boom

    def is_hard_down(self, engine):
        if self.boom:
            raise RuntimeError("quota down")
        return engine in self.hard_down

    def remote_exhausted_marks(self):
        if self.boom:
            raise RuntimeError("quota down")
        return {e: {"reason": "test", "until": 0} for e in self.exhausted}

    def is_available(self, engine, mode="auto"):
        if self.boom:
            raise RuntimeError("quota down")
        return engine not in self.unavailable


@pytest.fixture()
def layers(monkeypatch):
    """把五层硬门禁打桩为通过，返回可翻转的开关字典。"""
    import engine_admission
    import engine_env
    import engine_state_view
    import quota
    import source_lifecycle

    state = {
        "missing": set(),
        "env_blocked": set(),
        "admission_blocked": set(),
        "quarantined": set(),
        "breaker_open": set(),
        "quota": _FakeQuota(),
    }
    monkeypatch.setattr(engine_env, "missing_env_for",
                        lambda e, *a, **k: ["KEY"] if e in state["missing"] else [])
    monkeypatch.setattr(engine_env, "is_engine_allowed_by_env",
                        lambda e, *a, **k: e not in state["env_blocked"])
    monkeypatch.setattr(engine_admission, "is_blocked",
                        lambda e, *a, **k: e in state["admission_blocked"])
    monkeypatch.setattr(source_lifecycle, "is_quarantined",
                        lambda e, *a, **k: e in state["quarantined"])
    monkeypatch.setattr(engine_state_view, "_breaker_blocked_readonly",
                        lambda e, *a, **k: e in state["breaker_open"])
    monkeypatch.setattr(quota, "get_quota_manager", lambda: state["quota"])
    return state


def test_paid_policy_has_no_second_gate():
    """缺口 1：付费就绪判据只有一个入口（engine_state_view.check_engine_gate）。"""
    import paid_policy

    for name in ("_key_ready", "_budget_ok", "_env_allowed", "_admission_ok",
                 "_healthy_and_enabled", "_paid_hedge_ready"):
        assert not hasattr(paid_policy, name), f"paid_policy 仍自持第二套判定: {name}"
    src = (SCRIPTS / "paid_policy.py").read_text(encoding="utf-8")
    assert "check_engine_gate" in src


def test_snapshot_reports_precise_block_reason(layers):
    """缺口 2：snapshot_engine 的 block_reason 逐层可辨，不再折叠成 quota_or_exhausted。"""
    import engine_state_view as esv

    layers["quota"] = _FakeQuota(exhausted={"eng_a"})
    snap = esv.snapshot_engine("eng_a", enabled={"eng_a"}, mode="auto")
    assert (snap.admissible, snap.block_reason) == (False, "quota_exhausted")

    layers["quota"] = _FakeQuota(unavailable={"eng_b"})
    snap = esv.snapshot_engine("eng_b", enabled={"eng_b"}, mode="fast")
    assert (snap.admissible, snap.block_reason) == (False, "quota_unavailable")

    layers["quota"] = _FakeQuota()
    snap = esv.snapshot_engine("eng_c", enabled={"eng_a"}, mode="auto")
    assert (snap.admissible, snap.block_reason) == (False, "disabled")

    layers["missing"] = {"deepseek_search"}
    snap = esv.snapshot_engine("deepseek_search", enabled=set(), mode="auto",
                               paid_candidates=frozenset({"deepseek_search"}))
    assert (snap.admissible, snap.block_reason) == (False, "missing_env")

    layers["missing"] = set()
    layers["quarantined"] = {"deepseek_search"}
    snap = esv.snapshot_engine("deepseek_search", enabled=set(), mode="auto",
                               paid_candidates=frozenset({"deepseek_search"}))
    assert (snap.admissible, snap.block_reason) == (False, "quarantined")

    layers["quarantined"] = set()
    layers["breaker_open"] = {"deepseek_search"}
    snap = esv.snapshot_engine("deepseek_search", enabled=set(), mode="auto",
                               paid_candidates=frozenset({"deepseek_search"}))
    assert (snap.admissible, snap.block_reason) == (False, "breaker_open")

    layers["breaker_open"] = set()
    snap = esv.snapshot_engine("deepseek_search", enabled=set(), mode="auto",
                               paid_candidates=frozenset({"deepseek_search"}))
    assert (snap.admissible, snap.block_reason) == (True, "")


def test_quota_failure_semantics_paid_fail_closed_free_fail_open(layers):
    """缺口 3：配额模块不可读时，计费档 fail-closed（quota_error），免费档 fail-open。"""
    import engine_state_view as esv

    layers["quota"] = _FakeQuota(boom=True)
    rows = dict((e, (ok, why)) for e, ok, why in esv.evaluate_candidates(
        ["deepseek_search", "exa", "anysearch"],
        enabled={"exa", "anysearch"},
        mode="auto",
        paid_candidates=frozenset({"deepseek_search"}),
    ))
    assert rows["deepseek_search"] == (False, "quota_error")
    assert rows["exa"] == (False, "quota_error")
    assert rows["anysearch"] == (True, "")

    kept = esv.filter_usable_candidates(
        ["deepseek_search", "exa", "anysearch"],
        enabled={"exa", "anysearch"},
        mode="auto",
        paid_candidates=frozenset({"deepseek_search"}),
    )
    assert kept == ["anysearch"]


def test_paid_policy_hedge_uses_unified_gate(layers):
    """缺口 1 行为面：隔离/熔断/准入翻转都经统一闸门生效，回落 tinyfish。"""
    import paid_policy

    monkeypatch_env = None
    import os
    old = os.environ.get("ARGO_PAID_SEARCH")
    os.environ["ARGO_PAID_SEARCH"] = "auto"
    try:
        assert paid_policy.hedge_for("english_tech", "auto", enabled={"tinyfish"}) == ["deepseek_search"]

        layers["quarantined"] = {"deepseek_search"}
        assert paid_policy.hedge_for("english_tech", "auto", enabled={"tinyfish"}) == ["tinyfish"]

        layers["quarantined"] = set()
        layers["breaker_open"] = {"deepseek_search"}
        assert paid_policy.hedge_for("english_tech", "auto", enabled={"tinyfish"}) == ["tinyfish"]

        layers["breaker_open"] = set()
        layers["admission_blocked"] = {"deepseek_search"}
        assert paid_policy.hedge_for("english_tech", "auto", enabled={"tinyfish"}) == ["tinyfish"]
    finally:
        if old is None:
            os.environ.pop("ARGO_PAID_SEARCH", None)
        else:
            os.environ["ARGO_PAID_SEARCH"] = old
