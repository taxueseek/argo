#!/usr/bin/env python3
"""test_plan12_arch_optimization.py — 方案一（清淤与能力激活）与方案二（三链路算法与状态收口）回归门禁。"""
from __future__ import annotations

import random
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_dead_engines_builders_shim_removed():
    assert not (SCRIPTS / "engines_builders.py").exists()


def test_quarantined_recovery_targets_respects_cooldown_and_order(monkeypatch, tmp_path):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    import source_lifecycle as sl

    sl.reset_state()
    now = 10_000.0
    state = {
        "version": 1,
        "engines": {
            "eng_recent": {"state": "quarantined", "failures": 2, "last_failure": now - 100},
            "eng_oldest": {"state": "quarantined", "failures": 3, "last_failure": now - 9000},
            "eng_mid": {"state": "quarantined", "failures": 2, "last_failure": now - 4000},
            "eng_active": {"state": "active", "failures": 0, "last_failure": now - 9999},
        },
    }
    with sl._CACHE_LOCK:
        sl._save_unlocked(state)

    due = sl.select_quarantined_recovery_targets(max_targets=2, cooldown_s=3600.0, now=now)
    assert due == ["eng_oldest", "eng_mid"]
    assert sl.select_quarantined_recovery_targets(max_targets=0, cooldown_s=3600.0, now=now) == []


def test_mcp_local_seek_mode_resolution():
    import mcp_local

    assert mcp_local._resolve_seek_mode(None, "hello") == "text"
    assert mcp_local._resolve_seek_mode("structural", "anything") == "structural"
    assert mcp_local._resolve_seek_mode("multihop", "anything") == "multihop"
    assert mcp_local._resolve_seek_mode("auto", "查找项目里的裸except") == "structural"
    assert mcp_local._resolve_seek_mode("auto", "ordinary query") == "text"


def test_zhihu_quota_syncs_remote_exhausted_marks(monkeypatch, tmp_path):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    import quota
    import zhihu_quota

    qm = quota.get_quota_manager()
    zhihu_quota._sync_quota_marks([
        {"engine": "zhihu", "remaining": 0},
        {"engine": "zhihu_hot", "remaining": 120},
    ])
    assert qm.is_remote_exhausted("zhihu") is True
    assert qm.is_remote_exhausted("zhihu_hot") is False

    zhihu_quota._sync_quota_marks([{"engine": "zhihu", "remaining": 50}])
    assert qm.is_remote_exhausted("zhihu") is False


def test_engine_state_view_posterior_utility_and_thompson():
    import engine_state_view as esv

    fast = esv.posterior_utility(0.8, 0.85, 10, p75_ms=300.0)
    slow = esv.posterior_utility(0.8, 0.85, 10, p75_ms=5000.0)
    assert fast > slow > 0.0

    # 确定性模式两次调用完全一致
    assert esv.posterior_utility(0.7, 0.9, 5) == esv.posterior_utility(0.7, 0.9, 5)

    # Thompson Sampling 探索模式在种子控制下可复现且落在 (0, 1]
    rng = random.Random(42)
    sample = esv.posterior_utility(0.7, 0.9, 5, explore=True, rng=rng)
    assert 0.0 < sample <= 1.0


def test_fetch_lane_memory_and_hedged_race(monkeypatch, tmp_path):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    import fetch_lane_planner as flp

    flp.reset_lane_memory()
    assert flp.best_lane("example.com") is None
    flp.remember_lane("example.com", "tls_spoof")
    assert flp.best_lane("example.com") == "tls_spoof"
    flp.forget_lane("example.com", "tls_spoof")
    assert flp.best_lane("example.com") is None

    # 首车道快速胜出时不触发第二车道
    called = []
    lane, res, hit_stop = flp.race_hedged_lanes(
        [
            ("mobile", lambda: (called.append("mobile"), {"success": True, "content": "ok"})[1]),
            ("tls_spoof", lambda: (called.append("tls_spoof"), {"success": True, "content": "late"})[1]),
        ],
        is_winner=lambda r: bool(r.get("success")),
        hedge_delay_s=0.3,
    )
    assert lane == "mobile" and res["content"] == "ok" and not hit_stop
    assert called == ["mobile"]

    # 首车道失败时并发竞速并由更快胜出者返回
    t0 = time.monotonic()
    lane2, res2, _ = flp.race_hedged_lanes(
        [
            ("mobile", lambda: {"success": False}),
            ("tls_spoof", lambda: (time.sleep(0.35), {"success": True, "content": "slow"})[1]),
            ("jina", lambda: {"success": True, "content": "fast_jina"}),
        ],
        is_winner=lambda r: bool(r.get("success")),
        hedge_delay_s=0.05,
    )
    elapsed = time.monotonic() - t0
    assert lane2 == "jina" and res2["content"] == "fast_jina"
    assert elapsed < 0.28

    assert flp.detect_auth_upgrade_hint({"success": False, "status_code": 403}) is True
    assert flp.detect_auth_upgrade_hint({"success": False, "error": "Please sign in"}) is True
    assert flp.detect_auth_upgrade_hint({"success": True, "status_code": 403}) is False


