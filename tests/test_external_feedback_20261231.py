#!/usr/bin/env python3
"""外部反馈 #100 / #101 回归护栏（2026-12-31 收报，复现自仓库 issue）。

#100 噪声门丢掉短 CJK 与混合书写查询的原生结果（v2.29.0 起的 _query_tokens）：
  - 2 字 CJK/假名/谚文词元被 `len(tok) < 3` 过滤掉 → 查询「医保」词元为空、
    relevance 0、整组原生结果被判 noise；
  - CJK 与相邻拉丁/数字被并成一个词元（`医保2026` / `AI医保` / `PD-1医保`）
    → 页面里对应的中文或拉丁片段都命不中；
  - 反向假通过：「医保 2026」只剩年份词元，只含 `2026` 的无关页拿 1.0 逃过噪声门。

#101 --since/--until 不认 gov_policy 的 `YYYY.MM.DD` 发布日期；且时间窗告警只看
  「有没有 published_at 字段」，把「有日期但都认不出」静默报成 None。

修复后钉住的不变量：
  1. 2 字 CJK/假名/谚文参与相关度；2 字 ASCII（`AI`）照旧排除；
  2. 混合书写按书写系统分段切词，中文段与拉丁段各自可命中；
  3. 查询含内容词元时，只命中年份泛词不算相关；
  4. `YYYY.MM.DD` / `YYYY/MM/DD` 可解析并参与时间窗过滤；
  5. 时间窗告警按「过滤前日期是否可解析」区分三种情形：无字段 / 全不可解析 / 已生效。

同日同类补口（MECE 审计后的第二批）：
  6. 词元切分覆盖 _RANGES 的全部书写系统（西里尔/阿拉伯/泰文等），非拉丁题眼词
     不再因为查询带了年份/拉丁而整个消失；
  7. 数据侧 published_ts 的纯数字形态与年份范围与输入侧 parse_time_value 同口径
     （4/8/10/13 位四形态 + 1900-2100），非承诺位数不再落成 1970/2612/55840 年假日期。

历史外部反馈梳理后的第三批（同类余项）：
  8. 长 CJK 词项不再要求整串连续命中：噪声门相关度与 feeds 过滤共用的单词命中
     口径 cjk_term_hit 容忍粘连年份量词与长词中间 <=2 字插入（第十一批[药品]集采）——
     修复 #18 复现 B 与 #100 附注里「第十一批集采 vs 第十一批药品集采」类脆性；
     二元组覆盖 cjk_term_covered 只留给聚合覆盖守卫（否则「固态电池」会命中「液态电池」）；
  9. serp_guard 的词元切分复用 result_lang 的书写系统切段，假名/谚文/西里尔/阿拉伯
     查询不再因词元为空而整条守卫失效（#18 日语垃圾页、#100 同类）。
"""
import dataclasses
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import pipeline_stages as ps  # noqa: E402
import engines_builders_feeds as ebf  # noqa: E402
import query_signals as qs  # noqa: E402
import result_lang as rl  # noqa: E402
import time_utils as tu  # noqa: E402
from serp_guard import is_junk_serp  # noqa: E402


class TestShortCjkTokens(unittest.TestCase):
    """#100：2 字 CJK/假名/谚文词元必须能成词，2 字 ASCII 仍排除。"""

    def test_two_char_cjk_queries_keep_tokens(self):
        self.assertEqual(rl._query_tokens("医保"), [("医保", 1.0)])
        self.assertEqual(rl._query_tokens("集采"), [("集采", 1.0)])
        self.assertEqual(
            [t for t, _ in rl._query_tokens("药品 医保 目录")],
            ["药品", "医保", "目录"],
        )

    def test_two_char_ascii_stays_excluded(self):
        self.assertEqual(rl._query_tokens("AI"), [])

    def test_two_char_kana_and_hangul_keep_tokens(self):
        self.assertEqual([t for t, _ in rl._query_tokens("天気")], ["天気"])
        self.assertEqual([t for t, _ in rl._query_tokens("서울")], ["서울"])

    def test_three_plus_cjk_regression(self):
        for q in ("医保", "集采", "医保支付标准"):
            self.assertTrue(rl._query_tokens(q), q)

    def test_two_char_cjk_native_page_is_ok(self):
        item = {"title": "医保支付标准落地", "snippet": "国家医保局发布通知"}
        self.assertGreater(rl.relevance("医保", item), 0.9)
        self.assertEqual(
            rl.assess_results("医保", [item], expected_lang="zh")["verdict"], "ok")


