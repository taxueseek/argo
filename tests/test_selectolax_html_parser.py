#!/usr/bin/env python3
"""test_selectolax_html_parser.py — selectolax (Lexbor) SERP 解析与 BS4 回退对拍测试。"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import engines_base  # noqa: E402

selectolax = pytest.importorskip("selectolax")


SAMPLE_SERP_HTML = """<!doctype html>
<html><head><title>Bing</title></head><body>
<ol id="b_results">
  <li class="b_algo">
    <h2><a href="https://docs.python.org/3/library/asyncio.html">Python <!-- ignore comment --><strong>asyncio</strong> Docs</a></h2>
    <div class="b_caption"><p>Official <!-- hidden --> documentation for asyncio event loop.</p></div>
  </li>
  <li class="b_algo">
    <h2><a href="/relative/path?x=1">Relative Result</a></h2>
    <div class="b_caption"><p class="b_lineclamp2">Second snippet text.</p></div>
  </li>
</ol>
</body></html>
"""

SAMPLE_WIKI_HTML = """<!doctype html>
<html>
<head>
  <title>BM25 - Wikipedia</title>
  <link rel="canonical" href="https://en.wikipedia.org/wiki/Okapi_BM25" />
</head>
<body>
  <h1 id="firstHeading">Okapi <!-- comment -->BM25</h1>
  <div class="mw-parser-output">
    <p></p>
    <p>In information retrieval, Okapi BM25 is a ranking function used by search engines to estimate the relevance of documents to a given search query. It is based on the probabilistic retrieval framework developed in the 1970s and 1980s by Stephen E. Robertson, Karen Sparck Jones, and others.</p>
    <p>BM25 is a bag-of-words retrieval function that ranks a set of documents based on the query terms appearing in each document, regardless of their proximity within the document.</p>
  </div>
