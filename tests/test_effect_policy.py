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


def _run_dispatch(search_fn, *, specs, engines=None):
    from engine_dispatch import classify_engine_outcome, run_dispatch
    return run_dispatch(
        query="q", retrieval_query="q", engines=list(engines or ["fake_eng"]),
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


# ---------------------------------------------------------------------------
# 自明性缺口（2026-12-28 实测）：skipped-policy 必须进「被跳过源」归因与「状态类失败」判定
# ---------------------------------------------------------------------------

def test_skipped_policy_is_state_failure_and_attributed():
    """策略拒绝是状态类失败（不写负缓存/不记熔断），且零结果归因要说「被跳过」而不是「没召回」。"""
    from cache_guard import is_state_failure_outcome
    from search_attribution import skipped_sources, zero_result_recovery_note
    o = {"engine": "deepseek_search", "status": st.OUTCOME_SKIPPED_POLICY,
         "detail": "effect-denied: paid @ engine:deepseek_search"}
    assert is_state_failure_outcome(o) is True
    assert skipped_sources([o]) == ["deepseek_search"]
    note = zero_result_recovery_note({"triggered": True, "recovered": False, "note": "x"}, [o])
    assert "skipped/failed sources" in note and "deepseek_search" in note
    assert "no recall" not in note


def test_skipped_budget_and_circuit_open_are_attributed():
    """零结果归因：skipped-budget / skipped-circuit-open 也必须点名源，不能谎称 no recall。"""
    from search_attribution import skipped_sources, zero_result_recovery_note
    for status in (st.OUTCOME_SKIPPED_BUDGET, st.OUTCOME_SKIPPED_CIRCUIT_OPEN):
        o = {"engine": "deepseek_search", "status": status, "detail": "x"}
        assert skipped_sources([o]) == ["deepseek_search"], status
        note = zero_result_recovery_note({"triggered": True, "recovered": False, "note": "x"}, [o])
        assert "skipped/failed sources" in note and "deepseek_search" in note, status
        assert "no recall" not in note, status


def test_every_skipped_status_is_attributed_as_skipped_source():
    """门禁：所有 skipped-* 结局都必须进 SKIPPED_SOURCE_STATUSES（新增 skipped 状态漏归因即红）。"""
    import engine_states as es
    from search_attribution import SKIPPED_SOURCE_STATUSES
    skipped = sorted(s for s in es.get_states("outcome") if s.startswith(es.OUTCOME_SKIPPED_PREFIX))
    missing = [s for s in skipped if s not in SKIPPED_SOURCE_STATUSES]
    assert not missing, f"skipped-* 状态缺 SKIPPED_SOURCE_STATUSES 归因：{missing}"


def test_every_skipped_status_has_failure_meta():
    """门禁：所有 skipped-* 结局都必须有 _FAILURE_META 映射（新增 skipped 状态漏映射即红）。"""
    import engine_states as es
    from output_transparency import _FAILURE_META
    skipped = sorted(s for s in es.get_states("outcome") if s.startswith(es.OUTCOME_SKIPPED_PREFIX))
    assert skipped, "outcome 词表里没有 skipped-* 状态"
    missing = [s for s in skipped if s not in _FAILURE_META]
    assert not missing, f"skipped-* 状态缺 _FAILURE_META 映射：{missing}"


# ---------------------------------------------------------------------------
# P2-lite：计划级预算预检（effect_row × 剩余预算 → 发起前剔除付不起单次的付费引擎）
# ---------------------------------------------------------------------------

@pytest.fixture()
def _isolated_budget(tmp_path, monkeypatch):
    """独占 quota 状态与全局单例：其它配额用例用 monkeypatch.setattr 设过
    QUOTA_STATE_PATH（__getattr__ 算出的旧值会被写回模块属性），不显式覆盖会串味。"""
    import quota
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARGO_BUDGET_FILE", str(tmp_path / "budgets.json"))
    monkeypatch.delenv("ARGO_BUDGETS_JSON", raising=False)
    monkeypatch.delenv("ARGO_BUDGET_DEEPSEEK_SEARCH", raising=False)
    monkeypatch.delenv("ARGO_PAID_BUDGET_BYPASS", raising=False)
    monkeypatch.setattr(quota, "QUOTA_STATE_PATH", tmp_path / "quota.json", raising=False)
    monkeypatch.setattr(quota, "_manager", None, raising=False)
    yield tmp_path


def _deepseek_spec():
    from config import get_engines, load_config
    return get_engines(load_config(include_local=False), routable_only=False)["deepseek_search"]


def test_preflight_reports_effect_row_and_estimated_cost(_isolated_budget):
    from budget import plan_budget_preflight
    specs = {"deepseek_search": _deepseek_spec(), "local_wikipedia": {"type": "http", "cost_tier": "free"}}
    out = plan_budget_preflight(["deepseek_search", "local_wikipedia"], specs)
    assert out["effect_row"]["counts"]["paid"] == 1 and out["effect_row"]["counts"]["read-net"] == 1
    assert out["paid"] == ["deepseek_search"]
    assert out["estimated_cost"] == pytest.approx(0.005)
    assert out["drop"] == {}


def test_preflight_drops_paid_engine_when_remaining_below_one_call(_isolated_budget):
    """剩余 0.002 < 单次 0.005：旧口径 is_over_budget=False 仍放行（超支），预检提前剔除。"""
    import budget
    from quota import get_quota_manager
    budget.set_budget("deepseek_search", 0.012, currency="CNY", period="month")
    qm = get_quota_manager()
    qm.record("deepseek_search", success=True)
    qm.record("deepseek_search", success=True)  # cost_used = 0.010，剩余 0.002
    assert qm.is_over_budget("deepseek_search") is False  # 旧口径：没超，放行
    out = budget.plan_budget_preflight(["deepseek_search"], {"deepseek_search": _deepseek_spec()})
    assert "deepseek_search" in out["drop"]
    assert "计划级预算预检" in out["drop"]["deepseek_search"] and "0.0020" in out["drop"]["deepseek_search"]


def test_preflight_no_drop_when_affordable_or_bypass(_isolated_budget, monkeypatch):
    import budget
    from quota import get_quota_manager
    budget.set_budget("deepseek_search", 0.012, currency="CNY", period="month")
    qm = get_quota_manager()
    qm.record("deepseek_search", success=True)  # 剩余 0.007 >= 0.005
    specs = {"deepseek_search": _deepseek_spec()}
    assert budget.plan_budget_preflight(["deepseek_search"], specs)["drop"] == {}
    qm.record("deepseek_search", success=True)  # 剩余 0.002 < 0.005
    assert "deepseek_search" in budget.plan_budget_preflight(["deepseek_search"], specs)["drop"]
    monkeypatch.setenv("ARGO_PAID_BUDGET_BYPASS", "1")
    assert budget.plan_budget_preflight(["deepseek_search"], specs)["drop"] == {}


def test_dispatch_drops_paid_engine_before_call_with_plan_detail(_isolated_budget):
    """被预检剔除的付费引擎：0 次调用、结局 skipped-budget、detail 带计划级数字；effect_row 随结果返回。"""
    import budget
    from quota import get_quota_manager
    budget.set_budget("deepseek_search", 0.012, currency="CNY", period="month")
    qm = get_quota_manager()
    qm.record("deepseek_search", success=True)
    qm.record("deepseek_search", success=True)
    calls = []

    def search(q, eng, **kw):
        calls.append(eng)
        return [{"title": "t", "url": "https://example.com", "snippet": "s"}]

    res = _run_dispatch(search, specs={"deepseek_search": _deepseek_spec()}, engines=["deepseek_search"])
    assert calls == [], "预检剔除后仍发起了付费调用"
    outcome = res.engine_outcomes[0]
    assert outcome["status"] == st.OUTCOME_SKIPPED_BUDGET
    assert "计划级预算预检" in outcome["detail"]
    assert res.effect_row and res.effect_row["paid"] == 1


# ---------------------------------------------------------------------------
# 自明性与缓存隔离补齐（2026-12-28 MECE 审计）：
# 1. combo 缓存键必须感知 ARGO_EFFECT_PRESET / ALLOW / DENY，防止跨策略缓存绕过或污染
# 2. 非法策略预设在 prepare() 读缓存前与 run_dispatch() 入口必须 fail-closed 抛 EffectDenied
# 3. 策略拒绝先于预算预检：被策略禁用的付费引擎不得错标为 skipped-budget
# 4. 预算预检读取失败的 notes 必须可见输出，不静默丢弃
# ---------------------------------------------------------------------------

def test_combo_cache_key_isolates_effect_policy_envs(monkeypatch):
    """切换 ARGO_EFFECT_PRESET / ALLOW / DENY 时，SearchCache._key 必须换键。"""
    import cache_key_vdom as ckv
    from cache import SearchCache

    ckv._stamp_memo.clear()
    base = SearchCache._key("quantum computing", "auto", 5)
    for name, val in (
        ("ARGO_EFFECT_PRESET", "read-only"),
        ("ARGO_EFFECT_ALLOW", "world"),
        ("ARGO_EFFECT_DENY", "paid"),
    ):
        monkeypatch.setenv(name, val)
        ckv._stamp_memo.clear()
        changed = SearchCache._key("quantum computing", "auto", 5)
        assert changed != base, f"combo 缓存键未感知 {name}={val}"
        monkeypatch.delenv(name, raising=False)


def test_prepare_fails_closed_on_invalid_policy_before_cache_hit(monkeypatch):
    """非法策略预设在 prepare() 读缓存前即 fail-closed 抛 EffectDenied，不得被旧缓存绕过。"""
    import search_entry

    class _HitCache:
        def get(self, *_a, **_k):
            return {"results": [{"title": "stale", "url": "https://example.com"}], "engines_used": ["fake"]}

    hooks = search_entry._SearchHooks(
        engine_search=lambda *a, **k: [], available_engines=lambda: [],
        get_cost_factor=lambda _e: 1.0, get_engines=lambda: {},
        get_execution_config=lambda: {}, missing_env_for=lambda _e: [],
        classify_outcome=lambda *a, **k: {}, note_quota_exhausted=lambda *a: None,
        per_engine_budget_s=8.0, fast_budget_s=4.0, auto_budget_s=6.0,
        primary_grace_s=5.0, straggler_grace_s=1.5, serial_stagger_s=0.8,
    )
    monkeypatch.setenv("ARGO_EFFECT_PRESET", "typo-preset")
    with pytest.raises(EffectDenied) as ei:
        search_entry.prepare(
            "q", {"domain": "general", "engines": ["fake"]}, 5, 10, "balanced",
            _HitCache(), False, hooks=hooks,
        )
    assert "未知预设" in str(ei.value)


def test_dispatch_fails_closed_on_invalid_policy_preset(monkeypatch):
    """直接调用 run_dispatch 时，非法策略预设同样 fail-closed 抛 EffectDenied，不被吞成 skipped-policy。"""
    monkeypatch.setenv("ARGO_EFFECT_PRESET", "typo-preset")
    with pytest.raises(EffectDenied) as ei:
        _run_dispatch(lambda *a, **k: [], specs={"fake_eng": {"type": "http", "cost_tier": "free"}})
    assert "未知预设" in str(ei.value)


def test_policy_denial_precedes_budget_preflight(_isolated_budget, monkeypatch):
    """策略拒绝与预算不足同时命中时，必须报 skipped-policy 而不是 skipped-budget。"""
    import budget
    from quota import get_quota_manager

    budget.set_budget("deepseek_search", 0.012, currency="CNY", period="month")
    qm = get_quota_manager()
    qm.record("deepseek_search", success=True)
    qm.record("deepseek_search", success=True)  # 剩余 0.002 < 单次 0.005
    monkeypatch.setenv("ARGO_EFFECT_DENY", "paid")
    calls = []
    res = _run_dispatch(
        lambda q, eng, **kw: calls.append(eng) or [],
        specs={"deepseek_search": _deepseek_spec()},
        engines=["deepseek_search"],
    )
    assert calls == []
    assert res.engine_outcomes[0]["status"] == st.OUTCOME_SKIPPED_POLICY
    assert "effect-denied" in res.engine_outcomes[0]["detail"]
    assert res.effect_row and res.effect_row["paid"] == 1


def test_dispatch_surfaces_preflight_notes_to_stderr(monkeypatch, capsys):
    """计划级预算预检读取失败时的 notes 必须透出到 stderr，不能被 dispatch 静默丢弃。"""
    import budget

    monkeypatch.setattr(
        budget,
        "plan_budget_preflight",
        lambda _engines, _specs=None: {
            "effect_row": {"paid": 1, "counts": {"paid": 1}},
            "paid": ["fake_eng"],
            "estimated_cost": 0.0,
            "drop": {},
            "notes": {"fake_eng": "预算快照读取失败（RuntimeError）：按未超预算处理，不剔除"},
        },
    )
    _run_dispatch(
        lambda *a, **k: [{"title": "ok", "url": "https://example.com", "snippet": "s"}],
        specs={"fake_eng": {"type": "http", "cost_tier": "paid"}},
        engines=["fake_eng"],
    )
    err = capsys.readouterr().err
    assert "预算快照读取失败" in err and "fake_eng" in err
