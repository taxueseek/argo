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

    def test_shorter_number_does_not_match_inside_a_longer_number(self):
        """「18%」不得因为是「118%」的子串就放行。"""
        sources = [{**SOURCES[0], "claim": "误差 118%", "excerpt": "另有 100.5 与 1000"}]
        inside = check_report("误差 18% [S1]。", sources)
        self.assertEqual(inside["verdicts"]["unsupported"], 1)
        decimal = check_report("读数 100 [S1]。", sources)
        self.assertEqual(decimal["verdicts"]["unsupported"], 1)
        exact = check_report("误差 118% [S1]。", sources)
        self.assertEqual(exact["verdicts"]["auto_pass"], 1)
        prefixed = check_report("2026 年营收 100 亿元 [S1]。", SOURCES)
        self.assertEqual(prefixed["verdicts"]["auto_pass"], 1)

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

    def test_verbatim_sentence_is_grounded_without_numeric_anchor(self):
        sources = [{"key": "S1", "url": "https://a.example/x", "claim": "这是一段逐字引用的完整句子", "excerpt": ""}]
        result = check_report("这是一段逐字引用的完整句子 [S1]。", sources)
        self.assertEqual(result["verdicts"]["auto_pass"], 1)
        self.assertEqual(result["verdicts"]["needs_review"], 0)

    def test_markdown_bullet_before_year_is_not_negative_number(self):
        sources = [{"key": "S1", "url": "https://a.example/x", "claim": "2026 年市场规模 100 亿元", "excerpt": ""}]
        result = check_report("- 2026 年市场规模 100 亿元 [S1]。", sources)
        self.assertFalse(result["hard_failure"], result)
        self.assertEqual(result["verdicts"]["auto_pass"], 1)

    def test_clip_does_not_split_currency_number(self):
        import cite_bind
        clipped = cite_bind._clip("a" * 497 + " $1.30", 500)
        self.assertFalse(clipped.endswith("1"), clipped[-20:])
        self.assertNotIn("$1", clipped[-10:])

    def test_marker_number_not_treated_as_claim(self):
        """[S1] 自身的编号不得被当成断言数字，否则每条引用都误报。"""
        result = check_report("结论成立 [S1]。", SOURCES)
        self.assertEqual(result["verdicts"]["unsupported"], 0)
        self.assertEqual(result["verdicts"]["dangling"], 0)

    def test_later_dangling_marker_is_not_hidden_by_first_cite(self):
        """同句第二个标记悬空时必须硬失败。只看第一个标记会把 [S99] 放行。"""
        result = check_report("营收同比 +18% [S1]，备忘录称一致 [S99]。", SOURCES)
        self.assertEqual(result["verdicts"]["dangling"], 1)
        self.assertEqual(result["verdicts"]["auto_pass"], 0)
        self.assertTrue(result["hard_failure"])
        self.assertEqual(result["findings"][0]["marker"], "S99")
        self.assertIn("S99", result["findings"][0]["reason"])

    def test_number_supported_by_later_marker_is_not_unsupported(self):
        """数字在后一个已解析来源里时，不得因为第一个标记的正文没有该数字而误杀。"""
        result = check_report("两源对照：规范见 RFC 8446 [S2]，营收同比 +18% [S1]。", SOURCES)
        self.assertEqual(result["verdicts"]["auto_pass"], 1)
        self.assertFalse(result["hard_failure"])
        self.assertEqual(result["total"], 1)

    def test_alce_rates_derived_from_verdicts(self):
        """引用召回与精准由逐句判定派生：recall 只数有锚点句，precision 只数过句引用。"""
        # 两句全对：recall=1.0（2/2），precision=1.0（2/2 有效引用）
        good = check_report("年报显示营收同比 +18% [S1]。规范称「规范要求 TLS 1.3 及以上」[S2]。", SOURCES)
        self.assertEqual(good["citation_recall"], 1.0)
        self.assertEqual(good["citation_precision"], 1.0)
        self.assertEqual(good["supported_sentences"], 2)
        self.assertEqual(good["cited_markers"], 2)
        self.assertEqual(good["effective_citations"], 2)
        # 一对一伪造：recall=1/2，precision=1/2（伪造句引用不计有效）
        mixed = check_report("年报显示营收同比 +18% [S1]。年报显示营收同比 +99% [S1]。", SOURCES)
        self.assertEqual(mixed["citation_recall"], 0.5)
        self.assertEqual(mixed["citation_precision"], 0.5)
        # 纯叙述句（needs_review）不入召回分母：只有叙述句时 recall 为 None
        narrative = check_report("结论成立 [S1]。", SOURCES)
        self.assertIsNone(narrative["citation_recall"])
        self.assertEqual(narrative["citation_precision"], 0.0)
        # 悬空标记：入召回分母不入分子（recall=0.0），precision 计 0
        dangling = check_report("悬空结论 [S99]。", SOURCES)
        self.assertEqual(dangling["citation_precision"], 0.0)
        self.assertEqual(dangling["citation_recall"], 0.0)
        # 无引用：两者皆 None
        empty = check_report("没有引用的正文。", SOURCES)
        self.assertIsNone(empty["citation_recall"])
        self.assertIsNone(empty["citation_precision"])

    def test_findings_cap_does_not_drop_a_later_hard_failure(self):
        """明细上限只截样本。第 41 句悬空仍要计入 hard_failure，并出现在样本里。"""
        text = ("营收同比 +18% [S1]。" * 40) + "悬空结论 [S99]。"
        result = check_report(text, SOURCES)
        self.assertEqual(result["total"], 41)
        self.assertEqual(result["verdicts"]["auto_pass"], 40)
        self.assertEqual(result["verdicts"]["dangling"], 1)
        self.assertTrue(result["hard_failure"])
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["findings"]), 40)
        self.assertTrue(any(item["verdict"] == "dangling" for item in result["findings"]))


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

    def test_merge_cite_bind_checks_track_fallback_body(self):
        """未给 answer 时，落盘报告用轨道摘要。门禁必须核这段正文里的悬空标记。"""
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            tracks_dir.mkdir()
            (tracks_dir / "t1.json").write_text(json.dumps({
                "track_id": "t1", "summary": "备忘称成立 [S99]。", "findings": ["f1"],
                "sources": SOURCES,
            }), encoding="utf-8")
            proc = self._run_merge(tmp, "", "--write-report")
            self.assertEqual(proc.returncode, 1, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["cite_bind"]["verdicts"]["dangling"], 1)
            self.assertEqual(out["quality_gate_results"]["conclusion_cap"], "low")

    def test_merge_cite_bind_caveat_number_is_a_hard_failure(self):
        """正文通过、caveat 里的伪造数字会进落盘报告，门禁必须看到。"""
        with tempfile.TemporaryDirectory() as tmp:
            self._setup_run(tmp)
            answer = "年报显示营收同比 +18% [S1]。"
            proc = self._run_merge(
                tmp, answer, "--answer", answer,
                "--caveats", "备忘称营收同比 +99% [S1]。",
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["cite_bind"]["verdicts"]["unsupported"], 1)
            self.assertEqual(out["quality_gate_results"]["conclusion_cap"], "low")

    def test_merge_cite_bind_narrative_caveat_keeps_high(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._setup_run(tmp)
            answer = "年报显示营收同比 +18% [S1]。"
            proc = self._run_merge(
                tmp, answer, "--answer", answer,
                "--caveats", "口径说明见 [S1]。",
                "--pointer-only",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["quality_gate_results"]["conclusion_cap"], "high")
            self.assertEqual(out["citations_for_review"], 0)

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


class TestCiteBindMarkerForms(unittest.TestCase):
    """2026-12-01 复审回归：旧门禁只认 [S1]，其他常见写法整句静默跳过（total=0 即放行）。"""

    def test_comma_group_is_split_and_every_key_checked(self):
        both = check_report("营收同比 +18% [S1, S2]。", SOURCES)
        self.assertEqual(both["total"], 1)
        self.assertEqual(both["verdicts"]["auto_pass"], 1)
        # 组内只要有一个键对不上账本就是悬空，不能因为 S1 对上就放行整组
        forged = check_report("营收同比 +18% [S1, S99]。", SOURCES)
        self.assertTrue(forged["hard_failure"])
        self.assertEqual(forged["verdicts"]["dangling"], 1)
        self.assertEqual(forged["findings"][0]["marker"], "S99")

    def test_range_and_slash_groups_are_parsed(self):
        for text in ("营收同比 +18% [S1-S2]。", "营收同比 +18% [S1/S2]。", "营收同比 +18% [S1，S2]。"):
            with self.subTest(text=text):
                result = check_report(text, SOURCES)
                self.assertEqual(result["total"], 1, text)
                self.assertEqual(result["verdicts"]["auto_pass"], 1, text)

    def test_unsupported_citation_forms_are_flagged_not_skipped(self):
        """纯数字方括号无法映射到账本键：脚注、区间、分号、斜杠等写法都要记 needs_review。"""
        for text in ("营收同比 +99% [1]。", "营收同比 +99% [^1]。", "营收同比 +99% [1-3]。",
                     "营收同比 +99% [1; 2]。", "营收同比 +99% [1/2]。"):
            with self.subTest(text=text):
                result = check_report(text, SOURCES)
                self.assertEqual(result["total"], 1, text)
                self.assertFalse(result["hard_failure"], text)
                self.assertEqual(result["verdicts"]["needs_review"], 1, text)
                self.assertIn("不受支持", result["findings"][0]["reason"])
        # 看不懂的写法与悬空同时出现取更严一档
        mixed = check_report("营收同比 +18% [S99] 与 [1]。", SOURCES)
        self.assertEqual(mixed["verdicts"]["dangling"], 1)

    def test_bracket_wrapped_keys_resolve_against_ledger(self):
        """圆括号 / 全角括号 / 全角方括号只是排版差异，键能对上账本就按账本核验。
        旧实现只认 [...]，(S1, S99)、[S99; S1] 整句静默跳过，组内悬空键直接逃过门禁。"""
        for text in ("营收同比 +18% (S1)。", "营收同比 +18% （S1）。", "营收同比 +18% 【S1】。",
                     "营收同比 +18% (S1, S2)。", "营收同比 +18% [S1; S2]。", "营收同比 +18% [S1 & S2]。",
                     "营收同比 +18% (S1-S2)。", "营收同比 +18% 【S1，S2】。", "营收同比 +18% [S 1]。"):
            with self.subTest(text=text):
                result = check_report(text, SOURCES)
                self.assertEqual(result["total"], 1, text)
                self.assertEqual(result["verdicts"]["auto_pass"], 1, text)
        # 组内悬空键必须被抓到，而不是随整组静默跳过
        for marker, bad in (("(S1, S99)", "S99"), ("[S99; S1]", "S99"), ("（S99）", "S99"),
                           ("【S1，S99】", "S99"), ("(S 99)", "S99")):
            with self.subTest(marker=marker):
                result = check_report(f"营收同比 +18% {marker}。", SOURCES)
                self.assertTrue(result["hard_failure"], marker)
                self.assertEqual(result["verdicts"]["dangling"], 1, marker)
                self.assertEqual(result["findings"][0]["marker"], bad, marker)
        # 包裹符里的键解析出来后数字照常核验：伪造数字不再只降到 medium
        forged = check_report("营收同比 +99% (S1)。", SOURCES)
        self.assertTrue(forged["hard_failure"])
        self.assertEqual(forged["verdicts"]["unsupported"], 1)

    def test_code_blocks_are_not_citations(self):
        text = "```js\nconst x = arr[1]\n```\n行内 `list[S1]` 是代码。\n营收同比 +18% [S1]。"
        result = check_report(text, SOURCES)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["verdicts"]["auto_pass"], 1)

    def test_numeric_matching_ignores_layout_and_fullwidth_differences(self):
        sources = [{"key": "S1", "url": "https://a.example/x",
                    "claim": "2026 年营收 100 亿元，利润率 18％", "excerpt": ""}]
        for text in (
            "2026年营收100亿元 [S1]。",
            "2026 年营收 100亿元 [S1]。",
            "利润率 18% [S1]。",
        ):
            with self.subTest(text=text):
                result = check_report(text, sources)
                self.assertEqual(result["verdicts"]["auto_pass"], 1)
                self.assertFalse(result["hard_failure"])

    def test_sign_and_magnitude_are_part_of_the_number(self):
        """2026-12-01 实测：-18% 命中 +18%，18 命中 18%，100 命中 100亿，全是 auto_pass。"""
        plus = [{"key": "S1", "url": "https://a.example/x", "claim": "营收同比 +18%", "excerpt": ""}]
        negated = check_report("营收同比 -18% [S1]。", plus)
        self.assertEqual(negated["verdicts"]["unsupported"], 1)
        self.assertTrue(negated["hard_failure"])
        unsigned = check_report("营收同比 18% [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "营收同比 -18%", "excerpt": "",
        }])
        self.assertEqual(unsigned["verdicts"]["unsupported"], 1)
        same = check_report("营收同比 +18% [S1]。", plus)
        self.assertEqual(same["verdicts"]["auto_pass"], 1)
        # 正号可省略。上一版把「增长 18%」引用「+18%」判成伪造，这是回退。
        growth = check_report("营收同比增长 18% [S1]。", plus)
        self.assertEqual(growth["verdicts"]["auto_pass"], 1)
        plus_on_unsigned = check_report("营收同比 +18% [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "营收同比 18%", "excerpt": "",
        }])
        self.assertEqual(plus_on_unsigned["verdicts"]["auto_pass"], 1)
        spaced = check_report("营收同比 + 18% [S1]。", plus)
        self.assertEqual(spaced["verdicts"]["auto_pass"], 1)
        uminus = check_report("营收同比 −18% [S1]。", plus)
        self.assertEqual(uminus["verdicts"]["unsupported"], 1)
        year = check_report("区间 2024-2025 [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "覆盖 2024-2025", "excerpt": "",
        }])
        self.assertEqual(year["verdicts"]["auto_pass"], 1)
        self.assertFalse(year["hard_failure"])
        bare = check_report("读数 18 [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "利润率 18%", "excerpt": "",
        }])
        self.assertEqual(bare["verdicts"]["unsupported"], 1)
        percent = check_report("利润率 18% [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "利润率 18%", "excerpt": "",
        }])
        self.assertEqual(percent["verdicts"]["auto_pass"], 1)
        scaled = check_report("营收 100 [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "营收 100亿元", "excerpt": "",
        }])
        self.assertEqual(scaled["verdicts"]["unsupported"], 1)
        with_unit = check_report("营收 100 亿元 [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "营收 100亿元", "excerpt": "",
        }])
        self.assertEqual(with_unit["verdicts"]["auto_pass"], 1)
        english = check_report("营收 18 [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "营收 18 million", "excerpt": "",
        }])
        self.assertEqual(english["verdicts"]["unsupported"], 1)
        english_ok = check_report("营收 18 million [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "营收 18 million", "excerpt": "",
        }])
        self.assertEqual(english_ok["verdicts"]["auto_pass"], 1)
        ranged = check_report("年份 2024 [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "覆盖 2024-2025", "excerpt": "",
        }])
        self.assertEqual(ranged["verdicts"]["unsupported"], 1)
        compact = check_report("营收 18 [S1]。", [{
            "key": "S1", "url": "https://a.example/x", "claim": "营收 18bn", "excerpt": "",
        }])
        self.assertEqual(compact["verdicts"]["unsupported"], 1)

    def test_appendix_narrative_is_not_counted(self):
        skipped = check_report("口径说明见 [S1]。", SOURCES, review_narrative=False)
        self.assertEqual(skipped["total"], 0)
        self.assertFalse(skipped["hard_failure"])
        kept = check_report("口径说明见 [S1]。", SOURCES)
        self.assertEqual(kept["verdicts"]["needs_review"], 1)
        forged = check_report("营收同比 +99% [S1]。", SOURCES, review_narrative=False)
        self.assertEqual(forged["verdicts"]["unsupported"], 1)
        dangling = check_report("另见 [S99]。", SOURCES, review_narrative=False)
        self.assertEqual(dangling["verdicts"]["dangling"], 1)

    def test_numeric_normalization_does_not_join_separate_numbers(self):
        sources = [{"key": "S1", "url": "https://a.example/x",
                    "claim": "数值为 1 2", "excerpt": ""}]
        result = check_report("数值为 12 [S1]。", sources)
        self.assertEqual(result["verdicts"]["unsupported"], 1)
        self.assertTrue(result["hard_failure"])

    def test_multi_segment_number_matches_whole_token(self):
        sources = [{"key": "S1", "url": "https://a.example/x", "claim": "发布于 12.01.2024", "excerpt": ""}]
        exact = check_report("产品于 12.01.2024 发布 [S1]。", sources)
        self.assertEqual(exact["verdicts"]["auto_pass"], 1)
        forged = check_report("产品于 12.01.2025 发布 [S1]。", sources)
        self.assertEqual(forged["verdicts"]["unsupported"], 1)


