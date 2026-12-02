#!/usr/bin/env python3
"""test_redskill_engine.py — redskill 引擎过期缓存刷新失败降级契约测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "redskill"))

import redskill_engine as re_mod  # noqa: E402


class TestRedskillStaleFallback(unittest.TestCase):
    def test_stale_cache_falls_back_when_refresh_fails(self) -> None:
        """缓存过期且远端刷新失败时（非 force），降级返回旧缓存而不抛 traceback。"""
        stale = {"dataDate": "2020-01-01", "allSkills": [{"skill_id": 1, "name": "demo"}]}
        with patch.object(re_mod, "_read_cache", return_value=stale), \
             patch.object(re_mod, "_download", side_effect=OSError("HTTP 403 Forbidden")):
            got = re_mod._load_data(force=False)
        self.assertEqual(got, stale)

    def test_force_update_propagates_download_error(self) -> None:
        """显式 force=True 刷新失败时必须抛错，不得静默吞掉手动更新失败。"""
        stale = {"dataDate": "2020-01-01", "allSkills": []}
        with patch.object(re_mod, "_read_cache", return_value=stale), \
             patch.object(re_mod, "_download", side_effect=OSError("HTTP 403 Forbidden")):
            with self.assertRaises(OSError):
                re_mod._load_data(force=True)

    def test_no_cache_and_download_fail_propagates_error(self) -> None:
        """无本地缓存且远端下载失败时必须抛错，不得静默返回空壳。"""
        with patch.object(re_mod, "_read_cache", return_value=None), \
             patch.object(re_mod, "_download", side_effect=OSError("network down")):
            with self.assertRaises(OSError):
                re_mod._load_data(force=False)


if __name__ == "__main__":
    unittest.main()
