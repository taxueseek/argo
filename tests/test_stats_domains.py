#!/usr/bin/env python3
"""stats_cli._domains_summary 单元测试（mock 日志，无网络）。

契约：只读聚合、只取域名丢路径与查询串、达阈值且无档案才给建档建议、
已有档案不重复建议、搜索域口径明示为路由域代理。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import stats_cli  # noqa: E402
import usage_log  # noqa: E402


class TestDomainsSummary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patcher = patch.dict(os.environ, {"ARGO_USAGE_LOG_DIR": self.tmp.name,
                                                  "ARGO_USAGE_LOG": "1",
                                                  "ARGO_STATE_DIR": self.tmp.name})
        self._patcher.start()
        usage_log.suppress(False)
        self._seed()

    def tearDown(self):
        usage_log.suppress(False)
        self._patcher.stop()
        self.tmp.cleanup()

    def _seed(self):
        # fetch 流：同一站不同路径与查询串，只应聚合成一个 host
        for u in ["https://ex.com/a?token=secret123", "https://ex.com/b",
                  "https://ex.com/c?x=1", "http://ex.com/d",
                  "https://other.site/page"]:
            usage_log.emit("fetch", {"url": u, "fetch_method": "mock", "length": 10})
        # cache_hit 流：路由域代理计数
        for _ in range(3):
            usage_log.emit("cache_hit", {"domain": "chinese_general", "query": "q"})

    def test_fetch_domains_strip_path_and_query(self):
        s = stats_cli._domains_summary(100, suggest_threshold=3)
        hosts = dict(s["fetch_domains"])
        self.assertEqual(hosts["ex.com"], 4)
        self.assertEqual(hosts["other.site"], 1)
        # 路径与查询串不出现在任何输出键中（host 级聚合丢路径、丢查询串）
        blob = str(s)
        self.assertNotIn("token=secret123", blob)
        self.assertNotIn("secret123", blob)
        # 建议按 origin（scheme://host）给：http 与 https 是两个不同 origin，
        # https 聚了 3 条（a/b/c），http 1 条未达阈值 3
        self.assertEqual(s["profile_suggestions"][0]["origin"], "https://ex.com")
        self.assertEqual(s["profile_suggestions"][0]["fetch_count"], 3)

    def test_suggestion_respects_threshold_and_existing_profile(self):
        s = stats_cli._domains_summary(100, suggest_threshold=5)
        self.assertEqual(s["profile_suggestions"], [])
        # 已有档案 → 不再建议（模拟 site 档案落盘）
        import site_profile as sp
        profile = {"site": "https://ex.com", "kind": "static-content",
                   "checked_at": "2026-12-21T00:00:00Z",
                   "expires_at": "2026-12-28T00:00:00Z", "freshness": "fresh",
                   "checks": [], "probes": {}}
        data = sp._load(); data["sites"]["https://ex.com"] = profile; sp._save(data)
        s2 = stats_cli._domains_summary(100, suggest_threshold=3)
        origins = [x["origin"] for x in s2["profile_suggestions"]]
        self.assertNotIn("https://ex.com", origins)

    def test_search_domains_are_route_domain_proxy(self):
        s = stats_cli._domains_summary(100)
        self.assertEqual(dict(s["search_domains"])["chinese_general"], 3)
        self.assertIn("代理", s["note"])

    def test_empty_logs_yield_empty_summary(self):
        with tempfile.TemporaryDirectory() as empty:
            with patch.dict(os.environ, {"ARGO_USAGE_LOG_DIR": empty}):
                s = stats_cli._domains_summary(50)
        self.assertEqual(s["fetch_domains"], [])
        self.assertEqual(s["profile_suggestions"], [])


if __name__ == "__main__":
    unittest.main()
