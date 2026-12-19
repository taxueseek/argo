"""噪声门加权相关度与基线语言覆盖回归护栏（2026-12-19 实测复现）。

原始缺陷（两处，互相叠加）：
1. 相关度只按词元子串命中率计分：查询 "DeepSeek-AI arXiv 2026" 里
   年份泛词 2026 与题眼词 deepseek 同权，一组标题只命中年份的竞赛论文
   （MOASEI Competition、AutoRestTest SBFT、RICS 挑战赛……）平均分恰过
   0.2，逃过噪声门；真论文与噪声同分不可分。
2. 噪声门整段跳过基线语言 zh/en（`_q_lang not in BASELINE`）：英文
   学术查询经 arxiv 引擎整页返回无关竞赛论文时，noise 判定分支
   「相关度极低 → 静默降级」根本不运行。

本测试钉住修复后的三条不变量：
- 全噪声页（低相关条目占比 >= 60%）必须判 noise；
- 好结果页（题眼全命中、年份不命中）不得误判；
- 英文/中文基线语言查询同样过噪声门（经 search_pipeline.postprocess
  真实分支驱动，非恒真断言）。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import result_lang  # noqa: E402

_Q = "DeepSeek-AI arXiv 2026"
_NOISE_PAGE = [
    {"title": "Proceedings of the CSCW 2026 Workshop on Women's Health as Cooperative Work",
     "snippet": "", "url": "https://arxiv.org/pdf/2611.03776v2"},
    {"title": "Second MOASEI Competition at AAMAS'2026: A Technical Report",
     "snippet": "", "url": "https://arxiv.org/pdf/2607.03399v1"},
    {"title": "AutoRestTest at the SBFT 2026 Tool Competition",
     "snippet": "", "url": "https://arxiv.org/pdf/2607.01063v1"},
    {"title": "ICASSP 2026 Radar Acoustic Speech Enhancement (RASE) Challenge",
     "snippet": "", "url": "https://arxiv.org/pdf/2610.32202v1"},
    {"title": "TTLab at AlexandriaX-2026: A Fine-Tuned Surface Tagger for Arabic Machine Translation",
     "snippet": "", "url": "https://arxiv.org/pdf/2609.29633v1"},
]
_GOOD_PAGE = [
    {"title": "DeepSeek-V4: Towards Highly Efficient Million-Token Context Intelligence",
     "snippet": "DeepSeek-AI technical report on arXiv", "url": "https://arxiv.org/pdf/2606.19348v1"},
    {"title": "DeepSeek Elastic Compute (DSec): A Sandbox Infrastructure",
     "snippet": "DeepSeek-AI, arXiv preprint", "url": "https://arxiv.org/pdf/2609.22978v1"},
    {"title": "DeepSeek-V4.1-Flash: Pushing the Limits of KV Cache Compression",
     "snippet": "DeepSeek-AI on arXiv", "url": "https://arxiv.org/pdf/2609.19969v1"},
]


class TestWeightedRelevance(unittest.TestCase):
    def test_year_only_hits_score_low(self):
        """只命中泛词年份的条目，相关度必须远低于题眼命中条目。"""
        noise_rel = result_lang.relevance(_Q, _NOISE_PAGE[1])
        good_rel = result_lang.relevance(_Q, _GOOD_PAGE[0])
        self.assertLess(noise_rel, 0.2, f"年份泛词命中不应得分过高，实际 {noise_rel}")
        self.assertGreater(good_rel, 0.5, f"题眼全命中应高分，实际 {good_rel}")

    def test_all_noise_page_is_noise(self):
        v = result_lang.assess_results(_Q, _NOISE_PAGE, expected_lang="en")
        self.assertEqual(v["verdict"], "noise", v)
        self.assertGreaterEqual(v.get("low_frac", 0), 0.6, v)

    def test_good_page_not_noise(self):
        v = result_lang.assess_results(_Q, _GOOD_PAGE, expected_lang="en")
        self.assertNotEqual(v["verdict"], "noise", v)

    def test_japanese_stale_source_still_noise(self):
        """旧护栏不变量：日语静默降级页仍判 noise（不得因加权口径漂移）。"""
        items = [
            {"title": "Radeon 8060SとROCm 10でQwen-Image-2.1を動かす",
             "snippet": "GPU", "url": "https://qiita.com/a/1"},
            {"title": "2026年9月25日に発表された新しい Microsoft Copilot",
             "snippet": "Copilot", "url": "https://qiita.com/b/2"},
        ]
        v = result_lang.assess_results(
            "プロンプト エンジニアリング", items, expected_lang="ja")
        self.assertEqual(v["verdict"], "noise", v)


class TestBaselineLanguageGate(unittest.TestCase):
    """英文基线语言也过噪声门：驱动 postprocess 真实分支。"""

    def test_en_noise_dropped_with_fallback(self):
        import dataclasses
        from unittest.mock import patch

        import search_pipeline as sp

        noise = {"title": "Second MOASEI Competition at AAMAS'2026: A Technical Report",
                 "snippet": "", "url": "https://arxiv.org/pdf/2607.03399v1",
                 "_engine": "arxiv"}
        fresh = {"title": "DeepSeek-V4: Towards Highly Efficient Million-Token Context Intelligence",
                 "snippet": "DeepSeek-AI on arXiv", "url": "https://arxiv.org/pdf/2606.19348v1",
                 "_engine": "exa"}

        req = sp._SearchRequest(
            query=_Q,
            decision={"features": {"primary_lang": "en"}},
            engines=["arxiv"], engines_combo=["arxiv"], domain="academic",
            mode="auto", depth="balanced", timeout=10, max_results=5,
            retrieval_query=_Q, parallel=False,
            eff_timeout=10.0, exclude_terms=[], qu=None,
            since_iso=None, until_iso=None, since_ts=None, until_ts=None,
            time_aware=False, skip_cache=False, timing=None,
            on_progress=None, sort="relevance", cache=None,
            engine_label="arxiv", cache_engine_key="academic",
            emit_usage_log=None, breaker=None,
        )
        run = sp._SearchRun(raw_results={"arxiv": [dict(noise), dict(noise)]},
                            engine_outcomes=[], merged=[])

        ingested: dict[str, list] = {}

        class _Hooks:
            engine_search = None

            @staticmethod
            def available_engines():
                return {"arxiv", "exa"}

        class _FakeBatch:
            def add(self, engine, success):
                pass

            def flush(self):
                pass

        def _run_one(eng):
            return eng, [dict(fresh)], [], 1.0

        def _ingest(eng, res, out, lat):
            ingested[eng] = res

        run = dataclasses.replace(
            run, run_one=_run_one, ingest=_ingest, quota_batch=_FakeBatch())

        # 不再 mock assess_results（旧用例那样恒真）；用真实判定：
        # en 基线语言 + 全噪声页必须被丢弃并触发兜底。
        with patch("search_pipeline._fallback_candidates",
                   return_value=["exa"]):
            out = sp.postprocess(req, run, _Hooks())

        urls = [r.get("url") for r in out.merged]
        self.assertNotIn(noise["url"], urls, "英文基线噪声未被丢弃（门未覆盖 en）")
        self.assertIn(fresh["url"], urls, "兜底结果应进入最终集")
        self.assertTrue(out.noise_dropped, "应记录噪声丢弃台账")


if __name__ == "__main__":
    unittest.main()
