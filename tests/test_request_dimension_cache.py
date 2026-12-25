#!/usr/bin/env python3
"""请求侧过滤维度必须进入外层与引擎缓存键。

站点、语言、国家和日期窗都会改变上游请求。引擎缓存保存的是后过滤前的原始
结果，因此不能用“响应是否带 published_at”来判断日期是否参与缓存键；也不能
因为查询操作符已从 query 文本剥离，就把 site/lang/country 漏在引擎键外。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import search  # noqa: E402
from cache import SearchCache  # noqa: E402
from query_operators import compile_provider_params, operator_cache_suffix  # noqa: E402


def _decision(engine: str = "keenable_free", operators: dict | None = None) -> dict:
    return {
        "domain": "general",
        "engine": engine,
        "engines_combo": [engine],
        "parallel": False,
        "operators": operators or {},
    }


def _row(host: str) -> dict:
    return {
        "title": host,
        "url": f"https://{host}/article",
        "snippet": "stable snippet text",
        "source": "fake",
    }


def _run(monkeypatch, cache, calls, *, operators=None, since=None):
    def fake_engine(query, engine, **kwargs):
        calls.append(kwargs)
        ops = kwargs.get("operators") or {}
        sites = ops.get("sites") or ["default.example"]
        return [_row(sites[0])]

    monkeypatch.setattr(search, "engine_search", fake_engine)
    search.execute_search(
        "shared query",
        _decision(operators=operators),
        5,
        5,
        "fast",
        cache,
        False,
        mode="fast",
        since=since,
    )


def test_site_change_does_not_reuse_engine_cache(monkeypatch):
    cache = SearchCache(db_path=":memory:")
    calls: list[dict] = []

    _run(monkeypatch, cache, calls, operators={"sites": ["a.example"]})
    _run(monkeypatch, cache, calls, operators={"sites": ["b.example"]})

    assert len(calls) == 2, "不同 site: 下推请求不能共用引擎缓存"
    assert calls[0]["operators"]["sites"] == ["a.example"]
    assert calls[1]["operators"]["sites"] == ["b.example"]


def test_date_change_does_not_reuse_cache_for_server_side_filter(monkeypatch):
    cache = SearchCache(db_path=":memory:")
    calls: list[dict] = []

    # keenable_free 没有响应 published_at 输出映射，但服务端支持日期过滤。
    _run(monkeypatch, cache, calls, since="2025-01-01")
    _run(monkeypatch, cache, calls, since="2026-01-01")

    assert len(calls) == 2, "不同日期窗不能因引擎不回传发布时间而共用缓存"
    assert calls[0]["since"] == "2025-01-01"
    assert calls[1]["since"] == "2026-01-01"


def test_provider_date_compile_accepts_year_and_normalized_datetime():
    year = compile_provider_params("keenable_free", "q", since="2025")
    assert year["published_after"] == "2025-01-01"

    instant = compile_provider_params(
        "keenable_free", "q", since="2025-06-01T12:00:00+00:00"
    )
    assert instant["published_after"] == "2025-06-01"

    epoch = compile_provider_params("exa", "q", since="1748779200")
    assert epoch["startPublishedDate"].startswith("2025-06-01")


def test_engine_key_suffix_excludes_post_only_exclude_terms():
    pushed = operator_cache_suffix(
        {
            "sites": ["a.example"],
            "exclude_sites": ["x.example"],
            "langs": ["zh"],
            "country": "CN",
            "exclude_terms": ["广告"],
        },
        include_exclude_terms=False,
    )
    assert "site=a.example" in pushed
    assert "xsite=x.example" in pushed
    assert "lang=zh" in pushed
    assert "cc=CN" in pushed
    assert "not=" not in pushed, "排除词在引擎结果返回后才执行，不改变引擎请求"


def _calls_for(monkeypatch, name, values):
    cache = SearchCache(db_path=":memory:")
    calls: list[dict] = []
    monkeypatch.setattr(
        search, "engine_search", lambda q, e, **kw: calls.append(kw) or [_row("a.example")]
    )
    for value in values:
        search.execute_search(
            "shared query", _decision(), 5, 5, "fast", cache, False,
            mode="fast", **{name: value},
        )
    return len(calls)


@pytest.mark.parametrize(
    "name,values",
    [
        ("until", ["2025-01-01", "2026-01-01"]),
        ("as_of", ["2025-01-01", "2026-01-01"]),
        ("engine_params", [{"a": 1}, {"a": 2}]),
        ("engine_domain", ["x", "y"]),
    ],
)
def test_request_side_dimension_isolates_cache(monkeypatch, name, values):
    assert _calls_for(monkeypatch, name, values) == 2, f"{name} 不同取值不能串用缓存"


def test_sort_is_post_cache_and_reuses_engine_call(monkeypatch):
    # sort 在缓存之后才应用（search_pipeline 的 _sort_results），故意共用上游结果。
    assert _calls_for(monkeypatch, "sort", ["relevance", "newest"]) == 1


def test_skip_cache_bypasses_negative_cache_and_side_caches_20261225(monkeypatch, tmp_path):
    """skip_cache=True / ARGO_NO_CACHE=1 必须绕过负缓存、v2ex 节点缓存与 local_seek 缓存。"""
    import json
    import cache_guard
    import local_seek
    import v2ex_nodes
    from engine_dispatch import run_dispatch

    # 1. engine_dispatch：skip_cache=True 时不得读 circuit_breaker 负缓存
    called = []

    class _NegBreaker:
        def allow(self, _e): return True, ""
        def get_negative(self, _q, _e): return {"status": "no-results"}
        def record_success(self, _e): pass
        def clear_negative(self, _q, _e): pass
        def record_failure(self, *_a, **_k): pass
        def set_negative(self, *_a, **_k): pass
        def record_note(self, *_a, **_k): pass

    class _DummyQuota:
        def add(self, *_a, **_k): pass

    def _fake_search(q, eng, **_k):
        called.append(eng)
        return [{"title": "fresh", "url": "https://example.com/fresh", "snippet": "ok"}]

    import time as _t
    res = run_dispatch(
        query="fresh query", retrieval_query="fresh query", engines=["demo_eng"],
        decision={"domain": "general_search"}, parallel=False, domain="general_search",
        mode="auto", depth="balanced", max_results=5, timeout=5, net_timeout=5.0,
        skip_cache=True, cache=SearchCache(db_path=":memory:"), breaker=_NegBreaker(),
        since_iso=None, until_iso=None, t0=_t.time(), t0_mono=_t.monotonic(),
        engine_search=_fake_search, get_engines_fn=lambda: {},
        get_execution_config_fn=lambda: {}, missing_env_for=lambda _e: [],
        classify_outcome=lambda e, r, lat, status_hint=None: {
            "engine": e, "status": status_hint or ("ok" if r else "no-results"),
            "results_count": len(r), "latency_ms": lat,
        },
        quota_batch=_DummyQuota(), note_quota_exhausted=lambda *_a: None,
        per_engine_budget_s=5.0, fast_budget_s=6.0, auto_budget_s=10.0, primary_grace_s=0.5,
    )
    assert called == ["demo_eng"], f"skip_cache=True 仍命中负缓存：{res.engine_outcomes}"
    assert res.raw_results["demo_eng"]

    # 2. v2ex_nodes：ARGO_NO_CACHE=1 时必须绕过磁盘与内存节点缓存
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ARGO_NO_CACHE", "1")
    assert cache_guard.no_cache_enabled() is True
    (tmp_path / "v2ex_nodes_cache.json").write_text(
        json.dumps({"nodes": [{"name": "stale_node", "topics": 10}]}), encoding="utf-8",
    )
    v2ex_nodes._mem_cache["nodes"] = [{"name": "stale_mem", "topics": 10}]
    fetched = []

    def _fake_v2ex(url):
        fetched.append(url)
        return json.dumps([{"name": "python", "topics": 999}])

    nodes = v2ex_nodes.fetch_all_nodes(fetcher=_fake_v2ex)
    assert len(fetched) == 1 and nodes[0]["name"] == "python"

    # 3. local_seek：ARGO_NO_CACHE=1 时绕过内存和磁盘缓存
    local_seek._LOCAL_SEEK_CACHE.clear()
    seek_cache = tmp_path / "local_seek_cache.json"
    monkeypatch.setattr(local_seek, "_seek_disk_cache_path", lambda: seek_cache)
    cache_key = f"fresh_seek|3|{tmp_path}"
    local_seek._LOCAL_SEEK_CACHE[cache_key] = (
        __import__("time").time(),
        [{"title": "stale_mem_hit", "url": "file:///stale_mem"}],
    )
    seek_cache.write_text(
        json.dumps({cache_key: {"v": 1, "ts": __import__("time").time(),
                                "results": [{"title": "stale_disk_hit", "url": "file:///stale_disk"}]}}),
        encoding="utf-8",
    )
    seek_calls = []
    monkeypatch.setattr("seek_locator.resolve_seek_py", lambda: __file__)
    monkeypatch.setattr(local_seek, "seek_query_payload", lambda q, tgt, n, **_k: (
        seek_calls.append(q) or {"results": [{"path": "/tmp/fresh.md", "line": 1, "text": "fresh"}]}
    ))
    hits = local_seek._run_local_seek("fresh_seek", max_n=3, search_dir=str(tmp_path), warn=False)
    assert seek_calls == ["fresh_seek"], f"ARGO_NO_CACHE=1 仍命中 local_seek 缓存：{hits}"
    assert hits and "fresh.md" in (hits[0].get("url") or "")

