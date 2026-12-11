#!/usr/bin/env python3
"""test_x_nitter.py — X Nitter 免登录搜索的离线单元测试：解析、拆词、短语、分类。

全部离线（使用伪造的 HTML），不访问网络。联网是否可用由 engine_validate 准入和
scripts/x_nitter_search.py 的手工测试覆盖；本文件只检查不依赖网络的纯逻辑：
- _parse_nitter_search：handle 语法门、统计计数解析、文本清洗
- _decompose_terms：算子丢弃、整句 2-gram、停用词
- _short_phrases：整句取尾部话题段、单词不回退整句
- _classify_page：bot-wall / empty / transport 分类
- _cursor_of：cursor 格式门
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import x_nitter_search as X  # noqa: E402


def test_parse_basic_post_and_stats():
    html = (
        '<div class="timeline-item"><div data-username="alice_dev">'
        '<a class="tweet-link" href="/alice_dev/status/123456#m">x</a>'
        '<div class="tweet-date"><a title="Dec 11, 2026 · 1:00 AM UTC">d</a></div>'
        '<div class="tweet-content media">Hello <b>world</b> &amp; friends</div>'
        '<span class="icon-heart" title=""></span>1.2K</div>'
        '<span class="icon-retweet" title=""></span>34</div></div>'
    )
    posts = X._parse_nitter_search(html)
    assert len(posts) == 1
    p = posts[0]
    assert p["handle"] == "alice_dev"
    assert p["id"] == "123456"
    assert p["url"] == "https://x.com/alice_dev/status/123456"
    assert "Hello world & friends" in p["text"]
    assert p["stats"]["likes"] == 1200
    assert p["stats"]["reposts"] == 34


def test_parse_rejects_bad_handle():
    html = (
        '<div class="timeline-item"><div data-username="bad-handle!">'
        '<a class="tweet-link" href="/bad/status/999#m">x</a></div></div>'
    )
    assert X._parse_nitter_search(html) == []


def test_decompose_drops_operators():
    terms = X._decompose_terms("OpenAI lang:en from:alice")
    assert "lang:en" not in terms and "from:alice" not in terms
    assert "OpenAI" in terms


def test_decompose_sentence_bigrams_stopwords():
    terms = X._decompose_terms("推特上怎么看人工智能")
    # 停用 bigram 不入打分词表，话题词保留
    assert "推特" not in terms
    assert "智能" in terms or "人工" in terms


def test_short_phrases_sentence_tail_topic():
    assert X._short_phrases("推特上怎么看人工智能") == ["人工智能"]
    # 单词查询不把整句当回退短语（主直查已负责）
    assert X._short_phrases("人工智能") == []
    assert X._short_phrases("AI agent 编程") == ["编程"]


def test_classify_page():
    assert X._classify_page(0, "") == "transport"
    assert X._classify_page(403, "") == "http-403"
    assert X._classify_page(200, "Just a moment...") == "bot-wall"
    assert X._classify_page(200, "No Items Found") == "empty"
    assert X._classify_page(200, "<html>timeline</html>") == "ok"


def test_cursor_format_gate():
    good = '<div class="show-more"><a href="/search?cursor=ABC-123_x.y&amp;f=tweets">more</a></div>'
    assert X._cursor_of(good) == "ABC-123_x.y"
    bad = '<div class="show-more"><a href="/search?cursor=../../etc&amp;f=tweets">more</a></div>'
    assert X._cursor_of(bad) is None


def test_parse_count_units():
    assert X._parse_count("512") == 512
    assert X._parse_count("1.5K") == 1500
    assert X._parse_count("2M") == 2_000_000
    assert X._parse_count("") == 0
    assert X._parse_count("abc") == 0


def test_rows_shape():
    posts = [{
        "handle": "bob", "id": "111", "date": "Dec 11, 2026",
        "text": "hello world", "url": "https://x.com/bob/status/111",
        "stats": {"likes": 3, "reposts": 1, "replies": 0, "views": 99},
    }]
    rows = X._to_rows(posts, "nitter.example", "latest")
    r = rows[0]
    assert r["source"] == "x_nitter"
    assert r["url"].endswith("/status/111")
    assert r["social_meta"]["author"] == "bob"
    assert r["social_meta"]["instance"] == "nitter.example"
    assert r["social_meta"]["search_mode"] == "latest"