class TestMixedScriptTokens(unittest.TestCase):
    """#100：CJK 与相邻拉丁/数字按书写系统分段，互不吞并。"""

    def test_cjk_and_ascii_runs_split(self):
        self.assertEqual([t for t, _ in rl._query_tokens("医保2026")], ["医保", "2026"])
        self.assertEqual([t for t, _ in rl._query_tokens("AI医保")], ["医保"])
        self.assertEqual([t for t, _ in rl._query_tokens("PD-1医保")], ["医保"])
        self.assertEqual([t for t, _ in rl._query_tokens("PD-1 医保")], ["医保"])

    def test_mixed_script_page_matches(self):
        cases = [
            ("医保2026", "2026年医保工作会议"),
            ("人工智能2026", "2026年人工智能发展报告"),
            ("AI医保", "AI在医保中的应用"),
            ("PD-1医保", "PD-1在医保谈判中的进展"),
        ]
        for q, title in cases:
            item = {"title": title, "snippet": ""}
            with self.subTest(q=q):
                self.assertGreater(rl.relevance(q, item), 0.0)
                self.assertEqual(
                    rl.assess_results(q, [item], expected_lang="zh")["verdict"], "ok")


class TestYearOnlyHitsDoNotPass(unittest.TestCase):
    """#100：年份词只能加分，不能单独让无关页通过噪声门。"""

    def test_year_only_page_is_noise_for_mixed_query(self):
        item = {"title": "2026年政府工作报告", "snippet": "全年经济社会发展主要目标任务"}
        self.assertEqual(rl.relevance("医保 2026", item), 0.0)
        self.assertEqual(
            rl.assess_results("医保 2026", [item], expected_lang="zh")["verdict"], "noise")

    def test_year_only_query_still_scores(self):
        item = {"title": "2026年政府工作报告", "snippet": ""}
        self.assertGreater(rl.relevance("2026", item), 0.9)


class TestNoiseGateKeepsShortCjkNativeResults(unittest.TestCase):
    """#100 端到端：2 字中文查询的原生结果被噪声门保留、不触发兜底补搜。"""

    def test_two_char_query_native_results_do_not_fallback(self):
        import search_pipeline as sp

        native = {"title": "医保支付标准落地", "snippet": "国家医保局发布通知",
                  "url": "https://example.gov.cn/policy/1", "_engine": "bing_rss"}
        req = sp._SearchRequest(
            query="医保",
            decision={"features": {"primary_lang": "zh"}},
            engines=["bing_rss"], engines_combo=["bing_rss"], domain="general",
            mode="auto", depth="balanced", timeout=10, max_results=5,
            retrieval_query="医保", parallel=False,
            eff_timeout=10.0, exclude_terms=[], qu=None,
            since_iso=None, until_iso=None, since_ts=None, until_ts=None,
            time_aware=False, skip_cache=False, timing=None,
            on_progress=None, sort="relevance", cache=None,
            engine_label="bing_rss", cache_engine_key="general",
            emit_usage_log=None, breaker=None,
        )
        run = sp._SearchRun(raw_results={"bing_rss": [dict(native)]},
                            engine_outcomes=[], merged=[])

        class _Hooks:
            engine_search = None

            @staticmethod
            def available_engines():
                return {"bing_rss", "local_bing"}

        class _FakeBatch:
            def add(self, engine, success):
                pass

            def flush(self):
                pass

        run = dataclasses.replace(
            run, run_one=lambda eng: (eng, [], [], 1.0),
            ingest=lambda *a: None, quota_batch=_FakeBatch())

        with patch("search_pipeline._fallback_candidates",
                   side_effect=AssertionError("2 字中文查询不应被误判噪声而兜底")):
            out = sp.postprocess(req, run, _Hooks())

        urls = [r.get("url") for r in out.merged]
        self.assertIn(native["url"], urls, "原生结果被噪声门误丢（2 字中文词元为空）")
        self.assertFalse(out.noise_dropped, "2 字中文查询不应产生噪声丢弃台账")


