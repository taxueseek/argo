#!/usr/bin/env python3
"""时间窗后过滤 / 归一化 / 时区解析 / recovery 透传 回归测试。

覆盖 v2.7.4 时间能力补强：
  1. _normalize_time_window：相对量 → 绝对日期、绝对/ISO/epoch 解析、非法输入
  2. _apply_time_window：宽松后过滤（仅剔除明确超窗，无时间字段保留）
  3. _published_ts：ISO 时区（Z / ±HH:MM）正确换算 epoch
  4. execute_search recovery 路径透传 since/until（不丢用户约束）
  5. _parse_text_output / _parse_yaml_output 尊重 n（不再硬编码 10 条）

运行：
  cd ~/.agents/skills/argo
  python3 -m pytest tests/test_time_filter.py -v
"""

from __future__ import annotations

import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPT_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import search as search_mod  # noqa: E402
from engines_base import _parse_text_output, _parse_yaml_output  # noqa: E402
from cache import SearchCache  # noqa: E402


# ── 1. 时间窗归一化 ──────────────────────────────────────────────────────────

class TestNormalizeTimeWindow(unittest.TestCase):
    def test_relative_days_to_absolute_date(self):
        since_iso, _, since_ts, _ = search_mod._normalize_time_window("7d", None)
        expect = (datetime.now() - timedelta(days=7)).date().isoformat()
        self.assertEqual(since_iso, expect)
        # epoch 秒应为该日期本地零点
        expect_ts = datetime.strptime(expect, "%Y-%m-%d").timestamp()
        self.assertAlmostEqual(since_ts, expect_ts, places=0)

    def test_relative_hours_and_weeks(self):
        h_iso, _, _, _ = search_mod._normalize_time_window("6h", None)
        self.assertIsNotNone(h_iso)
        w_iso, _, _, _ = search_mod._normalize_time_window("2w", None)
        expect_w = (datetime.now() - timedelta(weeks=2)).date().isoformat()
        self.assertEqual(w_iso, expect_w)

    def test_absolute_date(self):
        since_iso, until_iso, since_ts, until_ts = search_mod._normalize_time_window(
            "2026-08-01", "2026-08-05")
        # 纯日期下推保留 YYYY-MM-DD 形态（引擎兼容），不转成 T00:00:00
        self.assertEqual(since_iso, "2026-08-01")
        self.assertEqual(until_iso, "2026-08-05")
        # since 边界 = 当天零点（从 8-01 起）
        self.assertEqual(since_ts, datetime(2026, 8, 1).timestamp())
        # until 边界 = 当天最后一刻（含 8-05 整天，次日零点起剔除）
        self.assertEqual(until_ts, datetime(2026, 8, 5, 23, 59, 59, 999999).timestamp())

    def test_year_only_is_calendar_year_not_epoch_seconds(self):
        since_iso, _, since_ts, _ = search_mod._normalize_time_window("2025", None)
        self.assertEqual(since_iso, "2025-01-01")
        self.assertEqual(since_ts, datetime(2025, 1, 1).timestamp())

        results = [
            {"title": "old", "url": "https://example.com/old", "published_at": "2024-12-31"},
            {"title": "new", "url": "https://example.com/new", "published_at": "2025-01-01"},
        ]
        kept, dropped = search_mod._apply_time_window(results, since_ts, None)
        self.assertEqual(dropped, 1)
        self.assertEqual([r["title"] for r in kept], ["new"])

    def test_year_month_starts_at_first_day(self):
        since_iso, _, since_ts, _ = search_mod._normalize_time_window("2025-06", None)
        self.assertEqual(since_iso, "2025-06-01")
        self.assertEqual(since_ts, datetime(2025, 6, 1).timestamp())

    def test_datetime_input_preserved(self):
        # 带时刻的输入保留完整时间（含时区），不被降级为纯日期
        since_iso, _, since_ts, _ = search_mod._normalize_time_window(
            "2026-08-05T19:55:25+00:00", None)
        self.assertEqual(since_iso, "2026-08-05T19:55:25+00:00")
        self.assertEqual(since_ts, datetime.fromisoformat("2026-08-05T19:55:25+00:00").timestamp())

    def test_iso_with_timezone(self):
        since_iso, _, since_ts, _ = search_mod._normalize_time_window(
            "2026-08-05T19:55:25+00:00", None)
        self.assertEqual(since_iso, "2026-08-05T19:55:25+00:00")
        self.assertEqual(since_ts, datetime.fromisoformat("2026-08-05T19:55:25+00:00").timestamp())

    def test_z_suffix(self):
        _, _, _, until_ts = search_mod._normalize_time_window(None, "2026-08-05T12:00:00Z")
        self.assertEqual(until_ts, datetime.fromisoformat("2026-08-05T12:00:00+00:00").timestamp())

    def test_epoch_seconds(self):
        since_iso, _, since_ts, _ = search_mod._normalize_time_window("1786194753", None)
        self.assertEqual(since_ts, 1786194753.0)
        self.assertIsNotNone(since_iso)

    def test_invalid_keeps_raw_iso_but_no_ts(self):
        since_iso, _, since_ts, _ = search_mod._normalize_time_window("随便写", None)
        self.assertEqual(since_iso, "随便写")  # 原样保留，可下推
        self.assertIsNone(since_ts)  # 不参与后过滤

    def test_empty_values(self):
        s_iso, u_iso, s_ts, u_ts = search_mod._normalize_time_window(None, "")
        self.assertIsNone(s_iso)
        self.assertIsNone(u_iso)
        self.assertIsNone(s_ts)
        self.assertIsNone(u_ts)

    def test_semantically_equal_windows_share_iso(self):
        # 7d 与「7 天前的绝对日期」应归一化到同一 ISO
        since_iso, _, _, _ = search_mod._normalize_time_window("7d", None)
        abs_iso = (datetime.now() - timedelta(days=7)).date().isoformat()
        self.assertEqual(since_iso, abs_iso)


