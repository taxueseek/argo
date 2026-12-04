#!/usr/bin/env python3
"""test_loop_rerank.py — 进程内双遍对比重排（Loop-Rerank + LoopCD）契约与行为测试。"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import loop_rerank  # noqa: E402
import rank_signals  # noqa: E402
import search_rank  # noqa: E402


class TestLoopRerank(unittest.TestCase):
    def test_default_on_and_escape_hatch_off_is_bit_exact_passthrough(self) -> None:
        """默认开启；显式 ARGO_LOOP_RERANK=0 时退回 1-pass 且 general 域返回 None。"""
        docs = [
            ("Python asyncio event loop guide", "Coroutines tasks and futures in Python 3.12."),
            ("Asyncio best practices", "Use TaskGroup and structured concurrency for reliability."),
            ("Python asyncio tutorial", "Event loop scheduling and coroutine cancellation."),
            ("Buy cheap python shoes", "Best python leather shoes on sale today."),
            ("Unrelated cooking recipe", "Boil pasta for ten minutes and add tomato sauce."),
        ]
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ARGO_LOOP_RERANK", None)
            self.assertTrue(loop_rerank.loop_rerank_enabled())
            scores = rank_signals.ranking_relevance_scores("python asyncio", docs, domain="general")
            self.assertIsNotNone(scores)
            assert scores is not None
            self.assertEqual(len(scores), len(docs))
        with patch.dict(os.environ, {"ARGO_LOOP_RERANK": "0"}, clear=False):
            self.assertFalse(loop_rerank.loop_rerank_enabled())
            self.assertIsNone(
                rank_signals.ranking_relevance_scores("python asyncio", docs, domain="general")
            )

    def test_loop_cd_promotes_domain_consensus_over_keyword_spam(self) -> None:
        """开启 ARGO_LOOP_RERANK=1 时，共享 Top-K 领域共识词的文档压过仅堆砌关键词的水文。"""
        query = "python asyncio"
        # Doc 0/1/2 是高相关技术文档，共享 coroutine / taskgroup / cancellation 等共识词；
        # Doc 3 是只命中 query 词但完全不含领域共识词的 SEO 水文；
        # Doc 4 是只含一半 query 词但包含完整领域共识词（coroutine / taskgroup / cancellation）的真技术文；
        # Doc 5/6/7 是底部无关文档，提供对比负例基线。
        docs = [
            ("Python asyncio event loop", "Use coroutine and taskgroup with structured cancellation."),
            ("Python asyncio concurrency", "Structured taskgroup manages coroutine lifecycle and cancellation."),
            ("Python asyncio patterns", "Await coroutine safely inside taskgroup with proper cancellation."),
            ("Python asyncio best deals", "Click here for python asyncio coupon discount free download."),
            ("Asyncio structured guide", "Deep dive into coroutine scheduling, taskgroup, and cancellation."),
            ("Gardening tips spring", "Water tomatoes daily and prune roses in early morning."),
            ("Discount coupon store", "Click here for free coupon discount offers today."),
            ("Cheap download mirror", "Free download deals and discount coupons online."),
        ]
        q_units = set(rank_signals.relevance_units(query))
        s1 = [rank_signals.score_relevance(q_units, t, sn) for t, sn in docs]
        # 1-pass 下 Doc 3（堆砌两个 query 词）分数高于 Doc 4（只命中 asyncio）
        self.assertGreater(s1[3], s1[4])

        s2 = loop_rerank.refine_relevance_scores(docs, s1, q_units, rank_signals.relevance_units)
        # 2-pass LoopCD 后：Doc 4（携带 Top-K 领域共识词）显著提分，Doc 3（含底部负例词 coupon/discount）相对受压
        self.assertGreater(s2[4] - s1[4], s2[3] - s1[3])
        self.assertGreater(s2[4], s1[4])

    def test_contrastive_negative_suppresses_bottom_boilerplate(self) -> None:
        """LoopCD 负例差分（beta_neg > 0）应抑制在后半区同样高频出现的套话词。"""
        # "newsletter" 在 Top-3 出现 2 次且在后半区出现 2 次（总 df=4 <= 0.6*8=4.8），
        # 未被 df 上限滤掉，必须依靠 beta_neg 负例差分将其压低。
        docs = [
            ("CRISPR gene editing", "Cas9 nuclease cleavage efficiency in cells; newsletter digest."),
            ("CRISPR therapy review", "Cas9 guide RNA cleavage specificity; newsletter digest."),
            ("CRISPR clinical trials", "Cas9 delivery and cleavage safety protocol."),
            ("Gene editing update", "Cas9 cleavage mechanism in primary cells."),
            ("Generic portal page", "Weekly newsletter digest for subscribers."),
            ("Banner landing page", "Subscribe to newsletter digest today."),
            ("Weather forecast", "Sunny skies expected across northern cities."),
            ("Sports score", "Local basketball team won championship game."),
        ]
        q_units = set(rank_signals.relevance_units("CRISPR"))
        base = [0.9, 0.85, 0.8, 0.3, 0.05, 0.05, 0.05, 0.05]
        with_neg = loop_rerank.refine_relevance_scores(
            docs, base, q_units, rank_signals.relevance_units, beta_neg=0.8
        )
        no_neg = loop_rerank.refine_relevance_scores(
            docs, base, q_units, rank_signals.relevance_units, beta_neg=0.0
        )
        # 开启负例差分后，真正含 Cas9/cleavage 的 Doc 3 相对只含套话 newsletter 的 Doc 4 领先优势更大
        self.assertGreater(with_neg[3] - with_neg[4], no_neg[3] - no_neg[4])

    def test_cjk_bigrams_supported_in_loop_refinement(self) -> None:
        """中文查询下 CJK 二元组（长度 2）不被误过滤，能正常参与二遍精炼。"""
        query = "宁德时代 财报"
        docs = [
            ("宁德时代三季度财报发布", "动力电池装机量增长，毛利率提升至高位，储能业务翻倍。"),
            ("宁德时代年度财报解读", "动力电池产能利用率攀升，毛利率与储能出货同步改善。"),
            ("宁德时代业绩财报快讯", "毛利率超预期，动力电池与储能贡献核心营收。"),
            ("宁德时代季度观察", "动力电池与储能毛利率持续改善，海外工厂推进。"),
            ("今日天气预报", "明天多云转晴，气温二十度。"),
            ("美食探店指南", "老字号火锅底料配方推荐。"),
            ("电影票房排行", "暑期档动画电影口碑创新高。"),
            ("旅游攻略分享", "秋季自驾川西高原路线与住宿建议。"),
        ]
        q_units = set(rank_signals.relevance_units(query))
        s1 = [rank_signals.score_relevance(q_units, t, sn) for t, sn in docs]
        s2 = loop_rerank.refine_relevance_scores(docs, s1, q_units, rank_signals.relevance_units)
        # Doc 3（共享动力电池/毛利率/储能共识二元组）在二遍后相对无关文档获得提分
        self.assertGreater(s2[3], s1[3])

    def test_small_pool_and_zero_scores_return_unchanged(self) -> None:
        """池大小 < 4 或全零 1-pass 分时原样返回，不做失真改写。"""
        docs_small = [("a", "b"), ("c", "d"), ("e", "f")]
        self.assertEqual(
            loop_rerank.refine_relevance_scores(docs_small, [0.5, 0.3, 0.1], {"a"}, rank_signals.relevance_units),
            [0.5, 0.3, 0.1],
        )
        docs_zero = [("alpha", "beta")] * 5
        self.assertEqual(
            loop_rerank.refine_relevance_scores(docs_zero, [0.0] * 5, {"zzz"}, rank_signals.relevance_units),
            [0.0] * 5,
        )

    def test_end_to_end_local_five_dim_rerank_respects_env_switch(self) -> None:
        """通过 ARGO_LOOP_RERANK=1 端到端接线 local_five_dim_rerank，不报错且输出合法分数。"""
        results = [
            {"title": "DeepSeek V4 architecture", "url": "https://a.example/1", "snippet": "MoE recurrent depth loop adapter benchmark.", "source": "s1"},
            {"title": "DeepSeek V4 loop adapter", "url": "https://b.example/2", "snippet": "Recurrent depth cuts think tokens with contrastive decoding.", "source": "s1"},
            {"title": "DeepSeek V4 flash paper", "url": "https://c.example/3", "snippet": "MoE loop adapter achieves higher LiveCodeBench accuracy.", "source": "s1"},
            {"title": "Recurrent depth analysis", "url": "https://d.example/4", "snippet": "Loop adapter and contrastive decoding improve LiveCodeBench.", "source": "s1"},
            {"title": "Weather in Beijing", "url": "https://e.example/5", "snippet": "Sunny skies and light wind tomorrow.", "source": "s1"},
        ]
        with patch.dict(os.environ, {"ARGO_LOOP_RERANK": "1"}, clear=False):
            ranked = search_rank.local_five_dim_rerank("DeepSeek V4", results, domain="general", top_n=5)
        self.assertEqual(len(ranked), 5)
        for item in ranked:
            self.assertGreaterEqual(item["rerank_dims"]["relevance"], 0.0)
            self.assertLessEqual(item["rerank_dims"]["relevance"], 1.0)

    def test_zero_scores_early_exit_skips_tokenization_and_dedupes_repeated_texts(self) -> None:
        """全零 1-pass 分数直接早退零分词；重复标题/空摘要单次调用内只切一次词。"""
        calls = 0

        def counting_units(text: str) -> list[str]:
            nonlocal calls
            calls += 1
            return rank_signals.relevance_units(text)

        # 全零分：必须 0 次分词直接早退
        docs_zero = [("alpha title", "beta snippet")] * 6
        out = loop_rerank.refine_relevance_scores(docs_zero, [0.0] * 6, {"zzz"}, counting_units)
        self.assertEqual(out, [0.0] * 6)
        self.assertEqual(calls, 0)

        # 重复文本：5 篇文档共享相同空摘要与重复标题，调用次数远小于 2 * n_docs = 10
        docs_dup = [("same title", ""), ("same title", ""), ("other title", ""), ("other title", ""), ("third", "")]
        loop_rerank.refine_relevance_scores(docs_dup, [0.9, 0.8, 0.7, 0.2, 0.1], {"q"}, counting_units)
        self.assertEqual(calls, 4)  # 仅 3 个不重复标题 + 1 个空串


if __name__ == "__main__":
    unittest.main()
