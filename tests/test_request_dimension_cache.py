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


def test_negative_cache_key_includes_request_dimensions_20261226():
    """熔断器负缓存键必须带上日期窗与下推操作符。

    此前只按 (query, engine)：带日期窗（或 site:）查到 0 条后，同查询不带这些维度的
    请求被判成「已缓存的无结果」直接跳过引擎。754191c9 只补齐了引擎缓存键，
    负缓存在 engine_dispatch 里是另一套键，被漏掉了（2026-12-26 实测复现）。
    """
    import time as _t
    from circuit_breaker import CircuitBreaker
    from engine_dispatch import run_dispatch
    import engine_states

    breaker = CircuitBreaker()
    cache = SearchCache(db_path=":memory:")
    calls: list[dict] = []

    def _fake_search(q, eng, **kw):
        calls.append({"since": kw.get("since"), "sites": (kw.get("operators") or {}).get("sites")})
        # 带日期窗 / 带 site: 时上游确实没有结果，否则有
        if kw.get("since") or (kw.get("operators") or {}).get("sites"):
            return []
        return [{"title": "fresh", "url": "https://example.com/fresh", "snippet": "ok"}]

    class _DummyQuota:
        def add(self, *_a, **_k): pass

    def _run(**dims):
        # 生产默认路径（skip_cache=False）：skip_cache=True 时负缓存读取本来就被旁路，测不到本缺陷
        dims.setdefault("since_iso", None); dims.setdefault("until_iso", None)
        return run_dispatch(
            query="k8s ingress", retrieval_query="k8s ingress", engines=["demo_eng"],
            decision=dims.pop("decision", {"domain": "general_search"}), parallel=False,
            domain="general_search", mode="auto", depth="balanced", max_results=5,
            timeout=5, net_timeout=5.0, skip_cache=False, cache=cache, breaker=breaker,
            t0=_t.time(), t0_mono=_t.monotonic(), engine_search=_fake_search,
            get_engines_fn=lambda: {}, get_execution_config_fn=lambda: {},
            missing_env_for=lambda _e: [],
            classify_outcome=lambda e, r, lat, status_hint=None: {
                "engine": e, "status": status_hint or ("ok" if r else "no-results"),
                "results_count": len(r), "latency_ms": lat,
            },
            quota_batch=_DummyQuota(), note_quota_exhausted=lambda *_a: None,
            per_engine_budget_s=5.0, fast_budget_s=6.0, auto_budget_s=10.0, primary_grace_s=0.5,
            **dims,
        )

    # 1. 日期窗：带窗 0 条 → 不带窗必须真正调用引擎
    first = _run(since_iso="2026-12-20", until_iso="2026-12-26")
    assert [o["status"] for o in first.engine_outcomes] == [engine_states.OUTCOME_NO_RESULTS]
    second = _run()
    assert second.engine_outcomes[0]["status"] == engine_states.OUTCOME_OK, (
        f"不带日期窗的请求命中了带窗请求的负缓存：{second.engine_outcomes}")
    assert calls[-1] == {"since": None, "sites": None}, f"引擎没有真正被调用：{calls}"

    # 2. site: 下推：限定 A 站点 0 条 → 限定 B 站点必须真正调用引擎（而不是命中 A 的负缓存）
    third = _run(decision={"domain": "general_search", "operators": {"sites": ["empty.example"]}})
    assert [o["status"] for o in third.engine_outcomes] == [engine_states.OUTCOME_NO_RESULTS]
    assert len(calls) == 3, f"带 site: 的请求没有真正调用引擎：{calls}"
    fourth = _run(decision={"domain": "general_search", "operators": {"sites": ["other.example"]}})
    assert [o["status"] for o in fourth.engine_outcomes] == [engine_states.OUTCOME_NO_RESULTS], (
        f"不同站点的请求命中了别的站点的负缓存：{fourth.engine_outcomes}")
    assert len(calls) == 4, f"不同站点的请求没有真正调用引擎：{calls}"


# ── 无缓存开关的真值全仓只有一套（2026-12-26）────────────────────────────────
# 此前同一个 ARGO_NO_CACHE 有五套手写真值解析：cache_guard、mcp 的 _env_bool、
# research 与 wide_research 与 daemon 的 ("1","true","yes")、semantic_evidence 的 == "1"，
# 以及 CLI --no-cache 默认值用的 engine_env.env_flag。`ARGO_NO_CACHE=y` 时 CLI 跳过
# 缓存，其余入口照常命中。

@pytest.mark.parametrize("raw, expected", [
    ("1", True), ("true", True), ("yes", True), ("on", True), ("ON", True),
    ("y", True), ("True", True),  # 与 CLI 的 --no-cache 默认值同源：非假值即为真
    ("0", False), ("false", False), ("off", False), ("no", False), ("", False),
])
def test_no_cache_truthiness_is_the_canonical_env_flag(monkeypatch, raw, expected):
    import cache_guard
    import engine_env
    monkeypatch.setattr(engine_env, "_envfile_load", lambda: {})  # 只看本次设置的进程环境
    monkeypatch.delenv("NO_CACHE", raising=False)
    monkeypatch.setenv("ARGO_NO_CACHE", raw)
    assert cache_guard.no_cache_enabled() is expected, f"ARGO_NO_CACHE={raw!r}"