def test_text_fingerprint_unified_with_pipeline_stages():
    import pipeline_stages
    import text_fingerprint

    assert pipeline_stages.simhash64 is text_fingerprint.simhash64
    h1 = text_fingerprint.simhash64("Argo unified search engine architecture optimization")
    h2 = text_fingerprint.simhash64("Argo unified search engine architecture optimizations")
    h3 = text_fingerprint.simhash64("Completely unrelated cooking recipe for pasta")
    assert text_fingerprint.hamming64(h1, h2) < text_fingerprint.hamming64(h1, h3)
    assert text_fingerprint.jaccard_similarity("深度研究报告", "深度研究报告分析") > 0.5


def test_bm25_long_query_tech_domain_activation(monkeypatch):
    monkeypatch.delenv("ARGO_RELEVANCE_BM25", raising=False)
    import rank_signals

    assert rank_signals.relevance_bm25_enabled("academic") is True
    assert rank_signals.relevance_bm25_enabled("tech", query_units={"a", "b"}) is False
    assert rank_signals.relevance_bm25_enabled("tech", query_units={"python", "asyncio", "gather", "timeout"}) is True
    monkeypatch.setenv("ARGO_RELEVANCE_BM25", "0")
    assert rank_signals.relevance_bm25_enabled("tech", query_units={"python", "asyncio", "gather", "timeout"}) is False


def test_wide_research_wires_semantic_contradictions(monkeypatch):
    import semantic_evidence
    import wide_research

    wide_research.clear_wide_run_cache()
    fake_track_res = {
        "track_id": "t1",
        "summary": "s1",
        "findings": ["claim A"],
        "sources": [{"url": "https://example.com/a", "title": "Source A", "claim": "claim A", "excerpt": "text A", "confidence": "high"}],
        "disagreements": [],
        "gaps": [],
        "error": "",
    }
    monkeypatch.setattr(
        wide_research,
        "_execute_track_search",
        lambda tr, *a, **kw: {**fake_track_res, "track_id": tr["id"]},
    )
    monkeypatch.setattr(semantic_evidence, "enabled", lambda: True)
    monkeypatch.setattr(
        semantic_evidence,
        "assess_support",
        lambda q, items, **kw: {"https://example.com/a": {"label": "contradicts the query", "contradicts": True, "supports": False}},
    )
    out = wide_research.run_wide_research(
        "test claim",
        preset="general",
        max_tracks=2,
        followup=False,
        write_report=False,
        use_cache=False,
    )
    assert out["stats"]["semanticContradictions"] == 1
    assert any("语义核验分歧" in c for c in out["caveats"])


def test_fetch_lane_planner_l2_l3_jump_and_cost_order(tmp_path, monkeypatch):
    """方案二：L2/L3 声明式车道按成本排序，且 Host 记忆可直跳已胜出 L2/L3 车道并省去前置调用。"""
    import fetch_lane_planner as flp

    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    flp.reset_lane_memory()

    calls: list[str] = []

    def _mk(name: str, ok: bool = True):
        def _fn():
            calls.append(name)
            return {"success": ok, "content": "x" * 200 if ok else "", "fetch_method": name}
        return _fn

    specs = [
        flp.LaneSpec("tinyfish", 2, 0.80, _mk("tinyfish", ok=True)),
        flp.LaneSpec("crawl4ai", 2, 0.50, _mk("crawl4ai", ok=True), min_budget_s=5.0),
        flp.LaneSpec("browser", 3, 1.00, _mk("browser", ok=True)),
    ]
    win, res = flp.run_cost_ordered_lanes(
        "spa.example.com", specs, budget_left=lambda: 30.0,
        default_is_winner=lambda r: bool(r.get("success")) and len(r.get("content", "")) >= 100,
    )
    assert win == "crawl4ai"
    assert calls == ["crawl4ai"]
    assert flp.best_lane("spa.example.com") == "crawl4ai"

    # 第二次直接命中记忆快路径
    calls.clear()
    specs_map = {s.name: s for s in specs}
    hit_lane, hit_res = flp.try_remembered_lane(
        "spa.example.com", specs_map, budget_left=lambda: 30.0,
        default_is_winner=lambda r: bool(r.get("success")),
    )
    assert hit_lane == "crawl4ai"
    assert hit_res is not None and hit_res.get("lane_memory_hit") == "crawl4ai"
    assert calls == ["crawl4ai"]


