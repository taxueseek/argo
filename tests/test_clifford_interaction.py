#!/usr/bin/env python3
"""test_clifford_interaction.py — CliffordNet 几何交互引擎单测、A/B 对照与对抗反例。"""
from __future__ import annotations

import math
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import clifford_interaction as ci
import wide_research as wr


def _make_track(tid: str, summary: str, sources: list[dict], findings: list[str] | None = None) -> dict:
    return {
        "track_id": tid,
        "summary": summary,
        "findings": findings or [summary],
        "sources": sources,
        "disagreements": [],
        "gaps": [],
        "error": "",
    }


class TestCliffordAlgebraPrimitives(unittest.TestCase):
    def test_pythagorean_identity_coherence_plus_wedge(self):
        """几何积基本恒等式：||u·v||^2 + ||u∧v||^2 == 1（单位向量）。"""
        u = {"alpha": 0.8, "beta": 0.6}
        v = {"alpha": 0.6, "gamma": 0.8}
        gp = ci.clifford_geometric_product(u, v)
        norm_sq = gp["coherence"] ** 2 + gp["wedge_norm"] ** 2
        self.assertAlmostEqual(norm_sq, 1.0, places=3)
        self.assertIn("alpha", gp["aligned_terms"])
        self.assertIn("beta", gp["u_orthogonal_terms"])
        self.assertIn("gamma", gp["v_orthogonal_terms"])

    def test_sparse_ring_linear_complexity(self):
        """K=8 条轨道在稀疏滚动环 S=(1,2) 上交互对数严格为 O(K*|S|)=16，低于全连接 C(8,2)=28。"""
        tracks = [
            _make_track(
                f"t{i}",
                f"topic{i} unique_feature_{i} shared_domain",
                [{"key": f"S{i+1}", "title": f"Title {i}", "url": f"https://site{i}.example/p", "claim": f"topic{i} metric {10 + i}GB"}],
            )
            for i in range(8)
        ]
        res = ci.analyze_tracks_clifford(tracks, question="shared_domain benchmark", shifts=(1, 2))
        self.assertEqual(res["track_count"], 8)
        self.assertEqual(res["complexity"], "O(8*2)")
        self.assertEqual(len(res["ring_interactions"]), 16)
        self.assertLess(len(res["ring_interactions"]), 28)

    def test_year_numbers_do_not_trigger_false_numeric_conflict(self):
        """对抗反例：无单位年份（2024 vs 2026）不得误报跨轨数值冲突。"""
        t1 = _make_track("t1", "CliffordNet 2024 survey", [{"key": "S1", "title": "CliffordNet architecture", "url": "https://a.example/1", "claim": "CliffordNet architecture reviewed in 2024"}])
        t2 = _make_track("t2", "CliffordNet 2026 paper", [{"key": "S2", "title": "CliffordNet architecture", "url": "https://b.example/2", "claim": "CliffordNet architecture published in 2026"}])
        res = ci.analyze_tracks_clifford([t1, t2], question="CliffordNet")
        self.assertEqual(res["wedge_tensions"], [])


