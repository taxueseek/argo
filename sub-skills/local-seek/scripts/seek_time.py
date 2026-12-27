#!/usr/bin/env python3
"""seek_time.py — local-seek 的文件 mtime 时间窗辅助（从 seek.py 下沉）。

2026-12-26 从 seek.py 拆出：seek.py 接入 FTS5 文档索引合并后行数逼近 1000 行
硬门禁，把「相对/绝对时间解析 → 单文件窗判定 → 结果集过滤」这一组纯函数整体
下沉到兄弟模块，seek.py 只保留转发包装（向后兼容直接 import seek.parse_time /
filter_by_mtime 的既有调用方与单测）。零第三方依赖，仅标准库。
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime


def parse_time(s: str | None) -> float | None:
    """相对（7d/12h/1w/1m/1y）或绝对（2026-08-01 / YYYY-MM / YYYYMMDD / epoch 秒 / ISO）→ unix 秒。

    绝对时间复用主仓 ``scripts/time_utils``（与 CLI --since/--until、查询操作符、
    MCP 同一真源），避免子技能另写一套导致「seek 认 epoch、主搜索不认」这类口径漂移。
    相对量里的 m/y（30/365 天）是 seek 独有，主仓不认，单独处理。
    """
    if not s: return None
    s = str(s).strip()
    m = re.fullmatch(r"(\d+)([mMyY])", s)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower(); now = time.time()
        delta = 30 * 86400 if unit == "m" else 365 * 86400
        return now - n * delta
    try:
        from time_utils import parse_time_value
    except ImportError:
        return None
    _iso, ts = parse_time_value(s)
    return ts


def parse_time_window(since: str | None, until: str | None) -> tuple[float | None, float | None]:
    """解析 [since, until] 文件 mtime 闭区间（复用主仓 normalize_time_window）。

    until 侧对日历日期（YYYY-MM-DD / YYYYMMDD）锚定到当日 23:59:59.999999，
    对粗粒度 YYYY / YYYY-MM 锚定到年末/月末，避免当天/当月/当年修改的文件被误踢。
    """
    since_ts = parse_time(since)
    if not until:
        return since_ts, None
    u_str = str(until).strip()
    if re.fullmatch(r"\d+\s*[dDhHwWmMyY]", u_str):
        return since_ts, parse_time(u_str)
    try:
        from time_utils import normalize_time_window
        _si, _ui, _st, until_ts = normalize_time_window(None, u_str)
    except ImportError:
        until_ts = parse_time(u_str)
    return since_ts, until_ts


def is_valid_time(s: str | None) -> bool:
    """时间窗入参是否可解析（与主搜索 is_valid_time_window 同口径，供 CLI 入口拒绝坏值）。"""
    if s in (None, ""):
        return True  # 没给就是没给，不是坏值
    return parse_time(s) is not None


def file_mtime(fp: str) -> str | None:
    try:
        return datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M:%S")
    except OSError:
        return None


def in_time_window(fp: str, since_ts: float | None, until_ts: float | None) -> bool:
    """单个文件是否落在 [since_ts, until_ts] 时间窗内（None = 该侧不限）。"""
    if not since_ts and not until_ts: return True
    try:
        mt = os.path.getmtime(fp)
    except OSError:
        return False
    if since_ts and mt < since_ts: return False
    if until_ts and mt > until_ts: return False
    return True


def filter_by_mtime(results, since: str | None, until: str | None):
    """时间窗过滤：仅保留文件 mtime 落在 [since, until] 内的命中。"""
    since_ts, until_ts = parse_time_window(since, until)
    if not since_ts and not until_ts: return results
    return [(fp, ln, txt) for fp, ln, txt in results if in_time_window(fp, since_ts, until_ts)]