class TestCiteBindZeroAnchors(unittest.TestCase):
    def test_gate_warns_when_no_marker_recognized(self):
        """开了门禁却一个标记都认不出：无从判定不是通过，必须落 warning 降 medium。"""
        gates = evaluate_gates(SOURCES, [_ledger_row("S1", "S2")], [], [],
                               cite_bind=check_report("全文没有任何引用标记。", SOURCES))
        ids = [w["id"] for w in gates["warnings"]]
        self.assertIn("citation_bind_no_anchors", ids)
        self.assertEqual(gates["conclusion_cap"], "medium")
        self.assertTrue(gates["passed"])

    def test_gate_silent_when_markers_present(self):
        gates = evaluate_gates(SOURCES, [_ledger_row("S1", "S2")], [], [],
                               cite_bind=check_report("营收同比 +18% [S1]。", SOURCES))
        self.assertNotIn("citation_bind_no_anchors", [w["id"] for w in gates["warnings"]])
        self.assertEqual(gates["conclusion_cap"], "high")


class TestNumericLayoutNormalization(unittest.TestCase):
    """千分位与百分号拼写是排版差异，不是伪造：报告 1,000 / 18 percent 引来源 1000 / 18%
    此前被判 unsupported 硬失败（退出码 1），把正常报告整份拦下。"""

    @staticmethod
    def _one(claim: str) -> list[dict]:
        return [{"key": "S1", "url": "https://example.org/x", "claim": claim, "excerpt": ""}]

    def test_thousands_separator_is_not_a_forgery(self):
        for claim, text in (("Revenue was 1000.", "Revenue was 1,000 [S1]。"),
                            ("Revenue was 1,000.", "Revenue was 1000 [S1]。"),
                            ("Revenue was 1,000.", "Revenue was 1,000 [S1]。"),
                            ("Profit 1,234,567 元。", "利润 1234567元 [S1]。")):
            with self.subTest(text=text):
                result = check_report(text, self._one(claim))
                self.assertFalse(result["hard_failure"], text)
                self.assertEqual(result["verdicts"]["auto_pass"], 1, text)

    def test_percent_spelling_is_not_a_forgery(self):
        for claim, text in (("Growth was 18%.", "Growth was 18 percent [S1]."),
                            ("Growth was 18 percent.", "Growth was 18% [S1]."),
                            ("Growth was 18 per cent.", "Growth was 18 pct [S1]."),
                            ("Growth was 18%.", "an 18-percent increase [S1].")):
            with self.subTest(text=text):
                result = check_report(text, self._one(claim))
                self.assertFalse(result["hard_failure"], text)
                self.assertEqual(result["verdicts"]["auto_pass"], 1, text)

    def test_normalization_still_rejects_real_fabrications(self):
        """不成组的逗号（1,00、1,0000）不是千分位；改了单位（18 → 18 percent、
        18% → percentage points）仍然判伪造。"""
        for claim, text in (("Revenue was 1,00.", "Revenue was 100 [S1]."),
                            ("Revenue was 1000.", "Revenue was 1,0000 [S1]。"),
                            ("Growth was 18.", "Growth was 18 percent [S1]."),
                            ("Growth was 18%.", "Growth was 18 percentage points [S1].")):
            with self.subTest(text=text):
                result = check_report(text, self._one(claim))
                self.assertTrue(result["hard_failure"], text)
                self.assertEqual(result["verdicts"]["unsupported"], 1, text)


