#!/usr/bin/env python3
"""源生命周期治理门禁：canary 分层、轮转覆盖、隔离与恢复。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from source_lifecycle import (  # noqa: E402
    canary_tier,
    is_quarantined,
    record_result,
    reset_state,
    restore_engine,
    select_canary_engines,
)


def test_canary_tier_uses_explicit_then_cost_and_routing_semantics():
    assert canary_tier({"canary_tier": "T0", "explicit_only": True}) == "T0"
    assert canary_tier({"enabled": True, "explicit_only": False, "cost_tier": "free"}) == "T1"
    assert canary_tier({"enabled": True, "explicit_only": True, "cost_tier": "free"}) == "T2"
    assert canary_tier({"enabled": True, "explicit_only": False, "cost_tier": "paid"}) == "T2"
    assert canary_tier({"enabled": False, "explicit_only": False, "cost_tier": "free"}) == "T2"


def test_t0_selection_uses_engine_name_when_spec_has_no_engine_id():
    specs = {name: {"enabled": True, "explicit_only": False, "cost_tier": "free"} for name in (
        "anysearch", "tavily_free", "parallel_free", "firecrawl", "dshopen",
        "deepseek1024", "dsh_hub", "explainx", "skills_sh", "skillsmp", "clawhub",
    )}
    assert select_canary_engines(specs, tier="T0", day=1, shards=7) == sorted(specs)


def test_t1_rotation_covers_every_enabled_auto_source():
    specs = {
        f"auto_{i}": {"enabled": True, "explicit_only": False, "cost_tier": "free"}
        for i in range(23)
    }
    specs.update({
        "explicit": {"enabled": True, "explicit_only": True, "cost_tier": "free"},
        "paid": {"enabled": True, "explicit_only": False, "cost_tier": "paid"},
        "disabled": {"enabled": False, "explicit_only": False, "cost_tier": "free"},
    })
    seen = set()
    for day in range(7):
        seen.update(select_canary_engines(specs, tier="T1", day=day, shards=7))
    assert seen == {f"auto_{i}" for i in range(23)}


def test_quarantine_after_two_contract_failures_and_restore_after_success(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    record_result("demo", False, "contract drift")
    assert not is_quarantined("demo")
    record_result("demo", False, "contract drift")
    assert is_quarantined("demo")
    restore_engine("demo", reason="manual restore")
    assert not is_quarantined("demo")
    record_result("demo", True, "canary ok")
    assert not is_quarantined("demo")


def test_engine_detail_reflects_quarantine(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    record_result("hackernews", False, "contract drift")
    record_result("hackernews", False, "contract drift")
    from engine_status import engine_detail
    row = engine_detail("hackernews")
    assert row["quarantined"] is True
    assert row["routable"] is False
    assert row["lifecycle"]["state"] == "quarantined"


def test_canary_runner_records_pass_fail_and_skip(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    import source_canary

    monkeypatch.setattr(source_canary, "check_contracts", lambda _engine: [])
    monkeypatch.setattr(source_canary, "run_health", lambda engine, **_kwargs: {
        "ok": engine != "bad",
        "status": "skipped" if engine == "skip" else ("pass" if engine == "ok" else "fail"),
        "error": None if engine == "ok" else ("missing key" if engine == "skip" else "contract drift"),
    })
    report = source_canary.run_canary(["ok", "bad", "skip"], timeout=1.0)
    assert [row["result"] for row in report["reports"]] == ["pass", "fail", "skipped"]
    assert report["counts"] == {"pass": 1, "fail": 1, "skipped": 1}
    assert not is_quarantined("bad")
    record_result("bad", False, "contract drift")
    assert is_quarantined("bad")


def test_skipped_is_not_a_contract_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    record_result("demo", None, "missing key")
    record_result("demo", None, "missing key")
    assert not is_quarantined("demo")
