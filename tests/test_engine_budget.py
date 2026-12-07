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


# ── 5. HttpClient / net_proxy.http_get / 子线程 / CLI 子进程补漏锁 ───────────

def test_http_client_get_and_post_respect_engine_budget(monkeypatch):
    """HttpClient.get/post 接入 timeout_scope：按剩余预算夹紧，预算用尽不重试。"""
    import http_client as hc

    seen: list[float] = []

    def fake_do_get(self, url, extra_headers, follow_redirects):
        seen.append(float(self.timeout))
        time.sleep(0.35)
        return {"status": 200, "headers": {}, "text": "ok", "url": url, "elapsed_ms": 350}

    def fake_do_post(self, url, payload, extra_headers, follow_redirects):
        seen.append(float(self.timeout))
        raise TimeoutError("should not retry after budget exhausted")

    monkeypatch.setattr(hc.HttpClient, "_do_get", fake_do_get)
    monkeypatch.setattr(hc.HttpClient, "_do_post", fake_do_post)

    client = hc.HttpClient(timeout=20.0, max_retries=2, jitter=False)
    with eb.bind_budget(1.0):
        for i in range(6):
            client.get(f"https://example.com/{i}")
    # 退出后恢复原始 timeout，且总授予等待不再是 6×20s=120s
    assert client.timeout == 20.0
    assert 1 <= len(seen) <= 4
    assert all(t <= 1.0 + 1e-6 for t in seen), seen

    # 预算已尽时 post 不得发起请求、不得重试/睡眠
    seen.clear()
    t0 = time.monotonic()
    with eb.bind_budget(0.05):
        resp = client.post("https://example.com/post", body={"q": "x"})
    assert seen == []
    assert resp["status"] == 0 and "预算" in resp["error"]
    assert time.monotonic() - t0 < 0.3


def test_http_client_get_impersonated_clamps_each_profile(monkeypatch):
    """get_impersonated 多指纹轮换逐次夹紧剩余预算，耗尽即停。"""
    import http_client as hc
    cr = pytest.importorskip("curl_cffi.requests")

    attempts: list[tuple[str, float]] = []

    def fake_cr_get(url, **kw):
        attempts.append((str(kw.get("impersonate")), float(kw.get("timeout"))))
        time.sleep(0.45)
        raise TimeoutError("simulated timeout")

    monkeypatch.setattr(cr, "get", fake_cr_get)
    client = hc.HttpClient(timeout=12.0, max_retries=0, jitter=False)
    with eb.bind_budget(1.0):
        resp = client.get_impersonated("https://example.com/feed",
                                       profiles=["chrome", "safari", "firefox"])
    assert resp["status"] == 0
    assert len(attempts) < 3, f"3 个指纹不该全部打满：{attempts}"
    assert all(to <= 1.0 + 1e-6 for _, to in attempts), attempts


def test_net_proxy_http_get_does_not_retry_budget_exhausted(monkeypatch):
    """net_proxy.http_get 遇到 BudgetExhausted 必须立刻重抛，不得落入 OSError 重试睡眠。"""
    calls = 0
    orig_open = net_proxy.open_url

    def spy_open(req, timeout=10.0):
        nonlocal calls
        calls += 1
        return orig_open(req, timeout=timeout)

    monkeypatch.setattr(net_proxy, "open_url", spy_open)
    t0 = time.monotonic()
    with eb.bind_budget(0.05):
        with pytest.raises(eb.BudgetExhausted):
            net_proxy.http_get("https://example.com/x", timeout=10.0, max_retries=2)
    assert calls == 1
    assert time.monotonic() - t0 < 0.3


def test_propagate_passes_deadline_to_worker_threads():
    """ThreadPoolExecutor 工作线程经 propagate 继承主线程截止时间，且退出后清干净。"""
    from concurrent.futures import ThreadPoolExecutor

    with eb.bind_budget(1.0):
        with ThreadPoolExecutor(max_workers=2) as pool:
            rems = list(pool.map(eb.propagate(lambda _: eb.remaining()), [1, 2]))
            # 同一线程池的裸任务不应被残留污染
            after = list(pool.map(lambda _: eb.remaining(), [1, 2]))
    assert all(r is not None and 0 < r <= 1.0 for r in rems), rems
    assert after == [None, None], after