class TestCiteBindStructuralParityAndEdges(unittest.TestCase):
    """收口实测暴露的双端漏口，并加 Python ↔ Node 跨语言对拍门禁防镜像漂移。"""

    @staticmethod
    def _one(claim: str) -> list[dict]:
        return [{"key": "S1", "url": "https://example.org/x", "claim": claim, "excerpt": ""}]

    def test_uppercase_magnitude_suffix_and_word(self):
        # 此前 Python _NUMBER_RE 缺 re.I，50M 抽成 50 后被 _magnitude_extension 拒杀
        ok = check_report("Revenue hit 50M [S1].", self._one("Revenue hit 50M."))
        self.assertFalse(ok["hard_failure"])
        self.assertEqual(ok["verdicts"]["auto_pass"], 1)
        # 大小写不同但量级相同视为一致
        ci_ok = check_report("Revenue hit 50m [S1].", self._one("Revenue hit 50M."))
        self.assertFalse(ci_ok["hard_failure"])
        # 丢掉大写量级词（$50 vs $50 Million）不得漏放
        dropped = check_report("Revenue hit $50 [S1].", self._one("Revenue hit $50 Million."))
        self.assertTrue(dropped["hard_failure"])
        self.assertEqual(dropped["verdicts"]["unsupported"], 1)

    def test_semicolon_three_plus_citation_group_not_split(self):
        sources = [
            {"key": "S1", "url": "https://a.example/1", "claim": "营收增长 18%", "excerpt": ""},
            {"key": "S2", "url": "https://b.example/2", "claim": "其他", "excerpt": ""},
        ]
        # 3 键分号组内含悬空键 S99，此前切句正则拦腰截断导致整句被静默跳过
        res = check_report("营收增长 18% [S1; S99; S2]。", sources)
        self.assertTrue(res["hard_failure"])
        self.assertEqual(res["verdicts"]["dangling"], 1)

    def test_range_citation_expands_middle_keys(self):
        # 中间键 S2 缺账本 → dangling
        missing = check_report(
            "结论为 18% [S1-S3]。",
            [
                {"key": "S1", "url": "https://a.example/1", "claim": "增长 18%", "excerpt": ""},
                {"key": "S3", "url": "https://c.example/3", "claim": "其他", "excerpt": ""},
            ],
        )
        self.assertTrue(missing["hard_failure"])
        self.assertEqual(missing["verdicts"]["dangling"], 1)
        # 中间键 S2 在账本且包含数字 42% → 正常解析通过
        present = check_report(
            "结论为 42% [S1-S3]。",
            [
                {"key": "S1", "url": "https://a.example/1", "claim": "foo", "excerpt": ""},
                {"key": "S2", "url": "https://b.example/2", "claim": "增长 42%", "excerpt": ""},
                {"key": "S3", "url": "https://c.example/3", "claim": "bar", "excerpt": ""},
            ],
        )
        self.assertFalse(present["hard_failure"])
        self.assertEqual(present["verdicts"]["auto_pass"], 1)

    def test_negative_currency_and_currency_space(self):
        # 此前 -$18 在双端均被误判硬失败
        neg_ok = check_report("Net loss was -$18 [S1].", self._one("Net loss was -$18."))
        self.assertFalse(neg_ok["hard_failure"])
        self.assertEqual(neg_ok["verdicts"]["auto_pass"], 1)
        # 符号翻转 -$18 vs $18 仍判硬失败
        neg_flip = check_report("Net gain was $18 [S1].", self._one("Net loss was -$18."))
        self.assertTrue(neg_flip["hard_failure"])
        # 货币符号与数字间空格按排版归一
        space_ok = check_report("Cost is $ 100 [S1].", self._one("Cost is $100."))
        self.assertFalse(space_ok["hard_failure"])

    def test_multiline_source_quote_normalizes_whitespace(self):
        res = check_report("报告指出「第一行 第二行」[S1]。", self._one("第一行\n第二行"))
        self.assertFalse(res["hard_failure"])
        self.assertEqual(res["verdicts"]["auto_pass"], 1)

    def test_python_node_parity_contract(self):
        """同一组边界样本跑 Python cite_bind 与 Node cite-check，硬失败判定必须一致。"""
        import shutil
        if not shutil.which("node"):
            self.skipTest("node not installed")
        cases = [
            ("uppercase_50M_ok", "Revenue hit 50M [S1].", self._one("Revenue hit 50M."), False),
            ("uppercase_Million_drop", "Revenue hit $50 [S1].", self._one("Revenue hit $50 Million."), True),
            ("semicolon_3_dangling", "增长 18% [S1; S99; S2]。", self._one("增长 18%"), True),
            ("range_middle_dangling", "增长 18% [S1-S3]。", [
                {"key": "S1", "url": "https://a.example/1", "claim": "增长 18%", "excerpt": ""},
                {"key": "S3", "url": "https://c.example/3", "claim": "其他", "excerpt": ""},
            ], True),
            ("neg_dollar_ok", "Net loss was -$18 [S1].", self._one("Net loss was -$18."), False),
            ("neg_dollar_flip", "Net gain was $18 [S1].", self._one("Net loss was -$18."), True),
            ("dollar_space_ok", "Cost is $ 100 [S1].", self._one("Cost is $100."), False),
            ("empty_body_not_hard_fail", "营收增长 18% [S1]。", self._one(""), False),
            ("multiline_quote_ok", "报告指出「第一行 第二行」[S1]。", self._one("第一行\n第二行"), False),
        ]
        node_script = (
            "import { scanCitations } from './packages/dsh-plugin/dsh/cite-check.js'\n"
            "import fs from 'node:fs'\n"
            "const cases = JSON.parse(fs.readFileSync(0, 'utf8'))\n"
            "const out = cases.map(([name, text, sources]) => {\n"
            "  const r = scanCitations(text, sources)\n"
            "  return [name, r.dangling.size > 0 || r.numericMisses.length > 0 || r.quoteMisses.length > 0]\n"
            "})\n"
            "console.log(JSON.stringify(out))\n"
        )
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", node_script],
            input=json.dumps([[n, t, s] for n, t, s, _ in cases], ensure_ascii=False),
            capture_output=True, text=True, cwd=str(ROOT), timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        node_results = dict(json.loads(proc.stdout))
        for name, text, sources, expected_hard in cases:
            with self.subTest(case=name):
                py_hard = check_report(text, sources)["hard_failure"]
                self.assertEqual(py_hard, expected_hard, f"Python mismatch on {name}")
                self.assertEqual(node_results[name], expected_hard, f"Node mismatch on {name}")

    def test_cite_rules_single_source_zero_drift(self) -> None:
        """Python 与 DSH 插件共用同一份 cite_rules.json 声明，防止双端手工镜像正则再次漂移。"""
        py_rules = ROOT / "scripts" / "cite_rules.json"
        js_rules = ROOT / "packages" / "dsh-plugin" / "dsh" / "cite-rules.json"
        self.assertTrue(py_rules.exists(), "缺少 scripts/cite_rules.json")
        self.assertTrue(js_rules.exists(), "缺少 packages/dsh-plugin/dsh/cite-rules.json")
        self.assertEqual(
            py_rules.read_text(encoding="utf-8"),
            js_rules.read_text(encoding="utf-8"),
            "scripts/cite_rules.json 与 packages/dsh-plugin/dsh/cite-rules.json 发生漂移，请同步更新两份真源",
        )


if __name__ == "__main__":
    unittest.main()
