#!/usr/bin/env python3
"""tests/test_search_v3_perf_fixes.py — 方案A止血包（2026-09-29）。

守五个修复，全部对应 2026-09-29 审查实测：
  1. _apply_time_window 入口归一化日期（ddgs news 的 date 形如
     2026-09-28T15:30:11+00:00，裸串喂 _date_key 会 ValueError 并炸掉
     整个引擎的结果收集）
  2. CLI 引擎成功路径补时间窗后过滤（此前 until 100% 失效：实测
     until=2026-08-01 返回 9 条全部晚于上限）
  3. 慢失败（TimeoutExpired）不重试（此前单引擎最坏 8s×2+0.3s=16.3s，
     实测空结果查询 15.8s；慢是相关信号，重试只翻倍墙钟）
  4. engines_used 按路由序输出（此前按线程完成序，同输入两次运行
     JSON 顺序不同，破坏可复现性）
  5. 健康探针 CLI which 短路（缺失二进制不再 spawn --help 子进程）
"""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "sub-skills" / "local-search", ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import search_v3  # noqa: E402
import cli_runner  # noqa: E402  （2026-10-22 拆出的执行器，_RETRY_FAST_S 的读取处）
from local_health_check import _check_cli_engine  # noqa: E402


@pytest.fixture(autouse=True)
def _cli_available(monkeypatch):
    """CLI 可用性统一钉在 cli_runner（`_run_cli_engine` 的真正宿主）。

    这些用例测的是重试/超时/解析，与机器上装没装 ddgs 无关。只 patch
    shutil.which 不够：`_check_cli_available` 有 TTL 缓存，前一个用例把
    ddgs 缓存成 False 后，后面的 which 打桩不会生效。直接替换判定函数，
    本机与 CI 走同一条被测路径。
    """
    monkeypatch.setattr(cli_runner, "_check_cli_available", lambda cmd: True)


def _recent_iso_t(days_ago: int = 1) -> str:
    """窗内测试样例必须相对当前时间生成：写死日期会被 7d 窗随日历推出
    窗外，测试在毫无代码改动的某天集体变红（2026-10-06 实锤两例）。"""
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)) \
        .replace(microsecond=0).isoformat()


# ── 1. 时间窗日期归一化 ────────────────────────────────────────────────────────

def test_apply_time_window_accepts_iso_t_dates():
    """带时间的 ISO 串此前直接 ValueError（引擎结果全损），现在正常过滤。"""
    rs = [{"title": "a", "published_at": _recent_iso_t()}]
    assert len(search_v3._apply_time_window(rs, "7d", None)) == 1


def test_apply_time_window_filters_old_iso_t_dates():
    rs = [{"title": "old", "published_at": "2020-01-01T00:00:00+00:00"}]
    assert search_v3._apply_time_window(rs, "7d", None) == []


def test_apply_time_window_drops_unparseable_dates():
    """解析失败的日期按无日期处理（剔除），与时间窗语义一致。"""
    assert search_v3._apply_time_window(
        [{"title": "x", "published_at": "3 hours ago"}], "7d", None) == []
    assert search_v3._apply_time_window(
        [{"title": "x", "published_at": None}], "7d", None) == []


# ── 2. CLI 成功路径的时间窗后过滤 ─────────────────────────────────────────────

def test_cli_success_path_applies_time_window(monkeypatch):
    """until 此前在 CLI 成功路径 100% 失效（结果直接 return，不经过滤）。"""
    captured = {}

    def fake_cli(spec, query, n, timeout, since=None, until=None):
        captured["since"], captured["until"] = since, until
        return [{"title": "news", "url": "https://n.example.com/1",
                 "published_at": "2026-09-28T15:30:11+00:00",
                 "source": "local_ddgs_news"}], ""

    monkeypatch.setattr(search_v3, "_run_cli_engine", fake_cli)
    res, err = search_v3._search_one("local_ddgs_news", "q", n=5,
                                     until="2026-08-01")
    assert captured["until"] == "2026-08-01"
    assert err == ""
    assert res == []  # 命中日期晚于 until 上限 → 全部过滤（此前会原样返回）


def test_cli_success_path_keeps_in_window_results(monkeypatch):
    def fake_cli(spec, query, n, timeout, since=None, until=None):
        return [{"title": "fresh", "url": "https://n.example.com/2",
                 "published_at": _recent_iso_t(),
                 "source": "local_ddgs_news"}], ""

    monkeypatch.setattr(search_v3, "_run_cli_engine", fake_cli)
    res, err = search_v3._search_one("local_ddgs_news", "q", n=5, since="7d")
    assert err == "" and len(res) == 1
    assert res[0]["_engine"] == "local_ddgs_news"


# ── 3. 慢失败不重试 ────────────────────────────────────────────────────────────

def test_timeout_does_not_retry(monkeypatch):
    """TimeoutExpired 只调用一次子进程（此前重试一次 = 2 次 = 墙钟翻倍）。"""
    calls = {"n": 0}

    def fake_run(*a, **k):
        calls["n"] += 1
        raise subprocess.TimeoutExpired(cmd=a[0] if a else "ddgs", timeout=8)

    import shutil as _shutil
    monkeypatch.setattr(_shutil, "which", lambda cmd: "/usr/bin/ddgs")
    monkeypatch.setattr(search_v3.subprocess, "run", fake_run)
    results, err = search_v3._run_cli_engine(
        {"cli_command": "ddgs", "cli_args": ["text", "-q", "{query}"],
         "key": "k"}, "q", 5, 8)
    assert calls["n"] == 1
    assert results == []
    assert "timed out" in err


