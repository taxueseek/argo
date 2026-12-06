#!/usr/bin/env python3
"""clock_bridge.py — 统一时钟的一行入口（2026-10-24）。"""
from __future__ import annotations
import time
try:  # 测试域：虚拟时钟（见 tests/_measure.py）
    from _measure import clock  # type: ignore
except ImportError:  # pragma: no cover - 生产路径
    clock = time.monotonic
__all__ = ["clock"]
