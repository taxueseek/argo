#!/usr/bin/env python3
"""test_plan_b_hardening_20261226.py — 方案 B 确定性缺陷止血、性能减负与信源能力回归锁。

每条用例均针对具体缺陷或退步风险：若将旧实现放回，对应断言必红。
"""
from __future__ import annotations

import gzip
import io
import json
import os
import socket
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


# ── 1. query_operators & pipeline_stages ─────────────────────────────────────

def test_query_operators_preserves_cli_flags_and_cloud_regions():
    import query_operators as qo

    c1, o1 = qo.parse_query_operators("python -m pytest")
    assert c1 == "python -m pytest" and o1["exclude_terms"] == []

    c2, o2 = qo.parse_query_operators("curl -s https://example.com")
    assert c2 == "curl -s https://example.com" and o2["exclude_terms"] == []

    c3, o3 = qo.parse_query_operators("git commit --amend")
    assert c3 == "git commit --amend" and o3["exclude_terms"] == []

    c4, o4 = qo.parse_query_operators("AWS S3 region:us-east-1 error")
    assert c4 == "AWS S3 region:us-east-1 error" and o4["country"] is None

    # 合法操作符契约不变
    c5, o5 = qo.parse_query_operators("GPT-4o -gpt-3 -广告 country:de")
    assert c5 == "GPT-4o"
    assert o5["exclude_terms"] == ["gpt-3", "广告"]
    assert o5["country"] == "DE"


def test_deepseek_multisite_or_grouped_and_tavily_free_you_pushdown():
    import query_operators as qo

    ds = qo.compile_provider_params(
        "deepseek_search", "asyncio",
        operators={"sites": ["docs.python.org", "github.com"]},
    )
    assert "(site:docs.python.org OR site:github.com)" in ds["query"]

    tf = qo.compile_provider_params(
        "tavily_free", "release",
        operators={"sites": ["github.com"]}, since="2026-01-01",
    )
    assert tf["include_domains"] == ["github.com"]
    assert tf["start_date"] == "2026-01-01"

    yp = qo.compile_provider_params(
        "you", "llm", since="2026-01-01", until="2026-06-30",
    )
    assert yp["freshness"] == "2026-01-01to2026-06-30"


def test_ascii_exclude_uses_word_boundary_not_substring():
    from pipeline_stages import apply_request_filters

    rows = [
        {"title": "Download Python", "snippet": "thread safe", "url": "https://python.org/download"},
        {"title": "Sponsored ad network", "snippet": "buy now", "url": "https://ads.example.com"},
    ]
    kept, counts = apply_request_filters(rows, exclude_terms=["ad"])
    assert [r["title"] for r in kept] == ["Download Python"]
    assert counts["excluded_count"] == 1


# ── 2. retry_policy ──────────────────────────────────────────────────────────

def test_retry_policy_no_bare_auth_substring_false_positive():
    import engine_states
    from retry_policy import classify_error_status

    assert classify_error_status("author field missing in response") == engine_states.OUTCOME_ERROR
    assert classify_error_status("arXiv 2401.12345 not found") == engine_states.OUTCOME_ERROR
    assert classify_error_status("HTTP 401 Unauthorized") == engine_states.OUTCOME_AUTH_FAILED
    assert classify_error_status("HTTP 403 Forbidden") == engine_states.OUTCOME_AUTH_FAILED
    assert classify_error_status("HTTP 525 SSL handshake failed") == engine_states.OUTCOME_TIMEOUT
    assert classify_error_status("HTTP 408 Request Timeout") == engine_states.OUTCOME_TIMEOUT


# ── 3. time_utils ────────────────────────────────────────────────────────────

