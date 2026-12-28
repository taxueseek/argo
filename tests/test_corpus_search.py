#!/usr/bin/env python3
"""test_corpus_search.py — corpus_search.py 离线确定性单测。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import corpus_search as cs  # noqa: E402

TASKS_DIR = ROOT / "tools" / "eval" / "research_bench" / "tasks"


class TestCorpusSearch(unittest.TestCase):
    def test_load_corpus_reads_task_json(self):
        docs = cs.load_corpus(TASKS_DIR / "t01-contradiction")
        urls = {d["url"] for d in docs}
        self.assertIn("https://arxiv.org/abs/2501.00001", urls)
        self.assertEqual(len(docs), 4)

    def test_search_ranks_number_anchor_first(self):
        hits = cs.search("Vectra recall@10 0.92", TASKS_DIR / "t01-contradiction", 3)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["url"], "https://arxiv.org/abs/2501.00001")
        self.assertEqual(hits[0]["source"], "corpus")

    def test_search_empty_dir_returns_empty(self):
        self.assertEqual(cs.search("anything", ROOT / "tests" / "__no_such_dir__", 3), [])

    def test_numbers_ignore_identifier_digits(self):
        self.assertEqual(cs._numbers("recall@10 = 0.99"), {"0.99"})
        self.assertEqual(cs._numbers("A100 GPU"), set())

    def test_score_doc_ignores_identifier_digits(self):
        doc = {"title": "x", "text": "recall@10 = 0.92 on SIFT-1M"}
        self.assertGreater(cs.score_doc("recall@10 = 0.92", doc), cs.score_doc("recall@10 = 0.99", doc))

    def test_corpus_source_is_primary_tier(self):
        from research_dossier import evidence_tier
        self.assertEqual(evidence_tier("corpus", None), "primary")


if __name__ == "__main__":
    unittest.main()