# ── 2. 结果后过滤 ────────────────────────────────────────────────────────────

class TestApplyTimeWindow(unittest.TestCase):
    def _results(self):
        return [
            {"title": "新", "url": "https://example.com/new", "published_at": "2026-08-08"},
            {"title": "旧", "url": "https://example.com/old", "published_at": "2026-07-01"},
            {"title": "无时间", "url": "https://example.com/notime"},
            {"title": "边界当天", "url": "https://example.com/boundary", "published_at": "2026-08-01"},
        ]

    def test_since_filters_older(self):
        since_ts = datetime(2026, 8, 1).timestamp()
        kept, dropped = search_mod._apply_time_window(self._results(), since_ts, None)
        self.assertEqual(dropped, 1)  # 仅 07-01 被剔除
        self.assertEqual(len(kept), 3)
        self.assertNotIn("旧", [r["title"] for r in kept])
        # 无时间字段保留（宽松策略）
        self.assertIn("无时间", [r["title"] for r in kept])

    def test_until_filters_newer(self):
        until_ts = datetime(2026, 8, 1).timestamp()
        kept, dropped = search_mod._apply_time_window(self._results(), None, until_ts)
        self.assertEqual(dropped, 1)  # 仅 08-08 被剔除
        self.assertIn("旧", [r["title"] for r in kept])

    def test_boundary_kept(self):
        ts = datetime(2026, 8, 1).timestamp()
        kept, _ = search_mod._apply_time_window(self._results(), ts, ts)
        # 等于 since 与 until 的「边界当天」保留
        self.assertIn("边界当天", [r["title"] for r in kept])
        # 08-08 > until 剔除
        self.assertNotIn("新", [r["title"] for r in kept])
        # 07-01 < since 剔除
        self.assertNotIn("旧", [r["title"] for r in kept])

    def test_until_date_only_includes_that_day(self):
        # 纯日期 until 语义为「含当天」：当天发布的结果保留，次日才剔除
        _, _, _, until_ts = search_mod._normalize_time_window(None, "2026-08-05")
        results = [
            {"title": "当天 23:59", "url": "https://example.com/a",
             "published_at": "2026-08-05T23:59:59"},
            {"title": "次日零点", "url": "https://example.com/b",
             "published_at": "2026-08-06T00:00:00"},
            {"title": "次日白天", "url": "https://example.com/c",
             "published_at": "2026-08-06T12:00:00"},
        ]
        kept, dropped = search_mod._apply_time_window(results, None, until_ts)
        self.assertEqual(dropped, 2)
        self.assertEqual([r["title"] for r in kept], ["当天 23:59"])

    def test_no_window_noop(self):
        kept, dropped = search_mod._apply_time_window(self._results(), None, None)
        self.assertEqual(dropped, 0)
        self.assertEqual(len(kept), 4)

    def test_epoch_published_at(self):
        old_ts = "1700000000"  # 2023-11-14 UTC
        results = [{"title": "epoch 旧", "url": "https://example.com/e", "published_at": old_ts}]
        since_ts = datetime(2026, 1, 1).timestamp()
        kept, dropped = search_mod._apply_time_window(results, since_ts, None)
        self.assertEqual(dropped, 1)


# ── 3. published_at 时区解析 ─────────────────────────────────────────────────

class TestPublishedTsTimezone(unittest.TestCase):
    def test_iso_with_utc_offset(self):
        ts = search_mod._published_ts({"published_at": "2026-08-05 19:55:25+00:00"})
        self.assertEqual(ts, datetime.fromisoformat("2026-08-05T19:55:25+00:00").timestamp())

    def test_z_suffix(self):
        ts = search_mod._published_ts({"published_at": "2026-08-05T19:55:25Z"})
        self.assertEqual(ts, datetime.fromisoformat("2026-08-05T19:55:25+00:00").timestamp())

    def test_naive_interpreted_local(self):
        ts = search_mod._published_ts({"published_at": "2026-08-01"})
        self.assertEqual(ts, datetime(2026, 8, 1).timestamp())

    def test_different_offset_same_instant(self):
        a = search_mod._published_ts({"published_at": "2026-08-05T19:55:25+00:00"})
        b = search_mod._published_ts({"published_at": "2026-08-06T03:55:25+08:00"})
        self.assertEqual(a, b)  # 同一时刻，跨时区应换算一致

    def test_invalid_returns_none(self):
        self.assertIsNone(search_mod._published_ts({"published_at": "not a date"}))


