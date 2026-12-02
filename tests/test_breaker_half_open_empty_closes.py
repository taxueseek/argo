#!/usr/bin/env python3
"""test_breaker_half_open_empty_closes — 半开探测返回空结果必须关闭熔断。

背景（2026-12-02 本机日志归因）：半开态探测拿到 empty 时只释放
half_open_probe_at、不改状态，引擎永远停在 half_open。此后每次 allow()
都重新抢占探测槽，相邻/并发调用撞 half_open_probe_busy 并被记成引擎错误：
快照 7 个引擎卡 14~25 天，query 流 69 条假错误（占错误记录 19%）。

回退测试要求：把修复撤掉（empty 分支不写 state=closed），下面两条用例
必须红——第一条直接断言状态，第二条断言「探测之后不再出现 probe_busy」。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import circuit_breaker as cb  # noqa: E402
import engine_states  # noqa: E402

ENG = "half_open_empty_engine"


def _tmp_state() -> str:
    fd, path = tempfile.mkstemp(prefix="cb_half_open_", suffix=".json")
    os.close(fd)
    os.unlink(path)
    return path


def _force_open_expired(brk, eng: str) -> None:
    """把 open 态的 opened_at/cooldown_until 拨到冷却期满（不 sleep 60s）。"""
    def _m() -> None:
        st = brk._engines.get(eng) or {}
        st["opened_at"] = time.time() - cb.OPEN_SECONDS - 1
        st["cooldown_until"] = 0
        brk._engines[eng] = st
    brk._mutate_locked(_m)


class HalfOpenEmptyClosesTest(unittest.TestCase):
    def _breaker(self) -> cb.CircuitBreaker:
        return cb.CircuitBreaker(state_path=_tmp_state())

    def _to_half_open(self, brk: cb.CircuitBreaker) -> None:
        brk.record_failure(ENG, kind=engine_states.BREAKER_KIND_ERROR)
        brk.record_failure(ENG, kind=engine_states.BREAKER_KIND_ERROR)
        self.assertEqual(brk.status(ENG)["state"], engine_states.BREAKER_OPEN)
        _force_open_expired(brk, ENG)
        allowed, reason = brk.allow(ENG)
        self.assertTrue(allowed, reason)
        self.assertEqual(brk.status(ENG)["state"], engine_states.BREAKER_HALF_OPEN)

    def test_empty_probe_closes_breaker_without_polluting_baseline(self):
        brk = self._breaker()
        self._to_half_open(brk)

        brk.record_failure(ENG, kind=engine_states.BREAKER_KIND_EMPTY, query="q1")

        st = brk.status(ENG)
        self.assertEqual(st["state"], engine_states.BREAKER_CLOSED)
        self.assertEqual(st["failures"], 0)
        self.assertEqual(st["opens"], 0)
        # ever_nonempty 是「交出过非空结果」的基线：empty 不是证据，不得写上去
        self.assertFalse(brk.snapshot()[ENG].get("ever_nonempty"))

    def test_after_empty_probe_next_call_is_not_probe_busy(self):
        brk = self._breaker()
        self._to_half_open(brk)
        brk.record_failure(ENG, kind=engine_states.BREAKER_KIND_EMPTY, query="q1")

        # 修复前：状态仍 half_open，紧随其后的 allow() 在 10s 窗口内必撞
        # half_open_probe_busy；修复后已 closed，直接放行。
        self.assertTrue(brk.is_dispatchable(ENG))
        allowed, reason = brk.allow(ENG)
        self.assertTrue(allowed, reason)
        self.assertEqual(reason, engine_states.BREAKER_CLOSED)


if __name__ == "__main__":
    unittest.main()
