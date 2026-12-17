#!/usr/bin/env python3
"""contextdev 搜索 builder 与 spec 契约测试（mock http_open，无网络）。

覆盖阶段 2/3：
  - 免 Key：web 搜索最多 10 条，不发送 Authorization，不请求 highlights
  - 配 Key：Authorization Bearer，index.highlights.maxCharacters=600，
    有用 highlights 时以相关段落入 snippet（空则回退 description）
  - 过滤条件：includeDomains / excludeDomains / languages / date
  - 上游/网络/非 JSON 错误：走结构化错误项，不静默返回空
  - spec 可被 lint 接受、可作为可选 Key 源出现在引擎状态里
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engine_env  # noqa: E402
import engines_builders_search as EBS  # noqa: E402
from engines_builders_search import _build_contextdev_engine  # noqa: E402

_URL = "https://api.context.dev/v1/search"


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
def _isolate_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ARGO_CONTEXT_DEV_API_KEY", raising=False)
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    monkeypatch.setenv("ARGO_ENV_FILE", str(tmp_path / "no-env"))
    engine_env.reset_envfile_cache()
    yield
    engine_env.reset_envfile_cache()


def _fake_open(captured: list[dict[str, Any]], payload: Any = None, exc: Exception | None = None):
    def _open(req, timeout=10.0, engine=""):
        headers = {k.lower(): v for k, v in req.header_items()}
        captured.append({"url": req.full_url, "headers": headers, "body": json.loads(req.data.decode("utf-8")), "timeout": timeout})
        if exc is not None:
            raise exc
        return _Resp(payload if payload is not None else {"results": []})

    return _open


def _payload(results: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"results": results or [
        {"url": "https://example.com/a", "title": "Example A", "description": "desc A",
         "published_at": "2026-12-01T00:00:00.000Z", "entities": []},
    ]}


def test_builder_registered():
    from engines import _BUILDERS
    assert "contextdev" in _BUILDERS


def test_keyless_request_has_no_auth_or_highlights_and_caps_limit(monkeypatch):
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(EBS, "http_open", _fake_open(captured, _payload()))
    eng = _build_contextdev_engine({"timeout": 20})
    results = eng("rust async", n=25)
    assert len(captured) == 1
    call = captured[0]
    assert call["url"] == _URL
    assert "authorization" not in call["headers"]
    assert call["body"]["query"] == "rust async"
    assert call["body"]["limit"] == 10
    assert call["body"]["index"] == {"id": "web"}
    assert results[0]["title"] == "Example A"
    assert results[0]["source"] == "contextdev"
    assert results[0]["snippet"] == "desc A"
    assert results[0]["published_at"] == "2026-12-01T00:00:00.000Z"


def test_keyed_request_uses_highlights_as_snippet(monkeypatch):
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-test-contextdev")
    captured: list[dict[str, Any]] = []
    payload = _payload([
        {"url": "https://example.com/hnsw", "title": "HNSW",
         "description": "short desc", "published_at": None,
         "highlights": ["[HNSW] Graph-based approximate nearest neighbor index.", "Second relevant passage."]},
    ])
    monkeypatch.setattr(EBS, "http_open", _fake_open(captured, payload))
    eng = _build_contextdev_engine({"timeout": 20})
    results = eng("how does HNSW indexing work", n=7)
    call = captured[0]
    assert call["headers"]["authorization"] == "Bearer sk-test-contextdev"
    assert call["body"]["limit"] == 7
    assert call["body"]["index"]["highlights"] == {"maxCharacters": 600}
    assert "HNSW" in results[0]["snippet"]
    assert "Second relevant passage." in results[0]["snippet"]
    assert results[0]["snippet"] != "short desc"


def test_keyed_empty_highlights_fall_back_to_description(monkeypatch):
    monkeypatch.setenv("ARGO_CONTEXT_DEV_API_KEY", "sk-test-alias")
    captured: list[dict[str, Any]] = []
    payload = _payload([
        {"url": "https://example.com/b", "title": "B", "description": "fallback desc",
         "published_at": None, "highlights": []},
    ])
    monkeypatch.setattr(EBS, "http_open", _fake_open(captured, payload))
    eng = _build_contextdev_engine({"timeout": 20})
    results = eng("q", n=3)
    assert captured[0]["headers"]["authorization"] == "Bearer sk-test-alias"
    assert results[0]["snippet"] == "fallback desc"


def test_filters_compile_into_index(monkeypatch):
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(EBS, "http_open", _fake_open(captured, _payload()))
    eng = _build_contextdev_engine({"timeout": 20})
    eng("stripe webhooks", n=5, operators={"sites": ["stripe.com"], "exclude_sites": ["github.com"], "langs": ["en"]},
        since="2026-01-02", until="2026-03-04")
    index = captured[0]["body"]["index"]
    assert index["includeDomains"] == ["stripe.com"]
    assert index["excludeDomains"] == ["github.com"]
    assert index["languages"] == ["en"]
    assert index["date"] == {"from": "2026-01-02", "to": "2026-03-04"}


def test_http_error_returns_structured_outcome(monkeypatch):
    captured: list[dict[str, Any]] = []
    body = io.BytesIO(json.dumps({"error_code": "RATE_LIMITED", "message": "slow down"}).encode("utf-8"))
    err = urllib.error.HTTPError(_URL, 429, "Too Many Requests", {}, body)
    monkeypatch.setattr(EBS, "http_open", _fake_open(captured, exc=err))
    results = _build_contextdev_engine({"timeout": 20})("q", n=3)
    assert results["items"] == []
    assert len(results["errors"]) == 1
    msg = results["errors"][0]["error"]
    assert "contextdev HTTP 429" in msg and "RATE_LIMITED" in msg and "slow down" in msg


def test_network_error_returns_structured_outcome(monkeypatch):
    captured: list[dict[str, Any]] = []
    err = urllib.error.URLError("connection refused")
    monkeypatch.setattr(EBS, "http_open", _fake_open(captured, exc=err))
    results = _build_contextdev_engine({"timeout": 20})("q", n=3)
    assert results["items"] == []
    assert results["errors"] and "connection refused" in results["errors"][0]["error"]


def test_non_json_returns_structured_outcome(monkeypatch):
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(EBS, "http_open", _fake_open(captured, b"<html>bad gateway</html>"))
    results = _build_contextdev_engine({"timeout": 20})("q", n=3)
    assert results["items"] == []
    assert results["errors"]


def test_contextdev_env_aliases_and_optional_key():
    assert engine_env.resolve_env_name("contextdev") == ["ARGO_CONTEXT_DEV_API_KEY", "CONTEXT_DEV_API_KEY"]
    assert engine_env.missing_env_for("contextdev", {"type": "contextdev"}) == []


def test_query_operators_contextdev_params():
    from query_operators import compile_provider_params
    out = compile_provider_params("contextdev", "q", operators={"sites": ["a.com"], "exclude_sites": ["b.com"], "langs": ["zh"]},
                                  since="2026-01-01", until="2026-02-01")
    assert out == {"includeDomains": ["a.com"], "excludeDomains": ["b.com"], "languages": ["zh"],
                   "date": {"from": "2026-01-01", "to": "2026-02-01"}}


def test_spec_passes_contract_lint_and_has_corpus():
    from lint_spec_contracts import lint_repo
    assert lint_repo() == []
    from yaml_load import loads
    spec = loads((Path(__file__).resolve().parent.parent / "engines" / "specs" / "contextdev.yaml").read_text(encoding="utf-8"))
    assert spec["engine_id"] == "contextdev" and spec["type"] == "contextdev"
    assert spec["family"] == "web_general" and spec["canary_query"]
    assert spec["canary_expect"]["min_results"] >= 1
    dp = json.loads((Path(__file__).resolve().parent.parent / "backends" / "domain_profiles.json").read_text(encoding="utf-8"))
    assert dp["contextdev"]["documents"]
