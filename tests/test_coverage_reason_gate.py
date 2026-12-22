#!/usr/bin/env python3
"""test_coverage_reason_gate.py — 覆盖结论的「原因自明」门禁。

## 为什么要这道门（2026-12-22 实测）

同一次实测里出现两个「结论对、但说不清为什么」的缺陷：

  1. `coverage_map[].status=NOT_COVERED` 只有三态，无法区分两种成因：
       - 该维度一条结果都没有（`no_results`）
       - 有结果但全是转述/聚合页，没有一手（`no_primary`）
     两者后续动作相反（前者要换源扩查询，后者要 `--verify` 抓原文），
     而 `uncovered_dimensions` 失败项只给维度名，Agent 只能猜。
  2. `blind_spots[].reason` 对「有结果但无一手」也写成「无结果」，
     实测 ` sulfide solid electrolyte...` 那条包返回 4 条 yuanbao 结果、
     却报「无结果」，读者会以为检索失败。

同时暴露第三个：单引擎塌缩（4 条结果全部来自 `yuanbao`，`engine_count=1`）
在 `quality_gate_results` 里**没有任何条目**——只体现为 `conclusion_cap=low`
加一句 gaps 里的「来源多样性不足」，而 gaps 不进 `quality_gate_results`，
消费方看不到。检索塌缩是「结论为什么不可信」的直接原因，必须进 gate。

## 判据（MECE：status × reason_code 两两互斥且穷尽）

    status=COVERED      ← two_plus_primary
    status=PARTIAL      ← single_primary
    status=NOT_COVERED  ← no_results | no_primary   （按「有无结果行」二分）

三个 warning 各自的触发条件互斥：
    single_engine_collapse  ← 该维度有结果且 engine_count<=1
    low_engine_diversity    ← 整包 source_distribution 只有 1 个引擎
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engine_states as st  # noqa: E402
import research_dossier  # noqa: E402
from research_gates import evaluate_dossier_gates  # noqa: E402


def _primary(i: int, host: str = "arxiv.org", source: str = "arxiv") -> dict:
    return {
        "title": f"论文 {i}",
        "url": f"https://{host}/abs/{i}",
        "source": source,
        "snippet": f"第 {i} 篇一手论文的摘要内容，长度足够触发正文聚类判定。",
    }


def _retelling(i: int, host: str = "zhihu.com") -> dict:
    return {
        "title": f"转述 {i}",
        "url": f"https://{host}/p/{i}",
        "source": "zhihu",
        "snippet": f"第 {i} 篇二手转述的摘要内容，长度足够触发正文聚类判定。",
    }


def _sub(intent: str, results: list[dict], engine: str = "anysearch") -> dict:
    return {
        "intent": intent,
        "sub_query": intent,
        "strategy": "general",
        "results": results,
        "engines_used": [engine] if results else [],
        "elapsed_ms": 10,
    }


def _dossier(subs: list[dict], engines: list[str] | None = None) -> dict:
    """按桩数据合成 dossier。

    `engines` 显式给出整包引擎集合（默认从结果行的 source 字段反推，那反映的是
    「哪个引擎返回了结果」，而不是「这次取证调用了哪几个引擎」）。两者在真实
    链路里不同：指定 priority_sources 时调用的引擎数 > 有结果的引擎数。
    """
    merged: list[dict] = []
    inferred: set[str] = set()
    for s in subs:
        merged.extend(s["results"])
        inferred.update(s["engines_used"])
    engines = list(engines) if engines is not None else sorted(inferred)
    return research_dossier.build_dossier(
        "测试问题",
        {
            "sub_results": subs,
            "merged_results": merged,
            "engines_used": engines,
            "total_results": len(merged),
            "elapsed_ms": 10,
        },
        [],
        {},
        mode="auto",
    )


class TestCoverageReasonCode:
    """status × reason_code 必须 MECE 且可机械判定。"""

    def test_vocabulary_is_registered(self):
        assert st.COVERAGE_REASONS == {
            st.COVERAGE_REASON_NO_RESULTS,
            st.COVERAGE_REASON_NO_PRIMARY,
            st.COVERAGE_REASON_SINGLE_PRIMARY,
            st.COVERAGE_REASON_TWO_PLUS_PRIMARY,
        }
        assert st.COVERAGE_REASONS <= set(st.get_states("coverage_reason"))
        # status 与 reason 两套词表不得混用同名字面量
        assert st.COVERAGE_REASON_NO_RESULTS != st.COVERAGE_NOT_COVERED

    def test_two_primary_clusters_is_covered(self):
        d = _dossier([_sub("A", [_primary(1), _primary(2)])])
        cm = d["coverage_map"][0]
        assert cm["status"] == st.COVERAGE_COVERED
        assert cm["reason_code"] == st.COVERAGE_REASON_TWO_PLUS_PRIMARY

    def test_one_primary_cluster_is_partial(self):
        d = _dossier([_sub("A", [_primary(1)])])
        cm = d["coverage_map"][0]
        assert cm["status"] == st.COVERAGE_PARTIAL
        assert cm["reason_code"] == st.COVERAGE_REASON_SINGLE_PRIMARY

    def test_no_results_is_no_results(self):
        d = _dossier([_sub("A", [])])
        cm = d["coverage_map"][0]
        assert cm["status"] == st.COVERAGE_NOT_COVERED
        assert cm["reason_code"] == st.COVERAGE_REASON_NO_RESULTS

    def test_results_without_primary_is_no_primary(self):
        """有结果但全转述 → no_primary，不是 no_results（实测误报的回归点）。"""
        d = _dossier([_sub("A", [_retelling(1), _retelling(2), _retelling(3)])])
        cm = d["coverage_map"][0]
        assert cm["status"] == st.COVERAGE_NOT_COVERED
        assert cm["reason_code"] == st.COVERAGE_REASON_NO_PRIMARY
        assert cm["result_count"] == 3


class TestBlindSpotAccuracy:
    """blind_spots 的 reason 必须与成因一致，不把「无一手」说成「无结果」。"""

    def test_no_primary_does_not_claim_no_results(self):
        d = _dossier([_sub("A", [_retelling(1), _retelling(2)])])
        spot = next(b for b in d["blind_spots"] if b["dimension"] == "A")
        assert spot["code"] == st.COVERAGE_REASON_NO_PRIMARY
        assert "无结果" not in spot["reason"]
        assert "一手" in spot["reason"]

    def test_no_results_keeps_no_results_wording(self):
        d = _dossier([_sub("A", [])])
        spot = next(b for b in d["blind_spots"] if b["dimension"] == "A")
        assert spot["code"] == st.COVERAGE_REASON_NO_RESULTS
        # 说清「为什么」而不是只丢一个结论词
        assert "一条结果都没有" in spot["reason"]

    def test_partial_single_engine_is_reported(self):
        """单一手簇 + 单引擎 → PARTIAL，blind_spots 说明覆盖只到一簇。"""
        d = _dossier([_sub("A", [_primary(1)], engine="yuanbao")])
        spot = next(b for b in d["blind_spots"] if b["dimension"] == "A")
        assert spot["code"] == st.COVERAGE_REASON_SINGLE_PRIMARY
        assert "一簇" in spot["reason"]


class TestSingleEngineCollapseGate:
    """检索塌缩成单引擎必须进 quality_gate_results，不能只躺在 gaps 里。"""

    def test_single_engine_package_warns(self):
        d = _dossier([_sub("A", [_retelling(1), _retelling(2), _retelling(3)],
                           engine="zhihu")], engines=["zhihu"])
        out = evaluate_dossier_gates(d)
        warn = {w["id"]: w for w in out["warnings"]}
        assert "single_engine_collapse" in warn, (
            "单引擎塌缩未进 gate（消费方只看 quality_gate_results，看不到 gaps）"
        )
        detail = warn["single_engine_collapse"]
        assert detail["engine_count"] == 1
        assert detail["engines"] == ["zhihu"]

    def test_multi_engine_package_does_not_warn(self):
        """整包用两个引擎取证时不得报塌缩（判据是整包口径，不是单维度）。"""
        subs = [
            _sub("A", [_primary(1, "arxiv.org")], engine="arxiv"),
            _sub("B", [_primary(2, "semanticscholar.org", "semantic_scholar")],
                 engine="semantic_scholar"),
        ]
        d = _dossier(subs, engines=["arxiv", "semantic_scholar"])
        out = evaluate_dossier_gates(d)
        ids = [w["id"] for w in out["warnings"]]
        assert "single_engine_collapse" not in ids

    def test_empty_dimension_does_not_warn(self):
        """零结果不是「塌缩」——那是 no_results，别报成引擎塌缩。"""
        d = _dossier([_sub("A", [])])
        out = evaluate_dossier_gates(d)
        ids = [w["id"] for w in out["warnings"]]
        assert "single_engine_collapse" not in ids

    def test_single_engine_package_caps_medium(self):
        """有 warning 即封顶 medium；即便覆盖失败已封顶 low，也不得再放宽。"""
        d = _dossier([_sub("A", [_retelling(1), _retelling(2)],
                           engine="yuanbao")])
        out = evaluate_dossier_gates(d)
        assert out["conclusion_cap"] in (st.CONCLUSION_CAP_LOW, st.CONCLUSION_CAP_MEDIUM)
        assert out["passed"] is False


class TestUncoveredFailureSelfExplain:
    """uncovered_dimensions 必须带原因码与下一步动作。"""

    def test_failure_names_reason_and_action(self):
        d = _dossier([_sub("A", [_retelling(1), _retelling(2)])])
        out = evaluate_dossier_gates(d)
        failure = next(f for f in out["failures"] if f["id"] == "uncovered_dimensions")
        assert failure["reasons"]["A"] == st.COVERAGE_REASON_NO_PRIMARY
        assert failure["next_evidence_action"]

    def test_no_results_action_differs_from_no_primary(self):
        """两种成因的下一步动作必须不同，否则「说清原因」没有可执行含义。"""
        d_none = _dossier([_sub("A", [])])
        d_retell = _dossier([_sub("A", [_retelling(1), _retelling(2)])])
        a = next(f for f in evaluate_dossier_gates(d_none)["failures"]
                 if f["id"] == "uncovered_dimensions")["next_evidence_action"]
        b = next(f for f in evaluate_dossier_gates(d_retell)["failures"]
                 if f["id"] == "uncovered_dimensions")["next_evidence_action"]
        assert a != b

    def test_covered_dossier_has_no_uncovered_failure(self):
        d = _dossier([_sub("A", [_primary(1), _primary(2)])])
        out = evaluate_dossier_gates(d)
        assert "uncovered_dimensions" not in [f["id"] for f in out["failures"]]
        assert out["passed"] is True

class TestStatusReasonAreOneSource:
    """status 与 reason_code 必须逐值对拍：改 status 判定不改原因码即红。"""

    def test_status_and_reason_never_disagree(self):
        cases = [
            ([_primary(1), _primary(2)], st.COVERAGE_COVERED, st.COVERAGE_REASON_TWO_PLUS_PRIMARY),
            ([_primary(1)], st.COVERAGE_PARTIAL, st.COVERAGE_REASON_SINGLE_PRIMARY),
            ([], st.COVERAGE_NOT_COVERED, st.COVERAGE_REASON_NO_RESULTS),
            ([_retelling(1), _retelling(2)], st.COVERAGE_NOT_COVERED, st.COVERAGE_REASON_NO_PRIMARY),
        ]
        for results, want_status, want_reason in cases:
            sr = {"results": results}
            assert research_dossier.coverage_status(sr) == want_status, results
            assert research_dossier.coverage_reason(sr) == want_reason, results

    def test_reason_vocab_is_fully_projected(self):
        """四个原因码都必须在词表与映射里，不允许只实现一半。"""
        assert set(st.COVERAGE_STATUS_TO_REASON.values()) == {
            st.COVERAGE_REASON_TWO_PLUS_PRIMARY,
            st.COVERAGE_REASON_SINGLE_PRIMARY,
            st.COVERAGE_REASON_NO_PRIMARY,
        }
        # NOT_COVERED 是二选一，映射表只存其中「有结果」那支；另一支由有无结果行判定
        assert st.COVERAGE_REASON_NO_RESULTS not in st.COVERAGE_STATUS_TO_REASON.values()
        assert st.COVERAGE_REASONS == set(st.get_states("coverage_reason"))

    def test_every_reason_has_a_detail_and_action(self):
        for code in sorted(st.COVERAGE_REASONS):
            why, action = research_dossier.coverage_reason_detail(code)
            if code == st.COVERAGE_REASON_TWO_PLUS_PRIMARY:
                assert why and action == ""
            else:
                assert why and action, f"{code} 缺原因句或下一步动作"


class TestGateAndReportSelfClarity:
    """2026-12-22 审计补漏：旧 dossier 零结果回落、同名维度消歧与报告去重动作展示。"""

    def test_legacy_uncovered_zero_results_falls_back_to_no_results(self):
        legacy_dossier = {
            "sources": [{"url": "https://example.org/a", "engine": "anysearch"}],
            "coverage_map": [
                {"dimension": "历史维度", "sub_query": "q1", "status": st.COVERAGE_NOT_COVERED, "result_count": 0},
            ],
            "source_distribution": {"anysearch": 1, "wikipedia": 1},
        }
        out = evaluate_dossier_gates(legacy_dossier)
        failure = next(f for f in out["failures"] if f["id"] == "uncovered_dimensions")
        assert failure["reasons"]["历史维度"] == st.COVERAGE_REASON_NO_RESULTS
        assert "换源" in failure["next_evidence_action"]

    def test_duplicate_dimension_names_do_not_overwrite_in_reasons(self):
        d = _dossier([_sub("成本", []), {**_sub("成本", [_retelling(1)]), "sub_query": "成本 二手"}])
        out = evaluate_dossier_gates(d)
        failure = next(f for f in out["failures"] if f["id"] == "uncovered_dimensions")
        assert len(failure["reasons"]) == 2
        assert set(failure["reasons"].values()) == {
            st.COVERAGE_REASON_NO_RESULTS,
            st.COVERAGE_REASON_NO_PRIMARY,
        }
        assert "换源" in failure["next_evidence_action"]
        assert "fetch" in failure["next_evidence_action"]

    def test_print_deep_report_shows_next_action_and_single_gaps_section(self, capsys):
        import research_report
        d = _dossier([_sub("A", [_retelling(1), _retelling(2)])])
        d["gaps"] = ["缺口一条"]
        d["quality_gate_results"] = evaluate_dossier_gates(d)
        d["conclusion_cap"] = d["quality_gate_results"]["conclusion_cap"]
        research_report.print_deep_report(d)
        out = capsys.readouterr().out
        assert out.count("缺口一条") == 1, "gaps 不得重复打印两次"
        assert "下一步" in out and "fetch" in out, "取证门禁应展示失败项的 next_evidence_action"