def test_engines_base_run_clamps_subprocess_timeout(monkeypatch):
    """engines_base._run 绑定预算时夹紧 subprocess.run 超时，预算耗尽时不拉起子进程。"""
    import engines_base as ebase

    seen_timeouts: list[float] = []

    class _FakeProc:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kw):
        seen_timeouts.append(float(kw["timeout"]))
        return _FakeProc()

    monkeypatch.setattr(ebase.subprocess, "run", fake_run)
    with eb.bind_budget(1.2):
        assert ebase._run(["echo", "hi"], timeout=10.0, engine_name="cli_test") == "ok"
    assert len(seen_timeouts) == 1 and seen_timeouts[0] <= 1.2 + 1e-6

    seen_timeouts.clear()
    with eb.bind_budget(0.05):
        assert ebase._run(["echo", "hi"], timeout=10.0, engine_name="cli_test") == ""
    assert seen_timeouts == []


def test_local_search_subprocess_fallback_clamps_to_remaining_budget(monkeypatch):
    """local_search 的进程内尝试 + subprocess 回退是串行双段，须共用一份预算。

    回归 4d45d8d 的同根因：回退段拿全额 timeout，整次调用最坏 2× 预算。
    """
    import engines as eng

    builder = eng._build_local_search_engine({
        "cmd": ["fake-local-search"],
        "search_args": ["{query}"],
    })
    # 进程内尝试必然失败 → 走回退
    monkeypatch.setattr(eng, "_sys_path_tmp", lambda _p: _raise_import_error())

    seen_timeouts: list[float] = []

    class _FakeProc:
        returncode = 0
        stdout = "{}"
        stderr = ""

    def fake_run(cmd, **kw):
        seen_timeouts.append(float(kw["timeout"]))
        return _FakeProc()

    import subprocess as _sp
    monkeypatch.setattr(_sp, "run", fake_run)

    with eb.bind_budget(1.2):
        builder("q", timeout=10.0)
    assert len(seen_timeouts) == 1 and seen_timeouts[0] <= 1.2 + 1e-6, seen_timeouts

    # 预算已尽：不拉起注定超时的子进程
    seen_timeouts.clear()
    with eb.bind_budget(0.05):
        builder("q", timeout=10.0)
    assert seen_timeouts == [], seen_timeouts


def _raise_import_error():
    import contextlib

    @contextlib.contextmanager
    def _cm():
        raise ImportError("force in-process attempt to fail")
        yield
    return _cm()


# ── 7. curl 回退子进程硬超时不越预算（2026-11-30 复核）────────────────────────

def test_curl_proc_timeout_stays_inside_budget():
    # 未绑定：保留历史宽限 base+5（curl 自己按 --max-time 收工）
    assert eb.curl_proc_timeout(12) == 17.0
    with eb.bind_budget(2.0):
        assert eb.curl_proc_timeout(12) <= 3.01
    with eb.bind_budget(0.05):
        # 剩 0.05s 时上限是 0.05+1s 的进程收尾余量；再紧也不低于 0.2s 下限
        assert eb.curl_proc_timeout(12) <= 1.1


def test_curl_get_uses_clamped_process_timeout(monkeypatch):
    import http_curl

    captured: dict = {}

    class _R:
        stdout = b"hello\n200\nhttp://example.com/final\ntext/plain"

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        captured["cmd"] = cmd
        return _R()

    monkeypatch.setattr(http_curl, "resolve_redirect_chain",
                        lambda url, headers, timeout, limit=None: url)
    monkeypatch.setattr(http_curl.subprocess, "run", fake_run)

    with eb.bind_budget(1.0):
        out = http_curl.curl_get("http://example.com", 5.0,
                                 {"User-Agent": "test"})
    assert out["status"] == 200
    assert out["text"] == "hello"
    # 修复前这里写死 timeout+5=10s；绑定 1s 预算后必须收敛到 ≤2s
    assert captured["timeout"] <= 2.01


# ── 8. MCP stdio：握手与工具调用共用剩余预算 ─────────────────────────────────

def test_mcp_stdio_exchange_shares_remaining_budget(monkeypatch):
    import io
    import os

    from engines_mcp import _StdioChannel

    ch = _StdioChannel.__new__(_StdioChannel)
    ch._timeout = 5.0
    ch._read_buffer = bytearray()
    r_fd, w_fd = os.pipe()
    ch._proc = type("P", (), {
        "stdin": io.StringIO(),
        "stdout": os.fdopen(r_fd, "rb", buffering=0),
    })()
    ch._start_reader()
    try:
        t0 = time.monotonic()
        with eb.bind_budget(0.12), pytest.raises(TimeoutError):
            ch._exchange({"id": 1, "method": "tools/call"}, notify=False)
        # 修复前每次 _exchange 都拿满 self._timeout=5s，这里会等满 5s
        assert time.monotonic() - t0 < 0.4
    finally:
        os.close(w_fd)
        ch._reader.join(timeout=1.0)
        ch._proc.stdout.close()
        assert not ch._reader.is_alive()