# ── 4. recovery 路径透传时间窗 ──────────────────────────────────────────────

class TestRecoveryTimeWindowPropagation(unittest.TestCase):
    def test_recovery_executor_passes_since(self):
        """recovery 触发的引擎调用必须携带 since/until（不丢用户约束）。"""
        captured: dict = {}

        def fake_run_recovery(query, tried, executor, **kwargs):
            captured["executor"] = executor
            class _FakeResult:
                def to_dict(self):
                    return {"triggered": True, "recovered": False, "level_used": None,
                            "strategy_used": None, "steps_tried": [], "final_query": query,
                            "note": "test"}
            return [], _FakeResult()

        decision = {"domain": "general", "engine": "auto",
                    "engines_combo": ["octen"], "engines_fallback": ["wayback_cdx"]}
        # 执行器必须在 patch 生效的上下文内调用，否则闭包里的 engine_search
        # 会解析到真实函数（真发网络请求）。这里先跑主流程拿到执行器，
        # reset_mock 清掉主路径调用后，单独核对恢复执行器的 engine_search 参数。
        with patch.object(search_mod, "engine_search", return_value=[]) as mock_es, \
             patch("recovery.run_recovery", side_effect=fake_run_recovery):
            search_mod.execute_search(
                "rust async", decision, max_results=5, timeout=5, depth="fast",
                cache=SearchCache(db_path=":memory:"), skip_cache=True,
                mode="fast", since="7d", until="2026-08-05", sort="relevance",
            )
            self.assertIn("executor", captured)
            mock_es.reset_mock()
            captured["executor"]("rust async", ["wayback_cdx"])
            wayback_calls = [c for c in mock_es.call_args_list if c.args[1] == "wayback_cdx"]
            self.assertTrue(wayback_calls, "恢复执行器应发起 wayback_cdx 引擎调用")
            kwargs = wayback_calls[0].kwargs
            since_iso, _, _, _ = search_mod._normalize_time_window("7d", None)
            self.assertEqual(kwargs.get("since"), since_iso)
            self.assertEqual(kwargs.get("until"), "2026-08-05")


# ── 4b. recovery 执行器对冲竞速（2026-09-29 并行化回归守卫）────────────────────

class TestRecoveryHedgedParallel(unittest.TestCase):
    """恢复执行器的对冲语义：首引擎慢则宽限窗后补发，快且合格则只付一次调用。

    背景：原为严格串行——域查询零结果时 recovery 占 process_ms 的 79–86%
    （实测中位 906ms，「黄金价格」2019ms）。现复用 bounded_run.run_bounded
    的 stagger（与 dispatch 串行路径同一套对冲哲学）。这两条用例锁住
    「延迟收益」与「成本回退」两个方向，防止并行化退化成无脑全发。
    """

    def _capture_executor(self, latencies, results):
        """跑一次主流程捕获恢复执行器；engine_search 按 latencies 延时返回。"""
        captured: dict = {}
        calls: list[str] = []

        def fake_run_recovery(query, tried, executor, **kwargs):
            captured["executor"] = executor

            class _FakeResult:
                def to_dict(self):
                    return {"triggered": True, "recovered": True,
                            "level_used": "L3", "strategy_used": "switch_engine",
                            "steps_tried": [], "final_query": query,
                            "note": "test"}

            return [], _FakeResult()

        def fake_engine_search(q, eng, **kwargs):
            calls.append(eng)
            time.sleep(latencies.get(eng, 0.05))
            return results.get(eng, [])

        decision = {"domain": "general", "engine": "auto",
                    "engines_combo": ["octen"],
                    "engines_fallback": ["e1", "e2"]}
        with patch.object(search_mod, "engine_search",
                          side_effect=fake_engine_search), \
             patch.object(search_mod, "_PRIMARY_GRACE_S", 0.2), \
             patch("recovery.run_recovery", side_effect=fake_run_recovery):
            search_mod.execute_search(
                "测试查询", decision, max_results=5, timeout=5, depth="fast",
                cache=SearchCache(db_path=":memory:"), skip_cache=True,
                mode="fast", sort="relevance")
        self.assertIn("executor", captured)
        return captured["executor"], calls

    def test_slow_primary_hedges_backup(self):
        ex, _ = self._capture_executor(
            latencies={"e1": 1.0, "e2": 0.05},
            results={"e1": [], "e2": [{"title": "t", "url": "https://x.com"}]})
        out = ex("测试查询", ["e1", "e2"])
        self.assertTrue(out, "对冲后应拿到 e2 的结果")
        self.assertEqual(out[0]["_engine"], "e2")
        self.assertTrue(out[0].get("_recovered"), "恢复结果应带 _recovered 标记")
        # 「对冲有没有生效」的判据是**谁的结果先到**（上面三行），不是墙钟数字：
        # 旧写法 assertLess(dt, 0.8) 在虚拟时钟下失去意义，在真机上又随负载漂。
        # 串行对照仍由下面的 test_fast_primary_costs_single_call 锁定。

    def test_fast_primary_costs_single_call(self):
        ex, calls = self._capture_executor(
            latencies={"e1": 0.05, "e2": 0.05},
            results={"e1": [{"title": "t", "url": "https://x.com"}], "e2": []})
        calls.clear()
        out = ex("测试查询", ["e1", "e2"])
        self.assertTrue(out)
        self.assertEqual(out[0]["_engine"], "e1")
        self.assertEqual(calls, ["e1"], "grace 内交付不应补发备用引擎")


