#!/usr/bin/env python3
"""DeepSeek Search API 三模态统一构建器、操作符编译、错误归因与路由契约测试。"""
from __future__ import annotations

import base64
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import budget  # noqa: E402
import engine_failure  # noqa: E402
import engine_states  # noqa: E402
import engines_builders_deepseek as ds  # noqa: E402
import intent_router  # noqa: E402
import plan  # noqa: E402
import query_operators  # noqa: E402
import retry_policy  # noqa: E402
import time_utils  # noqa: E402
from search_outcome import is_search_outcome  # noqa: E402


def _text_item(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "rerank_score": 2.4,
        "title": "DeepSeek V4 模型发布",
        "url": "https://api-docs.deepseek.com/zh-cn/news/news260424/",
        "snippet": "DeepSeek V4 预览版正式上线并开源。",
        "summary": "DeepSeek 发布了 V4 模型，拥有百万字超长上下文与工具调用能力，适合 Agent 工作流。" * 8,
        "content": "# DeepSeek V4\n\n完整正文内容……",
        "site_name": "DeepSeek",
        "site_icon": "https://cdn.deepseek.com/site-icons/deepseek.com",
        "date": "2026-04-24T00:00:00+08:00",
        "authority": 3,
    }
    base.update(overrides)
    return base


def _image_item(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "image": {
            "originurl": "https://img.example.com/poster-origin.png",
            "image_alt": "DeepSeek V4 发布海报",
            "url": "https://search-image.deepseeksvc.com/image/temp-token",
            "thumbnail_url": "https://search-image.deepseeksvc.com/image/thumb-token",
        },
        "rerank_score": 2.1,
        "title": "DeepSeek V4 发布海报",
        "url": "https://example.com/posters/deepseek-v4",
        "snippet": "DeepSeek V4 发布海报短摘要。",
        "summary": "DeepSeek V4 发布海报长摘要，包含模型亮点与发布日期。" * 6,
        "content": [
            {"type": "text", "text": "DeepSeek V4 现已正式上线。"},
            {"type": "image", "img_url": "https://img.example.com/poster-origin.png", "img_alt": "发布海报"},
            {"type": "text", "text": "详情见官方公告。"},
        ],
        "site_name": "Example News",
        "site_icon": "https://example.com/favicon.ico",
        "date": "2026-06-01T08:00:00+08:00",
        "authority": 2,
    }
    base.update(overrides)
    return base


def test_compile_provider_params_deepseek_all_operators():
    clean, ops = query_operators.parse_query_operators(
        'DeepSeek "百万上下文" site:github.com OR site:huggingface.co -site:csdn.net lang:zh,en after:2025 before:2026-06-01 -广告 -"release notes"'
    )
    compiled = query_operators.compile_provider_params(
        "deepseek_search",
        clean,
        operators=ops,
    )
    q = compiled["query"]
    assert '"百万上下文"' in q
    assert "site:github.com OR site:huggingface.co" in q
    assert "-site:csdn.net" in q
    assert "lang:zh,en" in q
    assert "after:2025-01-01" in q
    assert "before:2026-06-01" in q
    assert "-广告" in q
    assert '-"release notes"' in q


def test_compile_provider_params_deepseek_no_duplicate_operators():
    compiled = query_operators.compile_provider_params(
        "deepseek_search",
        "DeepSeek site:github.com lang:zh after:2026-01-01",
        operators={"sites": ["github.com"], "langs": ["zh"], "after": "2026-01-01"},
        since="2026-01-01",
    )
    assert compiled == {}


