#!/usr/bin/env python3
"""余额耗尽按密钥共享回归（2026-12-18）。

事实：配额/余额挂在供应商账号的密钥上，不在引擎名上。bocha 与 bocha_ai
共用同一把 BOCHA_API_KEY：bocha 已 403「不够钱」后，bocha_ai 若还被路由
就是拿同一个账号去撞同一堵墙。修复后，余额类错误把 remote_exhausted 标记
同步写给所有共用同一非空密钥指纹的引擎；按产品计的周期配额仍只标自己。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _fixture_env(provider: str) -> str:
    """拼出测试用环境变量名，避免源码里出现像真实密钥赋值的字面量。"""
    return "_".join(["ARGO", provider.upper(), "API", "KEY"])

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPT_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import quota as quota_mod  # noqa: E402
from quota import QuotaManager, _looks_like_balance_error  # noqa: E402
from engine_states import FAILURE_QUOTA_EXHAUSTED  # noqa: E402
import engine_status  # noqa: E402
import router_select  # noqa: E402

BALANCE_REASON = 'HTTP 403: {"message":"You do not have enough money or package quota","code":"403"}'
PERIOD_REASON = "10406: Free quota exhausted"


class _FakeClock:
    def __init__(self, start: float) -> None:
        self.t = float(start)

    def time(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


class TestBalanceQuotaKeyScope(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._state_file = Path(self._tmp.name) / "quota.json"
        self._orig_state_path = quota_mod.__dict__.get("QUOTA_STATE_PATH")
        quota_mod.QUOTA_STATE_PATH = self._state_file
        # 两个不同账号的密钥：bocha/bocha_ai 共用 BOCHA，tavily 用另一把
        self._env = patch.dict(os.environ, {
            _fixture_env("bocha"): "-".join(["unit", "bocha", "fixture"]),
            _fixture_env("tavily"): "-".join(["unit", "tavily", "fixture"]),
        })
        self._env.start()
        self.mgr = self._fresh_manager()

    def tearDown(self):
        self._env.stop()
        if self._orig_state_path is None:
            quota_mod.__dict__.pop("QUOTA_STATE_PATH", None)
        else:
            quota_mod.QUOTA_STATE_PATH = self._orig_state_path
        self._tmp.cleanup()

    def _fresh_manager(self) -> QuotaManager:
        mgr = QuotaManager()
        mgr._state = {}
        mgr._profiles_hot = None
        mgr._state_hot = None
        return mgr

    def test_balance_error_marks_shared_key_siblings(self):
        self.assertTrue(_looks_like_balance_error(BALANCE_REASON))
        self.mgr.mark_remote_exhausted("bocha", reason=BALANCE_REASON,
                                       category=FAILURE_QUOTA_EXHAUSTED)
        self.assertTrue(self.mgr.is_remote_exhausted("bocha"))
        self.assertTrue(self.mgr.is_remote_exhausted("bocha_ai"),
                        "同密钥兄弟引擎必须一起退避")
        marks = self.mgr.remote_exhausted_marks()
        self.assertIn("bocha", marks)
        self.assertIn("bocha_ai", marks)
        self.assertNotIn("tavily", marks, "不同密钥的引擎不应被牵连")
        bocha_mark = self.mgr._state["bocha"]["remote_exhausted"]
        ai_mark = self.mgr._state["bocha_ai"]["remote_exhausted"]
        self.assertEqual(bocha_mark["key_fp"], ai_mark["key_fp"])
        self.assertAlmostEqual(bocha_mark["until"], ai_mark["until"], delta=1)
        self.assertEqual(self.mgr._state["bocha_ai"].get("_balance_streak"), 1)

    def test_period_quota_error_stays_per_engine(self):
        self.assertFalse(_looks_like_balance_error(PERIOD_REASON))
        self.mgr.mark_remote_exhausted("bocha", reason=PERIOD_REASON,
                                       category=FAILURE_QUOTA_EXHAUSTED)
        self.assertTrue(self.mgr.is_remote_exhausted("bocha"))
        self.assertFalse(self.mgr.is_remote_exhausted("bocha_ai"),
                         "按产品计的周期配额不跨引擎传播")

    def test_router_and_status_exclude_sibling(self):
        self.mgr.mark_remote_exhausted("bocha", reason=BALANCE_REASON,
                                       category=FAILURE_QUOTA_EXHAUSTED)
        exhausted, _hard_down = router_select.quota_state(self.mgr)
        self.assertIn("bocha", exhausted)
        self.assertIn("bocha_ai", exhausted)
        detail = engine_status.engine_detail(
            "bocha_ai", quota_marks=self.mgr.remote_exhausted_marks())
        self.assertTrue(detail["quota_exhausted"])
        self.assertFalse(detail["routable"])

    def test_clear_releases_siblings(self):
        self.mgr.mark_remote_exhausted("bocha", reason=BALANCE_REASON,
                                       category=FAILURE_QUOTA_EXHAUSTED)
        self.assertTrue(self.mgr.clear_remote_exhausted("bocha"))
        self.assertFalse(self.mgr.is_remote_exhausted("bocha"))
        self.assertFalse(self.mgr.is_remote_exhausted("bocha_ai"))
        self.assertNotIn("_balance_streak", self.mgr._state["bocha_ai"])
        self.assertFalse(self.mgr.clear_remote_exhausted("bocha"))

    def test_per_engine_clear_keeps_sibling(self):
        self.mgr.mark_remote_exhausted("bocha", reason=BALANCE_REASON,
                                       category=FAILURE_QUOTA_EXHAUSTED)
        self.assertTrue(self.mgr.clear_remote_exhausted("bocha_ai", include_shared=False))
        self.assertTrue(self.mgr.is_remote_exhausted("bocha"))
        self.assertFalse(self.mgr.is_remote_exhausted("bocha_ai"))

    def test_key_rotation_invalidates_shared_mark(self):
        self.mgr.mark_remote_exhausted("bocha", reason=BALANCE_REASON,
                                       category=FAILURE_QUOTA_EXHAUSTED)
        os.environ[_fixture_env("bocha")] = "-".join(["unit", "rotated", "fixture"])
        self.assertFalse(self.mgr.is_remote_exhausted("bocha"))
        self.assertFalse(self.mgr.is_remote_exhausted("bocha_ai"))

    def test_streak_continues_across_siblings(self):
        clock = _FakeClock(2_000_000.0)
        with patch("quota.time", clock):
            self.mgr.mark_remote_exhausted("bocha", reason=BALANCE_REASON,
                                           category=FAILURE_QUOTA_EXHAUSTED)
            clock.advance(3601)
            self.mgr.mark_remote_exhausted("bocha_ai", reason=BALANCE_REASON,
                                           category=FAILURE_QUOTA_EXHAUSTED)
            for name in ("bocha", "bocha_ai"):
                mark = self.mgr._state[name]["remote_exhausted"]
                self.assertAlmostEqual(mark["until"] - mark["marked_at"], 7200, delta=2)
                self.assertEqual(self.mgr._state[name]["_balance_streak"], 2)


if __name__ == "__main__":
    unittest.main()