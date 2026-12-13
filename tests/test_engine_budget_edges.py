#!/usr/bin/env python3
"""引擎预算在真实阻塞边界上的回归锁：MCP 半行读取与域族并发排队。"""

from __future__ import annotations

import os
import sys
import tempfile
import threading

os.environ.setdefault("ARGO_STATE_DIR", tempfile.mkdtemp(prefix="argo-budget-edge-test-"))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import engine_budget as eb  # noqa: E402


def test_mcp_stdio_partial_line_cannot_block_past_budget():
    """半行写入不得让响应读取阻塞到截止期之后。"""
    from engines_mcp import _StdioChannel

    ch = _StdioChannel.__new__(_StdioChannel)
    ch._timeout = 5.0
    ch._read_buffer = bytearray()
    r_fd, w_fd = os.pipe()

    class _Stdin:
        def write(self, _data):
            pass

        def flush(self):
            pass

    ch._proc = type("P", (), {
        "stdin": _Stdin(),
        "stdout": os.fdopen(r_fd, "rb", buffering=0),
    })()
    ch._start_reader()
    acquired = threading.Event()
    errors: list[BaseException] = []

    def _exchange():
        try:
            with eb.bind_budget(0.12):
                ch._exchange({"id": 1, "method": "tools/call"}, notify=False)
        except BaseException as exc:  # 线程内回传，避免断言被线程吞掉
            errors.append(exc)
        finally:
            acquired.set()

    # 只写半行，管道在请求截止期内保持打开。
    os.write(w_fd, b'{"jsonrpc":"2.0"')
    worker = threading.Thread(target=_exchange, daemon=True)
    worker.start()
    try:
        assert acquired.wait(0.4), "半行读取阻塞超过了引擎预算"
        assert len(errors) == 1 and isinstance(errors[0], TimeoutError), errors
    finally:
        os.close(w_fd)
        worker.join(timeout=1.0)
        ch._reader.join(timeout=1.0)
        ch._proc.stdout.close()
        assert not ch._reader.is_alive()


def test_host_throttle_semaphore_wait_respects_budget():
    """同域并发名额被占用时，排队等待也必须吃引擎预算，不能等满他人请求。"""
    import http_client as hc

    bucket = hc._HostBucket(max_concurrency=1, min_interval_ms=0)
    acquired = threading.Event()
    finished = threading.Event()
    errors: list[BaseException] = []

    def _wait_for_slot():
        try:
            with eb.bind_budget(0.12):
                with bucket.lease():
                    acquired.set()
        except BaseException as exc:  # 线程内回传，避免断言被线程吞掉
            errors.append(exc)
        finally:
            finished.set()

    with bucket.lease():
        worker = threading.Thread(target=_wait_for_slot, daemon=True)
        worker.start()
        assert finished.wait(0.4), "并发名额排队没有在预算内收工"
        assert not acquired.is_set(), "预算已尽前不应拿到被占用的并发名额"
    worker.join(timeout=1.0)
    assert not acquired.is_set(), "释放名额后预算已尽的请求仍被放行"
    assert len(errors) == 1 and isinstance(errors[0], eb.BudgetExhausted), errors


def test_curl_post_subsecond_timeout_does_not_pass_zero(monkeypatch):
    """curl_post 剩余预算 <1s 时不得传 --max-time 0（curl 语义=无限超时）。"""
    import http_curl

    seen_cmd: list[list[str]] = []

    class _Done:
        stdout = b"ok\n200\nhttps://example.com\ntext/plain"

    def _fake_run(cmd, **_kw):
        seen_cmd.append(list(cmd))
        return _Done()

    monkeypatch.setattr(http_curl.subprocess, "run", _fake_run)
    monkeypatch.setattr(http_curl, "_proxy_arg", lambda _u: None)

    with eb.bind_budget(0.6):
        res = http_curl.curl_post("https://example.com/p", b"a=1", 0.6, {})
    assert res["status"] == 200
    assert seen_cmd, "未触发 curl 调用"
    idx = seen_cmd[0].index("--max-time")
    max_time_arg = seen_cmd[0][idx + 1]
    assert max_time_arg != "0", f"亚秒级超时被截成 0（无限等待）: {seen_cmd[0]}"
    assert 0.1 <= float(max_time_arg) <= 0.65

    # 预算耗尽（< MIN_ATTEMPT_S）时不得再拉起 curl 子进程
    seen_cmd.clear()
    with eb.bind_budget(0.05):
        res2 = http_curl.curl_post("https://example.com/p", b"a=1", 5.0, {})
    assert res2["status"] == 0 and not seen_cmd


