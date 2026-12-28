#!/usr/bin/env python3
"""工作包交接、可判定检查、dossier 契约、本地文件入账。"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))


class TestWorkPackages(unittest.TestCase):
    def test_parse_and_stage_respects_depends_on(self):
        from research_work_packages import parse_work_packages, stage_work_packages

        pkgs = parse_work_packages([
            {"id": "risk", "question": "量产风险", "depends_on": ["def"]},
            {"id": "def", "question": "定义与分类"},
        ])
        stages, warnings = stage_work_packages(pkgs)
        self.assertEqual(warnings, [])
        self.assertEqual([p["id"] for p in stages[0]], ["def"])
        self.assertEqual([p["id"] for p in stages[1]], ["risk"])

    def test_cycle_falls_into_last_stage(self):
        from research_work_packages import parse_work_packages, stage_work_packages

        pkgs = parse_work_packages([
            {"id": "a", "question": "A", "depends_on": ["b"]},
            {"id": "b", "question": "B", "depends_on": ["a"]},
        ])
        stages, warnings = stage_work_packages(pkgs)
        self.assertEqual(len(stages), 1)
        self.assertTrue(any("成环" in w for w in warnings))

    def test_missing_question_raises(self):
        from research_work_packages import parse_work_packages

        with self.assertRaises(ValueError):
            parse_work_packages([{"id": "x"}])


class TestGates(unittest.TestCase):
    def test_no_sources_fails(self):
        from research_gates import evaluate_dossier_gates

        out = evaluate_dossier_gates({
            "sources": [], "citations": [], "total_sources": 0,
            "coverage_map": [], "fetch_required": False,
        })
        self.assertFalse(out["passed"])
        self.assertEqual(out["conclusion_cap"], "low")
        self.assertEqual(out["failures"][0]["id"], "no_sources")

    def test_no_urls_fails_even_with_total_sources(self):
        from research_gates import evaluate_dossier_gates

        out = evaluate_dossier_gates({
            "sources": [{"title": "无 URL"}],
            "citations": [],
            "total_sources": 3,
            "coverage_map": [], "fetch_required": False,
        })
        self.assertFalse(out["passed"])
        ids = [f["id"] for f in out["failures"]]
        self.assertIn("no_sources", ids)

    def test_uncovered_fails(self):
        from research_gates import evaluate_dossier_gates

        out = evaluate_dossier_gates({
            "sources": [{"url": "https://a.com"}],
            "total_sources": 1,
            "coverage_map": [{"dimension": "定义", "status": "NOT_COVERED"}],
            "fetch_required": False,
        })
        self.assertFalse(out["passed"])
        self.assertEqual(out["failures"][0]["id"], "uncovered_dimensions")

    def test_fetch_required_unverified_fails(self):
        from research_gates import evaluate_dossier_gates

        out = evaluate_dossier_gates({
            "sources": [{"url": "https://a.com"}],
            "total_sources": 1,
            "coverage_map": [{"status": "COVERED"}],
            "fetch_required": True,
        })
        self.assertFalse(out["passed"])
        ids = [f["id"] for f in out["failures"]]
        self.assertIn("fetch_required_unverified", ids)

    def test_fact_conflicts_are_warning(self):
        from research_gates import evaluate_dossier_gates

        out = evaluate_dossier_gates({
            "sources": [{"url": "https://a.com"}],
            "total_sources": 1,
            "coverage_map": [{"status": "COVERED"}],
            "fetch_required": False,
            "fact_alignment": {"fact_conflicts": [{"type": "money"}]},
        })
        self.assertTrue(out["passed"])
        self.assertEqual(out["conclusion_cap"], "medium")
        self.assertEqual(out["warnings"][0]["id"], "fact_conflicts")


class TestDossierContract(unittest.TestCase):
    def test_snippet_is_not_verifiable(self):
        from research_dossier import build_dossier

        collection = {
            "merged_results": [{
                "title": "t", "url": "https://a.com/x?utm_source=x",
                "snippet": "营收 94.9", "source": "eastmoney",
            }],
            "sub_results": [{
                "intent": "事实", "sub_query": "q", "strategy": "direct",
                "results": [{
                    "title": "t", "url": "https://a.com/x?utm_source=x",
                    "snippet": "营收 94.9", "source": "eastmoney",
                }],
            }],
            "engines_used": ["eastmoney"],
            "total_results": 1,
            "elapsed_ms": 1,
        }
        dossier = build_dossier("q", collection, [], mode="fast", depth="fast")
        self.assertEqual(dossier["kind"], "dossier")
        rec = dossier["verification_records"][0]
        self.assertEqual(rec["result"], "unverified_snippet")
        self.assertNotEqual(rec["result"], "verifiable")

    def test_canonical_url_dedup(self):
        from research_dossier import build_dossier

        a = {
            "title": "t1", "url": "https://www.A.com/x/?utm_source=1",
            "snippet": "s", "source": "e1",
        }
        b = {
            "title": "t2", "url": "https://a.com/x",
            "snippet": "s2", "source": "e2",
        }
        collection = {
            "merged_results": [a, b],
            "sub_results": [{
                "intent": "x", "sub_query": "q", "strategy": "direct",
                "results": [a, b],
            }],
            "engines_used": ["e1", "e2"],
            "total_results": 2,
            "elapsed_ms": 1,
        }
        dossier = build_dossier("q", collection, [], mode="fast", depth="fast")
        self.assertEqual(len(dossier["citations"]), 1)

    def test_synthesize_report_alias(self):
        from research import synthesize_report, build_dossier
        self.assertIs(synthesize_report, build_dossier)

    def test_decompose_query_still_exported(self):
        from research import decompose_query, expand_query
        self.assertIs(decompose_query, expand_query)
        out = expand_query("CRISPR 论文", 3)
        self.assertGreaterEqual(len(out), 1)


class TestLocalFileInputs(unittest.TestCase):
    """file_inputs 白名单校验（默认拒绝）。"""

    def _write(self, tmp_dir: str, name: str, text: str) -> str:
        p = Path(tmp_dir) / name
        p.write_text(text, encoding="utf-8")
        return str(p)

    def test_parse_with_file_inputs(self):
        from research_work_packages import parse_work_packages
        with tempfile.TemporaryDirectory() as tmp:
            f = self._write(tmp, "data.csv", "a,b\n1,2\n")
            pkgs = parse_work_packages([{
                "id": "wp1", "question": "营收是多少",
                "file_inputs": [{"path": f, "role": "原始数据"}],
            }])
            fi = pkgs[0]["file_inputs"][0]
            self.assertEqual(fi["kind"], "csv")  # 扩展名推断
            self.assertEqual(fi["role"], "原始数据")
            self.assertTrue(fi["path"].endswith("data.csv"))
            self.assertEqual(fi["size"], 8)

    def test_missing_path_raises(self):
        from research_work_packages import parse_work_packages
        with self.assertRaises(ValueError) as cm:
            parse_work_packages([{"id": "x", "question": "q",
                                  "file_inputs": [{"role": "data"}]}])
        self.assertIn("缺少 path", str(cm.exception))

    def test_nonexistent_file_raises(self):
        from research_work_packages import parse_work_packages
        with self.assertRaises(ValueError) as cm:
            parse_work_packages([{"id": "x", "question": "q",
                                  "file_inputs": [{"path": "/no/such/file.csv"}]}])
        self.assertIn("不存在", str(cm.exception))

    def test_directory_rejected(self):
        from research_work_packages import parse_work_packages
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as cm:
                parse_work_packages([{"id": "x", "question": "q",
                                      "file_inputs": [{"path": tmp}]}])
            self.assertIn("不是普通文件", str(cm.exception))

    def test_unsupported_kind_rejected(self):
        from research_work_packages import parse_work_packages
        with tempfile.TemporaryDirectory() as tmp:
            f = self._write(tmp, "data.bin", "x")
            with self.assertRaises(ValueError) as cm:
                parse_work_packages([{"id": "x", "question": "q",
                                      "file_inputs": [{"path": f}]}])
            self.assertIn("不受支持", str(cm.exception))

    def test_no_file_inputs_default_empty(self):
        from research_work_packages import parse_work_packages
        pkgs = parse_work_packages([{"id": "x", "question": "q"}])
        self.assertEqual(pkgs[0]["file_inputs"], [])


class TestLocalSourcesDossier(unittest.TestCase):
    """file_inputs 入账：哈希/来源记录，内容不入账。"""

    def _collection(self):
        return {
            "merged_results": [],
            "sub_results": [],
            "engines_used": [],
            "total_results": 0,
            "elapsed_ms": 1,
        }

    def test_local_sources_with_hashes_no_content(self):
        from research_dossier import build_dossier
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "raw.csv"
            f.write_text("营收,2025\n94.9\n", encoding="utf-8")
            expect_hash = hashlib.sha256(f.read_bytes()).hexdigest()
            dossier = build_dossier(
                "q", self._collection(), [],
                file_inputs=[{"path": str(f), "kind": "csv", "role": "数据"}],
            )
        ls = dossier["local_sources"]
        self.assertEqual(len(ls), 1)
        rec = ls[0]
        self.assertEqual(rec["ref"], "[L1]")
        self.assertEqual(rec["type"], "file")
        self.assertEqual(rec["kind"], "csv")
        self.assertEqual(rec["role"], "数据")
        self.assertEqual(rec["sha256"], expect_hash)
        self.assertNotIn("content", rec)  # 内容不入账
        self.assertIn("路径与行号", rec["note"])

    def test_empty_file_inputs_gives_empty_list(self):
        from research_dossier import build_dossier
        dossier = build_dossier("q", self._collection(), [])
        self.assertEqual(dossier["local_sources"], [])

    def test_unreadable_file_skipped_not_fatal(self):
        from research_dossier import build_dossier
        dossier = build_dossier(
            "q", self._collection(), [],
            file_inputs=[{"path": "/no/such/file.csv", "kind": "csv"}],
        )
        self.assertEqual(dossier["local_sources"], [])


class TestLocalPrimaryGate(unittest.TestCase):
    """本地一手文件计入 no_primary_sources 判定。"""

    def test_local_sources_satisfy_primary(self):
        from research_gates import evaluate_dossier_gates
        dossier = {
            "sources": [{"url": "https://a.com/1"}],
            "coverage_map": [],
            "source_grades": {"primary": [], "secondary": ["权威"]},
            "source_leads": [{"evidence_tier": "secondary"}],
            "local_sources": [{"ref": "[L1]"}],
        }
        out = evaluate_dossier_gates(dossier)
        ids = [w["id"] for w in out["warnings"]]
        self.assertNotIn("no_primary_sources", ids)

    def test_no_local_sources_still_warns(self):
        from research_gates import evaluate_dossier_gates
        dossier = {
            "sources": [{"url": "https://a.com/1"}],
            "coverage_map": [],
            "source_grades": {"primary": [], "secondary": ["权威"]},
            "source_leads": [{"evidence_tier": "secondary"}],
        }
        out = evaluate_dossier_gates(dossier)
        ids = [w["id"] for w in out["warnings"]]
        self.assertIn("no_primary_sources", ids)


class TestWorkPackageCollection(unittest.TestCase):
    def test_work_packages_skip_expand(self):
        from research import deep_research

        calls: list[str] = []

        def fake_collect(sub_queries, *a, **kw):
            calls.extend(sq["query"] for sq in sub_queries)
            return {
                "merged_results": [],
                "sub_results": [{
                    "sub_query": sq["query"], "intent": sq["intent"],
                    "strategy": sq["strategy"], "results": [],
                    "package_id": sq.get("package_id"),
                } for sq in sub_queries],
                "engines_used": [],
                "total_results": 0,
                "elapsed_ms": 1,
                "budget_exhausted": False,
                "budget_limit": None,
            }

        with patch("research.collect_sources", side_effect=fake_collect), \
             patch("research.build_plan", create=True):
            report = deep_research(
                "固态电池",
                num_sub_queries=4,
                max_results=1,
                timeout=1,
                depth="fast",
                mode="fast",
                work_packages=[
                    {"id": "def", "question": "定义包"},
                    {"id": "risk", "question": "风险包", "depends_on": ["def"]},
                ],
            )
        self.assertEqual(report["kind"], "dossier")
        self.assertEqual(calls, ["定义包", "风险包"])
        self.assertEqual(report["work_package_stages"], [["def"], ["risk"]])
        self.assertNotIn("query_expansion", report)
        self.assertEqual(report["conclusion_cap"], "low")

    def test_priority_sources_all_engines_propagated(self):
        from research_work_packages import packages_to_sub_queries

        sqs = packages_to_sub_queries([{
            "id": "def",
            "question": "定义包",
            "priority_sources": ["arxiv", "semantic_scholar"],
        }])
        self.assertEqual(sqs[0]["preferred_engines"], ["arxiv", "semantic_scholar"])
        self.assertEqual(sqs[0]["preferred_engine"], "arxiv")

    def test_only_retellings_keeps_the_auto_counter_package(self):
        """正题阶段只回转述页时，自动补的反证包仍必须跑完。

        旧实现：首阶段结果全是知乎等转述页 → decide_stop 返回 only_retellings
        → 整轮停机，claim-counter 被标 skipped。反证包存在的意义就是去拿
        「另一侧」的一手证据，被正题的转述结果停掉等于自废该机制。
        """
        from research import deep_research

        calls: list[int] = []

        def fake_collect(sub_queries, *a, **kw):
            calls.append(1)
            stage = len(calls)
            rows = (
                [{"title": "转述", "url": f"https://www.zhihu.com/q/{i}",
                  "source": "zhihu", "snippet": ""} for i in range(3)]
                if stage == 1 else
                [{"title": "论文", "url": "https://arxiv.org/abs/1",
                  "source": "arxiv", "snippet": ""},
                 {"title": "公告", "url": "https://www.sec.gov/x",
                  "source": "sec_edgar", "snippet": ""}]
            )
            return {
                "merged_results": list(rows),
                "sub_results": [{
                    "sub_query": sq["query"], "intent": sq.get("intent", ""),
                    "strategy": sq.get("strategy", ""), "results": rows,
                    "package_id": sq.get("package_id"),
                } for sq in sub_queries],
                "engines_used": [], "total_results": len(rows), "elapsed_ms": 1,
                "budget_exhausted": False, "budget_limit": None,
            }

        with patch("research.collect_sources", side_effect=fake_collect), \
             patch("research.build_plan", create=True):
            report = deep_research(
                "硫化物还是氧化物更适合量产",
                max_results=1, timeout=1, depth="fast", mode="fast",
                work_packages=[{
                    "id": "claim", "question": "硫化物还是氧化物更适合量产",
                    "query": "硫化物 氧化物 量产", "question_kind": "comparison",
                }],
            )
        ids = [p["id"] for p in report["work_packages"]]
        self.assertIn("claim-counter", ids, "比较题应自动补后置反证包")
        control = report["search_control"]
        self.assertEqual(len(calls), 2, "反证阶段必须真的执行，不能被 only_retellings 停掉")
        self.assertNotIn("claim-counter", control["skipped_package_ids"])
        counter = next(p for p in control["packages"] if p["id"] == "claim-counter")
        self.assertEqual(counter["execution"], "ran")
        self.assertTrue(counter["has_primary"], "反证包应拿到一手来源")
        self.assertEqual(control["stop_reason"], "two_primary_agree")

    def test_stage_wall_budget_skips_later_stages(self):
        """阶段墙钟用尽后不再逐阶段各拿一份 timeout，剩余阶段标 stage_budget。"""
        import research

        calls: list[str] = []

        def fake_collect(sub_queries, *a, **kw):
            calls.append(sub_queries[0]["query"])
            time.sleep(0.06)
            return {
                "merged_results": [],
                "sub_results": [{
                    "sub_query": sq["query"], "intent": "", "strategy": "",
                    "results": [], "package_id": sq.get("package_id"),
                } for sq in sub_queries],
                "engines_used": [], "total_results": 0, "elapsed_ms": 60,
            }

        pkgs = [
            {"id": "a", "question": "A", "query": "A", "depends_on": [],
             "search_budget": 12, "extra_queries": [], "priority_sources": []},
            {"id": "b", "question": "B", "query": "B", "depends_on": ["a"],
             "search_budget": 12, "extra_queries": [], "priority_sources": []},
        ]
        with patch("research.collect_sources", side_effect=fake_collect):
            collection, _stages, _warn = research._collect_work_packages(
                pkgs, 5, 15, "fast", "auto", None, None, None, None,
                deadline=time.time() + 0.02,
            )
        self.assertEqual(calls, ["A"], "阶段预算用尽后不应再起第二阶段")
        control = collection["search_control"]
        self.assertEqual(control["stop_reason"], "stage_budget")
        self.assertEqual(control["packages"][1]["execution"], "skipped")
        self.assertEqual(control["packages"][1]["skip_reason"], "stage_budget")


if __name__ == "__main__":
    unittest.main()


class TestResearchEvidenceGateWiring(unittest.TestCase):
    """研究路径的高后果门控必须真的接上（2026-09-19 修复）。

    `_attach_evidence_loop` 从**单条结果**读 `r.get("domain")` 当研究域，但全仓
    没有任何 producer 往结果行写 `domain`（rerank 写的是 authority/absorption/
    evidence_flags 那一组），而 `_search_one` 又把 super_search 返回的路由域整个
    丢掉。于是 domain 恒空 → `is_high_consequence_domain(None)`=False →
    finance/medical/legal 研究的 `fetch_required` 恒为 False，高后果 dossier
    可以拿到 conclusion_cap=high 而从未核验正文。
    """

    def _gate(self, subs):
        from research import _attach_evidence_loop
        report = {}
        _attach_evidence_loop(report, {"sub_results": subs})
        return report.get("fetch_required")

    def _sub(self, domain, intent="x"):
        s = {"sub_query": "q", "intent": intent,
             "results": [{"title": "T", "url": "https://a.example/1",
                          "snippet": "s"}]}
        if domain:
            s["domain"] = domain
        return s

    def test_high_consequence_domain_sets_fetch_required(self):
        for dom in ("stock_query", "financial_news", "medical", "legal"):
            self.assertTrue(self._gate([self._sub(dom)]),
                            f"{dom} 研究应要求核验正文")

    def test_general_domain_does_not_require_fetch(self):
        self.assertFalse(self._gate([self._sub("general_search")]))

    def test_missing_domain_degrades_conservatively(self):
        """没有域信息时不误报（历史形态）。"""
        self.assertFalse(self._gate([self._sub(None)]))

    def test_sub_query_carries_routed_domain(self):
        """_search_one 必须把路由域带下去——否则门控拿不到任何输入。"""
        import inspect
        import research
        src = inspect.getsource(research)
        self.assertIn('"domain": result.get("domain")', src,
                      "_search_one 的 out 里缺 domain，高后果门控会再次失联")


class TestResearchGateVerifyTruthiness(unittest.TestCase):
    """「跑过 --verify」≠「核验成功」（2026-09-19 修复）。

    dossier["verify"] 是 verify_results 的返回 dict，research_cli 在 --verify
    分支里无条件赋值它；全部 fetch 失败时它仍是 {verified: [], ...}，真值判据
    为真。于是「高后果取证尚未核验」这道门在「核验全失败」时反而放行——正是
    它要拦的场景。
    """

    def _gates(self, dossier):
        from research_gates import evaluate_dossier_gates
        return [f["id"] for f in evaluate_dossier_gates(dossier).get("failures", [])]

    def test_all_failed_verify_still_blocks(self):
        ids = self._gates({"fetch_required": True,
                           "evidence_loop": {"verified_count": 0},
                           "verify": {"verified": [], "revision_summary": {}}})
        self.assertIn("fetch_required_unverified", ids)

    def test_successful_verify_unblocks(self):
        ids = self._gates({"fetch_required": True,
                           "evidence_loop": {"verified_count": 0},
                           "verify": {"verified": [{"url": "u"}]}})
        self.assertNotIn("fetch_required_unverified", ids)

    def test_not_run_verify_blocks(self):
        ids = self._gates({"fetch_required": True,
                           "evidence_loop": {"verified_count": 0}})
        self.assertIn("fetch_required_unverified", ids)


class TestCrossVerificationConflicts(unittest.TestCase):
    """交叉验证的冲突检测曾是死代码（2026-09-19 修复）。

    两个坑叠加：读的字段 `authority.source_type` 从未存在（score_authority 的
    返回键是 score/reason/tier/domain/is_serp），且 credibility 只挂在 merged
    上、不挂在各子查询的原始结果上。于是 tiers 恒空 → conflicts 恒空 →
    报告里的「⚠ 混入低证据层级来源」永远不打印。
    """

    def _conflicts(self, urls):
        from research_dossier import _build_cross_verification
        sub = {"intent": "dim", "sub_query": "q",
               "results": [{"title": t, "url": u} for t, u in urls]}
        merged = [{"title": "m", "url": "https://www.gov.cn/a"}]
        return _build_cross_verification(merged, "q", [sub]).get("conflicts") or []

    def test_low_tier_mixed_in_is_detected(self):
        got = self._conflicts([("a", "https://blog.example.com/p"),
                               ("b", "https://www.gov.cn/a")])
        self.assertEqual(len(got), 1, "混入低层级来源应报冲突")

    def test_all_authoritative_is_clean(self):
        got = self._conflicts([("a", "https://www.gov.cn/a"),
                               ("b", "https://docs.python.org/3/")])
        self.assertEqual(got, [], "全权威来源不应报冲突")


_PRIMARY = [
    {
        "title": "SEC filing",
        "url": "https://www.sec.gov/Archives/example-a",
        "source": "sec.gov",
        "snippet": "sulfide route filing",
        "stance": "support",
    },
    {
        "title": "Federal Register",
        "url": "https://www.federalregister.gov/documents/example-b",
        "source": "federalregister.gov",
        "snippet": "oxide route notice",
        "stance": "support",
    },
]


def _collection(sub_queries, results):
    return {
        "merged_results": results,
        "sub_results": [{
            "sub_query": sq["query"],
            "intent": sq.get("intent") or "",
            "strategy": sq.get("strategy") or "work_package",
            "results": results,
            "package_id": sq.get("package_id"),
            "engines_used": [],
        } for sq in sub_queries],
        "engines_used": [],
        "total_results": len(results),
        "elapsed_ms": 1,
        "budget_exhausted": False,
        "budget_limit": None,
    }


class TestSearchControl(unittest.TestCase):
    """方案一：比较题后置反证、步数预算失败、三条停止条件。"""

    def _run(self, packages, results, sleep_s=0.0):
        import time
        from research import deep_research

        stats = {"calls": 0, "waves": 0, "wave_s": 0.0, "queries": []}

        def fake(sub_queries, *args, **kwargs):
            stats["waves"] += 1
            stats["calls"] += len(sub_queries)
            stats["queries"].extend(sq["query"] for sq in sub_queries)
            t0 = time.perf_counter()
            if sleep_s:
                time.sleep(sleep_s)
            stats["wave_s"] += time.perf_counter() - t0
            produced = results(sub_queries) if callable(results) else results
            return _collection(sub_queries, produced)

        with patch("research.collect_sources", side_effect=fake):
            report = deep_research(
                "方案一桩测",
                num_sub_queries=4,
                max_results=3,
                timeout=2,
                depth="fast",
                mode="fast",
                work_packages=packages,
            )
        return report, stats

    def _failures(self, report):
        return [f["id"] for f in report["quality_gate_results"]["failures"]]

    def _warnings(self, report):
        return [w["id"] for w in report["quality_gate_results"]["warnings"]]

    def test_parse_kind_role_and_budget(self):
        from research_work_packages import parse_work_packages

        pkgs = parse_work_packages([{
            "id": "claim",
            "question": "A 对比 B",
            "question_kind": "comparison",
            "role": "claim",
            "search_budget": 8,
        }])
        self.assertEqual(pkgs[0]["question_kind"], "comparison")
        self.assertEqual(pkgs[0]["role"], "claim")
        self.assertEqual(pkgs[0]["search_budget"], 8)
        self.assertEqual(pkgs[0]["extra_queries"], [])

        low = parse_work_packages([{"question": "q", "search_budget": 0}])
        high = parse_work_packages([{"question": "q", "search_budget": 99}])
        self.assertEqual(low[0]["search_budget"], 1)
        self.assertEqual(high[0]["search_budget"], 12)
        with self.assertRaises(ValueError):
            parse_work_packages([{"question": "q", "search_budget": "many"}])
        with self.assertRaises(ValueError):
            parse_work_packages([{"question": "q", "question_kind": "vs"}])

    def test_definition_keeps_the_original_query(self):
        report, stats = self._run(
            [{
                "id": "def",
                "question": "固态电池是什么",
                "question_kind": "definition",
                "query": "固态电池 分类",
            }],
            _PRIMARY,
        )
        self.assertEqual(stats["queries"], ["固态电池 分类"])
        self.assertNotIn("filetype:pdf", stats["queries"][0])
        self.assertNotIn("budget_exhausted_no_primary", self._failures(report))

    def test_comparison_dossier_contains_later_counter_and_stops(self):
        report, stats = self._run(
            [{
                "id": "claim",
                "question": "硫化物路线 对比 氧化物路线",
                "question_kind": "comparison",
                "query": "硫化物 氧化物 量产",
            }],
            _PRIMARY,
        )
        counter = next(p for p in report["work_packages"] if p["role"] == "counter")
        self.assertEqual(counter["depends_on"], ["claim"])
        self.assertTrue(counter["synthesized"])
        self.assertEqual(report["work_package_stages"], [["claim"]])
        self.assertEqual(stats["queries"], ["硫化物 氧化物 量产"])
        self.assertEqual(report["search_control"]["stop_reason"], "two_primary_agree")
        self.assertIn(counter["id"], report["search_control"]["skipped_package_ids"])
        self.assertNotIn("missing_counterevidence", self._failures(report))
        self.assertTrue(report["quality_gate_results"]["passed"])

    def test_over_budget_without_primary_fails_closed(self):
        zhihu = [{
            "title": "转述",
            "url": "https://zhuanlan.zhihu.com/p/1",
            "source": "zhihu",
            "snippet": "someone said",
        }]
        report, stats = self._run(
            [{
                "id": "def",
                "question": "固态电池是什么",
                "question_kind": "definition",
                "query": "固态电池 定义",
                "search_budget": 1,
                "extra_queries": ["固态电池 标准 术语"],
            }],
            zhihu,
        )
        self.assertEqual(stats["queries"], ["固态电池 定义"])
        self.assertFalse(report["quality_gate_results"]["passed"])
        self.assertIn("budget_exhausted_no_primary", self._failures(report))
        self.assertEqual(report["quality_gate_results"]["conclusion_cap"], "low")
        self.assertEqual(report["quality_gate_results"]["conclusion_label"], "未知")
        failure = next(
            f for f in report["quality_gate_results"]["failures"]
            if f["id"] == "budget_exhausted_no_primary"
        )
        self.assertIn("primary_pdf", failure["next_evidence_action"])
        self.assertEqual(report["search_control"]["stop_reason"], "budget_exhausted")

    def test_link_count_does_not_count_as_agreement(self):
        links = [{
            "title": f"转述{i}",
            "url": f"https://zhuanlan.zhihu.com/p/{i}",
            "source": "zhihu",
            "snippet": "retelling",
        } for i in range(8)]
        report, stats = self._run(
            [{
                "id": "claim",
                "question": "硫化物 对比 氧化物",
                "question_kind": "comparison",
                "query": "硫化物 氧化物",
            }],
            links,
        )
        # 比较题的反证阶段先跑完（2026-11-30 修：不再被首阶段转述结果整轮停掉），
        # 跑完仍只剩转述才停。
        self.assertEqual(stats["calls"], 2)
        self.assertEqual(stats["waves"], 2)
        self.assertEqual(report["work_package_stages"], [["claim"], ["claim-counter"]])
        self.assertEqual(report["search_control"]["stop_reason"], "only_retellings")
        self.assertNotEqual(report["search_control"]["stop_reason"], "two_primary_agree")
        self.assertIn("only_retellings", self._warnings(report))
        # 覆盖判据改独立一手簇数（2026-12-12）：8 条转述无一手 → NOT_COVERED，
        # 不再以条数冒充覆盖；uncovered_dimensions 失败封顶 low。
        # 此前按条数判 COVERED 误放行 passed=true。
        self.assertFalse(report["quality_gate_results"]["passed"])
        self.assertEqual(report["quality_gate_results"]["conclusion_cap"], "low")
        self.assertIn("uncovered_dimensions", self._failures(report))
        self.assertTrue(any(p["role"] == "counter" for p in report["work_packages"]))

    def test_no_stop_runs_counter_as_second_wave(self):
        unknown = [{
            "title": "notes",
            "url": "https://example.edu/notes",
            "source": "web",
            "snippet": "lab note",
        }]
        report, stats = self._run(
            [{
                "id": "claim",
                "question": "硫化物 对比 氧化物",
                "question_kind": "comparison",
                "query": "硫化物 氧化物",
            }],
            unknown,
        )
        self.assertEqual(stats["waves"], 2)
        self.assertEqual(stats["calls"], 2)
        self.assertEqual(report["search_control"]["stop_reason"], "")
        self.assertEqual(report["work_package_stages"], [["claim"], ["claim-counter"]])
        self.assertIn("反证", stats["queries"][1])

    def test_inferred_comparison_warns_and_does_not_add_counter(self):
        report, stats = self._run(
            [{"id": "q", "question": "硫化物 对比 氧化物", "query": "硫化物 氧化物"}],
            _PRIMARY,
        )
        self.assertEqual(len(report["work_packages"]), 1)
        self.assertEqual(stats["waves"], 1)
        self.assertIn("comparison_needs_counter", self._warnings(report))
        self.assertNotIn("missing_counterevidence", self._failures(report))
        self.assertTrue(report["quality_gate_results"]["passed"])

    def test_numeric_without_numverify_warns(self):
        report, _stats = self._run(
            [{
                "id": "n",
                "question": "营收同比增速是多少",
                "question_kind": "numeric",
                "query": "营收 同比",
            }],
            _PRIMARY,
        )
        self.assertIn("numeric_needs_numverify", self._warnings(report))
        self.assertTrue(report["quality_gate_results"]["passed"])
        self.assertEqual(report["quality_gate_results"]["conclusion_cap"], "medium")

    def test_gate_predicates_on_a_raw_dossier(self):
        from research_gates import evaluate_dossier_gates

        base = {
            "sources": [{"url": "https://www.sec.gov/Archives/example-a"}],
            "coverage_map": [{"dimension": "比较", "status": "COVERED"}],
            "fetch_required": False,
        }
        missing = evaluate_dossier_gates({
            **base,
            "work_packages": [{
                "id": "claim",
                "question": "A 对比 B",
                "question_kind": "comparison",
                "role": "claim",
                "depends_on": [],
            }],
        })
        self.assertFalse(missing["passed"])
        self.assertEqual(
            [f["id"] for f in missing["failures"]],
            ["missing_counterevidence"],
        )

        same_stage = evaluate_dossier_gates({
            **base,
            "work_packages": [
                {"id": "claim", "question": "A 对比 B", "question_kind": "comparison", "role": "claim", "depends_on": []},
                {"id": "counter", "question": "反证", "question_kind": "comparison", "role": "counter", "depends_on": []},
            ],
        })
        self.assertIn("missing_counterevidence", [f["id"] for f in same_stage["failures"]])

        checked = evaluate_dossier_gates({
            **base,
            "work_packages": [{
                "id": "n",
                "question": "营收同比增速是多少",
                "question_kind": "numeric",
            }],
            "numverify": {"summary": {"checked": 1}},
        })
        self.assertNotIn(
            "numeric_needs_numverify",
            [w["id"] for w in checked["warnings"]],
        )

        bare_fact = evaluate_dossier_gates({
            **base,
            "claims": [{"label": "事实", "text": "市占第一", "url": "https://zhuanlan.zhihu.com/p/9"}],
        })
        self.assertIn("fact_without_source", [f["id"] for f in bare_fact["failures"]])

        sourced = evaluate_dossier_gates({
            **base,
            "claims": [{"label": "事实", "text": "已备案", "url": "https://www.sec.gov/Archives/example-a"}],
        })
        self.assertNotIn("fact_without_source", [f["id"] for f in sourced["failures"]])

        no_claims = evaluate_dossier_gates(base)
        self.assertNotIn("fact_without_source", [f["id"] for f in no_claims["failures"]])

    def test_opposing_primary_stance_does_not_stop(self):
        from research_control import decide_stop

        results = [
            {"url": "https://www.sec.gov/a", "source": "sec.gov", "stance": "support"},
            {"url": "https://www.federalregister.gov/b", "source": "federalregister.gov", "stance": "contradict"},
        ]
        self.assertEqual(decide_stop(results, [], None), "")

    def test_primary_templates_expand(self):
        import query_templates as qt

        reg = qt.load_templates(include_user=False)
        pdf = qt.expand(reg["primary_pdf"], ["固态电池"])
        self.assertIn("filetype:pdf", pdf)
        self.assertIn("-site:zhihu.com", pdf)
        self.assertIn("固态电池", pdf)
        self.assertEqual(reg["primary_pdf"]["command"], "search")
        cn = reg["primary_regulation_cn"]["query"]
        self.assertIn("site:gov.cn", cn)
        self.assertIn("site:csrc.gov.cn", cn)
        self.assertIn("filetype:pdf", cn)
        us = reg["primary_regulation_us"]["query"]
        self.assertIn("site:sec.gov", us)
        self.assertIn("site:federalregister.gov", us)
        self.assertIn("site:govinfo.gov", us)

    def test_stop_path_uses_fewer_search_calls_than_parallel_fanout(self):
        import time
        from research_expand import expand_query
        from research_work_packages import packages_to_sub_queries, parse_work_packages

        sleep_s = 0.05
        old_stats = {"calls": 0, "waves": 0, "wave_s": 0.0}

        def old_fake(sub_queries):
            old_stats["waves"] += 1
            old_stats["calls"] += len(sub_queries)
            t0 = time.perf_counter()
            time.sleep(sleep_s)
            old_stats["wave_s"] += time.perf_counter() - t0

        old_packages = parse_work_packages([
            {"id": "a", "question": "硫化物优势"},
            {"id": "b", "question": "氧化物优势"},
            {"id": "c", "question": "量产失败"},
            {"id": "d", "question": "成本反例"},
        ])
        old_sq = packages_to_sub_queries(old_packages)
        expand_sq = expand_query("硫化物固态电池 vs 氧化物固态电池 如何选择 论文", 4)
        self.assertEqual(len(old_sq), 4)
        self.assertGreaterEqual(len(expand_sq), 3)
        old_fake(old_sq)

        report, stats = self._run(
            [{
                "id": "claim",
                "question": "硫化物路线 对比 氧化物路线",
                "question_kind": "comparison",
                "query": "硫化物 氧化物 量产",
            }],
            _PRIMARY,
            sleep_s=sleep_s,
        )
        self.assertEqual(old_stats["calls"], 4)
        self.assertEqual(old_stats["waves"], 1)
        self.assertEqual(stats["calls"], 1)
        self.assertEqual(stats["waves"], 1)
        self.assertLess(stats["calls"], old_stats["calls"])
        self.assertLessEqual(stats["wave_s"], old_stats["wave_s"] * 1.5)
        self.assertEqual(report["search_control"]["stop_reason"], "two_primary_agree")

        unknown = [{
            "title": "notes",
            "url": "https://example.edu/notes",
            "source": "web",
            "snippet": "lab note",
        }]
        _report2, nostop = self._run(
            [{
                "id": "claim",
                "question": "硫化物路线 对比 氧化物路线",
                "question_kind": "comparison",
                "query": "硫化物 氧化物 量产",
            }],
            unknown,
            sleep_s=sleep_s,
        )
        self.assertEqual(nostop["calls"], 2)
        self.assertEqual(nostop["waves"], 2)
        self.assertLess(nostop["calls"], old_stats["calls"])
        self.assertGreater(nostop["wave_s"], stats["wave_s"])

    def test_single_budget_exhausted_does_not_skip_counter_and_file_inputs_counts_primary(self):
        from research_control import package_outcome

        # 本地 file_inputs 与 research_gates 同口径，应算作 has_primary
        out = package_outcome(
            {"id": "local", "search_budget": 1, "file_inputs": ["/data/report.pdf"]},
            executed=[{"query": "q"}],
            truncated=False,
            hits=[],
            source_grades=None,
        )
        self.assertTrue(out["has_primary"])
        self.assertFalse(out["exhausted"])

        # 正题设 search_budget=1 且只拿到转述页，budget_exhausted 不得跳过后续 counter 阶段
        retelling = [{"title": "知乎转述", "url": "https://zhihu.com/question/1", "snippet": "转述"}]
        report, stats = self._run(
            [{
                "id": "claim",
                "question": "A 对比 B",
                "question_kind": "comparison",
                "search_budget": 1,
                "query": "A vs B",
            }],
            retelling,
        )
        self.assertIn(["claim-counter"], report["work_package_stages"])
        self.assertEqual(stats["calls"], 2)


class TestResearchBackfill(unittest.TestCase):
    def test_total_results_is_pre_truncation_count(self):
        from research import _backfill_collection_counts
        collection = {
            "merged_results": [{"u": 1}],
            "engines_used": ["a"],
            "elapsed_ms": 10,
        }
        hop = {"engines_used": ["b", "a"], "elapsed_ms": 5}
        _backfill_collection_counts(collection, hop, 7)
        self.assertEqual(collection["total_results"], 7)
        self.assertEqual(collection["merged_results"], [{"u": 1}])
        self.assertEqual(collection["engines_used"], ["a", "b"])
        self.assertEqual(collection["elapsed_ms"], 15)


class TestWorkPackageCompiler(unittest.TestCase):
    def test_compile_effects_and_preflight_zero_io(self):
        from research_work_packages import compile_work_packages, parse_work_packages

        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as tf:
            tf.write("a,b\n1,2\n")
            csv_path = tf.name
        try:
            pkgs = parse_work_packages([
                {
                    "id": "paid-rec",
                    "question": "计算同比增速",
                    "priority_sources": ["tavily"],
                    "file_inputs": [{"path": csv_path}],
                    "recompute": {"script": "print(1)"},
                    "depends_on": ["ghost"],
                },
                {
                    "id": "login-url",
                    "question": "小红书站内 固态电池口碑",
                },
                {
                    "id": "known-url",
                    "question": "https://example.com/report?utm_source=x&id=7",
                },
            ])
            compiled = compile_work_packages(
                pkgs,
                allow_recompute=False,
                engine_cost_lookup=lambda e: "paid" if e == "tavily" else "free",
            )
            self.assertEqual(compiled["effects"]["net_paid"], ["paid-rec"])
            self.assertEqual(compiled["effects"]["net_free"], ["known-url", "login-url"])
            self.assertEqual(compiled["effects"]["local_read"], ["paid-rec"])
            self.assertEqual(compiled["effects"]["recompute"], ["paid-rec"])
            self.assertEqual(compiled["effects"]["auth_required"], ["login-url"])

            codes = {i["code"] for i in compiled["preflight_issues"]}
            self.assertIn("recompute_unauthorized", codes)
            self.assertIn("missing_dependency", codes)
            self.assertIn("auth_required", codes)
            self.assertIn("known_url_in_search", codes)
            self.assertEqual(compiled["stats"]["known_url_count"], 1)
            self.assertTrue(
                any(r["kind"] == "known_url_canonicalized" for r in compiled["rewrites"])
            )

            # 显式授权 allow_recompute 后不应再报 recompute_unauthorized
            authorized = compile_work_packages(
                pkgs,
                allow_recompute=True,
                engine_cost_lookup=lambda e: "paid" if e == "tavily" else "free",
            )
            auth_codes = {i["code"] for i in authorized["preflight_issues"]}
            self.assertNotIn("recompute_unauthorized", auth_codes)
        finally:
            os.unlink(csv_path)

    def test_compile_strict_cycles_raises_and_default_warns(self):
        from research_work_packages import compile_work_packages, parse_work_packages

        pkgs = parse_work_packages([
            {"id": "a", "question": "A", "depends_on": ["b"]},
            {"id": "b", "question": "B", "depends_on": ["a"]},
        ])
        compiled = compile_work_packages(pkgs, strict_cycles=False)
        self.assertTrue(any(i["code"] == "cycle_detected" for i in compiled["preflight_issues"]))
        with self.assertRaises(ValueError):
            compile_work_packages(pkgs, strict_cycles=True)

    def test_compile_cse_normalizes_text_and_urls_but_respects_engine_order(self):
        from research_work_packages import compile_work_packages, parse_work_packages

        pkgs = parse_work_packages([
            {"id": "p1", "question": "  Solid State  Battery "},
            {"id": "p2", "question": "solid state battery"},
            {"id": "u1", "question": "https://arxiv.org/abs/2401.00001?utm_source=twitter"},
            {"id": "u2", "question": "https://arxiv.org/abs/2401.00001"},
            {"id": "e1", "question": "solid state battery", "priority_sources": ["arxiv", "github"]},
            {"id": "e2", "question": "solid state battery", "priority_sources": ["github", "arxiv"]},
        ])
        compiled = compile_work_packages(pkgs, engine_cost_lookup=lambda _: "free")
        # 6 条逻辑查询：p1/p2 合并省 1，u1/u2 合并省 1，e1/e2 引擎顺序不同不合并 → 物理 4 条
        self.assertEqual(compiled["stats"]["logical_queries"], 6)
        self.assertEqual(compiled["stats"]["physical_queries"], 4)
        self.assertEqual(compiled["stats"]["dedup_saved"], 2)

    def test_runtime_cse_intra_and_cross_stage_fanout_handles_out_of_order_results(self):
        from research import deep_research

        calls: list[list[str]] = []

        def fake_collect(sub_queries, *a, **kw):
            calls.append([sq["query"] for sq in sub_queries])
            # 故意逆序返回 sub_results，模拟并发乱序完成
            sub_results = []
            for sq in reversed(sub_queries):
                q = sq["query"]
                rows = [{
                    "title": f"hit-{q}",
                    "url": f"https://www.sec.gov/{hashlib.md5(q.encode()).hexdigest()[:8]}",
                    "source": "sec_edgar",
                    "snippet": q,
                }]
                sub_results.append({
                    "sub_query": q,
                    "intent": sq.get("intent", ""),
                    "strategy": sq.get("strategy", ""),
                    "package_id": sq.get("package_id"),
                    "results": rows,
                    "engines_used": ["sec_edgar"],
                    "elapsed_ms": 1,
                })
            merged = [r for sr in sub_results for r in sr["results"]]
            return {
                "merged_results": merged,
                "sub_results": sub_results,
                "engines_used": ["sec_edgar"],
                "total_results": len(merged),
                "elapsed_ms": 1,
                "budget_exhausted": False,
                "budget_limit": None,
            }

        with patch("research.collect_sources", side_effect=fake_collect), \
             patch("research.build_plan", create=True):
            report = deep_research(
                "固态电池量产",
                max_results=2, timeout=5, depth="fast", mode="fast",
                work_packages=[
                    {"id": "s1-a", "question": "Solid State  2026"},
                    {"id": "s1-b", "question": "solid state 2026"},
                    {"id": "s1-c", "question": "电解质 成本"},
                    {"id": "s2-reuse", "question": "SOLID STATE 2026", "depends_on": ["s1-a"]},
                ],
            )
        # 阶段 1 只发 2 条物理查询（s1-a 与 s1-b 折叠），阶段 2 全部跨阶段复用零网络调用
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0]), 2)
        plan = report["work_package_plan"]
        self.assertEqual(plan["stats"]["logical_queries"], 4)
        self.assertEqual(plan["stats"]["physical_queries"], 2)
        self.assertEqual(plan["stats"]["runtime_dedup_saved"], 2)
        # 直接验证乱序返回时，各包通过 CSE 扇出拿到的结果标题无串味
        from research import _collect_work_packages
        from research_work_packages import parse_work_packages
        with patch("research.collect_sources", side_effect=fake_collect):
            coll, _, _ = _collect_work_packages(
                parse_work_packages([
                    {"id": "s1-a", "question": "Solid State  2026"},
                    {"id": "s1-b", "question": "solid state 2026"},
                    {"id": "s1-c", "question": "电解质 成本"},
                    {"id": "s2-reuse", "question": "SOLID STATE 2026", "depends_on": ["s1-a"]},
                ]),
                max_results=2, timeout=5, depth="fast", mode="fast",
                engines_priority=None, profile=None, budget=None, route_strategy=None,
            )
        by_pkg = {sr["package_id"]: sr["results"][0]["title"] for sr in coll["sub_results"]}
        self.assertEqual(by_pkg["s1-a"], "hit-Solid State  2026")
        self.assertEqual(by_pkg["s1-b"], "hit-Solid State  2026")
        self.assertEqual(by_pkg["s2-reuse"], "hit-Solid State  2026")
        self.assertEqual(by_pkg["s1-c"], "hit-电解质 成本")
        # 通过 search_control 核对所有包都执行且拿到一手来源
        outcomes = {p["id"]: p for p in report["search_control"]["packages"]}
        for pid in ("s1-a", "s1-b", "s1-c", "s2-reuse"):
            self.assertEqual(outcomes[pid]["execution"], "ran")
            self.assertTrue(outcomes[pid]["has_primary"], f"{pid} 应通过扇出拿到一手来源")

    def test_runtime_cse_does_not_cache_failed_or_empty_results(self):
        from research import deep_research

        attempt = {"n": 0}

        def fake_collect(sub_queries, *a, **kw):
            attempt["n"] += 1
            if attempt["n"] == 1:
                return {
                    "merged_results": [],
                    "sub_results": [{
                        "sub_query": sq["query"],
                        "intent": sq.get("intent", ""),
                        "strategy": sq.get("strategy", ""),
                        "package_id": sq.get("package_id"),
                        "results": [],
                        "error": "timeout",
                        "engines_used": [],
                        "elapsed_ms": 1,
                    } for sq in sub_queries],
                    "engines_used": [],
                    "total_results": 0,
                    "elapsed_ms": 1,
                    "budget_exhausted": False,
                    "budget_limit": None,
                }
            rows = [{"title": "ok", "url": "https://arxiv.org/abs/1", "source": "arxiv", "snippet": "ok"}]
            return {
                "merged_results": rows,
                "sub_results": [{
                    "sub_query": sq["query"],
                    "intent": sq.get("intent", ""),
                    "strategy": sq.get("strategy", ""),
                    "package_id": sq.get("package_id"),
                    "results": rows,
                    "engines_used": ["arxiv"],
                    "elapsed_ms": 1,
                } for sq in sub_queries],
                "engines_used": ["arxiv"],
                "total_results": 1,
                "elapsed_ms": 1,
                "budget_exhausted": False,
                "budget_limit": None,
            }

        with patch("research.collect_sources", side_effect=fake_collect), \
             patch("research.build_plan", create=True):
            report = deep_research(
                "retry test",
                max_results=2, timeout=5, depth="fast", mode="fast",
                work_packages=[
                    {"id": "p1", "question": "same query"},
                    {"id": "p2", "question": "same query", "depends_on": ["p1"]},
                ],
            )
        self.assertEqual(attempt["n"], 2, "阶段 1 失败结果不得被缓存，阶段 2 必须重新执行")
        outcomes = {p["id"]: p for p in report["search_control"]["packages"]}
        self.assertTrue(outcomes["p2"]["has_primary"])
