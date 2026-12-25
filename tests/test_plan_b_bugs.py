#!/usr/bin/env python3
"""test_plan_b_bugs.py — 方案 B 确定性低级 Bug 回归测试（TDD 红→绿）。"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
LOCAL_SEARCH_DIR = ROOT / "sub-skills" / "local-search"
ARGO_SEARCH_SCRIPTS = ROOT / "sub-skills" / "argo-search" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_engine_dispatch_budget_context_restored_cleanly():
    """engine_dispatch 子线程执行完毕后必须成对恢复预算上下文且不泄漏预算态。"""
    import time as _time
    import engine_budget as eb
    import engine_dispatch

    seen_budget = []
    def fake_search(query, eng, **kw):
        seen_budget.append(eb.remaining())
        return [{"title": "ok", "url": "https://example.com/1", "snippet": "s", "source": eng}]

    class DummyQuotaBatch:
        def add(self, *a, **k): pass
        def flush(self): pass

    run = engine_dispatch.run_dispatch(
        query="test",
        retrieval_query="test",
        engines=["demo_eng"],
        decision={},
        parallel=True,
        domain="general",
        mode="fast",
        depth="fast",
        max_results=3,
        timeout=5,
        net_timeout=5.0,
        skip_cache=True,
        cache=None,
        breaker=None,
        since_iso=None,
        until_iso=None,
        t0=_time.time(),
        t0_mono=_time.monotonic(),
        engine_search=fake_search,
        get_engines_fn=lambda: {"demo_eng": {"enabled": True}},
        get_execution_config_fn=lambda: {},
        missing_env_for=lambda e: [],
        classify_outcome=lambda e, res, ms: {"engine": e, "status": "ok", "results_count": len(res), "latency_ms": ms},
        quota_batch=DummyQuotaBatch(),
        note_quota_exhausted=lambda *a, **k: None,
        per_engine_budget_s=4.0,
        fast_budget_s=4.0,
        auto_budget_s=4.0,
        primary_grace_s=0.0,
    )
    assert seen_budget and seen_budget[0] is not None and seen_budget[0] <= 4.1
    assert eb.remaining() is None, "调度结束后主线程不应残留泄漏预算"
    assert len(run.raw_results.get("demo_eng") or []) == 1


def test_conn_pool_pooled_open_safety_guards(monkeypatch):
    """pooled_open 必须放行 localhost/内网与带凭证代理回退 open_url，且不对超时 POST 重放。"""
    import urllib.request
    import conn_pool
    import net_proxy

    # 1. localhost 回退 open_url（返回 None）
    assert conn_pool.pooled_open(urllib.request.Request("http://localhost:8080/search"), timeout=2.0) is None

    # 2. 带凭证 HTTP 代理回退 open_url（返回 None）
    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda url, include_standard_env=True: "http://user:pass@proxy.example:8080")
    monkeypatch.setattr(net_proxy, "explicit_direct", lambda url: False)
    assert conn_pool.pooled_open(urllib.request.Request("https://api.example.com/v1"), timeout=2.0) is None

    # 3. 复用连接上 POST 遇 TimeoutError 严禁重试重放，且异常后连接必须回收（_live 归零）
    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda url, include_standard_env=True: None)
    calls = [0]
    class TimeoutConn:
        def request(self, *a, **k):
            calls[0] += 1
            raise TimeoutError("read timed out")
        def close(self): pass

    key = ("https", "api.example.com", 443, "")
    conn_pool.clear()
    monkeypatch.setattr(conn_pool, "borrow_via_net_proxy", lambda parsed, timeout, px: (TimeoutConn(), key, True))
    conn_pool._live[key] = 1
    post_req = urllib.request.Request("https://api.example.com/v1/search", data=b'{"q":"x"}', method="POST")
    with pytest.raises(TimeoutError):
        conn_pool.pooled_open(post_req, timeout=1.0)
    assert calls[0] == 1, f"超时 POST 被重放了 {calls[0]} 次"
    assert conn_pool._live.get(key, 0) == 0, "异常后 _live 计数未回收"


def test_conn_pool_pooled_open_sends_urllib_implicit_headers(monkeypatch):
    """池路径绕过了 urllib 的 OpenerDirector：调用方没设 User-Agent / Accept-Encoding 时，
    必须补上 urllib 默认 opener 会隐式添加的同名头，保证与回退 open_url 的请求头一致。

    2026-12-25 实测：池路径裸发（无 user-agent / accept-encoding），回退路径带
    Python-urllib/x.y 与 identity。GitHub API 等对缺 User-Agent 的请求直接 403。
    """
    import urllib.request
    import conn_pool
    import net_proxy

    monkeypatch.setattr(net_proxy, "resolve_proxy", lambda url, include_standard_env=True: None)
    monkeypatch.setattr(net_proxy, "explicit_direct", lambda url: False)
    seen = []

    class _Resp:
        status = 200
        reason = "OK"
        will_close = False
        headers = {"Content-Type": "application/json"}

        def read(self, n=-1):
            return b"{}"

    class Conn:
        sock = None

        def request(self, method, selector, body=None, headers=None):
            seen.append({k.lower(): v for k, v in (headers or {}).items()})

        def getresponse(self):
            return _Resp()

        def close(self):
            pass

    conn_pool.clear()
    monkeypatch.setattr(conn_pool, "borrow_via_net_proxy", lambda parsed, timeout, px: (Conn(), ("https", "api.example.com", 443, ""), False))
    assert conn_pool.pooled_open(urllib.request.Request("https://api.example.com/v1"), timeout=2.0) is not None
    implicit = seen[-1]
    assert implicit.get("user-agent") == f"Python-urllib/{urllib.request.__version__}", implicit
    assert implicit.get("accept-encoding") == "identity", implicit
    # 调用方显式设置的请求头不被覆盖
    custom = urllib.request.Request("https://api.example.com/v1", headers={"User-Agent": "argo-test/1", "Accept-Encoding": "gzip"})
    assert conn_pool.pooled_open(custom, timeout=2.0) is not None
    assert seen[-1]["user-agent"] == "argo-test/1" and seen[-1]["accept-encoding"] == "gzip"


def test_http_client_custom_limit_bucket_isolated_by_engine():
    """不在 _HOST_GROUP_RULES 中的自定义限流引擎不得共享 'None|...' 桶互锁。"""
    import http_client as hc

    hc._BUCKETS.clear()
    hc._bucket_last_used.clear()
    hc.register_spec_limit("custom_eng_a", 1, 0.0)
    hc.register_spec_limit("custom_eng_b", 1, 0.0)
    try:
        with hc.host_throttle("https://alpha.custom-unlisted.example/api", engine="custom_eng_a"):
            pass
        with hc.host_throttle("https://beta.custom-unlisted.example/api", engine="custom_eng_b"):
            pass
        keys = [k for k in hc._BUCKETS if "1|0.0" in k or "1|0" in k]
        assert not any(k.startswith("None|") for k in hc._BUCKETS), f"出现 None 碰撞桶: {list(hc._BUCKETS)}"
        assert len(keys) >= 2, f"两个不同自定义引擎共享了同一桶: {keys}"
    finally:
        for attr in ("_SPEC_LIMITS", "_ENGINE_SPEC_LIMITS", "_CUSTOM_LIMITS"):
            d = getattr(hc, attr, None)
            if isinstance(d, dict):
                d.pop("custom_eng_a", None)
                d.pop("custom_eng_b", None)


def test_engine_failure_classifies_too_complicated_query_as_query_limit():
    """clinicaltrials 等引擎的 'Too complicated query' 属非引擎故障，不得触发熔断。"""
    import engine_failure as ef

    fault = ef.non_engine_fault(
        note={"category": "unknown", "reason": "insufficient-signal", "detail": "Error parsing query in Other terms: Too complicated query"},
    )
    assert fault == ef.QUERY_LIMIT, f"期望 {ef.QUERY_LIMIT}，实际 {fault}"


def test_mcp_local_cache_concurrent_thread_safety(tmp_path, monkeypatch):
    """mcp_local 的 _MCP_LOCAL_CACHE 在 8 线程并发写入与淘汰时不得抛 RuntimeError。"""
    import mcp_local

    (tmp_path / "a.txt").write_text("hello world\n", encoding="utf-8")
    monkeypatch.setattr(mcp_local, "_MCP_LOCAL_CACHE_MAX", 4)
    monkeypatch.setitem(sys.modules, "local_seek", type("M", (), {
        "_is_broad_local_root": staticmethod(lambda p: False),
        "seek_query_payload": staticmethod(lambda q, p, n, **kw: {"mode": "fast", "elapsed_ms": 1, "results": [{"path": str(tmp_path / "a.txt"), "line": 1, "snippet": q}]}),
    })())

    errors = []
    def worker(idx: int) -> None:
        try:
            for j in range(10):
                res = mcp_local.handle_local_search(
                    {"query": f"q-{idx}-{j}", "path": str(tmp_path), "max_results": 3},
                    ok_fn=lambda obj, pretty=False: obj,
                    clamp_int_fn=lambda v, d, lo, hi: max(lo, min(hi, int(v))),
                    lazy_cached_fn=lambda name: sys.modules["local_seek"],
                )
                assert res["count"] == 1
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert not errors, f"并发访问 _MCP_LOCAL_CACHE 报错: {errors}"


def test_mcp_screenshot_blocks_arbitrary_path_overwrite(tmp_path):
    """argo_screenshot 的 output_path 必须拒绝写到临时目录/状态目录/白名单之外的任意路径。"""
    import mcp_handlers

    outside_target = Path.home() / ".zshrc_argo_should_never_write"
    res = mcp_handlers.execute_tool(
        "argo_screenshot",
        {"url": "https://example.com", "output_path": str(outside_target)},
    )
    assert res.get("isError") is True, f"未拦截越界 output_path: {res}"
    assert not outside_target.exists()


def test_search_pipeline_filters_sites_before_truncation():
    """site: 过滤必须在 run_filter_chain 中执行，避免站外结果先占满 max_results 后被滤空。"""
    import pipeline_stages as ps

    items = [
        {"title": "Off-site 1", "url": "https://other1.com/a", "snippet": "x", "score": 0.99},
        {"title": "Off-site 2", "url": "https://other2.com/b", "snippet": "x", "score": 0.98},
        {"title": "On-site 1", "url": "https://docs.python.org/3/library/asyncio.html", "snippet": "asyncio", "score": 0.70},
    ]
    kept, rep, _ = ps.run_filter_chain(
        items,
        decision={"operators": {"sites": ["docs.python.org"], "exclude_sites": []}},
        pool_limit=None,
        exclude_terms=[],
        time_aware=False,
        since_ts=None,
        until_ts=None,
        since_iso=None,
        until_iso=None,
        domain="english_tech",
        engines=["exa"],
        lang_script={},
        lang_prefer_rerank_fn=lambda xs, _: xs,
        apply_time_window_fn=lambda xs, s, u: (xs, 0),
        log_fn=lambda _: None,
    )
    assert [r["url"] for r in kept] == ["https://docs.python.org/3/library/asyncio.html"]
    assert rep.site_filtered == 2


def test_local_search_does_not_mutate_cached_spec(monkeypatch):
    """local-search _search_one 不得原地修改 _load_config() 缓存的共享 spec 字典。"""
    if str(LOCAL_SEARCH_DIR) not in sys.path:
        sys.path.insert(0, str(LOCAL_SEARCH_DIR))
    import search_v3

    shared_spec = {"enabled": True, "url": "https://example.com/search?q={query}", "format": "json"}
    monkeypatch.setattr(search_v3, "_load_config", lambda: {"settings": {}, "engines": {"demo": shared_spec}})
    monkeypatch.setattr(search_v3, "_load_parse_maps", lambda: {})
    monkeypatch.setattr(search_v3, "_fetch", lambda *a, **k: "")

    search_v3._search_one("demo", "hello", n=3)
    assert "_base" not in shared_spec, "_search_one 原地污染了 @lru_cache 共享 spec"


def test_kaze_adapter_close_releases_stdio_and_no_unbounded_stderr_pipe():
    """kaze_adapter._MCP.close() 必须显式关闭所有管道句柄，且不以阻塞 stderr.read 导致卡死。"""
    if str(ARGO_SEARCH_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(ARGO_SEARCH_SCRIPTS))
    import kaze_adapter

    closed = []
    class FakePipe:
        def __init__(self, name): self.name = name
        def close(self): closed.append(self.name)
    class FakeProc:
        def __init__(self):
            self.stdin = FakePipe("stdin")
            self.stdout = FakePipe("stdout")
            self.stderr = FakePipe("stderr")
        def wait(self, timeout=5): return 0
        def poll(self): return 0

    mcp = object.__new__(kaze_adapter._MCP)
    mcp.p = FakeProc()
    mcp.close()
    assert set(closed) == {"stdin", "stdout", "stderr"}, f"未关闭全部子进程管道: {closed}"
