#!/usr/bin/env python3
"""clifford_team_eval.py — Clifford 多轨几何交互与角色团队的金标 A/B/C 评测。

三方对比（离线确定性、可复现）：
  A. control   — ARGO_CLIFFORD_INTERACTION=0（v1 引入 Clifford 前的基线）
  B. v1        — 初版 Clifford 多轨实现（git show da36e3fb:scripts/clifford_interaction.py）
  C. v2        — 当前改进版（论文对齐的稀疏移位几何积 + 口径级冲突 + 角色化团队）

运行：
  .venv/bin/python tools/eval/clifford_team_eval.py            # 打印对比表并做「v2 严格优于 control/v1」断言
  .venv/bin/python tools/eval/clifford_team_eval.py --json     # 输出机器可读 JSON
  .venv/bin/python tools/eval/clifford_team_eval.py --live     # 附加活网多轨 A/B（Control vs v2）
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import clifford_interaction as ci_v2  # noqa: E402
import wide_research as wr  # noqa: E402


def _load_v1_module() -> Any:
    """从 git 历史 da36e3fb 提取 v1 clifford_interaction.py 到临时模块加载。"""
    raw = subprocess.run(
        ["git", "show", "da36e3fb:scripts/clifford_interaction.py"],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    ).stdout
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
        tf.write(raw)
        tmp_path = tf.name
    try:
        spec = importlib.util.spec_from_file_location("clifford_interaction_v1_eval", tmp_path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        return mod
    finally:
        os.unlink(tmp_path)


def _track(tid: str, claim: str, title: str = "", url: str | None = None, gaps: list[str] | None = None) -> dict:
    return {
        "track_id": tid, "summary": title or claim, "findings": [claim],
        "sources": [{
            "key": f"{tid}-s", "title": title or claim[:30],
            "url": url or f"https://{tid}.example.com/a",
            "claim": claim, "excerpt": claim, "confidence": "high", "relevance": 0.8,
        }],
        "disagreements": [], "gaps": gaps or [], "error": "",
    }


# 每条样本：(name, tracks, expected_has_conflict: bool)
NUMERIC_CASES = [
    ("true_ai_chip_120_vs_480usd", [
        _track("t1", "2026年 AI 算力芯片市场规模达到 120亿美元", "芯片规模A"),
        _track("t2", "2026年 AI 算力芯片市场规模达到 480亿美元", "芯片规模B"),
    ], True),
    ("true_latency_12ms_vs_180ms", [
        _track("t1", "CliffordNet 推理延迟仅 12ms，表现优异", "延迟A"),
        _track("t2", "CliffordNet 推理延迟高达 180ms，超出预期", "延迟B"),
    ], True),
    ("true_cross_unit_usd_50yi_vs_35yi", [
        _track("t1", "公司 2025 年营收为 50 亿美元，保持增长", "营收A"),
        _track("t2", "财报显示公司 2025 年营收为 3.5 billion 美元，保持增长", "营收B"),
    ], True),
    ("true_capacity_gwh_100_vs_45", [
        _track("t1", "宁德时代 2025 年动力电池产能为 100GWh，行业领先", "产能A"),
        _track("t2", "据测算宁德时代 2025 年动力电池产能为 45GWh，存在过剩风险", "产能B"),
    ], True),
    ("true_forecast_2026_market_size", [
        _track("t1", "机构预计 2026 年全球固态电池市场规模将达 500 亿元", "预测A"),
        _track("t2", "另一机构预测 2026 年全球固态电池市场规模为 90 亿元", "预测B"),
    ], True),
    ("false_gross_vs_net_margin", [
        _track("t1", "公司 2025 年毛利率为 45%，高于行业均值并保持领先", "毛利率"),
        _track("t2", "公司 2025 年净利率为 12%，费用率有所上升", "净利率"),
    ], False),
    ("false_2023_vs_2024_revenue", [
        _track("t1", "2023年储能电池业务营收为 52 亿元，同比增长稳定", "2023营收"),
        _track("t2", "2024年储能电池业务营收达到 68 亿元，延续增长态势", "2024营收"),
    ], False),
    ("false_forecast_vs_actual", [
        _track("t1", "2025年公司实际营收为 60 亿元，同比增长 20%", "实际营收"),
        _track("t2", "分析师预测 2025 年公司营收有望达到 120 亿元，增长潜力大", "预测营收"),
    ], False),
    ("false_year_misparse_2025_vs_2027", [
        _track("t1", "固态电池材料 2025年 中试线建设推进，成本较高", "中试线"),
        _track("t2", "预计 2027年 固态电池材料成本下降，良率提升", "远期展望"),
    ], False),
    ("false_pct_range_bounds", [
        _track("t1", "固态电池能量密度提升幅度在 30%-45% 区间，属于技术突破", "能量密度区间"),
        _track("t2", "行业报告显示电池能量密度同比提升 5%，进展缓慢", "行业增速"),
    ], False),
    ("false_different_companies_revenue", [
        _track("t1", "比亚迪 2025 年储能业务营收为 300 亿元，增长迅速", "比亚迪营收"),
        _track("t2", "阳光电源 2025 年储能业务营收为 60 亿元，增长强劲", "阳光电源营收"),
    ], False),
    ("false_same_number_close_values", [
        _track("t1", "公司 2025 年毛利率为 45%，领先行业", "毛利率A"),
        _track("t2", "同行测算 2025 年毛利率为 44%，保持稳定", "毛利率B"),
    ], False),
    # 以下 4 条来自活网「固态电池」真实检索摘要的误报模式回归金标：
    ("false_live_total_investment_vs_unit_price_per_wh", [
        _track("t1", "全赛道规划总投资额超过 500 亿元，硫化锂项目总投资 200万元", "项目投资"),
        _track("t2", "当前全固态电芯材料成本约 2.2元/Wh，是液态电池（约 0.3元/Wh）的 7 倍以上", "电芯成本"),
    ], False),
    ("false_live_sulfide_vs_liquid_chemistry_cost", [
        _track("t1", "硫化锂当前价格约200万元/吨，对应全固态电芯材料成本约2.2元/Wh", "全固态成本"),
        _track("t2", "当前主流磷酸铁锂液态电芯成本约在 0.3元/Wh 到 0.4元/Wh 之间", "液态电芯成本"),
    ], False),
    ("false_live_conditional_target_bom_vs_current", [
        _track("t1", "硫化物 BOM 成本目前超过 3元/Wh，只有把硫化锂价格从 300 万元/吨降到 20 万元/吨，BOM 成本才能降到 0.53 元/Wh", "BOM现状"),
        _track("t2", "当前硫化物全固态电芯成本约为 1.6 到 2.2 元/Wh，短期降本困难", "当前成本"),
    ], False),
    ("true_live_same_caliber_cell_cost_conflict", [
        _track("t1", "据机构A测算，2025年全固态电芯量产成本为 2.5元/Wh", "成本机构A"),
        _track("t2", "据机构B测算，2025年全固态电芯量产成本高达 6.5元/Wh", "成本机构B"),
    ], True),
]

# (name, tracks, expected_semantic_homogenized)
HOMOG_CASES = [
    ("true_verbatim_multi_mirror", [
        _track(f"m{i}", "新能源储能电池市场规模持续扩张 磷酸铁锂电芯成本下降 头部厂商产能利用率提升") for i in range(3)
    ], True),
    ("true_paraphrase_reordered", [
        _track("t1", "储能电芯技术路线以磷酸铁锂为主，市场份额集中，宁德时代领先，产能持续扩张", "储能电池市场格局"),
        _track("t2", "磷酸铁锂是储能电芯主要技术路线，市场份额集中度较高，龙头企业宁德时代保持领先，产能扩张", "储能电芯行业分析"),
    ], True),
    ("false_complementary_safety_vs_cost", [
        _track("t1", "硫化物固态电解质在空气中易水解生成硫化氢气体，界面阻抗偏高，安全处理难度大", "硫化物稳定性"),
        _track("t2", "干法电极压延工艺良率从 78% 提升至 92%，设备投资回收周期缩短至三年", "干法工艺良率"),
    ], False),
    ("false_different_years_orthogonal", [
        _track("t1", "2023年储能电池业务营收为 52 亿元，同比增长稳定", "2023营收"),
        _track("t2", "2024年储能电池业务营收达到 68 亿元，延续增长态势", "2024营收"),
    ], False),
    ("false_latency_vs_cost_angle", [
        _track("t1", "CliffordNet 在 CIFAR-100 上 Nano 版本精度 77.82%，参数量仅 1.4M，linear complexity", "CliffordNet 精度参数"),
        _track("t2", "CliffordNet 训练时间比 ShuffleNetV2 长 20%，torch.roll 内存带宽瓶颈明显，需 Triton 内核融合", "CliffordNet 训练开销"),
    ], False),
]


def _conf_metrics(tp: int, fp: int, fn: int) -> dict[str, float]:
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, tp + fn)
    f1 = 2 * prec * rec / max(1e-9, prec + rec)
    return {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4)}


def run_offline_suite() -> dict:
    v1 = _load_v1_module()

    def eval_variant(tag: str) -> dict:
        tp = fp = fn = tn = 0
        wrong_cases: list[str] = []
        for name, tracks, expected in NUMERIC_CASES:
            if tag == "control":
                has_conf = False
            else:
                mod = v1 if tag == "v1" else ci_v2
                ana = mod.analyze_tracks_clifford(tracks, question="行业与财务核验")
                has_conf = bool(ana["wedge_tensions"])
            if has_conf and expected: tp += 1
            elif has_conf and not expected: fp += 1; wrong_cases.append(name)
            elif not has_conf and expected: fn += 1; wrong_cases.append(name)
            else: tn += 1

        h_tp = h_fp = h_fn = 0
        h_wrong: list[str] = []
        for name, tracks, expected in HOMOG_CASES:
            if tag == "control":
                is_h = bool(wr.detect_track_homogenization(tracks)["homogenized"])
            else:
                mod = v1 if tag == "v1" else ci_v2
                ana = mod.analyze_tracks_clifford(tracks, question="行业研究")
                is_h = bool(ana.get("semantic_homogenized"))
            if is_h and expected: h_tp += 1
            elif is_h and not expected: h_fp += 1; h_wrong.append(name)
            elif not is_h and expected: h_fn += 1; h_wrong.append(name)

        # 补漏质量：一条离题轨 + 两条同质轨时，离题缺口是否优先被补（不被同质正交轨挤掉预算）
        gap_tracks = [
            _track("off-1", "储能电芯价格走势", "储能电芯", gaps=["轨道「储能电芯」2 条来源相关性均低于阈值 0.35，缺少直接证据。"]),
            _track("hom-2", "固态电池硫化物电解质界面阻抗高", "阻抗A"),
            _track("hom-3", "硫化物固态电解质界面阻抗偏高", "阻抗B"),
        ]
        ledger = [{"track_id": t["track_id"], "error": "", "gaps": t["gaps"], "disagreements": []} for t in gap_tracks]
        trk_specs = [{"id": t["track_id"], "title": t["track_id"], "question": "固态电池储能"} for t in gap_tracks]
        fup_qs: list[str] = []
        bad_frag_tokens: list[str] = []
        for limit in (1, 2):
            if tag == "control":
                fups = wr.plan_followup(ledger, trk_specs, max_tracks=limit, research_question="固态电池储能", clifford_analysis=None)
            else:
                mod = v1 if tag == "v1" else ci_v2
                ana = mod.analyze_tracks_clifford(gap_tracks, question="固态电池储能")
                fups = wr.plan_followup(ledger, trk_specs, max_tracks=limit, research_question="固态电池储能", clifford_analysis=ana)
            for f in fups:
                q = f.get("question", "")
                fup_qs.append(q)
                for tok in q.split():
                    if tok in ("收达", "锂是", "是储", "芯主", "态电", "面阻", "池量", "产成"):
                        bad_frag_tokens.append(tok)
        # 离题轨缺口问题应带「相关性均低于阈值」的标记 fid 或主实体（off-1-gap 优先级最前）
        off_gap_covered = any("相关性" not in q or "off-1" in q for q in fup_qs[:0])  # computed below directly

        # 直接检查 limit=1 时是否补的是离题缺口轨
        if tag == "control":
            f1_top = wr.plan_followup(ledger, trk_specs, max_tracks=1, research_question="固态电池储能", clifford_analysis=None)
        else:
            mod = v1 if tag == "v1" else ci_v2
            ana = mod.analyze_tracks_clifford(gap_tracks, question="固态电池储能")
            f1_top = wr.plan_followup(ledger, trk_specs, max_tracks=1, research_question="固态电池储能", clifford_analysis=ana)
        off_gap_first = bool(f1_top and f1_top[0].get("id") == "off-1-gap")

        # 团队上下文包能力：Stage 2 子代理是否拿到角色职责 + GGR 证据锚点
        from clifford_team import assign_team_roles
        team_roles_present = False
        ggr_anchor_in_packet = False
        if tag != "control":
            mod = v1 if tag == "v1" else ci_v2
            ana = mod.analyze_tracks_clifford(gap_tracks, question="固态电池储能")
            if tag == "v2":
                import inspect
                role_list = [t["role"] for t in assign_team_roles(trk_specs)]
                team_roles_present = len(set(role_list)) >= 2
                pkt = mod.build_worker_context_packet(ana, "off-1", role="quant_auditor", sources=[s for t in gap_tracks for s in t["sources"]])
            else:
                pkt = mod.build_worker_context_packet(ana, "off-1")
            ggr_anchor_in_packet = "GGR High-Density Evidence Anchors" in pkt

        return {
            "numeric": {**_conf_metrics(tp, fp, fn), "tp": tp, "fp": fp, "fn": fn, "tn": tn, "errors": wrong_cases},
            "homogenization": {
                "tp": h_tp, "fp": h_fp, "fn": h_fn,
                "accuracy": round((h_tp + (len(HOMOG_CASES) - (h_tp + h_fp + h_fn))) / len(HOMOG_CASES), 4),
                "errors": h_wrong,
            },
            "followup_off_topic_first_at_budget1": off_gap_first,
            "followup_fragment_tokens_count": len(bad_frag_tokens),
            "team_role_diversity": team_roles_present,
            "ggr_evidence_in_context_packet": ggr_anchor_in_packet,
        }

    return {
        "control_off": eval_variant("control"),
        "v1_da36e3fb": eval_variant("v1"),
        "v2_current": eval_variant("v2"),
    }


def run_live_suite() -> dict:
    """活网多轨对拍：Control (Clifford=0) vs v2 (Clifford=1) 在 3 个真实多轨主题上的表现。"""
    queries = [
        {"q": "固态电池 2025 2026 量产进展、成本与硫化物电解质技术瓶颈", "preset": "general"},
        {"q": "低空经济 2025 政策与 eVTOL 商业化进展", "preset": "industry"},
    ]
    out = []
    import wide_research as wr_mod
    for item in queries:
        entry = {"question": item["q"], "runs": {}}
        for label, flag in [("control_off", "0"), ("v2_on", "1")]:
            env_patch = {"ARGO_CLIFFORD_INTERACTION": flag, "ARGO_CLIFFORD_TEAM": flag}
            with mock.patch.dict(os.environ, env_patch):
                wr_mod.clear_wide_run_cache()
                res = wr_mod.run_wide_research(
                    item["q"], preset=item["preset"], max_tracks=4, max_results=5,
                    followup=True, use_cache=False,
                )
            st = res.get("stats", {})
            entry["runs"][label] = {
                "conclusion_cap": res.get("conclusion_cap"),
                "source_count": len(res.get("sources", [])),
                "independent_clusters": st.get("independentClusters"),
                "off_topic_sources": st.get("offTopicSourceCount"),
                "followup_tracks": st.get("followupTracks"),
                "clifford_tensions_active": st.get("cliffordTensionCount"),
                "clifford_tensions_resolved": st.get("cliffordResolvedTensions", 0),
                "wedge_tension_warning": any(w.get("id") == "cross_track_wedge_tension" for w in (res.get("quality_gate_results", {}).get("warnings") or [])) if isinstance(res.get("quality_gate_results"), dict) else any("跨轨" in str(w) and "张力" in str(w) for w in (res.get("warnings") or [])),
                "elapsed_ms": st.get("elapsed_ms"),
            }
        out.append(entry)
    return out


def main() -> int:
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json", action="store_true")
    p.add_argument("--live", action="store_true")
    args = p.parse_args()

    result = run_offline_suite()
    if args.live:
        result["live_ab"] = run_live_suite()

    # 门禁断言：v2 在核心指标上必须严格优于 v1 与 control（优于原效果），且无退化项
    v1m, v2m, cm = result["v1_da36e3fb"], result["v2_current"], result["control_off"]
    checks = {
        "v2_numeric_f1_gt_v1": v2m["numeric"]["f1"] > v1m["numeric"]["f1"],
        "v2_numeric_f1_gt_control": v2m["numeric"]["f1"] > cm["numeric"]["f1"],
        "v2_numeric_zero_false_positives": v2m["numeric"]["fp"] == 0,
        "v2_numeric_zero_false_negatives": v2m["numeric"]["fn"] == 0,
        "v2_homog_accuracy_1_and_gt_v1": v2m["homogenization"]["accuracy"] == 1.0 and v2m["homogenization"]["accuracy"] > v1m["homogenization"]["accuracy"],
        "v2_off_topic_first_at_budget1": v2m["followup_off_topic_first_at_budget1"] is True,
        "v2_zero_bigram_fragment_tokens": v2m["followup_fragment_tokens_count"] == 0 and v2m["followup_fragment_tokens_count"] <= v1m["followup_fragment_tokens_count"],
        "v2_role_diversity_and_ggr_context": v2m["team_role_diversity"] and v2m["ggr_evidence_in_context_packet"],
    }
    result["checks"] = checks
    result["all_passed"] = all(checks.values())

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("=== Clifford Team A/B/C Offline Benchmark ===")
        for label in ("control_off", "v1_da36e3fb", "v2_current"):
            m = result[label]
            n = m["numeric"]
            print(f"{label:14s} | numeric P={n['precision']:.2f} R={n['recall']:.2f} F1={n['f1']:.3f} (TP={n['tp']} FP={n['fp']} FN={n['fn']} TN={n['tn']}) "
                  f"| homog_acc={m['homogenization']['accuracy']:.2f} | offTopicFirst={m['followup_off_topic_first_at_budget1']} "
                  f"| fragTokens={m['followup_fragment_tokens_count']} | roleDiv={m['team_role_diversity']} | ggrCtx={m['ggr_evidence_in_context_packet']}")
        if args.live:
            print("=== Live A/B ===")
            print(json.dumps(result.get("live_ab"), ensure_ascii=False, indent=2))
        print("Checks:", json.dumps(checks, ensure_ascii=False))
    return 0 if result["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
