"""tests/test_agent_yaml_and_schema.py — 方案一：YAML-Compact 输出与 --schema 自描述契约测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_output  # noqa: E402
import search_cli  # noqa: E402
import search_output  # noqa: E402


def _sample_payload(*, with_local: bool = False) -> dict:
    web = [
        {
            "title": "Next.js Middleware: App Router Guide",
            "url": "https://nextjs.org/docs/app/building-your-application/routing/middleware",
            "snippet": "Middleware allows you to run code before a request is completed: redirect, rewrite, or add headers.",
            "source": "firecrawl",
            "score": 0.91,
            "published_at": "2026-10-12",
            "fetch_suggested": True,
        },
        {
            "title": "true",
            "url": "https://example.com/a?x=1&y=2#frag",
            "snippet": "Line 1: key: value\nLine 2: # comment",
            "source": "uapi",
            "score": 0.72,
        },
    ]
    local = (
        [{"title": "notes.md", "url": "file:///tmp/notes.md", "snippet": "local hit", "source": "local_files"}]
        if with_local
        else []
    )
    return {
        "query": "nextjs middleware",
        "engine": "auto",
        "engines_used": ["firecrawl", "uapi"],
        "domain": "english_tech",
        "count": len(web) + len(local),
        "mode": "auto",
        "depth": "fast",
        "status": "completed",
        "fetch_required": False,
        "errors": [],
        "failures": [],
        "timing": {
            "elapsed_ms": 420,
            "stages_ms": 420.5,
            "stages": [{"stage": "dispatch", "ms": 410.0, "pct": 97.5}],
            "dispatch": {"wall_ms": 410, "engines_run": 2},
        },
        "meta": {"uncertainty": {"level": "low"}},
        "content_trust": "untrusted",
        "local_results": local,
        "web_results": web,
        "facets": {"web_count": len(web), "local_count": len(local), "total_count": len(web) + len(local)},
        "results": local + web,
    }


def test_yaml_compact_roundtrip_and_dedup():
    raw = _sample_payload(with_local=False)
    agent_json = search_output._strip_for_agent(raw)
    compacted = agent_output.compact_for_yaml(agent_json)

    # 无本地命中时，重复的 web_results / 空 local_results / 空 errors / 冗余 facets 被安全省略
    assert "web_results" not in compacted
    assert "local_results" not in compacted
    assert "errors" not in compacted
    assert "facets" not in compacted
    assert compacted["timing"] == {"elapsed_ms": 420, "engines_run": 2}

    yaml_text = agent_output.dumps_yaml_compact(compacted)
    parsed = yaml.safe_load(yaml_text)
    assert isinstance(parsed, dict)
    assert parsed["query"] == "nextjs middleware"
    assert parsed["engines_used"] == ["firecrawl", "uapi"]
    assert len(parsed["results"]) == 2
    assert parsed["results"][1]["title"] == "true"
    assert "Line 2: # comment" in parsed["results"][1]["snippet"]

    # 字节数显著小于原始 --agent JSON
    json_bytes = len(json.dumps(agent_json, ensure_ascii=False).encode("utf-8"))
    yaml_bytes = len(yaml_text.encode("utf-8"))
    assert yaml_bytes < json_bytes * 0.65


def test_yaml_compact_preserves_facets_when_local_exists():
    raw = _sample_payload(with_local=True)
    agent_json = search_output._strip_for_agent(raw)
    compacted = agent_output.compact_for_yaml(agent_json)

    assert len(compacted["local_results"]) == 1
    assert len(compacted["web_results"]) == 2
    assert compacted["facets"]["local_count"] == 1


def test_yaml_inline_list_escapes_to_block_on_flow_unsafe_items():
    """流记号项必须退块状：内联后逗号项会被拆成两项（2026-11-28 回归）。

    实测 `['hello,world', 'b', 'c']` 旧实现内联为
    `[hello,world, b, c]`，yaml.safe_load 解析出 4 个元素且无报错。
    """
    data = {
        "tags": ["hello,world", "b", "c"],
        "pat": ["a[0]", "x"],
        "ok": ["p", "q"],
    }
    text = agent_output.dumps_yaml_compact(data)
    parsed = yaml.safe_load(text)
    assert parsed["tags"] == ["hello,world", "b", "c"]
    assert parsed["pat"] == ["a[0]", "x"]
    assert parsed["ok"] == ["p", "q"]  # 流安全项仍走内联省 Token


@pytest.mark.parametrize(
    "argv",
    [
        ["search.py", "q", "--yaml", "--json"],
        ["search.py", "q", "--yaml", "--envelope"],
        ["search.py", "q", "--yaml", "--fields", "full"],
        ["search.py", "q", "--agent", "--yaml"],
        ["search.py", "q", "--yaml", "--format", "json"],
    ],
)
def test_yaml_mutex_fail_fast(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        search_cli.main()
    assert exc.value.code == 2


def test_schema_offline_json_and_yaml(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["search.py", "--schema"])
    search_cli.main()
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["command"] == "argo search <query>"
    assert "--yaml" in out_json["output_modes"]

    monkeypatch.setattr(sys, "argv", ["search.py", "--schema", "--yaml"])
    search_cli.main()
    out_yaml = yaml.safe_load(capsys.readouterr().out)
    assert out_yaml["command"] == "argo search <query>"
    assert "--yaml" in out_yaml["output_modes"]


def test_yaml_inline_list_blocks_mapping_and_comment_tokens():
    """含 ': '、尾 ':' 或 '#' 的列表项不得走流式内联，避免被 YAML 解析为 dict 或注释截断。"""
    sample = {
        "tags": ["key: val", "trailing:", "a # b"],
        "safe": ["alpha", "beta"],
    }
    text = agent_output.dumps_yaml_compact(sample)
    parsed = yaml.safe_load(text)
    assert parsed["tags"] == ["key: val", "trailing:", "a # b"]
    assert parsed["safe"] == ["alpha", "beta"]


def test_classify_source_tier_and_yaml_boilerplate_stripping():
    """compact_for_yaml 应折叠零信息样板并为结果补充轻量 source_tier，异常信号必须保留。"""
    assert agent_output.classify_source_tier("https://docs.python.org/3/library/asyncio.html") == "primary"
    assert agent_output.classify_source_tier("https://www.nobelprize.org/prizes/") == "primary"
    assert agent_output.classify_source_tier("https://blog.csdn.net/u01/article/1") == "community"
    assert agent_output.classify_source_tier("https://news.qq.com/rain/a/2026") == "news"
    assert agent_output.classify_source_tier("https://news.ycombinator.com/item?id=1") == "community"
    assert agent_output.classify_source_tier("https://unknown-personal-site.example/page") is None

    payload = {
        "query": "asyncio gather",
        "engine": "anysearch",
        "engines": ["anysearch"],
        "engines_used": ["anysearch"],
        "status": "completed",
        "fetch_required": False,
        "login_hint": {"needs_login": False, "reason": ""},
        "local_seek_skipped": True,
        "funnel": {"routed": 1, "called": 1, "returned": 2, "serp_dropped": 0, "kept": 2},
        "evidence_loop": {
            "high_consequence_domain": None,
            "suggested": ["https://docs.python.org/3/", "https://blog.csdn.net/a"],
            "verified_count": 0,
            "pending_count": 2,
        },
        "limitations": [
            "daily tier: direct search; no pre-confirm gate",
            "Do not treat engagement metrics as factual correctness.",
            "served from cache level=L2",
        ],
        "meta": {"uncertainty": {"level": "low", "notes": []}},
        "results": [
            {"title": "Python Docs", "url": "https://docs.python.org/3/", "snippet": "official", "fetch_suggested": False},
            {"title": "CSDN", "url": "https://blog.csdn.net/a", "snippet": "blog", "fetch_suggested": True},
        ],
    }
    compacted = agent_output.compact_for_yaml(payload)
    for omitted in ("engine", "engines", "status", "fetch_required", "login_hint",
                    "local_seek_skipped", "funnel", "evidence_loop", "meta"):
        assert omitted not in compacted, f"{omitted} 应在常态下折叠"
    assert compacted["limitations"] == ["served from cache level=L2"]
    assert compacted["results"][0]["source_tier"] == "primary"
    assert "fetch_suggested" not in compacted["results"][0]
    assert compacted["results"][1]["source_tier"] == "community"
    assert compacted["results"][1]["fetch_suggested"] is True

    # 异常/高后果信号必须保留，不得被误折叠
    high_stakes = dict(payload, fetch_required=True, status="partial",
                       login_hint={"needs_login": True, "reason": "auth"},
                       funnel={"routed": 1, "called": 1, "returned": 1, "serp_dropped": 1, "kept": 0},
                       results=[])
    kept = agent_output.compact_for_yaml(high_stakes)
    assert kept["fetch_required"] is True
    assert kept["status"] == "partial"
    assert kept["login_hint"]["needs_login"] is True
    assert kept["funnel"]["serp_dropped"] == 1
    assert "suggested" not in kept["evidence_loop"]


def test_yaml_preserves_honest_header_and_schema_declares_contract():
    base = {
        "query": "rust borrow checker",
        "count": 2,
        "status": "completed",
        "outcome": "ok",
        "truncated": False,
        "results": [{"title": "Rust Book", "url": "https://doc.rust-lang.org/book/"}],
    }
    compacted_ok = agent_output.compact_for_yaml(base)
    assert compacted_ok["outcome"] == "ok"
    assert "truncated" not in compacted_ok

    compacted_trunc = agent_output.compact_for_yaml(dict(base, outcome="partial", truncated=True))
    assert compacted_trunc["outcome"] == "partial"
    assert compacted_trunc["truncated"] is True

    schema = agent_output.build_search_schema()
    assert schema["honest_contract"]["outcome"] == ["ok", "empty", "partial", "error"]
    assert "truncated" in schema["honest_contract"]