def test_fetch_v3_opportunistic_cached_schema_attach(tmp_path, monkeypatch, allow_fake_hosts):
    """方案二：fetch_v3 抓到同 Host 已缓存 extract_schema 页面时自动挂 structured。"""
    import extract_schema
    import fetch_v3

    monkeypatch.setenv("ARGO_EXTRACTORS_DIR", str(tmp_path))
    url = "https://shop.example.com/item/42"
    extract_schema.save_schema(url, {"fields": [{"name": "price", "selector": ".price", "attr": "text"}]})
    monkeypatch.setattr(fetch_v3, "_http_fetch", lambda *a, **kw: {
        "url": url,
        "title": "Widget",
        "content": "A great widget with plenty of descriptive text " * 10,
        "html": "<html><body><span class='price'>$99</span></body></html>",
        "length": 460,
        "success": True,
        "fetch_method": "http",
    })
    monkeypatch.setattr("robots_guard.robots_blocked", lambda *a, **kw: False)
    out = fetch_v3.fetch_v3(url, skip_cache=True)
    assert out["success"] is True
    assert out.get("structured") == {"price": "$99"}


def test_router_select_protects_domain_primary_seed():
    """方案二：语义注入源领先时，选源代数仍保护领域 primary 不被 MMR 挤出前二。"""
    import router_select

    reordered = router_select._reorder_pinned(
        ["figshare", "datacite", "zenodo", "kaggle", "hf_datasets"],
        mode="auto",
        lang="zh",
        domain="dataset_search",
    )
    assert reordered[0] == "figshare"
    assert "datacite" in reordered[:2]


def test_bm25_long_query_activated_for_finance_and_legal(monkeypatch):
    """方案二：finance / legal 领域长查询（>=4 单元）自动启用 BM25F。"""
    import rank_signals

    monkeypatch.delenv("ARGO_RELEVANCE_BM25", raising=False)
    assert rank_signals.relevance_bm25_enabled("finance", query_units={"a", "b", "c", "d"}) is True
    assert rank_signals.relevance_bm25_enabled("legal", query_units={"a", "b", "c", "d"}) is True
    assert rank_signals.relevance_bm25_enabled("finance", query_units={"a", "b"}) is False


def test_fetch_lane_utility_deprioritizes_failing_lane(tmp_path, monkeypatch):
    """期望效用排序：连续失败的贵车道让位给可靠的低成本车道。"""
    import fetch_lane_planner as flp

    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    flp.reset_lane_memory()
    for _ in range(3):
        flp.record_lane_outcome("crawl4ai", False, 900.0)
    specs = [
        flp.LaneSpec("crawl4ai", 2, 0.50, lambda: {"success": True, "content": "x" * 200, "fetch_method": "crawl4ai"}),
        flp.LaneSpec("tinyfish", 2, 0.80, lambda: {"success": True, "content": "x" * 200, "fetch_method": "tinyfish"}),
    ]
    assert flp.lane_utility(specs[1]) > flp.lane_utility(specs[0])
    win, _res = flp.run_cost_ordered_lanes(
        "spa.example.com", specs, budget_left=lambda: 30.0,
        default_is_winner=lambda r: bool(r.get("success")),
    )
    assert win == "tinyfish"


def test_research_auto_hop_on_sparse_round(monkeypatch):
    """常规档未显式指定 adaptive_hop 且首轮稀疏时自动执行 1 轮桥接跳；=0 可关闭。"""
    import research

    calls = {"n": 0}
    def fake_collect(sub_queries, *a, **kw):
        calls["n"] += 1
        rows = [{"title": "星辰集团动态", "url": f"https://example.com/{calls['n']}", "snippet": "星辰集团 发布 新产品", "source": "mock", "score": 0.8}]
        return {
            "merged_results": list(rows),
            "sub_results": [{"sub_query": sq["query"], "intent": sq["intent"], "strategy": sq["strategy"], "results": rows} for sq in sub_queries],
            "engines_used": ["mock"], "total_results": len(rows), "elapsed_ms": 1,
        }
    monkeypatch.setattr(research, "collect_sources", fake_collect)
    monkeypatch.delenv("ARGO_RESEARCH_AUTO_HOP", raising=False)
    report = research.deep_research("星辰集团 新项目", num_sub_queries=1, max_results=2, depth="balanced", mode="auto")
    assert report.get("bridge_hop", {}).get("auto") is True
    assert calls["n"] >= 2

    calls["n"] = 0
    monkeypatch.setenv("ARGO_RESEARCH_AUTO_HOP", "0")
    report2 = research.deep_research("星辰集团 新项目", num_sub_queries=1, max_results=2, depth="balanced", mode="auto")
    assert "bridge_hop" not in report2 or report2.get("bridge_hop", {}).get("triggered") is False


