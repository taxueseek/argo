#!/usr/bin/env python3
"""test_plan_ab_architecture.py — 方案 A + 方案 B 架构优化回归与性质测试。"""
from __future__ import annotations

import os
import random
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import engine_state_store as ess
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


class TestEngineStateStore(unittest.TestCase):
    def test_thompson_score_monotonicity_and_latency(self):
        good = ess.thompson_score(20, 1, latency_ms=500, deterministic=True)
        bad = ess.thompson_score(1, 20, latency_ms=500, deterministic=True)
        slow = ess.thompson_score(20, 1, latency_ms=8000, deterministic=True)
        self.assertGreater(good, bad)
        self.assertGreater(good, slow)
        self.assertGreaterEqual(bad, 0.0)
        self.assertLessEqual(good, 1.0)

    def test_thompson_sampling_with_seeded_rng(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYTEST_CURRENT_TEST", None)
            s1 = ess.thompson_score(5, 2, latency_ms=1000, deterministic=False, rng=random.Random(42))
            s2 = ess.thompson_score(5, 2, latency_ms=1000, deterministic=False, rng=random.Random(42))
            self.assertEqual(s1, s2)
            self.assertGreater(s1, 0.0)

    def test_is_engine_available_short_circuits_quarantined(self):
        with patch("source_lifecycle.is_quarantined", return_value=True):
            ok, reason = ess.is_engine_available("demo_src")
            self.assertFalse(ok)
            self.assertEqual(reason, "quarantined")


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


if __name__ == "__main__":
    unittest.main()
