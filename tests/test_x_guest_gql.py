#!/usr/bin/env python3
"""test_x_guest_gql.py — X 未认证 Guest GraphQL 降级通道离线契约测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fxtwitter_api as fx  # noqa: E402
import tweet as tw  # noqa: E402
import x_guest_gql as gql  # noqa: E402


def _tweet_node(pid: str, text: str, author: str = "alice", *, parent: str | None = None,
                note_text: str | None = None, quote: dict | None = None,
                article: dict | None = None, links: list[dict] | None = None) -> dict:
    node: dict = {
        "__typename": "Tweet",
        "rest_id": pid,
        "core": {"user_results": {"result": {"core": {"screen_name": author, "name": author.title()}}}},
        "details": {"full_text": text, "created_at_ms": 1700000000000},
        "counts": {"favorite_count": 42, "retweet_count": 7, "reply_count": 3},
        "url_entities": links or [],
    }
    if parent:
        node["reply_to_results"] = {"rest_id": parent}
    if note_text:
        node["note_tweet"] = {"note_tweet_results": {"result": {"text": note_text, "entity_set": {"urls": []}}}}
    if quote:
        node["quoted_tweet_results"] = {"rest_id": quote.get("rest_id"), "result": quote}
    if article:
        node["article"] = {"article_results": {"result": article}}
    return node


def test_guest_token_refreshes_on_403_and_parses_note_and_tco(monkeypatch):
    monkeypatch.setattr(gql, "_guest_token", "stale-tok")
    calls = []

    def fake_req(url, *, method="GET", headers=None, timeout=15.0, max_bytes=gql._MAX_BODY_BYTES):
        calls.append((method, url, (headers or {}).get("x-guest-token")))
        if "guest/activate.json" in url:
            return 200, json.dumps({"guest_token": "fresh-tok"}).encode()
        if (headers or {}).get("x-guest-token") == "stale-tok":
            return 403, b'{"errors":[{"code":239}]}'
        node = _tweet_node(
            "100",
            "short",
            note_text="Read https://t.co/abc123 &amp; https://t.co/abc1234",
            links=[
                {"url": "https://t.co/abc123", "expanded_url": "https://example.com/a"},
                {"url": "https://t.co/abc1234", "expanded_url": "https://example.com/b"},
            ],
        )
        return 200, json.dumps({"data": {"tweet_result_by_rest_id": {"rest_id": "100", "result": node}}}).encode()

    monkeypatch.setattr(gql, "_http_request", fake_req)
    res = gql.get_status("100")
    assert res["status"]["text"] == "Read https://example.com/a & https://example.com/b"
    assert res["status"]["is_note_tweet"] is True
    assert res["status"]["likes"] == 42
    assert any("guest/activate.json" in u for _, u, _ in calls)


def test_query_id_self_heals_from_js_chunk_on_404(monkeypatch):
    monkeypatch.setattr(gql, "_guest_token", "tok")
    monkeypatch.setattr(gql, "_last_refresh_at", 0.0)
    orig_qid = gql.QUERY_IDS["TweetResultByRestId"]
    monkeypatch.setitem(gql.QUERY_IDS, "TweetResultByRestId", "OLD_QID")

    def fake_req(url, *, method="GET", headers=None, timeout=15.0, max_bytes=gql._MAX_BODY_BYTES):
        if "/OLD_QID/TweetResultByRestId" in url:
            return 404, b""
        if url == "https://x.com/x/status/100":
            return 200, b'"routeChunkHrefs":["https://abs.twimg.com/chunk1.js"]'
        if url == "https://abs.twimg.com/chunk1.js":
            return 200, b'params:{id:`NEW_QID_999`,metadata:{},name:`TweetResultByRestId`,operationKind:`query`}'
        if "/NEW_QID_999/TweetResultByRestId" in url:
            node = _tweet_node("100", "recovered after rotation")
            return 200, json.dumps({"data": {"tweet_result_by_rest_id": {"rest_id": "100", "result": node}}}).encode()
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(gql, "_http_request", fake_req)
    try:
        res = gql.get_status("100")
        assert res["status"]["text"] == "recovered after rotation"
        assert gql.QUERY_IDS["TweetResultByRestId"] == "NEW_QID_999"
    finally:
        gql.QUERY_IDS["TweetResultByRestId"] = orig_qid


@pytest.mark.parametrize("reason,expected_kind", [
    ("Protected", "protected"),
    ("Suspended", "suspended"),
    ("NsfwLoggedOut", "sensitive"),
    ("ExclusiveTweet", "subscribers_only"),
])
def test_unavailable_reasons_classified_accurately(monkeypatch, reason, expected_kind):
    monkeypatch.setattr(gql, "_guest_token", "tok")
    payload = {"data": {"tweet_result_by_rest_id": {"rest_id": "100", "result": {"__typename": "TweetUnavailable", "unavailable_reason": reason}}}}
    monkeypatch.setattr(gql, "_http_request", lambda *a, **k: (200, json.dumps(payload).encode()))
    with pytest.raises(gql.XGuestGqlError) as exc:
        gql.get_status("100")
    assert exc.value.kind == expected_kind


def test_article_post_fetches_content_state_with_code_blocks(monkeypatch):
    monkeypatch.setattr(gql, "_guest_token", "tok")

    def fake_req(url, *, method="GET", headers=None, timeout=15.0, max_bytes=gql._MAX_BODY_BYTES):
        if "/TweetResultByRestId" in url:
            node = _tweet_node("500", "https://t.co/art1", article={"rest_id": "99", "title": "My X Article"})
            return 200, json.dumps({"data": {"tweet_result_by_rest_id": {"rest_id": "500", "result": node}}}).encode()
        if "/ArticleByTweetId" in url:
            art = {
                "title": "My X Article",
                "content_state": {
                    "blocks": [
                        {"type": "unstyled", "text": "Intro paragraph.", "entity_ranges": []},
                        {"type": "atomic", "text": "", "entity_ranges": [{"key": 0, "offset": 0, "length": 1}]},
                    ],
                    "entity_map": [
                        {"key": "0", "value": {"type": "MARKDOWN", "data": {"markdown": "```py\nx = 1\n```"}}},
                    ],
                },
            }
            node = _tweet_node("500", "", article=art)
            return 200, json.dumps({"data": {"tweet_result_by_rest_id": {"rest_id": "500", "result": node}}}).encode()
        raise AssertionError(url)

    monkeypatch.setattr(gql, "_http_request", fake_req)
    res = gql.get_status("500")
    assert res["status"]["text"].startswith("# My X Article")
    assert "```py\nx = 1\n```" in res["status"]["text"]


def test_tweet_module_falls_back_to_guest_gql_when_fxtwitter_fails(monkeypatch):
    monkeypatch.setattr(fx, "get_status", lambda sid, timeout=15: (_ for _ in ()).throw(fx.FxTwitterError("HTTP 503", code=503)))
    gql_status = {
        "id": "20", "url": "https://x.com/jack/status/20", "text": "fallback ok",
        "created_at": "2006-03-21T20:50:14.000Z", "likes": 10, "reposts": 2, "replies": 1, "views": None,
        "author": {"screen_name": "jack", "name": "Jack"}, "media": {"all": [], "photos": [], "videos": []},
        "is_note_tweet": False, "provider": "x_guest_gql",
    }
    monkeypatch.setattr(gql, "get_status", lambda sid, timeout=15: {
        "raw": {"provider": "x_guest_gql"}, "status": gql_status, "author": gql_status["author"],
        "thread": [], "diagnostics": {"chain_ok": True, "incomplete": [], "provider": "x_guest_gql"},
    })
    sid, bundle = tw.build_bundle("20", mode="status")
    out = tw.to_json(sid, "status", bundle)
    assert out["provider"] == "x_guest_gql"
    assert out["posts"][0]["text"] == "fallback ok"
    assert out["diagnostics"]["provider"] == "x_guest_gql"
