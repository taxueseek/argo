#!/usr/bin/env python3
"""
test_contextdev_fallback.py — Context.dev 云端抓取层回归测试

覆盖 fetch_v3 第二级云渲染车道（contextdev，POST api.context.dev/v1/web/scrape，不打真实网络）：
  单层行为：开关默认开 / env 关；免 Key 成功 / Key 可选 / 空内容 / 上游错误体 / HTTP 错 / 非 JSON。
  主链集成：JS 壳中 contextdev 在 L1 车道参与竞速、成功短路浏览器；
    失败自动回退浏览器；need_html / 开关关闭时跳过。
"""

import json
import os
import sys
import urllib.error
from pathlib import Path

import pytest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import fetch_v3  # noqa: E402
import fetch_contextdev  # noqa: E402

pytestmark = pytest.mark.usefixtures("allow_fake_hosts")

_URL = "https://docs.example.com/guide"
_ENDPOINT = "https://api.context.dev/v1/web/scrape"


# ─── 开关 ─────────────────────────────────────────────────────────────────────

def test_contextdev_enabled_default_on(monkeypatch):
    monkeypatch.delenv("ARGO_FETCH_CONTEXTDEV", raising=False)
    assert fetch_contextdev.enabled()


def test_contextdev_enabled_env_off(monkeypatch):
    for v in ("0", "false", "False", "no"):
        monkeypatch.setenv("ARGO_FETCH_CONTEXTDEV", v)
        assert not fetch_contextdev.enabled()


# ─── 单层：mock open_url（net_proxy 出口唯一入口） ────────────────────────────

def _fake_open_url(payload, status=200, captured=None):
    """伪造 net_proxy.open_url：返回带 payload JSON 的响应对象。"""
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return body

    def fake_open_url(req, timeout=None, **kwargs):
        if captured is not None:
            captured["url"] = req.full_url
            captured["headers"] = dict(getattr(req, "headers", {}) or {})
            captured["data"] = req.data
            captured["timeout"] = timeout
        return _Resp()

    return fake_open_url


def _isolate_envfile(monkeypatch):
    """屏蔽真实 ~/.config/argo/env，避免本机密钥渗进测试。"""
    import engine_env
    monkeypatch.setattr(engine_env, "_envfile_paths",
                        lambda: [Path("/nonexistent/argo/env")])


def _ok_payload(text=None, title="G"):
    body = text if text is not None else "# Title\n\n" + "正文内容。" * 60
    return {
        "url": _URL,
        "markdown": {"requested": True, "success": True, "data": body},
        "html": {"requested": False, "success": None, "data": None},
        "metadata": {"title": title},
        "request_id": "req-123",
    }