</body>
</html>
"""


def _make_bing_engine():
    return engines_base._build_html_engine(
        {
            "_name": "local_bing",
            "url": "https://www.bing.com/search",
            "query_param": "q",
            "timeout": 5,
        }
    )


def test_selectolax_used_without_touching_bs4(monkeypatch):
    """屏蔽 bs4 时，selectolax 主路径仍能完整解析 SERP 与大页反爬检测（回退旧实现必挂）。"""
    monkeypatch.setitem(sys.modules, "bs4", None)
    engine = _make_bing_engine()
    with mock.patch.object(engines_base, "_http_get_raw", return_value=SAMPLE_SERP_HTML):
        results = engine("python asyncio", n=5)
    assert len(results) == 2
    assert results[0]["title"] == "Python asyncio Docs"
    assert results[0]["url"] == "https://docs.python.org/3/library/asyncio.html"
    assert results[0]["snippet"] == "Official  documentation for asyncio event loop."
    assert results[1]["url"] == "https://www.bing.com/relative/path?x=1"

    big_html = "<html><body>" + ("<a href='/x'>link</a>" * 25) + ("x" * 52000) + "</body></html>"
    assert engines_base._html_has_many_links(big_html, 20) is True
    assert engines_base._detect_anti_bot(big_html) is False


def test_selectolax_matches_bs4_parity_serp_and_comments(monkeypatch):
    """selectolax 路径与强制回退 bs4 路径在标准 SERP（含注释/相对链接）上产出完全一致。"""
    engine = _make_bing_engine()
    with mock.patch.object(engines_base, "_http_get_raw", return_value=SAMPLE_SERP_HTML):
        res_sx = engine("python asyncio", n=5)

    monkeypatch.setitem(sys.modules, "selectolax", None)
    monkeypatch.setitem(sys.modules, "selectolax.lexbor", None)
    with mock.patch.object(engines_base, "_http_get_raw", return_value=SAMPLE_SERP_HTML):
        res_bs4 = engine("python asyncio", n=5)

    assert res_sx == res_bs4
    assert len(res_sx) == 2


def test_selectolax_matches_bs4_parity_wiki_fallback(monkeypatch):
    """无 SERP 容器时的 Wiki 单页 fallback，selectolax 与 bs4 产出完全一致。"""
    engine = _make_bing_engine()
    with mock.patch.object(engines_base, "_http_get_raw", return_value=SAMPLE_WIKI_HTML):
        res_sx = engine("BM25", n=5)

    monkeypatch.setitem(sys.modules, "selectolax", None)
    monkeypatch.setitem(sys.modules, "selectolax.lexbor", None)
    with mock.patch.object(engines_base, "_http_get_raw", return_value=SAMPLE_WIKI_HTML):
        res_bs4 = engine("BM25", n=5)

    assert res_sx == res_bs4
    assert len(res_sx) == 1
    assert res_sx[0]["title"] == "Okapi BM25"
    assert res_sx[0]["url"] == "https://en.wikipedia.org/wiki/Okapi_BM25"
    assert "Okapi BM25 is a ranking function" in res_sx[0]["snippet"]


def test_parse_maps_all_html_selectors_valid_in_selectolax():
    """parse_maps.yaml 全部 HTML 引擎的 CSS 选择器均能被 LexborHTMLParser 正常解析。"""
    from selectolax.lexbor import LexborHTMLParser

    maps = engines_base._load_parse_maps()
    html_maps = maps.get("html") or {}
    assert html_maps, "parse_maps.yaml 缺少 html 段"
    tree = LexborHTMLParser("<html><body><div>placeholder</div></body></html>")
    for eng, cfg in html_maps.items():
        for field in ("container", "title", "url", "snippet"):
            sel = cfg.get(field)
            if sel:
                nodes = tree.css(sel)
                assert isinstance(nodes, list), f"{eng}.{field} ({sel}) 返回非 list"


def test_selectolax_dedups_multi_class_comma_selector(monkeypatch):
    """同一节点命中逗号分隔的多个选择器（如 Baidu 的 .result, .c-container）时只产出 1 条。"""
    baidu_html = (
        "<!doctype html><html><body>"
        + ("<!-- padding -->" * 40)
        + '<div class="result c-container"><h3><a href="https://example.com/a">Item A</a></h3>'
        '<div class="c-abstract">Snippet A</div></div>'
        '<div class="c-container"><h3><a href="https://example.com/b">Item B</a></h3>'
        '<div class="c-abstract">Snippet B</div></div>'
        "</body></html>"
    )
    engine = engines_base._build_html_engine(
        {"_name": "local_baidu", "url": "https://www.baidu.com/s", "query_param": "wd", "timeout": 5}
    )
    with mock.patch.object(engines_base, "_http_get_raw", return_value=baidu_html):
        res_sx = engine("test", n=5)

    monkeypatch.setitem(sys.modules, "selectolax", None)
    monkeypatch.setitem(sys.modules, "selectolax.lexbor", None)
    with mock.patch.object(engines_base, "_http_get_raw", return_value=baidu_html):
        res_bs4 = engine("test", n=5)

    assert res_sx == res_bs4
    assert [r["url"] for r in res_sx] == ["https://example.com/a", "https://example.com/b"]


def test_local_search_parsers_selectolax_matches_bs4(monkeypatch):
    """sub-skills/local-search/parsers.py 的 _parse_html 在 selectolax 与 bs4 路径产出完全一致。"""
    import importlib.util

    parsers_path = ROOT / "sub-skills" / "local-search" / "parsers.py"
    spec = importlib.util.spec_from_file_location("_argo_local_search_parsers", parsers_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    maps = engines_base._load_parse_maps()
    engine_spec = {"_base": "https://www.bing.com/search", "url": "https://www.bing.com/search"}

    res_sx = mod._parse_html("local_bing", SAMPLE_SERP_HTML, engine_spec, maps)
    monkeypatch.setitem(sys.modules, "selectolax", None)
    monkeypatch.setitem(sys.modules, "selectolax.lexbor", None)
    res_bs4 = mod._parse_html("local_bing", SAMPLE_SERP_HTML, engine_spec, maps)

    assert res_sx == res_bs4
    assert len(res_sx) == 2
    assert res_sx[0]["title"] == "PythonasyncioDocs"
