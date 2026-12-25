#!/usr/bin/env python3
"""
test_fetch_keenable.py — Keenable 云端抓取层（fetch_keenable.py）单元测试与主链集成测试。

覆盖 POST /v1/fetch（有 Key）与 POST /v1/fetch/public（无 Key）：
  - 开关：ARGO_FETCH_KEENABLE 默认开启，设 0/false/no 关闭。
  - Keyed 优先：ARGO_KEENABLE_API_KEY > KEENABLE_API_KEY，带 X-API-Key 不带 X-Keenable-Title。
  - Keyless 兜底：无 Key 走 /v1/fetch/public，带 X-Keenable-Title: Argo 不带 X-API-Key。
  - max_chars：正数下发 content.max_chars 并截断交付；0 时不下发 cap。
  - 错误传播：item.error、HTTP 429/402、空正文、非 JSON、缺少 results[0] 均返回 success=False 与明确 error。
  - fetch_v3 集成：L1 车道可胜出短路浏览器，失败时自动降级，need_html 或关闭开关时跳过。
"""

from __future__ import annotations

import io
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

import fetch_keenable  # noqa: E402
import fetch_v3  # noqa: E402

pytestmark = pytest.mark.usefixtures("allow_fake_hosts")

_URL = "https://docs.example.com/guide"


def _isolate_envfile(monkeypatch):
    import engine_env
    monkeypatch.setattr(engine_env, "_envfile_paths", lambda: [Path("/nonexistent/argo/env")])


def _fake_open_url(payload, captured=None):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return raw

    def _open(req, timeout=None):
        if captured is not None:
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in (req.headers or {}).items()}
            captured["data"] = json.loads(req.data.decode("utf-8"))
            captured["timeout"] = timeout
        return _Resp()

    return _open


def _http_error(code: int, body: dict):
    return urllib.error.HTTPError(
        "https://api.keenable.ai/v1/fetch",
        code,
        "err",
        hdrs=None,  # type: ignore[arg-type]
        fp=io.BytesIO(json.dumps(body).encode("utf-8")),
    )


def test_enabled_default_on_and_env_off(monkeypatch):
    monkeypatch.delenv("ARGO_FETCH_KEENABLE", raising=False)
    assert fetch_keenable.enabled() is True
    for val in ("0", "false", "False", "no", "off"):
        monkeypatch.setenv("ARGO_FETCH_KEENABLE", val)
        assert fetch_keenable.enabled() is False


