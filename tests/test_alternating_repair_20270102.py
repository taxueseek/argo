#!/usr/bin/env python3
"""test_alternating_repair_20270102.py — 多模型交替修复收口回归锁（2027-01-02）。

逐条锁定 MECE + 费米估算筛出的高价值逻辑冲突、补丁叠加与隐性遗漏项。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_watch_revalidate_disabled_uses_skip_cache_and_noise_categories(monkeypatch, tmp_path):
    import watch

    captured: dict = {}

    def fake_fetch(url, **kw):
        captured.update(kw)
        return {"url": url, "content": "hello", "title": "t", "success": True, "fetch_method": "http"}

    monkeypatch.setenv("ARGO_WATCH_REVALIDATE", "0")
    monkeypatch.setattr("fetch_v3.fetch_v3", fake_fetch)
    snap = watch._snapshot("https://example.com/a")
    assert snap["success"] is True
    assert captured["revalidate"] is False
    assert captured["skip_cache"] is True

    # 多类噪声同时变化时，noise_categories 不得返回空列表
    d = watch.diff_text("2026-01-01 100 views", "2026-01-02 101 views")
    assert d["change_type"] == "noise"
    assert len(d["noise_categories"]) >= 2

    # cmd_add 对已有 URL 抓取失败时不得覆盖并清掉上一帧正常正文
    watch_file = tmp_path / "watch.json"
    monkeypatch.setattr(watch, "_store_path", lambda: watch_file)
    ok_snap = {"fetched_at": "t1", "hash": "h1", "length": 5, "title": "ok",
               "method": "http", "head": "hello", "content": "hello", "success": True, "error": ""}
    bad_snap = {"fetched_at": "t2", "hash": "", "length": 0, "title": "",
                "method": "", "head": "", "content": "", "success": False, "error": "timeout"}
    monkeypatch.setattr(watch, "_safe_snapshot", lambda _u: ok_snap)
    watch.cmd_add("https://example.com/a", "note")
    monkeypatch.setattr(watch, "_safe_snapshot", lambda _u: bad_snap)
    watch.cmd_add("https://example.com/a", "note")
    saved = watch._load()["urls"]["https://example.com/a"]["snapshots"]
    assert len(saved) == 1
    assert saved[0]["content"] == "hello"


def test_fetch_early_attaches_token_estimate_and_revalidate_updates_validators(monkeypatch):
    import fetch_revalidate
    import fetch_v3

    fixture = {
        "url": "https://www.bilibili.com/video/BV1x",
        "title": "t", "content": "标题：t\n\n简介：d", "html": "<p>raw</p>",
        "length": 12, "success": True, "error": None,
        "fetch_method": "bilibili_api", "content_ok": True,
        "page_type": "video", "source_type": "video",
        "_internal": "drop-me",
    }
    with mock.patch("url_safety.check_url", return_value=(True, "")), \
         mock.patch("video_fetch.fetch_video", return_value=fixture):
        res = fetch_v3.fetch_v3("https://www.bilibili.com/video/BV1x", max_chars=8000, timeout=3, skip_cache=True)
    assert "token_estimate" in res and res["token_estimate"] > 0
    assert "_internal" not in res
    assert "html" not in res

    # revalidate_cache: 1) 短缓存满足截断条件时直接跳过网络请求; 2) 304 响应带新 ETag 时更新校验头
    calls = {"get": 0, "saved": None}

    class FakeCache:
        def __init__(self, entry):
            self.entry = entry

        def get_fetch_stale(self, _u):
            return self.entry

        def set_fetch(self, _u, entry, ttl=0):
            calls["saved"] = entry

    class FakeHttp:
        def __init__(self, **_kw):
            pass

        def get(self, _u, **_kw):
            calls["get"] += 1
            return {"status": 304, "headers": {"ETag": '"v2"'}}

    short_entry = {"success": True, "content": "x" * 500, "_max_chars": 500, "_validators": {"etag": '"v1"'}}
    monkeypatch.setattr("cache.get_shared_cache", lambda: FakeCache(short_entry))
    monkeypatch.setattr("robots_guard.robots_blocked", lambda *_a, **_k: False)
    monkeypatch.setattr("http_client.HttpClient", FakeHttp)
    assert fetch_revalidate.revalidate_cache("https://example.com/p", min_max_chars=2000) is False
    assert calls["get"] == 0

    full_entry = {"success": True, "content": "x" * 200, "_max_chars": 2000, "_validators": {"etag": '"v1"'}}
    monkeypatch.setattr("cache.get_shared_cache", lambda: FakeCache(full_entry))
    assert fetch_revalidate.revalidate_cache("https://example.com/p", min_max_chars=2000) is True
    assert calls["get"] == 1
    assert calls["saved"]["_validators"]["etag"] == '"v2"'


def test_query_operators_or_chain_exclude_and_scope_merge():
    from query_operators import attach_scope_to_query, parse_query_operators

    # 冒号后带空白未解析时不得静默吞掉 OR
    clean1, ops1 = parse_query_operators("lang: zh OR lang: en llm")
    assert "OR" in clean1 and ops1.get("langs") == []

    # 多词国名与 = 语法的 OR 链正常折叠且不留孤立 OR
    clean2, ops2 = parse_query_operators("country:united states OR country:uk ai")
    assert clean2 == "ai" and ops2["country"] == "GB"
    clean3, ops3 = parse_query_operators("country=us OR country=uk ai")
    assert clean3 == "ai" and ops3["country"] == "GB"

    # -term 剥标点且大小写不敏感去重
    _, ops4 = parse_query_operators("python -spam, -ads. -SPAM")
    assert ops4["exclude_terms"] == ["spam", "ads"]

    # attach_scope_to_query 冲突时覆盖站点但保留子查询自带排除词
    merged = attach_scope_to_query("AI policy site:gov.cn -spam", "site:example.com -ads")
    assert "site:example.com" in merged
    assert "site:gov.cn" not in merged
    assert "-spam" in merged and "-ads" in merged


def test_recovery_failed_engine_not_recorded_as_executed(monkeypatch):
    import recovery_runner

    class DummyQuota:
        def add(self, *_a, **_k):
            pass

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    def fake_run_recovery(query, tried, executor, **_kw):
        executor(query, ["brave"])
        class R:
            def to_dict(self):
                return {"triggered": True, "recovered": False, "steps_tried": []}
        return [], R()

    monkeypatch.setattr("recovery.run_recovery", fake_run_recovery)
    rec_engines: set[str] = set()
    recovery_runner.run_pipeline_recovery(
        query="test", merged=[], raw_results={}, decision={},
        engines=["anysearch"], available_engines_fn=lambda: ["anysearch", "brave"],
        max_results=5, max_rec_level="L3", echo_triggered=False,
        primary_grace_s=0.0, timeout=2.0, depth="balanced", mode="auto",
        since_iso=None, until_iso=None, skip_cache=True,
        quota_batch=DummyQuota(), engine_search_fn=boom,
        recovery_engines_set=rec_engines,
    )
    assert "brave" not in rec_engines


def test_job_bridge_lowercase_city_no_cache_query_echo_and_monid_effect(monkeypatch):
    import job_bridge
    import job_guard
    from effect_policy import EffectDenied

    ok, _ = job_bridge.detect_job_intent("python jobs new york")
    assert ok is True
    ok2, _ = job_bridge.detect_job_intent("software engineer jobs hong kong")
    assert ok2 is True

    # ARGO_NO_CACHE=1 绕过缓存；命中缓存时覆盖 query；裁剪时写入截断提示
    class FakeCache:
        def __init__(self):
            self.store = {}
            self.gets = 0

        def get(self, q, eng, *_a, **_k):
            self.gets += 1
            return self.store.get((q, eng))

        def set(self, q, eng, _n, val, **_k):
            self.store[(q, eng)] = val

    fake_raw = {
        "results": [{"title": f"Python {i}", "url": f"https://example.com/{i}"} for i in range(5)],
        "total": 5, "backends": ["boss"], "backend_stats": {"boss": {"raw_count": 5, "status": "ok"}},
        "errors": [], "skipped": [],
    }
    monkeypatch.setattr("job.search", lambda *_a, **_k: fake_raw)
    c = FakeCache()
    r1 = job_bridge.search("北京 Python 招聘", limit=2, cache=c)
    assert r1["truncated"] is True
    assert any("截断" in x for x in r1["limitations"])
    r2 = job_bridge.search("Python 岗位 北京", limit=2, cache=c)
    assert r2.get("cached") is True and r2["query"] == "Python 岗位 北京"

    monkeypatch.setenv("ARGO_NO_CACHE", "1")
    r3 = job_bridge.search("Python 岗位 北京", limit=2, cache=c)
    assert not r3.get("cached")

    # monid 受 ARGO_EFFECT_DENY=paid 拦截
    monkeypatch.setenv("ARGO_EFFECT_DENY", "paid")
    guard = job_guard.JobGuard()
    with pytest.raises(EffectDenied):
        guard.run("monid", lambda *_a, **_k: [], "python", 5)


def test_wide_research_off_topic_union_and_pointer_only_exit(monkeypatch):
    import wide_research as wr

    # BM25 低于阈值时即使命中锚点也应判离题
    flags = wr._off_topic_flags(
        "OpenAI 2026",
        [{"title": "Privacy Policy", "url": "https://openai.com/privacy", "claim": "c", "excerpt": "e"}],
        [0.01],
        0.35,
    )
    assert flags == [True]

    # _union_track_rows 按 finding_urls 对齐，且回写 error=None / status="completed"
    base = {"track_id": "t1", "status": "failed", "error": "err", "sources": [], "findings": [], "finding_urls": [], "summary": "s"}
    extra = {
        "track_id": "t1", "status": "completed", "error": None,
        "sources": [{"url": "https://a.com/1"}, {"url": "https://a.com/2"}],
        "findings": ["real finding for 2"],
        "finding_urls": ["https://a.com/2"],
    }
    merged = wr._union_track_rows(base, extra)
    assert not merged["error"]
    assert merged["status"] == "completed"
    assert merged["findings"] == ["real finding for 2"]
    assert merged["finding_urls"] == ["https://a.com/2"]

    # --cite-bind --pointer-only 遇到 hard_failure 必须返回非零退出码
    monkeypatch.setattr(wr, "run_wide_research", lambda *_a, **_k: {"cite_bind_hard_failure": True})
    ns = argparse.Namespace(
        question="q", tracks=None, preset="", run_dir="", max_tracks=3, max_results=3,
        timeout=5.0, depth="fast", mode="auto", max_workers=2, straggler_grace=1.0,
        no_followup=True, cite_bind=True, write_report=True, write_html=False, pointer_only=True,
    )
    assert wr.cmd_run(ns) == 1


def test_cite_bind_unparsed_denominator_and_range_right_endpoint():
    import cite_bind as cb

    assert cb._contains_number("2024-2025", "2024") is False
    assert cb._contains_number("2024-2025", "2025") is False

    sources = [{"key": "S1", "url": "https://example.com/1", "claim": "营收 100 亿", "excerpt": "营收 100 亿"}]
    res = cb.check_report("营收 100 亿 [S1]。增长 20% [1]。利润 5 亿 [2]。", sources)
    assert res["cited_markers"] == 3
    assert res["effective_citations"] == 1
    assert res["citation_precision"] == round(1 / 3, 4)


def test_author_cli_pdf_norm_and_arxiv_scan_cap():
    import author_cli

    assert author_cli._norm_arxiv("https://arxiv.org/pdf/2301.12345v2.pdf") == "2301.12345"

    calls = {"n": 0}

    def fake_fetch(_url):
        calls["n"] += 1
        # 每页都返回满页但作者名不匹配的条目，验证不会无限翻页
        entries = "".join(
            f"<entry><id>http://arxiv.org/abs/2501.{i:05d}</id><title>T{i}</title>"
            f"<author><name>Other Person</name></author><published>2025-01-01T00:00:00Z</published></entry>"
            for i in range(author_cli.PAGE)
        )
        return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()

    out = author_cli.fetch_arxiv_author("Alice Smith", x=fake_fetch, max_n=10)
    assert out == []
    assert calls["n"] <= 10


def test_clifford_excludes_reconcile_from_polarity_and_keeps_distinct_periods():
    import clifford_interaction as ci

    tracks = [
        {"track_id": "t1", "status": "completed", "summary": "OpenAI 2024 营收 100 亿美元，持续看好增长", "findings": ["OpenAI 2024 营收 100 亿美元"], "sources": []},
        {"track_id": "t2", "status": "completed", "summary": "OpenAI 2024 营收 200 亿美元，持续看好增长", "findings": ["OpenAI 2024 营收 200 亿美元"], "sources": []},
        {"track_id": "wedge-reconcile-1", "status": "completed", "clifford_mode": "wedge_reconcile",
         "summary": "核验：反对 OpenAI 虚高估值，存在严重风险和失败隐患", "findings": ["反对 OpenAI 风险"], "sources": []},
    ]
    res = ci.analyze_tracks_clifford(tracks)
    pol = [t for t in res["wedge_tensions"] if t["kind"] == "polarity_conflict"]
    assert not any("wedge-reconcile" in (t.get("track_a", ""), t.get("track_b", "")) for t in pol)