def test_build_lane_specs_declaration_order_eligibility_and_overrides():
    import fetch_lane_planner as flp

    names = ("mobile", "tls_spoof", "jina", "tinyfish", "crawl4ai", "browser")
    fns = {name: (lambda n=name: {"lane": n}) for name in names}
    default_winner = lambda r: bool(r.get("success"))
    custom_winner = lambda r: False
    specs = flp.build_lane_specs(
        {"browser": True, "jina": True, "crawl4ai": True},
        fns,
        default_winner,
        {"crawl4ai": custom_winner},
    )
    assert list(specs) == ["jina", "crawl4ai", "browser"]
    assert (specs["jina"].tier, specs["jina"].cost, specs["jina"].min_budget_s) == (1, 0.15, 0.0)
    assert (specs["crawl4ai"].tier, specs["crawl4ai"].cost, specs["crawl4ai"].min_budget_s) == (2, 0.50, 10.0)
    assert specs["crawl4ai"].is_winner is custom_winner
    assert specs["browser"].is_winner is default_winner
    assert specs["browser"].fn() == {"lane": "browser"}
    assert flp.build_lane_specs({}, fns, default_winner) == {}


def test_route_combo_session_reuses_quarantine_breaker_quota_and_deps(monkeypatch):
    import circuit_breaker
    import engine_requires
    import engine_states
    import route_combo
    import router_select
    import source_lifecycle

    counts = {"quarantine": 0, "breaker": 0, "hard_down": 0, "requires": 0}

    def fake_quarantined():
        counts["quarantine"] += 1
        return {"bad"}

    monkeypatch.setattr(source_lifecycle, "quarantined_engines", fake_quarantined)

    class _Breaker:
        def status(self, engine):
            counts["breaker"] += 1
            return {"state": engine_states.BREAKER_CLOSED, "cooldown_remain": 0}

    monkeypatch.setattr(circuit_breaker, "get_breaker", lambda: _Breaker())

    class _Quota:
        def remote_exhausted_marks(self):
            return {}

        def hard_down_engines(self):
            counts["hard_down"] += 1
            return {"quota_bad"}

        def is_hard_down(self, engine):
            return engine in {"quota_bad"}

    quota_obj = _Quota()
    monkeypatch.setattr(route_combo, "get_quota_manager", lambda: quota_obj)
    monkeypatch.setattr(
        engine_requires,
        "requires_status",
        lambda spec: (counts.__setitem__("requires", counts["requires"] + 1) or {"dep_ready": False}),
    )

    specs = {"dep_eng": {"requires": ["missing_bin"]}}
    with router_select.selection_session():
        assert route_combo.is_engine_routable("ok", check_deps=False) is True
        assert route_combo.is_engine_routable("ok", check_deps=False) is True
        assert route_combo.is_engine_routable("bad", check_deps=False) is False
        assert route_combo.is_engine_routable("quota_bad", check_deps=False) is False
        assert route_combo.is_engine_routable("dep_eng", specs=specs) is False
        assert route_combo.is_engine_routable("dep_eng", specs=specs) is False

    assert counts["quarantine"] == 1
    assert counts["hard_down"] == 1
    assert counts["breaker"] == 3
    assert counts["requires"] == 1


def test_route_combo_hard_down_falls_back_for_other_quota_manager(monkeypatch):
    import route_combo
    import router_select

    calls = []

    class _Quota:
        def is_hard_down(self, engine):
            calls.append(engine)
            return engine == "other_down"

    with router_select.selection_session() as session:
        session.quota_loaded = True
        session.quota_manager = object()
        session.hard_down = {"cached_down"}
        monkeypatch.setattr(route_combo, "get_quota_manager", lambda: _Quota())
        assert route_combo._hard_down_blocked("cached_down") is False
        assert route_combo._hard_down_blocked("other_down") is True
        assert calls == ["cached_down", "other_down"]


