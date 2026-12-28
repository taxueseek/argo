#!/usr/bin/env python3
"""test_research_bench.py — research_bench.py 离线确定性单测。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "eval"))

import research_bench as rb  # noqa: E402

TASKS_DIR = ROOT / "tools" / "eval" / "research_bench" / "tasks"


def _fixture(task_id: str, name: str) -> dict:
    path = TASKS_DIR / task_id / name / "dossier.json"
    return json.loads(path.read_text(encoding="utf-8"))


class TestScoringContract(unittest.TestCase):
    def test_oracle_scores_full_on_every_task(self):
        for task_dir in rb.list_tasks(TASKS_DIR):
            task = rb.load_task(task_dir)
            res = rb.score_dossier(_fixture(task["id"], "oracle"), task, task["_corpus"])
            self.assertEqual(res["metrics"], {m: 1.0 for m in rb.METRICS}, task["id"])

    def test_nop_scores_zero_on_every_task(self):
        for task_dir in rb.list_tasks(TASKS_DIR):
            task = rb.load_task(task_dir)
            res = rb.score_dossier(_fixture(task["id"], "nop"), task, task["_corpus"])
            self.assertEqual(res["metrics"], {m: 0.0 for m in rb.METRICS}, task["id"])

    def test_bad_scores_below_oracle_and_below_half(self):
        for task_dir in rb.list_tasks(TASKS_DIR):
            task = rb.load_task(task_dir)
            oracle = rb.score_dossier(_fixture(task["id"], "oracle"), task, task["_corpus"])
            bad = rb.score_dossier(_fixture(task["id"], "bad"), task, task["_corpus"])
            self.assertLess(bad["aggregate"], oracle["aggregate"], task["id"])
            self.assertLess(bad["aggregate"], 0.5, task["id"])

    def test_legacy_metric_cannot_distinguish_oracle_from_bad(self):
        """旧检索口径对 oracle 与 citation-shaped bad 都给满分，新口径能分开。"""
        for task_dir in rb.list_tasks(TASKS_DIR):
            task = rb.load_task(task_dir)
            oracle = rb.legacy_score(_fixture(task["id"], "oracle"), task)
            bad = rb.legacy_score(_fixture(task["id"], "bad"), task)
            self.assertEqual(oracle["legacy"], 1.0, task["id"])
            self.assertEqual(bad["legacy"], 1.0, task["id"])


class TestHelpers(unittest.TestCase):
    def test_text_supports_number_anchor(self):
        self.assertTrue(rb._text_supports("recall@10 = 0.92", "achieves recall@10 = 0.92 on SIFT-1M"))
        self.assertFalse(rb._text_supports("recall@10 = 0.99", "achieves recall@10 = 0.92 on SIFT-1M"))

    def test_identifier_digits_are_not_anchors(self):
        """recall@10 里的 10 不能当数值锚点，否则任意含 recall@10 的主张都会被判支撑。"""
        self.assertEqual(rb._numbers("recall@10 = 0.99"), {"0.99"})
        self.assertEqual(rb._numbers("A100 GPU"), set())

    def test_cluster_count_collapses_wire_copies(self):
        rows = [
            {"url": "https://a.example.com/1", "claim": "Acme reported Q3 2025 revenue growth of 15% year over year, according to a company press release."},
            {"url": "https://b.example.com/2", "claim": "Acme reported Q3 2025 revenue growth of 15% year over year, according to a company press release."},
            {"url": "https://c.example.com/3", "claim": "Independent analysis of Acme filings shows Q3 2025 revenue growth of 12% year over year."},
        ]
        self.assertEqual(rb._cluster_count(rows), 2)

    def test_empty_dossier_is_zero_not_full(self):
        task = rb.load_task(TASKS_DIR / "t01-contradiction")
        res = rb.score_dossier({}, task, task["_corpus"])
        self.assertEqual(res["outcome"], "empty")
        self.assertEqual(res["aggregate"], 0.0)


class TestLiveRun(unittest.TestCase):
    def test_run_one_task_returns_corpus_dossier(self):
        task = rb.load_task(TASKS_DIR / "t01-contradiction")
        dossier, err = rb.run_task(task)
        self.assertIsNone(err)
        self.assertEqual(dossier.get("kind"), "dossier")
        urls = {c.get("url") for c in dossier.get("citations") or []}
        self.assertIn("https://arxiv.org/abs/2501.00001", urls)
        self.assertNotIn("https://www.baidu.com/s?wd=vectra+recall", urls)

    def test_dossier_drops_serp_shell_urls_from_citations_and_sources(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from research_dossier import build_dossier

        rows = [
            {"title": "Primary", "url": "https://arxiv.org/abs/2501.00001", "snippet": "recall@10 = 0.92", "source": "arxiv", "score": 1.0},
            {"title": "Baidu SERP", "url": "https://www.baidu.com/s?wd=vectra", "snippet": "Search results page", "source": "baidu", "score": 0.9},
            {"title": "Google Jump", "url": "https://www.google.com/search?q=vectra", "snippet": "Search results", "source": "google", "score": 0.8},
        ]
        col = {
            "merged_results": list(rows),
            "sub_results": [{"intent": "main", "strategy": "work_package", "query": "q", "results": list(rows)}],
            "total_results": len(rows),
            "engines_used": ["arxiv", "baidu", "google"],
            "elapsed_ms": 10,
        }
        dos = build_dossier("q", col, [])
        self.assertEqual([c["url"] for c in dos["citations"]], ["https://arxiv.org/abs/2501.00001"])
        self.assertEqual([s["url"] for s in dos["sources"]], ["https://arxiv.org/abs/2501.00001"])
        self.assertEqual(dos.get("filtered_shell_count"), 2)

    def test_t02_retraction_flags_conflict_on_live_run(self):
        task = rb.load_task(TASKS_DIR / "t02-retraction")
        dossier, err = rb.run_task(task)
        self.assertIsNone(err)
        res = rb.score_dossier(dossier, task, task["_corpus"])
        self.assertEqual(res["metrics"]["contradiction_handling"], 1.0)

    def test_run_all_tasks_scores_between_zero_and_one(self):
        for task_dir in rb.list_tasks(TASKS_DIR):
            task = rb.load_task(task_dir)
            dossier, err = rb.run_task(task)
            self.assertIsNone(err, task["id"])
            res = rb.score_dossier(dossier, task, task["_corpus"])
            self.assertEqual(res["outcome"], "ok", task["id"])
            self.assertGreater(res["aggregate"], 0.0, task["id"])
            self.assertLessEqual(res["aggregate"], 1.0, task["id"])

    def test_run_is_deterministic(self):
        task = rb.load_task(TASKS_DIR / "t01-contradiction")
        a, _ = rb.run_task(task)
        b, _ = rb.run_task(task)
        self.assertEqual(
            rb.score_dossier(a, task, task["_corpus"])["metrics"],
            rb.score_dossier(b, task, task["_corpus"])["metrics"],
        )


class TestCli(unittest.TestCase):
    def test_acceptance_exits_zero(self):
        self.assertEqual(rb.main(["--acceptance"]), 0)

    def test_list_returns_all_tasks(self):
        self.assertEqual(len(rb.list_tasks(TASKS_DIR)), 4)


if __name__ == "__main__":
    unittest.main()
