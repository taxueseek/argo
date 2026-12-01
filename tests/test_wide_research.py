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


if __name__ == "__main__":
    unittest.main()
