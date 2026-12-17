#!/usr/bin/env python3
"""test_plan2_arch_refactor.py — 方案二架构重构回退门禁（热路径、并发 Daemon、单真源与 selectolax）。"""
from __future__ import annotations

import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def test_lang_prefer_survives_minhash_dedupe():
    """语言软排在 minhash_dedupe 后执行，同分/微差下不被 dedupe 重排冲掉。"""
    import pipeline_stages as ps
    import search_pipeline as sp
    import search_rank as sr

    pair = [
        {"title": "English doc about optimization", "url": "https://en.example.com/1",
         "snippet": "English content 42%", "engine": "exa", "score": 0.85},
        {"title": "中文架构优化文档", "url": "https://zh.example.com/1",
         "snippet": "中文内容 42%", "engine": "tavily", "score": 0.85},
    ]
    decision = {"domain": None, "features": {"primary_lang": "zh"}}
    filtered, _, _ = ps.run_filter_chain(
        [dict(x) for x in pair],
        decision=decision, pool_limit=None, exclude_terms=[],
        time_aware=False, since_ts=None, until_ts=None, since_iso=None, until_iso=None,
        domain=None, engines=["exa", "tavily"], lang_script=sr._LANG_SCRIPT,
        lang_prefer_rerank_fn=sp._lang_prefer_rerank,
        apply_time_window_fn=lambda xs, *a, **kw: (xs, 0),
        log_fn=lambda *a, **kw: None,
    )
    deduped, *_ = ps.run_serp_and_dedupe(
        filtered, pool_limit=20, minhash_dedupe_fn=sr.minhash_dedupe, log_fn=lambda *a, **kw: None
    )
    ranked = sp._lang_prefer_rerank(deduped, "zh")
    assert ranked[0]["url"] == "https://zh.example.com/1"


def test_auth_cache_reused_across_rerank_and_selection_signals(monkeypatch):
    """local_five_dim_rerank 算出的权威度缓存到 _auth_cache，_attach_selection_signals 复用不再重复算。"""
    import evidence
    import search_rank as sr

    calls: list[tuple[str, str]] = []
    orig = evidence.score_authority

    def spy_auth(url, source="", query=""):
        calls.append((url, query))
        return orig(url, source, query)

    monkeypatch.setattr(evidence, "score_authority", spy_auth)
    items = [
        {"title": "Python asyncio docs", "url": "https://docs.python.org/3/library/asyncio.html",
         "snippet": "Official asyncio documentation with examples", "source": "exa", "score": 0.9},
    ]
    ranked = sr.local_five_dim_rerank("python asyncio", items, domain="tech", top_n=5)
    after_rerank = len(calls)
    assert after_rerank == 1
    sr._attach_selection_signals(ranked, mode="auto", depth="auto")
    assert len(calls) == after_rerank, "selection signals 应复用 _auth_cache 而非重算 score_authority"


def test_evidence_loop_semantic_three_way_concurrent():
    """evidence_loop.verify_results 并发执行三路语义评估，墙钟显著低于三路串行之和。"""
    import evidence_loop as el
    import semantic_evidence as se

    def slow_support(q, items, **kw):
        time.sleep(0.08)
        return {it["url"]: {"label": "supports", "confidence": 0.9} for it in items}

    def slow_types(items, **kw):
        time.sleep(0.08)
        return {it["url"]: {"is_primary": True, "type": "official"} for it in items}

    def slow_disc(q, items, **kw):
        time.sleep(0.08)
        return {it["url"]: {"is_substantive": True} for it in items}

    def fake_fetch(url, **kw):
        return {
            "success": True,
            "url": url,
            "content": "Official benchmark report: throughput increased by 2.5x in 2026 across 1000 queries with p95 latency reduced by 40%.",
            "title": "Benchmark Report",
            "fetch_method": "http",
            "status": 200,
        }

    results = [
        {"url": "https://docs.python.org/3/whatsnew/3.13.html", "title": "Python 3.13",
         "snippet": "Official benchmark report", "score": 0.9, "engine": "exa"},
    ]
    with patch.object(se, "enabled", return_value=True), \
         patch.object(se, "assess_support", side_effect=slow_support), \
         patch.object(se, "assess_source_types", side_effect=slow_types), \
         patch.object(se, "assess_substantive_discussion", side_effect=slow_disc):
        t0 = time.perf_counter()
        meta = el.verify_results(results, query="python benchmark", top_k=1, fetch_fn=fake_fetch, cache=None)
        elapsed_ms = (time.perf_counter() - t0) * 1000
    assert meta.get("semantic", {}).get("primary_sources") == 1
    assert elapsed_ms < 190.0, f"三路 80ms 评估应并发(<190ms)，实际 {elapsed_ms:.1f}ms"