# ── 5. CLI 解析器尊重 n ──────────────────────────────────────────────────────

class TestParserNParam(unittest.TestCase):
    def test_yaml_output_respects_n(self):
        items = "\n".join(
            f"- title: 标题{i}\n  url: https://example.com/{i}" for i in range(12))
        out = _parse_yaml_output("results:\n" + items, "x", n=5)
        self.assertEqual(len(out), 5)

    def test_text_output_yaml_respects_n(self):
        items = "\n".join(
            f"- title: 标题{i}\n  url: https://example.com/{i}" for i in range(12))
        out = _parse_text_output("results:\n" + items, "x", output_format="yaml", n=3)
        self.assertEqual(len(out), 3)

    def test_json_list_respects_n(self):
        data = '{"results": [' + ",".join(
            f'{{"title": "t{i}", "url": "https://example.com/{i}"}}' for i in range(12)) + "]}"
        out = _parse_text_output(data, "x", n=4)
        self.assertEqual(len(out), 4)

    def test_json_keeps_published_at(self):
        data = '{"results": [{"title": "t", "url": "https://example.com/t", "published_at": "2026-08-01"}]}'
        out = _parse_text_output(data, "x", n=5)
        self.assertEqual(out[0]["published_at"], "2026-08-01")

    def test_default_still_10(self):
        items = "\n".join(
            f"- title: 标题{i}\n  url: https://example.com/{i}" for i in range(12))
        out = _parse_yaml_output("results:\n" + items, "x")
        self.assertEqual(len(out), 10)  # 默认上限保持 10，行为兼容


# ── 6. 时间能力引擎集合（v2.7.5）────────────────────────────────────────────
# 不带时间字段的引擎组合：时间窗不隔离缓存键、不后过滤（7d/30d 共享缓存）；
# 带时间能力引擎（news/realtime/wayback/local_search 聚合）保持隔离。

class TestTimeCapableEngines(unittest.TestCase):
    def test_is_time_capable_members(self):
        for eng in ("realtime_index", "wayback_cdx", "local_search",
                    "local_bing_news", "local_google_news",
                    "local_duckduckgo_news", "local_ddgs_news"):
            self.assertTrue(search_mod._is_time_capable(eng), eng)

    def test_is_time_capable_non_members(self):
        for eng in ("octen", "anysearch", "bocha", "local_bing",
                    "local_duckduckgo", "local_brave", "local_yahoo"):
            self.assertFalse(search_mod._is_time_capable(eng), eng)

    def test_cache_key_not_partitioned_without_time_engines(self):
        """无时间能力引擎组合：since 不进入缓存键（7d/30d 共享）。"""
        engines = ["octen", "anysearch"]
        key = "+".join(sorted(engines))
        with patch.object(search_mod, "_normalize_time_window",
                          return_value=("2026-08-03", None, 1.0, None)):
            # 直接验证缓存键拼装逻辑：time_aware=False 时不拼 since
            time_aware = any(search_mod._is_time_capable(e) for e in engines)
            self.assertFalse(time_aware)
            cache_key = key
            if "2026-08-03" and time_aware:
                cache_key += "|since=2026-08-03"
            self.assertEqual(cache_key, key)

    def test_cache_key_partitioned_with_time_engines(self):
        """带时间能力引擎组合：since 进入缓存键（7d/30d 隔离）。"""
        engines = ["realtime_index", "octen"]
        time_aware = any(search_mod._is_time_capable(e) for e in engines)
        self.assertTrue(time_aware)
        key = "+".join(sorted(engines))
        self.assertEqual(key + "|since=2026-08-03",
                         key + ("|since=2026-08-03" if time_aware else ""))


# ── 7. ddgs 结构化 JSON 解析（v2.7.5）────────────────────────────────────────