def test_time_utils_ms_epoch_compact_ymd_and_coarse_until_bounds():
    import time_utils as tu

    # 13 位毫秒 epoch 不得落到公元 55834 年
    ts_ms = tu.published_ts({"published_at": "1700000000000"})
    assert ts_ms is not None and abs(ts_ms - 1700000000.0) < 1.0

    # 8 位紧凑日期按日历日解析
    ts_ymd = tu.published_ts({"published_at": "20261226"})
    assert ts_ymd == datetime(2026, 12, 26).timestamp()

    # until=YYYY / YYYY-MM 锚定到年末 / 闰年月末
    _, u_iso_y, _, u_ts_y = tu.normalize_time_window(None, "2024")
    assert u_iso_y == "2024-12-31"
    assert u_ts_y == datetime(2024, 12, 31, 23, 59, 59, 999999).timestamp()

    _, u_iso_m, _, u_ts_m = tu.normalize_time_window(None, "2024-02")
    assert u_iso_m == "2024-02-29"
    assert u_ts_m == datetime(2024, 2, 29, 23, 59, 59, 999999).timestamp()


# ── 4. search_rank leak & budget_signature & source_selection ────────────────

def test_search_rank_fast_mode_strips_internal_caches():
    import search_rank as sr

    sample = [{
        "title": "Python asyncio",
        "url": "https://docs.python.org/3/library/asyncio.html",
        "snippet": "asyncio docs",
        "source": "keenable",
        "published_at": "2026-12-01",
    }]
    ranked = sr.local_five_dim_rerank("python asyncio", sample, domain="english_tech")
    sr._attach_selection_signals(ranked, mode="auto", depth="fast")
    assert "_auth_cache" not in ranked[0]
    assert "_fresh_cache" not in ranked[0]


def test_budget_signature_tracks_all_budget_env_vars(monkeypatch):
    import budget

    sig0 = budget.budget_signature()
    monkeypatch.setenv("ARGO_BUDGET_DEEPSEEK_IMAGE", "12")
    sig1 = budget.budget_signature()
    monkeypatch.setenv("ARGO_BUDGET_TAVILY", "3.5")
    sig2 = budget.budget_signature()
    assert sig0 != sig1 and sig1 != sig2


def test_source_selection_keenable_keyed_beats_keyless():
    import source_selection as ss

    assert "keenable" in ss.GENERAL_PRIORS
    assert ss.GENERAL_PRIORS["keenable"] > ss.GENERAL_PRIORS["keenable_free"]


# ── 5. SSRF / url_safety / MCP / PDF security boundaries ─────────────────────

def test_url_safety_ipv6_public_allowed_and_shorthand_ipv4_blocked():
    import url_safety as us

    assert us.host_is_private_name("2606:4700:4700::1111") is False
    assert us.host_is_private_name("::1") is True
    assert us._normalize_numeric_host("127.1") == "127.0.0.1"
    assert us._normalize_numeric_host("127.0.1") == "127.0.0.1"


def test_mcp_screenshot_and_pdf_enforce_ssrf_boundary():
    import mcp_handlers

    r1 = mcp_handlers.execute_tool("argo_screenshot", {"url": "file:///etc/passwd"})
    assert r1.get("isError") is True
    r2 = mcp_handlers.execute_tool("argo_screenshot", {"url": "http://127.0.0.1:8080/"})
    assert r2.get("isError") is True
    r3 = mcp_handlers.execute_tool("argo_fetch", {"url": "http://127.0.0.1/secret.pdf", "mode": "pdf"})
    assert r3.get("isError") is True


# ── 6. conn_pool half-closed probe & gzip + engines_base BudgetExhausted ─────

def test_conn_pool_sock_alive_rejects_peer_closed_socket():
    import conn_pool

    s1, s2 = socket.socketpair()
    try:
        class _Dummy:
            sock = s1

        assert conn_pool._sock_alive(_Dummy()) is True
        s2.close()
        # 对端关闭后可读（FIN），探活必须判死，防止复用死连接导致 POST 失败
        assert conn_pool._sock_alive(_Dummy()) is False
    finally:
        s1.close()
        s2.close()


