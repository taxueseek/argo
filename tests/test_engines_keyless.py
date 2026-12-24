#!/usr/bin/env python3
"""免 key 通道：Keenable 官方 REST JSON 搜索（/v1/search/public）。"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import engines_builders_keyless as mod  # noqa: E402


def _make_resp(payload: dict | bytes):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    class _Resp:
        def read(self):
            return raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return _Resp()


class TestKeenableFreeRestSearch:
    def test_parses_json_results_and_sends_title_header(self, monkeypatch):
        captured: dict = {}

        def fake_open(req, timeout=None, engine=""):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in (req.headers or {}).items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _make_resp({
                "query": "OpenAI agents",
                "mode": "pro",
                "results": [
                    {
                        "title": "OpenAI Agents Guide",
                        "url": "https://platform.openai.com/docs/guides/agents",
                        "snippet": "Build   agents\nwith tools and handoffs.",
                        "published_at": "2026-10-20T00:00:00Z",
                    },
                    {"title": "Missing URL", "snippet": "skip me"},
                    {"url": "https://example.com/no-title", "snippet": "skip me"},
                    {
                        "title": "Second result",
                        "url": "https://example.com/second",
                        "snippet": "a" * 600,
                    },
                ],
            })

        monkeypatch.setattr(mod, "http_open", fake_open)
        engine = mod._build_keenable_free_engine({"timeout": 5, "_name": "keenable_free"})
        rows = engine("OpenAI agents", n=3)
        assert captured["url"] == "https://api.keenable.ai/v1/search/public"
        assert captured["headers"]["x-keenable-title"] == "Argo"
        assert captured["body"] == {
            "query": "OpenAI agents",
            "max_results": 3,
            "snippet_max_length": 400,
        }
        assert len(rows) == 2
        assert rows[0]["title"] == "OpenAI Agents Guide"
        assert rows[0]["url"] == "https://platform.openai.com/docs/guides/agents"
        assert rows[0]["snippet"] == "Build agents with tools and handoffs."
        assert rows[0]["published_at"] == "2026-10-20T00:00:00Z"
        assert rows[0]["source"] == "keenable_free"
        assert len(rows[1]["snippet"]) == 400
        assert "published_at" not in rows[1]

    def test_site_and_date_operators_reach_rest_body(self, monkeypatch):
        captured: dict = {}

        def fake_open(req, timeout=None, engine=""):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _make_resp({"results": [{"title": "t", "url": "https://x.com/a", "snippet": "h"}]})

        monkeypatch.setattr(mod, "http_open", fake_open)
        engine = mod._build_keenable_free_engine({"timeout": 1, "_name": "keenable_free"})
        engine(
            "OpenAI agents",
            n=3,
            operators={
                "sites": ["x.com"],
                "exclude_sites": ["pinterest.com"],
                "exclude_terms": [],
                "langs": [],
                "country": None,
                "after": "2026-12-01",
                "before": None,
                "dropped": [],
            },
            depth="fast",
        )
        body = captured["body"]
        assert body["query"] == "OpenAI agents"
        assert body["site"] == "x.com"
        assert body["exclude_domains"] == ["pinterest.com"]
        assert body["published_after"] == "2026-12-01"
        assert body["max_results"] == 3

    def test_http_429_returns_error_outcome(self, monkeypatch):
        def fake_open(req, timeout=None, engine=""):
            raise urllib.error.HTTPError(
                "https://api.keenable.ai/v1/search/public",
                429,
                "Too Many Requests",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(json.dumps({
                    "error": {
                        "code": "public_domain_requires_api_key",
                        "message": "Use an API key for this site",
                    }
                }).encode("utf-8")),
            )

        monkeypatch.setattr(mod, "http_open", fake_open)
        engine = mod._build_keenable_free_engine({"timeout": 1, "_name": "keenable_free"})
        res = engine("query", n=3)
        assert isinstance(res, dict) and res.get("items") == []
        err = (res.get("errors") or [{}])[0].get("error", "")
        assert "429" in err
        assert "public_domain_requires_api_key" in err

    def test_malformed_json_returns_error_outcome(self, monkeypatch):
        monkeypatch.setattr(mod, "http_open", lambda req, timeout=None, engine="": _make_resp(b"{bad"))
        engine = mod._build_keenable_free_engine({"timeout": 1, "_name": "keenable_free"})
        res = engine("query", n=3)
        assert isinstance(res, dict) and res.get("items") == []
        err = (res.get("errors") or [{}])[0].get("error", "")
        assert "JSON" in err
