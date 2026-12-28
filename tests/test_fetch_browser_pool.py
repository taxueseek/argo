#!/usr/bin/env python3
"""tests/test_fetch_browser_pool.py — fetch_browser 方案 A 单测（暖池、短缓存与统一阻断契约）。"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engine_states
import fetch_blood
import fetch_browser


@pytest.fixture(autouse=True)
def _clean_runtime(monkeypatch):
    monkeypatch.delenv("ARGO_FETCH_BROWSER", raising=False)
    monkeypatch.delenv("ARGO_CDP_WARM_POOL", raising=False)
    monkeypatch.delenv("ARGO_CDP_WARM_TTL_S", raising=False)
    monkeypatch.delenv("ARGO_BROWSER_CACHE_TTL_S", raising=False)
    fetch_browser.clear_browser_runtime_state()
    yield
    fetch_browser.clear_browser_runtime_state()


def _make_fake_cdp(url: str = "https://example.com", text: str = "Article body text.", title: str = "Example"):
    cdp = MagicMock()
    cdp.get_url.return_value = url
    cdp.get_text.return_value = text
    cdp.get_html.return_value = f"<html><title>{title}</title><body>{text}</body></html>"
    cdp.get_title.return_value = title
    return cdp


def test_warm_pool_reuses_single_cdp_across_distinct_urls():
    cdp = _make_fake_cdp()
    with patch("chrome_cdp.ChromeCDP", return_value=cdp) as cls:
        r1 = fetch_browser.browser_fetch("https://a.example/")
        r2 = fetch_browser.browser_fetch("https://b.example/")
    assert cls.call_count == 1
    assert r1["success"] is True and r1["browser_warm_reused"] is False
    assert r2["success"] is True and r2["browser_warm_reused"] is True
    assert cdp.stop.call_count == 0

    fetch_browser.close_warm_cdp()
    assert cdp.stop.call_count == 1


def test_warm_pool_discards_instance_on_navigation_error():
    cdp1 = _make_fake_cdp()
    cdp1.navigate.side_effect = RuntimeError("target crashed")
    cdp2 = _make_fake_cdp(url="https://b.example/", text="Recovered")
    with patch("chrome_cdp.ChromeCDP", side_effect=[cdp1, cdp2]) as cls:
        r1 = fetch_browser.browser_fetch("https://a.example/")
        r2 = fetch_browser.browser_fetch("https://b.example/")
    assert r1["success"] is False and "target crashed" in r1["error"]
    assert cdp1.stop.call_count == 1
    assert r2["success"] is True and r2["browser_warm_reused"] is False
    assert cls.call_count == 2


def test_warm_pool_disabled_stops_every_call(monkeypatch):
    monkeypatch.setenv("ARGO_CDP_WARM_POOL", "0")
    cdp1 = _make_fake_cdp(url="https://a.example/")
    cdp2 = _make_fake_cdp(url="https://b.example/")
    with patch("chrome_cdp.ChromeCDP", side_effect=[cdp1, cdp2]) as cls:
        r1 = fetch_browser.browser_fetch("https://a.example/")
        r2 = fetch_browser.browser_fetch("https://b.example/")
    assert cls.call_count == 2
    assert cdp1.stop.call_count == 1
    assert cdp2.stop.call_count == 1
    assert "browser_warm_reused" not in r1
    assert "browser_warm_reused" not in r2


def test_warm_pool_evicts_after_idle_ttl(monkeypatch):
    monkeypatch.setenv("ARGO_CDP_WARM_TTL_S", "0.05")
    cdp1 = _make_fake_cdp(url="https://a.example/")
    cdp2 = _make_fake_cdp(url="https://b.example/")
    with patch("chrome_cdp.ChromeCDP", side_effect=[cdp1, cdp2]) as cls:
        fetch_browser.browser_fetch("https://a.example/")
        time.sleep(0.12)
        r2 = fetch_browser.browser_fetch("https://b.example/")
    assert cls.call_count == 2
    assert cdp1.stop.call_count == 1
    assert r2["browser_warm_reused"] is False


def test_render_cache_hits_and_respects_max_chars_and_ttl(monkeypatch):
    monkeypatch.setenv("ARGO_BROWSER_CACHE_TTL_S", "30")
    long_text = "word " * 100
    cdp = _make_fake_cdp(url="https://doc.example/", text=long_text)
    with patch("chrome_cdp.ChromeCDP", return_value=cdp) as cls:
        short1 = fetch_browser.browser_fetch("https://doc.example/", max_chars=20)
        short2 = fetch_browser.browser_fetch("https://doc.example/", max_chars=20)
        full = fetch_browser.browser_fetch("https://doc.example/", max_chars=0)
    assert cls.call_count == 1
    assert short1["length"] == 20 and "browser_cached" not in short1
    assert short2["length"] == 20 and short2["browser_cached"] is True
    assert full["length"] == len(long_text) and full["browser_warm_reused"] is True
    assert cdp.navigate.call_count == 2

    monkeypatch.setenv("ARGO_BROWSER_CACHE_TTL_S", "0")
    with patch("chrome_cdp.ChromeCDP", return_value=cdp):
        uncached = fetch_browser.browser_fetch("https://doc.example/", max_chars=20)
    assert "browser_cached" not in uncached


def test_auth_and_actions_bypass_pool_and_cache(monkeypatch):
    monkeypatch.setenv("ARGO_BROWSER_CACHE_TTL_S", "30")
    cdp = _make_fake_cdp(url="https://priv.example/", text="Secret content")
    with patch("chrome_cdp.ChromeCDP", return_value=cdp) as cls:
        fetch_browser.browser_fetch("https://priv.example/", actions=[{"scroll": 1}])
        fetch_browser.browser_fetch("https://priv.example/", auth_profile="/tmp/fake-profile")
        fetch_browser.browser_fetch("https://priv.example/")
    assert cls.call_count == 3
    assert cdp.stop.call_count == 2


def test_anonymous_block_contract_and_no_cache(monkeypatch):
    monkeypatch.setenv("ARGO_BROWSER_CACHE_TTL_S", "30")
    verify_cdp = _make_fake_cdp(
        url="https://gated.example/check",
        title="Security Check",
        text="Please verify you are human to continue.",
    )
    with patch("chrome_cdp.ChromeCDP", return_value=verify_cdp):
        r1 = fetch_browser.browser_fetch("https://gated.example/check")
        r2 = fetch_browser.browser_fetch("https://gated.example/check")
    assert r1["success"] is False
    assert r1["blocked_reason"] == engine_states.PAGE_AUTH_SECURITY_VERIFY
    assert r1["auth_state"] == engine_states.PAGE_AUTH_SECURITY_VERIFY
    assert r1["retryable"] is False
    assert r1["handoff_required"] is True
    assert r1["cache_eligible"] is False
    assert "login_state_used" not in r1
    assert "browser_cached" not in r2
    assert verify_cdp.navigate.call_count == 2


def test_anonymous_long_article_not_falsely_blocked_by_login_phrase():
    article = ("Technical content paragraph. " * 40) + "\nSign in to view comments."
    cdp = _make_fake_cdp(url="https://blog.example/post", title="Deep Dive", text=article)
    with patch("chrome_cdp.ChromeCDP", return_value=cdp):
        res = fetch_browser.browser_fetch("https://blog.example/post")
    assert res["success"] is True
    assert "handoff_required" not in res
    assert "blocked_reason" not in res


def test_anonymous_login_url_always_blocked_even_with_long_body():
    body = "Welcome back! " * 80
    cdp = _make_fake_cdp(url="https://app.example/login?next=/home", title="Login", text=body)
    with patch("chrome_cdp.ChromeCDP", return_value=cdp):
        res = fetch_browser.browser_fetch("https://app.example/login?next=/home")
    assert res["success"] is False
    assert res["blocked_reason"] == engine_states.PAGE_AUTH_SIGNED_OUT
    assert res["handoff_required"] is True


def test_blood_backend_applies_unified_block_contract_and_skips_cache(monkeypatch):
    monkeypatch.setenv("ARGO_BROWSER_CACHE_TTL_S", "30")
    blocked_payload = {
        "url": "https://cf.example/challenge",
        "content": "Please verify you are human.",
        "html": "<html><title>Verify</title></html>",
        "title": "Verify",
        "length": 27,
        "success": True,
        "error": None,
        "fetch_method": engine_states.FETCH_BLOOD,
    }
    with (
        patch.object(fetch_blood, "blood_enabled", return_value=True),
        patch.object(fetch_blood, "blood_fetch", return_value=blocked_payload) as bf,
    ):
        r1 = fetch_browser.browser_fetch("https://cf.example/challenge")
        r2 = fetch_browser.browser_fetch("https://cf.example/challenge")
    assert r1["success"] is False
    assert r1["fetch_method"] == engine_states.FETCH_BLOOD
    assert r1["handoff_required"] is True
    assert r1["retryable"] is False
    assert "browser_cached" not in r2
    assert bf.call_count == 2


def test_concurrent_calls_never_share_same_cdp_instance():
    barrier = threading.Barrier(2, timeout=2.0)
    active_ids: list[int] = []
    lock = threading.Lock()
    counter = 0

    class _FakeCDP:
        def __init__(self, **_kw):
            nonlocal counter
            with lock:
                counter += 1
                self.cid = counter

        def navigate(self, _url, **_kw):
            with lock:
                active_ids.append(self.cid)
            barrier.wait()

        def get_html(self):
            return "<html>ok</html>"

        def get_text(self):
            return "ok"

        def get_title(self):
            return "t"

        def get_url(self):
            return "https://example.com"

        def stop(self):
            pass

    results: list[dict] = []
    with patch("chrome_cdp.ChromeCDP", _FakeCDP):
        t1 = threading.Thread(target=lambda: results.append(fetch_browser.browser_fetch("https://one.example/")))
        t2 = threading.Thread(target=lambda: results.append(fetch_browser.browser_fetch("https://two.example/")))
        t1.start(); t2.start()
        t1.join(timeout=5); t2.join(timeout=5)
    assert len(results) == 2 and all(r["success"] for r in results)
    assert len(set(active_ids)) == 2


def test_include_html_false_skips_dom_fetch_and_isolates_cache_key(monkeypatch):
    monkeypatch.setenv("ARGO_BROWSER_CACHE_TTL_S", "30")
    cdp = _make_fake_cdp(url="https://lean.example/", text="Body only.", title="Lean")
    with patch("chrome_cdp.ChromeCDP", return_value=cdp):
        lean1 = fetch_browser.browser_fetch("https://lean.example/", include_html=False)
        lean2 = fetch_browser.browser_fetch("https://lean.example/", include_html=False)
        full = fetch_browser.browser_fetch("https://lean.example/", include_html=True)
    assert lean1["success"] is True and lean1["html"] == "" and lean1["content"] == "Body only."
    assert cdp.get_html.call_count == 1
    assert lean2["browser_cached"] is True and lean2["html"] == ""
    assert "browser_cached" not in full and "<html>" in full["html"]


def test_include_html_false_strips_html_from_blood_backend():
    payload = {
        "url": "https://lean.example/",
        "content": "Markdown body.",
        "html": "<html><body><p>Markdown body.</p></body></html>",
        "title": "Lean",
        "length": 14,
        "success": True,
        "error": None,
        "fetch_method": engine_states.FETCH_BLOOD,
    }
    with (
        patch.object(fetch_blood, "blood_enabled", return_value=True),
        patch.object(fetch_blood, "blood_fetch", return_value=payload),
    ):
        res = fetch_browser.browser_fetch("https://lean.example/", include_html=False)
    assert res["success"] is True
    assert res["html"] == ""
    assert res["content"] == "Markdown body."



def test_warm_pool_reused_dead_instance_retries_fresh():
    """暖池复用实例在空闲期死掉时，本次抓取换全新实例重试一次，不再直接判失败。

    2026-12-28 实测：第一次成功把 cdp1 放进暖池，第二次复用 cdp1 时 navigate 抛
    RuntimeError（Chrome 崩溃/被杀/OOM 的典型形态），旧实现直接返回 success=False
    且不再尝试全新实例——一次死实例把本可成功的抓取判成失败。
    """
    cdp1 = _make_fake_cdp(url="https://a.example/")
    cdp2 = _make_fake_cdp(url="https://b.example/", text="Recovered")
    with patch("chrome_cdp.ChromeCDP", side_effect=[cdp1, cdp2]) as cls:
        r1 = fetch_browser.browser_fetch("https://a.example/")
        cdp1.navigate.side_effect = RuntimeError("browser closed")
        r2 = fetch_browser.browser_fetch("https://b.example/")
    assert r1["success"] is True and r1["browser_warm_reused"] is False
    assert r2["success"] is True and "Recovered" in r2["content"]
    assert r2["browser_warm_reused"] is False
    assert cls.call_count == 2
    assert cdp1.stop.call_count == 1
