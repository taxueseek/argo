"""Tests for absorbed x-post-reader and Firecrawl capabilities + concurrency speedups."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engine_states
import fetch_firecrawl
import fxtwitter_api as fx
import tweet
import watch


def test_fxtwitter_vxtwitter_fallback():
    vx_payload = {
        "tweetID": "1234567890123456789",
        "tweetURL": "https://x.com/alice/status/1234567890123456789",
        "text": "hello from vx",
        "date": "2026-12-27",
        "likes": 12,
        "retweets": 3,
        "replies": 1,
        "user_name": "Alice",
        "user_screen_name": "alice",
        "mediaURLs": ["https://pbs.twimg.com/media/abc.jpg"],
    }
    with (
        mock.patch.object(fx, "_get_json", side_effect=fx.FxTwitterError("503 down", code=503)),
        mock.patch.object(fx, "http_get", return_value=(json.dumps(vx_payload).encode("utf-8"), 200)),
    ):
        res = fx.get_status("1234567890123456789")
    assert res["provider"] == "vxtwitter"
    assert res["status"]["text"] == "hello from vx"
    assert res["status"]["author"]["screen_name"] == "alice"
    assert res["status"]["media"]["all"][0]["type"] == "photo"


def test_fxtwitter_vxtwitter_not_used_on_404():
    with (
        mock.patch.object(fx, "_get_json", side_effect=fx.FxTwitterError("not found", code=404)),
        mock.patch.object(fx, "http_get") as http_mock,
    ):
        try:
            fx.get_status("1234567890123456789")
            raise AssertionError("expected FxTwitterError")
        except fx.FxTwitterError as exc:
            assert exc.code == 404
    http_mock.assert_not_called()


def test_fxtwitter_browse_endpoints():
    page = {"raw": {"code": 200}, "results": [{"id": "1", "user": {"screen_name": "bob"}}], "cursor": {}}
    with mock.patch.object(fx, "_paginate", return_value=page) as pag:
        assert fx.get_timeline(" @elonmusk ", limit=5)["kind"] == "timeline"
        assert "/2/profile/elonmusk/statuses?" in pag.call_args.args[0]
        assert fx.get_user_media("@elonmusk", limit=5)["kind"] == "media"
        assert fx.get_followers("@elonmusk", limit=5)["results"][0]["screen_name"] == "bob"
        assert fx.get_following("@elonmusk", limit=5)["results"][0]["screen_name"] == "bob"
        assert fx.search_users("OpenAI", limit=5)["results"][0]["screen_name"] == "bob"
    with mock.patch.object(fx, "_get_json", return_value={"trends": [{"name": "#AI"}, {"name": "#Py"}]}) as gj:
        tr = fx.get_trending(limit=1)
        assert tr["kind"] == "trending" and len(tr["results"]) == 1
        assert "/2/trends?count=1" in gj.call_args.args[0]


def test_tweet_fetch_batch_concurrent_preserves_order_and_isolates_errors():
    targets = [f"https://x.com/u/status/{10000000000 + i}" for i in range(6)]

    def fake_bundle(target, **_kw):
        tid = target.rsplit("/", 1)[-1]
        if tid.endswith("3"):
            raise fx.FxTwitterError("boom", code=500)
        time.sleep(0.08)
        return tid, {
            "root_status": {"id": tid, "text": f"post-{tid}", "author": {"screen_name": "u"}},
            "posts": [{"id": tid, "text": f"post-{tid}", "author": {"screen_name": "u"}}],
        }

    t0 = time.monotonic()
    with mock.patch.object(tweet, "build_bundle", side_effect=fake_bundle):
        out = tweet.fetch_batch(targets, max_workers=6)
    elapsed = time.monotonic() - t0
    assert len(out) == 6
    assert [r["target"] for r in out] == targets
    assert out[3]["ok"] is False and "boom" in out[3]["error"]
    assert all(out[i]["ok"] for i in (0, 1, 2, 4, 5))
    # 5 sleeping tasks at 0.08s each would be >=0.40s serially; concurrent finishes ~0.08-0.25s
    assert elapsed < 0.35, f"expected concurrent speedup, got {elapsed:.3f}s"


def test_fetch_firecrawl_success_and_403_cooldown(monkeypatch):
    fetch_firecrawl.reset_cooldown()
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test")

    fake_resp = {
        "status": 200,
        "text": json.dumps({"success": True, "data": {"markdown": "# Hello\n\nThis is clean markdown content from Firecrawl with enough length to pass Argo's 120-character markdown shell check cleanly and reliably.", "metadata": {"title": "Hello Page"}}}),
    }
    with mock.patch("http_client.HttpClient.post", return_value=fake_resp) as post_mock:
        res = fetch_firecrawl.fetch("https://example.com", max_chars=5000, timeout=5.0)
    assert res is not None
    assert res["fetch_method"] == engine_states.FETCH_FIRECRAWL_SCRAPE
    assert res["title"] == "Hello Page"
    assert res["firecrawl_keyed"] is True
    assert post_mock.call_args.kwargs["extra_headers"]["Authorization"] == "Bearer fc-test"

    # 403 triggers cooldown so next enabled() is False and fetch() skips network
    with mock.patch("http_client.HttpClient.post", return_value={"status": 403, "text": "forbidden"}) as post_403:
        assert fetch_firecrawl.fetch("https://example.com") is None
        assert fetch_firecrawl.enabled() is False
        assert fetch_firecrawl.fetch("https://example.com") is None
        assert post_403.call_count == 1
    fetch_firecrawl.reset_cooldown()


def test_fetch_firecrawl_enabled_defaults_to_keyed_only(monkeypatch):
    fetch_firecrawl.reset_cooldown()
    monkeypatch.delenv("ARGO_FETCH_FIRECRAWL", raising=False)
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    monkeypatch.delenv("ARGO_FIRECRAWL_API_KEY", raising=False)
    assert fetch_firecrawl.enabled() is False

    monkeypatch.setenv("ARGO_FETCH_FIRECRAWL", "1")
    assert fetch_firecrawl.enabled() is True

    monkeypatch.delenv("ARGO_FETCH_FIRECRAWL", raising=False)
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test")
    assert fetch_firecrawl.enabled() is True

    monkeypatch.setenv("ARGO_FETCH_FIRECRAWL", "0")
    assert fetch_firecrawl.enabled() is False


def test_watch_cmd_check_concurrent_and_goal_filter(tmp_path, monkeypatch):
    store = tmp_path / "watch.json"
    monkeypatch.setattr(watch, "_store_path", lambda: store)
    urls = [f"https://example.com/p{i}" for i in range(6)]
    data = {
        "_v": 1,
        "urls": {
            u: {
                "note": "",
                "added_at": "2026-12-27T00:00:00+0000",
                "snapshots": [{"fetched_at": "2026-12-27T00:00:00+0000", "hash": "old", "length": 10, "content": "old baseline\n\nparagraph"}],
            }
            for u in urls
        },
    }
    store.write_text(json.dumps(data), encoding="utf-8")

    def fake_snap(url, skip_cache=True):
        time.sleep(0.08)
        content = "old baseline\n\npricing changed to 99" if url.endswith("p2") else "old baseline\n\nroutine footer update"
        return {
            "fetched_at": "2026-12-27T01:00:00+0000",
            "hash": watch._content_hash(content),
            "length": len(content),
            "title": "t",
            "method": "http",
            "head": content[:40],
            "content": content,
            "success": True,
            "error": "",
        }

    t0 = time.monotonic()
    with mock.patch.object(watch, "_snapshot", side_effect=fake_snap):
        reports = watch.cmd_check(None, goal="pricing", max_workers=6)
    elapsed = time.monotonic() - t0
    assert [r["url"] for r in reports] == sorted(urls)
    assert elapsed < 0.35, f"expected concurrent watch check, got {elapsed:.3f}s"
    by_url = {r["url"]: r for r in reports}
    assert by_url["https://example.com/p2"]["goal_match"] is True
    assert by_url["https://example.com/p0"]["goal_match"] is False
