#!/usr/bin/env python3
"""多跳仍在用的 seek_fts helper。查询快路已下线，这些断言守活路径。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import seek_fts as fts


class TestSeekFtsHelpers(unittest.TestCase):
    def test_query_fast_path_stays_off(self):
        self.assertFalse(fts.enabled())

    def test_match_query_rewrites_cjk_and_camel(self):
        self.assertIsNone(fts._build_match_query("   "))
        self.assertEqual(fts._build_match_query("空气"), '"空 气"')
        self.assertEqual(
            fts._build_match_query("cacheKey"),
            '("cacheKey"* OR ("cache"* AND "key"*))',
        )


if __name__ == "__main__":
    unittest.main()
