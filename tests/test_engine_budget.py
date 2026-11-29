#!/usr/bin/env python3
"""test_engine_budget.py — 单次引擎调用的墙钟预算闸（engine_budget）回归锁。

## 锁什么

  1. 未绑定预算时 `clamp_timeout` 逐位返回原值、`sleep` 走真实 time.sleep：
     fetch / research / 测试直调 builder 等非引擎路径行为零变化。
  2. 绑定时单次请求超时夹到剩余量；剩余不足 MIN_ATTEMPT_S 抛 BudgetExhausted
     （TimeoutError 子类，`except Exception` 与超时归因两条路径都能接住）。
  3. 端到端：扇出型构建器（thesportsdb 3 端点 × 多变体）在 1s 预算下不再
     发出 30 个请求、授予等待合计也不再是预算的 30 倍。
     实测基线（2026-11-30）：修复前 2s 预算发 30 个请求、授予等待合计 60s。
  4. `safe_search` 把预算用尽记成 warning 而不是带堆栈的 error：它是预期内的
     收工信号，不该淹没成每引擎一条 error 风暴。
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("ARGO_STATE_DIR", tempfile.mkdtemp(prefix="argo-budget-test-"))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import pytest  # noqa: E402

import engine_budget as eb  # noqa: E402
import engines  # noqa: E402
import engines_builders_media as media  # noqa: E402
import net_proxy  # noqa: E402


# ── 1. 未绑定预算：零变化 ─────────────────────────────────────────────────────

def test_clamp_is_noop_without_budget():
    assert eb.clamp_timeout(7.5, "any") == 7.5
    assert eb.remaining() is None


def test_sleep_without_budget_really_sleeps(monkeypatch):
    seen: list[float] = []
    monkeypatch.setattr(eb.time, "sleep", lambda s: seen.append(s))
    eb.sleep(0.4)
    assert seen == [0.4]


def test_budget_is_restored_after_context():
    with eb.bind_budget(5.0):
        assert eb.remaining() is not None
    assert eb.remaining() is None


def test_non_positive_budget_means_no_gate():
    with eb.bind_budget(0):
        assert eb.clamp_timeout(3.0) == 3.0
        assert eb.remaining() is None


# ── 2. 绑定时：夹紧与用尽 ────────────────────────────────────────────────────

def test_clamp_shrinks_to_remaining():
    with eb.bind_budget(2.0):
        to = eb.clamp_timeout(10.0, "x")
        assert 0 < to <= 2.0


def test_clamp_keeps_smaller_declared_timeout():
    with eb.bind_budget(30.0):
        assert eb.clamp_timeout(4.0) == 4.0


def test_exhausted_budget_raises_timeout_error():
    with eb.bind_budget(0.05):
        time.sleep(0.06)
        with pytest.raises(eb.BudgetExhausted):
            eb.clamp_timeout(5.0, "x")
    # TimeoutError 子类：classify_error_status 与构建器的 except 都能按超时处理
    assert issubclass(eb.BudgetExhausted, TimeoutError)


def test_budget_sleep_truncates_to_remaining():
    seen: list[float] = []
    with eb.bind_budget(0.5):
        import unittest.mock as mock
        with mock.patch.object(eb.time, "sleep", lambda s: seen.append(s)):
            eb.sleep(4.0)
    assert len(seen) == 1 and 0 < seen[0] <= 0.5


# ── 3. 端到端：扇出型构建器 ─────────────────────────────────────────────────

def test_fanout_engine_respects_call_budget(monkeypatch):
    """thesportsdb 在 1s 预算下：请求数与授予等待总量都被闸住。

    修复前（2026-11-30 实测）：`_timeout=2` 发出 30 个请求，授予等待合计 60s。
    桩打在 `urllib.request.urlopen`（`net_proxy.open_url` 的下游），这样
    open_url 里的预算夹紧照常执行——直接替换 open_url 会把闸一起换掉。
    """
    grants: list[float] = []

    def slow_urlopen(req, timeout=10.0, **kw):
        grants.append(float(timeout))
        time.sleep(min(0.2, float(timeout)))
        raise TimeoutError("network hang")

    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda *a, **k: None)
    monkeypatch.setattr(net_proxy, "explicit_direct", lambda *a, **k: False)
    monkeypatch.setattr("urllib.request.urlopen", slow_urlopen)
    engines.get_registry()["thesportsdb"] = media._build_thesportsdb_engine(
        {"_name": "thesportsdb", "timeout": 10})

    t0 = time.monotonic()
    out = engines.search("LeBron James stats", "thesportsdb", n=5, timeout=1.0,
                         skip_cache=True)
    wall = time.monotonic() - t0

    assert out == []
    assert grants, "预算 1s 足够发起至少一次尝试"
    # 单次请求超时不得大于预算，且总授予等待不再随请求数线性膨胀
    assert all(g <= 1.0 + 1e-6 for g in grants), grants
    assert sum(grants) <= 3.0, f"授予等待合计 {sum(grants):.2f}s 远超预算"
    assert wall <= 1.0 + 0.6, f"预算 1s，实际墙钟 {wall:.2f}s"


# ── 4. 预算用尽的日志级别 ────────────────────────────────────────────────────

def test_safe_search_logs_budget_exhaustion_as_warning(monkeypatch):
    import logging

    records: list[logging.LogRecord] = []

    class _Cap(logging.Handler):
        def emit(self, record):
            records.append(record)

    lg = logging.getLogger("unified_search.engines")
    handler = _Cap()
    lg.addHandler(handler)
    old_level = lg.level
    lg.setLevel(logging.DEBUG)

    try:
        from engines_base import safe_search

        @safe_search
        def _engine():
            raise eb.BudgetExhausted("预算已用尽")

        assert _engine() == []
    finally:
        lg.removeHandler(handler)
        lg.setLevel(old_level)

    budget_records = [r for r in records if "预算" in r.getMessage()]
    assert budget_records, "预算用尽必须留下日志"
    assert all(r.levelno == logging.WARNING for r in budget_records), \
        [(r.levelname, r.getMessage()) for r in budget_records]