class TestDottedPublishedDates(unittest.TestCase):
    """#101：gov_policy 的 YYYY.MM.DD 日期可解析并参与时间窗过滤。"""

    def test_published_ts_parses_dot_and_slash(self):
        for raw in ("2026.10.23", "2026/10/23"):
            with self.subTest(raw=raw):
                self.assertEqual(
                    tu.published_ts({"published_at": raw}),
                    datetime(2026, 10, 23).timestamp())

    def test_invalid_separator_dates_are_none(self):
        for raw in ("2026.13.40", "2026.10/23", "2026.1.32"):
            with self.subTest(raw=raw):
                self.assertIsNone(tu.published_ts({"published_at": raw}))

    def test_since_filters_gov_policy_rows(self):
        rows = [
            {"title": "a", "published_at": "2026.10.23"},
            {"title": "b", "published_at": "2026.07.23"},
            {"title": "c", "published_at": None},
        ]
        _, _, since_ts, _ = tu.normalize_time_window("2026-12-01", None)
        kept, dropped = tu.apply_time_window(rows, since_ts, None)
        self.assertEqual(dropped, 2)
        self.assertEqual([r["title"] for r in kept], ["c"])

    def test_coverage_splits_dated_and_parseable(self):
        rows = [{"published_at": "2026.10.23"}, {"published_at": "not a date"},
                {"published_at": None}]
        self.assertEqual(tu.published_date_coverage(rows), (2, 1))


class TestTimeFilterWarningReflectsParseability(unittest.TestCase):
    """#101：告警按「过滤前日期是否可解析」分支，不拿字段存在当已过滤。"""

    def _run(self, rows):
        _, _, since_ts, _ = tu.normalize_time_window("2026-12-01", None)
        return ps.run_filter_chain(
            [dict(r) for r in rows],
            decision=None, pool_limit=None, exclude_terms=[],
            time_aware=True, since_ts=since_ts, until_ts=None,
            since_iso="2026-12-01", until_iso=None,
            domain=None, engines=["gov_policy"],
            lang_script={}, lang_prefer_rerank_fn=lambda xs, lang: xs,
            apply_time_window_fn=tu.apply_time_window,
            log_fn=lambda *a, **kw: None,
        )

    def test_gov_policy_dotted_dates_filtered_without_warning(self):
        rows = [
            {"title": "a", "published_at": "2026.10.23"},
            {"title": "b", "published_at": "2026.07.23"},
            {"title": "c", "published_at": None},
        ]
        kept, rep, _ = self._run(rows)
        self.assertEqual(rep.time_filtered, 2)
        self.assertEqual([r["title"] for r in kept], ["c"])
        self.assertIsNone(rep.time_filter_warning, "过滤已生效不应报未过滤")

    def test_unparseable_dates_warn_loudly(self):
        rows = [
            {"title": "x", "published_at": "昨天发布"},
            {"title": "y", "published_at": "2026年10月23日"},
        ]
        kept, rep, _ = self._run(rows)
        self.assertEqual(rep.time_filtered, 0)
        self.assertEqual(len(kept), 2, "认不出的日期行仍宽松保留")
        self.assertIsNotNone(rep.time_filter_warning)
        self.assertIn("无法解析", rep.time_filter_warning)
        self.assertIn("未实际过滤", rep.time_filter_warning)

    def test_missing_dates_warn_original_message(self):
        _, rep, _ = self._run([{"title": "x", "published_at": None}])
        self.assertIsNotNone(rep.time_filter_warning)
        self.assertIn("引擎未返回 published_at", rep.time_filter_warning)

    def test_unparseable_dates_removed_by_other_filter_do_not_crash(self):
        """对抗反例：不可解析日期行被否定词剔掉后，告警不得对残余空集取样本。"""
        rows = [
            {"title": "bad 广告", "published_at": "昨天发布"},
            {"title": "保留行", "published_at": None},
        ]
        _, _, since_ts, _ = tu.normalize_time_window("2026-12-01", None)
        kept, rep, _ = ps.run_filter_chain(
            [dict(r) for r in rows],
            decision=None, pool_limit=None, exclude_terms=["广告"],
            time_aware=True, since_ts=since_ts, until_ts=None,
            since_iso="2026-12-01", until_iso=None,
            domain=None, engines=["gov_policy"],
            lang_script={}, lang_prefer_rerank_fn=lambda xs, lang: xs,
            apply_time_window_fn=tu.apply_time_window,
            log_fn=lambda *a, **kw: None,
        )
        self.assertEqual([r["title"] for r in kept], ["保留行"])
        self.assertIn("无法解析", rep.time_filter_warning)


