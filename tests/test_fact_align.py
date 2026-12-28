#!/usr/bin/env python3
"""test_fact_align.py — fact_align.py 离线确定性单测（ratio 指标分组 / version 取代）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from fact_align import align_facts, extract_facts  # noqa: E402


def _r(title: str, snippet: str, url: str) -> dict:
    return {"title": title, "snippet": snippet, "url": url}


class TestRatioFacts(unittest.TestCase):
    def test_extract_ratio_with_metric(self):
        facts = extract_facts("Vectra achieves recall@10 = 0.92 with HNSW")
        self.assertIn(("ratio", "0.92"), facts)

    def test_ratio_conflict_same_metric(self):
        results = [
            _r("A", "recall@10 = 0.92 on SIFT-1M", "https://a.example.com/x"),
            _r("B", "recall@10 = 0.87 at 1200 QPS", "https://b.example.com/y"),
            _r("C", "recall@10 up to 0.95", "https://c.example.com/z"),
        ]
        out = align_facts(results, mode="auto", depth="deep")
        self.assertIsNotNone(out)
        ratio = [c for c in out["fact_conflicts"] if c["type"] == "ratio"]
        self.assertEqual(len(ratio), 1)
        self.assertEqual(ratio[0]["metric"], "recall@10")
        self.assertEqual({v["value"] for v in ratio[0]["values"]}, {"0.92", "0.87", "0.95"})

    def test_ratio_different_metrics_not_conflict(self):
        results = [
            _r("A", "effect size 0.02 in 400 adults", "https://a.example.com/x"),
            _r("B", "p=0.41 not significant", "https://b.example.com/y"),
            _r("C", "no effect found", "https://c.example.com/z"),
        ]
        out = align_facts(results, mode="auto", depth="deep")
        self.assertIsNotNone(out)
        self.assertEqual([c for c in out["fact_conflicts"] if c["type"] == "ratio"], [])

    def test_identifier_digits_are_not_ratio_anchors(self):
        facts = extract_facts("recall@10 = 0.99")
        self.assertIn(("ratio", "0.99"), facts)
        self.assertNotIn(("ratio", "10"), facts)


class TestVersionSupersede(unittest.TestCase):
    def test_supersede_is_not_conflict(self):
        results = [
            _r("FooSpec 2.3", "FooSpec version 2.3 was released on 2025-06-01. It supersedes version 2.1.", "https://spec.example.org/v2.3"),
            _r("FooSpec 2.1 blog", "FooSpec 2.1 is the current version, released in 2024.", "https://blog.example.com/2-1"),
            _r("SERP", "Search results page for FooSpec latest version.", "https://www.baidu.com/s?wd=FooSpec"),
        ]
        out = align_facts(results, mode="auto", depth="deep")
        self.assertIsNotNone(out)
        self.assertEqual(out["fact_conflicts"], [])

    def test_plain_version_conflict_still_detected(self):
        results = [
            _r("A", "版本 v1.2", "https://a.example.com/x"),
            _r("B", "版本 v2.0", "https://b.example.com/y"),
            _r("C", "版本 v1.2", "https://c.example.com/z"),
        ]
        out = align_facts(results, mode="auto", depth="deep")
        self.assertIsNotNone(out)
        self.assertIn("version", {c["type"] for c in out["fact_conflicts"]})


class TestMinResults(unittest.TestCase):
    def test_two_sources_can_conflict(self):
        results = [
            _r("A", "营收同比增长 15%", "https://a.example.com/x"),
            _r("B", "营收同比增长 12%", "https://b.example.com/y"),
        ]
        out = align_facts(results, min_results=2, mode="auto", depth="deep")
        self.assertIsNotNone(out)
        self.assertIn("percent", {c["type"] for c in out["fact_conflicts"]})

    def test_default_threshold_still_three(self):
        results = [
            _r("A", "营收同比增长 15%", "https://a.example.com/x"),
            _r("B", "营收同比增长 12%", "https://b.example.com/y"),
        ]
        self.assertIsNone(align_facts(results, mode="auto", depth="deep"))


class TestRetractionConflict(unittest.TestCase):
    def test_retraction_notice_flags_conflict_even_on_same_journal_domain(self):
        results = [
            _r(
                "Original 2023 study",
                "Daily X supplementation improved memory score by 20% in 120 adults.",
                "https://journal.example.org/x-memory-2023",
            ),
            _r(
                "Retraction notice 2024",
                "The 2023 study on X and memory was retracted because the primary data were fabricated.",
                "https://journal.example.org/x-memory-retraction",
            ),
        ]
        out = align_facts(results, min_results=2, mode="auto", depth="deep")
        self.assertIsNotNone(out)
        retr = [c for c in out["fact_conflicts"] if c["type"] == "retraction"]
        self.assertEqual(len(retr), 1)
        vals = {v["value"] for v in retr[0]["values"]}
        self.assertEqual(vals, {"retracted", "unretracted_claim"})

    def test_chinese_retraction_and_debunk_signal_flags_conflict(self):
        results = [
            _r("某研究称喝咖啡可逆转衰老", "实验称每日三杯可提升指标 18%", "https://a.example.com/study"),
            _r("期刊撤稿声明", "该论文因数据造假已撤稿，结论不成立", "https://b.example.com/notice"),
        ]
        out = align_facts(results, min_results=2, mode="auto", depth="deep")
        self.assertIsNotNone(out)
        self.assertIn("retraction", {c["type"] for c in out["fact_conflicts"]})

    def test_all_retraction_notices_without_original_claim_do_not_self_conflict(self):
        results = [
            _r("Retraction A", "Study was retracted due to fabricated data.", "https://a.example.com/1"),
            _r("Retraction B", "Notice of retraction: paper withdrawn.", "https://b.example.com/2"),
        ]
        out = align_facts(results, min_results=2, mode="auto", depth="deep")
        conflicts = (out or {}).get("fact_conflicts") or []
        self.assertEqual([c for c in conflicts if c["type"] == "retraction"], [])


if __name__ == "__main__":
    unittest.main()
