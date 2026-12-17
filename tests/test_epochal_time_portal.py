#!/usr/bin/env python3
"""Epochal Time Portal：as_of 归一、跨层缓存键、请求头与显式报错（离线）。"""
from __future__ import annotations
import json
from contextlib import contextmanager
from pathlib import Path
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from time_utils import normalize_as_of  # noqa: E402


def test_normalize_as_of_variants():
    assert normalize_as_of(None) is None
    assert normalize_as_of("2026-03-01") == "2026-03-01T00:00:00Z"
    assert normalize_as_of("2026-03-01T08:00:00+08:00") == "2026-03-01T00:00:00Z"
    assert normalize_as_of("Sun, 01 Mar 2026 00:00:00 GMT") == "2026-03-01T00:00:00Z"


@pytest.mark.parametrize("bad", ["not-a-date", "2099-01-01T00:00:00Z", "1969-12-31T23:59:59Z"])
def test_normalize_as_of_rejects_invalid_or_out_of_range(bad):
    with pytest.raises(ValueError):
        normalize_as_of(bad)


def test_time_portal_engine_sends_accept_datetime_header(monkeypatch):
    import engines_base
    from sync_backends import load_engines

    monkeypatch.setenv("EPOCHAL_API_KEY", "test-key")
    spec = dict(load_engines()["epochal_time_portal"])
    spec["_name"] = "epochal_time_portal"
    captured: dict = {}

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return json.dumps({"results": [{
                "title": "Battery delayed", "url": "https://example.com/a",
                "snippet": "s", "published_at": "2026-02-01T00:00:00Z",
                "domain": "example.com",
            }]}).encode()

    @contextmanager
    def fake_open(req, timeout=10.0, engine=""):
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.headers.items()}
        captured["body"] = json.loads(req.data.decode("utf-8"))
        yield _Resp()

    monkeypatch.setattr(engines_base, "http_open", fake_open)
    handler = engines_base._build_http_engine(spec)
    rows = handler("OpenAI", 2, as_of="2026-03-01T00:00:00Z")
    assert captured["url"] == "https://api.epochal.com/v1/time-portal/search"
    assert captured["headers"]["accept-datetime"] == "2026-03-01T00:00:00Z"
    assert captured["body"]["query"] == "OpenAI"
    assert rows and rows[0]["url"] == "https://example.com/a"


def test_time_portal_engine_requires_as_of():
    import engines_base
    from search_outcome import is_search_outcome
    from sync_backends import load_engines

    spec = dict(load_engines()["epochal_time_portal"])
    spec["_name"] = "epochal_time_portal"
    handler = engines_base._build_http_engine(spec)
    out = handler("OpenAI", 2)
    assert is_search_outcome(out)
    assert any("缺少 as_of" in e.get("error", "") for e in out["errors"])


def test_cache_key_isolates_as_of():
    from cache import SearchCache
    from cache_key_vdom import cache_key_vdom

    assert cache_key_vdom({"as_of": "2026-03-01T00:00:00Z"}) == [("as_of", "2026-03-01T00:00:00Z")]
    k1 = SearchCache._key("q", "epochal_time_portal", 5, kind="engine", as_of="2026-03-01T00:00:00Z")
    k2 = SearchCache._key("q", "epochal_time_portal", 5, kind="engine", as_of="2026-02-01T00:00:00Z")
    k3 = SearchCache._key("q", "epochal_time_portal", 5, kind="engine")
    assert len({k1, k2, k3}) == 3


def test_prepare_cache_key_includes_as_of():
    from search_entry import prepare

    decision = {
        "domain": "general",
        "engine": "epochal_time_portal",
        "engines_combo": ["epochal_time_portal"],
        "engine_request": "epochal_time_portal",
    }
    prep = prepare(
        "OpenAI", decision, 5, 10, "fast", None, True,
        as_of="2026-03-01T00:00:00Z", hooks=None,
    )
    assert "|as_of=2026-03-01T00:00:00Z" in prep.req.cache_engine_key


def test_as_of_does_not_fallback_to_live_engines(monkeypatch):
    import search

    calls: list[tuple[str, str | None]] = []

    def fake_engine_search(query, eng, **kwargs):
        calls.append((eng, kwargs.get("as_of")))
        return [{"error": "boom"}]

    monkeypatch.setattr(search, "engine_search", fake_engine_search)
    monkeypatch.setattr(search, "_missing_env_for", lambda eng: [])
    monkeypatch.setattr(search, "available_engines", lambda *a, **k: ["uapi", "anysearch"])
    decision = {
        "domain": "general", "engine": "epochal_time_portal",
        "engines_combo": ["epochal_time_portal"],
        "engine_request": "epochal_time_portal", "parallel": False,
    }
    search.execute_search(
        "q", decision, 5, 5, "fast", None, True,
        mode="fast", as_of="2026-03-01T00:00:00Z",
    )
    assert calls and all(eng == "epochal_time_portal" for eng, _ in calls)
    assert all(as_of == "2026-03-01T00:00:00Z" for _, as_of in calls)


def test_agent_output_preserves_as_of():
    from search_output import _strip_for_agent
    out = _strip_for_agent({"query": "q", "as_of": "2026-03-01T00:00:00Z", "results": []})
    assert out["as_of"] == "2026-03-01T00:00:00Z"


def test_super_search_fails_loudly_for_as_of_mismatch():
    import search
    bad_engine = search.super_search("OpenAI", engine="epochal", as_of="2026-03-01T00:00:00Z")
    assert bad_engine["status"] == "error"
    assert "不支持 --as-of" in bad_engine["errors"][0]
    auto = search.super_search("OpenAI", engine="auto", as_of="2026-03-01T00:00:00Z")
    assert auto["status"] == "error"
    assert "显式指定" in auto["errors"][0]
    from engine_capabilities import validate_request
    from sync_backends import load_engines

    raw = load_engines()["epochal_time_portal"]
    err = validate_request("epochal_time_portal", None, specs={"epochal_time_portal": raw})
    assert err and "需要 --as-of" in err
