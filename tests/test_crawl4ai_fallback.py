#!/usr/bin/env python3
"""
test_crawl4ai_fallback.py — Crawl4AI 云渲染层回归测试

覆盖 fetch_v3 第二级B（crawl4ai，POST api.crawl4ai.com/tools/scrape，不打真实网络）：
  单层行为：开关默认开 / env 关；key 缺失 / 成功 / 空内容 / 上游错误体透出 / 网络错。
  主链降级顺序：JS 壳里 crawl4ai 在 tinyfish 之后、本地 Chrome 之前；
    成功短路浏览器；失败自动回退浏览器；need_html / 开关关闭 / 非公网 host 时跳过。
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

pytestmark = pytest.mark.usefixtures("allow_fake_hosts")

_URL = "https://docs.example.com/guide"


# ─── 开关 ─────────────────────────────────────────────────────────────────────

def test_crawl4ai_enabled_default_on(monkeypatch):
    monkeypatch.delenv("ARGO_FETCH_CRAWL4AI", raising=False)
    assert fetch_v3._crawl4ai_enabled()


def test_crawl4ai_enabled_env_off(monkeypatch):
    for v in ("0", "false", "False", "no"):
        monkeypatch.setenv("ARGO_FETCH_CRAWL4AI", v)
        assert not fetch_v3._crawl4ai_enabled()


# ─── 单层：mock open_url（net_proxy 出口唯一入口） ────────────────────────────

def _fake_open_url(payload, status=200):
    """伪造 net_proxy.open_url：返回带 payload JSON 的响应对象。"""
    body = json.dumps(payload).encode("utf-8")

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return body

    def fake_open_url(req, timeout=None, **kwargs):
        return _Resp()

    return fake_open_url


def _isolate_envfile(monkeypatch):
    """屏蔽真实 ~/.config/argo/env：engine_env.get_env 会热读该文件保底，
    不隔离则本机配了 CRAWL4AI_API_KEY 时 delenv 检查失效（环境依赖测试）。"""
    import engine_env
    monkeypatch.setattr(engine_env, "_envfile_paths",
                        lambda: [Path("/nonexistent/argo/env")])


def _set_key(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setenv("CRAWL4AI_API_KEY", "sk-live-test")


def _ok_payload(text=None, html="<html><head><title>G</title></head><body>x</body></html>"):
    body = text if text is not None else "# Title\n\n" + "正文内容。" * 60
    return {"data": {"markdown": body, "html": html, "ok": True,
                     "engine": "browser-light", "cache": "miss"},
            "usage": {"credits": 0.8}}


def test_crawl4ai_fetch_missing_key(monkeypatch):
    monkeypatch.delenv("CRAWL4AI_API_KEY", raising=False)
    _isolate_envfile(monkeypatch)
    out = fetch_v3._crawl4ai_fetch(_URL)
    assert out["success"] is False
    assert "CRAWL4AI_API_KEY not configured" in out["error"]
    assert out["fetch_method"] == "crawl4ai"


def test_crawl4ai_fetch_success(monkeypatch):
    _set_key(monkeypatch)
    monkeypatch.setattr("fetch_crawl4ai.open_url", _fake_open_url(_ok_payload()))
    out = fetch_v3._crawl4ai_fetch(_URL, max_chars=100)
    assert out["success"] is True
    assert out["fetch_method"] == "crawl4ai"
    assert out["title"] == "G"
    assert len(out["content"]) == 100          # max_chars 截断
    assert out["crawl4ai_engine"] == "browser-light"
    assert out["crawl4ai_credits"] == 0.8


def test_crawl4ai_fetch_network_error(monkeypatch):
    _set_key(monkeypatch)

    def boom(req, timeout=None, **kwargs):
        raise urllib.error.URLError("timeout")

    monkeypatch.setattr("fetch_crawl4ai.open_url", boom)
    out = fetch_v3._crawl4ai_fetch(_URL)
    assert out["success"] is False and "timeout" in out["error"]


def test_crawl4ai_fetch_empty_content(monkeypatch):
    _set_key(monkeypatch)
    monkeypatch.setattr("fetch_crawl4ai.open_url",
                        _fake_open_url(_ok_payload(text="  ")))
    out = fetch_v3._crawl4ai_fetch(_URL)
    assert out["success"] is False and "empty content" in out["error"]


def test_crawl4ai_fetch_upstream_error_body(monkeypatch):
    """上游错误体（failure.message）优先透出真实原因，而非笼统失败。"""
    _set_key(monkeypatch)
    payload = {"failure": {"message": "No way we tried got the page",
                           "reason": "blocked", "retry": True}}
    monkeypatch.setattr("fetch_crawl4ai.open_url", _fake_open_url(payload))
    out = fetch_v3._crawl4ai_fetch(_URL)
    assert out["success"] is False
    assert "No way we tried got the page" in out["error"]


def test_crawl4ai_fetch_http_error_body(monkeypatch):
    """上游 HTTP 403 且 body 带 failure.message：透出真实原因，不止状态码。"""
    _set_key(monkeypatch)
    body = json.dumps({"failure": {"message": "site refused us",
                                    "reason": "blocked", "retry": True}}).encode()

    def boom(req, timeout=None, **kwargs):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {},
                                       _FakeHTTPResponse(body))

    monkeypatch.setattr("fetch_crawl4ai.open_url", boom)
    out = fetch_v3._crawl4ai_fetch(_URL)
    assert out["success"] is False
    assert "403" in out["error"] and "site refused us" in out["error"]


class _FakeHTTPResponse:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def close(self):
        pass


def test_crawl4ai_fetch_non_json(monkeypatch):
    _set_key(monkeypatch)

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"<html>not json</html>"

    monkeypatch.setattr("fetch_crawl4ai.open_url",
                        lambda req, timeout=None, **k: _Resp())
    out = fetch_v3._crawl4ai_fetch(_URL)
    assert out["success"] is False and "非 JSON" in out["error"]


# ─── 主链集成：crawl4ai 在 tinyfish 之后、浏览器之前 ──────────────────────────

@pytest.fixture()
def no_robots(monkeypatch):
    import robots_guard
    monkeypatch.setattr(robots_guard, "robots_blocked",
                        lambda url, timeout=5.0: False)


@pytest.fixture()
def chain_env(monkeypatch):
    """关闭 md 探测 / 移动分支 / TLS 指纹，直达 tinyfish↔crawl4ai↔浏览器降级段。"""
    monkeypatch.setenv("ARGO_FETCH_MD_VARIANT", "0")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "0")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "0")
    monkeypatch.setenv("ARGO_FETCH_TINYFISH", "0")  # 本段只测 crawl4ai↔浏览器
    monkeypatch.setenv("ARGO_FETCH_CONTEXTDEV", "0")  # 隔离 keyless contextdev 车道
    monkeypatch.setenv("ARGO_FETCH_JINA", "0")  # 同隔离：本段只测 crawl4ai↔浏览器，不真打 r.jina.ai
    monkeypatch.setenv("ARGO_FETCH_PARALLEL", "0")  # 同隔离：不真打 parallel MCP（曾致单测挂 8s 网络等待）
    _set_key(monkeypatch)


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


def test_crawl4ai_adopted_and_short_circuits_browser(
        monkeypatch, no_robots, chain_env):
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())

    def _no_browser(*a, **k):
        raise AssertionError("crawl4ai 成功不应再起本地浏览器")

    monkeypatch.setattr(fetch_v3, "_browser_fetch", _no_browser)
    monkeypatch.setattr(fetch_v3, "_crawl4ai_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _ok_result("crawl4ai"))
    out = fetch_v3.fetch_v3(_URL, skip_cache=True)
    assert out["fetch_method"] == "crawl4ai"


def test_crawl4ai_failure_falls_back_to_browser(
        monkeypatch, no_robots, chain_env):
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())
    calls = {}

    def fake_browser(url, max_chars=8000, timeout=15.0, actions=None):
        calls["browser"] = True
        return _ok_result("chrome_cdp")

    monkeypatch.setattr(fetch_v3, "_browser_fetch", fake_browser)
    monkeypatch.setattr(fetch_v3, "_crawl4ai_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        {"url": url, "content": "", "html": "", "title": "",
                         "length": 0, "success": False,
                         "error": "crawl4ai empty content",
                         "fetch_method": "crawl4ai"})
    out = fetch_v3.fetch_v3(_URL, skip_cache=True)
    assert calls.get("browser") and out["fetch_method"] == "chrome_cdp"


def test_crawl4ai_missing_key_real_fallback(monkeypatch, no_robots, chain_env):
    """真实『没有 crawl4ai key』：直连层快速失败，不抛异常、不掉链，
    正常降级到本地浏览器。不 mock _crawl4ai_fetch，走真实 key 缺失路径。"""
    monkeypatch.delenv("CRAWL4AI_API_KEY", raising=False)
    _isolate_envfile(monkeypatch)
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())
    calls = {"crawl4ai": False, "browser": False}
    real_cf = fetch_v3._crawl4ai_fetch

    def spy_cf(url, max_chars=8000, timeout=8.0):
        calls["crawl4ai"] = True
        return real_cf(url, max_chars, timeout)

    monkeypatch.setattr(fetch_v3, "_crawl4ai_fetch", spy_cf)

    def fake_browser(url, max_chars=8000, timeout=15.0, actions=None):
        calls["browser"] = True
        return _ok_result("chrome_cdp")

    monkeypatch.setattr(fetch_v3, "_browser_fetch", fake_browser)
    out = fetch_v3.fetch_v3(_URL, skip_cache=True)
    assert calls["crawl4ai"] and calls["browser"]
    assert out["fetch_method"] == "chrome_cdp"


def test_need_html_skips_crawl4ai(monkeypatch, no_robots, chain_env):
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())

    def _no_crawl4ai(*a, **k):
        raise AssertionError("need_html=True 不应走 crawl4ai")

    monkeypatch.setattr(fetch_v3, "_crawl4ai_fetch", _no_crawl4ai)
    monkeypatch.setattr(fetch_v3, "_browser_fetch",
                        lambda url, max_chars=8000, timeout=15.0, actions=None:
                        _ok_result("chrome_cdp", {"html": "<html>hi</html>"}))
    out = fetch_v3.fetch_v3(_URL, skip_cache=True, need_html=True)
    assert out["fetch_method"] == "chrome_cdp"


def test_crawl4ai_disabled_skips_to_browser(monkeypatch, no_robots, chain_env):
    monkeypatch.setenv("ARGO_FETCH_CRAWL4AI", "0")
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        lambda url, max_chars=8000, timeout=8.0, **kwargs:
                        _shell_result())

    def _no_crawl4ai(*a, **k):
        raise AssertionError("开关关闭不应走 crawl4ai")

    monkeypatch.setattr(fetch_v3, "_crawl4ai_fetch", _no_crawl4ai)
    monkeypatch.setattr(fetch_v3, "_browser_fetch",
                        lambda url, max_chars=8000, timeout=15.0, actions=None:
                        _ok_result("chrome_cdp"))
    out = fetch_v3.fetch_v3(_URL, skip_cache=True)
    assert out["fetch_method"] == "chrome_cdp"