def test_conn_pool_decompresses_gzip_response(monkeypatch):
    import conn_pool

    raw_payload = b'{"ok":true,"results":[]}'
    gz_payload = gzip.compress(raw_payload)

    class _FakeResp:
        status = 200
        reason = "OK"
        will_close = True
        headers = {"Content-Encoding": "gzip", "Connection": "close"}

        def read(self, _amt=None):
            return gz_payload

    class _FakeConn:
        sock = None

        def request(self, *_a, **_kw):
            pass

        def getresponse(self):
            return _FakeResp()

        def close(self):
            pass

    monkeypatch.setattr(conn_pool, "borrow_via_net_proxy", lambda p, t, px: (_FakeConn(), ("https", "api.example.com", 443, ""), False))
    req = urllib.request.Request("https://api.example.com/v1/search", headers={"Accept-Encoding": "gzip"})
    resp = conn_pool.pooled_open(req, timeout=5.0, engine="brave")
    assert resp is not None
    assert resp.read() == raw_payload


def test_engines_base_http_open_records_local_budget_not_network(monkeypatch):
    import engine_budget
    import engine_states
    import engines_base
    import net_proxy

    def _boom(*_a, **_kw):
        raise engine_budget.BudgetExhausted("budget exceeded")

    monkeypatch.setattr(net_proxy, "open_url", _boom)
    monkeypatch.setattr("conn_pool.pooled_open", lambda *_a, **_kw: None)
    with pytest.raises(engine_budget.BudgetExhausted):
        with engines_base.http_open(urllib.request.Request("https://example.com/"), timeout=1.0, engine="test_eng"):
            pass
    note = engines_base.pop_failure_note("test_eng")
    assert note is not None and note["category"] == engine_states.FAILURE_LOCAL_BUDGET


# ── 7. badcase_ledger expired breaker filtering ──────────────────────────────

def test_badcase_ledger_skips_expired_open_breakers(tmp_path):
    import badcase_ledger

    cb_path = tmp_path / "circuit_breaker.json"
    old_ts = time.time() - 86400 * 3
    cb_path.write_text(json.dumps({
        "engines": {
            "stale_open": {"state": "open", "failures": 3, "opens": 1, "opened_at": old_ts, "cooldown_until": old_ts + 300},
            "active_open": {"state": "open", "failures": 2, "opens": 1, "opened_at": time.time(), "cooldown_until": time.time() + 300},
            "hard_disabled": {"state": "disabled", "failures": 2, "opens": 0, "disabled_at": old_ts},
        }
    }), encoding="utf-8")
    rows = badcase_ledger._rows_from_breaker(cb_path)
    names = {r["engine"] for r in rows}
    assert "stale_open" not in names
    assert names == {"active_open", "hard_disabled"}


# ── 8. engine builders & specs upgrades ──────────────────────────────────────

def test_zhihu_global_until_end_of_day_and_bocha_date_freshness():
    import engines_builders_batch10 as b10
    import query_operators as qo

    start_ts = b10._zhihu_epoch("2026-06-01")
    end_ts = b10._zhihu_epoch("2026-06-01", end_of_day=True)
    assert start_ts is not None and end_ts is not None
    assert end_ts - start_ts == 86399

    assert qo.compile_provider_params("bocha", "历史", since="2025-01-01", until="2025-06-30")["freshness"] == "2025-01-01..2025-06-30"


def test_specs_semantic_scholar_and_tavily_and_bocha():
    import config

    specs = config.get_engines()
    ss = specs["semantic_scholar"]
    assert "abstract" in (ss.get("extra_params") or {}).get("fields", "")
    assert (ss.get("extra_params") or {}).get("limit") == "{n}"
    assert (specs["tavily"].get("body") or {}).get("include_answer") is False
    assert (specs["bocha"].get("body") or {}).get("freshness") == "noLimit"
    assert (specs["hackernews"].get("output_map") or {}).get("item_published_at") == "created_at"
    assert (specs["byted"].get("output_map") or {}).get("item_published_at") == "PublishTime"
    assert specs["zhihu_global"].get("site_filter") is True


# ── 9. local_seek thread isolation & daemon budget set cache bypass ──────────