def test_breaker_disabled_reenable_probed_once_per_session(monkeypatch):
    import circuit_breaker
    import engine_states
    import route_combo
    import router_select

    probes = []

    class _Breaker:
        def status(self, engine):
            return {"state": engine_states.BREAKER_DISABLED, "cooldown_remain": 0}

        def try_reenable_disabled(self, engine):
            probes.append(engine)
            return True, "half_open_reenable"

    monkeypatch.setattr(circuit_breaker, "get_breaker", lambda: _Breaker())
    with router_select.selection_session():
        assert route_combo._breaker_blocked("disabled_eng") is True
        assert route_combo._breaker_blocked("disabled_eng") is True
    assert probes == ["disabled_eng"]

    route_combo._breaker_blocked("disabled_eng")
    assert probes == ["disabled_eng", "disabled_eng"]


def test_quota_hard_down_engines_matches_expected_candidates():
    import threading
    import time
    import quota

    now = time.time()
    qm = quota.QuotaManager.__new__(quota.QuotaManager)
    qm._lock = threading.RLock()
    qm._profiles = {
        "limit_down": {"limit": 2, "period": "day"},
        "limit_ok": {"limit": 5, "period": "day"},
        "budget_down": {"budget_amount": 1.0, "period": "month"},
        "unlimited": {},
        "remote_down": {},
    }
    qm._state = {
        "limit_down": {"used": 2, "cost_used": 0.0, "last_reset": now},
        "limit_ok": {"used": 1, "cost_used": 0.0, "last_reset": now},
        "budget_down": {"used": 0, "cost_used": 1.5, "last_reset": now},
        "unlimited": {"used": 999999, "cost_used": 999999.0, "last_reset": now},
        "remote_down": {"used": 0, "cost_used": 0.0, "last_reset": now,
                        "remote_exhausted": {"until": now + 3600, "reason": "quota"}},
    }
    qm._fresh_locked = lambda engine=None: None
    assert qm.hard_down_engines() == {"limit_down", "budget_down", "remote_down"}


def test_stamp_ttl_file_cache_keeps_env_precedence(monkeypatch):
    import config
    import engine_env

    config._stamp_ttl_file_cache = None
    monkeypatch.delenv("ARGO_CONFIG_STAMP_TTL_S", raising=False)
    calls = []

    def fake_get_env(name):
        calls.append(name)
        return "2"

    monkeypatch.setattr(engine_env, "get_env", fake_get_env)
    assert config._stamp_ttl() == 2.0
    assert config._stamp_ttl() == 2.0
    assert calls == ["ARGO_CONFIG_STAMP_TTL_S"]

    monkeypatch.setenv("ARGO_CONFIG_STAMP_TTL_S", "0.5")
    assert config._stamp_ttl() == 0.5
    assert calls == ["ARGO_CONFIG_STAMP_TTL_S"]
    config._stamp_ttl_file_cache = None


def test_selection_session_bounds_breaker_and_config_stats(monkeypatch):
    """单次 route_query 会话内，circuit_breaker.json 最多 stat 1 次（非 19 次），config stat 明显收敛。"""
    import os
    import route

    route.route_query("warmup session stat test")
    orig_stat = os.stat
    counts: dict[str, int] = {}

    def counting_stat(p, *a, **kw):
        name = os.path.basename(str(p))
        counts[name] = counts.get(name, 0) + 1
        return orig_stat(p, *a, **kw)

    monkeypatch.setattr(os, "stat", counting_stat)
    route.route_query("rust async tokio performance")
    assert counts.get("circuit_breaker.json", 0) <= 1, f"circuit_breaker.json stat 过多: {counts}"
    assert counts.get("config.yaml", 0) + counts.get("config.local.yaml", 0) <= 14, f"config stat 过多: {counts}"


def test_route_cache_code_stamp_narrowed_to_routing_modules(monkeypatch):
    """_code_stamp 只 stat 路由决策相关模块（<=25 个），不扫 scripts/*.py 全量 280 文件。"""
    import os
    import route_cache

    monkeypatch.setattr(route_cache, "_CODE_STAMP_MEMO", None)
    orig_stat = os.stat
    stat_count = 0

    def counting_stat(p, *a, **kw):
        nonlocal stat_count
        stat_count += 1
        return orig_stat(p, *a, **kw)

    monkeypatch.setattr(os, "stat", counting_stat)
    stamp = route_cache._code_stamp()
    assert len(stamp) == 12
    assert 5 <= stat_count <= 25, f"expected bounded routing module stats, got {stat_count}"