class TestAllScriptQueryTokens(unittest.TestCase):
    """#100 同类补口：非拉丁书写系统与年份/拉丁混排时，题眼词元不再丢失。"""

    def test_cyrillic_and_year_tokens_both_kept(self):
        self.assertEqual(
            [t for t, _ in rl._query_tokens("искусственный интеллект 2026")],
            ["искусственный", "интеллект", "2026"])

    def test_arabic_and_year_tokens_both_kept(self):
        toks = [t for t, _ in rl._query_tokens("الذكاء الاصطناعي 2026")]
        self.assertIn("الذكاء", toks)
        self.assertIn("2026", toks)

    def test_thai_and_year_tokens_both_kept(self):
        toks = [t for t, _ in rl._query_tokens("ปัญญาประดิษฐ์ 2026")]
        self.assertIn("ปัญญาประดิษฐ์", toks)
        self.assertIn("2026", toks)

    def test_cyrillic_relevant_page_without_year_is_not_noise(self):
        item = {"title": "искусственный интеллект: обзор", "snippet": ""}
        self.assertEqual(
            rl.assess_results("искусственный интеллект 2026", [item],
                              expected_lang="ru")["verdict"], "ok")

    def test_cyrillic_year_only_page_is_noise(self):
        item = {"title": "2026 отчёт", "snippet": ""}
        self.assertEqual(rl.relevance("искусственный интеллект 2026", item), 0.0)
        self.assertEqual(
            rl.assess_results("искусственный интеллект 2026", [item],
                              expected_lang="ru")["verdict"], "noise")


class TestPublishedTsNumericGuard(unittest.TestCase):
    """#101 同类补口：数据侧纯数字日期与输入侧同口径，不再落成假日期。"""

    def test_non_committed_digit_lengths_are_undated(self):
        for raw in ("202610", "2026122", "202612266", "2026122666", "20261226666",
                    "20261226120000", "1700000000000000", "99999999999999", "12345"):
            with self.subTest(raw=raw):
                self.assertIsNone(tu.published_ts({"published_at": raw}))

    def test_committed_digit_forms_still_parse(self):
        self.assertEqual(tu.published_ts({"published_at": "1998"}),
                         datetime(1998, 1, 1).timestamp())
        self.assertEqual(tu.published_ts({"published_at": "20261226"}),
                         datetime(2026, 12, 26).timestamp())
        self.assertEqual(tu.published_ts({"published_at": "1700000000"}), 1700000000.0)
        self.assertEqual(tu.published_ts({"published_at": "1700000000000"}), 1700000000.0)

    def test_out_of_range_years_are_undated(self):
        for raw in ("1234", "9999", "0999", "0001", "1899-12-31", "2101-01-01",
                    "Sat, 26 Dec 1899 01:14:38 GMT"):
            with self.subTest(raw=raw):
                self.assertIsNone(tu.published_ts({"published_at": raw}))

    def test_boundary_years_parse(self):
        self.assertIsNotNone(tu.published_ts({"published_at": "1900-01-01"}))
        self.assertIsNotNone(tu.published_ts({"published_at": "2100-12-31"}))

    def test_epoch_typo_shape_rejected_on_both_sides(self):
        self.assertIsNone(tu.published_ts({"published_at": "2026122666"}))
        self.assertEqual(tu.parse_time_value("2026122666"), (None, None))

    def test_bogus_numeric_dates_do_not_get_dropped_by_window(self):
        """假日期修掉后，非承诺位数行按「无日期」宽松保留，不再被 since 误删。"""
        rows = [{"title": "a", "published_at": "202610"},
                {"title": "b", "published_at": "20261226"}]
        _, _, since_ts, _ = tu.normalize_time_window("2026-12-01", None)
        kept, dropped = tu.apply_time_window(rows, since_ts, None)
        self.assertEqual(dropped, 0)
        self.assertEqual([r["title"] for r in kept], ["a", "b"])


class TestCjkTermCoverageMatching(unittest.TestCase):
    """历史外部反馈 #18/#100 同类余项：长 CJK 词项整串匹配太脆，统一二元组覆盖口径。"""

    def test_digit_glued_year_query_matches_topic_page(self):
        item = {"title": "新能源汽车销量数据发布", "snippet": ""}
        self.assertGreater(rl.relevance("2026年新能源汽车销量数据", item), 0.8)
        self.assertEqual(
            rl.assess_results("2026年新能源汽车销量数据", [item],
                              expected_lang="zh")["verdict"], "ok")

    def test_year_only_page_still_noise(self):
        item = {"title": "2026年前三季度经济数据_中国政府网",
                "snippet": "2026经济数据、GDP、CPI。"}
        self.assertEqual(rl.relevance("2026年新能源汽车销量数据", item), 0.0)
        self.assertEqual(
            rl.assess_results("2026年新能源汽车销量数据", [item],
                              expected_lang="zh")["verdict"], "noise")

    def test_inserted_modifier_still_matches(self):
        item = {"title": "第十一批药品集采结果公布", "snippet": ""}
        self.assertGreater(rl.relevance("第十一批集采", item), 0.9)

    def test_partial_prefix_not_counted_as_covered(self):
        self.assertFalse(qs.cjk_term_covered("人工智能最新进展", "人工智能"))
        self.assertTrue(qs.cjk_term_covered("第十一批集采", "第十一批药品集采结果"))

    def test_feeds_term_hit_uses_same_rule(self):
        self.assertTrue(ebf._term_hit("2026年新能源汽车销量数据", "新能源汽车销量数据出炉"))
        self.assertFalse(ebf._term_hit("2026年新能源汽车销量数据", "2026年前三季度经济数据"))
        self.assertTrue(ebf._term_hit("PD-1医保", "pd-1在医保谈判中的进展"))


