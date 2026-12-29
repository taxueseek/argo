#!/usr/bin/env python3
"""arXiv 查询编译回归测试：防止多词自然语言查询在 Atom API 退化为无前缀 OR 垃圾召回。"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engines_base  # noqa: E402
from config import load_config  # noqa: E402


class TestFormatArxivQuery:
    def test_title_with_trailing_arxiv_platform_token(self):
        # 回归：nightly 2026-12-19 / 2026-12-20（#90 / #93）零结果根因
        assert engines_base._format_arxiv_query("attention is all you need arxiv") == 'all:"attention is all you need"'

    def test_multiword_topic_uses_all_and_drops_stopwords(self):
        assert (
            engines_base._format_arxiv_query("BERT pre-training of deep bidirectional transformers")
            == "all:BERT AND all:pre-training AND all:deep AND all:bidirectional AND all:transformers"
        )
        assert (
            engines_base._format_arxiv_query("large language model quantization")
            == "all:large AND all:language AND all:model AND all:quantization"
        )

    def test_single_keyword(self):
        assert engines_base._format_arxiv_query("transformer") == "all:transformer"

    def test_explicit_arxiv_syntax_passthrough(self):
        assert engines_base._format_arxiv_query('ti:"attention is all you need"') == 'ti:"attention is all you need"'
        assert engines_base._format_arxiv_query("cat:cs.CL AND all:rag") == "cat:cs.CL AND all:rag"
        assert engines_base._format_arxiv_query("au:vaswani") == "au:vaswani"

    def test_empty_and_quoted_phrase(self):
        assert engines_base._format_arxiv_query("   ") == ""
        assert engines_base._format_arxiv_query('"neural scaling laws"') == '"neural scaling laws"'


class TestArxivSpecAndUrlBuilder:
    def test_arxiv_specs_use_https_and_relevance(self):
        cfg = load_config(include_local=False)
        for eng in ("arxiv", "local_arxiv"):
            spec = cfg["engines"][eng]
            assert spec["url"].startswith("https://export.arxiv.org/api/query"), eng
            assert spec.get("format_is_query_param") is False, eng
            extra = spec.get("extra_params") or {}
            assert extra.get("sortBy") == "relevance", eng
            assert extra.get("sortOrder") == "descending", eng
            assert extra.get("max_results") == "{n}", eng

    def test_http_builder_rewrites_arxiv_search_query(self):
        cfg = load_config(include_local=False)
        spec = dict(cfg["engines"]["arxiv"])
        spec["_name"] = "arxiv"
        engine = engines_base._build_http_engine(spec)
        captured: list[str] = []

        def fake_get(url: str, headers: dict, timeout: float, engine: str = "?"):
            captured.append(url)
            return "<feed xmlns='http://www.w3.org/2005/Atom'></feed>"

        with patch.object(engines_base, "_http_get_raw", side_effect=fake_get):
            engine("attention is all you need arxiv", n=5)

        assert len(captured) == 1
        url = captured[0]
        assert url.startswith("https://export.arxiv.org/api/query?")
        assert "format=xml" not in url
        assert "sortBy=relevance" in url
        assert "max_results=5" in url
        assert "search_query=all%3A%22attention%20is%20all%20you%20need%22" in url


class TestEmbeddedArxivIdExtraction:
    """混合查询内嵌 arXiv ID 时必须走 id_list= 直查，不能把 ID 塞进 all:"..." 导致零召回。"""

    def test_extracts_modern_and_legacy_ids_and_rejects_invalid_yymm(self):
        assert engines_base._extract_arxiv_ids("Attention Is All You Need arxiv 1706.03762") == ["1706.03762"]
        assert engines_base._extract_arxiv_ids("Language Models are Few-Shot Learners 2005.14165v4") == ["2005.14165v4"]
        assert engines_base._extract_arxiv_ids("compare 1706.03762 and 1810.04805 and 1706.03762") == [
            "1706.03762",
            "1810.04805",
        ]
        assert engines_base._extract_arxiv_ids("string theory hep-th/9901001 overview") == ["hep-th/9901001"]
        # 非法月份（24/34/00）与普通小数绝不能误判为 arXiv ID
        assert engines_base._extract_arxiv_ids("Python 3.13 release 2024.1000 price 1234.5678") == []
        assert engines_base._extract_arxiv_ids("version 2500.12345 build 0601.1234") == []

    def test_http_builder_uses_id_list_when_embedded_arxiv_id_present(self):
        cfg = load_config(include_local=False)
        spec = dict(cfg["engines"]["arxiv"])
        spec["_name"] = "arxiv"
        engine = engines_base._build_http_engine(spec)
        captured: list[str] = []

        def fake_get(url: str, headers: dict, timeout: float, engine: str = "?"):
            captured.append(url)
            return "<feed xmlns='http://www.w3.org/2005/Atom'></feed>"

        with patch.object(engines_base, "_http_get_raw", side_effect=fake_get):
            engine("Attention Is All You Need arxiv 1706.03762", n=5)

        assert len(captured) == 1
        url = captured[0]
        assert "id_list=1706.03762" in url
        assert "search_query=" not in url

    def test_http_builder_keeps_search_query_for_explicit_arxiv_syntax(self):
        cfg = load_config(include_local=False)
        spec = dict(cfg["engines"]["arxiv"])
        spec["_name"] = "arxiv"
        engine = engines_base._build_http_engine(spec)
        captured: list[str] = []

        def fake_get(url: str, headers: dict, timeout: float, engine: str = "?"):
            captured.append(url)
            return "<feed xmlns='http://www.w3.org/2005/Atom'></feed>"

        with patch.object(engines_base, "_http_get_raw", side_effect=fake_get):
            engine("cat:cs.CL AND 1706.03762", n=5)

        assert len(captured) == 1
        assert "search_query=" in captured[0]
        assert "id_list=" not in captured[0]
