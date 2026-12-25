#!/usr/bin/env python3
"""test_plan_b_sources.py — 方案 B 数据源能力释放与跨层契约收口 TDD 回归测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_bocha_freshness_distinguishes_month_from_week_and_emits_published_at():
    """Bocha '本月/past month' 应映射 oneMonth（而非 oneWeek），且结果写 published_at 供时间窗过滤。"""
    import engines_builders_cn as ecn

    assert ecn._bocha_freshness("本月 AI 融资") == "oneMonth"
    assert ecn._bocha_freshness("past month llm news") == "oneMonth"
    assert ecn._bocha_freshness("本周 AI 新闻") == "oneWeek"

    item = ecn._bocha_web_item({
        "name": "标题",
        "url": "https://example.com/a",
        "snippet": "摘要",
        "datePublished": "2026-12-01T08:00:00Z",
    })
    assert item.get("published_at") == "2026-12-01T08:00:00Z"


def test_parse_smart_generic_extracts_tavily_and_brave_dates():
    """parse_smart_generic 必须识别 Tavily 的 published_date 与 Brave 的 page_age。"""
    import engines_parsers as ep

    tav = ep.parse_smart_generic(
        {"results": [{"title": "T", "url": "https://a.com", "content": "C", "published_date": "2026-12-10"}]},
        "tavily", 5,
    )
    assert tav and tav[0].get("published_at"), f"Tavily 丢 published_date: {tav}"

    brv = ep.parse_smart_generic(
        {"web": {"results": [{"title": "B", "url": "https://b.com", "description": "D", "page_age": "2026-12-11T12:00:00"}]}},
        "brave", 5,
    )
    assert brv and brv[0].get("published_at"), f"Brave 丢 page_age: {brv}"


def test_paid_exa_preserves_published_at_and_author(monkeypatch):
    """付费 Exa 通道应保留 publishedDate -> published_at 与 author -> metadata.author。"""
    import engines_builders_tech as et

    class FakeResp:
        def read(self):
            return json.dumps({
                "results": [{
                    "title": "Exa Paper",
                    "url": "https://exa.ai/paper",
                    "text": "Full abstract text",
                    "publishedDate": "2026-11-15T00:00:00Z",
                    "author": "Jane Doe",
                    "score": 0.91,
                }]
            }).encode("utf-8")
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setenv("EXA_API_KEY", "test-key")
    monkeypatch.setattr(et, "http_open", lambda req, timeout=15, engine="": FakeResp())
    fn = et._build_exa_engine({"_name": "exa", "timeout": 10})
    out = fn("transformer", n=3)
    assert len(out) == 1
    assert out[0].get("published_at") == "2026-11-15T00:00:00Z"
    assert (out[0].get("metadata") or {}).get("author") == "Jane Doe"


def test_arxiv_xml_parser_extracts_published_at_and_author():
    """arXiv Atom XML 解析应提取 published 与 author，不再丢失时间与作者元数据。"""
    import engines_base as eb

    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2612.00001v1</id>
        <published>2026-12-01T18:00:00Z</published>
        <title>Test Paper</title>
        <summary>Summary text.</summary>
        <author><name>Alice Smith</name></author>
        <author><name>Bob Chen</name></author>
      </entry>
    </feed>"""
    out = eb._parse_xml(xml, "arxiv", limit=5)
    assert len(out) == 1
    assert out[0].get("published_at") == "2026-12-01T18:00:00Z"
    assert "Alice Smith" in (out[0].get("metadata") or {}).get("author", "")


def test_openalex_reconstructs_abstract_inverted_index():
    """OpenAlex output_map 解析应将 abstract_inverted_index 重组为可读摘要。"""
    import engines_parsers as ep

    parser = ep.make_field_parser(
        "results",
        {"title": "title", "url": "doi", "published_at": "publication_date"},
        max_items=5,
        templates={"snippet": "{publication_year} · {primary_location.source.display_name}"},
    )
    data = {
        "results": [{
            "title": "Attention",
            "doi": "https://doi.org/10.1234/test",
            "publication_year": 2026,
            "publication_date": "2026-06-01",
            "primary_location": {"source": {"display_name": "NeurIPS"}},
            "abstract_inverted_index": {"Transformers": [0], "scale": [1], "efficiently.": [2]},
        }]
    }
    out = parser(data)
    assert len(out) == 1
    assert "Transformers scale efficiently." in out[0]["snippet"]
    assert out[0].get("published_at") == "2026-06-01"


