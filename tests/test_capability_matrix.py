#!/usr/bin/env python3
"""跨层能力声明与自明性门禁：--as-of 显式校验、能力矩阵、停用原因。"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
BIN_ARGO = Path(__file__).resolve().parent.parent / "bin" / "argo"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from engine_capabilities import capability_fields, input_kinds, validate_request  # noqa: E402


def test_capability_matrix_doc_not_stale():
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "gen_capability_matrix.py"), "--check"],
        capture_output=True, text=True, timeout=120,
    )
    assert r.returncode == 0, f"能力矩阵过期：{r.stdout}{r.stderr}"


def test_validate_request_matrix():
    specs = {
        "epochal_time_portal": {"supports_as_of": True, "requires_as_of": True},
        "epochal": {},
    }
    assert validate_request("epochal_time_portal", "2026-03-01T00:00:00Z", specs=specs) is None
    assert "显式指定" in (validate_request("auto", "2026-03-01T00:00:00Z", specs=specs) or "")
    assert "不支持 --as-of" in (validate_request("epochal", "2026-03-01T00:00:00Z", specs=specs) or "")
    assert "需要 --as-of" in (validate_request("epochal_time_portal", None, specs=specs) or "")
    assert "不支持与 --local-first" in (
        validate_request("epochal_time_portal", "2026-03-01T00:00:00Z", specs=specs, local_first=True) or ""
    )


def test_capability_fields_explicit_metadata():
    from config import get_engines, load_config
    from engine_capabilities import VALID_INPUT_KINDS
    engines = get_engines(load_config(include_local=False), routable_only=False)
    bad = {n: input_kinds(s) for n, s in engines.items()
           if not set(input_kinds(s)) <= VALID_INPUT_KINDS}
    assert not bad, f"未知 input_kinds: {bad}"
    from sync_backends import load_engines
    tp = load_engines()["epochal_time_portal"]
    assert capability_fields(tp) == {
        "input_kinds": ["text"], "supports_as_of": True, "requires_as_of": True,
        "effect": "paid",  # cost_tier=api + cost_per_call>0 → :paid（effect_stamp 派生）
    }
    assert tp.get("enabled") is False and "验收" in tp.get("disabled_reason", "")
    img = engines["byted_global_image"]
    assert capability_fields(img)["input_kinds"] == ["text"]
    vis = engines["byted_global_visual"]
    assert set(capability_fields(vis)["input_kinds"]) == {"image_url", "image_local"}
    # 既有反搜图引擎也显式声明输入类型，矩阵不再靠猜
    assert "image_url" in capability_fields(engines["google_lens"])["input_kinds"]
    assert capability_fields(engines["tracemoe"])["input_kinds"] == ["image_url"]


@pytest.mark.parametrize("args,needle", [
    (["--as-of", "2026-03-01"], "显式指定"),
    (["--as-of", "2026-03-01", "--engine", "epochal"], "不支持 --as-of"),
    (["--engine", "epochal_time_portal"], "未知引擎"),
    (["--as-of", "2099-01-01", "--engine", "epochal_time_portal"], "过去的时间点"),
])
def test_cli_rejects_unsupported_as_of_loudly(args, needle):
    r = subprocess.run(
        [sys.executable, str(BIN_ARGO), "search", "test", *args],
        capture_output=True, text=True, timeout=120,
    )
    assert r.returncode != 0, f"应当报错退出：{r.stdout}{r.stderr}"
    assert needle in (r.stdout + r.stderr), f"报错未说明原因：{r.stdout}{r.stderr}"


def test_mcp_schema_exposes_as_of():
    import mcp_tools
    search = next(t for t in mcp_tools.TOOLS if t.get("name") == "argo_search")
    assert "as_of" in search["inputSchema"]["properties"]


def test_engine_detail_exposes_capabilities():
    from engine_status import engine_detail
    tp = engine_detail("epochal_time_portal")
    assert tp["supports_as_of"] is True and tp["requires_as_of"] is True
    vis = engine_detail("byted_global_visual")
    assert "image_local" in vis["input_kinds"]
    assert "input_kinds" in vis


def test_image_url_engines_are_url_input_engines():
    """所有声明 image_url 输入的引擎必须进 URL/反搜图集合，否则 CLI 会把图片 URL 当普通链接交接。"""
    from config import get_engines, load_config
    from plan import REVERSE_IMAGE_ENGINES, URL_INPUT_ENGINES

    specs = get_engines(load_config(include_local=False), routable_only=False)
    image_url_engines = {n for n, s in specs.items() if "image_url" in input_kinds(s)}
    assert "byted_global_visual" in image_url_engines
    for name in sorted(image_url_engines):
        assert name in URL_INPUT_ENGINES, f"{name} 声明 image_url 但不在 URL_INPUT_ENGINES"
        assert name in REVERSE_IMAGE_ENGINES, f"{name} 声明 image_url 但不在 REVERSE_IMAGE_ENGINES"


def test_visual_url_search_is_not_handed_off(monkeypatch):
    """显式指定图搜图引擎时，图片 URL 不应被 known-url 交接短路。"""
    import search

    calls = []

    def fake_engine_search(query, eng, **kwargs):
        calls.append((query, eng))
        return [{"title": "match", "url": "https://example.com/a", "snippet": "s", "source": eng}]

    monkeypatch.setattr(search, "engine_search", fake_engine_search)
    monkeypatch.setattr(search, "_missing_env_for", lambda eng: [])
    out = search.super_search("https://example.com/query.jpg", engine="byted_global_visual", n=2, skip_cache=True)
    assert out.get("status") != "handoff_required"
    assert calls and calls[0][1] == "byted_global_visual"
