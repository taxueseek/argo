"""Grok Responses 解析：只用离线响应，不调用付费搜索。"""

import pytest

from grok_results import parse_results

POST = "1975607901571199086"
X_URL = f"https://x.com/i/status/{POST}"
WEB = {"type": "web_search_call", "status": "completed"}


def _response(*output, citations=None, **counts):
    return {
        "status": "completed",
        "created_at": 1_800_000_000,
        "output": list(output),
        "usage": {"server_side_tool_usage_details": counts},
        "citations": citations or [],
    }


def _message(text, *annotations):
    block = {"type": "output_text", "text": text, "annotations": list(annotations)}
    return {"type": "message", "content": [block]}


def test_inline_beats_encountered_urls_and_binds_only_its_line():
    a, b = "https://a.example/doc", "https://b.example/"
    text = f"甲 [[1]]({a})\n乙 [[2]]({b})"
    note = {"type": "url_citation", "url": a, "title": "文档", "start_index": 2}
    msg = _message(text, note, {"url": a + "#part"}, {"url": b})
    data = _response(WEB, msg, citations=["https://unrelated.example/"])
    first, second = parse_results(data, "grok_web", 5)
    assert first["title"] == "文档" and first["source"] == "grok_web"
    assert first["url"] == a and second["url"] == b
    assert "非原文" in first["snippet"] and "甲" in first["snippet"]
    assert "乙" not in first["snippet"] and "乙" in second["snippet"]
    assert parse_results(data, "grok_web", 1) == [first]


def test_positioned_x_citation_keeps_summary_when_duplicate_has_handle():
    named = f"https://x.com/Example/status/{POST}"
    note = {"url": X_URL, "start_index": 5, "end_index": 8}
    msg = _message("其他\n正文[1]", note, {"url": named})
    (row,) = parse_results(_response(msg, x_search_calls=1), "grok_x", 1)
    assert row["author"] == "Example" and row["url"] == named
    assert "正文" in row["snippet"] and "其他" not in row["snippet"]


def test_unpositioned_sources_are_not_attributed_answer_text():
    url = "https://example.org/report"
    for annotations in [(), ({"url": url},)]:
        msg = _message("无根据的推断 https://made-up.example/", *annotations)
        data = _response(msg, citations=[url, url], web_search_calls=1)
        (row,) = parse_results(data, "grok_web", 5)
        assert row["url"] == url and "线索" in row["snippet"]
        assert "推断" not in row["snippet"]


@pytest.mark.parametrize("counter", ["x_search_calls", "x_users_fetched", "x_posts_fetched"])
def test_x_id_only_has_no_author_and_uses_snowflake_utc(counter):
    msg = _message(f"@not_author 2000-01-01 [[1]]({X_URL})", {"url": X_URL})
    (row,) = parse_results(_response(msg, **{counter: 1}), "grok_x", 2)
    assert row["url"] == X_URL and not row.get("author")
    assert row["published_at"] == "2025-10-07T17:03:23.411+00:00"


@pytest.mark.parametrize("name", ["x_keyword_search", "x_semantic_search", "x_user_search", "x_thread_fetch"])
def test_x_only_status_urls_dedup_by_id(name):
    tool = {"type": "custom_tool_call", "name": name}
    urls = [
        "https://x.com/i/user/123",
        "https://x.com.evil.example/a/status/1",
        "https://evil.example@x.com/a/status/1",
        "https://x.com/a/status/1oops",
        f"https://twitter.com/X_AI/status/{POST}?s=20",
        X_URL,
        "https://x.com/i/status/42",
        "https://x.com/i/status/8000000000000000000",
    ]
    data = _response(tool, citations=urls)
    row, old, future = parse_results(data, "grok_x", 10)
    assert row["author"] == "X_AI" and row["tweet_id"] == POST
    assert not old.get("published_at") and not future.get("published_at")


@pytest.mark.parametrize(
    "patch",
    [
        {"status": "incomplete"},
        {"error": {"message": "private"}},
        {"output": None},
        {"output": [{**WEB, "status": "failed"}]},
        {"status": "failed"},
    ],
)
def test_failed_or_malformed_response_does_not_expose_errors(patch):
    data = _response(WEB, citations=[X_URL], web_search_calls=1)
    with pytest.raises(ValueError) as exc:
        parse_results({**data, **patch}, "grok_web", 1)
    assert "private" not in str(exc.value)


def test_no_matching_tool_is_distinct_from_no_hits():
    for data in [_response(WEB, citations=[X_URL]), _response(x_search_calls=True), _response(x_search_calls=0)]:
        with pytest.raises(ValueError):
            parse_results(data, "grok_x", 1)
    bad = [None, "javascript:alert(1)", "https://[", "http://localhost/private"]
    assert parse_results(_response(WEB, citations=bad), "grok_web", 1) == []
    assert parse_results(_response(x_search_calls=1), "grok_x", 5) == []
