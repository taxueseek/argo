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
