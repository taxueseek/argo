#!/usr/bin/env python3
"""test_clifford_interaction.py — CliffordNet 几何交互引擎 v2 单测、A/B 对照与对抗反例。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import clifford_interaction as ci
import clifford_team as ct
import wide_research as wr


def _make_track(tid: str, summary: str, sources: list[dict], findings: list[str] | None = None) -> dict:
    return {
        "track_id": tid, "summary": summary,
        "findings": findings or [summary],
        "sources": sources, "disagreements": [], "gaps": [], "error": "",
    }


def _run_cli(*args: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "wide_research.py"), *args],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"CLI {args} failed: {proc.stderr}\n{proc.stdout[:500]}")
    return json.loads(proc.stdout)


class TestCliffordAlgebraPrimitives(unittest.TestCase):
    def test_shifted_wedge_antisymmetric_and_silu(self):
        """论文 Eq.11：W_s(H,C) = H⊙T_s(C) - T_s(H)⊙C 严格反对称；D_s 使用 SiLU。"""
        u = {"alpha": 0.8, "beta": 0.6, "gamma": 0.1}
        v = {"beta": 0.6, "gamma": 0.8, "delta": 0.3}
        gp_uv = ci.clifford_geometric_product(u, v)
        gp_vu = ci.clifford_geometric_product(v, u)
        self.assertGreaterEqual(gp_uv["wedge_norm"], 0.0)
        self.assertAlmostEqual(gp_uv["wedge_torque"] + gp_vu["wedge_torque"], 0.0, places=3)
        self.assertIn("beta", gp_uv["aligned_terms"])
        hr, cr = ci._project_ring(u), ci._project_ring(v)
        _, w_hc = ci._shifted_components(hr, cr, (1, 2, 4))
        _, w_ch = ci._shifted_components(cr, hr, (1, 2, 4))
        self.assertTrue(all(abs(a + b) < 1e-12 for a, b in zip(w_hc, w_ch)))
        self.assertAlmostEqual(ci._silu(0.0), 0.0, places=9)
        self.assertLess(ci._silu(-1.0), 0.0)

    def test_sparse_ring_subquadratic_and_small_k_full_coverage(self):
        tracks = [
            _make_track(
                f"t{i}", f"topic{i} unique_feature_{i} shared_domain",
                [{"key": f"S{i+1}", "title": f"Title {i}", "url": f"https://site{i}.example/p", "claim": f"topic{i} metric {10 + i}GB"}],
            ) for i in range(8)
        ]
        res = ci.analyze_tracks_clifford(tracks, question="shared_domain benchmark", shifts=(1, 2))
        self.assertEqual(res["track_count"], 8)
        self.assertLess(len(res["ring_interactions"]), 28)
        self.assertGreaterEqual(len(res["ring_interactions"]), 8)
        res4 = ci.analyze_tracks_clifford(tracks[:4], question="shared_domain benchmark", shifts=(1, 2))
        self.assertEqual(len(res4["ring_interactions"]), 6)

    def test_decoupled_shifts_and_inner_only_ablation(self):
        t1 = _make_track("t1", "Energy storage revenue 50亿美元 in 2025", [{"key": "S1", "title": "A", "url": "https://a.example/1", "claim": "储能营收 50 亿美元"}])
        t2 = _make_track("t2", "Energy storage revenue 120亿美元 in 2025", [{"key": "S2", "title": "B", "url": "https://b.example/2", "claim": "储能营收 120 亿美元"}])
        full = ci.analyze_tracks_clifford([t1, t2], s_dot=(1, 2), s_wedge=(1, 3, 8))
        inner = ci.analyze_tracks_clifford([t1, t2], inner_only=True)
        self.assertEqual(full["s_dot"], [1, 2])
        self.assertEqual(full["s_wedge"], [1, 3, 8])
        self.assertTrue(inner["inner_only"])
        self.assertEqual(inner["mean_wedge_norm"], 0.0)

    def test_year_numbers_no_false_conflict(self):
        t1 = _make_track("t1", "CliffordNet 2024 survey", [{"key": "S1", "title": "CliffordNet architecture", "url": "https://a.example/1", "claim": "CliffordNet architecture reviewed in 2024"}])
        t2 = _make_track("t2", "CliffordNet 2026 paper", [{"key": "S2", "title": "CliffordNet architecture", "url": "https://b.example/2", "claim": "CliffordNet architecture published in 2026"}])
        self.assertEqual(ci.analyze_tracks_clifford([t1, t2], question="CliffordNet")["wedge_tensions"], [])


class TestCaliberAwareConflictPrecision(unittest.TestCase):
    def test_benign_time_period_difference_no_conflict_no_homog(self):
        t1 = _make_track("t1", "2023年储能电池营收", [{"key": "S1", "title": "2023年储能电池营收", "url": "https://a.example/1", "claim": "2023年储能电池业务营收为 52 亿元，同比增长稳定"}])
        t2 = _make_track("t2", "2024年储能电池营收", [{"key": "S2", "title": "2024年储能电池营收", "url": "https://b.example/2", "claim": "2024年储能电池业务营收达到 68 亿元，延续增长态势"}])
        res = ci.analyze_tracks_clifford([t1, t2], question="储能电池研究")
        self.assertEqual(res["wedge_tensions"], [])
        self.assertFalse(res["semantic_homogenized"])

    def test_different_metrics_gross_vs_net_margin_not_conflict(self):
        t1 = _make_track("t1", "毛利率", [{"key": "S1", "title": "毛利率", "url": "https://a.example/1", "claim": "公司 2025 年毛利率为 45%，高于行业均值并保持领先"}])
        t2 = _make_track("t2", "净利率", [{"key": "S2", "title": "净利率", "url": "https://b.example/2", "claim": "公司 2025 年净利率为 12%，费用率有所上升"}])
        self.assertEqual(ci.analyze_tracks_clifford([t1, t2], question="公司财务")["wedge_tensions"], [])

    def test_real_numeric_conflict_detected_and_reconciled_by_followup(self):
        t1 = _make_track("t-bull", "CliffordNet 推理延迟", [{"key": "S1", "title": "实测A", "url": "https://a.example/1", "claim": "CliffordNet 推理延迟仅 12ms，batch=1 FP16"}])
        t2 = _make_track("t-bear", "CliffordNet 硬件延迟", [{"key": "S2", "title": "实测B", "url": "https://b.example/2", "claim": "CliffordNet 推理延迟高达 180ms，CPU FP32 测试"}])
        r1 = ci.analyze_tracks_clifford([t1, t2], question="CliffordNet 推理延迟评测")
        self.assertTrue(any(t["kind"] == "numeric_conflict" for t in r1["wedge_tensions"]))
        fups = ci.plan_clifford_followups(r1, "CliffordNet 推理延迟评测", max_tracks=2)
        self.assertTrue(fups)
        self.assertEqual(fups[0]["role"], "quant_auditor")
        self.assertIn("口径", fups[0]["question"])

        fup_empty = _make_track(fups[0]["id"], "未找到", [], [])
        fup_empty["error"] = "no results"
        r_mid = ci.analyze_tracks_clifford([t1, t2, fup_empty], question="CliffordNet 推理延迟评测")
        self.assertTrue(any(w["id"] == "cross_track_wedge_tension" for w in ci.clifford_gate_warnings(r_mid)))

        fup_ok = _make_track(
            fups[0]["id"], "官方基准口径说明",
            [{"key": "S9", "title": "官方口径说明", "url": "https://official.example/bench", "claim": "官方说明 CliffordNet 推理延迟 12ms 为 FP16 batch=1 测试，180ms 为 CPU FP32 场景，两种精度条件不同口径"}],
        )
        fup_ok["clifford_mode"] = "wedge_reconcile"
        r2 = ci.analyze_tracks_clifford([t1, t2, fup_ok], question="CliffordNet 推理延迟评测")
        self.assertEqual(r2["wedge_tensions"], [])
        self.assertGreaterEqual(len(r2["resolved_tensions"]), 1)
        self.assertFalse(any(w["id"] == "cross_track_wedge_tension" for w in ci.clifford_gate_warnings(r2)))

    def test_negation_aware_polarity_conflict(self):
        t1 = _make_track("pos", "技术突破与增长", [{"key": "S1", "title": "报告A", "url": "https://a.example/1", "claim": "该技术实现重大突破，市场份额增长领先，业绩盈利且增长"}])
        t2 = _make_track("neg", "并非领先未证实", [{"key": "S2", "title": "报告B", "url": "https://b.example/2", "claim": "报告指出该技术并未领先，突破未获证实，增长未能持续且未盈利"}])
        res = ci.analyze_tracks_clifford([t1, t2], question="技术突破")
        self.assertTrue(any(t["kind"] == "polarity_conflict" for t in res["wedge_tensions"]))

    def test_metric_attribution_stays_in_clause(self):
        """「出货量 120GWh，同比增长明显」的 120GWh 属于 shipment，不能被后半句的同比增长抢判成 growth_rate。

        回退验证：metric 换回「窗口内按字典序取首个指标词」时，t1 的 120GWh 变成 growth_rate、
        t2 的 260GWh 是 shipment，不同桶 → 真冲突漏检（wedge_tensions 为空）。
        """
        t1 = _make_track("t1", "储能出货量", [{"key": "S1", "title": "出货量A", "url": "https://a.example/1", "claim": "2025年全球储能电池出货量为 120GWh，同比增长明显"}])
        t2 = _make_track("t2", "储能出货量", [{"key": "S2", "title": "出货量B", "url": "https://b.example/2", "claim": "2025年全球储能电池出货量达到 260GWh，行业高景气"}])
        res = ci.analyze_tracks_clifford([t1, t2], question="储能电池研究")
        numeric = [t for t in res["wedge_tensions"] if t["kind"] == "numeric_conflict"]
        self.assertEqual(len(numeric), 1, res["wedge_tensions"])
        self.assertEqual(numeric[0]["metric"], "shipment")
        # 增速数值自身仍归 growth_rate，不因分句规则丢失
        t3 = _make_track("t3", "储能出货量", [{"key": "S3", "title": "出货量C", "url": "https://c.example/3", "claim": "2025年全球储能电池出货量同比增长 30%"}])
        t4 = _make_track("t4", "储能出货量", [{"key": "S4", "title": "出货量D", "url": "https://d.example/4", "claim": "2025年全球储能电池出货量同比增长 42%"}])
        res2 = ci.analyze_tracks_clifford([t3, t4], question="储能电池研究")
        self.assertTrue(any(t["kind"] == "numeric_conflict" and t["metric"] == "growth_rate" for t in res2["wedge_tensions"]), res2["wedge_tensions"])

    def test_followup_queries_never_contain_bigram_fragments(self):
        t1 = _make_track("a", "固态电池界面阻抗", [{"key": "S1", "title": "阻抗", "url": "https://a.example/1", "claim": "固态电池硫化物电解质界面阻抗较高，锂枝晶生长抑制仍是难点"}])
        t2 = _make_track("b", "固态电池界面阻抗高", [{"key": "S2", "title": "阻抗分析", "url": "https://b.example/2", "claim": "硫化物固态电解质界面阻抗偏高，抑制锂枝晶生长存在较大难点"}])
        res = ci.analyze_tracks_clifford([t1, t2], question="固态电池研究")
        for f in ci.plan_clifford_followups(res, "固态电池研究", max_tracks=3):
            tokens = f["question"].split()
            for bad in ("收达", "锂是", "是储", "芯主", "态电", "面阻"):
                self.assertNotIn(bad, tokens)


class TestCliffordABSuperiority(unittest.TestCase):
    def test_ab_semantic_homogenization_caught_when_url_jaccard_is_zero(self):
        shared_body = "新能源储能电池市场规模持续扩张 磷酸铁锂电芯成本下降 头部厂商产能利用率提升"
        tracks = [
            _make_track(f"track-{i}", shared_body, [{"key": f"S{i}", "title": f"储能行业分析 {i}", "url": f"https://mirror-{i}.example.com/art", "claim": shared_body}])
            for i in range(1, 4)
        ]
        self.assertFalse(wr.detect_track_homogenization(tracks)["homogenized"])
        self.assertTrue(ci.analyze_tracks_clifford(tracks, question="新能源储能电池市场")["semantic_homogenized"])

    def test_ab_true_numeric_tension_caught_vs_control_off(self):
        t1 = _make_track("market-a", "AI 算力芯片市场规模 2026 年", [{"key": "S1", "title": "机构A测算", "url": "https://firm-a.example/report", "claim": "AI 算力芯片市场规模达到 120亿美元", "confidence": "high"}])
        t2 = _make_track("market-b", "AI 算力芯片市场规模 2026 年", [{"key": "S2", "title": "机构B测算", "url": "https://firm-b.example/report", "claim": "AI 算力芯片市场规模达到 480亿美元", "confidence": "high"}])
        sources, ledger = wr.build_ledger([t1, t2])
        trks = [{"id": "market-a", "title": "A", "question": "q1"}, {"id": "market-b", "title": "B", "question": "q2"}]
        ctrl_followups = wr.plan_followup(ledger, trks, max_tracks=2, research_question="AI 算力芯片市场规模", clifford_analysis=None)
        self.assertEqual(ctrl_followups, [])
        self.assertEqual(wr.evaluate_gates(sources, ledger, [], [], clifford=None)["conclusion_cap"], "high")

        cliff = ci.analyze_tracks_clifford([t1, t2], question="AI 算力芯片市场规模")
        self.assertTrue(any(t["kind"] == "numeric_conflict" for t in cliff["wedge_tensions"]))
        treat_followups = wr.plan_followup(ledger, trks, max_tracks=2, research_question="AI 算力芯片市场规模", clifford_analysis=cliff)
        treat_gates = wr.evaluate_gates(sources, ledger, [], [], clifford=cliff)
        self.assertTrue(any(f["id"].startswith("wedge-reconcile-") for f in treat_followups))
        self.assertEqual(treat_gates["conclusion_cap"], "medium")
        self.assertTrue(any(w["id"] == "cross_track_wedge_tension" for w in treat_gates["warnings"]))

    def test_ggr_scores_used_in_context_and_brief(self):
        t1 = _make_track("t1", "储能电芯成本 80亿元", [{"key": "S1", "title": "电芯投资成本 80亿元", "url": "https://a.example/1", "claim": "储能电芯投资成本 80亿元", "relevance": 0.8}])
        t2 = _make_track("t2", "储能电芯成本 160亿元", [{"key": "S2", "title": "电芯投资成本 160亿元", "url": "https://b.example/2", "claim": "储能电芯投资成本 160亿元 固态电解质 回收", "relevance": 0.8}])
        cliff = ci.analyze_tracks_clifford([t1, t2], question="储能电芯成本")
        srcs = [s for r in [t1, t2] for s in r["sources"]]
        pkt = ci.build_worker_context_packet(cliff, "t1", role="quant_auditor", sources=srcs)
        self.assertIn("GGR High-Density Evidence Anchors", pkt)
        self.assertIn("Team Role Directive", pkt)
        self.assertLess(len(pkt), 1200)
        self.assertIn("top_ggr_sources", ci.build_synthesis_brief(cliff))


class TestRoleTeamAndHostProtocol(unittest.TestCase):
    def test_stage_team_state_keeps_ggr_anchors_in_packets(self):
        """stage 2+ 的上下文包必须带得出 GGR 高密度证据锚点（来源键不得被 U1.. 重编号打断）。

        回退验证：把 flat_sources 的 key 改回 f"U{len+1}" 后 packet 里查不到 ggr_source_scores，本测试红。
        """
        import wide_research_team_io as tio
        prior = [
            _make_track("a", "固态电池量产良率提升", [{"key": "S1", "title": "固态电池量产报告", "url": "https://example.com/a", "claim": "固态电池2025年量产良率85%，成本2元/Wh", "excerpt": "固态电池 良率 成本", "confidence": "high"}]),
            _make_track("b", "硫化物电解质界面阻抗", [{"key": "S2", "title": "硫化物电解质研究", "url": "https://example.com/b", "claim": "硫化物固态电解质界面阻抗偏高导致循环寿命下降", "excerpt": "界面阻抗 循环寿命", "confidence": "medium"}]),
        ]
        _ana, packets = tio._build_stage_team_state(prior, question="固态电池量产", planned=[{"id": "c", "role": "quant_auditor"}])
        self.assertIn("GGR High-Density Evidence Anchors", packets.get("c", ""), packets.get("c", ""))
        self.assertIn("[S1]", packets["c"])

    def test_run_write_report_without_run_dir_persists_followups(self):
        """write_report=True 且未传 run_dir 时（target_dir 是临时目录）补漏轨落盘不得崩。"""
        from unittest import mock

        calls = {"n": 0}

        def fake_exec(track, *, max_results, timeout, depth, mode, shared_cache, finding_urls_out=None, track_routes_out=None, relevance_question=""):
            tid = track["id"]
            calls["n"] += 1
            claim = f"轨道 {tid} 的独立证据 {tid * 3}，与其它轨道文本互不相同"
            row = wr.normalize_track_result({
                "track_id": tid, "summary": f"主题 {tid}", "findings": [claim],
                "sources": [{"title": f"来源 {tid}", "url": f"https://example.com/{tid}", "claim": claim, "excerpt": claim, "confidence": "high"}],
                "gaps": ["缺少一手 PDF 原文证据"] if calls["n"] <= 2 else [],
                "disagreements": [], "error": "",
            }, tid)
            if finding_urls_out is not None:
                finding_urls_out[tid] = [s["url"] for s in row.get("sources") or []]
            return row

        tracks = [{"id": f"t{i}", "title": f"轨道 {i}", "question": f"固态电池 方向 {i}"} for i in (1, 2)]
        with mock.patch.object(wr, "_execute_track_search", side_effect=fake_exec), mock.patch.dict(os.environ, {"ARGO_NO_CACHE": "1"}):
            res = wr.run_wide_research("固态电池 2025 量产", tracks=tracks, write_report=True, run_dir=None, followup=True, max_tracks=2, max_results=3)
        self.assertGreaterEqual(res["stats"]["followupTracks"], 1)
        self.assertTrue((Path(res["run_dir"]) / "followup_tracks.json").is_file())

    def test_roles_assigned_complementarily(self):
        tracks = [
            {"id": "t1", "title": "官方一手定义与财报出处", "question": "q1", "rationale": "official filings"},
            {"id": "t2", "title": "成本与市场规模量化数据", "question": "q2", "rationale": "quant data"},
            {"id": "t3", "title": "质疑反例与证伪风险", "question": "q3", "rationale": "falsification"},
            {"id": "t4", "title": "英文国际视角对照", "question": "q4", "rationale": "international"},
        ]
        roles = ct.assign_team_roles(tracks)
        self.assertEqual([r["role"] for r in roles], ["primary_retriever", "quant_auditor", "falsifier", "cross_lingual"])
        self.assertTrue(all(r.get("role_directive") for r in roles))

    def test_stage_merge_host_team_loop(self):
        tracks = [
            {"id": "t-base", "title": "官方一手定义与核心事实", "question": "储能电池 官方 定义 规模"},
            {"id": "t-check", "title": "核心数据测算口径", "question": "储能电池 数据 测算", "depends_on": ["t-base"]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "tracks"
            tdir.mkdir()
            p0 = _run_cli("stage", "--tracks", json.dumps(tracks, ensure_ascii=False), "--question", "储能电池市场规模", "--run-dir", tmp, "--stage-index", "0")
            self.assertEqual(p0["team_mode"], "clifford_role_team")
            self.assertFalse(p0["all_stages_complete"])
            self.assertTrue(all("worker_prompt" in t and "Role=" in t["worker_prompt"] for t in p0["dispatch_tracks"]))
            for tid in p0["current_stage"]["track_ids"]:
                (tdir / f"{tid}.json").write_text(json.dumps({
                    "track_id": tid, "summary": "储能电池 2025 市场规模 500亿元",
                    "findings": ["2025 储能电池市场规模达到 500亿元，同比增长 30%"],
                    "sources": [{"title": "官方统计", "url": "https://official.example/stat", "claim": "2025年储能电池市场规模为 500亿元"}],
                }), encoding="utf-8")
            p1 = _run_cli("stage", "--tracks", json.dumps(tracks, ensure_ascii=False), "--question", "储能电池市场规模", "--run-dir", tmp, "--stage-index", "2")
            self.assertTrue(p1["all_stages_complete"])
            m = _run_cli("merge", "--run-dir", tmp, "--summary", "储能市场增长", "--answer", "储能电池市场规模扩大 [S1]")
            self.assertIn("quality_gate_results", m)
            self.assertIn("clifford_interaction", m)

    def test_followup_cli_persists_prompts_and_specs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "tracks"
            tdir.mkdir()
            for i, (tid, val) in enumerate((("a", 120), ("b", 480)), 1):
                (tdir / f"{tid}.json").write_text(json.dumps({
                    "track_id": tid, "summary": f"AI 算力芯片市场规模 {val}亿美元",
                    "sources": [{"title": "机构测算", "url": f"https://m{i}.example/r", "claim": f"2026年 AI 算力芯片市场规模为 {val}亿美元"}],
                }), encoding="utf-8")
            out = _run_cli("followup", "--run-dir", tmp, "--question", "AI 算力芯片市场规模", "--max-tracks", "2")
            self.assertTrue(out["triggered"])
            self.assertTrue(any(f["id"].startswith("wedge-reconcile-") for f in out["follow_up_tracks"]))
            self.assertTrue(all("worker_prompt" in f for f in out["follow_up_tracks"]))
            self.assertTrue((Path(tmp) / "followup_tracks.json").is_file())


if __name__ == "__main__":
    unittest.main()