class TestSerpGuardAllScripts(unittest.TestCase):
    """历史外部反馈 #18/#100 同类余项：SERP 垃圾守卫覆盖假名/谚文/西里尔/阿拉伯。"""

    JUNK_JA = [
        {"title": "Radeon 8060SとROCm 10でQwen-Image-2.1を動かす", "snippet": "GPU"},
        {"title": "2026年9月25日に発表された新しい Microsoft Copilot", "snippet": "Copilot"},
    ]

    def test_japanese_junk_serp_blocked(self):
        self.assertTrue(is_junk_serp("プロンプト エンジニアリング", self.JUNK_JA))

    def test_japanese_relevant_serp_kept(self):
        self.assertFalse(is_junk_serp("プロンプト エンジニアリング", [
            {"title": "プロンプトエンジニアリング入門", "snippet": "LLM の指示設計"}]))

    def test_korean_junk_serp_blocked(self):
        self.assertTrue(is_junk_serp("인공지능 최신 동향", [
            {"title": "서울 여행 코스 추천", "snippet": "여행"},
            {"title": "부산 맛집 정리", "snippet": "맛집"}]))

    def test_cyrillic_and_arabic_junk_serp_blocked(self):
        self.assertTrue(is_junk_serp("искусственный интеллект 2026", [
            {"title": "Домашний рецепт борща", "snippet": "свёкла и капуста"},
            {"title": "Рецепт пирога", "snippet": "яблоки"}]))
        self.assertTrue(is_junk_serp("الذكاء الاصطناعي", [
            {"title": "وصفة كعكة الشوكولاتة", "snippet": "دقيق وسكر"},
            {"title": "وصفة شوربة العدس", "snippet": "عدس وجزر"}]))


class TestCjkTermHitPrecision(unittest.TestCase):
    """第三批的收尾：二元组覆盖口径只属于聚合覆盖守卫，不能当单词命中去打噪声门。

    回退验证：把 result_lang._token_hit / feeds._term_hit 换回 cjk_term_covered，
    下面「形近实体不得命中」的用例全部会红（相关度 0.667/1.0，verdict ok）。
    """

    NEAR_ENTITY = [
        ("固态电池", "液态电池研究进展"),
        ("第十一批集采", "第十批集采结果"),
        ("東京の天気予報", "全国の天気予報"),
        ("北京烤鸭哪家好吃", "上海烤鸭哪家好吃"),
        ("医保报销比例", "医保报销指南"),
        ("固态电池产业化", "液态电池产业化"),
    ]

    def test_near_entity_pages_are_not_covered(self):
        for q, title in self.NEAR_ENTITY:
            item = {"title": title, "snippet": ""}
            with self.subTest(q=q, title=title):
                self.assertEqual(rl.relevance(q, item), 0.0)
                self.assertEqual(
                    rl.assess_results(q, [item], expected_lang="zh")["verdict"], "noise")

    def test_intended_long_term_gains_survive(self):
        self.assertGreater(rl.relevance("2026年新能源汽车销量数据",
                                        {"title": "新能源汽车销量数据发布", "snippet": ""}), 0.8)
        self.assertGreater(rl.relevance("第十一批集采",
                                        {"title": "第十一批药品集采结果公布", "snippet": ""}), 0.9)

    def test_word_hit_and_coverage_stay_separate(self):
        self.assertTrue(qs.cjk_term_covered("固态电池", "液态电池研究进展"), "聚合覆盖口径保持宽松")
        self.assertFalse(qs.cjk_term_hit("固态电池", "液态电池研究进展"), "单词命中口径必须精确")
        self.assertTrue(qs.cjk_term_hit("第十一批集采", "第十一批药品集采结果公布"))

    def test_feeds_filter_blocks_near_entity(self):
        self.assertFalse(ebf._term_hit("固态电池", "一文了解锂电池"))
        self.assertTrue(ebf._term_hit("第十一批集采", "第十一批药品集采结果公布"))
        self.assertFalse(ebf._term_hit("2026年新能源汽车销量数据", "2026年前三季度经济数据"))


if __name__ == "__main__":
    unittest.main()


