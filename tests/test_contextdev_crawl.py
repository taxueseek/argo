#!/usr/bin/env python3
"""Context.dev crawl/map 与 crawl auto/落盘测试（mock HTTP，无网络）。

覆盖：
  - 单一适配层 contextdev.py：Key 校验、crawl 请求体、map 请求参数、HTTP 错误
  - crawl.py：contextdev 页面映射、聚焦/截断、credits/partial/outcome、map 输出
  - auto：有 Key 走云端；缺 Key/关闭开关/上游失败/非公网主机透明回退本地 BFS
  - --out-dir：crawl 写 index.json + pages/*.md，map 写 index.json
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import contextdev  # noqa: E402
import crawl  # noqa: E402
import engine_env  # noqa: E402


class _Resp:
    def __init__(self, payload: Any):
        self._raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *args: Any) -> bool:
        return False


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    monkeypatch.delenv("ARGO_CONTEXT_DEV_API_KEY", raising=False)
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    monkeypatch.delenv("ARGO_CRAWL_CONTEXTDEV", raising=False)
    monkeypatch.setenv("ARGO_ENV_FILE", str(tmp_path / "no-env"))
    engine_env.reset_envfile_cache()
    yield
    engine_env.reset_envfile_cache()


def _fake_open(captured: list[dict[str, Any]], payload: Any = None, exc: Exception | None = None):
    def _open(req, timeout=10.0, engine=""):
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        captured.append({"url": req.full_url, "method": req.get_method(),
                         "headers": {k.lower(): v for k, v in req.header_items()},
                         "body": body, "timeout": timeout})
        if exc is not None:
            raise exc
        return _Resp(payload if payload is not None else {})
    return _open


# ─── contextdev.py 适配层 ─────────────────────────────────────────────────────

def test_wrapper_crawl_requires_key():
    captured: list[dict[str, Any]] = []
    with pytest.raises(contextdev.ContextDevError, match="CONTEXT_DEV_API_KEY"):
        contextdev.crawl("https://example.com", opener=_fake_open(captured, {}))
    assert captured == []


def test_wrapper_crawl_builds_request(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-test-crawl")
    captured: list[dict[str, Any]] = []
    payload = {"results": [], "metadata": {"numFailed": 0, "numSkipped": 0}}
    data = contextdev.crawl(
        "https://example.com", max_pages=5, max_depth=1, stop_after_ms=20000,
        include_subdomains=True, pdf=True, url_regex="/docs/", exclude_url_regex="/tag/",
        main_content_only=False, opener=_fake_open(captured, payload),
    )
    assert data == payload
    call = captured[0]
    assert call["url"] == "https://api.context.dev/v1/web/crawl"
    assert call["method"] == "POST"
    assert call["headers"]["authorization"] == "Bearer sk-test-crawl"
    body = call["body"]
    assert body["url"] == "https://example.com"
    assert body["maxPages"] == 5 and body["maxDepth"] == 1
    assert body["stopAfterMs"] == 20000 and body["waitForMs"] == 500
    assert body["timeoutOpts"] == {"milliseconds": 35000, "behavior": "return-partial"}
    assert body["followSubdomains"] is True
    assert body["pdf"] == {"shouldParse": True}
    assert body["urlRegex"] == "/docs/" and body["excludeUrlRegex"] == "/tag/"
    assert body["useMainContentOnly"] is False


def test_wrapper_crawl_validates_limits(monkeypatch):
    monkeypatch.setenv("ARGO_CONTEXT_DEV_API_KEY", "sk-test")
    opener = _fake_open([], {})
    with pytest.raises(contextdev.ContextDevError, match="1–500"):
        contextdev.crawl("https://example.com", max_pages=501, opener=opener)
    with pytest.raises(contextdev.ContextDevError, match="10000–110000"):
        contextdev.crawl("https://example.com", stop_after_ms=5000, opener=opener)
    with pytest.raises(contextdev.ContextDevError, match="http://"):
        contextdev.crawl("example.com", opener=opener)


def test_wrapper_map_builds_query(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-map")
    captured: list[dict[str, Any]] = []
    payload = {"success": True, "domain": "example.com", "urls": []}
    data = contextdev.map_urls(
        "example.com", max_links=25, include_subdomains=True, url_regex="/docs/",
        exclude_url_regex="/tag/", search="help center", opener=_fake_open(captured, payload),
    )
    assert data == payload
    call = captured[0]
    assert call["method"] == "GET"
    assert call["headers"]["authorization"] == "Bearer sk-map"
    parsed = urllib.parse.urlparse(call["url"])
    assert parsed.path == "/v1/web/urls"
    q = dict(urllib.parse.parse_qsl(parsed.query))
    assert q == {"domain": "example.com", "maxLinks": "25", "includeSubdomains": "true",
                 "urlRegex": "/docs/", "excludeUrlRegex": "/tag/", "search": "help center"}
    assert call["body"] is None


def test_wrapper_http_error_normalized(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-test")
    body = io.BytesIO(json.dumps({"error_code": "RATE_LIMITED", "message": "slow down"}).encode("utf-8"))
    err = urllib.error.HTTPError("https://api.context.dev/v1/web/crawl", 429, "Too Many Requests", {}, body)
    with pytest.raises(contextdev.ContextDevError) as exc:
        contextdev.crawl("https://example.com", opener=_fake_open([], exc=err))
    msg = str(exc.value)
    assert "contextdev HTTP 429" in msg and "RATE_LIMITED" in msg and "slow down" in msg


# ─── crawl.py：contextdev / map ───────────────────────────────────────────────

def _crawl_payload(partial: bool = False) -> dict:
    return {
        "results": [
            {"markdown": "# Intro\n\n" + "asyncio event loop " * 80 + "\n\n" + "cooking recipe " * 80,
             "metadata": {"url": "https://example.com/docs/intro", "title": "Intro", "crawlDepth": 0,
                          "statusCode": 200, "success": True}},
            {"markdown": "# Guide\n\n" + "guide body " * 10,
             "metadata": {"url": "https://example.com/docs/guide", "title": "Guide", "crawlDepth": 1,
                          "statusCode": 200, "success": True}},
            {"markdown": "", "metadata": {"url": "https://example.com/docs/bad", "title": "",
                                           "success": False, "statusCode": 500}},
        ],
        "metadata": {"numUrls": 3, "numSucceeded": 2, "numFailed": 1, "numSkipped": 2},
        "partial": partial,
        "request_id": "req-crawl-1",
        "key_metadata": {"credits_consumed": 2, "credits_remaining": 998},
    }


def test_crawl_contextdev_maps_pages_and_metadata(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-crawl")
    captured: list[dict[str, Any]] = []
    result = crawl.crawl_contextdev(
        "https://example.com/docs", max_pages=2, max_depth=1, stop_after_ms=30000,
        max_chars=500, query="asyncio", opener=_fake_open(captured, _crawl_payload()),
    )
    assert captured[0]["body"]["maxPages"] == 2
    assert result["outcome"] == "ok" and result["source"] == "contextdev"
    assert result["total"] == 2 and result["credits_consumed"] == 2 and result["credits_remaining"] == 998
    assert result["request_id"] == "req-crawl-1"
    assert result["skipped"]["fetch_failed"] == 1 and result["skipped"]["upstream_skipped"] == 2
    assert result["stopped_reason"] == "max_pages"
    first = result["pages"][0]
    assert first["url"] == "https://example.com/docs/intro" and first["title"] == "Intro"
    assert first["depth"] == 0 and first["status"] == 200 and first["source"] == "contextdev"
    assert "asyncio" in first["content"].lower() and "cooking" not in first["content"].lower()
    assert len(first["content"]) <= 500
    assert all(p["url"] != "https://example.com/docs/bad" for p in result["pages"])


def test_crawl_contextdev_partial_and_missing_key(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-crawl")
    result = crawl.crawl_contextdev("https://example.com", max_pages=5,
                                    opener=_fake_open([], _crawl_payload(partial=True)))
    assert result["outcome"] == "partial" and result["partial"] is True
    assert result["stopped_reason"] == "time_budget"

    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    err = crawl.crawl_contextdev("https://example.com")
    assert err["outcome"] == "error" and "CONTEXT_DEV_API_KEY" in err["error"]
    assert err["pages"] == [] and err["source"] == "contextdev"


def test_crawl_map_maps_urls(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-map")
    captured: list[dict[str, Any]] = []
    payload = {
        "success": True, "domain": "example.com", "partial": False,
        "urls": [
            {"url": "https://example.com/docs/a", "title": "A", "description": "desc a", "language": "en"},
            {"url": "https://example.com/docs/b"},
        ],
        "key_metadata": {"credits_consumed": 1, "credits_remaining": 10},
    }
    result = crawl.crawl_map("https://example.com/docs", max_pages=2, query="help", opener=_fake_open(captured, payload))
    parsed = urllib.parse.urlparse(captured[0]["url"])
    q = dict(urllib.parse.parse_qsl(parsed.query))
    assert q["domain"] == "example.com" and q["maxLinks"] == "2" and q["search"] == "help"
    assert result["domain"] == "example.com" and result["total"] == 2
    assert result["urls"][0] == {"url": "https://example.com/docs/a", "title": "A", "description": "desc a", "language": "en"}
    assert result["urls"][1]["url"] == "https://example.com/docs/b"
    assert result["credits_consumed"] == 1 and result["outcome"] == "ok" and result["stopped_reason"] == "max_pages"


# ─── crawl auto 与落盘 ────────────────────────────────────────────────────────

def _local_result() -> dict:
    return {"url": "https://example.com", "pages": [{"url": "https://example.com", "depth": 0, "title": "t",
                                                     "content": "local", "length": 5, "hash": "h", "status": 200,
                                                     "source": "local"}],
            "total": 1, "skipped": crawl._empty_skipped(), "elapsed_ms": 1, "stopped_reason": "exhausted",
            "outcome": "ok", "source": "local", "partial": False, "credits_consumed": None, "credits_remaining": None}


def test_crawl_auto_uses_contextdev_when_keyed(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-auto")
    monkeypatch.setattr(crawl, "crawl_contextdev", lambda *a, **k: {**_crawl_contextdev_ok(), "fallback_reason": ""})
    monkeypatch.setattr(crawl, "crawl_bfs", lambda *a, **k: (_ for _ in ()).throw(AssertionError("local should not run")))
    result = crawl.crawl_auto("https://example.com")
    assert result["source"] == "contextdev" and result["fallback_reason"] == ""


def _crawl_contextdev_ok() -> dict:
    return {"url": "https://example.com", "pages": [{"url": "https://example.com", "source": "contextdev"}],
            "total": 1, "outcome": "ok", "source": "contextdev", "partial": False,
            "credits_consumed": 1, "credits_remaining": 99, "stopped_reason": "exhausted"}


def test_crawl_auto_falls_back_without_key_or_on_error(monkeypatch):
    monkeypatch.setattr(crawl, "crawl_bfs", lambda *a, **k: _local_result())
    no_key = crawl.crawl_auto("https://example.com")
    assert no_key["source"] == "local" and "CONTEXT_DEV_API_KEY" in no_key["fallback_reason"]

    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-auto")
    monkeypatch.setattr(crawl, "crawl_contextdev", lambda *a, **k: {"outcome": "error", "error": "contextdev HTTP 500", "pages": []})
    failed = crawl.crawl_auto("https://example.com")
    assert failed["source"] == "local" and "contextdev 失败" in failed["fallback_reason"]


def test_crawl_auto_disabled_or_private_host_falls_back(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-auto")
    monkeypatch.setenv("ARGO_CRAWL_CONTEXTDEV", "0")
    monkeypatch.setattr(crawl, "crawl_bfs", lambda *a, **k: _local_result())
    disabled = crawl.crawl_auto("https://example.com")
    assert disabled["fallback_reason"] == "ARGO_CRAWL_CONTEXTDEV=0 已关闭云端爬取"

    monkeypatch.delenv("ARGO_CRAWL_CONTEXTDEV", raising=False)
    private = crawl.crawl_auto("http://localhost/secret")
    assert private["source"] == "local" and private["fallback_reason"] == "非公网主机"


def test_write_out_dir_pages_and_map(tmp_path):
    result = {"url": "https://example.com", "pages": [
        {"url": "https://example.com/docs/start", "depth": 0, "title": "Start", "content": "# Start\n\nhello",
         "length": 14, "hash": "h1", "status": 200, "source": "contextdev"}],
        "total": 1, "outcome": "ok", "source": "contextdev"}
    crawl._write_out_dir(result, str(tmp_path / "out"))
    root = tmp_path / "out"
    assert (root / "index.json").exists()
    pages = list((root / "pages").glob("*.md"))
    assert len(pages) == 1 and pages[0].name.endswith("start.md")
    body = pages[0].read_text(encoding="utf-8")
    assert body.startswith("---\nurl: https://example.com/docs/start\n") and "hello" in body
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert index["source"] == "contextdev" and index["pages"][0]["file"] == f"pages/{pages[0].name}"

    map_out = tmp_path / "map"
    crawl._write_out_dir({"url": "https://example.com", "domain": "example.com", "urls": [{"url": "https://example.com/a"}], "total": 1}, str(map_out))
    assert json.loads((map_out / "index.json").read_text(encoding="utf-8"))["domain"] == "example.com"


def test_cli_contextdev_strategy_writes_out_dir(monkeypatch, tmp_path, capsys):
    sample = {"url": "https://example.com", "pages": [
        {"url": "https://example.com/a", "depth": 0, "title": "A", "content": "body", "length": 4,
         "hash": "h", "status": 200, "source": "contextdev"}],
        "total": 1, "outcome": "ok", "source": "contextdev", "partial": False,
        "credits_consumed": 1, "credits_remaining": 9, "stopped_reason": "exhausted"}
    monkeypatch.setattr(crawl, "crawl_contextdev", lambda *a, **k: sample)
    rc = crawl._main(["https://example.com", "--strategy", "contextdev", "--stop-after-ms", "10000",
                      "--out-dir", str(tmp_path / "cli-out"), "--json"])
    assert rc == 0
    assert (tmp_path / "cli-out" / "index.json").exists()
    assert '"source":"contextdev"' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        crawl._main(["https://example.com", "--strategy", "contextdev", "--stop-after-ms", "5000"])
