#!/usr/bin/env python3
"""通用任意网站、AI 平台网页版、多端并发与跳转链解码回归测试。"""
from __future__ import annotations
import base64, json, sys
from pathlib import Path
from types import SimpleNamespace

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"

import importlib.util as _ilu  # noqa: E402


def _load_search_module():
    """以唯一模块名加载子技能主脚本，避免与主仓 scripts/search.py 同名冲突（2026-12-19 改名 search.py 后必须）。"""
    _spec = _ilu.spec_from_file_location(
        "argo_search_subskill_main", SCRIPT_DIR / "search.py",
        submodule_search_locations=None)
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    return _mod
sys.path.insert(0, str(SCRIPT_DIR))

search = _load_search_module()
import serp_spec  # noqa: E402


def test_resolve_target_mece_modes():
    s1 = serp_spec.resolve_target("bing", "python asyncio")
    assert s1["mode"] == "serp" and s1["block_assets"] is True and "bing.com/search?q=python%20asyncio" in s1["url"]

    s2 = serp_spec.resolve_target("github", "fastapi")
    assert s2["mode"] == "serp" and "github.com/search?q=fastapi" in s2["url"]

    s3 = serp_spec.resolve_target("pplx", "what is MCP")
    assert s3["name"] == "perplexity" and s3["mode"] == "ai" and s3["url_seeded"] is True and s3["block_assets"] is False

    s4 = serp_spec.resolve_target("deepseek", "解释量子纠缠")
    assert s4["name"] == "deepseek" and s4["mode"] == "ai" and s4["url_seeded"] is False

    s5 = serp_spec.resolve_target("https://docs.python.org/3/search.html?q={q}", "pathlib")
    assert s5["mode"] == "serp" and s5["url"] == "https://docs.python.org/3/search.html?q=pathlib"

    s6 = serp_spec.resolve_target("nextjs.org/docs", "app router")
    assert s6["mode"] == "interactive" and s6["url"] == "https://nextjs.org/docs" and s6["url_seeded"] is False


def test_decode_bing_redirect_url():
    real = "https://realpython.com/async-io-python/"
    b64 = base64.urlsafe_b64encode(real.encode()).decode().rstrip("=")
    wrapped = f"https://www.bing.com/ck/a?!&&p=abc&u=a1{b64}&ntb=1"
    assert serp_spec.decode_redirect_url(wrapped) == real
    assert serp_spec.decode_redirect_url("https://example.com/ok") == "https://example.com/ok"


def test_multi_platform_parallel_search_merges_and_dedups(monkeypatch, capsys):
    captured = {}

    def fake_run_ego(js_script, timeout=120):
        captured["js"] = js_script
        return {
            "ok": True,
            "payload": {
                "runs": [
                    {"name": "bing", "mode": "serp", "url": "https://www.bing.com/search?q=mcp", "title": "Bing", "results": [{"title": "MCP Spec", "url": "https://modelcontextprotocol.io/", "snippet": "spec"}]},
                    {"name": "github", "mode": "serp", "url": "https://github.com/search?q=mcp", "title": "GH", "results": [{"title": "MCP Spec Dup", "url": "https://modelcontextprotocol.io/", "snippet": "dup"}, {"title": "mcp-repo", "url": "https://github.com/modelcontextprotocol/servers", "snippet": "repo"}]},
                    {"name": "perplexity", "mode": "ai", "url": "https://www.perplexity.ai/search?q=mcp", "title": "PPLX", "answer": "MCP is Model Context Protocol.", "citations": [{"title": "Docs", "url": "https://docs.anthropic.com/mcp", "snippet": ""}], "results": [{"title": "Docs", "url": "https://docs.anthropic.com/mcp", "snippet": ""}]},
                ],
                "details": [],
                "elapsed_ms": 1420,
                "task_space": "t",
                "task_id": 7,
            },
        }

    monkeypatch.setattr(search, "run_ego", fake_run_ego)
    monkeypatch.setattr(search, "_pick_runtime", lambda args: "ego")
    args = SimpleNamespace(query="mcp", engine="bing,github,perplexity", n=5, read=0, ai_wait=15, task_space="t", timeout=30, runtime="ego", keep_space=False)
    search.cmd_search(args)
    out = json.loads(capsys.readouterr().out)
    assert out["engine"] == "ego_browser_multi"
    assert out["mode"] == "multi"
    assert out["count"] == 3  # deduplicated across bing & github
    assert len(out["platforms"]) == 3
    assert out["platforms"][2]["answer"] == "MCP is Model Context Protocol."
    assert out["elapsed_ms"] == 1420
    assert "perplexity.ai" in captured["js"] and "github.com/search" in captured["js"]


def test_platforms_command_lists_ai_and_search(capsys):
    search.cmd_platforms(SimpleNamespace())
    out = json.loads(capsys.readouterr().out)
    assert "perplexity" in out["ai"] and "deepseek" in out["ai"] and "kimi" in out["ai"]
    assert "bing" in out["search"] and "github" in out["search"] and "arxiv" in out["search"]


def test_rrf_consensus_boosts_corroborated_url():
    runs = [
        {"name": "bing", "results": [{"title": "OnlyBing", "url": "https://a.example"}, {"title": "Shared", "url": "https://shared.example"}]},
        {"name": "github", "results": [{"title": "OnlyGH", "url": "https://b.example"}, {"title": "Shared", "url": "https://shared.example"}]},
    ]
    merged = search._rrf_merge(runs, None, None)
    assert merged[0]["url"] == "https://shared.example"
    assert merged[0]["consensus_count"] == 2
    assert set(merged[0]["platforms"]) == {"bing", "github"}


def test_compact_output_is_single_line_and_strips_empty(capsys):
    search.emit_json({"query": "q", "results": [{"title": "A", "url": "https://a.example"}], "empty_list": [], "none_val": None}, runtime="ego", compact=True)
    raw = capsys.readouterr().out.strip()
    assert "\n" not in raw
    parsed = json.loads(raw)
    assert "empty_list" not in parsed and "none_val" not in parsed and parsed["query"] == "q"


def test_direct_api_specs_cover_structured_platforms():
    for name in ("github", "wikipedia", "npm", "stackoverflow", "hackernews", "huggingface"):
        assert name in serp_spec.DIRECT_API_SPECS
    assert serp_spec.direct_api_search("bing", "q") is None