def test_daemon_concurrent_dispatch_and_builtin_modules():
    """daemon._dispatch_request 对 DAEMON_CONCURRENT 模块无锁并发执行，且 clarify/evidence 已接入。"""
    import clarify
    import daemon
    import evidence

    assert getattr(clarify, "DAEMON_CONCURRENT", False) is True
    assert getattr(evidence, "DAEMON_CONCURRENT", False) is True

    def slow_main(ctx):
        time.sleep(0.08)
        ctx.stdout.write('{"ok": true}\n')
        return 0

    fake_mod = types.ModuleType("_test_concurrent_mod")
    fake_mod.DAEMON_CONCURRENT = True
    fake_mod.main = slow_main

    with patch.dict(daemon.RUNNABLE, {"__conc__": "_test_concurrent_mod"}, clear=False), \
         patch.dict(sys.modules, {"_test_concurrent_mod": fake_mod}):
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=4) as ex:
            outs = list(ex.map(
                lambda i: daemon._dispatch_request({"script": "__conc__", "args": [f"q{i}"], "env": {}}),
                range(4),
            ))
        elapsed_ms = (time.perf_counter() - t0) * 1000
    assert all(o.get("ok") and o.get("exit_code") == 0 for o in outs)
    assert elapsed_ms < 220.0, f"4 路 80ms 并发请求应 <220ms，实际 {elapsed_ms:.1f}ms"

    # 验证真实 clarify 并发直通返回有效 JSON
    resp = daemon._dispatch_request({"script": "clarify", "args": ["Python asyncio 最佳实践", "--json"], "env": {}})
    assert resp["ok"] is True and resp["exit_code"] == 0 and "routing" in resp["stdout"]


def test_seek_graph_delegates_to_argo_rank():
    """local-seek/seek_graph.py 直接复用 argo_rank.local.graph 单真源。"""
    seek_dir = str(ROOT / "sub-skills" / "local-seek" / "scripts")
    if seek_dir not in sys.path:
        sys.path.insert(0, seek_dir)
    import seek_graph
    from argo_rank.local import graph as argo_graph

    assert seek_graph.rank_files_by_pagerank is argo_graph.rank_files_by_pagerank


def test_selectolax_links_helper_for_cn_serp():
    """_parse_html_links_selectolax 正确解析 360/神马 HTML 并过滤排除域。"""
    import engines_base as eb

    html = (
        '<html><body>'
        '<h3><a href="https://example.com/a">Title A</a></h3>'
        '<h3><a href="https://m.sm.cn/skip">Skip SM</a></h3>'
        '<a class="c-result-item" href="https://example.org/b">Title B</a>'
        '</body></html>'
    )
    so_rows = eb._parse_html_links_selectolax(html, "h3 a[href]", source="so", limit=5)
    assert [r["url"] for r in so_rows] == ["https://example.com/a", "https://m.sm.cn/skip"]
    sm_rows = eb._parse_html_links_selectolax(
        html, 'a[class*="result"][href]', source="shenma", limit=5, exclude_substrings=("sm.cn",), require_http=True
    )
    assert [r["url"] for r in sm_rows] == ["https://example.org/b"]


def test_route_label_extend_chain_scripts_exist():
    """清理死脚本不得误删路由标注语料的复现链（build_route_labels --reproduce）。"""
    import importlib.util

    eval_dir = ROOT / "tools" / "eval"
    if str(eval_dir) not in sys.path:
        sys.path.insert(0, str(eval_dir))
    import build_route_labels

    missing = [name for name in build_route_labels._EXTEND_CHAIN
               if importlib.util.find_spec(name) is None]
    assert missing == [], f"路由标注复现链缺脚本: {missing}"
