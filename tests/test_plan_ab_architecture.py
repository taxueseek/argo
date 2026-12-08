#!/usr/bin/env python3
"""test_plan_ab_architecture.py — 方案 A + 方案 B 架构优化回归与性质测试。"""
from __future__ import annotations

import importlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import local_image
import pipeline_stages as ps
import rank_signals as rs
import search_outcome as so
import semantic_evidence as sem
import source_canary


class TestSearchOutcomeContract(unittest.TestCase):
    def test_make_error_outcome_and_passthrough(self):
        out = so.make_error_outcome("demo", "HTTP 503", source="demo")
        self.assertTrue(so.is_search_outcome(out))
        self.assertEqual(out["items"], [])
        self.assertEqual(out["errors"], [{"engine": "demo", "error": "HTTP 503", "source": "demo"}])
        norm = so.normalize_engine_rows("demo", out)
        self.assertEqual(norm["items"], [])
        self.assertEqual(norm["errors"][0]["error"], "HTTP 503")

    def test_empty_error_rejected(self):
        with self.assertRaises(ValueError):
            so.make_error_outcome("demo", "   ")


class TestDormantCapabilitiesEnabled(unittest.TestCase):
    def test_semantic_evidence_auto_mode_with_and_without_key(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARGO_SEMANTIC_EVIDENCE", None)
            with patch.object(sem, "_config", return_value={"enabled": "auto"}):
                with patch.object(sem, "_has_any_semantic_key", return_value=True):
                    self.assertTrue(sem.enabled())
                with patch.object(sem, "_has_any_semantic_key", return_value=False):
                    self.assertFalse(sem.enabled())

    def test_semantic_evidence_explicit_off_overrides_auto(self):
        with patch.dict(os.environ, {"ARGO_SEMANTIC_EVIDENCE": "0"}):
            with patch.object(sem, "_config", return_value={"enabled": "auto"}):
                with patch.object(sem, "_has_any_semantic_key", return_value=True):
                    self.assertFalse(sem.enabled())

    def test_local_image_explicit_flags_and_auto(self):
        with patch.dict(os.environ, {"ARGO_LOCAL_IMAGE": "0"}):
            self.assertFalse(local_image.local_image_enabled())
        with patch.dict(os.environ, {"ARGO_LOCAL_IMAGE": "1"}):
            self.assertTrue(local_image.local_image_enabled())
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARGO_LOCAL_IMAGE", None)
            with patch.object(local_image, "vision_available", return_value=False):
                self.assertFalse(local_image.local_image_enabled())

    def test_canary_background_skips_in_pytest(self):
        self.assertFalse(source_canary.maybe_run_background_canary())


class TestNoParallelStateAggregator(unittest.TestCase):
    """engine_state_store 已删除：它的两个聚合器与既有单一真源重复。

    回退测试：把 scripts/engine_state_store.py 放回去，本类必须挂。
    重复点：
      - is_engine_available 只查 4 项（隔离/准入/熔断/配额），而
        route_combo.is_engine_routable 查 7 项，多出 enabled、外部依赖、
        语言可达、已证实死源、配额硬耗尽。接上去等于把有过实测事故的
        判据丢掉（缺 xhs CLI 仍被路由到首位，由 fallback 悄悄接管）。
      - get_engine_state 与 engine_status.engine_detail 同口径，后者已在
        engine_status 里同时给出准入/熔断/配额/隔离/自适应分。
      - rank_candidates_by_state 用 score×samples 反推伯努利计数，而
        score 是 success_rate × latency × cost × quality 四因子乘积：
        延迟被算两次，成本与质量被误当成功率，(1-score) 也不是失败数。
    """

    def test_parallel_aggregator_module_is_gone(self):
        self.assertFalse(
            (ROOT / "scripts" / "engine_state_store.py").exists(),
            "engine_state_store.py 不应复活：状态聚合已有 route_combo 与 "
            "engine_status 两个单一真源")
        with self.assertRaises(ImportError):
            importlib.import_module("engine_state_store")

    def test_routable_predicate_still_covers_quarantine_and_deps(self):
        """幸存的可路由谓词必须仍含隔离与依赖两项（被删模块缺的正是这些）。"""
        import route_combo
        with patch("source_lifecycle.is_quarantined", return_value=True):
            self.assertFalse(route_combo.is_engine_routable("demo_src"))
        with patch.object(route_combo, "_dep_ready", return_value=False):
            self.assertFalse(route_combo.is_engine_routable("demo_src"),
                             "依赖缺失必须挡住路由")


class TestSimhashAndPipelineStages(unittest.TestCase):
    def test_simhash64_near_duplicate_vs_unrelated(self):
        a = "Python asyncio event loop best practices for high concurrency web servers in production"
        b = "Python asyncio event loop best practices for high concurrency web server in production"
        c = "2026 年中国宏观经济增速目标与财政赤字率政策解读报告"
        ha, hb, hc = ps.simhash64(a), ps.simhash64(b), ps.simhash64(c)
        self.assertEqual(ps.simhash64(a), ha)
        self.assertLess((ha ^ hb).bit_count(), 12)
        self.assertGreater((ha ^ hc).bit_count(), 16)

    def test_bm25f_title_boost_and_idf(self):
        docs = [
            ("Python asyncio guide", "General programming overview"),
            ("General programming", "Python asyncio guide in snippet only"),
            ("Cooking recipes", "How to boil water quickly"),
        ]
        scores = rs.bm25_relevance_scores("python asyncio", docs)
        self.assertEqual(len(scores), 3)
        self.assertGreater(scores[0], scores[1])
        self.assertEqual(scores[2], 0.0)

    def test_filter_chain_excludes_terms_and_truncates(self):
        rows = [
            {"title": "Python tutorial", "snippet": "clean guide", "url": "https://a.com/1"},
            {"title": "Python spam", "snippet": "buy now", "url": "https://b.com/2"},
            {"title": "Python docs", "snippet": "official reference", "url": "https://c.com/3"},
        ]
        out, rep, video_scope = ps.run_filter_chain(
            rows,
            decision={},
            pool_limit=10,
            exclude_terms=["spam"],
            time_aware=False,
            since_ts=None,
            until_ts=None,
            since_iso=None,
            until_iso=None,
            domain="general",
            engines=["anysearch"],
            lang_script=set(),
            lang_prefer_rerank_fn=lambda xs, _l: xs,
            apply_time_window_fn=lambda xs, _s, _u: (xs, 0),
            log_fn=lambda _m: None,
        )
        self.assertFalse(video_scope)
        self.assertEqual(rep.excluded_count, 1)
        self.assertEqual(len(out), 2)
        self.assertEqual(rep.funnel_filtered, 2)

    def test_hard_filters_can_run_before_dedupe_cap(self):
        rows = [
            {"title": f"row {i}", "snippet": "body", "url": f"https://e.com/{i}",
             "published_at": 100 if i < 3 else 200}
            for i in range(6)
        ]
        filtered, rep, _ = ps.run_filter_chain(
            rows,
            decision={},
            pool_limit=None,
            exclude_terms=[],
            time_aware=True,
            since_ts=150,
            until_ts=None,
            since_iso=None,
            until_iso=None,
            domain="general",
            engines=["anysearch"],
            lang_script=set(),
            lang_prefer_rerank_fn=lambda xs, _l: xs,
            apply_time_window_fn=lambda xs, _s, _u: ([r for r in xs if r["published_at"] >= 150], 3),
            log_fn=lambda _m: None,
        )
        kept, _deduped, _serp, removed, _image = ps.run_serp_and_dedupe(
            filtered,
            pool_limit=2,
            minhash_dedupe_fn=lambda xs, max_keep: (xs[:max_keep], 0),
            log_fn=lambda _m: None,
        )
        self.assertEqual(rep.time_filtered, 3)
        self.assertEqual(removed, 0)
        self.assertEqual([r["published_at"] for r in kept], [200, 200])


if __name__ == "__main__":
    unittest.main()