def test_text_builder_full_fields_and_operators(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_post(engine: str, body: dict[str, Any], timeout: float):
        captured["engine"] = engine
        captured["body"] = body
        captured["timeout"] = timeout
        return {"type": "text", "results": [_text_item(), _text_item(authority=-1, rerank_score=0.9, url="https://example.com/2")]}, ""

    monkeypatch.setattr(ds, "_post_deepseek", fake_post)
    handler = ds._build_deepseek_search_engine({"_name": "deepseek_search", "timeout": 12})
    rows = handler(
        "DeepSeek V4",
        n=80,
        depth="fast",
        operators={"sites": ["api-docs.deepseek.com"], "exclude_terms": ["release notes"], "langs": ["zh"]},
        since="2026-04-01",
        ori_question="DeepSeek V4 是什么时候发布的？",
        engine_params={"localization": "223.5.5.5"},
    )
    assert captured["body"]["type"] == "text"
    assert captured["body"]["count"] == 50  # clamped to API upper bound
    assert captured["body"]["need_content"] is False
    assert captured["body"]["ori_question"] == "DeepSeek V4 是什么时候发布的？"
    assert captured["body"]["localization"] == "223.5.5.5"
    assert "site:api-docs.deepseek.com" in captured["body"]["query"]
    assert '-"release notes"' in captured["body"]["query"]
    assert "lang:zh" in captured["body"]["query"]
    assert "after:2026-04-01" in captured["body"]["query"]

    assert len(rows) == 2
    assert rows[0]["summary"].startswith("DeepSeek 发布了 V4 模型")
    assert rows[0]["upstream_authority"] == 3
    assert rows[0]["upstream_score"] == pytest.approx(2.4)
    assert rows[0]["score"] == pytest.approx(0.8)
    assert rows[0]["published_at"] == "2026-04-24T00:00:00+08:00"
    assert rows[0]["metadata"]["site_name"] == "DeepSeek"
    assert "raw_content" not in rows[0]
    # authority == -1 表示未知，不写进 upstream_authority，避免干扰下游映射
    assert "upstream_authority" not in rows[1]


def test_text_builder_need_content_deep_and_explicit_override(monkeypatch):
    bodies: list[dict[str, Any]] = []

    def fake_post(engine: str, body: dict[str, Any], timeout: float):
        bodies.append(body)
        return {
            "type": "text",
            "results": [
                _text_item(content="# 正文标题\n\n第一段完整内容。"),
                _text_item(url="https://example.com/empty", content=""),
            ],
        }, ""

    monkeypatch.setattr(ds, "_post_deepseek", fake_post)
    handler = ds._build_deepseek_search_engine({"_name": "deepseek_search", "timeout": 12})

    rows_deep = handler("DeepSeek V4", n=2, depth="deep")
    assert bodies[-1]["need_content"] is True
    assert rows_deep[0]["raw_content"] == "# 正文标题\n\n第一段完整内容。"
    assert rows_deep[0]["raw_content_status"] == "ok"
    # 空正文不得伪造 raw_content_status="ok"
    assert "raw_content" not in rows_deep[1]
    assert "raw_content_status" not in rows_deep[1]

    # 显式 need_content=false 必须压过 depth=deep
    rows_off = handler("DeepSeek V4", n=2, depth="deep", engine_params={"need_content": "false"})
    assert bodies[-1]["need_content"] is False
    assert "raw_content" not in rows_off[0]

    # 非法布尔值必须 fail-fast 报错，不得静默回退
    bad = handler("DeepSeek V4", n=2, engine_params={"need_content": "maybe"})
    assert is_search_outcome(bad)
    assert bad["errors"] and "need_content" in bad["errors"][0]["error"]


def test_image_builder_maps_fields_and_forbids_image_param(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_post(engine: str, body: dict[str, Any], timeout: float):
        captured["body"] = body
        return {
            "type": "text_to_image",
            "results": [
                _image_item(),
                _image_item(
                    url="https://example.com/fallback",
                    image={"originurl": "https://img.example.com/only-origin.jpg", "image_alt": "回退图", "url": None, "thumbnail_url": None},
                ),
                _image_item(
                    url="https://example.com/noimg",
                    image={"originurl": "", "image_alt": "", "url": None, "thumbnail_url": None},
                ),
            ],
        }, ""

    monkeypatch.setattr(ds, "_post_deepseek", fake_post)
    handler = ds._build_deepseek_image_engine({"_name": "deepseek_image", "timeout": 15})
    rows = handler("DeepSeek V4 海报", n=5, engine_params={"need_content": True, "ori_question": "找 V4 发布海报"})

    assert captured["body"]["type"] == "text_to_image"
    assert "image" not in captured["body"]
    assert captured["body"]["need_content"] is True
    assert captured["body"]["ori_question"] == "找 V4 发布海报"

    assert len(rows) == 2
    assert rows[0]["url"] == "https://example.com/posters/deepseek-v4"
    assert rows[0]["image_url"] == "https://search-image.deepseeksvc.com/image/temp-token"
    assert rows[0]["image_url_preview"] == "https://search-image.deepseeksvc.com/image/thumb-token"
    assert rows[0]["metadata"]["origin_url"] == "https://img.example.com/poster-origin.png"
    assert rows[0]["metadata"]["image_url_ttl_days"] == 7
    assert rows[0]["summary"].startswith("DeepSeek V4 发布海报长摘要")
    assert "![发布海报](https://img.example.com/poster-origin.png)" in rows[0]["raw_content"]
    assert rows[0]["raw_content_status"] == "ok"
    assert rows[1]["image_url"] == "https://img.example.com/only-origin.jpg"


def test_visual_builder_url_inline_aux_and_region(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_post(engine: str, body: dict[str, Any], timeout: float):
        captured["body"] = body
        return {"type": "image_to_image", "results": [_image_item()]}, ""

    monkeypatch.setattr(ds, "_post_deepseek", fake_post)
    handler = ds._build_deepseek_visual_engine({"_name": "deepseek_visual", "timeout": 20})
    rows = handler(
        "https://api-docs.deepseek.com/img/poster.webp 同风格海报",
        n=3,
        engine_params={"region": "0.15,0.10,0.85,0.90"},
    )
    assert captured["body"]["type"] == "image_to_image"
    assert captured["body"]["query"] == "同风格海报"
    assert captured["body"]["image"] == {
        "url": "https://api-docs.deepseek.com/img/poster.webp",
        "region": {"x_min": 0.15, "y_min": 0.1, "x_max": 0.85, "y_max": 0.9},
    }
    assert len(rows) == 1
    assert rows[0]["image_url"] == "https://search-image.deepseeksvc.com/image/temp-token"


def test_visual_builder_local_base64_and_spaces_in_path(tmp_path, monkeypatch):
    img_path = tmp_path / "my poster.png"
    raw_bytes = b"\x89PNG\r\n\x1a\n" + b"\x01\x02\x03\x04" * 16
    img_path.write_bytes(raw_bytes)
    captured: dict[str, Any] = {}

    def fake_post(engine: str, body: dict[str, Any], timeout: float):
        captured["body"] = body
        return {"type": "image_to_image", "results": []}, ""

    monkeypatch.setattr(ds, "_post_deepseek", fake_post)
    handler = ds._build_deepseek_visual_engine({"_name": "deepseek_visual", "timeout": 20})
    rows = handler(str(img_path), n=2)
    assert rows == []
    assert "query" not in captured["body"]
    b64 = captured["body"]["image"]["base64"]
    assert not b64.startswith("data:")
    assert base64.b64decode(b64) == raw_bytes


def test_visual_builder_adversarial_inputs_fail_fast(tmp_path):
    handler = ds._build_deepseek_visual_engine({"_name": "deepseek_visual", "timeout": 20})

    # 1. URL 含 userinfo（官方文档明令禁止）
    res_userinfo = handler("https://user:secret@example.com/a.png")
    assert is_search_outcome(res_userinfo)
    assert "userinfo" in res_userinfo["errors"][0]["error"]

    # 2. URL 超过 8192 字符
    res_long = handler("https://example.com/" + "a" * 8200 + ".png")
    assert is_search_outcome(res_long)
    assert "8192" in res_long["errors"][0]["error"]

    # 3. 本地 BMP（DeepSeek 仅支持 JPEG/PNG/GIF/WebP）
    bmp_path = tmp_path / "sample.bmp"
    bmp_path.write_bytes(b"BM" + b"\x00" * 64)
    res_bmp = handler(str(bmp_path))
    assert is_search_outcome(res_bmp)
    assert "JPEG/PNG/GIF/WebP" in res_bmp["errors"][0]["error"]

    # 4. 非法 region（x_max <= x_min / 超界 / 布尔值 / 未知键）
    for bad_region in (
        "0.8,0.1,0.2,0.9",
        "0.0,0.0,1.5,1.0",
        {"x_min": 0.1, "x_max": 0.9, "bogus": 1},
        {"x_min": True, "x_max": 0.9},
    ):
        res_reg = handler("https://example.com/a.png", engine_params={"region": bad_region})
        assert is_search_outcome(res_reg), f"非法 region 未 fail-fast: {bad_region!r}"
        assert "region" in res_reg["errors"][0]["error"]

    # 5. 非图片输入的纯文本
    res_plain = handler("not a url or path")
    assert is_search_outcome(res_plain)
    assert "URL" in res_plain["errors"][0]["error"]


def test_error_classification_matches_deepseek_contract():
    # HTTP 400 Content Exists Risk → blocked（不重试、不驱动熔断）
    detail = ds._extract_error_detail(400, '{"error":{"message":"Content Exists Risk","type":"invalid_request_error","param":null,"code":"invalid_request_error"}}')
    assert "Content Exists Risk" in detail
    c_risk = engine_failure.classify(status_code=400, output=detail)
    assert c_risk["category"] == engine_states.FAILURE_BLOCKED
    assert retry_policy.is_retryable_failure([{"error": detail}]) is False

    # HTTP 402 → quota_exhausted（即使响应体极简也不退化成普通 error）
    c_402 = engine_failure.classify(status_code=402, output="Payment Required")
    assert c_402["category"] == engine_states.FAILURE_QUOTA_EXHAUSTED
    detail_402 = ds._extract_error_detail(402, "")
    assert retry_policy.is_retryable_failure([{"error": detail_402}]) is False

    # HTTP 408 / 429 / 503 / 504 → 可重试
    for code in (408, 429, 503, 504):
        d = ds._extract_error_detail(code, "")
        assert retry_policy.is_retryable_failure([{"error": d}]) is True


def test_intent_image_reverse_prioritizes_deepseek_visual_with_paid_policy(monkeypatch):
    engines_cfg = {
        "deepseek_visual": {"enabled": True, "explicit_only": True, "required_env": ["DEEPSEEK_API_KEY"]},
        "animetrace": {"enabled": True, "explicit_only": True},
        "tracemoe": {"enabled": True, "explicit_only": True},
    }
    monkeypatch.setenv("ARGO_PAID_SEARCH", "auto")
    res_auto = intent_router.resolve_intent(
        "image-reverse",
        mode="auto",
        get_engines_fn=lambda: engines_cfg,
        check_env_fn=lambda _e, _s: [],
        check_quota_fn=lambda _e, _m: True,
    )
    assert res_auto["engine"] == "deepseek_visual,animetrace"
    assert res_auto["degraded"] is False

    # mode=fast 或 ARGO_PAID_SEARCH=off 必须跳过付费 deepseek_visual，回落免费源
    res_fast = intent_router.resolve_intent(
        "image-reverse",
        mode="fast",
        get_engines_fn=lambda: engines_cfg,
        check_env_fn=lambda _e, _s: [],
        check_quota_fn=lambda _e, _m: True,
    )
    assert res_fast["engine"] == "animetrace,tracemoe"

    monkeypatch.setenv("ARGO_PAID_SEARCH", "off")
    res_off = intent_router.resolve_intent(
        "image-reverse",
        mode="auto",
        get_engines_fn=lambda: engines_cfg,
        check_env_fn=lambda _e, _s: [],
        check_quota_fn=lambda _e, _m: True,
    )
    assert res_off["engine"] == "animetrace,tracemoe"


def test_registration_plan_time_and_budget_contracts():
    assert "deepseek_visual" in plan.URL_INPUT_ENGINES
    assert "deepseek_visual" in plan.REVERSE_IMAGE_ENGINES
    for eng in ("deepseek_search", "deepseek_image", "deepseek_visual"):
        assert time_utils.is_time_capable(eng) is True
        assert eng in budget.DEFAULT_BUDGETS
        assert budget.DEFAULT_BUDGETS[eng]["currency"] == "CNY"


def test_dispatch_forwards_exclude_terms_and_isolates_cache_for_deepseek():
    import engine_dispatch

    seen_calls: list[dict[str, Any]] = []
    cache_keys: list[str] = []

    class FakeCache:
        def get_engine(self, q, eng, n, **kw):
            cache_keys.append(f"get:{eng}:{kw.get('op_sig', '')}")
            return None

        def set_engine(self, q, eng, n, rows, **kw):
            cache_keys.append(f"set:{eng}:{kw.get('op_sig', '')}")

    class FakeQuotaBatch:
        def add(self, eng, ok):
            pass

    def fake_engine_search(q, eng, **kw):
        seen_calls.append({"q": q, "eng": eng, **kw})
        return [{"title": "ok", "url": "https://example.com/ok", "snippet": "ok", "source": eng}]

    decision = {
        "operators": {"sites": [], "exclude_sites": [], "exclude_terms": ["release notes"], "langs": [], "country": None, "after": None, "before": None, "dropped": []},
        "ori_question": "DeepSeek V4 排除 release notes 的评价",
    }
    engine_dispatch.run_dispatch(
        query="DeepSeek V4",
        retrieval_query="DeepSeek V4",
        engines=["deepseek_search"],
        decision=decision,
        parallel=False,
        domain="general",
        mode="auto",
        depth="fast",
        max_results=3,
        timeout=10,
        net_timeout=10.0,
        skip_cache=False,
        cache=FakeCache(),
        breaker=None,
        since_iso=None,
        until_iso=None,
        t0=time.time(),
        engine_search=fake_engine_search,
        get_engines_fn=lambda: {"deepseek_search": {"timeout": 12}},
        get_execution_config_fn=lambda: {"retry_count": 0},
        missing_env_for=lambda _e: [],
        classify_outcome=engine_dispatch.classify_engine_outcome,
        quota_batch=FakeQuotaBatch(),
        note_quota_exhausted=lambda _e, _d: None,
        per_engine_budget_s=10.0,
        fast_budget_s=10.0,
        auto_budget_s=10.0,
        primary_grace_s=1.0,
    )
    assert len(seen_calls) == 1
    assert seen_calls[0]["operators"]["exclude_terms"] == ["release notes"]
    assert seen_calls[0]["ori_question"] == "DeepSeek V4 排除 release notes 的评价"
    assert any("not=release notes" in k for k in cache_keys)


def test_reverse_image_results_not_dropped_by_lexical_noise_gate():
    """回归：以图搜图输入为图片 URL 时，词面噪声门不得误杀视觉相似结果或回退通用文本源。"""
    import search_pipeline
    from types import SimpleNamespace

    visual_rows = [
        {
            "title": "DeepSeek open sources DeepInfer",
            "url": "https://siliconangle.com/2026/10/20/deepseek-open-sources-deepinfer/",
            "snippet": "Inference framework behind production services.",
            "summary": "Long summary about DeepInfer.",
            "image_url": "https://search-image.deepseeksvc.com/image/abc",
            "image_url_preview": "https://search-image.deepseeksvc.com/image/thumb",
            "source": "deepseek_visual",
            "_engine": "deepseek_visual",
            "score": 0.72,
            "upstream_authority": 3,
        }
    ]
    req = search_pipeline._SearchRequest(
        query="https://api-docs.deepseek.com/zh-cn/img/deepseek-social-card.jpeg",
        decision={"features": {"primary_lang": "en"}, "domain": "general"},
        engines=["deepseek_visual"],
        engines_combo=["deepseek_visual"],
        domain="general",
        mode="auto",
        depth="fast",
        timeout=10,
        max_results=3,
        retrieval_query="https://api-docs.deepseek.com/zh-cn/img/deepseek-social-card.jpeg",
        parallel=False,
        eff_timeout=10.0,
        exclude_terms=[],
        qu=None,
        since_iso=None,
        until_iso=None,
        since_ts=None,
        until_ts=None,
        time_aware=False,
        skip_cache=True,
        timing=None,
        on_progress=None,
        sort="relevance",
        cache=None,
        engine_label="deepseek_visual",
        cache_engine_key="deepseek_visual",
        emit_usage_log=lambda *a, **kw: None,
        breaker=None,
        offline_replay=True,
    )
    run = search_pipeline._SearchRun(
        raw_results={"deepseek_visual": visual_rows},
        engine_outcomes=[{"engine": "deepseek_visual", "status": "ok", "results_count": 1, "latency_ms": 1200}],
        merged=[],
        quota_batch=SimpleNamespace(flush=lambda: None),
    )
    hooks = SimpleNamespace(
        engine_search=lambda *a, **kw: [],
        available_engines=lambda: ["deepseek_visual"],
    )
    out_run = search_pipeline.postprocess(req, run, hooks)
    assert out_run.noise_dropped == []
    assert len(out_run.merged) == 1
    assert out_run.merged[0]["source"] == "deepseek_visual"
    assert out_run.merged[0]["image_url"] == "https://search-image.deepseeksvc.com/image/abc"

