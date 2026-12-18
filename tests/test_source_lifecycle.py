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


# ── 隔离必须真的拦住路由（2026-12-04）────────────────────────────────────────
# 背景：`source_lifecycle` 建立隔离状态后，只有 `engine_status` 读它。自动路由
# 走 `config._routable_filter` / `route_combo.is_engine_routable`，都不查隔离，
# 于是连续两次契约失败的源照样进 combo。以下四条覆盖四条泄漏路径；每条都把
# 旧实现放回去会挂（回退测试要求，见 docs/COMMIT_STANDARD.md）。


def _quarantine(engine: str) -> None:
    record_result(engine, False, "contract drift")
    record_result(engine, False, "contract drift")
    assert is_quarantined(engine)


def test_routable_filter_excludes_quarantined(tmp_path, monkeypatch):
    """路径一：自动路由的候选池生产者。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    _quarantine("hackernews")
    import config as config_mod
    specs = {
        "hackernews": {"enabled": True, "type": "http"},
        "arxiv": {"enabled": True, "type": "http"},
    }
    # env_ready 打桩为就位：本用例只验隔离这一道，不掺密钥判定
    monkeypatch.setattr("engine_env.env_ready", lambda *_a, **_k: True)
    kept = config_mod._routable_filter(specs)
    assert "hackernews" not in kept
    assert "arxiv" in kept


def test_is_engine_routable_excludes_quarantined(tmp_path, monkeypatch):
    """路径二：TF-IDF 注入 / 语言补充 / 槽位回填追加的引擎。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    _quarantine("hackernews")
    import route_combo
    monkeypatch.setattr(route_combo, "_dep_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(route_combo, "_breaker_blocked", lambda *_a, **_k: False)
    monkeypatch.setattr(route_combo, "_hard_down_blocked", lambda *_a, **_k: False)
    assert route_combo.is_engine_routable("hackernews") is False
    assert route_combo.is_engine_routable("arxiv") is True


def test_paid_candidate_allowed_excludes_quarantined(tmp_path, monkeypatch):
    """路径三：付费白名单绕开 enabled 直接进通用池。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    _quarantine("deepseek_search")
    import source_selection
    monkeypatch.setattr(
        source_selection, "_paid_candidate_allowed", lambda engine, mode: True)
    assert source_selection.candidate_allowed("deepseek_search", set(), "auto") is False
    assert source_selection.candidate_allowed("exa", set(), "auto") is True


def test_route_cache_fingerprint_changes_on_quarantine(tmp_path, monkeypatch):
    """路径四：1 小时路由缓存会把旧 combo（含已隔离源）直接返回。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    import route_cache
    before = route_cache._route_state_fingerprint()
    _quarantine("hackernews")
    after = route_cache._route_state_fingerprint()
    assert before != after
    assert "hackernews" in after


def test_quarantine_ttl_cache_is_invalidated_by_writes(tmp_path, monkeypatch):
    """隔离集合按 1 s 记忆，但本进程写入必须立即生效。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    import source_lifecycle
    assert source_lifecycle.quarantined_engines() == set()
    _quarantine("hackernews")
    assert "hackernews" in source_lifecycle.quarantined_engines()
    restore_engine("hackernews")
    assert "hackernews" not in source_lifecycle.quarantined_engines()


def test_route_empty_fallback_does_not_resurrect_quarantined(tmp_path, monkeypatch):
    """路径五：候选池全空时 route.py 的回退不得把隔离源放回 enabled。

    这条回退原本是为「全都没配密钥」设计的；若它顺手撤销 isolation，那么
    「全部源都被隔离」这个最该拦住的状态恰好会让 enabled 变空、触发回退、
    隔离全部失效。旧实现在这里会把隔离源连同 enabled 一起放回。
    """
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    reset_state()
    _quarantine("hackernews")
    import route
    import route_combo
    # get_engines(routable_only=True) 返回空（模拟所有源都被过滤掉）
    monkeypatch.setattr(route, "get_engines",
                        lambda *a, **k: {} if k.get("routable_only") else {
                            "hackernews": {"enabled": True},
                            "arxiv": {"enabled": True},
                        })
    # 显示名表 route._ENGINE_NAMES 是按 config_stamp 失效的进程级缓存，构建时读
    # get_engines()。打桩期间若被重建，会把上面两项桩结果连时间戳一起缓存，撤桩后
    # 不失效：2026-12-18 全量回归实测，同分片靠后的 test_zhihu_global::
    # test_engine_names 读到只剩 hackernews/arxiv 两项。登记进 monkeypatch，让缓存在
    # 本用例内置空、结束后恢复原值。
    monkeypatch.setattr(route, "_ENGINE_NAMES_CACHE", None)
    monkeypatch.setattr(route, "_ENGINE_NAMES_STAMP", None)
    # 把谓词层整体短路成「全都可用」：此时唯一还能拦住隔离源的就是 enabled
    # 集合本身。谓词没短路的话这条用例会被谓词兜住，测不出回退路径。
    # 打桩必须打在 route_combo（读取处）：route.py 只是转出名，打在那里无效。
    monkeypatch.setattr(route_combo, "is_engine_routable", lambda *a, **k: True)
    decision = route.route_query("test quarantine fallback")
    assert "hackernews" not in decision.get("engines_combo", [])
