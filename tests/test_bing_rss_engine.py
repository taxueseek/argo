#!/usr/bin/env python3
"""test_bing_rss_engine.py — Bing RSS 网页搜索引擎回归测试。

锁定四条契约：
  1. RSS item 解析：title/link/description/pubDate；CDATA 与中文内容完整；
     description 里的 HTML 标签剥掉、XML 实体解码
  2. pubDate（RFC 822）→ ISO；解析不了的原样透传，不丢时间信息
  3. URL 构造：format=rss、count 上限 20
  4. 坏 XML / 网络失败 / 缺 title 或 link 的 item → 诚实处理（空列表/跳过）

打桩点打在读取处（ebt._http_get_raw），fixture 离线，无真实网络。
"""

import json
import os
import sys
from email.utils import parsedate_to_datetime

import pytest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import engines_builders_tech as ebt  # noqa: E402
import engines_base as eb  # noqa: E402
import yaml  # noqa: E402
from engines_base import _parse_http_payload, _parse_xml  # noqa: E402

# fixture 覆盖三类形态：CDATA+中文+HTML 片段、纯文本+实体、坏 pubDate
_FIXTURE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:bing="https://www.bing.com/search">
<channel>
<title>python 教程 - 搜索结果</title>
<item>
<title><![CDATA[Python 官方中文教程]]></title>
<link>https://docs.python.org/zh-cn/3/tutorial/</link>
<description><![CDATA[Python 是一门<b>易于学习</b>、功能强大的编程语言]]></description>
<pubDate>Wed, 24 Sep 2026 08:00:00 GMT</pubDate>
</item>
<item>
<title>PEP 8 风格指南要点</title>
<link>https://example.org/pep8-notes</link>
<description>缩进用四个空格 &amp; 命名用蛇形</description>
<pubDate>not-a-date</pubDate>
</item>
<item>
<title>没有链接的条目不该出现</title>
<description>残缺 item</description>
</item>
</channel>
</rss>"""


@pytest.fixture()
def engine(monkeypatch):
    monkeypatch.setattr(ebt, "_http_get_raw",
                        lambda u, h, t, engine=None: _FIXTURE_RSS)
    return ebt._build_bing_rss_engine({})


class TestRssParsing:
    def test_cdata_chinese_item_parsed(self, engine):
        rs = engine("python 教程", n=5)
        assert len(rs) == 2  # 残缺 item（无 link）被跳过
        r = rs[0]
        assert r["title"] == "Python 官方中文教程"
        assert r["url"] == "https://docs.python.org/zh-cn/3/tutorial/"
        assert r["source"] == "bing_rss"

    def test_html_tags_stripped_from_description(self, engine):
        s = engine("python 教程", n=5)[0]["snippet"]
        assert "<b>" not in s and "易于学习" in s

    def test_xml_entity_decoded(self, engine):
        s = engine("python 教程", n=5)[1]["snippet"]
        assert "&amp;" not in s and "&" in s

    def test_rfc822_pubdate_to_iso(self, engine):
        r = engine("python 教程", n=5)[0]
        expect = parsedate_to_datetime(
            "Wed, 24 Sep 2026 08:00:00 GMT"
        ).astimezone().isoformat(timespec="seconds")
        assert r["published_at"] == expect

    def test_unparseable_pubdate_passthrough(self, engine):
        r = engine("python 教程", n=5)[1]
        assert r["published_at"] == "not-a-date"

    def test_score_monotonic_decay(self, engine):
        rs = engine("python 教程", n=5)
        assert rs[0]["score"] > rs[1]["score"]


class TestUrlConstruction:
    def test_format_rss_in_url(self, monkeypatch):
        seen = {}

        def fake(url, headers, timeout, engine=None):
            seen["url"] = url
            return _FIXTURE_RSS

        monkeypatch.setattr(ebt, "_http_get_raw", fake)
        ebt._build_bing_rss_engine({})("python 教程", n=5)
        assert "format=rss" in seen["url"]
        assert "count=5" in seen["url"]

    def test_count_capped_at_20(self, monkeypatch):
        seen = {}

        def fake(url, headers, timeout, engine=None):
            seen["url"] = url
            return _FIXTURE_RSS

        monkeypatch.setattr(ebt, "_http_get_raw", fake)
        ebt._build_bing_rss_engine({})("python", n=50)
        assert "count=20" in seen["url"]

    def test_query_url_encoded(self, monkeypatch):
        seen = {}

        def fake(url, headers, timeout, engine=None):
            seen["url"] = url
            return _FIXTURE_RSS

        monkeypatch.setattr(ebt, "_http_get_raw", fake)
        ebt._build_bing_rss_engine({})("机器 学习", n=5)
        assert "q=%E6%9C%BA%E5%99%A8%20%E5%AD%A6%E4%B9%A0" in seen["url"]


class TestHonestEmpty:
    def test_empty_query(self):
        assert ebt._build_bing_rss_engine({})("   ", n=5) == []

    def test_bad_xml(self, monkeypatch):
        monkeypatch.setattr(ebt, "_http_get_raw",
                            lambda u, h, t, engine=None: "<html>503</html>")
        assert ebt._build_bing_rss_engine({})("python", n=5) == []

    def test_http_failure(self, monkeypatch):
        monkeypatch.setattr(ebt, "_http_get_raw",
                            lambda u, h, t, engine=None: None)
        assert ebt._build_bing_rss_engine({})("python", n=5) == []

    def test_rss_without_items(self, monkeypatch):
        monkeypatch.setattr(ebt, "_http_get_raw",
                            lambda u, h, t, engine=None:
                            '<rss version="2.0"><channel><title>x</title>'
                            "</channel></rss>")
        assert ebt._build_bing_rss_engine({})("python", n=5) == []


class TestGenericXmlRssAdapter:
    """通用 XML 引擎（local_bing_news 等）必须能解析 RSS <item>，不只是 Atom。"""

    def test_parse_xml_reads_rss_items_and_limit(self):
        out = _parse_xml(_FIXTURE_RSS, "local_bing_news", limit=1)
        assert len(out) == 1
        assert out[0]["title"] == "Python 官方中文教程"
        assert out[0]["url"] == "https://docs.python.org/zh-cn/3/tutorial/"
        assert out[0]["source"] == "local_bing_news"
        assert "<b>" not in out[0]["snippet"]
        assert out[0]["published_at"]

    def test_parse_http_payload_xml_uses_rss_items(self):
        out = _parse_http_payload(_FIXTURE_RSS, "xml", "local_bing_news", 5, {}, {})
        assert [r["title"] for r in out] == ["Python 官方中文教程", "PEP 8 风格指南要点"]

    def test_parse_xml_still_reads_atom_entries(self):
        atom = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><title>Atom 样本</title><id>https://example.org/a</id>'
            '<summary>摘要</summary></entry></feed>'
        )
        out = _parse_xml(atom, "atom_engine", limit=3)
        assert out == [{"title": "Atom 样本", "url": "https://example.org/a",
                        "snippet": "摘要", "source": "atom_engine"}]

    def test_parse_xml_malformed_returns_empty(self):
        assert _parse_xml("<html>503</html>", "local_bing_news") == []

    def test_local_bing_news_builder_sends_single_rss_format(self, monkeypatch):
        """format: xml 是响应格式，不得同时作为查询参数拼成 format=xml&format=rss。"""
        spec_path = os.path.join(SCRIPT_DIR, "..", "engines", "specs", "local_bing_news.yaml")
        with open(spec_path, encoding="utf-8") as fh:
            spec = yaml.safe_load(fh)
        spec["_name"] = "local_bing_news"
        seen = {}

        def fake(url, headers, timeout, engine=None):
            seen["url"] = url
            return _FIXTURE_RSS

        monkeypatch.setattr(eb, "_http_get_raw", fake)
        out = eb._build_http_engine(spec)("python", n=5)
        assert seen["url"].count("format=rss") == 1
        assert "format=xml" not in seen["url"]
        assert len(out) == 2