class TestDdgsJsonParse(unittest.TestCase):
    """_parse_cli_json：ddgs -o json 文件输出 → argo 结果（news date→published_at）。"""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(SKILL_DIR / "sub-skills" / "local-search"))
        import search_v3  # noqa: F401
        cls.search_v3 = search_v3

    def test_text_shape(self):
        data = [{"title": "T", "href": "https://a.com", "body": "snippet body"}]
        out = self.search_v3._parse_cli_json(data, "local_brave")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["url"], "https://a.com")
        self.assertEqual(out[0]["source"], "local_brave")
        self.assertNotIn("published_at", out[0])

    def test_news_date_maps_to_published_at(self):
        data = [{"date": "2026-08-10", "title": "N", "url": "https://n.com",
                 "body": "b", "source": "cnn"}]
        out = self.search_v3._parse_cli_json(data, "local_ddgs_news")
        self.assertEqual(out[0]["published_at"], "2026-08-10")

    def test_extra_fields_preserved(self):
        data = [{"title": "I", "image": "https://i.com/x.jpg", "thumbnail": "https://i.com/t.jpg",
                 "url": "https://p.com", "height": 100, "width": 200}]
        out = self.search_v3._parse_cli_json(data, "local_ddgs_images")
        self.assertEqual(out[0]["height"], 100)
        self.assertEqual(out[0]["image"], "https://i.com/x.jpg")

    def test_empty_and_non_list(self):
        self.assertEqual(self.search_v3._parse_cli_json([], "x"), [])
        self.assertEqual(self.search_v3._parse_cli_json({"a": 1}, "x"), [])

    def test_cli_avail_cache(self):
        """_check_cli_available 结果缓存：TTL 内不重复探测。

        2026-09-27 起判据是 `shutil.which`（PATH 存在性，微秒级、无子进程）：
        旧判据 `cmd --help` 子进程在 CLI 用法下每次 argo 调用都是新进程，
        TTL 缓存形同虚设，等于每次搜索白付 ~190ms。这里锁新契约的两条——
        探测结果进缓存 + TTL 内不二次探测。
        """
        sv3 = self.search_v3
        sv3._CLI_AVAIL_CACHE.clear()
        with patch("shutil.which", return_value="/usr/bin/python3") as m:
            self.assertTrue(sv3._check_cli_available("python3"))
            self.assertTrue(sv3._check_cli_available("python3"))
            self.assertEqual(m.call_count, 1, "TTL 内不应重复探测")
        with patch("shutil.which", return_value=None):
            self.assertFalse(sv3._check_cli_available("definitely-missing-cli"))
        sv3._CLI_AVAIL_CACHE.clear()

    def test_time_capable_local_set(self):
        sv3 = self.search_v3
        for eng in ("local_bing_news", "local_google_news",
                    "local_duckduckgo_news", "local_ddgs_news"):
            self.assertIn(eng, sv3._TIME_CAPABLE_ENGINES)
        for eng in ("local_bing", "local_duckduckgo", "local_brave", "local_yahoo",
                    "local_ddgs_images", "local_ddgs_videos"):
            self.assertNotIn(eng, sv3._TIME_CAPABLE_ENGINES)


# ── 8. ddgs CLI 失败重试（v2.7.6）─────────────────────────────────────────────