def test_flag_value_none_means_unset():
    """对抗反例：None 是「没给」，不能因为 str(None) == 'none' 恰好是假值而判成 False。"""
    import engine_env
    assert engine_env.flag_value(None, True) is True
    assert engine_env.flag_value(None, False) is False
    assert engine_env.flag_value("", True) is True
    assert engine_env.flag_value("none", True) is False  # 字符串 "none" 仍按既有口径视为假


def test_no_cache_request_env_shares_process_truthiness(monkeypatch):
    """daemon 按请求级 env 字典判无缓存：与进程环境同一套真值，`ON` 同样要跳过响应缓存。"""
    import daemon
    monkeypatch.setattr(daemon, "_BOOT_NO_CACHE", False)
    assert daemon._resp_cache_key("search", ["q"], {"ARGO_NO_CACHE": "ON"}) is None
    assert daemon._resp_cache_key("search", ["q"], {"ARGO_NO_CACHE": "0"}) is not None


def test_research_dossier_cache_consults_cache_guard(monkeypatch):
    """research 的卷宗缓存必须经 cache_guard 判无缓存，不再各写一套真值。"""
    import cache_guard
    import research
    monkeypatch.setattr(cache_guard, "no_cache_enabled", lambda *a, **k: True)
    monkeypatch.delenv("ARGO_NO_CACHE", raising=False)
    assert research._dossier_cache_key(
        "q", 3, 5, "fast", "auto", None, None, None, None, False, False, False, use_cache=True,
    ) is None


def test_no_cache_env_is_parsed_only_by_cache_guard():
    """防回潮：ARGO_NO_CACHE 的环境读取只允许出现在 cache_guard（文案表 settings_i18n 不解析）。"""
    import inspect
    import re

    import cache_guard
    hand_rolled = re.compile(r"""(?:environ(?:\.get|\[)|_env_bool\()\s*["']ARGO_NO_CACHE""")
    holders = [p.name for p in sorted((ROOT / "scripts").glob("*.py"))
               if hand_rolled.search(p.read_text(encoding="utf-8"))]
    assert holders == [], f"这些脚本又在手写 ARGO_NO_CACHE 真值解析：{holders}"
    fn_src = inspect.getsource(cache_guard.no_cache_enabled)
    assert "env_flag" in fn_src and "flag_value" in fn_src and "environ" not in fn_src


def test_negative_cache_key_includes_mode_depth_n_and_domain_20270102():
    """负缓存键必须与引擎缓存同维度：n / mode / depth / domain 变了不能复用空结果负缓存。

    缺陷：45 秒内先以 n=5 / balanced / general_search 查到 0 条，再以 n=20、deep 或
    换域请求同一查询，会被判成 no-results-cached 而根本不调用引擎。
    """
    import time as _t
    from circuit_breaker import CircuitBreaker
    from engine_dispatch import run_dispatch

    def _status(overrides):
        breaker = CircuitBreaker(); cache = SearchCache(db_path=":memory:"); calls = []

        def fake(q, eng, **kw):
            calls.append((kw.get("n"), kw.get("mode"), kw.get("depth")))
            return [] if len(calls) == 1 else [{"title": "fresh", "url": "https://example.com/fresh", "snippet": "ok"}]

        class _Q:
            def add(self, *_a, **_k): pass

        def _run(**over):
            d = {"mode": "auto", "depth": "balanced", "max_results": 5, "domain": "general_search"}; d.update(over)
            return run_dispatch(
                query="k8s ingress", retrieval_query="k8s ingress", engines=["demo_eng"],
                decision={"domain": d["domain"]}, parallel=False, domain=d["domain"],
                mode=d["mode"], depth=d["depth"], max_results=d["max_results"],
                timeout=5, net_timeout=5.0, skip_cache=False, cache=cache, breaker=breaker,
                t0=_t.time(), t0_mono=_t.monotonic(), since_iso=None, until_iso=None,
                engine_search=fake, get_engines_fn=lambda: {}, get_execution_config_fn=lambda: {},
                missing_env_for=lambda _e: [],
                classify_outcome=lambda e, r, lat, status_hint=None: {
                    "engine": e, "status": status_hint or ("ok" if r else "no-results"),
                    "results_count": len(r), "latency_ms": lat,
                },
                quota_batch=_Q(), note_quota_exhausted=lambda *_a: None,
                per_engine_budget_s=5.0, fast_budget_s=6.0, auto_budget_s=10.0, primary_grace_s=0.5,
            )

        first = _run()
        assert [o["status"] for o in first.engine_outcomes] == ["no-results"]
        second = _run(**overrides)
        return second.engine_outcomes[0]["status"], len(calls)

    for overrides in ({"max_results": 20}, {"mode": "deep"}, {"depth": "deep"}, {"domain": "general"}):
        status, n_calls = _status(overrides)
        assert status == "ok" and n_calls == 2, f"{overrides} 命中了别的请求维度的负缓存：{status}, calls={n_calls}"

