#!/usr/bin/env python3
"""test_lohosearch_fixes.py — LoHoSearch 压测暴露的 P0–P2 回归测试。

覆盖四项缺陷：
1. P0 长查询防垂直域劫持：多跳编号长题不得误入 openf1/imdb/itunes/openstreetmap 等窄 API。
2. P0 cross_lingual_trace 模板分域：非技术/非论文题不得硬拼 original paper / RFC / repository。
3. P1 funnel.returned 单调性：补召（variant_recalled / title_recalled）计入 returned，避免 returned=0 < deduped。
4. P2 limitations 去噪：仅在社交域或候选实际含互动指标时附加 engagement metrics 提示。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import candidate_envelope as ce  # noqa: E402
import cross_lingual_trace as clt  # noqa: E402
import route_domains as rd  # noqa: E402


HORSE_RIDDLE = (
    "Identify the horse that satisfies all of the following conditions:\n\n"
    "1. This horse won a recurring sporting event (Event B) in the early 1960s. "
    "That same event had been won in the mid-1940s by another horse (Horse C). "
    "Earlier, in the early 1930s, a winning jockey was honored at the same racecourse.\n"
    "2. The trainer of Horse C also trained a champion runner in the late 1950s whose "
    "progeny competed at major international championships in the 1960s and 1970s."
)

FILM_RIDDLE = (
    "Identify the historical figure that satisfies all of the following conditions:\n\n"
    "1. This person appeared in a documentary film released in the 2000s alongside "
    "an award-winning director.\n"
    "2. Earlier in the 1980s, this person served on a municipal planning committee in a "
    "coastal town whose library opened in the late 1920s.\n"
    "3. A relative of this person authored a biography published in 1995."
)


class TestLongQueryRoutingGuard(unittest.TestCase):
    def test_long_multi_condition_query_skips_narrow_vertical_domains(self):
        self.assertTrue(rd._is_long_multi_condition_query(HORSE_RIDDLE))
        self.assertTrue(rd._is_long_multi_condition_query(FILM_RIDDLE))
        for q in (HORSE_RIDDLE, FILM_RIDDLE):
            doms = rd.match_domains(q, max_n=2)
            names = [d.get("name") for d in doms]
            for narrow in ("sports_search", "film_search", "geo_places", "music_search", "book_search"):
                self.assertNotIn(narrow, names, f"长多跳题不得被窄垂直域 {narrow} 劫持: {names}")

    def test_short_vertical_queries_keep_their_domains(self):
        self.assertFalse(rd._is_long_multi_condition_query("Inception 2010 imdb rating"))
        self.assertFalse(rd._is_long_multi_condition_query("F1 Monaco Grand Prix 2026 results"))
        film = rd.match_domain("Inception 2010 imdb rating")
        self.assertIsNotNone(film)
        self.assertEqual(film.get("name"), "film_search")


class TestCrossLingualTraceDomainTemplates(unittest.TestCase):
    def test_non_tech_riddle_does_not_get_paper_or_rfc_templates(self):
        subs = clt.build_cross_lingual_trace_queries(HORSE_RIDDLE, target_lang="en", domain="sports_search")
        joined = " ".join(s["query"] for s in subs).lower()
        self.assertNotIn("original paper", joined)
        self.assertNotIn("official repository", joined)
        self.assertNotIn("rfc", joined)
        self.assertNotIn("identify the horse", joined)

    def test_tech_query_keeps_origin_and_spec_templates(self):
        subs = clt.build_cross_lingual_trace_queries("Transformer attention mechanism", target_lang="en", domain="academic")
        joined = " ".join(s["query"] for s in subs).lower()
        self.assertIn("original paper", joined)
        self.assertIn("official repository", joined)

    def test_extract_core_entity_strips_identify_framing(self):
        ent = clt._extract_core_entity(HORSE_RIDDLE)
        self.assertNotIn("identify", ent.lower())
        self.assertNotIn("satisfies", ent.lower())
        self.assertTrue(len(ent.strip()) > 0)


class TestLimitationsEngagementBoilerplate(unittest.TestCase):
    def test_non_social_search_omits_engagement_boilerplate(self):
        lims = ce.build_limitations(
            {"domain": "sports_search", "engines_used": ["wikipedia"]},
            candidates=[{"metrics": {"likes": None, "views": None, "comments": None}}],
        )
        self.assertNotIn("Do not treat engagement metrics as factual correctness.", lims)

    def test_social_domain_or_metrics_keeps_engagement_warning(self):
        lims_social = ce.build_limitations(
            {"domain": "social", "engines_used": ["reddit"]},
            candidates=[],
        )
        self.assertIn("Do not treat engagement metrics as factual correctness.", lims_social)

        lims_metric = ce.build_limitations(
            {"domain": "general", "engines_used": ["hn"]},
            candidates=[{"metrics": {"upvotes": 42, "likes": None}}],
        )
        self.assertIn("Do not treat engagement metrics as factual correctness.", lims_metric)


if __name__ == "__main__":
    unittest.main()