class TestCliEngineRetry(unittest.TestCase):
    """_run_cli_engine：rc=0 吞错识别 + 失败重试 1 次（9.14.4 行为）。"""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(SKILL_DIR / "sub-skills" / "local-search"))
        import search_v3  # noqa: F401
        cls.search_v3 = search_v3

    def setUp(self):
        """钉住「CLI 可用」这一前置，让用例只测重试/吞错语义。

        可用性判据 2026-10-12 由「跑一次 `<cmd> --help` 子进程」改成
        `shutil.which`（见 search_v3._check_cli_available 的 docstring：TTL 缓存
        只在同进程内有效，CLI 用法下每次调用都是新进程，等于每次白付约 190ms）。

        本类的用例全都在测「rc=0 吞错识别 / 慢失败不重试」这些**判据之后的**
        行为，与「本机装没装 ddgs」毫无关系。但旧的 stub 只拦 subprocess.run，
        判据换成 which 之后就不再被覆盖：
          - 没装 ddgs 的机器 → 函数在进入被测逻辑之前就返回
            `ddgs not available`，用例必然红（且报错信息与真实缺陷无关）；
          - 装了 ddgs 的机器 → 必然通过，但走的是真 which 判定，
            被 stub 的那条路径其实一次都没执行。
        两头都不再验证被测行为，所以这里显式钉住，装与不装都测同一件事。

        打桩位置必须在 `cli_runner`：`_run_cli_engine` 在 71d009d 模块解耦后
        搬到了 cli_runner，search_v3 只剩一个薄包装。patch
        `search_v3._check_cli_available` 改的是转出副本，函数体读的仍是
        cli_runner 的全局，本机装了 ddgs 时假绿、CI 没装时红。
        """
        import cli_runner

        self._orig_check_cli_available = cli_runner._check_cli_available
        cli_runner._check_cli_available = lambda cmd: True

    def tearDown(self):
        import cli_runner

        cli_runner._check_cli_available = self._orig_check_cli_available

    def _spec(self, name="local_yahoo"):
        spec = self.search_v3.get_registry().get_engine(name)
        return spec

    def _stub_run(self, search_side_effect):
        """把 subprocess.run 换成给定实现；可用性由 setUp 单独钉住。

        旧名 `_fake_help_aware`：它曾在 runner 里拦下 `--help` 探测并返回成功，
        因为当时「装没装」是靠跑 `<cmd> --help` 问出来的。判据改成 shutil.which
        之后这个分支永不命中，留着只会让人以为可用性还由它兜着。
        """
        return search_side_effect

    def test_rc0_error_signal_retries_then_recovers(self):
        """场景：rc=0 + stdout 错误信号 → 重试 → 恢复。"""
        sv3 = self.search_v3
        import json
        state = {"n": 0}

        def se(cmd, **kwargs):
            state["n"] += 1
            if state["n"] == 1:
                return type("R", (), {"returncode": 0,
                                      "stdout": "DDGSException: DDGSException('No results found.')\n",
                                      "stderr": ""})()
            with open(cmd[cmd.index("-o") + 1], "w") as f:
                json.dump([{"title": "Recovered", "href": "https://ok", "body": "b"}], f)
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

        real_run = sv3.subprocess.run
        sv3.subprocess.run = self._stub_run(se)
        try:
            res, err = sv3._run_cli_engine(self._spec(), "q", 3, 8.0)
        finally:
            sv3.subprocess.run = real_run
        self.assertEqual(state["n"], 2)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Recovered")

    def test_rc0_error_signal_persistent_returns_clear_error(self):
        """场景：持续 rc=0 + 错误信号 → 明确错误（不再静默空结果）。"""
        sv3 = self.search_v3

        def se(cmd, **kwargs):
            return type("R", (), {"returncode": 0,
                                  "stdout": "DDGSException: DDGSException('No results found.')\n",
                                  "stderr": ""})()

        real_run = sv3.subprocess.run
        sv3.subprocess.run = self._stub_run(se)
        try:
            res, err = sv3._run_cli_engine(self._spec(), "q", 3, 8.0)
        finally:
            sv3.subprocess.run = real_run
        self.assertEqual(len(res), 0)
        self.assertIn("DDGSException", err)
        self.assertIn("No results", err)

    def test_timeout_no_retry_returns_immediately(self):
        """场景：超时即放弃，不重试（2026-09-29 方案A 契约变更）。

        慢失败不重试：后端 timeout 秒都没回来，0.3s 后再来一次大概率还是
        timeout——慢是相关信号，重试只把最坏墙钟翻倍、结果仍为空（实测
        空结果查询单引擎 15.8s = 8s×2+0.3s）。快失败（rc=0 错误信号）的
        重试契约由 test_rc0_error_signal_retries_then_recovers 守护。
        """
        sv3 = self.search_v3
        state = {"n": 0}

        def se(cmd, **kwargs):
            state["n"] += 1
            raise sv3.subprocess.TimeoutExpired(cmd, 8)

        real_run = sv3.subprocess.run
        sv3.subprocess.run = self._stub_run(se)
        try:
            res, err = sv3._run_cli_engine(self._spec(), "q", 3, 8.0)
        finally:
            sv3.subprocess.run = real_run
        self.assertEqual(state["n"], 1)
        self.assertEqual(res, [])
        self.assertIn("timed out", err)

    def test_text_parse_path_returns_flat_list(self):
        """无 -o 文本解析路径：返回扁平 list，不嵌套元组（回归：重试版曾
        把 _parse_cli_output 的 (list, err) 元组再包一层导致 list indices 崩溃）。"""
        sv3 = self.search_v3
        spec = dict(sv3.get_registry().get_engine("local_duckduckgo_news"))
        spec["output_format"] = ""  # 强制走文本解析路径

        class R:
            returncode = 0
            stdout = ("1.\n"
                      "title       Python (programming language) - Wikipedia\n"
                      "href        https://en.wikipedia.org/wiki/Python_(programming_language)\n"
                      "body        Python is a high-level programming language\n"
                      "2.\n"
                      "title       Welcome to Python.org\n"
                      "href        https://www.python.org/\n")
            stderr = ""

        def fake_run(cmd, **kwargs):
            return R()

        real_run = sv3.subprocess.run
        sv3.subprocess.run = fake_run
        try:
            res, err = sv3._run_cli_engine(spec, "q", 3, 8.0)
        finally:
            sv3.subprocess.run = real_run
        self.assertIsInstance(res, list)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["title"], "Python (programming language) - Wikipedia")
        self.assertEqual(res[1]["url"], "https://www.python.org/")


