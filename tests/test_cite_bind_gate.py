#!/usr/bin/env python3
"""引用句绑定门禁回归：正常引用不误报，伪造/悬空/错配必须拦。

方案 A 的验收锚：机器只做确定性三判（标记解析、数字完整匹配、引号逐字匹配），
判定结果并入 wide_research.merge 的 quality_gate_results 与退出码。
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

from cite_bind import check_report  # noqa: E402
from wide_research import evaluate_gates  # noqa: E402


SOURCES = [
    {"key": "S1", "url": "https://example.org/report-2026",
     "title": "年报", "claim": "营收同比 +18%", "excerpt": "2026 年营收 100 亿元",
     "source_type": "official", "confidence": "high", "limitations": ""},
    {"key": "S2", "url": "https://example.org/spec",
     "title": "规范", "claim": "规范要求 TLS 1.3 及以上", "excerpt": "见 RFC 8446",
     "source_type": "official", "confidence": "high", "limitations": ""},
]


def _ledger_row(*keys: str) -> dict:
    return {"track_id": "t1", "error": None, "summary": "", "findings": [],
            "source_keys": list(keys), "disagreements": [], "gaps": []}


class TestCiteBind(unittest.TestCase):
    def test_valid_numeric_and_quote_pass(self):
        report = "年报显示营收同比 +18% [S1]。规范称「规范要求 TLS 1.3 及以上」[S2]。"
        result = check_report(report, SOURCES)
        self.assertEqual(result["verdicts"]["auto_pass"], 2)
        self.assertFalse(result["hard_failure"])

    def test_forged_number_is_unsupported(self):
        result = check_report("年报显示营收同比 +99% [S1]。", SOURCES)
        self.assertEqual(result["verdicts"]["unsupported"], 1)
        self.assertTrue(result["hard_failure"])
        finding = result["findings"][0]
        self.assertEqual(finding["marker"], "S1")
        self.assertEqual(finding["resolved_url"], SOURCES[0]["url"])
        self.assertIn("99%", finding["reason"])

    def test_dangling_marker_is_hard_failure(self):
        result = check_report("结论成立 [S12]。", SOURCES)
        self.assertEqual(result["verdicts"]["dangling"], 1)
        self.assertTrue(result["hard_failure"])

    def test_quote_mismatch_is_hard_failure(self):
        result = check_report("报告称「营收暴涨三倍」[S1]。", SOURCES)
        self.assertEqual(result["verdicts"]["quote_mismatch"], 1)
        self.assertTrue(result["hard_failure"])

    def test_narrative_sentence_without_anchor_is_needs_review(self):
        result = check_report("结论成立 [S1]。", SOURCES)
        self.assertEqual(result["verdicts"]["needs_review"], 1)
        self.assertFalse(result["hard_failure"])

    def test_marker_number_not_treated_as_claim(self):
        """[S1] 自身的编号不得被当成断言数字，否则每条引用都误报。"""
        result = check_report("结论成立 [S1]。", SOURCES)
        self.assertEqual(result["verdicts"]["unsupported"], 0)
        self.assertEqual(result["verdicts"]["dangling"], 0)


class TestCiteBindGate(unittest.TestCase):
    def test_hard_failure_drops_cap_and_fails_gate(self):
        result = check_report("营收同比 +99% [S1]。", SOURCES)
        gates = evaluate_gates(SOURCES, [_ledger_row("S1", "S2")], [], [], result)
        self.assertFalse(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "low")
        self.assertIn("citation_bind_failed", [f["id"] for f in gates["failures"]])

    def test_needs_review_warns_but_passes(self):
        result = check_report("结论成立 [S1]。", SOURCES)
        gates = evaluate_gates(SOURCES, [_ledger_row("S1", "S2")], [], [], result)
        self.assertTrue(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "medium")
        self.assertIn("citation_bind_needs_review", [w["id"] for w in gates["warnings"]])

    def test_valid_citations_keep_high_cap(self):
        result = check_report("年报显示营收同比 +18% [S1]。", SOURCES)
        gates = evaluate_gates(SOURCES, [_ledger_row("S1", "S2")], [], [], result)
        self.assertTrue(gates["passed"])
        self.assertEqual(gates["conclusion_cap"], "high")


class TestCiteBindCli(unittest.TestCase):
    def _run_merge(self, tmp: str, answer: str, *extra: str):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
             "--run-dir", tmp, "--question", "Q", "--cite-bind", *extra],
            capture_output=True, text=True, timeout=60)
        return proc

    def _setup_run(self, tmp: str) -> None:
        tracks_dir = Path(tmp) / "tracks"
        tracks_dir.mkdir()
        (tracks_dir / "t1.json").write_text(json.dumps({
            "track_id": "t1", "summary": "s", "findings": ["f1"],
            "sources": SOURCES,
        }), encoding="utf-8")

    def test_merge_cli_cite_bind_hard_failure_nonzero_and_cap_low(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._setup_run(tmp)
            proc = self._run_merge(tmp, "营收同比 +99% [S1]。", "--answer", "营收同比 +99% [S1]。")
            self.assertEqual(proc.returncode, 1, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["quality_gate_results"]["conclusion_cap"], "low")
            self.assertIn("citation_bind_failed",
                          [f["id"] for f in out["quality_gate_results"]["failures"]])
            bind = json.loads((Path(tmp) / "cite-bind.json").read_text(encoding="utf-8"))
            self.assertEqual(bind["verdicts"]["unsupported"], 1)
            self.assertTrue(bind["hard_failure"])
            self.assertIn("cite_bind", out)

    def test_merge_cli_cite_bind_clean_answer_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._setup_run(tmp)
            answer = "年报显示营收同比 +18% [S1]。"
            proc = self._run_merge(tmp, answer, "--answer", answer, "--pointer-only")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["citations_for_review"], 0)
            self.assertEqual(out["quality_gate_results"]["conclusion_cap"], "high")
            self.assertTrue((Path(tmp) / "cite-bind.json").exists())
            self.assertNotIn("report", out)
            self.assertLess(len(proc.stdout), 2500)

    def test_standalone_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.md"
            ledger = Path(tmp) / "ledger.json"
            report.write_text("营收同比 +18% [S1]。", encoding="utf-8")
            ledger.write_text(json.dumps(SOURCES), encoding="utf-8")
            ok = subprocess.run(
                [sys.executable, str(SCRIPTS / "cite_bind.py"),
                 "--report", str(report), "--ledger", str(ledger)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            report.write_text("营收同比 +99% [S1]。", encoding="utf-8")
            bad = subprocess.run(
                [sys.executable, str(SCRIPTS / "cite_bind.py"),
                 "--report", str(report), "--ledger", str(ledger)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(bad.returncode, 1, bad.stderr)
            self.assertEqual(json.loads(bad.stdout)["verdicts"]["unsupported"], 1)


if __name__ == "__main__":
    unittest.main()