def test_fetch_keyless_uses_public_endpoint_and_title_header(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.delenv("ARGO_KEENABLE_API_KEY", raising=False)
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    captured = {}
    body = {
        "results": [{
            "url": _URL,
            "title": "Example Guide",
            "content": "# Guide\n\n" + "Detailed content. " * 20,
            "truncated": False,
            "total_chars": 369,
        }]
    }
    monkeypatch.setattr(fetch_keenable, "open_url", _fake_open_url(body, captured))
    out = fetch_keenable.fetch(_URL, max_chars=120)
    assert out["success"] is True
    assert out["fetch_method"] == "keenable"
    assert out["title"] == "Example Guide"
    assert out["keenable_keyless"] is True
    assert out["keenable_total_chars"] == 369
    assert len(out["content"]) == 120
    assert captured["url"] == fetch_keenable.KEENABLE_FETCH_PUBLIC_URL
    assert captured["headers"].get("x-keenable-title") == "Argo"
    assert "x-api-key" not in captured["headers"]
    assert captured["data"] == {"urls": [_URL], "content": {"max_chars": 120}}


def test_fetch_keyed_prefers_argo_key_over_standard_key(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setenv("ARGO_KEENABLE_API_KEY", "keen_argo_primary")
    monkeypatch.setenv("KEENABLE_API_KEY", "keen_fallback")
    captured = {}
    body = {"results": [{"url": _URL, "title": "T", "content": "x" * 200, "truncated": True}]}
    monkeypatch.setattr(fetch_keenable, "open_url", _fake_open_url(body, captured))
    out = fetch_keenable.fetch(_URL, max_chars=0)
    assert out["success"] is True
    assert out["keenable_truncated"] is True
    assert "keenable_keyless" not in out
    assert captured["url"] == fetch_keenable.KEENABLE_FETCH_URL
    assert captured["headers"].get("x-api-key") == "keen_argo_primary"
    assert "x-keenable-title" not in captured["headers"]
    assert captured["data"] == {"urls": [_URL]}


def test_fetch_item_error_returns_failure(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setenv("KEENABLE_API_KEY", "keen_std")
    body = {
        "results": [{
            "url": _URL,
            "error": {"status": 422, "code": "target_paywalled", "message": "Paywall detected"},
        }]
    }
    monkeypatch.setattr(fetch_keenable, "open_url", _fake_open_url(body))
    out = fetch_keenable.fetch(_URL)
    assert out["success"] is False
    assert out["fetch_method"] == "keenable"
    assert "422" in out["error"]
    assert "target_paywalled" in out["error"]


def test_fetch_http_error_propagates_code_and_message(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setenv("ARGO_KEENABLE_API_KEY", "keen_std")

    def _fail(req, timeout=None):
        raise _http_error(402, {"error": {"code": "insufficient_credits", "message": "Top up required"}})

    monkeypatch.setattr(fetch_keenable, "open_url", _fail)
    out = fetch_keenable.fetch(_URL)
    assert out["success"] is False
    assert "HTTP 402" in out["error"]
    assert "insufficient_credits" in out["error"]


def test_fetch_empty_and_malformed_responses(monkeypatch):
    _isolate_envfile(monkeypatch)
    monkeypatch.setattr(fetch_keenable, "open_url", _fake_open_url(b"not-json"))
    assert fetch_keenable.fetch(_URL)["error"] == "keenable: 响应非 JSON"

    monkeypatch.setattr(fetch_keenable, "open_url", _fake_open_url({"results": []}))
    assert fetch_keenable.fetch(_URL)["error"] == "keenable: 响应缺少 results[0]"

    monkeypatch.setattr(fetch_keenable, "open_url", _fake_open_url({"results": [{"url": _URL, "content": "   "}]}))
    assert fetch_keenable.fetch(_URL)["error"] == "keenable empty content"


def test_fetch_v3_registers_keenable_l1_lane():
    import engine_states
    import fetch_lane_planner

    assert engine_states.FETCH_KEENABLE == "keenable"
    assert "keenable" in engine_states.FETCH_METHODS_ALL
    assert "keenable" in engine_states.MARKDOWN_FETCH_METHODS
    assert "keenable" in fetch_lane_planner._VALID_REMEMBERED_LANES
    assert any(name == "keenable" and tier == 1 for name, tier, _c, _m in fetch_lane_planner._LANE_DECLS)


def test_fetch_v3_keenable_short_circuits_browser(monkeypatch):
    monkeypatch.setenv("ARGO_FETCH_KEENABLE", "1")
    monkeypatch.setenv("ARGO_FETCH_JINA", "0")
    monkeypatch.setenv("ARGO_FETCH_CONTEXTDEV", "0")
    monkeypatch.setenv("ARGO_FETCH_TLS_SPOOF", "0")
    monkeypatch.setenv("ARGO_FETCH_MOBILE_BRANCH", "0")
    monkeypatch.setattr(fetch_v3, "_http_fetch", lambda *a, **k: {
        "url": _URL, "content": "", "html": "<html><div id='root'></div><script></script></html>",
        "title": "", "length": 0, "success": True, "error": None, "fetch_method": "http",
    })
    monkeypatch.setattr(fetch_keenable, "fetch", lambda url, max_chars=8000, timeout=None: {
        "url": url, "content": "# Rendered\n\n" + "Full article body. " * 20,
        "html": "", "title": "Rendered", "length": 391,
        "success": True, "error": None, "fetch_method": "keenable",
    })
    browser_called = []
    monkeypatch.setattr(fetch_v3, "_browser_fetch", lambda *a, **k: browser_called.append(1) or {
        "url": _URL, "content": "browser", "html": "", "title": "", "length": 7,
        "success": True, "error": None, "fetch_method": "browser",
    })
    monkeypatch.setattr("robots_guard.robots_blocked", lambda *a, **k: False)
    res = fetch_v3.fetch_v3(_URL, max_chars=1000, timeout=8.0, use_browser_fallback=True, skip_cache=True)
    assert res["success"] is True
    assert res["fetch_method"] == "keenable"
    assert browser_called == []


def test_order_l1_lanes_prefers_local_then_keyed_then_keyless():
    import fetch_lane_planner

    names = ("mobile", "tls_spoof", "keenable", "jina", "contextdev", "tinyfish", "browser")
    specs = fetch_lane_planner.build_lane_specs(
        {n: True for n in names},
        {n: (lambda: None) for n in names},
        lambda r: bool(r.get("success")),
    )

    # 无 Key：本地零成本 -> keenable(5/5) -> jina(1/5) -> contextdev(0/5)
    no_key = [n for n, _fn in fetch_lane_planner.order_l1_lanes(specs)]
    assert no_key == ["mobile", "tls_spoof", "keenable", "jina", "contextdev"]

    # 仅 jina 有 Key：jina 升到自有配额档，排在无 Key 的 keenable/contextdev 之前
    only_jina = [
        n for n, _fn in fetch_lane_planner.order_l1_lanes(
            specs, keyed_by_lane={"jina": True, "keenable": False, "contextdev": False}
        )
    ]
    assert only_jina == ["mobile", "tls_spoof", "jina", "keenable", "contextdev"]

    # 跳过历史记忆车道与 mobile
    filtered = [
        n for n, _fn in fetch_lane_planner.order_l1_lanes(
            specs,
            keyed_by_lane={"contextdev": True},
            skip_lane="jina",
            skip_mobile=True,
        )
    ]
    assert filtered == ["tls_spoof", "contextdev", "keenable"]


def test_general_free_fallback_orders_keenable_before_weaker_free_sources():
    import engine_policy

    chain = engine_policy.GENERAL_FREE_FALLBACK
    assert chain.index("keenable_free") < chain.index("tavily_free")
    assert chain.index("tavily_free") < chain.index("contextdev")
    assert chain.index("contextdev") < chain.index("parallel_free")


def test_youtube_oembed_failure_falls_back_to_keenable(monkeypatch):
    import fetch_early
    import video_fetch

    yt_url = "https://youtube.com/watch?v=k5Fh-UgTuCo"
    monkeypatch.setenv("ARGO_FETCH_KEENABLE", "1")
    monkeypatch.setattr(video_fetch, "fetch_video", lambda u, max_chars=8000, timeout=8.0: {
        "url": u, "title": "", "content": "", "html": "", "length": 0,
        "success": False, "content_ok": False, "error": "oembed timeout",
        "fetch_method": "youtube_oembed",
    })
    monkeypatch.setattr(fetch_keenable, "fetch", lambda u, max_chars=8000, timeout=None: {
        "url": u, "title": "Stanford CME295", "content": "Video description and chapters...",
        "html": "", "length": 33, "success": True, "error": None, "fetch_method": "keenable",
    })
    out = fetch_early.try_early_fetch(
        yt_url, max_chars=1000, timeout=8.0,
        deadline_s=0.0, need_html=False, actions=None, force_browser=False, use_browser_fallback=True,
    )
    assert out is not None
    assert out["success"] is True
    assert out["fetch_method"] == "keenable"
    assert out["video_fallback_from"] == "youtube_oembed"
    assert out["page_type"] == "video"


def test_youtube_oembed_with_transcript_skips_keenable(monkeypatch):
    import fetch_early
    import video_fetch

    yt_url = "https://youtube.com/watch?v=k5Fh-UgTuCo"
    monkeypatch.setenv("ARGO_FETCH_KEENABLE", "1")
    monkeypatch.setattr(video_fetch, "fetch_video", lambda u, max_chars=8000, timeout=8.0: {
        "url": u, "title": "OK Video", "content": "Transcript text", "html": "", "length": 15,
        "success": True, "content_ok": True, "error": None, "fetch_method": "youtube_oembed",
    })
    called = []
    monkeypatch.setattr(fetch_keenable, "fetch", lambda *a, **k: called.append(1))
    out = fetch_early.try_early_fetch(
        yt_url, max_chars=1000, timeout=8.0,
        deadline_s=0.0, need_html=False, actions=None, force_browser=False, use_browser_fallback=True,
    )
    assert out is not None
    assert out["fetch_method"] == "youtube_oembed"
    assert called == []


_YT_URL = "https://youtube.com/watch?v=k5Fh-UgTuCo"
# 过质量门所需：len > 80 且 quality_score > 0.25（有效词数、文本密度、句式结构三项都吃到）
_TRANSCRIPT = "Chapter one introduces the topic and sets the stage for the discussion that follows. " * 12


def _youtube_fallback_env(monkeypatch, keenable_content):
    """youtube_oembed 无字幕失败 + Keenable 回包由 keenable_content 指定；返回记录回退调用的列表。"""
    import video_fetch
    monkeypatch.setenv("ARGO_FETCH_KEENABLE", "1")
    monkeypatch.setattr(video_fetch, "fetch_video", lambda u, max_chars=8000, timeout=8.0: {
        "url": u, "title": "Video", "content": "", "html": "", "length": 0,
        "success": False, "content_ok": False, "error": "no captions", "fetch_method": "youtube_oembed",
    })
    calls = []

    def fake_fetch(u, max_chars=8000, timeout=None):
        calls.append(timeout)
        return {"url": u, "title": "Video", "content": keenable_content, "html": "", "length": len(keenable_content),
                "success": True, "error": None, "fetch_method": "keenable"}

    monkeypatch.setattr(fetch_keenable, "fetch", fake_fetch)
    return calls


def test_youtube_fallback_keeps_video_labels_after_quality_assessment(monkeypatch):
    """生产链会注入 fetch_quality._assess_quality：它按域名把 page_type/source_type 改判成 unknown，
    所以视频标签必须在评估之后写回（此前写在前面，--video 抓取结果的类型标签被抹掉）。"""
    import fetch_early
    from fetch_quality import _assess_quality
    _youtube_fallback_env(monkeypatch, _TRANSCRIPT)
    out = fetch_early.try_early_fetch(
        _YT_URL, max_chars=4000, timeout=8.0, deadline_s=0.0, need_html=False,
        actions=None, force_browser=False, use_browser_fallback=True, assess_quality=_assess_quality,
    )
    assert out["fetch_method"] == "keenable" and out["success"] is True and out["content_ok"] is True
    assert (out["page_type"], out["source_type"]) == ("video", "video"), out.get("page_type")
    assert out["video_fallback_from"] == "youtube_oembed"


def test_youtube_fallback_rejects_stub_and_keeps_oembed_result(monkeypatch):
    """Keenable 回来的是挑战页短桩（content_ok=False）：不得丢弃原 youtube_oembed 结果去采纳它。"""
    import fetch_early
    from fetch_quality import _assess_quality
    _youtube_fallback_env(monkeypatch, "Just a moment...")
    out = fetch_early.try_early_fetch(
        _YT_URL, max_chars=4000, timeout=8.0, deadline_s=0.0, need_html=False,
        actions=None, force_browser=False, use_browser_fallback=True, assess_quality=_assess_quality,
    )
    assert out is not None
    assert out["fetch_method"] == "youtube_oembed", "短桩不该被当成成功回退"
    assert out["success"] is False
    assert "video_fallback_from" not in out


def test_youtube_fallback_not_started_after_deadline_exhausted(monkeypatch):
    """总预算已被 oembed 耗尽时不再追加云端抓取（与公众号通道同规）。

    测试域的 clock 是虚拟时钟（clock_bridge → tests/_measure.py），真实 time.sleep
    推不动它；这里直接驱动 fetch_early.clock，不依赖真实等待。
    """
    import fetch_early
    import video_fetch
    monkeypatch.setenv("ARGO_FETCH_KEENABLE", "1")
    called = _youtube_fallback_env(monkeypatch, _TRANSCRIPT)

    # 夹具装好后再换成耗尽预算的版本：oembed 自己就把 0.05s 总预算用光
    now = {"t": 1000.0}
    monkeypatch.setattr(fetch_early, "clock", lambda: now["t"])

    def slow_video(u, max_chars=8000, timeout=8.0):
        now["t"] += 0.2
        return {"url": u, "title": "Video", "content": "", "html": "", "length": 0,
                "success": False, "content_ok": False, "error": "no captions", "fetch_method": "youtube_oembed"}

    monkeypatch.setattr(video_fetch, "fetch_video", slow_video)
    out = fetch_early.try_early_fetch(
        _YT_URL, max_chars=4000, timeout=8.0, deadline_s=0.05, need_html=False,
        actions=None, force_browser=False, use_browser_fallback=True,
    )
    assert called == [], f"预算耗尽后仍发起了 Keenable 回退: {called}"
    assert out["fetch_method"] == "youtube_oembed"


def test_fetch_item_error_as_string_is_propagated():
    """上游把 item.error 写成字符串时不能丢弃后误报 empty content。"""
    import fetch_keenable

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    payload = json.dumps({"results": [{"url": "https://e.org/a", "content": "", "error": "target timeout"}]}).encode("utf-8")
    monkey = pytest.MonkeyPatch()
    try:
        monkey.setattr(fetch_keenable, "_opener", lambda req, timeout=None: _Resp(payload))
        out = fetch_keenable.fetch("https://e.org/a")
    finally:
        monkey.undo()
    assert out["success"] is False
    assert "target timeout" in out["error"], out["error"]


def test_keenable_402_insufficient_credits_is_quota_exhausted():
    """额度耗尽是计费态：归 quota-exhausted、不重试、归因到 quota_exhausted。"""
    import engine_failure
    import engine_states
    import retry_policy
    msg = "keenable_free HTTP 402: insufficient_credits: Top up required"
    assert retry_policy.classify_error_status(msg) == engine_states.OUTCOME_QUOTA_EXHAUSTED
    assert retry_policy.is_retryable_failure([{"error": msg}]) is False
    assert retry_policy.classify_error_status("keenable HTTP 402: Payment Required") == engine_states.OUTCOME_QUOTA_EXHAUSTED
    assert engine_failure.classify(status_code=402, output="insufficient_credits: Top up required")["category"] == engine_failure.QUOTA_EXHAUSTED


def test_rate_limit_match_uses_word_boundary():
    """限流判据此前是裸子串 "rate"：generate / rating 都会误中；Cloudflare 52x 应归瞬时态。"""
    import engine_states
    import retry_policy
    classify = retry_policy.classify_error_status
    assert classify("keenable_free HTTP 520: failed to generate response") == engine_states.OUTCOME_TIMEOUT
    assert classify("keenable_free HTTP 524: origin timeout") == engine_states.OUTCOME_TIMEOUT
    assert classify("exa query rejected: content rating too high") == engine_states.OUTCOME_ERROR
    assert classify("bocha operate failed") == engine_states.OUTCOME_ERROR
    for real in ("brave HTTP 429: Rate limit exceeded", "tavily rate-limited, retry later", "parallel ratelimit", "xhs rate_limit cooldown"):
        assert classify(real) == engine_states.OUTCOME_RATE_LIMITED, real


def test_general_fallback_pool_includes_keenable_free():
    from config import load_config
    from source_selection import GENERAL_COVERAGE, GENERAL_PRIORS

    pool = (load_config().get("general_fallback") or {}).get("engines") or []
    assert "keenable_free" in pool
    assert "keenable_free" in GENERAL_PRIORS
    assert GENERAL_COVERAGE["keenable_free"] >= 5.0


def test_fetch_http_error_official_flat_body(monkeypatch):
    """官方错误体 error 为字符串、code/message 在顶层时必须提取 code + message，而非截断原始 JSON。"""
    _isolate_envfile(monkeypatch)
    monkeypatch.setenv("ARGO_KEENABLE_API_KEY", "keen_std")

    def _fail(req, timeout=None):
        raise _http_error(400, {
            "error": "Bad request",
            "message": "Unknown parameter(s): bogus_param",
            "code": "unknown_parameter",
        })

    monkeypatch.setattr(fetch_keenable, "open_url", _fail)
    out = fetch_keenable.fetch(_URL)
    assert out["success"] is False
    assert "unknown_parameter: Unknown parameter(s): bogus_param" in out["error"]
    assert '"error":' not in out["error"]


def test_keyless_search_error_detail_official_flat_and_nested():
    from engines_builders_keyless import _keenable_error_detail

    flat = json.dumps({
        "error": "Invalid parameter",
        "message": 'Invalid site value "bad/host"',
        "code": "invalid_parameter",
    })
    assert _keenable_error_detail(flat) == 'invalid_parameter: Invalid site value "bad/host"'
    nested = json.dumps({"error": {"code": "rate_limit_exceeded", "message": "slow down"}})
    assert _keenable_error_detail(nested) == "rate_limit_exceeded: slow down"
    assert len(_keenable_error_detail(json.dumps({"message": "x" * 500}))) <= 200
