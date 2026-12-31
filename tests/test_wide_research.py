#!/usr/bin/env python3
"""wide_research 的行为保证：轨道归一/分阶段、账本去重、门禁判定、报告落盘。

插件语义对齐的回归锚：这里的判定必须与 packages/dsh-plugin 的
stageTracks / normalizeSource / buildLedger / evaluateGates 同判——
两条形态共用一套证据语义，测试就是那把尺子。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

sys.path.insert(0, str(SCRIPTS))

from wide_research import (  # noqa: E402
    build_ledger,
    evaluate_gates,
    normalize_source,
    normalize_track_result,
    normalize_tracks,
    persist_report,
    plan_followup,
    render_report,
    stage_tracks,
)


def _track(tid: str, depends_on: list[str] | None = None) -> dict:
    return {"id": tid, "title": f"t-{tid}", "question": f"q-{tid}?",
            "rationale": "r", "depends_on": depends_on or []}


class TestNormalizeTracks(unittest.TestCase):
    def test_dedupe_and_cap(self):
        raw = [_track("a"), _track("a"), _track("b")] + [_track(f"x{i}") for i in range(12)]
        out = normalize_tracks(raw, 9)
        self.assertEqual(len(out), 9)
        self.assertEqual(out[0]["id"], "a")
        self.assertNotIn("a", [t["id"] for t in out[1:]])

    def test_invalid_rows_dropped_and_id_slugged(self):
        out = normalize_tracks([{"title": "no question"}, {"title": "t", "question": "q", "id": "A B/ c"}])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "a-b-c")

    def test_string_json_input(self):
        out = normalize_tracks('[{"id":"a","title":"t","question":"q"}]')
        self.assertEqual(out[0]["id"], "a")


class TestStageTracks(unittest.TestCase):
    def test_dependents_run_later(self):
        tracks = [_track("b", ["a"]), _track("a"), _track("c")]
        stages, warnings = stage_tracks(tracks)
        ids = [[t["id"] for t in stage] for stage in stages]
        self.assertEqual(ids[0], ["a", "c"])  # 无依赖并行（id 序）
        self.assertEqual(ids[1], ["b"])
        self.assertEqual(warnings, [])

    def test_missing_dependency_warns_not_crash(self):
        tracks = [_track("a", ["ghost"])]
        stages, warnings = stage_tracks(tracks)
        self.assertTrue(any("ghost" in w for w in warnings))

    def test_cycle_merged_into_last_stage_with_warning(self):
        tracks = [_track("a", ["b"]), _track("b", ["a"])]
        stages, warnings = stage_tracks(tracks)
        self.assertTrue(warnings)
        self.assertEqual(sum(len(s) for s in stages), 2)


class TestSourcesAndLedger(unittest.TestCase):
    def test_http_only_and_confidence_clamp(self):
        ok = normalize_source({"title": "t", "url": "https://x.com/a", "claim": "c", "confidence": "HIGH"})
        self.assertIsNotNone(ok)
        self.assertEqual(ok["confidence"], "high")
        self.assertIsNone(normalize_source({"title": "t", "url": "file:///etc/passwd", "claim": "c"}))
        self.assertIsNone(normalize_source({"title": "t", "url": "javascript:alert(1)", "claim": "c"}))
        self.assertIsNone(normalize_source({"title": "t", "url": "https://x.com/b"}))  # 缺 claim

    def test_ledger_dedupes_url_variants(self):
        results = [
            normalize_track_result({"sources": [
                {"title": "A", "url": "https://x.com/p", "claim": "c1", "confidence": "high"},
            ]}, "t1"),
            normalize_track_result({"sources": [
                {"title": "A2", "url": "https://x.com/p#frag", "claim": "c2"},
                {"title": "B", "url": "https://x.com/p/", "claim": "c3"},
                {"title": "C", "url": "https://y.com/", "claim": "c4"},
            ]}, "t2"),
        ]
        sources, ledger = build_ledger(results)
        self.assertEqual([s["key"] for s in sources], ["S1", "S2"])
        self.assertEqual(ledger[0]["source_keys"], ["S1"])
        self.assertEqual(ledger[1]["source_keys"], ["S2"])

    def test_ledger_preserves_case_distinct_paths_and_queries(self):
        results = [
            normalize_track_result({"sources": [
                {"title": "A", "url": "https://EX.com/About?doc=Ab12", "claim": "c1"},
            ]}, "t1"),
            normalize_track_result({"sources": [
                {"title": "B", "url": "https://ex.com/about?doc=ab12", "claim": "c2"},
                {"title": "A2", "url": "https://ex.com/About?doc=Ab12#frag", "claim": "c3"},
            ]}, "t2"),
        ]
        sources, ledger = build_ledger(results)
        self.assertEqual([s["url"] for s in sources], [
            "https://EX.com/About?doc=Ab12",
            "https://ex.com/about?doc=ab12",
        ])
        self.assertEqual(ledger[0]["source_keys"], ["S1"])
        self.assertEqual(ledger[1]["source_keys"], ["S2"])

    def test_failed_track_keeps_error(self):
        result = normalize_track_result({"error": "worker died"}, "t9")
        self.assertEqual(result["error"], "worker died")
        self.assertEqual(result["sources"], [])


class TestGates(unittest.TestCase):
    def _src(self, confidence: str = "high") -> dict:
        return {"key": "S1", "title": "t", "url": "https://x.com", "source_type": "web",
                "claim": "c", "confidence": confidence, "limitations": ""}

    def test_clean_run_is_high(self):
        ledger = [{"track_id": "t1", "error": None, "summary": "", "findings": [],
                   "source_keys": ["S1"], "disagreements": [], "gaps": []}]
        gates = evaluate_gates([self._src()], ledger, [], [])
        self.assertTrue(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "high")

    def test_no_sources_is_low(self):
        gates = evaluate_gates([], [{"track_id": "t1", "error": None, "summary": "",
                                     "findings": [], "source_keys": [], "disagreements": [], "gaps": []}], [], [])
        self.assertFalse(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "low")
        self.assertIn("no_sources", [f["id"] for f in gates["failures"]])

    def test_partial_failure_warns_but_passes(self):
        ledger = [
            {"track_id": "t1", "error": None, "summary": "", "findings": [],
             "source_keys": ["S1"], "disagreements": [], "gaps": []},
            {"track_id": "t2", "error": "boom", "summary": "", "findings": [],
             "source_keys": [], "disagreements": [], "gaps": []},
        ]
        gates = evaluate_gates([self._src()], ledger, [], [])
        self.assertTrue(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "medium")
        self.assertIn("partial_track_failure", [w["id"] for w in gates["warnings"]])

    def test_all_failed_is_low(self):
        ledger = [{"track_id": "t1", "error": "boom", "summary": "", "findings": [],
                   "source_keys": [], "disagreements": [], "gaps": []}]
        gates = evaluate_gates([], ledger, [], [])
        self.assertFalse(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "low")

    def test_low_confidence_only_warns(self):
        ledger = [{"track_id": "t1", "error": None, "summary": "", "findings": [],
                   "source_keys": ["S1"], "disagreements": [], "gaps": []}]
        gates = evaluate_gates([self._src("low")], ledger, [], [])
        self.assertTrue(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "medium")
        self.assertIn("no_high_confidence_sources", [w["id"] for w in gates["warnings"]])

    def test_high_uncertainty_threshold(self):
        ledger = [{"track_id": "t1", "error": None, "summary": "", "findings": [],
                   "source_keys": ["S1"], "disagreements": [], "gaps": []}]
        caveats = [f"c{i}" for i in range(3)]  # max(3, ceil(1/2)) = 3，踩线即警告
        gates = evaluate_gates([self._src()], ledger, caveats, [])
        self.assertEqual(gates["conclusion_cap"], "medium")
        self.assertIn("high_uncertainty", [w["id"] for w in gates["warnings"]])


class TestReport(unittest.TestCase):
    def test_render_and_persist(self):
        sources = [{"key": "S1", "title": "T", "url": "https://x.com", "source_type": "web",
                    "claim": "c", "confidence": "high", "limitations": ""}]
        text = render_report("Q", "sum", "body", sources, ["w1"])
        self.assertIn("# Wide Research Report", text)
        self.assertIn("[S1] T — https://x.com", text)
        self.assertIn("- w1", text)
        with tempfile.TemporaryDirectory() as tmp:
            path = persist_report(Path(tmp), "问题：测试/特殊 字符", text)
            self.assertTrue(Path(path).exists())
            self.assertIn("问题_测试_特殊_字符", Path(path).name)


class TestCli(unittest.TestCase):
    def test_stage_cli(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "wide_research.py"), "stage",
             "--tracks", json.dumps([_track("a"), _track("b", ["a"])])],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["stages"], [["a"], ["b"]])

    def test_merge_cli_with_missing_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "s",
                "sources": [{"title": "A", "url": "https://x.com", "claim": "c", "confidence": "high"}],
                "findings": ["f1"], "disagreements": [], "gaps": [],
            }), encoding="utf-8")
            tracks = json.dumps([{"id": "t1", "title": "T1", "question": "q1"},
                                 {"id": "t2", "title": "T2", "question": "q2"}])
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks, "--question", "Q", "--write-report"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["stats"]["plannedTracks"], 2)
            self.assertEqual(out["stats"]["failedTracks"], 1)  # t2 无产出 → 失败行
            self.assertEqual(out["stats"]["sourceCount"], 1)
            self.assertEqual(out["quality_gate_results"]["conclusion_cap"], "medium")
            self.assertTrue(out["report_path"] and Path(out["report_path"]).exists())

    def test_merge_cli_with_synthesis(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "s",
                "sources": [{"title": "A", "url": "https://x.com", "claim": "c", "confidence": "high"}],
            }), encoding="utf-8")
            synth = Path(tmp) / "synthesis.json"
            synth.write_text(json.dumps({
                "answer": "正文 [S1]", "executive_summary": "摘要",
                "caveats": ["c1", "c2", "c3"], "unanswered_questions": [],
            }), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--synthesis", str(synth)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertIn("high_uncertainty", [w["id"] for w in out["quality_gate_results"]["warnings"]])
            self.assertEqual(out["caveats"], ["c1", "c2", "c3"])

    def test_merge_cli_stall_warning_on_zero_progress_followup(self):
        """补漏轮零新增 → coverage_stalled 警告 + cap 降档（2026-11-28 接线回归）。"""
        def _write_track(tracks_dir: Path, tid: str, url: str, finding: str) -> None:
            (tracks_dir / f"{tid}.json").write_text(json.dumps({
                "track_id": tid, "summary": "s",
                "sources": [{"title": "A", "url": url, "claim": "c", "confidence": "high"}],
                "findings": [finding], "disagreements": [], "gaps": [],
            }), encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            _write_track(tracks_dir, "t1", "https://x.com/a", "finding-1")
            tracks = json.dumps([{"id": "t1", "title": "T1", "question": "q1"}])
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks, "--question", "Q"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            first = json.loads(proc.stdout)
            self.assertNotIn("coverage_stalled",
                             [w["id"] for w in first["quality_gate_results"]["warnings"]])
            self.assertEqual(first["stall_state"]["stalled_rounds"], 0)
            self.assertTrue((Path(tmp) / "stall_state.json").exists())

            # 补漏轮：新轨但来源 URL 与 findings 全部重复 → 零新增 → 停滞
            _write_track(tracks_dir, "t2", "https://x.com/a/", "finding-1")
            tracks2 = json.dumps([{"id": "t1", "title": "T1", "question": "q1"},
                                  {"id": "t2", "title": "T2", "question": "q2"}])
            proc2 = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks2, "--question", "Q"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            second = json.loads(proc2.stdout)
            self.assertIn("coverage_stalled",
                          [w["id"] for w in second["quality_gate_results"]["warnings"]])
            self.assertEqual(second["stall_state"]["stalled_rounds"], 1)
            self.assertTrue(second["stall_state"]["stop_recommended"])
            self.assertEqual(second["quality_gate_results"]["conclusion_cap"], "medium")

    def test_merge_cli_no_stall_when_followup_adds_new_evidence(self):
        """补漏轮有新来源/新 findings → 不触发停滞。"""
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "s",
                "sources": [{"title": "A", "url": "https://x.com/a", "claim": "c", "confidence": "high"}],
                "findings": ["finding-1"], "disagreements": [], "gaps": [],
            }), encoding="utf-8")
            tracks = json.dumps([{"id": "t1", "title": "T1", "question": "q1"}])
            subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks, "--question", "Q"],
                capture_output=True, text=True, timeout=60)
            (tracks_dir / "t2.json").write_text(json.dumps({
                "track_id": "t2", "summary": "s2",
                "sources": [{"title": "B", "url": "https://y.com/b", "claim": "c2", "confidence": "high"}],
                "findings": ["finding-2"], "disagreements": [], "gaps": [],
            }), encoding="utf-8")
            tracks2 = json.dumps([{"id": "t1", "title": "T1", "question": "q1"},
                                  {"id": "t2", "title": "T2", "question": "q2"}])
            proc2 = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks2, "--question", "Q"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            out = json.loads(proc2.stdout)
            self.assertNotIn("coverage_stalled",
                             [w["id"] for w in out["quality_gate_results"]["warnings"]])
            self.assertEqual(out["stall_state"]["stalled_rounds"], 0)

    def test_render_report_includes_cap_and_unresolved(self):
        sources = [{"key": "S1", "title": "T", "url": "https://x.com", "source_type": "web",
                    "claim": "c", "confidence": "high", "limitations": ""}]
        text = render_report(
            "Q", "sum", "body", sources, [],
            conclusion_cap="medium",
            caveats=["源 A 与源 B 数值冲突"],
            unanswered=["2026 Q4 数据尚未披露"],
        )
        self.assertIn("Conclusion cap: `medium`", text)
        self.assertIn("## Unresolved", text)
        self.assertIn("### Caveats & conflicts", text)
        self.assertIn("源 A 与源 B 数值冲突", text)
        self.assertIn("### Unanswered questions", text)
        self.assertIn("2026 Q4 数据尚未披露", text)

    def test_merge_cli_pointer_only_compacts_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "s",
                "sources": [{"title": "A", "url": "https://x.com", "claim": "c" * 400, "confidence": "high"}],
                "findings": ["f" * 400],
            }), encoding="utf-8")
            synth = Path(tmp) / "synthesis.json"
            synth.write_text(json.dumps({
                "answer": "长正文 " + ("x" * 2000) + " [S1]",
                "executive_summary": "两句总纲。",
                "caveats": ["限制 1"],
                "unanswered_questions": ["缺口 1"],
            }), encoding="utf-8")
            proc_inline = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--synthesis", str(synth), "--write-report"],
                capture_output=True, text=True, timeout=60)
            proc_ptr = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--synthesis", str(synth), "--pointer-only"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc_ptr.returncode, 0, proc_ptr.stderr)
            out_ptr = json.loads(proc_ptr.stdout)
            self.assertEqual(out_ptr["delivery_mode"], "pointer")
            self.assertEqual(out_ptr["unresolved_count"], 2)
            self.assertNotIn("report", out_ptr)
            self.assertNotIn("sources", out_ptr)
            self.assertTrue(Path(out_ptr["report_path"]).exists())
            self.assertIn("## Unresolved", Path(out_ptr["report_path"]).read_text(encoding="utf-8"))
            self.assertLess(len(proc_ptr.stdout), len(proc_inline.stdout) * 0.4)

    def test_straggler_cutoff_gate_and_followup_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "ok",
                "sources": [{"title": "A", "url": "https://x.com", "claim": "c", "confidence": "high"}],
                "gaps": ["缺少 2026 年官方基准数据"],
            }), encoding="utf-8")
            (tracks_dir / "t2.json").write_text(json.dumps({
                "track_id": "t2", "status": "cancelled_straggler",
                "error": "cancelled_straggler: exceeded quorum grace window",
            }), encoding="utf-8")
            tracks = json.dumps([
                {"id": "t1", "title": "官方数据", "question": "q1"},
                {"id": "t2", "title": "海外对比", "question": "q2"},
            ])
            proc_merge = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc_merge.returncode, 0, proc_merge.stderr)
            out_m = json.loads(proc_merge.stdout)
            warn_ids = [w["id"] for w in out_m["quality_gate_results"]["warnings"]]
            self.assertIn("straggler_cutoff", warn_ids)
            self.assertEqual(out_m["quality_gate_results"]["conclusion_cap"], "medium")

            proc_fu = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "followup",
                 "--run-dir", tmp, "--tracks", tracks, "--max-tracks", "2"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc_fu.returncode, 0, proc_fu.stderr)
            out_fu = json.loads(proc_fu.stdout)
            self.assertTrue(out_fu["triggered"])
            self.assertEqual([t["id"] for t in out_fu["follow_up_tracks"]], ["t2-followup", "t1-gap"])

            # 无失败且无 gaps 时不触发补漏
            self.assertEqual(plan_followup([{"track_id": "t1", "error": None, "gaps": []}]), [])

    def test_merge_synthesis_finalize_does_not_false_trigger_stall(self):
        """两步定稿流程（先 merge 建账本，再带 --synthesis 重跑 merge）不得误判 coverage_stalled 降档。"""
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1",
                "summary": "一手核验完成",
                "findings": ["关键指标同比 +18%"],
                # 两个独立出处：单源账本按来源独立性门禁只能到 medium，
                # 本测试要的基线是 high，才能证明定稿流程没有把 cap 降下去。
                "sources": [{
                    "title": "官方年报",
                    "url": "https://example.org/report-2026",
                    "source_type": "official",
                    "claim": "指标同比 +18%",
                    "confidence": "high",
                }, {
                    "title": "独立媒体复核",
                    "url": "https://example.net/independent-review",
                    "source_type": "news",
                    "claim": "南方多地迎来强降雨，气象部门发布暴雨橙色预警并提醒居民注意出行安全。",
                    "confidence": "high",
                }],
            }), encoding="utf-8")
            tracks = json.dumps([{"id": "t1", "title": "官方数据", "question": "q1"}])

            p1 = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)
            out1 = json.loads(p1.stdout)
            self.assertEqual(out1["quality_gate_results"]["conclusion_cap"], "high")

            synth_file = Path(tmp) / "synthesis.json"
            synth_file.write_text(json.dumps({
                "executive_summary": "综合摘要",
                "answer": "基于 [S1] 的最终综合结论。",
                "caveats": [],
                "unanswered_questions": [],
            }), encoding="utf-8")
            p2 = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks, "--synthesis", str(synth_file)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(p2.returncode, 0, p2.stderr)
            out2 = json.loads(p2.stdout)
            warn_ids = [w["id"] for w in out2["quality_gate_results"]["warnings"]]
            self.assertNotIn("coverage_stalled", warn_ids)
            self.assertEqual(out2["quality_gate_results"]["conclusion_cap"], "high")
            self.assertTrue(out2["stall_state"].get("finalized_readonly"))

    def test_merge_rerender_same_evidence_does_not_false_stall(self):
        """同证据重渲染不计轮：重复 merge 不误报停滞、cap 不降（2026-11-29 回归）。

        探针实锤的误报类：重渲染被当零进展轮 → coverage_stalled + cap medium，
        且停滞触发过后 synthesis 定稿继承降档。计轮判据 = 新轨文件或新证据。
        """
        def _run_merge(tmp: str, tracks: str, extra=()):
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks, "--question", "Q", *extra],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "s",
                "sources": [
                    {"title": "A", "url": "https://x.com/a", "claim": "c", "confidence": "high"},
                    {"title": "B", "url": "https://x.org/b", "claim": "独立出处的另一篇报道",
                     "confidence": "high"},
                ],
                "findings": ["f1"], "disagreements": [], "gaps": [],
            }), encoding="utf-8")
            tracks = json.dumps([{"id": "t1", "title": "T1", "question": "q1"}])
            first = _run_merge(tmp, tracks)
            self.assertEqual(first["quality_gate_results"]["conclusion_cap"], "high")

            # 同轨同证据重跑（不带 synthesis）：不计轮，不误报，cap 保持
            second = _run_merge(tmp, tracks)
            self.assertNotIn("coverage_stalled",
                             [w["id"] for w in second["quality_gate_results"]["warnings"]])
            self.assertEqual(second["quality_gate_results"]["conclusion_cap"], "high")
            self.assertTrue(second["stall_state"].get("finalized_readonly"))
            self.assertEqual(second["stall_state"]["stalled_rounds"], 0)

            # 状态文件带 seen_tracks 旁路键（计轮判据依赖）
            saved = json.loads((Path(tmp) / "stall_state.json").read_text(encoding="utf-8"))
            self.assertEqual(saved.get("seen_tracks"), ["t1"])

    def test_merge_legit_stall_persists_through_synthesis_rerender(self):
        """合法停滞（补漏轮零新增）在后续重渲染中如实保留，不被重渲染抹掉。"""
        def _write_track(td: Path, tid: str, url: str, finding: str):
            (td / f"{tid}.json").write_text(json.dumps({
                "track_id": tid, "summary": "s",
                "sources": [
                    {"title": "A", "url": url, "claim": "c", "confidence": "high"},
                    {"title": "B", "url": "https://x.org/primary", "claim": "独立出处的另一篇报道",
                     "confidence": "high"},
                ],
                "findings": [finding], "disagreements": [], "gaps": [],
            }), encoding="utf-8")

        def _run_merge(tmp: str, tracks: str, extra=()):
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--tracks", tracks, "--question", "Q", *extra],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            _write_track(tracks_dir, "t1", "https://x.com/a", "finding-1")
            tracks1 = json.dumps([{"id": "t1", "title": "T1", "question": "q1"}])
            _run_merge(tmp, tracks1)
            # 补漏轨 t2：新轨 + 旧证据 → 合法停滞
            _write_track(tracks_dir, "t2", "https://x.com/a/", "finding-1")
            tracks2 = json.dumps([{"id": "t1", "title": "T1", "question": "q1"},
                                  {"id": "t2", "title": "T2", "question": "q2"}])
            stalled = _run_merge(tmp, tracks2)
            self.assertIn("coverage_stalled",
                          [w["id"] for w in stalled["quality_gate_results"]["warnings"]])
            # 重渲染：停滞如实保留（报告仍须披露覆盖停滞），finalized 标记在场
            rerender = _run_merge(tmp, tracks2)
            self.assertTrue(rerender["stall_state"].get("finalized_readonly"))
            self.assertIn("coverage_stalled",
                          [w["id"] for w in rerender["quality_gate_results"]["warnings"]])

    def test_stage_industry_preset_generates_mece_tracks_and_requires_question(self):
        bad = subprocess.run(
            [sys.executable, str(SCRIPTS / "wide_research.py"), "stage", "--preset", "industry"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(bad.returncode, 2)

        ok = subprocess.run(
            [sys.executable, str(SCRIPTS / "wide_research.py"), "stage", "--preset", "industry", "--question", "中国低空经济"],
            capture_output=True, text=True, timeout=30, check=True,
        )
        data = json.loads(ok.stdout)
        self.assertEqual(data["preset"], "industry")
        self.assertEqual(data["protocol_ref"], "references/domain-industry.md")
        track_ids = [t["id"] for t in data["tracks"]]
        self.assertEqual(
            track_ids,
            ["track-market-sizing", "track-value-chain", "track-competition-model", "track-drivers-trends"],
        )
        self.assertEqual(len(data["stages"]), 2)
        self.assertEqual(set(data["stages"][0]), {"track-market-sizing", "track-value-chain", "track-competition-model"})
        self.assertEqual(data["stages"][1], ["track-drivers-trends"])

    def test_merge_industry_preset_gates_falsification_and_quant_basis(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "tracks"
            tdir.mkdir()
            (tdir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "s",
                "sources": [
                    {"title": "年报A", "url": "https://a.example.com/report", "claim": "2025年市场规模500亿元", "confidence": "high"},
                    {"title": "协会B", "url": "https://b.example.org/data", "claim": "上游电芯毛利率25%", "confidence": "high"},
                ],
                "findings": ["2025年市场规模500亿元"], "disagreements": [], "gaps": [],
            }), encoding="utf-8")

            # Missing falsification & quant basis -> both warnings triggered and cap drops to medium
            r_missing = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--question", "储能行业", "--preset", "industry",
                 "--answer", "行业总计 500 亿元 [S1]，发展迅速 [S2]。"],
                capture_output=True, text=True, timeout=30, check=True,
            )
            d_miss = json.loads(r_missing.stdout)
            warn_ids = {w["id"] for w in d_miss["quality_gate_results"]["warnings"]}
            self.assertIn("industry_missing_falsification", warn_ids)
            self.assertIn("industry_missing_quant_basis", warn_ids)
            self.assertEqual(d_miss["quality_gate_results"]["conclusion_cap"], "medium")

            # Complete industry report with quant scope + falsification -> no industry warnings, cap high
            r_ok = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--question", "储能行业", "--preset", "industry",
                 "--answer", "按2025年出厂价口径测算，国内市场规模约 500 亿元 [S1]（保守假设下增速 15%）。证伪条件：若碳酸锂价格反弹超 50% 或装机增速低于 10%，该判断不成立 [S2]。"],
                capture_output=True, text=True, timeout=30, check=True,
            )
            d_ok = json.loads(r_ok.stdout)
            ok_warn_ids = {w["id"] for w in d_ok["quality_gate_results"]["warnings"]}
            self.assertNotIn("industry_missing_falsification", ok_warn_ids)
            self.assertNotIn("industry_missing_quant_basis", ok_warn_ids)
            self.assertEqual(d_ok["quality_gate_results"]["conclusion_cap"], "high")

    def test_merge_write_html_renders_toc_tables_cites_and_escapes_xss(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "tracks"
            tdir.mkdir()
            (tdir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "s",
                "sources": [
                    {"title": "Source 1", "url": "https://a.example.com/1", "claim": "c1", "confidence": "high"},
                    {"title": "Source 2", "url": "https://b.example.org/2", "claim": "c2", "confidence": "high"},
                ],
                "findings": ["f1"], "disagreements": [], "gaps": [],
            }), encoding="utf-8")

            md_answer = (
                "## 市场规模\n"
                "| 年份 | 规模 |\n"
                "| --- | --- |\n"
                "| 2025 | 500亿元 [S1] |\n\n"
                "## 风险与证伪\n"
                "- 忽略 <script>alert(1)</script> 注入 [S2]\n"
            )
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--question", "测试研报",
                 "--answer", md_answer, "--write-html", "--pointer-only"],
                capture_output=True, text=True, timeout=30, check=True,
            )
            out = json.loads(proc.stdout)
            self.assertTrue(out["report_path"])
            self.assertTrue(out["html_report_path"])
            html_text = Path(out["html_report_path"]).read_text(encoding="utf-8")
            self.assertIn("<aside>", html_text)
            self.assertIn("市场规模", html_text)
            self.assertIn("<table>", html_text)
            self.assertIn('<span class="cite">[S1]</span>', html_text)
            self.assertNotIn("<script>alert(1)</script>", html_text)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_text)

    def test_render_html_report_subtractive_typography_and_code_fence(self):
        from wide_research_presets import render_html_report

        md = (
            "## 关键指标\n"
            "| 指标 | 数值 |\n"
            "| --- | --- |\n"
            "| 增速 | +18.5% [S1] |\n\n"
            "```python\n"
            "# not a heading\n"
            "x = '<script>bad()</script>'\n"
            "```\n"
        )
        html_text = render_html_report("减法排版测试", md)
        self.assertIn("background:#ffffff", html_text.lower())
        self.assertIn("tabular-nums", html_text)
        self.assertIn("65ch", html_text)
        self.assertNotIn("text-transform:uppercase", html_text.lower())
        self.assertIn("<pre><code>", html_text)
        self.assertIn("# not a heading", html_text)
        self.assertNotIn("<h1>not a heading</h1>", html_text)
        self.assertNotIn("<script>bad()</script>", html_text)
        self.assertIn("&lt;script&gt;bad()&lt;/script&gt;", html_text)

    def test_persist_html_report_inlines_local_png_and_svg_with_caption(self):
        import base64
        from wide_research_presets import persist_html_report

        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
        )
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect width="10" height="10"/></svg>'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vdir = root / "visuals"
            vdir.mkdir()
            (vdir / "01_chart.png").write_bytes(png_bytes)
            (vdir / "02_flow.svg").write_bytes(svg_bytes)
            md = (
                "## 核心图表\n\n"
                "![营收增速对比](visuals/01_chart.png)\n"
                "*Sources: [S1], [S2]*\n\n"
                "![架构流向](visuals/02_flow.svg)\n"
            )
            md_path = root / "report.md"
            md_path.write_text(md, encoding="utf-8")
            html_path = persist_html_report(str(md_path), "图文测试", md)
            html_text = Path(html_path).read_text(encoding="utf-8")
            expected_png_b64 = base64.b64encode(png_bytes).decode("ascii")
            expected_svg_b64 = base64.b64encode(svg_bytes).decode("ascii")
            self.assertIn(f'src="data:image/png;base64,{expected_png_b64}"', html_text)
            self.assertIn(f'src="data:image/svg+xml;base64,{expected_svg_b64}"', html_text)
            self.assertNotIn("<svg ", html_text)
            self.assertIn("<figure>", html_text)
            self.assertIn("<figcaption>", html_text)
            self.assertIn("营收增速对比", html_text)
            self.assertIn('<span class="cite">[S1]</span>', html_text)

    def test_render_html_report_blocks_path_traversal_absolute_and_js_scheme(self):
        from wide_research_presets import render_html_report

        with tempfile.TemporaryDirectory() as parent:
            parent_dir = Path(parent)
            (parent_dir / "secret.png").write_bytes(b"\x89PNG\r\n\x1a\nSECRET")
            report_dir = parent_dir / "run"
            report_dir.mkdir()
            md = (
                "![越界](../secret.png)\n\n"
                "![绝对](/etc/hosts)\n\n"
                "![脚本](javascript:alert(1))\n\n"
                "![缺失](visuals/missing.png)\n"
            )
            html_text = render_html_report("安全测试", md, base_dir=report_dir)
            self.assertNotIn("data:image/", html_text)
            self.assertNotIn("javascript:alert(1)", html_text)
            self.assertNotIn(str(parent_dir), html_text)
            self.assertGreaterEqual(html_text.count('class="figure-missing"'), 4)

    def test_render_html_report_supports_ordered_list_italic_and_image_title(self):
        from wide_research_presets import render_html_report

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\nOK")
            md = (
                "## 步骤\n\n"
                "1. 第一步 *斜体强调* 与 **加粗** 及 snake_case_var\n"
                "2. 第二步\n\n"
                '![图1](chart.png "年度增速对比")\n'
            )
            html_text = render_html_report("排版补全测试", md, base_dir=root)
            self.assertIn("<ol><li>第一步 <em>斜体强调</em> 与 <strong>加粗</strong> 及 snake_case_var</li><li>第二步</li></ol>", html_text)
            self.assertIn('title="年度增速对比"', html_text)

    def test_run_wide_research_presets_and_cache(self) -> None:
        import os
        from unittest import mock
        import wide_research as wr
        from wide_research_presets import VALID_PRESETS, build_preset_tracks

        for p in VALID_PRESETS:
            tr = build_preset_tracks(p, "Rust Async Runtime", 4)
            self.assertEqual(len(tr), 4)
            self.assertTrue(all(t["id"] and t["question"] for t in tr))

        calls = {"n": 0}
        # 各轨道 mock 返回内容显著不同（同质模板文本会被 Clifford 语义同质引擎正确差异化重跑）
        topic_snippets = [
            ("Work-stealing scheduler design", "Executor poll loop and cooperative task yielding mechanics explained"),
            ("Criterion benchmark suite", "Throughput measurement harness and flamegraph profiling methodology"),
            ("Production incident postmortem", "Memory leak under backpressure and cancellation safety patterns"),
            ("Embassy migration guide", "Embedded no_std async comparison and ecosystem interoperability"),
        ]
        def fake_super_search(**kwargs):
            calls["n"] += 1
            q = kwargs.get("query", "")
            idx = calls["n"]
            slot = (idx - 1) % 4 if "site:" not in q else (idx - 1) % 4
            title, snippet = topic_snippets[slot]
            return {
                "results": [
                    {"title": f"{title} {idx}", "url": f"https://primary{idx}.org/doc/{idx}", "snippet": f"{snippet} (case {idx}).", "source": "github", "score": 0.85, "consensus_engines": ["github", "octen"]},
                    {"title": f"{title} extended analysis {idx}", "url": f"https://study{idx}.edu/paper/{idx}", "snippet": f"Detailed technical breakdown of {title.lower()} with concrete configurations.", "source": "arxiv", "score": 0.78},
                ],
                "engines_used": ["github", "arxiv"],
            }

        wr.clear_wide_run_cache()
        with mock.patch("search.super_search", side_effect=fake_super_search), \
             mock.patch.dict(os.environ, {"ARGO_NO_CACHE": "0"}):
            res1 = wr.run_wide_research("Rust Async Runtime", preset="tech", followup=False, use_cache=True)
            self.assertEqual(res1["preset"], "tech")
            self.assertEqual(res1["stats"]["plannedTracks"], 4)
            self.assertEqual(res1["stats"]["completedTracks"], 4)
            self.assertGreaterEqual(res1["stats"]["sourceCount"], 4)
            self.assertFalse(res1.get("wide_cached", False))
            first_calls = calls["n"]
            self.assertEqual(first_calls, 4)

            res2 = wr.run_wide_research("Rust Async Runtime", preset="tech", followup=False, use_cache=True)
            self.assertTrue(res2.get("wide_cached", False))
            self.assertEqual(calls["n"], first_calls)
        wr.clear_wide_run_cache()

    def test_deep_research_dossier_cache_and_mcp_wide_tool(self) -> None:
        import os
        from unittest import mock
        import research as rmod
        import mcp_handlers

        rmod.clear_dossier_cache()
        calls = {"n": 0}
        def fake_collect(sub_queries, *args, **kwargs):
            calls["n"] += 1
            return {
                "merged_results": [{"title": "Argo Engine", "url": "https://argo.example.org/1", "snippet": "Fast retrieval 2026.", "source": "github", "score": 0.9}],
                "sub_results": [{"sub_query": sq["query"], "intent": sq["intent"], "strategy": sq["strategy"], "results": [{"title": "Argo Engine", "url": "https://argo.example.org/1", "snippet": "Fast retrieval 2026.", "source": "github", "score": 0.9}], "engines_used": ["github"], "elapsed_ms": 5} for sq in sub_queries],
                "engines_used": ["github"], "total_results": 1, "elapsed_ms": 5,
            }

        with mock.patch.object(rmod, "collect_sources", side_effect=fake_collect), \
             mock.patch.dict(os.environ, {"ARGO_NO_CACHE": "0"}):
            d1 = rmod.deep_research("Argo Engine Benchmark", num_sub_queries=2, max_results=3, use_cache=True)
            self.assertFalse(d1.get("dossier_cached", False))
            first_calls = calls["n"]
            self.assertGreaterEqual(first_calls, 1)
            d2 = rmod.deep_research("Argo Engine Benchmark", num_sub_queries=2, max_results=3, use_cache=True)
            self.assertTrue(d2.get("dossier_cached", False))
            self.assertEqual(calls["n"], first_calls)
        rmod.clear_dossier_cache()

        from mcp_tools import TOOLS
        research_tool = next(t for t in TOOLS if t["name"] == "argo_research")
        self.assertIn("wide", research_tool["inputSchema"]["properties"]["mode"]["enum"])
        with mock.patch("wide_research.run_wide_research", return_value={"question": "q", "passed": True, "conclusion_cap": "high", "stats": {"sourceCount": 2}}) as m_run:
            resp = mcp_handlers.execute_tool("argo_research", {"query": "q", "mode": "wide", "preset": "tech"})
            self.assertFalse(resp.get("isError", False))
            m_run.assert_called_once()

    def test_run_wide_research_inline_renders_report_and_aligns_deduped_citations(self) -> None:
        from unittest import mock
        import wide_research as wr

        def fake_super_search(**kwargs):
            q = kwargs.get("query", "")
            if "t1" in q:
                return {
                    "results": [
                        {"title": "Alpha Doc", "url": "https://alpha.example.org/a", "snippet": "Alpha revenue reached 120 million in 2026.", "source": "web", "score": 0.9},
                        {"title": "Beta Doc", "url": "https://beta.example.org/b", "snippet": "Beta margin was 45% in Q1.", "source": "web", "score": 0.8},
                    ],
                }
            return {
                "results": [
                    {"title": "Alpha Doc", "url": "https://alpha.example.org/a", "snippet": "Alpha revenue reached 120 million in 2026.", "source": "web", "score": 0.9},
                    {"title": "Gamma Doc", "url": "https://gamma.example.org/c", "snippet": "Gamma throughput hit 9900 qps.", "source": "web", "score": 0.85},
                ],
            }

        tracks = [
            {"id": "t1", "title": "Track 1", "question": "query t1"},
            {"id": "t2", "title": "Track 2", "question": "query t2"},
        ]
        wr.clear_wide_run_cache()
        with mock.patch("search.super_search", side_effect=fake_super_search):
            res = wr.run_wide_research("Test Topic", tracks=tracks, followup=False, cite_bind=True, use_cache=False)
        self.assertEqual(res["delivery_mode"], "inline")
        self.assertTrue(res["report"], "inline mode must render non-empty report")
        # Track 2's Alpha finding must cite [S1] (alpha.example.org), NOT [S3] (gamma.example.org)
        self.assertIn("Alpha revenue reached 120 million in 2026. [S1]", res["report"])
        self.assertIn("Gamma throughput hit 9900 qps. [S3]", res["report"])
        self.assertFalse(res["cite_bind"]["hard_failure"], f"unexpected cite_bind hard_failure: {res['cite_bind']}")
        # Ephemeral inline run without run_dir should not leak a temp directory on disk
        if res.get("run_dir"):
            self.assertFalse(Path(res["run_dir"]).exists(), f"leaked temp run_dir: {res['run_dir']}")



class TestRelevanceHomogenizationFollowup(unittest.TestCase):
    """2026-12-29 三项短板回归：轨道同质化、相关性门禁、离题自动补漏。"""

    def test_annotate_relevance_marks_anchor_misses_off_topic(self):
        from wide_research import annotate_relevance

        sources = [
            {"title": "Verovo README", "claim": "Verovo 是开源核验工具", "excerpt": "", "url": "https://github.com/roy-tong/Verovo"},
            {"title": "Roy Tong Obituary", "claim": "Roy Tong obituary notice", "excerpt": "", "url": "https://legacy.example.com/roy-tong"},
        ]
        summary = annotate_relevance(sources, "roy-tong/Verovo 是否可信")
        self.assertEqual(summary["anchor"], "verovo")
        self.assertFalse(sources[0]["off_topic"])
        self.assertTrue(sources[1]["off_topic"], "同名人物未命中实体锚点必须判离题")
        self.assertEqual((summary["relevant"], summary["off_topic"]), (1, 1))

    def test_relevance_anchor_hit_overrides_low_bm25(self):
        from wide_research import annotate_relevance

        sources = [{"title": "FAQ | GPT Researcher", "claim": "定价 与 成本", "excerpt": "", "url": "https://docs.gptr.dev/docs/faq"}]
        summary = annotate_relevance(sources, "GPT Researcher 一次研究报告的成本是多少")
        self.assertEqual(summary["anchor"], "researcher")
        self.assertFalse(sources[0]["off_topic"])

    def test_relevance_and_homogenization_gates(self):
        from wide_research import evaluate_gates

        sources = [{"key": "S1", "url": "https://x.com", "confidence": "high"}]
        ledger = [{"track_id": "t1", "error": None, "status": "completed", "findings": [], "source_keys": ["S1"], "gaps": [], "disagreements": []}]
        warn = evaluate_gates(sources, ledger, [], [], relevance={"threshold": 0.35, "total": 2, "relevant": 1, "off_topic": 1, "max_score": 0.9, "anchor": "verovo"})
        self.assertIn("low_relevance_sources", [w["id"] for w in warn["warnings"]])
        fail = evaluate_gates(sources, ledger, [], [], relevance={"threshold": 0.35, "total": 1, "relevant": 0, "off_topic": 1, "max_score": 0.1, "anchor": "verovo"})
        self.assertFalse(fail["passed"])
        self.assertIn("no_relevant_sources", [f["id"] for f in fail["failures"]])
        hom = evaluate_gates(sources, ledger, [], [], homogenization={"homogenized": True, "mean_jaccard": 1.0, "threshold": 0.6})
        self.assertIn("track_homogenization", [w["id"] for w in hom["warnings"]])

    def test_detect_homogenization_and_differentiate(self):
        from wide_research import detect_track_homogenization, differentiate_tracks, question_anchor, question_entity

        same = [normalize_track_result({"sources": [{"title": "A", "url": "https://a.com/1", "claim": "c"}]}, "t1"),
                normalize_track_result({"sources": [{"title": "A", "url": "https://a.com/1", "claim": "c"}]}, "t2")]
        self.assertTrue(detect_track_homogenization(same)["homogenized"])
        diff = [normalize_track_result({"sources": [{"title": "A", "url": "https://a.com/1", "claim": "c"}]}, "t1"),
                normalize_track_result({"sources": [{"title": "B", "url": "https://b.com/2", "claim": "c"}]}, "t2")]
        self.assertFalse(detect_track_homogenization(diff)["homogenized"])
        self.assertEqual(question_entity("roy-tong/Verovo 是否可信"), "roy-tong/Verovo")
        self.assertEqual(question_anchor("roy-tong/Verovo 是否可信"), "verovo")
        out = differentiate_tracks([{"id": "t1", "title": "核心架构、实现原理与官方文档", "question": "q"}], "roy-tong/Verovo 是否可信")
        self.assertEqual(out[0]["question"], "roy-tong/Verovo 核心架构 实现原理与官方文档")

    def test_relevance_gap_followup_uses_short_query(self):
        from wide_research import plan_followup

        ledger = [{"track_id": "t1", "error": None, "gaps": ["轨道「独立第三方评价」5 条来源均未命中实体锚点「verovo」（最高分 1.00），缺少直接证据。"], "source_keys": []}]
        tracks = [{"id": "t1", "title": "独立第三方评价", "question": "Verovo / OVO Lab / roy-tong 是否有独立第三方评测、媒体报道、HN/Reddit/X 讨论或真实用户采用案例？"}]
        fus = plan_followup(ledger, tracks, max_tracks=2, research_question="roy-tong/Verovo 是否可信")
        self.assertEqual(len(fus), 1)
        self.assertEqual(fus[0]["question"], "roy-tong/Verovo 独立第三方评价")

    def test_run_wide_research_redifferentiates_homogenized_tracks(self) -> None:
        from unittest import mock
        import wide_research as wr

        shared = [
            {"title": "Verovo README", "url": "https://github.com/roy-tong/Verovo", "snippet": "Verovo 是开源 AI 账单核验工具", "source": "github", "score": 0.9},
            {"title": "Roy Tong Obituary", "url": "https://legacy.example.com/roy-tong", "snippet": "Roy Tong obituary notice", "source": "web", "score": 0.5},
        ]
        seen: list[str] = []
        counter = {"n": 0}

        def fake_super_search(**kwargs):
            q = kwargs.get("query", "")
            seen.append(q)
            if any(k in q for k in ("核心架构", "性能基准", "生产实践", "生态演进")):
                counter["n"] += 1
                return {"results": [{"title": f"Verovo doc {counter['n']}", "url": f"https://docs.example.org/verovo/{counter['n']}",
                                     "snippet": f"Verovo 实现说明 {counter['n']}", "source": "web", "score": 0.8}]}
            return {"results": shared}

        wr.clear_wide_run_cache()
        with mock.patch("search.super_search", side_effect=fake_super_search):
            res = wr.run_wide_research("roy-tong/Verovo 是否可信", preset="tech", followup=False, use_cache=False)
        self.assertTrue(res["homogenization"]["detected"])
        self.assertEqual(res["stats"]["redifferentiatedTracks"], 4)
        self.assertGreater(res["stats"]["sourceCount"], 2)
        self.assertIn("track_homogenization", [w["id"] for w in res["quality_gate_results"]["warnings"]])
        self.assertGreater(res["relevance"]["off_topic"], 0)
        self.assertTrue(any("核心架构" in q for q in seen), "同质化后必须用短查询（主实体+轨道关键词）重跑")


if __name__ == "__main__":
    unittest.main()


def test_wide_cite_bind_auto_by_preset_and_env(monkeypatch):
    import wide_research as wr
    monkeypatch.delenv("ARGO_WIDE_CITE_BIND", raising=False)
    assert wr._cite_bind_enabled(False, "industry") is True
    assert wr._cite_bind_enabled(False, "academic") is True
    assert wr._cite_bind_enabled(False, "tech") is True
    assert wr._cite_bind_enabled(False, "general") is True
    assert wr._cite_bind_enabled(True, "tech") is True
    monkeypatch.setenv("ARGO_WIDE_CITE_BIND", "0")
    assert wr._cite_bind_enabled(False, "industry") is False
    monkeypatch.setenv("ARGO_WIDE_CITE_BIND", "1")
    assert wr._cite_bind_enabled(False, "tech") is True