def test_local_seek_thread_local_accounting_isolated(monkeypatch, tmp_path):
    import contextvars
    import concurrent.futures
    import local_seek as ls

    # 1) 真实并发 _run_local_seek（非作用域模式）：双线程互不串扰
    d1 = tmp_path / "proj_a"; d1.mkdir()
    d2 = tmp_path / "proj_b"; d2.mkdir()
    monkeypatch.setattr(ls, "_LOCAL_SEEK_CACHE", {})
    monkeypatch.setattr(ls, "_seek_disk_cache_get", lambda k: None)
    monkeypatch.setattr(ls, "_seek_disk_cache_put", lambda k, v: None)

    def _fake_payload(q, tgt, max_n, **kw):
        if "slow_a" in q:
            time.sleep(0.06)
            return {"results": [{"path": f"{tgt}/a.py", "line": 1, "snippet": "a"}], "mode": "fast"}
        time.sleep(0.01)
        return {"results": [{"path": f"{tgt}/b1.py", "line": 1, "snippet": "b1"}, {"path": f"{tgt}/b2.py", "line": 2, "snippet": "b2"}], "mode": "fast"}

    monkeypatch.setattr(ls, "seek_query_payload", _fake_payload)
    monkeypatch.setattr("seek_locator.resolve_seek_py", lambda: __file__)

    barrier = threading.Barrier(2)
    counts = {}

    def _worker(tag: str, q: str, tgt: str):
        barrier.wait()
        ls._run_local_seek(q, 5, search_dir=tgt, warn=False, echo=False)
        barrier.wait()
        counts[tag] = ls.local_seek_accounting()["local_seek_count"]

    t1 = threading.Thread(target=_worker, args=("a", "slow_a", str(d1)))
    t2 = threading.Thread(target=_worker, args=("b", "fast_b", str(d2)))
    t1.start(); t2.start(); t1.join(); t2.join()
    assert counts == {"a": 1, "b": 2}

    # 2) 跨线程 local_seek_scope() + copy_context().run：工作线程的告警与记账必须透传回调用线程
    monkeypatch.setattr(ls, "_local_seek_dir", lambda: None)
    monkeypatch.setattr(ls, "_candidate_targeted_roots", lambda: [])
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        with ls.local_seek_scope():
            ctx = contextvars.copy_context()
            fut = pool.submit(ctx.run, ls._run_local_seek, "broad_root_probe", 5, None, True, False)
            assert fut.result(timeout=2) == []
            warns = ls.drain_search_warnings()
            acct = ls.local_seek_accounting()
    assert any("include-local" in w for w in warns)
    assert acct == {"local_seek_skipped": True}


def test_daemon_resp_cache_skips_budget_write_subcommands():
    import daemon

    assert daemon._resp_cache_key("budget", ["set", "exa", "5"], {}) is None
    assert daemon._resp_cache_key("budget", ["unset", "exa"], {}) is None
    assert daemon._resp_cache_key("budget", ["list"], {}) is not None


# ── 10. local-search & js-run sub-skill hardening ────────────────────────────

def test_local_search_time_window_filters_out_of_range_and_respects_no_cache(monkeypatch):
    ls_dir = str(ROOT / "sub-skills" / "local-search")
    if ls_dir not in sys.path:
        sys.path.insert(0, ls_dir)
    import search_v3

    rows = [
        {"title": "too old", "url": "https://b.example", "published_at": "2020-01-01"},
        {"title": "in range", "url": "https://c.example", "published_at": "2026-06-01"},
    ]
    kept = search_v3._apply_time_window(rows, since="2026-01-01", until=None)
    assert [r["title"] for r in kept] == ["in range"]

    # ARGO_NO_CACHE=y 时必须同时跳过 search_v3 组合缓存读取与写入
    monkeypatch.setenv("ARGO_NO_CACHE", "y")
    cache_reads = []
    cache_writes = []
    class _SpyCache:
        def get(self, *a, **kw):
            cache_reads.append(1)
            return {"results": [{"title": "stale"}]}
        def set(self, *a, **kw):
            cache_writes.append(1)
    monkeypatch.setattr(search_v3, "_get_search_cache", lambda: _SpyCache())
    monkeypatch.setattr(search_v3, "_search_one", lambda name, q, **kw: ([{"title": "fresh", "url": "https://f.example", "source": name}], ""))
    out = search_v3.search_engines("test", engines=["local_arxiv"], n=1, skip_cache=False)
    assert cache_reads == [] and cache_writes == [] and out["results"][0]["title"] == "fresh"


