#!/usr/bin/env python3
"""ego-search query 归一化前处理单测（保持一致 argo 核心 query_enhance）"""
from __future__ import annotations
import sys, unittest
from pathlib import Path
SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

import importlib.util as _ilu  # noqa: E402


def _load_search_module():
    """以唯一模块名加载子技能主脚本，避免与主仓 scripts/search.py 同名冲突（2026-12-19 改名 search.py 后必须）。"""
    _spec = _ilu.spec_from_file_location(
        "argo_search_subskill_main", SCRIPTS / "search.py",
        submodule_search_locations=None)
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    return _mod
sys.path.insert(0, str(SCRIPTS))
es = _load_search_module()
class TestQueryNormalize(unittest.TestCase):
    def test_full_width_to_half(self): self.assertEqual(es._normalized_query("“GPT-5”，价格"), '"GPT-5",价格')
    def test_slash_split(self): self.assertEqual(es._normalized_query("LongCat-2.0/1.6 万亿"), "LongCat-2.0 1.6 万亿")
    def test_keep_platform_syntax(self): self.assertEqual(es._normalized_query('from:OpenAI "GPT-5" filter:images'), 'from:OpenAI "GPT-5" filter:images')
    def test_plain_unchanged(self): self.assertEqual(es._normalized_query("openai api"), "openai api")
    def test_plain_slash_not_split(self): self.assertEqual(es._normalized_query("a/b c"), "a/b c")
    def test_import_fallback(self):
        orig = es.normalize_query
        try:
            es.normalize_query = None; self.assertEqual(es._normalized_query("a/b c"), "a/b c"); self.assertEqual(es._normalized_query("LongCat-2.0/1.6"), "LongCat-2.0/1.6")
        finally:
            es.normalize_query = orig
    def test_core_scripts_path_is_argo_root(self): self.assertTrue(es._CORE_SCRIPTS.exists(), es._CORE_SCRIPTS); self.assertEqual(es._CORE_SCRIPTS.name, "scripts")
if __name__ == "__main__": unittest.main()
