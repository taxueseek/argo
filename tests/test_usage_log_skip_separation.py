#!/usr/bin/env python3
"""test_usage_log_skip_separation — 调度跳过不得记成引擎错误（2026-12-02）。

背景：``skipped-*`` 结局是调度层决定（熔断冷却 / 缺密钥 / 预算），引擎没被
调用；此前与真实失败同写进 failure_kinds / engine_errors，坏例账本把
cooldown 归成 rate_limited 根因——本机 370 条带错误记录里 79 条是这类自噪音。

回退要求：把 search_attribution.usage_log_attribution 改回不分流，前三条红；
把 badcase_ledger 的清洗去掉，后两条红。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import pytest  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import badcase_ledger  # noqa: E402
import search_attribution as sa  # noqa: E402

_NOW = datetime.now().astimezone().isoformat(timespec="seconds")

_SKIP = {"engine": "local_bing", "status": "skipped-circuit-open",
         "count": 0, "detail": "half_open_probe_busy"}
_SKIP2 = {"engine": "bocha", "status": "skipped-missing-env",
          "count": 0, "detail": "BOCHA_API_KEY 未配置"}
_REAL = {"engine": "jolpica", "status": "timeout", "count": 0,
         "detail": "urlopen timeout"}


def test_skips_are_separated_from_real_failures():
    attr = sa.usage_log_attribution({"jolpica": 2000.0}, engine_outcomes=[_SKIP, _REAL, _SKIP2])
    assert attr["engine_errors"] == {"jolpica": "transient: urlopen timeout"}
    assert attr["engine_skips"]["local_bing"].startswith("skipped-circuit-open: half_open_probe_busy")
    assert attr["engine_skips"]["bocha"].startswith("skipped-missing-env")
    assert "cooldown" not in attr["failure_kinds"]
    assert attr["errors"] == 1


def test_skip_only_record_is_not_an_error():
    attr = sa.usage_log_attribution(None, engine_outcomes=[_SKIP, _SKIP2])
    assert attr["errors"] == 0
    assert attr["engine_errors"] == {}
    assert attr["failure_kinds"] == []
    assert len(attr["engine_skips"]) == 2


def test_schema_is_stable_when_no_outcomes():
    attr = sa.usage_log_attribution({"x": 900})
    for key in ("errors", "failure_kinds", "engine_errors", "engine_skips"):
        assert key in attr, key
    assert attr["errors"] == 0 and attr["engine_errors"] == {}


@pytest.fixture
def ledger_env(tmp_path, monkeypatch):
    state = tmp_path / "state"
    logs = state / "usage_log"
    logs.mkdir(parents=True)
    monkeypatch.setenv("ARGO_STATE_DIR", str(state))
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(logs))
    return logs


def test_ledger_drops_skip_only_error_and_explains_zero(ledger_env):
    """新日志形态：只有调度跳过、零结果 → 入账为 empty_result 且 detail 带跳过原因。"""
    (ledger_env / "query.jsonl").write_text(json.dumps({
        "ts": _NOW, "stream": "query", "query": "空结果", "count": 0,
        "engines_used": ["local_bing"], "mode": "auto",
        "errors": 0, "failure_kinds": [], "engine_errors": {},
        "engine_skips": {"local_bing": "skipped-circuit-open: half_open_probe_busy"},
    }) + "\n", encoding="utf-8")
    badcase_ledger.ingest()
    rows = badcase_ledger._fetch(None, None, 20)
    assert [r["kind"] for r in rows] == ["empty_result"]
    assert "skipped: local_bing=" in rows[0]["detail"]


def test_ledger_cleans_historical_skip_noise(ledger_env):
    """存量日志形态：errors 是整数计数、failure_kinds 只有 cooldown → 不是坏例。"""
    (ledger_env / "query.jsonl").write_text(json.dumps({
        "ts": _NOW, "stream": "query", "query": "历史噪音", "count": 5,
        "engines_used": ["anysearch", "arxiv"], "mode": "auto",
        "errors": 2, "failure_kinds": ["cooldown"],
        "engine_errors": {"arxiv": "cooldown: half_open_probe_busy"},
    }) + "\n", encoding="utf-8")
    badcase_ledger.ingest()
    assert badcase_ledger._fetch(None, None, 20) == []
