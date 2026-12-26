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
    """相对（7d/12h/1w/1m/1y）或绝对（2026-08-01/ISO）→ unix 秒时间戳。"""
    if not s: return None
    s = str(s).strip(); m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).timestamp()
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        pass
    m = re.fullmatch(r"(\d+)([hdwmy])", s.lower())
    if not m: return None
    n, unit = int(m.group(1)), m.group(2); now = time.time()
    delta = {"h": 3600, "d": 86400, "w": 7 * 86400, "m": 30 * 86400, "y": 365 * 86400}[unit]
    return now - n * delta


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
    since_ts, until_ts = parse_time(since), parse_time(until)
    if not since_ts and not until_ts: return results
    return [(fp, ln, txt) for fp, ln, txt in results if in_time_window(fp, since_ts, until_ts)]
