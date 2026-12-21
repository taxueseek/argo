#!/usr/bin/env python3
"""test_public_search_bench.py — public_search_bench.py 离线确定性单测。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "eval"))

import public_search_bench as psb  # noqa: E402


class TestUrlAndLeakGuards(unittest.TestCase):
    def test_canonicalize_url_normalizes_scheme_www_fragment_and_tracking(self):
        a = psb.canonicalize_url("https://www.Example.COM/path/page/?utm_source=x&id=2#:~:text=foo")
        b = psb.canonicalize_url("http://example.com/path/page?id=2")
        self.assertEqual(a, "example.com/path/page?id=2")
        self.assertEqual(a, b)

    def test_is_leak_url_blocks_dataset_mirrors(self):
        self.assertTrue(psb.is_leak_url("https://huggingface.co/datasets/OpenStellarTeam/Chinese-SimpleQA/blob/main/chinese_simpleqa.jsonl"))
        self.assertTrue(psb.is_leak_url("https://github.com/Desearch-ai/desearch-search-evals/tree/main"))
        self.assertFalse(psb.is_leak_url("https://zh.wikipedia.org/wiki/%E4%BC%8F%E5%85%94%E7%A9%B4"))

    def test_answer_matches_text_handles_parenthetical_variant(self):
        self.assertTrue(psb.answer_matches_text("tramp steamer (or collier)", "She resembled a tramp steamer built in 1910."))
        self.assertTrue(psb.answer_matches_text("足阳明胃经", "伏兔穴属足阳明胃经。"))
        self.assertFalse(psb.answer_matches_text("足阳明胃经", "手太阴肺经主治咳嗽。"))


class TestEvaluationMetrics(unittest.TestCase):
    def test_evaluate_items_computes_exact_hit_mrr_and_drops_leaks(self):
        items = [
            {
                "id": "q1",
                "question": "Q1",
                "answer": "Alpha",
                "reference_urls": ["https://example.org/a"],
            },
            {
                "id": "q2",
                "question": "Q2",
                "answer": "Beta",
                "reference_urls": ["https://example.org/b"],
            },
        ]

        def fake_runner(query, mode, n, timeout_s):
            if query == "Q1":
                return {
                    "outcome": "ok",
                    "elapsed_ms": 100.0,
                    "results": [
                        # 泄漏源必须在计分前剔除，使第 2 条真实结果顺位到 rank 1
                        {"title": "leaked", "url": "https://huggingface.co/datasets/desearch/desearch-search-evals/x", "snippet": "Alpha"},
                        {"title": "Doc A", "url": "https://www.example.org/a/", "snippet": "contains alpha"},
                    ],
                }
            return {
                "outcome": "partial",
                "elapsed_ms": 300.0,
                "results": [
                    {"title": "unrelated", "url": "https://other.test/1", "snippet": "nothing"},
                    {"title": "unrelated2", "url": "https://other.test/2", "snippet": "still nothing"},
                    {"title": "Doc B", "url": "https://example.org/b", "snippet": "mentions gamma only"},
                ],
            }

        report = psb.evaluate_items(items, fake_runner, dataset="fixture:test", mode="auto", n=10)
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["leaks_dropped"], 1)
        self.assertEqual(report["outcome_counts"], {"ok": 1, "partial": 1})
        # Q1 gold rank=1 (1.0), Q2 gold rank=3 (1/3) → MRR = 0.6667
        self.assertEqual(report["metrics"]["gold_hit_at"]["1"], 0.5)
        self.assertEqual(report["metrics"]["gold_hit_at"]["3"], 1.0)
        self.assertAlmostEqual(report["metrics"]["gold_mrr"], 0.6667, places=4)
        # Q1 answer rank=1 (1.0), Q2 answer not in snippet → MRR = 0.5
        self.assertEqual(report["metrics"]["answer_in_snippet_at"]["1"], 0.5)
        self.assertEqual(report["metrics"]["answer_in_snippet_at"]["10"], 0.5)
        self.assertEqual(report["metrics"]["answer_in_snippet_mrr"], 0.5)
        self.assertEqual(report["latency_ms"]["p50"], 200.0)

    def test_load_jsonl_items_accepts_both_reference_urls_and_urls(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.jsonl"
            lines = [
                json.dumps({"id": "1", "question": "EN?", "answer": "yes", "reference_urls": ["https://a.test"]}),
                json.dumps({"id": "2", "question": "中文？", "answer": "是", "urls": ["https://b.test"]}),
            ]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            loaded = psb.load_jsonl_items(p)
        self.assertEqual(len(loaded), 2)
        self.assertEqual(loaded[0]["reference_urls"], ["https://a.test"])
        self.assertEqual(loaded[1]["reference_urls"], ["https://b.test"])

    def test_print_summary_formats_metrics_cleanly(self):
        from io import StringIO
        import contextlib
        report = {
            "dataset": "simpleqa-verified",
            "mode": "auto",
            "total": 2,
            "leaks_dropped": 0,
            "outcome_counts": {"ok": 2},
            "latency_ms": {"p50": 100.0, "p95": 200.0, "mean": 150.0},
            "metrics": {
                "gold_hit_at": {"1": 0.5, "3": 0.5, "5": 1.0, "10": 1.0},
                "gold_mrr": 0.625,
                "answer_in_snippet_at": {"1": 0.5, "3": 0.5, "5": 0.5, "10": 0.5},
                "answer_in_snippet_mrr": 0.5,
            },
            "note": "proxy",
        }
        buf = StringIO()
        with contextlib.redirect_stdout(buf):
            psb._print_summary(report)
        out = buf.getvalue()
        self.assertIn("gold_hit:  @1=0.500 | @3=0.500 | @5=1.000 | @10=1.000 | MRR=0.625", out)
        self.assertIn("ans_snip*: @1=0.500", out)


if __name__ == "__main__":
    unittest.main()
