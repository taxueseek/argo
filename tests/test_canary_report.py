#!/usr/bin/env python3
"""test_canary_report.py — 实测口径快照（contracts/engine_canary_report.json）的契约测试。

覆盖：
1. build_report → measured_summary 往返：pass/fail/skipped 计数一致；
2. 24 小时窗口：超出窗口的 checked_at 不计入「最近 24 小时实测通过」；
3. 快照缺失/损坏时 measured_summary 返回零值（目录渲染走「未知」分支，不崩）；
4. --all 选源只挑「启用且带探针」的源；
5. 探针债务表与探针声明互斥：有 canary_query 或兜底探针的源不得再留在债务表里。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_build_report_and_summary_roundtrip():
    from source_canary import build_report, measured_summary

    reports = [
        {"engine": "a", "result": "pass", "reason": "pass", "latency_ms": 100.0, "count": 5},
        {"engine": "b", "result": "fail", "reason": "空结果", "latency_ms": 200.0, "count": 0},
        {"engine": "c", "result": "skipped", "reason": "missing key", "latency_ms": None, "count": None},
    ]
    snap = build_report(reports, generated_at="2026-12-17T23:00:00+08:00")
    assert snap["schema"] == 1 and snap["window_hours"] == 24
    assert set(snap["engines"]) == {"a", "b", "c"}
    ms = measured_summary(snap)
    assert ms == {
        "probed": 3, "pass": 1, "fail": 1, "skipped": 1,
        "generated_at": "2026-12-17T23:00:00+08:00", "date": "2026-12-17",
    }


def test_window_excludes_stale_entries():
    """超过 24 小时窗口的条目不能算进「最近 24 小时实测通过」。"""
    from source_canary import measured_summary

    snap = {
        "schema": 1, "window_hours": 24, "generated_at": "2026-12-17T23:00:00+08:00",
        "engines": {
            "fresh": {"result": "pass", "checked_at": "2026-12-17T22:00:00+08:00"},
            "stale": {"result": "pass", "checked_at": "2026-12-15T22:00:00+08:00"},
            "future": {"result": "pass", "checked_at": "2026-12-18T22:00:00+08:00"},
            "unknown": {"result": "weird", "checked_at": "2026-12-17T22:00:00+08:00"},
        },
    }
    ms = measured_summary(snap)
    assert ms["probed"] == 1 and ms["pass"] == 1


def test_measured_summary_handles_missing_or_broken_report(tmp_path):
    from source_canary import load_report, measured_summary

    assert measured_summary(None)["probed"] == 0
    assert measured_summary({"engines": {}})["probed"] == 0  # 缺 generated_at 不算数
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert load_report(broken) is None
    assert measured_summary(load_report(broken))["probed"] == 0


def test_collect_all_targets_only_enabled_with_probe():
    from config import load_config
    from engine_validate import ENGINE_CANARY_QUERIES
    from source_canary import collect_all_targets

    cfg = load_config(include_local=False)
    specs = cfg["engines"]
    targets = collect_all_targets(cfg)
    assert "github" in targets and len(targets) >= 200
    for name in targets:
        assert specs[name].get("enabled", True) is not False, f"已停用源被选中：{name}"
        assert specs[name].get("canary_query") or name in ENGINE_CANARY_QUERIES, f"无探针源被选中：{name}"
    for name, spec in specs.items():
        if spec.get("enabled", True) is False:
            continue
        if spec.get("canary_query") or name in ENGINE_CANARY_QUERIES:
            assert name in targets, f"带探针的启用源没被 --all 选中：{name}"


def test_probe_debt_and_declared_probes_are_disjoint():
    """债务表只装「还没有探针」的源；已声明探针的源留在债务表里等于账没销。"""
    import json

    from config import load_config
    from engine_validate import ENGINE_CANARY_QUERIES

    debt = set(json.loads((ROOT / "contracts" / "engine_canary_debt.json").read_text(encoding="utf-8"))["engines"])
    specs = load_config(include_local=False)["engines"]
    declared = {n for n, s in specs.items() if s.get("canary_query") or n in ENGINE_CANARY_QUERIES}
    assert debt & declared == set(), f"既在债务表又有探针：{sorted(debt & declared)[:10]}"
    assert len(debt) <= 82, f"探针债务回涨到 {len(debt)} > 82（只许减不许增）"
    for name in debt:
        assert name in specs, f"债务表含未声明源：{name}"
    # 每个已声明 canary_expect 的源必须同时有 canary_query，否则验收条件挂空
    for n, s in specs.items():
        if isinstance(s.get("canary_expect"), dict):
            assert s.get("canary_query"), f"{n} 有 canary_expect 却没有 canary_query"