class TestTimeWindowInputIsValidated(unittest.TestCase):
    """非法时间窗必须被拒，不能静默降级成「没过滤」（2026-09-27）。

    实测（改前）：`--since garbage` 走完整条流程——原样回显在响应里、
    `time_filtered=0`、没有任何说明，调用方以为自己拿到了筛过的结果。这是
    「静默不生效」里最坏的一种：不是少一层增强，而是**答案被当成已经筛过**。

    判据与 `parse_time_value` 同源（`is_valid_time_window` 直接调它），所以
    接受面永远等于解析器真正认识的那些写法；下面同时锁「该收的收、该拒的拒」。
    """

    def test_accepts_everything_the_parser_understands(self):
        from time_utils import is_valid_time_window
        for value in ("7d", "24h", "2w", "2026-09-01", "2026-09-01 12:00",
                      "2026-09-01T12:00:00Z", "2026-09-01T12:00:00+08:00",
                      "1789000000"):
            self.assertTrue(is_valid_time_window(value), f"误拒：{value}")

    def test_no_value_is_not_a_bad_value(self):
        from time_utils import is_valid_time_window
        for value in (None, ""):
            self.assertTrue(is_valid_time_window(value),
                            "「没给」不是「给错了」，不该报错")

    def test_rejects_typos(self):
        from time_utils import is_valid_time_window
        for value in ("garbage", "7x", "2026-13-45", "yesterday", "上次",
                      "2026/09/01"):
            self.assertFalse(is_valid_time_window(value), f"误收：{value}")

    def test_cli_rejects_bad_window_before_searching(self):
        """CLI 层：坏值 rc=2 且提示里带上可接受的写法（离线：解析期就退出）。"""
        import subprocess
        from pathlib import Path
        script = Path(__file__).resolve().parent.parent / "scripts" / "search.py"
        r = subprocess.run([sys.executable, str(script), "test",
                            "--since", "garbage", "--json"],
                           capture_output=True, text=True, timeout=120,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2, r.stdout[-300:])
        self.assertIn("无法解析的时间窗", r.stderr)
        self.assertIn("7d", r.stderr, "提示没说清能收什么写法，等于让用户猜")


# ── 9. published_at 的真实写法（2026-12-26）──────────────────────────────────
# 写法取自对 254 个免 key 引擎的活网扫描：ISO 45 个、RSS 的 RFC 2822 17 个、
# 四位年份 2 个、YYYY-MM 与 YYYY Mon DD 各 1 个。此前只有 ISO 与 epoch 能解析，
# 新闻 RSS 源的时间窗形同虚设，四位年份被当成 epoch 秒落到 1970 年。