class TestCliffordABSuperiority(unittest.TestCase):
    def test_ab_semantic_homogenization_caught_when_url_jaccard_is_zero(self):
        """A/B 场景 1：3 条轨道 URL 完全不同（URL Jaccard=0），但内容高度同质。
        旧逻辑 detect_track_homogenization 判定 homogenized=False；
        Clifford 内积判定 semantic_homogenized=True。
        """
        shared_body = "新能源储能电池市场规模持续扩张 磷酸铁锂电芯成本下降 头部厂商产能利用率提升"
        tracks = [
            _make_track(
                f"track-{i}",
                shared_body,
                [{"key": f"S{i}", "title": f"储能行业分析 {i}", "url": f"https://mirror-{i}.example.com/art", "claim": shared_body}],
            )
            for i in range(1, 4)
        ]
        # Control: 旧 URL Jaccard 完全漏检
        url_h = wr.detect_track_homogenization(tracks)
        self.assertEqual(url_h["mean_jaccard"], 0.0)
        self.assertFalse(url_h["homogenized"])

        # Treatment: Clifford 内积精准捕获语义同质
        cliff = ci.analyze_tracks_clifford(tracks, question="新能源储能电池市场")
        self.assertGreaterEqual(cliff["mean_coherence"], 0.72)
        self.assertTrue(cliff["semantic_homogenized"])

    def test_ab_cross_track_numeric_tension_and_wedge_followup(self):
        """A/B 场景 2：跨轨数值冲突（120亿美元 vs 480亿美元）。
        Control (ARGO_CLIFFORD_INTERACTION=0)：0 张力、0 对账补漏轨、门禁误判 high；
        Treatment (ARGO_CLIFFORD_INTERACTION=1)：检出 numeric_conflict、派生 wedge-reconcile-1、门禁封顶 medium。
        """
        t1 = _make_track(
            "market-a",
            "全球 AI 算力芯片市场规模 2026 年达到 120亿美元",
            [{"key": "S1", "title": "机构A测算", "url": "https://firm-a.example/report", "claim": "AI 算力芯片市场规模达到 120亿美元", "confidence": "high"}],
        )
        t2 = _make_track(
            "market-b",
            "全球 AI 算力芯片市场规模 2026 年达到 480亿美元",
            [{"key": "S2", "title": "机构B测算", "url": "https://firm-b.example/report", "claim": "AI 算力芯片市场规模达到 480亿美元", "confidence": "high"}],
        )
        sources, ledger = wr.build_ledger([t1, t2])
        # Control: 无 Clifford 交互
        ctrl_followups = wr.plan_followup(ledger, [{"id": "market-a", "title": "A", "question": "q1"}, {"id": "market-b", "title": "B", "question": "q2"}], max_tracks=2, research_question="AI 算力芯片市场规模", clifford_analysis=None)
        ctrl_gates = wr.evaluate_gates(sources, ledger, [], [], clifford=None)
        self.assertEqual(ctrl_followups, [])
        self.assertEqual(ctrl_gates["conclusion_cap"], "high")

        # Treatment: 启用 Clifford 交互
        cliff = ci.analyze_tracks_clifford([t1, t2], question="AI 算力芯片市场规模")
        self.assertEqual(len(cliff["wedge_tensions"]), 1)
        self.assertEqual(cliff["wedge_tensions"][0]["kind"], "numeric_conflict")
        treat_followups = wr.plan_followup(ledger, [{"id": "market-a", "title": "A", "question": "q1"}, {"id": "market-b", "title": "B", "question": "q2"}], max_tracks=2, research_question="AI 算力芯片市场规模", clifford_analysis=cliff)
        treat_gates = wr.evaluate_gates(sources, ledger, [cliff["wedge_tensions"][0]["detail"]], [], clifford=cliff)
        self.assertTrue(any(f["id"].startswith("wedge-reconcile-") for f in treat_followups))
        self.assertEqual(treat_gates["conclusion_cap"], "medium")
        self.assertTrue(any(w["id"] == "cross_track_wedge_tension" for w in treat_gates["warnings"]))

    def test_ab_end_to_end_run_wide_research_with_env_toggle(self):
        """端到端 A/B：同一组模拟多轨检索，在 ARGO_CLIFFORD_INTERACTION=0 vs 1 下对比 run_wide_research 产物。"""
        tracks_spec = [
            {"id": "t-bull", "title": "正面指标", "question": "CliffordNet 吞吐与精度"},
            {"id": "t-bear", "title": "反向核验", "question": "CliffordNet 延迟与局限"},
        ]

        def fake_super_search(**kwargs):
            q = kwargs.get("query", "")
            if "正面" in q or "精度" in q:
                return {
                    "results": [
                        {"title": "CliffordNet 实测报告 A", "url": "https://bench-a.example/clifford", "snippet": "CliffordNet 推理延迟仅 12ms，参数量大幅下降并显著优于基线", "score": 0.9, "source": "web"},
                        {"title": "CliffordNet 论文解读", "url": "https://paper-a.example/clifford", "snippet": "CliffordNet 通过几何积实现线性复杂度", "score": 0.85, "source": "web"},
                    ]
                }
            if "核实" in q or "口径" in q:
                return {
                    "results": [
                        {"title": "CliffordNet 官方基准口径说明", "url": "https://official.example/clifford-bench", "snippet": "官方说明 12ms 为 FP16 batch=1，180ms 为 CPU FP32", "score": 0.92, "source": "web"},
                    ]
                }
            return {
                "results": [
                    {"title": "CliffordNet 实测报告 B", "url": "https://bench-b.example/clifford", "snippet": "CliffordNet 推理延迟高达 180ms，硬件适配存在缺陷与风险", "score": 0.88, "source": "web"},
                    {"title": "CliffordNet 社区复现", "url": "https://forum-b.example/clifford", "snippet": "CliffordNet 在边缘设备上延迟偏高", "score": 0.8, "source": "web"},
                ]
            }

        with mock.patch("search.super_search", side_effect=fake_super_search):
            with mock.patch.dict(os.environ, {"ARGO_CLIFFORD_INTERACTION": "0"}):
                ctrl = wr.run_wide_research("CliffordNet 推理延迟评测", tracks=tracks_spec, followup=True, use_cache=False)
            with mock.patch.dict(os.environ, {"ARGO_CLIFFORD_INTERACTION": "1"}):
                treat = wr.run_wide_research("CliffordNet 推理延迟评测", tracks=tracks_spec, followup=True, use_cache=False)

        # Control 漏掉跨轨 12ms vs 180ms 冲突，未触发补漏且 caveats 为空
        self.assertEqual(ctrl["stats"]["followupTracks"], 0)
        self.assertEqual(ctrl["caveats"], [])
        self.assertIsNone(ctrl["clifford_interaction"])

        # Treatment 自动检出 12ms vs 180ms 外积张力，自动派生核验补漏轨并拉回官方口径解释！
        self.assertGreaterEqual(treat["stats"]["followupTracks"], 1)
        self.assertGreaterEqual(treat["stats"]["cliffordTensionCount"], 1)
        self.assertTrue(any("12ms" in c and "180ms" in c for c in treat["caveats"]))
        self.assertTrue(any("official.example" in s["url"] for s in treat["sources"]))
        self.assertIsNotNone(treat["clifford_interaction"])

    def test_worker_context_packet_is_compact_and_actionable(self):
        t1 = _make_track("t1", "储能电芯价格 0.35亿元", [{"key": "S1", "title": "电芯价格", "url": "https://a.example/1", "claim": "电芯投资成本 20亿元"}])
        t2 = _make_track("t2", "储能电芯价格 80亿元", [{"key": "S2", "title": "电芯价格", "url": "https://b.example/2", "claim": "电芯投资成本 80亿元 固态电解质 回收"}])
        cliff = ci.analyze_tracks_clifford([t1, t2], question="储能电芯")
        pkt = ci.build_worker_context_packet(cliff, "t1")
        self.assertIn("Clifford Geometric Context", pkt)
        self.assertIn("Global Coherence Core", pkt)
        self.assertIn("Wedge Tensions", pkt)
        self.assertLess(len(pkt), 1200)


if __name__ == "__main__":
    unittest.main()