def test_jsrun_taint_and_advance_signature():
    jr_dir = str(ROOT / "sub-skills" / "js-run" / "scripts")
    if jr_dir not in sys.path:
        sys.path.insert(0, jr_dir)
    import inspect
    import jsrun

    assert jsrun._TAINT_RE.search("var leaked = 1;") is not None
    assert jsrun._TAINT_RE.search("window.secret = 'x';") is not None
    sig = inspect.signature(jsrun.JsRun.advance)
    assert "timeout_ms" in sig.parameters


# ── 11. code-gate regression guards (gzip / kaze / hot_state / time / region) ─

def test_conn_pool_gzip_strips_content_encoding_no_double_decompress(monkeypatch):
    import gzip
    import urllib.request
    from email.message import Message
    import conn_pool
    import engines_http

    plain = b'{"ok": true, "msg": "hello gzip"}'
    gz_bytes = gzip.compress(plain)

    class _FakeResp:
        status = 200
        reason = "OK"
        def __init__(self):
            self._buf = gz_bytes
            self.headers = Message()
            self.headers["Content-Encoding"] = "gzip"
            self.headers["Content-Length"] = str(len(gz_bytes))
        def read(self, amt=-1):
            if amt is None or amt < 0:
                out, self._buf = self._buf, b""
                return out
            out, self._buf = self._buf[:amt], self._buf[amt:]
            return out

    class _FakeConn:
        sock = None
        def request(self, *a, **kw): pass
        def getresponse(self): return _FakeResp()
        def close(self): pass

    monkeypatch.setattr(conn_pool, "borrow_via_net_proxy", lambda parsed, timeout, px: (_FakeConn(), ("https", "api.example.com", 443, None), False))
    monkeypatch.setattr(conn_pool, "give_back", lambda key, conn: None)

    req = urllib.request.Request("https://api.example.com/test", headers={"Accept-Encoding": "gzip"})
    resp = conn_pool.pooled_open(req, timeout=5)
    assert resp is not None and resp.status == 200
    assert resp.read() == plain
    assert resp.headers.get("Content-Encoding") is None
    assert resp.headers.get("Content-Length") is None

    # 通过 engines_http._fetch_bytes 走完整生产路径：绝不能触发二次 gzip.decompress(BadGzipFile)
    got = engines_http._fetch_bytes("https://api.example.com/test", timeout=5, opener=conn_pool.pooled_open)
    assert got == plain