def test_compile_provider_params_supports_get_engines_and_http_get_pushes_them(monkeypatch):
    """compile_provider_params 应支持 brave/openalex/crossref，且 GET 路径真正拼接下推参数。"""
    import engines_base as eb
    import query_operators as qo

    brv = qo.compile_provider_params("brave", "ai", operators={"country": "US", "langs": ["en"]}, since="2026-12-01", until="2026-12-20")
    assert brv.get("freshness") == "2026-12-01to2026-12-20"
    assert brv.get("country") == "US"
    brv_open = qo.compile_provider_params("brave", "ai", since="2026-12-01")
    assert brv_open.get("freshness", "").startswith("2026-12-01to")

    oa = qo.compile_provider_params("openalex", "llm", since="2026-01-01", until="2026-12-01")
    assert "from_publication_date:2026-01-01" in oa.get("filter", "")
    assert "to_publication_date:2026-12-01" in oa.get("filter", "")

    cr = qo.compile_provider_params("crossref", "llm", since="2026-01-01")
    assert "from-pub-date:2026-01-01" in cr.get("filter", "")

    captured = {}
    def fake_get(url, headers, timeout, engine="?"):
        captured["url"] = url
        return json.dumps({"results": []})

    monkeypatch.setattr(eb, "_http_get_raw", fake_get)
    fn = eb._build_http_engine({
        "_name": "openalex",
        "method": "GET",
        "url": "https://api.openalex.org/works",
        "query_param": "search",
        "format": "json",
        "extra_params": {"per_page": "{n}"},
    })
    fn("llm", n=3, since="2026-01-01", until="2026-12-01")
    assert "from_publication_date%3A2026-01-01" in captured["url"] or "from_publication_date:2026-01-01" in captured["url"]


def test_exa_parallel_site_filter_and_keenable_fallback_and_semantic_list():
    """exa/parallel 声明 site_filter，keenable 进入 general_fallback，_SEMANTIC_ENGINES 含新语义源。"""
    import config as cfg_mod
    import engines as eng_mod

    cfg = cfg_mod.load_config()
    engs = cfg_mod.get_engines()
    assert engs["exa"].get("site_filter") is True
    assert engs["parallel"].get("site_filter") is True
    fb = cfg.get("general_fallback", {}).get("engines") or []
    assert "keenable" in fb and fb.index("keenable") < fb.index("keenable_free")
    for name in ("keenable", "keenable_free", "contextdev", "yuanbao", "seltz"):
        assert name in eng_mod._SEMANTIC_ENGINES, f"_SEMANTIC_ENGINES 缺少 {name}"


def test_site_scoped_engine_skips_open_circuit_breaker(monkeypatch):
    """site_scoped_engine 必须跳过已熔断（open）的站点主源，避免命中必败源再坠 L3。"""
    import circuit_breaker as cb
    import route_domains as rd

    class FakeBreaker:
        def allow(self, name):
            if name == "keenable":
                return False, "circuit_open:60s"
            return True, "ok"

    monkeypatch.setattr(cb, "get_breaker", lambda: FakeBreaker())
    picked = rd.site_scoped_engine(
        "asyncio",
        sites=["docs.python.org"],
        enabled={"keenable", "keenable_free", "tavily"},
    )
    assert picked != "keenable", "site_scoped_engine 选出了处于熔断 open 状态的 keenable"


def test_zhihu_global_reads_operators_sites(monkeypatch):
    """zhihu_global 应从 kwargs['operators']['sites'] 组装 host 过滤（而非只解析已被剥离的 query）。"""
    import engines_builders_batch10 as b10

    captured = {}
    def fake_json(url, secret, source, timeout, engine):
        captured["url"] = url
        return {"Code": 0, "Data": {"Items": []}}, None

    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "sec")
    monkeypatch.setattr(b10, "_zhihu_http_json", fake_json)
    fn = b10._build_zhihu_global_engine({"_name": "zhihu_global", "timeout": 5})
    fn("asyncio", n=3, operators={"sites": ["docs.python.org"]})
    assert "docs.python.org" in captured.get("url", ""), f"未下推 operators.sites: {captured}"


def test_include_domains_merged_into_decision_operators(monkeypatch):
    """super_search 传入 include_domains/exclude_domains 时必须并入 decision_operators 透传给 execute_search。"""
    import search

    captured = {}
    def fake_execute_search(query, decision, **kw):
        captured["operators"] = decision.get("operators")
        return {"query": query, "results": [], "count": 0, "engines_used": [], "errors": []}

    monkeypatch.setattr(search, "execute_search", fake_execute_search)
    search.super_search(
        "asyncio",
        include_domains=["https://docs.python.org/3/"],
        exclude_domains=["https://spam.example/ads"],
        skip_cache=True,
    )
    ops = captured.get("operators") or {}
    assert "docs.python.org/3" in (ops.get("sites") or []), f"include_domains 未规整并入 operators.sites: {ops}"
    assert "spam.example/ads" in (ops.get("exclude_sites") or []), f"exclude_domains 未规整并入 operators.exclude_sites: {ops}"
