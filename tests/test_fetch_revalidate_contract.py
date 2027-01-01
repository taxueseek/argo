#!/usr/bin/env python3
"""test_fetch_revalidate_contract.py — 条件再验证 / watch 增量摘要 / token 粗估 合同门禁。

三条契约（模块命名含 contract，按 tests/gate_manifest.txt 约定自动进快门禁）：
  1. 条件再验证：缓存条目带 ETag/Last-Modified 时，fetch_v3(revalidate=True) 只发条件
     GET；304 → 沿用缓存正文并续期（revalidated: true），无校验头 / 200 内容已变 /
     非 304 → 走原抓取链（不丢内容）。
  2. watch 增量摘要：check_payload 的 summary 与实际变化一致；only_changed 只留变化
     与失败项；_snapshot 走 revalidate=True。
  3. token_estimate：只挂成功且有正文的结果；CJK/西文折算方向正确；`_` 前缀内部键
     （_validators）不得出现在交付结果里。

回退测试（把旧实现放回去，这些用例会挂）：
  - 旧 fetch_v3 没有 revalidate 形参 → test_revalidate_304_* 直接 TypeError；
  - 旧交付口不挂 token_estimate → test_token_estimate_* 直接 KeyError；
  - 旧 watch 没有 check_payload → test_watch_check_payload_* 直接 AttributeError。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import fetch_revalidate as fr  # noqa: E402
import output_tokens as ot  # noqa: E402

pytestmark = pytest.mark.usefixtures("allow_fake_hosts")


# ─── 1. 校验头与条件请求头 ──────────────────────────────────────────────────

def test_validators_from_headers_case_insensitive():
    v = fr.validators_from_headers({"ETag": '"abc"', "Last-Modified": "Fri, 01 Jan 2027 10:00:00 GMT"})
    assert v == {"etag": '"abc"', "last_modified": "Fri, 01 Jan 2027 10:00:00 GMT"}
    assert fr.validators_from_headers({"Content-Type": "text/html"}) == {}
    assert fr.validators_from_headers(None) == {}

def test_conditional_headers_only_what_exists():
    assert fr.conditional_headers({"etag": '"v1"'}) == {"If-None-Match": '"v1"'}
    assert fr.conditional_headers({"last_modified": "x"}) == {"If-Modified-Since": "x"}
    assert fr.conditional_headers({}) == {}


# ─── 2. revalidate_cache 三态（单测，不联网） ───────────────────────────────

class _FakeCache:
    def __init__(self, entry):
        self.entry = entry
        self.set_calls = []

    def get_fetch_stale(self, url):
        return self.entry

    def set_fetch(self, url, payload, ttl=None):
        self.set_calls.append((url, ttl))
        self.entry = payload


def _patch_cache(monkeypatch, entry):
    import cache
    fake = _FakeCache(entry)
    monkeypatch.setattr(cache, "get_shared_cache", lambda: fake)
    import robots_guard
    monkeypatch.setattr(robots_guard, "robots_blocked", lambda u, timeout=5.0: False)
    return fake


def _patch_client(monkeypatch, script, calls):
    import http_client

    class _Client:
        def __init__(self, *a, **kw):
            pass

        def get(self, url, extra_headers=None, follow_redirects=True, **kw):
            calls.append(dict(extra_headers or {}))
            return script.pop(0)

    monkeypatch.setattr(http_client, "HttpClient", _Client)


def test_revalidate_304_refreshes_and_returns_true(monkeypatch):
    entry = {"url": "https://ex.test/a", "success": True, "content": "hello",
             "length": 5, "_validators": {"etag": '"v1"'}, "page_type": "news"}
    fake = _patch_cache(monkeypatch, entry)
    calls = []
    _patch_client(monkeypatch, [{"status": 304, "headers": {}, "text": ""}], calls)
    assert fr.revalidate_cache("https://ex.test/a") is True
    assert calls == [{"If-None-Match": '"v1"'}], "必须带条件头"
    assert fake.set_calls and fake.set_calls[0][1] == 600, "续期要沿用手写同一份 ttl_for（news=600）"

def test_revalidate_200_means_changed(monkeypatch):
    entry = {"url": "https://ex.test/b", "success": True, "content": "old",
             "_validators": {"last_modified": "x"}}
    fake = _patch_cache(monkeypatch, entry)
    calls = []
    _patch_client(monkeypatch, [{"status": 200, "headers": {}, "text": "new body"}], calls)
    assert fr.revalidate_cache("https://ex.test/b") is False
    assert fake.set_calls == [], "内容已变时不得续期旧条目"

def test_revalidate_without_validators_sends_no_request(monkeypatch):
    entry = {"url": "https://ex.test/c", "success": True, "content": "old"}
    _patch_cache(monkeypatch, entry)
    calls = []
    _patch_client(monkeypatch, [], calls)
    assert fr.revalidate_cache("https://ex.test/c") is False
    assert calls == [], "没有校验头就不该发请求"


# ─── 3. fetch_v3 端到端：304 复用缓存正文，200 走原链 ───────────────────────

_PAGE = ("<html><head><title>Doc</title></head><body><article><p>"
         + "This paragraph explains the mechanism in enough detail. " * 12
         + "</p></article></body></html>")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    import robots_guard
    monkeypatch.setattr(robots_guard, "robots_blocked", lambda u, timeout=5.0: False)
    for var in ("ARGO_FETCH_MD_VARIANT", "ARGO_FETCH_MD_NEGOTIATE", "ARGO_FETCH_JINA",
                "ARGO_FETCH_CONTEXTDEV", "ARGO_FETCH_PARALLEL", "ARGO_FETCH_IMPERSONATE",
                "ARGO_FETCH_MOBILE", "ARGO_FETCH_TINYFISH", "ARGO_FETCH_CRAWL4AI"):
        monkeypatch.setenv(var, "0")
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "0")
    return tmp_path


def _client_script(monkeypatch, script, calls):
    import http_client

    class _Client:
        def __init__(self, *a, **kw):
            pass

        def get(self, url, extra_headers=None, follow_redirects=True, **kw):
            calls.append(dict(extra_headers or {}))
            return script.pop(0)

    monkeypatch.setattr(http_client, "HttpClient", _Client)


def test_revalidate_304_end_to_end_reuses_cache(isolated, monkeypatch):
    import cache as cache_mod
    import fetch_v3
    url = "https://ex.test/revalidate-304"
    calls = []
    script = [{"status": 200, "headers": {"ETag": '"v1"'}, "text": _PAGE, "url": url}]
    _client_script(monkeypatch, script, calls)

    first = fetch_v3.fetch_v3(url, max_chars=4000, use_browser_fallback=False, timeout=5.0)
    assert first["success"] is True
    assert not any(str(k).startswith("_") for k in first), "内部键不得泄漏进交付结果"
    stored = cache_mod.SearchCache().get_fetch_stale(url)
    assert stored.get("_validators") == {"etag": '"v1"'}, "校验头要随缓存落盘"
    assert calls and "If-None-Match" not in calls[0]

    # 第二次：源站未变 → 304；不得再下载正文
    script.append({"status": 304, "headers": {}, "text": "", "url": url})
    second = fetch_v3.fetch_v3(url, max_chars=4000, use_browser_fallback=False, timeout=5.0,
                              revalidate=True)
    assert second["success"] is True and second["revalidated"] is True
    assert second["cached"] is True
    assert calls[1] == {"If-None-Match": '"v1"'}, "再验证请求要带条件头"
    assert len(script) == 0, "304 之后不应再走整页抓取"
    assert second["content"] == first["content"]


def test_revalidate_200_refetches_and_replaces_validators(isolated, monkeypatch):
    import cache as cache_mod
    import fetch_v3
    url = "https://ex.test/revalidate-200"
    calls = []
    script = [{"status": 200, "headers": {"ETag": '"v1"'}, "text": _PAGE, "url": url}]
    _client_script(monkeypatch, script, calls)
    fetch_v3.fetch_v3(url, max_chars=4000, use_browser_fallback=False, timeout=5.0)

    new_page = _PAGE.replace("mechanism", "updated mechanism")
    script.append({"status": 200, "headers": {"ETag": '"v2"'}, "text": new_page, "url": url})  # 条件 GET 拿到 200
    script.append({"status": 200, "headers": {"ETag": '"v2"'}, "text": new_page, "url": url})  # 原链整页抓
    out = fetch_v3.fetch_v3(url, max_chars=4000, use_browser_fallback=False, timeout=5.0,
                            revalidate=True)
    assert out["success"] is True and not out.get("revalidated")
    assert "updated mechanism" in out["content"]
    assert cache_mod.SearchCache().get_fetch_stale(url).get("_validators") == {"etag": '"v2"'}


# ─── 4. watch：增量摘要 + only_changed + 快照走再验证 ───────────────────────

def test_watch_check_payload_summary_and_only_changed(monkeypatch):
    import watch
    reports = [
        {"url": "https://ex.test/1", "changed": True, "new_hash": "b", "revalidated": True},
        {"url": "https://ex.test/2", "changed": False, "new_hash": "c"},
        {"url": "https://ex.test/3", "changed": None, "error": "抓取失败"},
    ]
    monkeypatch.setattr(watch, "cmd_check", lambda *a, **kw: reports)
    full = watch.check_payload(None)
    assert full["summary"] == {"checked": 3, "changed": 1, "changed_urls": ["https://ex.test/1"],
                               "errors": 1, "revalidated": 1, "quiet": False}
    assert len(full["results"]) == 3
    quiet = watch.check_payload(None, only_changed=True)
    assert [r["url"] for r in quiet["results"]] == ["https://ex.test/1", "https://ex.test/3"], \
        "only_changed 保留变化与失败项，未变化项不再进宿主上下文"
    assert quiet["summary"]["checked"] == 3, "摘要仍按全量计数"


def test_watch_snapshot_uses_revalidate(monkeypatch):
    import fetch_v3
    import watch
    seen = {}

    def fake_fetch(url, **kw):
        seen.update(kw)
        return {"success": True, "content": "hello", "title": "t", "fetch_method": "http",
                "revalidated": True, "error": ""}

    monkeypatch.setattr(fetch_v3, "fetch_v3", fake_fetch)
    monkeypatch.setenv("ARGO_WATCH_REVALIDATE", "1")
    snap = watch._snapshot("https://ex.test/w")
    assert seen.get("revalidate") is True
    assert seen.get("skip_cache") in (None, False), "不再靠 skip_cache 全量重抓"
    assert snap["revalidated"] is True


# ─── 5. token_estimate ──────────────────────────────────────────────────────

def test_token_estimate_direction():
    assert ot.estimate_tokens("") == 0
    assert ot.estimate_tokens("中文正文八个字") == 7
    assert ot.estimate_tokens("abcdefgh") == 2
    assert ot.estimate_tokens("中文 mixed content") >= 4

def test_attach_token_estimate_only_success():
    ok = ot.attach_token_estimate({"success": True, "content": "正文"})
    assert ok["token_estimate"] == 2
    fail = ot.attach_token_estimate({"success": False, "content": "正文", "error": "x"})
    assert "token_estimate" not in fail
    empty = ot.attach_token_estimate({"success": True, "content": ""})
    assert "token_estimate" not in empty