def test_argo_search_dispatch_kaze_fallback_uses_available_dict(monkeypatch):
    import importlib.util
    import types

    disp_path = ROOT / "sub-skills" / "argo-search" / "scripts" / "dispatch.py"
    spec = importlib.util.spec_from_file_location("argo_search_dispatch_cg", disp_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    kaze_called = []
    fake_ba = types.ModuleType("browse_adapter")
    fake_ba.fetch = lambda url, **kw: {"ok": False, "error": "403"}
    fake_ba.search = lambda q, **kw: {"ok": False, "error": "not_ready"}

    fake_ka = types.ModuleType("kaze_adapter")
    fake_ka.available = lambda: {"available": True, "reason": "ok"}
    def _fake_fetch(url, **kw):
        kaze_called.append(("fetch", url))
        return {"ok": True, "url": url, "title": "Recovered", "content": "x" * 200}
    def _fake_search(q, **kw):
        kaze_called.append(("search", q))
        return {"ok": True, "results": [{"title": "KazeHit", "url": "https://k.example"}]}
    fake_ka.fetch = _fake_fetch
    fake_ka.search = _fake_search

    monkeypatch.setitem(sys.modules, "browse_adapter", fake_ba)
    monkeypatch.setitem(sys.modules, "kaze_adapter", fake_ka)
    out_fetch = mod._browser_fetch_with_fallback("https://example.com/doc", timeout=5)
    out_search = mod._browser_search_with_fallback("google", "test query", n=3, timeout=5)
    assert ("fetch", "https://example.com/doc") in kaze_called and out_fetch.get("ok") is True
    assert ("search", "test query") in kaze_called and out_search.get("ok") is True


def test_hot_state_detects_new_py_file_in_subdir(monkeypatch, tmp_path):
    import hot_state

    sub = tmp_path / "scripts" / "nested"
    sub.mkdir(parents=True)
    (sub / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(hot_state, "_SKILL_DIR", tmp_path)
    monkeypatch.setattr(hot_state, "_CODE_DIRS", (("scripts", ".py", True),))
    monkeypatch.setattr(hot_state, "_CODE_FILES", ())
    monkeypatch.setattr(hot_state, "_DIR_MTIME_CACHE", {"sig": None, "paths": None, "dirs": None})

    fp1 = hot_state._fast_code_fingerprint()
    (sub / "b.py").write_text("y = 2\n", encoding="utf-8")
    st = sub.stat()
    os.utime(sub, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    fp2 = hot_state._fast_code_fingerprint()
    assert fp1 != fp2


def test_time_utils_invalid_year_zero_and_mixed_region_country():
    import time_utils
    import query_operators as qo

    # 非法年/月不会再因 calendar.monthrange(0, 12) / month=99 抛出 ValueError
    _, _, s0, _ = time_utils.normalize_time_window(None, "0000")
    assert s0 is None
    _, _, s1, e1 = time_utils.normalize_time_window(None, "2024-99")
    assert s1 is None and e1 is None

    clean_q, ops = qo.parse_query_operators("AWS region:us-east-1 country:de")
    assert "region:us-east-1" in clean_q
    assert ops["country"] == "DE"
    assert "country:de" not in clean_q.lower()


def test_bypass_recall_result_guards_20270102(monkeypatch):
    """恢复链与早停补全必须与主管线共用结果质量闸：SERP 壳/内容农场与 video_only。"""
    import tail_completion
    import recovery
    from recovery_runner import run_pipeline_recovery

    farm = {"title": "某产品2026最新推荐10款，看完这篇你就懂了", "url": "https://spam.xyz/a",
            "snippet": "首先 其次 然后 接下来 最后 综上所述 业内人士表示 专家分析 消费者认为 建议收藏"}
    shell = {"title": "x", "url": "https://www.baidu.com/s?wd=x", "snippet": "x"}
    video = {"title": "text page", "url": "https://example.com/a", "snippet": "hello"}
    job = {"query": "x", "decision": {"video_only": True}, "exclude_terms": [],
           "since_ts": None, "until_ts": None}
    assert tail_completion._filter_goods([farm, shell, video], job) == []

    good = {"title": "kubernetes release notes", "url": "https://example.com/good",
            "snippet": "kubernetes release"}
    monkeypatch.setattr(recovery, "pick_alternative_engines", lambda *a, **k: ["bing"])

    class _Q:
        def add(self, *_a, **_k): pass

    merged, _info = run_pipeline_recovery(
        query="kubernetes release", merged=[], raw_results={"bocha": []},
        decision={"domain": "general", "engines_fallback": ["bing"]}, engines=["bocha"],
        available_engines_fn=lambda routable_only=True: ["bocha", "bing"], max_results=5,
        max_rec_level="L3", echo_triggered=False, primary_grace_s=0.0, timeout=2.0,
        depth="balanced", mode="auto", since_iso=None, until_iso=None, skip_cache=False,
        quota_batch=_Q(), engine_search_fn=lambda q, eng, **kw: [farm, good],
    )
    assert [r["url"] for r in merged] == ["https://example.com/good"], merged