def test_fast_failure_still_retries(monkeypatch):
    """快失败（rc=0 + 错误标记）保留重试——那才是真间歇。"""
    calls = {"n": 0}

    def fake_run(*a, **k):
        calls["n"] += 1

        class P:
            returncode = 0
            stdout = "DDGSException: DecodeError" if calls["n"] == 1 \
                else '[{"title": "ok", "href": "https://x.example.com/1"}]'
            stderr = ""

        return P()

    import shutil as _shutil
    monkeypatch.setattr(_shutil, "which", lambda cmd: "/usr/bin/ddgs")
    monkeypatch.setattr(search_v3.subprocess, "run", fake_run)
    results, err = search_v3._run_cli_engine(
        {"cli_command": "ddgs", "cli_args": ["text", "-q", "{query}"],
         "key": "k"}, "q", 5, 8)
    assert calls["n"] == 2
    assert err == "" and len(results) == 1


def test_slow_empty_result_not_retried(monkeypatch):
    """慢空结果不重试（G 修订，2026-09-29）。

    实测推翻「管道排空」假设后的修正：12.1s 尾部的真实结构是
    「第一次 4.4s 慢空（No results）→ 重试 → 第二次挂满 8s 超时」。
    后端真跑完检索才返回的空是真空/慢性故障，重试大概率重演——
    只有快失败（传输层瞬时错误，<2.5s 内暴露）才重试。
    本用例把阈值钉到 0：任何耗时 >0 的失败都不重试，锁定判据生效。
    """
    calls = {"n": 0}

    def fake_run(*a, **k):
        calls["n"] += 1

        class P:
            returncode = 0
            stdout = "DDGSException: DDGSException('No results found.')"
            stderr = ""

        return P()

    import shutil as _shutil
    monkeypatch.setattr(_shutil, "which", lambda cmd: "/usr/bin/ddgs")
    monkeypatch.setattr(search_v3.subprocess, "run", fake_run)
    # 打桩在读取处：_RETRY_FAST_S 与重试循环随 71d009d 的模块解耦搬到了
    # cli_runner，search_v3 只剩 import 转出（打在那里是空操作 → 阈值仍是
    # 2.5s，立即返回的空结果被判为「快失败」而重试，断言 2 != 1）。
    monkeypatch.setattr(cli_runner, "_RETRY_FAST_S", 0.0)
    results, err = search_v3._run_cli_engine(
        {"cli_command": "ddgs", "cli_args": ["text", "-q", "{query}"],
         "key": "k"}, "q", 5, 8)
    assert calls["n"] == 1  # 此前恒重试 = 2 次调用
    assert results == []
    assert "No results" in err


def test_retry_threshold_is_fast_failure_semantics():
    """阈值语义自证：默认值落在「传输层瞬时错误」量级（<3s），而非超时量级。"""
    assert 0 < search_v3._RETRY_FAST_S < 3


# ── 4. engines_used 路由序 ────────────────────────────────────────────────────

def test_engines_used_follows_routed_order(monkeypatch):
    """先提交的引擎更慢时，engines_used 仍按路由序（此前按完成序会倒置）。"""

    def fake_search_one(name, query, n=5, timeout=None, since=None, until=None):
        if name == "local_bing":
            time.sleep(0.25)
            return [{"title": "b", "url": "https://b.example.com/1",
                     "score": 0.9}], ""
        return [{"title": "y", "url": "https://y.example.com/1",
                 "score": 0.8}], ""

    monkeypatch.setattr(search_v3, "_search_one", fake_search_one)
    out = search_v3.search_engines("q", engines=["local_bing", "local_brave"],
                                   n=3, skip_cache=True, mode="deep")
    assert out["engines_used"] == ["local_bing", "local_brave"]


# ── 5. 健康探针 which 短路 ────────────────────────────────────────────────────

def test_cli_health_probe_shortcircuits_on_missing_binary(monkeypatch):
    def _no_spawn(*a, **k):
        raise AssertionError("二进制缺失时不应 spawn --help 子进程")

    monkeypatch.setattr(subprocess, "run", _no_spawn)
    rep = _check_cli_engine("local_x", {"cli_command": "definitely_missing_xyz_987"},
                            timeout=5)
    assert rep["available"] is False
    assert rep["fail_reason"] == "cli_not_found"
    assert rep["latency_ms"] == 0


# ── 6. 子技能时间窗入参与主仓 time_utils 同源（2026-12-28） ────────────────────

def test_parse_time_accepts_main_cli_forms():
    """主仓 CLI 承诺的 YYYY / YYYY-MM / YYYYMMDD / epoch 秒此前在 local-search 静默失效。"""
    assert search_v3._parse_time("2026") == "2026-01-01"
    assert search_v3._parse_time("2026-02") == "2026-02-01"
    assert search_v3._parse_time("20261226") == "2026-12-26"
    assert search_v3._parse_time("1789000000") == datetime.fromtimestamp(1789000000).date().isoformat()
    assert search_v3._parse_time("7d") is not None
    assert search_v3._parse_time("1m") is not None  # 子技能既有承诺（30 天）


def test_parse_time_rejects_invalid_calendar_dates():
    """非法日历值不再原样透传成「看似生效」的过滤边界。"""
    assert search_v3._parse_time("2026-02-30") is None
    assert search_v3._parse_time("2026-13-01") is None
    assert search_v3._parse_time("garbage") is None


def test_parse_time_upper_anchors_coarse_bounds():
    """until=YYYY / YYYY-MM 锚定年末/月末，与主仓 normalize_time_window 同口径。"""
    assert search_v3._parse_time("2026", is_upper=True) == "2026-12-31"
    assert search_v3._parse_time("2026-02", is_upper=True) == "2026-02-28"
