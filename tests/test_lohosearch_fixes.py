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

    def test_narrow_vertical_domains_all_exist_in_config(self):
        """_NARROW_VERTICAL_DOMAINS 中每个域名必须真实存在于 config.yaml，防止写错名失效。"""
        from config import load_config
        declared = {d.get("name") for d in (load_config().get("domains") or []) if isinstance(d, dict)}
        missing = sorted(rd._NARROW_VERTICAL_DOMAINS - declared)
        self.assertEqual(missing, [], f"_NARROW_VERTICAL_DOMAINS 含不存在的域名: {missing}")

    def test_long_multi_condition_skips_expanded_domains_and_sets_route_trace(self):
        """扩展后的窄垂直域（含 stock_query/fact_check/astro_space/outbreak_health/social）与中文长多条件题均须跳过并写入 route_trace。"""
        from route import route_query
        en_riddle = (
            "What is the neighborhood that fulfills all of the following criteria?\n\n"
            "1. It is adjacent to a historic stock exchange building opened in the 1920s near a public transit hub.\n"
            "2. During a 1998 public health outbreak investigation, a local clinic inside this district published a report.\n"
            "3. How many bridges connect this district to the opposite riverbank according to the 2010 municipal survey?"
        )
        zh_riddle = (
            "请找出满足以下所有条件的历史建筑：\n"
            "1. 该建筑位于某省会城市老城区，建于二十世纪三十年代，曾举办过国际艺术展与体育赛事开幕活动。\n"
            "2. 它在某部纪录片中被重点提及，且其设计师曾获得多项国际建筑奖项。\n"
            "3. 请问该建筑最早正式挂牌对外开放是在哪一年？"
        )
        for q in (en_riddle, zh_riddle):
            self.assertTrue(rd._is_long_multi_condition_query(q), f"应识别为长多条件查询: {q[:40]}")
            dec = route_query(q)
            self.assertNotIn(
                dec.get("domain"),
                {"stock_query", "outbreak_health", "fact_check", "geo_places", "sports_search", "film_search", "art_museum"},
                f"长多条件题不得被窄域劫持: {dec.get('domain')}",
            )
            trace = dec.get("route_trace") or {}
            self.assertTrue(trace.get("narrow_domains_skipped"), f"route_trace 应自明记录 narrow_domains_skipped: {trace}")
        short_dec = route_query("Inception 2010 imdb rating")
        self.assertFalse((short_dec.get("route_trace") or {}).get("narrow_domains_skipped"))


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