def test_contextdev_fetch_success_without_key(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    monkeypatch.delenv("ARGO_CONTEXT_DEV_API_KEY", raising=False)
    captured = {}
    monkeypatch.setattr("fetch_contextdev.open_url",
                        _fake_open_url(_ok_payload(), captured=captured))
    out = fetch_contextdev.fetch(_URL, max_chars=100)
    assert out["success"] is True
    assert out["fetch_method"] == "contextdev"
    assert out["title"] == "G"
    assert len(out["content"]) == 100          # max_chars 截断
    assert captured["url"] == _ENDPOINT
    assert not any(k.lower() == "authorization" for k in captured["headers"])
    body = json.loads(captured["data"].decode("utf-8"))
    assert body["url"] == _URL
    assert body["formats"] == {"markdown": True}
    assert body["sharedParams"] == {"mainContentOnly": True}
    assert captured["timeout"] >= 20.0


def test_contextdev_fetch_sends_bearer_when_key_configured(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "sk-live-test")
    captured = {}
    monkeypatch.setattr("fetch_contextdev.open_url",
                        _fake_open_url(_ok_payload(), captured=captured))
    out = fetch_contextdev.fetch(_URL)
    assert out["success"] is True
    headers = {k.lower(): v for k, v in captured["headers"].items()}
    assert headers.get("authorization") == "Bearer sk-live-test"


def test_contextdev_fetch_markdown_failed(monkeypatch):
    _isolate_envfile(monkeypatch)
    payload = {
        "markdown": {"requested": True, "success": False,
                     "error_code": "FETCH_FAILED", "message": "page could not be read"},
        "metadata": {},
    }
    monkeypatch.setattr("fetch_contextdev.open_url", _fake_open_url(payload))
    out = fetch_contextdev.fetch(_URL)
    assert out["success"] is False
    assert "FETCH_FAILED" in out["error"]
    assert "page could not be read" in out["error"]


def test_contextdev_fetch_empty_content(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setattr("fetch_contextdev.open_url",
                        _fake_open_url(_ok_payload(text="  ")))
    out = fetch_contextdev.fetch(_URL)
    assert out["success"] is False and "empty content" in out["error"]


def test_contextdev_fetch_http_error_body(monkeypatch):
    _isolate_envfile(monkeypatch)
    body = json.dumps({"error_code": "FETCH_FAILED",
                       "message": "target refused"}).encode()

    class _FakeHTTPResponse:
        def __init__(self, b):
            self._body = b

        def read(self):
            return self._body

        def close(self):
            pass

    def boom(req, timeout=None, **kwargs):
        raise urllib.error.HTTPError(req.full_url, 422, "Unprocessable", {},
                                     _FakeHTTPResponse(body))

    monkeypatch.setattr("fetch_contextdev.open_url", boom)
    out = fetch_contextdev.fetch(_URL)
    assert out["success"] is False
    assert "422" in out["error"] and "target refused" in out["error"]


def test_contextdev_fetch_network_error(monkeypatch):
    _isolate_envfile(monkeypatch)

    def boom(req, timeout=None, **kwargs):
        raise urllib.error.URLError("timeout")

    monkeypatch.setattr("fetch_contextdev.open_url", boom)
    out = fetch_contextdev.fetch(_URL)
    assert out["success"] is False and "timeout" in out["error"]


def test_contextdev_fetch_non_json(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setattr("fetch_contextdev.open_url",
                        _fake_open_url(b"<html>not json</html>"))
    out = fetch_contextdev.fetch(_URL)
    assert out["success"] is False and "非 JSON" in out["error"]


# ─── 主链集成：contextdev 在 L1 车道参与竞速、成功短路浏览器 ──────────────────

@pytest.fixture()
def no_robots(monkeypatch):
    import robots_guard
    monkeypatch.setattr(robots_guard, "robots_blocked",
                        lambda url, timeout=5.0: False)


@pytest.fixture()
def chain_env(monkeypatch):
    """关闭其它所有车道，只测 contextdev ↔ 浏览器降级段。"""
    monkeypatch.setenv("ARGO_FETCH_MD_VARIANT", "0")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "0")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "0")
    monkeypatch.setenv("ARGO_FETCH_JINA", "0")
    monkeypatch.setenv("ARGO_FETCH_TINYFISH", "0")
    monkeypatch.setenv("ARGO_FETCH_CRAWL4AI", "0")
    monkeypatch.setenv("ARGO_FETCH_PARALLEL", "0")
    _isolate_envfile(monkeypatch)


def _shell_result():
    """JS 风控壳：success 但取不到正文 → _needs_browser 判定需升级。"""
    return {"url": _URL, "content": "", "html": "<html><script>acrawler()"
            "</script></html>", "title": "", "length": 0, "success": True,
            "error": None, "fetch_method": "http"}


def _ok_result(method, extra=None):
    r = {"url": _URL, "content": "真实正文内容。" * 40, "html": "", "title": "t",
         "length": 200, "success": True, "error": None, "fetch_method": method}
    r.update(extra or {})
    return r


def test_contextdev_adopted_and_short_circuits_browser(
        monkeypatch, no_robots, chain_env):
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())

    def _no_browser(*a, **k):
        raise AssertionError("contextdev 成功不应再起本地浏览器")

    monkeypatch.setattr(fetch_v3, "_browser_fetch", _no_browser)
    monkeypatch.setattr(fetch_contextdev, "fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _ok_result("contextdev"))
    out = fetch_v3.fetch_v3(_URL, skip_cache=True)
    assert out["fetch_method"] == "contextdev"


def test_contextdev_failure_falls_back_to_browser(
        monkeypatch, no_robots, chain_env):
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())
    calls = {}

    def fake_browser(url, max_chars=8000, timeout=15.0, actions=None):
        calls["browser"] = True
        return _ok_result("chrome_cdp")

    monkeypatch.setattr(fetch_v3, "_browser_fetch", fake_browser)
    monkeypatch.setattr(fetch_contextdev, "fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        {"url": url, "content": "", "html": "", "title": "",
                         "length": 0, "success": False,
                         "error": "contextdev empty content",
                         "fetch_method": "contextdev"})
    out = fetch_v3.fetch_v3(_URL, skip_cache=True)
    assert calls.get("browser") and out["fetch_method"] == "chrome_cdp"


def test_contextdev_disabled_skips_to_browser(monkeypatch, no_robots, chain_env):
    monkeypatch.setenv("ARGO_FETCH_CONTEXTDEV", "0")
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())

    def _no_contextdev(*a, **k):
        raise AssertionError("开关关闭不应走 contextdev")

    monkeypatch.setattr(fetch_contextdev, "fetch", _no_contextdev)
    monkeypatch.setattr(fetch_v3, "_browser_fetch",
                        lambda url, max_chars=8000, timeout=15.0, actions=None:
                        _ok_result("chrome_cdp"))
    out = fetch_v3.fetch_v3(_URL, skip_cache=True)
    assert out["fetch_method"] == "chrome_cdp"


def test_need_html_skips_contextdev(monkeypatch, no_robots, chain_env):
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())

    def _no_contextdev(*a, **k):
        raise AssertionError("need_html=True 不应走 contextdev")

    monkeypatch.setattr(fetch_contextdev, "fetch", _no_contextdev)
    monkeypatch.setattr(fetch_v3, "_browser_fetch",
                        lambda url, max_chars=8000, timeout=15.0, actions=None:
                        _ok_result("chrome_cdp", {"html": "<html>hi</html>"}))
    out = fetch_v3.fetch_v3(_URL, skip_cache=True, need_html=True)
    assert out["fetch_method"] == "chrome_cdp"