# ── 9. 解链与反搜图直连纳入预算（2026-11-30 复核）────────────────────────────

def _hang_server():
    """本地只 accept、不回包的 TCP 服务端：请求必然走到超时，不依赖外网。"""
    import socket
    import threading

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    port = srv.getsockname()[1]

    def _loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=lambda c=conn: time.sleep(5),
                             daemon=True).start()

    threading.Thread(target=_loop, daemon=True).start()
    return srv, port


def test_jump_resolve_serial_stays_inside_budget(monkeypatch):
    """html_fetch 的逐条串行解链不得把单次引擎调用放大 n 倍。

    修复前（2026-11-30 实测）：绑定 2s 预算、声明 8s，单条实际 8.04s；
    串行 5 条 40.03s——解链器既不走 http_open 也不看剩余预算。
    """
    import jump_resolver

    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda *a, **k: None)
    srv, port = _hang_server()
    try:
        url = f"http://127.0.0.1:{port}/shell"
        with eb.bind_budget(0.8):
            t0 = time.monotonic()
            for _ in range(4):
                assert jump_resolver.resolve_jump_url(url, timeout=8.0) == ""
            wall = time.monotonic() - t0
        # 修复前 4 × 8s = 32s
        assert wall <= 0.8 + 0.8, f"预算 0.8s，实际墙钟 {wall:.2f}s"
    finally:
        srv.close()


def test_resolve_jump_urls_batch_inherits_budget(monkeypatch):
    """批量解链的 ThreadPoolExecutor 子线程必须继承父线程截止时间。

    不 propagate 时每个工作线程都是「未绑定预算」，按声明超时各自跑满。
    """
    import jump_resolver

    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda *a, **k: None)
    srv, port = _hang_server()
    try:
        urls = [f"http://127.0.0.1:{port}/s{i}" for i in range(6)]
        with eb.bind_budget(0.8):
            t0 = time.monotonic()
            assert jump_resolver.resolve_jump_urls(urls, timeout=2.5) == {}
            wall = time.monotonic() - t0
        # 修复前 6 条并发各拿满 2.5s → 墙钟 ≈2.5s
        assert wall <= 0.8 + 0.8, f"预算 0.8s，实际墙钟 {wall:.2f}s"
    finally:
        srv.close()


def test_reverse_image_saucenao_dual_profile_respects_budget(monkeypatch):
    """SauceNAO multipart 双指纹轮询：每档只能拿剩余预算，不是各拿满声明值。"""
    cr = pytest.importorskip("curl_cffi.requests")
    import engines_builders_reverse_image as ri

    grants: list[float] = []

    class _Resp:
        status_code = 500
        text = "blocked"

    def fake_post(*a, **kw):
        grants.append(float(kw["timeout"]))
        raise TimeoutError("simulated hang")

    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda *a, **k: None)
    monkeypatch.setattr(cr, "post", fake_post)

    with eb.bind_budget(1.0):
        out, err = ri._saucenao_post_file(
            [("q", "1")], b"\x89PNG", "a.png", "image/png",
            timeout=4.0, engine="saucenao")
    assert out is None
    # 修复前 [4.0, 4.0] 合计 8.0s（预算 1s）；现在每档都不得超过剩余量
    assert grants and all(g <= 1.0 + 1e-6 for g in grants), grants
    assert sum(grants) <= 2.5, grants


def test_reverse_image_tracemoe_dual_profile_respects_budget(monkeypatch):
    """trace.moe GET 双指纹同口径：第二档不得再拿满声明值。"""
    cr = pytest.importorskip("curl_cffi.requests")
    import engines_builders_reverse_image as ri

    grants: list[float] = []

    class _Resp:
        status_code = 500
        text = "blocked"

    def fake_get(*a, **kw):
        grants.append(float(kw["timeout"]))
        return _Resp()

    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda *a, **k: None)
    monkeypatch.setattr(cr, "get", fake_get)

    with eb.bind_budget(1.0):
        assert ri._tracemoe_get("https://example.com/a.png", timeout=4.0,
                                engine="animetrace") is None
    assert grants and all(g <= 1.0 + 1e-6 for g in grants), grants
    assert sum(grants) <= 2.5, grants
