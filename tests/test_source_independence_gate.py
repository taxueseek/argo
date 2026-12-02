#!/usr/bin/env python3
"""方案 B 来源独立性审计回归：转载通稿降档，真正独立来源保持 high。

验收锚：五个域名转载同一通稿必须聚成一簇、独立性总和 1.0，门禁记
syndication_inflated_consensus 并把 cap 降到 medium；两篇独立原文保持 2.0
与 high。canonical URL 变体与通讯社弱信号也必须有确定行为。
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

from cache_similarity import query_similarity  # noqa: E402
from source_independence import (  # noqa: E402
    SIMILARITY_THRESHOLD,
    WIRE_THRESHOLD,
    _has_wire_signal,
    cluster_sources,
)
from wide_research import evaluate_gates, render_report  # noqa: E402


SYNDICATED_TEXT = (
    "某国中央银行宣布将基准利率上调25个基点，央行声明称通胀压力仍在，"
    "未来政策将依据数据逐次会议决定，市场普遍预期后续仍有调整空间。"
)


def _source(key: str, url: str, text: str = SYNDICATED_TEXT) -> dict:
    return {
        "key": key,
        "title": f"source {key}",
        "url": url,
        "claim": text,
        "excerpt": "",
        "source_type": "web",
        "confidence": "high",
        "limitations": "",
    }


def _ledger(sources: list[dict]) -> list[dict]:
    return [{
        "track_id": "t1",
        "error": None,
        "summary": "",
        "findings": [],
        "source_keys": [s["key"] for s in sources],
        "disagreements": [],
        "gaps": [],
    }]


def _cli_track(tracks_dir: Path, sources: list[dict]) -> None:
    tracks_dir.mkdir(exist_ok=True)
    (tracks_dir / "t1.json").write_text(json.dumps({
        "track_id": "t1",
        "summary": "s",
        "sources": sources,
        "findings": ["f1"],
        "disagreements": [],
        "gaps": [],
    }), encoding="utf-8")


class TestClusterSources(unittest.TestCase):
    def test_five_domain_syndication_collapses_to_one_cluster(self):
        sources = [_source(f"S{i}", f"https://site{i}.example/news/{i}") for i in range(1, 6)]
        result = cluster_sources(sources)
        self.assertEqual(result["total_independence"], 1.0)
        self.assertEqual(result["independent_cluster_count"], 1)
        self.assertEqual(result["clusters"][0]["members"], ["S1", "S2", "S3", "S4", "S5"])
        self.assertEqual(result["assignments"]["S3"]["root"], "S1")

    def test_two_independent_articles_stay_separate(self):
        sources = [
            _source("S1", "https://a.example/policy", "某国央行宣布加息25个基点并强调通胀风险仍高，政策将逐次会议决定。"),
            _source("S2", "https://b.example/weather", "南方多地迎来强降雨天气，气象部门发布暴雨橙色预警并提醒居民注意出行安全。"),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["total_independence"], 2.0)
        self.assertEqual(result["independent_cluster_count"], 2)
        self.assertEqual(result["clusters"], [
            {"id": 1, "root": "S1", "members": ["S1"], "independence": 1.0},
            {"id": 2, "root": "S2", "members": ["S2"], "independence": 1.0},
        ])

    def test_canonical_url_variants_share_one_cluster(self):
        sources = [
            _source("S1", "https://example.com/a?utm_source=x"),
            _source("S2", "https://www.example.com/a/"),
            _source("S3", "https://other.example/independent", "南方多地迎来强降雨天气，气象部门发布暴雨橙色预警并提醒居民注意出行安全。"),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["assignments"]["S2"]["root"], "S1")
        self.assertEqual(result["independent_cluster_count"], 2)
        self.assertTrue(any(s["signal"] == "canonical_url" for s in result["signals"]))

    def test_wire_marker_with_partial_similarity_clusters(self):
        text_a = "路透社报道某国央行宣布加息25个基点，市场预期后续仍有调整空间，政策将逐次会议决定。"
        text_b = "据路透社消息，某国央行宣布加息25个基点，市场预期后续仍有调整空间，政策将逐次会议决定。"
        sources = [
            _source("S1", "https://a.example/news", text_a),
            _source("S2", "https://b.example/news", text_b),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["independent_cluster_count"], 1)
        self.assertTrue(any(s["signal"] == "wire_syndication" for s in result["signals"]))

    def test_same_host_similar_articles_are_one_source(self):
        text = "同一家公司发布两份内容相同的公告，说明业务进展与未来计划。" * 2
        sources = [
            _source("S1", "https://example.com/Report", text),
            _source("S2", "https://example.com/report", text),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["independent_cluster_count"], 1)
        self.assertEqual(result["total_independence"], 1.0)
        self.assertEqual(result["assignments"]["S2"]["root"], "S1")

    def test_identical_text_below_shingle_floor_is_one_source(self):
        """短于 40 字的逐字相同正文此前独立性为 2.0，两家转载同一句就能到 high。"""
        text = "央行宣布加息25个基点并强调数据。"
        self.assertLess(len(text), 40)
        self.assertGreaterEqual(len(text), 8)
        sources = [
            _source("S1", "https://a.example/a", text),
            _source("S2", "https://b.example/b", "央行宣布加息25个基点并强调数据。"),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["independent_cluster_count"], 1)
        self.assertEqual(result["total_independence"], 1.0)
        self.assertTrue(any(s["signal"] == "exact_text" for s in result["signals"]))
        spaced = cluster_sources([
            _source("S1", "https://a.example/a", "营收同比 +18%"),
            _source("S2", "https://b.example/b", "营收同比+18%"),
        ])
        self.assertEqual(spaced["independent_cluster_count"], 1)

    def test_tiny_identical_text_stays_separate(self):
        sources = [
            _source("S1", "https://a.example/a", "同上"),
            _source("S2", "https://b.example/b", "同上"),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["independent_cluster_count"], 2)

    def test_short_weak_similarity_does_not_cluster(self):
        sources = [
            _source("S1", "https://a.example/a", "短句甲"),
            _source("S2", "https://b.example/b", "短句乙"),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["total_independence"], 2.0)
        self.assertEqual(result["independent_cluster_count"], 2)


class TestIndependenceGate(unittest.TestCase):
    def test_syndication_warning_drops_cap_without_hard_failure(self):
        sources = [_source(f"S{i}", f"https://site{i}.example/news/{i}") for i in range(1, 6)]
        result = cluster_sources(sources)
        gates = evaluate_gates(sources, _ledger(sources), [], [], independence=result)
        ids = [w["id"] for w in gates["warnings"]]
        self.assertIn("syndication_inflated_consensus", ids)
        self.assertEqual(gates["conclusion_cap"], "medium")
        self.assertTrue(gates["passed"])
        self.assertEqual(gates["failures"], [])

    def test_independent_sources_keep_high(self):
        sources = [
            _source("S1", "https://a.example/a", SYNDICATED_TEXT),
            _source("S2", "https://b.example/b", "另一篇完全独立的财经报道，讨论就业数据与消费价格变化及其政策含义。"),
        ]
        result = cluster_sources(sources)
        gates = evaluate_gates(sources, _ledger(sources), [], [], independence=result)
        self.assertEqual(gates["conclusion_cap"], "high")
        self.assertNotIn("syndication_inflated_consensus", [w["id"] for w in gates["warnings"]])

    def test_old_four_argument_call_remains_compatible(self):
        gates = evaluate_gates([_source("S1", "https://a.example/a")], _ledger([_source("S1", "https://a.example/a")]), [], [])
        self.assertEqual(gates["conclusion_cap"], "high")

    def test_render_report_annotates_same_source(self):
        sources = [_source(f"S{i}", f"https://site{i}.example/news/{i}") for i in range(1, 6)]
        result = cluster_sources(sources)
        report = render_report("Q", "summary", "answer", sources, [], independence=result)
        self.assertIn("- [S3] source S3 — https://site3.example/news/3（同源自 [S1]，独立性 0.20）", report)


class TestIndependenceCli(unittest.TestCase):
    def test_merge_cli_exposes_independence_stats_and_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            sources = [_source(f"S{i}", f"https://site{i}.example/news/{i}") for i in range(1, 6)]
            _cli_track(tracks_dir, sources)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--question", "Q", "--pointer-only"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["stats"]["independentSourceScore"], 1.0)
            self.assertEqual(out["stats"]["independentClusters"], 1)
            self.assertIn("syndication_inflated_consensus",
                          [w["id"] for w in out["quality_gate_results"]["warnings"]])
            self.assertEqual(out["conclusion_cap"], "medium")
            self.assertTrue(Path(out["source_independence_path"]).exists())
            self.assertNotIn("source_independence", out)
            self.assertNotIn("ledger", out)

    def test_merge_cli_inline_includes_independence_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            sources = [
                _source("S1", "https://a.example/policy", SYNDICATED_TEXT),
                _source("S2", "https://b.example/weather", "南方多地迎来强降雨天气，气象部门发布暴雨橙色预警并提醒居民注意出行安全。"),
            ]
            _cli_track(tracks_dir, sources)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--question", "Q"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["stats"]["independentClusters"], 2)
            self.assertEqual(out["source_independence"]["total_independence"], 2.0)
            self.assertTrue(Path(out["source_independence_path"]).exists())


class TestSingleSourceGate(unittest.TestCase):
    """2026-12-01 复审：SKILL 承诺「单源孤证 → medium」，此前单源账本实际到 high。"""

    def test_single_source_caps_medium_via_gate(self):
        source = _source("S1", "https://a.example/only", SYNDICATED_TEXT)
        result = cluster_sources([source])
        self.assertEqual(result["total_independence"], 1.0)
        gates = evaluate_gates([source], _ledger([source]), [], [], independence=result)
        self.assertIn("syndication_inflated_consensus", [w["id"] for w in gates["warnings"]])
        self.assertEqual(gates["conclusion_cap"], "medium")
        self.assertTrue(gates["passed"])

    def test_merge_cli_single_source_caps_medium(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks_dir = Path(tmp) / "tracks"
            _cli_track(tracks_dir, [_source("S1", "https://a.example/only", SYNDICATED_TEXT)])
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "wide_research.py"), "merge",
                 "--run-dir", tmp, "--question", "Q", "--pointer-only"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["stats"]["independentSourceScore"], 1.0)
            self.assertEqual(out["conclusion_cap"], "medium")


class TestWireHeadWindow(unittest.TestCase):
    def test_wire_head_in_excerpt_is_seen_even_when_claim_is_long(self):
        """电头在 excerpt 开头、claim 在前且 ≥160 字：旧实现按合并正文前 160 字找电头，
        claim 把电头推出窗口，弱信号永远点不着。"""
        long_claim = "南方多地迎来强降雨天气，气象部门发布暴雨橙色预警。" * 8
        self.assertGreaterEqual(len(long_claim), 160)
        self.assertTrue(_has_wire_signal({"claim": long_claim, "excerpt": "据路透社消息，央行加息。"}))
        self.assertTrue(_has_wire_signal({"claim": "新华社北京1月1日电，央行加息。", "excerpt": ""}))
        # 对照：没有电头也没有转载标记 → 弱信号不亮
        self.assertFalse(_has_wire_signal({"claim": long_claim, "excerpt": SYNDICATED_TEXT}))


class TestEnglishWireHead(unittest.TestCase):
    """英文通讯社电头此前不在弱信号词表里：sim 0.75 的路透同稿只靠 0.82 的硬门槛，
    转载被算成两个独立出处，虚假共识照常到 high。"""

    BASE_EN = (
        "The central bank raised its benchmark rate by 25 basis points on Tuesday, "
        "the third consecutive increase this year, as policymakers moved to tame "
        "persistent inflation that has stayed above the target range for months."
    )

    def test_english_wire_head_with_partial_similarity_clusters(self):
        text_a = "Reuters reported: " + self.BASE_EN + " Officials said more hikes are possible."
        text_b = self.BASE_EN.replace("Tuesday", "Wednesday") + " Analysts expect the trend to continue."
        sim = query_similarity(text_a, text_b)
        # 必须落在「硬门槛以下、电头门槛以上」，证明是靠电头弱信号聚的类
        self.assertLess(sim, SIMILARITY_THRESHOLD)
        self.assertGreaterEqual(sim, WIRE_THRESHOLD)
        result = cluster_sources([
            _source("S1", "https://a.example/news", text_a),
            _source("S2", "https://b.example/news", text_b),
        ])
        self.assertEqual(result["independent_cluster_count"], 1)
        self.assertTrue(any(s["signal"] == "wire_syndication" for s in result["signals"]))

    def test_common_english_wire_heads_are_recognized(self):
        for head in ("(AP) - ", "By Reuters ", "According to Bloomberg, ", "AFP - ",
                    "(Reuters) - ", "Bloomberg reported ", "DPA reported ", "Xinhua reported ",
                    "Per AP, ", "Kyodo News reported "):
            with self.subTest(head=head):
                self.assertTrue(_has_wire_signal({"claim": head + "Rates rose on Tuesday.", "excerpt": ""}))

    def test_ordinary_english_openings_are_not_wire_heads(self):
        """电头只认「通讯社名 + 报道动词/破折号」的形态，普通正文开头不误亮。"""
        for claim in ("AP tests were cancelled.", "Approvals rose sharply.",
                      "Bloomberg terminal users saw delays.", "Apple reported record sales.",
                      "Company DPA compliance rules were updated.", "The central bank raised rates."):
            with self.subTest(claim=claim):
                self.assertFalse(_has_wire_signal({"claim": claim, "excerpt": ""}))

    def test_wire_head_alone_does_not_merge_different_articles(self):
        """电头只是弱信号：两条都带电头但正文不同 → 不得仅因电头硬并。"""
        sources = [
            _source("S1", "https://a.example/news",
                    "Reuters reported: The company posted a record quarterly profit driven by strong demand."),
            _source("S2", "https://b.example/news",
                    "Reuters reported: Lawmakers passed a new bill on data privacy after months of debate."),
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["independent_cluster_count"], 2)

    def test_repost_marker_at_tail_is_seen(self):
        """「来源：」「Originally published by」在聚合页通常落在文末，只看开头会漏。"""
        cn = "央行周二将基准利率上调25个基点，为年内第三次加息，决策者试图遏制通胀。市场普遍预计后续仍有加息空间。"
        self.assertTrue(_has_wire_signal({"claim": cn, "excerpt": "相关阅读。 来源：新华网"}))
        en = "The bank raised rates by 25 bps on Tuesday. "
        self.assertTrue(_has_wire_signal({"claim": en, "excerpt": en + " Originally published by Reuters."}))
        # 对照：开头结尾都没有标记 → 不亮
        self.assertFalse(_has_wire_signal({"claim": cn, "excerpt": "更多细节请参阅官方公告。"}))

    def test_city_date_english_wire_dateline_is_recognized(self):
        """标准英文通讯社电头「CITY, Date (Reuters) -」/「NEW YORK (AP) —」应触发弱信号。"""
        for head in (
            "LONDON, Dec 1 (Reuters) - Global chip sales rose 18%.",
            "NEW YORK (AP) — Markets rallied on Tuesday.",
            "PARIS, Jan 12 (AFP) - Talks resumed in Geneva.",
            "TOKYO (Kyodo) - The central bank held rates steady.",
        ):
            with self.subTest(head=head):
                self.assertTrue(_has_wire_signal({"claim": "", "excerpt": head}))
        # 普通括号提及机构名但不带电头破折号 → 不误亮
        self.assertFalse(_has_wire_signal({"claim": "The report cited (Reuters) in its appendix.", "excerpt": ""}))

    def test_placeholder_excerpt_does_not_collapse_independent_sources(self):
        """默认占位符 'No excerpt supplied.' 不得让不同独立来源在 exact_text 里误聚为一簇。"""
        sources = [
            {"key": "S1", "url": "https://a.example/1", "claim": "Short", "excerpt": "No excerpt supplied."},
            {"key": "S2", "url": "https://b.example/2", "claim": "Short", "excerpt": "No excerpt supplied."},
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["independent_cluster_count"], 2)

    def test_exact_text_is_case_insensitive(self):
        sources = [
            {"key": "S1", "url": "https://a.example/1", "claim": "Revenue rose 18% YoY", "excerpt": ""},
            {"key": "S2", "url": "https://b.example/2", "claim": "revenue rose 18% yoy", "excerpt": ""},
        ]
        result = cluster_sources(sources)
        self.assertEqual(result["independent_cluster_count"], 1)


if __name__ == "__main__":
    unittest.main()