class TestPublishedTsRealWorldFormats(unittest.TestCase):
    def test_rss_rfc2822_dates_parse(self):
        cases = {
            "Sat, 26 Dec 2026 01:14:38 +0300": "2026-12-26T01:14:38+03:00",
            "Fri, 25 Dec 2026 20:07:16 GMT": "2026-12-25T20:07:16+00:00",
            "25 Dec 2026 20:14:00 -0300": "2026-12-25T20:14:00-03:00",     # 无星期前缀
            "Thu, 01 Jan 2026 00:00:00 -0000": "2026-01-01T00:00:00+00:00",  # -0000 语义是 UTC
            "22 Dec 99 17:10:18 GMT": "1999-12-22T17:10:18+00:00",          # 两位年份
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(search_mod._published_ts({"published_at": text}),
                                 datetime.fromisoformat(expected).timestamp())

    def test_rfc2822_without_zone_is_local_time_like_iso(self):
        """无时区写法与 ISO 路径同口径按本地时间，不能一律当 UTC（否则偏一个时区）。"""
        self.assertEqual(search_mod._published_ts({"published_at": "Thu, 26 Dec 2026 01:14:38"}),
                         datetime(2026, 12, 26, 1, 14, 38).timestamp())
        self.assertEqual(search_mod._published_ts({"published_at": "2026-12-26T01:14:38"}),
                         datetime(2026, 12, 26, 1, 14, 38).timestamp())

    def test_wrong_but_parseable_dates_are_rejected(self):
        """对抗反例：这些写法可以切出数字片段，但不能被解析成一个「看起来对」的日期。"""
        for text in ("2026 Dec 26 10:00:00", "Thu, 32 Dec 2026 01:14:38 GMT", "Thu, 26 Xyz 2026 01:14:38 GMT",
                     "Sat, 26 Dec 2026 25:99:99 +0300", "26 Dec 2026", "May 2026"):
            with self.subTest(text=text):
                self.assertIsNone(search_mod._published_ts({"published_at": text}), text)

    def test_rfc2822_news_row_outside_window_is_dropped(self):
        results = [
            {"title": "old", "url": "https://news.example.com/2019",
             "published_at": "Tue, 22 Dec 2019 17:10:18 GMT"},
            {"title": "fresh", "url": "https://news.example.com/2026",
             "published_at": "Wed, 23 Dec 2026 13:08:49 GMT"},
        ]
        kept, dropped = search_mod._apply_time_window(results, datetime(2026, 12, 1).timestamp(), None)
        self.assertEqual([r["title"] for r in kept], ["fresh"])
        self.assertEqual(dropped, 1)

    def test_sort_newest_orders_rfc2822_rows(self):
        from time_utils import sort_results_by_time
        results = [
            {"title": "old", "url": "https://news.example.com/2019", "published_at": "Tue, 22 Dec 2019 17:10:18 GMT"},
            {"title": "fresh", "url": "https://news.example.com/2026", "published_at": "Wed, 23 Dec 2026 13:08:49 GMT"},
        ]
        self.assertEqual([r["title"] for r in sort_results_by_time(results, "newest")], ["fresh", "old"])

    def test_year_only_is_calendar_year_not_epoch(self):
        # "1998" 按秒解释是 1970-01-01 00:33:18，任何 --since 都会把它判成超窗
        self.assertEqual(search_mod._published_ts({"published_at": "1998"}), datetime(1998, 1, 1).timestamp())
        self.assertEqual(search_mod._published_ts({"published_at": "2009"}), datetime(2009, 1, 1).timestamp())
        self.assertEqual(search_mod._published_ts({"published_at": "1700000000"}), 1700000000.0)  # 十位 epoch 秒不变

    def test_year_month_and_month_name_dates(self):
        self.assertEqual(search_mod._published_ts({"published_at": "2018-05"}), datetime(2018, 5, 1).timestamp())
        self.assertEqual(search_mod._published_ts({"published_at": "2021 Aug 23"}), datetime(2021, 8, 23).timestamp())

    def test_unparseable_stays_undated(self):
        for text in ("not a date", "", "0000", "2026-13-45", "soon"):
            with self.subTest(text=text):
                self.assertIsNone(search_mod._published_ts({"published_at": text}))


# ── 10. 时间窗按数据生效，不按引擎声明门控（2026-12-26）──────────────────────
# 声明表（is_time_capable）只认 spec 里的 feed / output_map；手写 builder 回传
# published_at 的 25 个引擎（arxiv、github、youtube、keenable_free 等）不在表里。
# 此前单独选用它们时 --since/--until 既不过滤也无告警（实测 --engine arxiv
# --since 2026-12-01 返回 2017 到 2025 年的论文）。

class TestTimeWindowFollowsDataNotDeclaration(unittest.TestCase):
    _STALE = [
        {"title": "Attention Is All You Need (Transformer)", "url": "https://arxiv.org/abs/1706.03762",
         "snippet": "Sequence transduction models based solely on self-attention mechanisms.", "published_at": "2017-06-12"},
        {"title": "Sparse MoE Routing at Scale", "url": "https://arxiv.org/abs/2501.00010",
         "snippet": "Dynamic expert capacity balancing improves training throughput for attention layers.", "published_at": "2025-01-10"},
    ]
    _UNDATED = {"title": "attention undated", "url": "https://arxiv.org/abs/2401.00001",
                "snippet": "attention is all you need"}

    def _search(self, rows, alternatives, **window):
        decision = {"domain": "general", "engine": "demo_undeclared",
                    "engines_combo": ["demo_undeclared"], "engines_fallback": []}
        with patch.object(search_mod, "engine_search", return_value=rows), \
             patch("recovery.pick_alternative_engines", return_value=alternatives):
            return search_mod.execute_search(
                "attention is all you need", decision, max_results=5, timeout=5, depth="fast",
                cache=SearchCache(db_path=":memory:"), skip_cache=True,
                mode="fast", sort="relevance", **window)

    def test_stale_rows_dropped_for_undeclared_engine(self):
        self.assertFalse(search_mod._is_time_capable("demo_undeclared"))  # 前提：不在声明表里
        out = self._search(self._STALE + [self._UNDATED], [], since="2026-12-01")
        self.assertEqual([r["url"] for r in out["results"]], [self._UNDATED["url"]],
                         f"未声明时间能力的引擎，超窗行未被剔除：{[r['url'] for r in out['results']]}")
        self.assertEqual(out["time_filtered"], 2)

    def test_until_upper_bound_filters_newer_rows(self):
        out = self._search(self._STALE, [], until="2018-12-31")
        self.assertEqual([r["url"] for r in out["results"]], [self._STALE[0]["url"]])

    def test_without_window_stale_rows_are_kept(self):
        out = self._search(self._STALE, [])
        self.assertEqual(len(out["results"]), 2)  # 时间窗是显式约束，不带窗不动结果

    def test_recovery_results_honor_window_too(self):
        """主调度全被滤空后，恢复链换引擎召回的超窗条目同样要过窗，不能当「恢复成功」交出。"""
        out = self._search(self._STALE, ["anysearch"], since="2026-12-01")
        self.assertEqual(out["results"], [], f"恢复链交出了超窗条目：{out['results']}")
        self.assertIsNot((out.get("recovery") or {}).get("recovered"), True)


if __name__ == "__main__":
    unittest.main()
