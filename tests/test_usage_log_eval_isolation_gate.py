#!/usr/bin/env python3
"""test_usage_log_eval_isolation_gate — 评测进程不得写生产使用日志（2026-12-02）。

背景：matrix_search_eval / replay_eval / regression_p0p1 / search_benchmark 在
同进程直接调 super_search / execute_search，真实网络调用照常落 usage_log——
本机 query 流「今日热榜」74 条、「OpenAI」68 条全是评测词，坏例账本与自适应
学习都在学评测集。修复：usage_log 唯一落盘口按入口脚本名拒写。

门禁部分（防回退）：
  1. 产品入口名不得含评测词（否则真实使用被误拦）；
  2. scripts/ 下名字含评测词且在进程内调真实搜索的脚本，必须已在拒写集合——
     即按名字判定即可覆盖，不需要每个脚本各自注入 env。
回退要求：把 _is_eval_entry() 改回恒 False，前两条红。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import usage_log  # noqa: E402


@pytest.fixture
def log_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(tmp_path / "usage_log"))
    monkeypatch.setenv("ARGO_USAGE_LOG", "1")
    return tmp_path / "usage_log"


def test_eval_entry_is_rejected(log_env, monkeypatch):
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts" / "matrix_search_eval.py")])
    assert usage_log._is_eval_entry() is True
    assert usage_log.emit("query", {"query": "今日热榜", "engines_used": ["anysearch"]}) is False
    assert not (log_env / "query.jsonl").exists()


def test_product_entry_is_not_rejected(log_env, monkeypatch):
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts" / "search_cli.py")])
    assert usage_log._is_eval_entry() is False
    assert usage_log.emit("query", {"query": "真实查询", "engines_used": []}) is True
    assert (log_env / "query.jsonl").exists()


def test_suppress_flag_stops_writing(log_env, monkeypatch):
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts" / "search_cli.py")])
    usage_log.suppress(True)
    try:
        assert usage_log.emit("query", {"query": "x"}) is False
    finally:
        usage_log.suppress(False)
    assert usage_log.emit("query", {"query": "x"}) is True


def test_product_entry_names_never_contain_eval_tokens():
    for name in usage_log._PRODUCT_ENTRIES:
        assert not any(tok in name.lower() for tok in usage_log._EVAL_ENTRY_TOKENS), name
    for name in usage_log._PRODUCT_ENTRIES:
        assert (ROOT / "scripts" / name).exists(), f"产品入口 {name} 不存在"


def test_in_process_eval_scripts_are_covered_by_name_rule():
    """名字含评测词且进程内调真实搜索的脚本，名字规则必须覆盖。"""
    pat_call = re.compile(r"\b(super_search|execute_search)\(")
    covered, missed = [], []
    for scan_dir in (ROOT / "scripts", ROOT / "tools" / "eval"):
        if not scan_dir.is_dir():
            continue
        for py in scan_dir.glob("*.py"):
            if not any(tok in py.name.lower() for tok in usage_log._EVAL_ENTRY_TOKENS):
                continue
            if not pat_call.search(py.read_text(encoding="utf-8", errors="ignore")):
                continue
            (covered if any(tok in py.name.lower() for tok in usage_log._EVAL_ENTRY_TOKENS)
             else missed).append(py.name)
    assert not missed, missed
    assert {"matrix_search_eval.py", "replay_eval.py"} <= set(covered)


def test_schema_v2_route_embedded(log_env, monkeypatch):
    """每条 query 自带路由要点；version=2。"""
    import search_attribution as sa
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts" / "search_cli.py")])
    decision = {"engine": "open_meteo", "engines": ["open_meteo", "byted"],
                "confidence": 0.9, "domain": "weather_query",
                "reason": "中文 → 命中域 [weather_query]",
                "features": {"primary_lang": "zh"}}
    attr = sa.usage_log_attribution(None, engine_outcomes=[], decision=decision)
    assert usage_log.emit("query", {"query": "天气", "count": 0, **attr})
    rec = json.loads((log_env / "query.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["version"] == 2
    assert rec["route"]["engines"] == ["open_meteo", "byted"]
    assert rec["route"]["domain"] == "weather_query" and rec["route"]["lang"] == "zh"
