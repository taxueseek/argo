#!/usr/bin/env python3
"""一手源左移回归：预设查询带官方域名、官方主机白名单、deep source_leads 主机分层。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import research_control as rc  # noqa: E402
import research_dossier as rd  # noqa: E402
import wide_research_presets as wrp  # noqa: E402


class TestPrimarySourceLeftShift(unittest.TestCase):
    def test_industry_tracks_require_official_domains_leftmost(self) -> None:
        tracks = wrp.build_industry_tracks("固态电池产业链", 4)
        by_id = {t["id"]: t for t in tracks}
        self.assertIn("site:gov.cn OR site:stats.gov.cn", by_id["track-market-sizing"]["question"])
        self.assertIn("site:cninfo.com.cn OR site:gov.cn", by_id["track-value-chain"]["question"])
        self.assertIn("site:cninfo.com.cn OR site:gov.cn", by_id["track-competition-model"]["question"])
        self.assertIn("site:gov.cn OR site:flk.npc.gov.cn", by_id["track-drivers-trends"]["question"])
        self.assertTrue(all("zhihu" not in (t.get("engines_boost") or []) for t in tracks))
        self.assertTrue(any("cninfo" in (t.get("engines_boost") or []) for t in tracks))

    def test_primary_hosts_include_official_filings_and_docs(self) -> None:
        self.assertTrue(rc.is_primary_host("static.cninfo.com.cn"))
        self.assertTrue(rc.is_primary_host("www.gov.cn"))
        self.assertTrue(rc.is_primary_host("docs.gptr.dev"))
        self.assertTrue(rc.is_primary_host("www.anthropic.com"))
        self.assertFalse(rc.is_primary_host("zhuanlan.zhihu.com"))
        self.assertFalse(rc.is_primary_host("finance.eastmoney.com"))

    def test_cost_question_not_misclassified_as_industry(self) -> None:
        info = wrp.explain_preset_detection("GPT Researcher 一次研究报告的成本是多少")
        self.assertEqual(info["preset"], "general", info)
        self.assertEqual(wrp.explain_preset_detection("新能源汽车出海关税壁垒与海外产能布局")["preset"], "industry")
        self.assertEqual(wrp.explain_preset_detection("欧洲四天工作制试点国家的真实效果与反对声音")["preset"], "general")

    def test_source_leads_use_host_primary_not_engine_name(self) -> None:
        sub_results = [{
            "intent": "定义",
            "results": [
                {"url": "https://arxiv.org/abs/2506.11763", "source": "anysearch", "title": "paper", "snippet": "snippet"},
                {"url": "https://example.com/a", "source": "anysearch", "title": "blog", "snippet": "snippet"},
            ],
        }]
        leads = rd._build_source_leads(sub_results, None)
        self.assertEqual(leads[0]["evidence_tier"], "primary")
        self.assertIn("host_primary", leads[0]["verification_method"])
        self.assertNotEqual(leads[1]["evidence_tier"], "primary")


if __name__ == "__main__":
    unittest.main()
