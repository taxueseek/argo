#!/usr/bin/env python3
"""test_postprocess_signals — 数字交叉验证的触发条件与降级（离线）。

运行：
    python3 -m pytest tests/test_postprocess_signals.py -v
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from postprocess_signals import detect_number_conflict  # noqa: E402


def _cands(n: int = 3) -> list[dict]:
    return [{"title": f"结果{i} 标题", "snippet": f"片段{i}", "_rrf_score": 0.9 - i * 0.1}
            for i in range(n)]


class TestDetectNumberConflict(unittest.TestCase):
    """数字交叉验证信号的触发条件与降级。"""

    def test_non_deep_mode_returns_none(self):
        self.assertIsNone(detect_number_conflict("查询", _cands(3), "fast", "fast"))
        self.assertIsNone(detect_number_conflict("查询", _cands(3), "budget", "balanced"))

    def test_too_few_results_returns_none(self):
        self.assertIsNone(detect_number_conflict("查询", _cands(2), "auto", "balanced"))

    def test_no_conflict_returns_none(self):
        self.assertIsNone(detect_number_conflict(
            "天气", _cands(3), "auto", "balanced"))

    def test_env_flag_off_returns_none(self):
        os.environ["ARGO_NUMBER_CROSSCHECK"] = "0"
        try:
            self.assertIsNone(detect_number_conflict(
                "查询", _cands(3), "auto", "balanced"))
        finally:
            os.environ.pop("ARGO_NUMBER_CROSSCHECK", None)

    def test_crosscheck_exception_returns_none(self):
        """内部异常不得外抛（主管线不背特性的异常面）。"""
        def _boom(*a, **k):
            raise RuntimeError("crosscheck exploded")
        with patch.dict(sys.modules, {"fact_crosscheck": type("M", (), {"crosscheck_numbers": staticmethod(_boom)})()}):
            out = detect_number_conflict("查询", _cands(3), "auto", "balanced")
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