def test_twitter_cli_respects_engine_budget(monkeypatch):
    """twitter_cli 子进程必须受外层 engine_budget 约束：耗尽不拉起、在途夹紧。"""
    import engines_twitter_cli as etc

    seen_timeouts: list[float] = []

    class _Done:
        returncode = 0
        stdout = b'{"ok": true, "schema_version": "1", "data": []}'

    def _fake_run(_cmd, **kw):
        seen_timeouts.append(float(kw["timeout"]))
        return _Done()

    monkeypatch.setattr(etc.shutil, "which", lambda _name: sys.executable)
    monkeypatch.setattr(etc, "build_child_env",
                        lambda _eng, _spec, extra_env=None: {
                            "TWITTER_AUTH_TOKEN": "tok", "TWITTER_CT0": "ct0",
                        })
    monkeypatch.setattr(etc.subprocess, "run", _fake_run)

    fn = etc._build_twitter_cli_engine({"timeout": 20})
    with eb.bind_budget(0.8):
        fn("python", n=3)
    assert len(seen_timeouts) == 1 and seen_timeouts[0] <= 0.85

    seen_timeouts.clear()
    with eb.bind_budget(0.05):
        out = fn("python", n=3)
    assert not seen_timeouts, "预算耗尽时不应再拉起 twitter-cli 子进程"
    assert out["items"] == [] and out["errors"] and "timed out" in out["errors"][0].get("error", "")


def test_mcp_stdio_close_reaps_process_and_closes_pipes():
    """_StdioChannel.close() 必须回收子进程并关闭 stdin/stdout 管道防泄漏。"""
    from engines_mcp import _StdioChannel

    ch = _StdioChannel([sys.executable, "-c", "import time; time.sleep(30)"], {}, 0.5)
    ch.close()
    assert ch._proc.poll() is not None, "子进程未被 wait() 回收"
    assert ch._proc.stdin.closed and ch._proc.stdout.closed
    assert not ch._reader.is_alive(), "stdout 读取线程未被回收"
    ch.close()


def test_mcp_stdio_skips_spawn_when_budget_exhausted(monkeypatch):
    """引擎预算不足 MIN_ATTEMPT_S 时不得再 Popen 拉起 MCP stdio 子进程。"""
    import engines_mcp

    spawned: list = []

    def _boom_popen(*args, **kwargs):
        spawned.append(args)
        raise AssertionError("预算已耗尽时不应拉起子进程")

    monkeypatch.setattr(engines_mcp.subprocess, "Popen", _boom_popen)
    eng = engines_mcp._build_mcp_engine({
        "_name": "test_mcp",
        "type": "mcp",
        "transport": "stdio",
        "command": [sys.executable, "-c", "pass"],
        "tool": "search",
        "timeout": 5,
    })
    with eb.bind_budget(0.05):
        out = eng("hello", n=3)
    assert out == [] and not spawned


def test_nested_bind_budget_only_tightens_never_loosens():
    """嵌套 bind_budget 不得放宽或清零外层截止期。"""
    with eb.bind_budget(0.6):
        outer_left = eb.remaining()
        assert outer_left is not None
        with eb.bind_budget(30.0):
            inner_left = eb.remaining()
            assert inner_left is not None and inner_left <= outer_left + 0.05
        with eb.bind_budget(None):
            still_bound = eb.remaining()
            assert still_bound is not None and still_bound <= outer_left + 0.05
        with eb.bind_budget(0):
            still_bound2 = eb.remaining()
            assert still_bound2 is not None and still_bound2 <= outer_left + 0.05


def test_clamp_timeout_guards_none_nan_and_non_positive():
    """已绑定预算时，None / NaN / <=0 均不得穿透为无限或非法超时。"""
    with eb.bind_budget(1.0):
        for bad in (None, float("nan"), float("inf"), 0, -5.0):
            clamped = eb.clamp_timeout(bad, "unit")
            assert isinstance(clamped, float) and 0 < clamped <= 1.0


def test_conn_pool_borrow_and_curl_get_respect_budget(monkeypatch):
    """conn_pool.borrow 下沉预算夹紧；curl_get 预算耗尽不误报 SSRF 拦截。"""
    from urllib.parse import urlparse
    import conn_pool
    import http_curl

    seen: list[float] = []

    def _fake_factory(parsed, timeout, proxy_url):
        seen.append(timeout)
        return type("C", (), {"sock": None, "close": lambda self: None})()

    with eb.bind_budget(0.8):
        conn_pool.borrow(urlparse("https://example.com/"), 30.0, None, _fake_factory)
    assert len(seen) == 1 and 0 < seen[0] <= 0.85

    with eb.bind_budget(0.05):
        res = http_curl.curl_get("https://example.com/", 10.0, {})
    assert res["status"] == 0
    assert "SSRF" not in (res.get("error") or "")
    assert "预算" in (res.get("error") or "")
