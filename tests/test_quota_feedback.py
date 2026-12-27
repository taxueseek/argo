#!/usr/bin/env python3
"""配额自愈完整链路回归（F7，2026-08-29）。

设计目标（用户场景）：引擎远端配额耗尽（如 byted 10406 Free quota exhausted）
→ 执行层自动标记 → 路由组合层全模式排除、备用源自然接管 → 周期边界惰性
自愈自动恢复；提前恢复（充值）走 `python3 scripts/quota.py reset <engine>`。
全程零人工改配置——配额像 AI 模型订阅额度一样「恢复了就能访问」。
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPT_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import pytest  # noqa: E402

from quota import QuotaManager  # noqa: E402
import route_combo as route_combo_mod  # noqa: E402
import route as route_mod  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_quota_state(tmp_path, monkeypatch):
    """每个用例独占 quota.json 与全局单例：mark_remote_exhausted 会写盘，
    而 _get_engines_combo 内部 quota_state(None) 会懒创建 quota._manager 并读到
    刚写入的标记；不重置单例的话，fixture 结束后单例仍带着 byted 硬降级，
    把后续路由用例（test_route_research_fixes）串红。"""
    import quota as _quota_mod
    monkeypatch.setattr(_quota_mod, "QUOTA_STATE_PATH", tmp_path / "quota.json", raising=False)
    monkeypatch.setattr(_quota_mod, "_manager", None, raising=False)


def _fresh_manager() -> QuotaManager:
    """不写入文件的 QuotaManager（隔离真实 quota.json 状态与热读监视器）。"""
    mgr = QuotaManager()
    mgr._state = {}
    mgr._profiles_hot = None  # 屏蔽热读：真实 quota.json 不得污染测试态
    mgr._state_hot = None
    return mgr


class _FakeClock:
    """受控时钟：mark 的连续窗口判定读 quota.time.time()，补丁它即可确定性推进。"""

    def __init__(self, start: float) -> None:
        self.t = float(start)

    def time(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


class TestRemoteQuotaStateMachine(unittest.TestCase):
    """标记 / 排除 / 周期自愈 / 提前恢复。"""

    def setUp(self):
        # mark 走 _mutate_locked 每次从盘上重读状态：隔离目录里的 quota.json
        # 跨用例存活，余额类退避的旁路键（_balance_streak）会串用例。
        # 每个用例开始前清盘，保证阶梯从 streak=1 起步。
        import quota as _quota_mod
        Path(_quota_mod._state_path()).unlink(missing_ok=True)

    def test_mark_exclude_heal_cycle(self):
        mgr = _fresh_manager()
        mgr.mark_remote_exhausted("byted", reason="10406: Free quota exhausted")
        self.assertTrue(mgr.is_remote_exhausted("byted"))
        self.assertTrue(mgr.is_hard_down("byted"))
        self.assertFalse(mgr.is_available("byted", mode="auto"))
        self.assertFalse(mgr.is_available("byted", mode="fast"))
        mark = mgr._state["byted"]["remote_exhausted"]
        self.assertIn("Free quota", mark["reason"])
        self.assertIsNotNone(mgr.get_stats().get("byted", {}).get(
            "remote_exhausted_until"))
        # 周期边界已过 → 惰性自愈，引擎自动回归
        mgr._state["byted"]["remote_exhausted"]["until"] = time.time() - 1
        self.assertFalse(mgr.is_remote_exhausted("byted"))
        self.assertFalse(mgr.is_hard_down("byted"))
        self.assertTrue(mgr.is_available("byted", mode="auto"))

    def test_unknown_engine_defaults_to_day(self):
        mgr = _fresh_manager()
        mgr.mark_remote_exhausted("some_new_engine")
        until = mgr._state["some_new_engine"]["remote_exhausted"]["until"]
        self.assertTrue(86300 <= until - time.time() <= 86500,
                        "未知周期按 24h 保守处理")

    def test_clear_for_early_recovery(self):
        mgr = _fresh_manager()
        mgr.mark_remote_exhausted("byted", reason="quota")
        self.assertTrue(mgr.clear_remote_exhausted("byted"))
        self.assertFalse(mgr.is_remote_exhausted("byted"))
        self.assertFalse(mgr.clear_remote_exhausted("byted"), "重复清除返回 False")

    def test_balance_cooldown_escalates_on_consecutive_marks(self):
        """余额类连续失败逐级退避：1h→2h→4h（2026-11-28）。

        固定 1h 冷却下欠费源每小时到期再烧一次 403（bocha 14 天 14/14 全败）。
        连续窗口 = 上档冷却的 2 倍。写路径每次从盘上重读状态（跨进程安全），
        故用受控时钟推进时间模拟「到期后再探测再失败」，不手改内存态。
        """
        mgr = _fresh_manager()
        reason = "You do not have enough money or package quota"
        clock = _FakeClock(1_000_000.0)
        with patch("quota.time", clock):
            mgr.mark_remote_exhausted("bocha", reason=reason, category="quota_exhausted")
            mark = mgr._state["bocha"]["remote_exhausted"]
            self.assertAlmostEqual(mark["until"] - mark["marked_at"], 3600, delta=2)
            self.assertEqual(mgr._state["bocha"]["_balance_streak"], 1)

            clock.advance(3601)  # 到期后例行探测再失败（窗口 2×1h 内）
            mgr.mark_remote_exhausted("bocha", reason=reason, category="quota_exhausted")
            mark = mgr._state["bocha"]["remote_exhausted"]
            self.assertAlmostEqual(mark["until"] - mark["marked_at"], 7200, delta=2)

            clock.advance(7201)
            mgr.mark_remote_exhausted("bocha", reason=reason, category="quota_exhausted")
            mark = mgr._state["bocha"]["remote_exhausted"]
            self.assertAlmostEqual(mark["until"] - mark["marked_at"], 14400, delta=2)

    def test_balance_cooldown_ladder_reaches_7d_cap(self):
        """阶梯逐级翻倍到 7d 封顶：1h→2h→4h→8h→16h→32h→64h→128h→168h（7d，不再更高）。"""
        mgr = _fresh_manager()
        reason = "402 insufficient balance"
        cap = 7 * 86400
        ladder = [3600, 7200, 14400, 28800, 57600, 115200, 230400, 460800, cap, cap]
        clock = _FakeClock(1_000_000.0)
        with patch("quota.time", clock):
            prev = 0
            for expected in ladder:
                if prev:
                    clock.advance(prev + 1)  # 上档到期后例行探测再失败（窗口内）
                mgr.mark_remote_exhausted("bocha", reason=reason, category="quota_exhausted")
                mark = mgr._state["bocha"]["remote_exhausted"]
                self.assertAlmostEqual(mark["until"] - mark["marked_at"], expected, delta=2)
                prev = expected

    def test_balance_cooldown_window_reset(self):
        """连续窗口外（如中间恢复过、隔天再失败）重新起步，不带旧档。"""
        mgr = _fresh_manager()
        reason = "402 insufficient balance"
        clock = _FakeClock(1_000_000.0)
        with patch("quota.time", clock):
            mgr.mark_remote_exhausted("bocha", reason=reason, category="quota_exhausted")
            self.assertEqual(mgr._state["bocha"]["_balance_streak"], 1)
            clock.advance(2 * 86400)  # 远超窗口：引擎多日未被路由到
            mgr.mark_remote_exhausted("bocha", reason=reason, category="quota_exhausted")
            self.assertEqual(mgr._state["bocha"]["_balance_streak"], 1)
            mark = mgr._state["bocha"]["remote_exhausted"]
            self.assertAlmostEqual(mark["until"] - mark["marked_at"], 3600, delta=2)

    def test_quota_reset_clears_balance_streak(self):
        """quota reset 语义是从头再来：退避计数一并清零。"""
        mgr = _fresh_manager()
        mgr.mark_remote_exhausted("bocha", reason="insufficient balance",
                                  category="quota_exhausted")
        self.assertEqual(mgr._state["bocha"]["_balance_streak"], 1)
        self.assertTrue(mgr.clear_remote_exhausted("bocha"))
        self.assertNotIn("_balance_streak", mgr._state["bocha"])
        self.assertNotIn("_balance_marked_at", mgr._state["bocha"])
        # reset 后再次失败从 1h 起步，不跳档
        mgr.mark_remote_exhausted("bocha", reason="insufficient balance",
                                  category="quota_exhausted")
        mark = mgr._state["bocha"]["remote_exhausted"]
        self.assertAlmostEqual(mark["until"] - mark["marked_at"], 3600, delta=2)

    def test_healthy_engine_not_flagged(self):
        mgr = _fresh_manager()
        self.assertFalse(mgr.is_remote_exhausted("byted"))
        self.assertFalse(mgr.is_hard_down("byted"))

    def test_balance_error_cooldown_covers_real_bocha_wording(self):
        """回退测试：bocha 真实 403 文案必须按 1h 余额冷却，不是 24h。

        旧词表写的是 "not enough money"，而 bocha 实际返回
        "You do not have enough money or package quota" —— 多了 "do not have"
        就不匹配，实测 _looks_like_balance_error=False，冷却退化成 86400s，
        每天到期重新 403 再锁一天，滚动复发了 16 天。把旧词表放回来，
        本用例必须挂。
        """
        from quota import _looks_like_balance_error, _quota_cooldown_seconds
        from engine_states import FAILURE_QUOTA_EXHAUSTED
        real = "HTTP 403: You do not have enough money or package quota"
        self.assertTrue(_looks_like_balance_error(real))
        self.assertEqual(
            _quota_cooldown_seconds(FAILURE_QUOTA_EXHAUSTED, real, "day"),
            3600, "余额不足类固定 1h 冷却，与 day 周期解耦")
        # 同义变体一并覆盖，且非余额错误不被误判
        self.assertTrue(_looks_like_balance_error("HTTP 403 not enough money"))
        self.assertTrue(_looks_like_balance_error("You don't have enough money"))
        self.assertFalse(_looks_like_balance_error("10406: quota exhausted"))

    def test_balance_error_and_legacy_empty_key_fp_auto_heal(self):
        """存量 402 余额标记按 1h 冷却自愈；历史空 key_fp 在有效密钥就位时自愈。"""
        mgr = _fresh_manager()
        now = time.time()
        mgr._state["deepseek_search"] = {
            "remote_exhausted": {
                "until": now + 20 * 86400,
                "reason": "HTTP 402: Insufficient Balance",
                "marked_at": now - 7200,
                "key_fp": "",
            }
        }
        self.assertFalse(
            mgr.is_remote_exhausted("deepseek_search"),
            "超过 1h 冷却窗的存量 402 余额标记应自动过期自愈")
        mgr._state["deepseek_search"] = {
            "remote_exhausted": {
                "until": now + 20 * 86400,
                "reason": "10406: quota exhausted",
                "marked_at": now - 60,
                "key_fp": "",
            }
        }
        with patch.object(QuotaManager, "_engine_key_fp", return_value="a1b2c3d4"):
            self.assertFalse(
                mgr.is_remote_exhausted("deepseek_search"),
                "历史空 key_fp 记录在当前有效密钥指纹存在时应自动自愈")


class TestRouteExclusion(unittest.TestCase):
    """路由组合层：配额死引擎全模式排除，备用源接管。"""

    DOMAIN = {
        "name": "news_realtime",
        "engines_combo": ["byted", "anysearch"],
        "primary": "byted",
        "fallback": "anysearch",
        "parallel": True,
    }

    def test_hard_down_engine_replaced_by_fallback(self):
        mgr = _fresh_manager()
        mgr.mark_remote_exhausted("byted", reason="10406")
        with patch.object(route_combo_mod, "get_quota_manager", lambda: mgr):
            combo = route_combo_mod._get_engines_combo(
                self.DOMAIN, {"byted", "anysearch"}, mode="auto", features=None)
        self.assertNotIn("byted", combo, "配额死引擎不得进组合")
        self.assertIn("anysearch", combo, "备用源应接管")

    def test_recovered_engine_returns_as_primary(self):
        mgr = _fresh_manager()
        with patch.object(route_combo_mod, "get_quota_manager", lambda: mgr):
            combo = route_combo_mod._get_engines_combo(
                self.DOMAIN, {"byted", "anysearch"}, mode="auto", features=None)
        self.assertEqual(combo[0], "byted", "恢复后 primary 自动回归首位")


class TestExecutionFeedback(unittest.TestCase):
    """执行层：quota-exhausted 结果自动反馈进状态机。"""

    def test_note_marks_manager(self):
        from search import _note_remote_quota_exhausted
        mgr = _fresh_manager()
        with patch("quota.get_quota_manager", lambda: mgr):
            _note_remote_quota_exhausted(
                "byted", "byted 10406: Free quota has been exhausted.")
        self.assertTrue(mgr.is_remote_exhausted("byted"))
        self.assertIn("10406", mgr._state["byted"]["remote_exhausted"]["reason"])

    def test_note_survives_manager_failure(self):
        from search import _note_remote_quota_exhausted
        with patch("quota.get_quota_manager",
                   side_effect=RuntimeError("boom")):
            # 反馈失败不得影响搜索主流程
            _note_remote_quota_exhausted("byted", "10406")

    def test_balance_streak_resets_on_key_change_and_expired_reset(self):
        """换 API Key 不继承旧 Key 高档退避；冷却到期后手动 reset 也清零残留退避计数。"""
        mgr = _fresh_manager()
        with patch.object(mgr, "_engine_key_fp", return_value="key_old_111"):
            mgr.mark_remote_exhausted("bocha", "402 insufficient balance", category="quota_exhausted")
            mgr.mark_remote_exhausted("bocha", "402 insufficient balance", category="quota_exhausted")
            self.assertEqual(mgr._state["bocha"]["_balance_streak"], 2)

        # 换新 API Key 后首次触发余额告警，退避档位必须重置为 1
        with patch.object(mgr, "_engine_key_fp", return_value="key_new_222"):
            mgr.mark_remote_exhausted("bocha", "402 insufficient balance", category="quota_exhausted")
            self.assertEqual(mgr._state["bocha"]["_balance_streak"], 1)
            self.assertEqual(mgr._state["bocha"]["_balance_key_fp"], "key_new_222")

        # 模拟冷却自然到期后 remote_exhausted 已被自愈删除，此时执行 clear 仍应清零 _balance_streak
        mgr._state["bocha"].pop("remote_exhausted", None)
        with patch("quota._state_path", return_value=Path(self._td.name) / "quota.json") if hasattr(self, "_td") else patch.object(mgr, "_load_state", lambda: None):
            cleared = mgr.clear_remote_exhausted("bocha")
        self.assertTrue(cleared)
        self.assertNotIn("_balance_streak", mgr._state["bocha"])
        self.assertNotIn("_balance_key_fp", mgr._state["bocha"])

    def test_balance_backoff_not_truncated_at_1h_and_reason_redacted(self):
        """第 2/3 档余额退避在 1h+1s 不得被 _mark_expired 截断，且 reason 落盘前须脱敏。"""
        import quota
        mgr = _fresh_manager()
        base = 10000.0
        # 构造第 3 档（4h = 14400s）标记
        mark_4h = {
            "until": base + 14400.0,
            "reason": "402 insufficient balance",
            "marked_at": base,
            "key_fp": "",
        }
        self.assertFalse(
            quota.QuotaManager._mark_expired("bocha", mark_4h, base + 3601.0),
            "4h 退避档在 1h+1s 不应被硬编码 1h 截断",
        )
        self.assertTrue(
            quota.QuotaManager._mark_expired("bocha", mark_4h, base + 14401.0),
            "超过 until 后应正常过期",
        )
        # 旧版 30 天余额标记仍按 1h 冷却自愈
        legacy_30d = {
            "until": base + 30 * 86400,
            "reason": "402 insufficient balance",
            "marked_at": base,
            "key_fp": "",
        }
        self.assertTrue(
            quota.QuotaManager._mark_expired("bocha", legacy_30d, base + 3601.0),
            "旧版超长余额标记应在 1h 冷却窗自愈",
        )

        # reason 含上游回显密钥时落盘前须脱敏
        import os
        fake_key = "sk-quota-leak-test-9876543210abcdef"
        with patch.dict(os.environ, {"ARGO_BOCHA_API_KEY": fake_key}):
            mgr.mark_remote_exhausted(
                "bocha",
                f"402 insufficient balance for key={fake_key}",
                category="quota_exhausted",
            )
        saved_reason = mgr._state["bocha"]["remote_exhausted"]["reason"]
        self.assertNotIn(fake_key, saved_reason)
        self.assertIn("[REDACTED_API_KEY]", saved_reason)


if __name__ == "__main__":
    unittest.main()
