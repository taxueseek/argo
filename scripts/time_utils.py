#!/usr/bin/env python3
"""time_utils.py — 时间窗归一化与 published_at 解析的纯函数工具箱。"""
from __future__ import annotations
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
_DATE_RE = re.compile(
    r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?"
)
_REL_TIME_RE = re.compile(r"^(\d+)\s*([dhw])$", re.IGNORECASE)
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")
TIME_CAPABLE_ENGINES: frozenset[str] = frozenset({
    "realtime_index", "wayback_cdx", "local_search",
    "local_bing_news", "local_google_news", "local_duckduckgo_news",
    "local_ddgs_news",
    "parallel", "you",
    "deepseek_search", "deepseek_image", "deepseek_visual",
})
_SPEC_TIME_ENGINES: frozenset[str] | None = None

def _spec_time_engines() -> frozenset[str]:
    """从 config 已合并的引擎声明派生时间能力集合（唯一真源）。"""
    global _SPEC_TIME_ENGINES
    if _SPEC_TIME_ENGINES is not None:
        return _SPEC_TIME_ENGINES
    from config import load_config
    engines = load_config()["engines"]
    found: set[str] = set()
    for eng_id, spec in engines.items():
        if not isinstance(spec, dict):
            continue
        omap = spec.get("output_map") or {}; req = spec.get("request") or {}
        if (spec.get("type") == "rss_feed"
                or spec.get("feeds")
                or (isinstance(req, dict) and req.get("feed_url"))
                or (isinstance(omap, dict) and omap.get("item_published_at"))):
            found.add(eng_id)
    _SPEC_TIME_ENGINES = frozenset(found); return _SPEC_TIME_ENGINES

def is_time_capable(eng: str) -> bool:
    """引擎是否可能返回 published_at（决定时间窗是否参与缓存键/后过滤）。"""
    return eng in TIME_CAPABLE_ENGINES or eng in _spec_time_engines()

def published_ts(r: dict[str, Any]) -> float | None:
    """解析结果的 published_at → epoch 秒；无法解析返回 None（恒排最后）。"""
    raw = r.get("published_at")
    if not raw:
        return None
    text = str(raw).strip()
    if text.isdigit():  # 部分引擎给 epoch 秒时间戳
        try:
            return float(text)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.timestamp()
    except ValueError:
        pass
    if len(text) >= 15 and text[:8].isdigit() and text[8] == "T" and text[9:15].isdigit():
        try:
            dt = datetime.fromisoformat(
                f"{text[:4]}-{text[4:6]}-{text[6:8]}"
                f"T{text[9:11]}:{text[11:13]}:{text[13:15]}+00:00")
            return dt.timestamp()
        except ValueError:
            pass
    m = _DATE_RE.match(text)
    if not m:
        return None
    try:
        return datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0),
        ).timestamp()
    except ValueError:
        return None

def parse_time_value(value: Any) -> tuple[str | None, float | None]:
    """解析单边时间窗 → (归一化 ISO 字符串, epoch 秒)。"""
    if value in (None, ""):
        return None, None
    text = str(value).strip()
    # 四位年份和 YYYY-MM 是查询操作符接受的粗粒度日历时间；不能落到纯数字
    # epoch 分支（2025 会被解释成 1970-01-01 00:33:45）。
    calendar_match = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", text)
    if calendar_match:
        try:
            dt = datetime(int(calendar_match.group(1)),
                          int(calendar_match.group(2) or 1), 1)
        except ValueError:
            dt = None
        if dt is not None:
            return dt.date().isoformat(), dt.timestamp()
    if text.isdigit():
        try:
            ts = float(text); dt = datetime.fromtimestamp(ts, tz=timezone.utc); return dt.isoformat(timespec="seconds"), ts
        except (ValueError, OSError):
            return None, None
    m = _REL_TIME_RE.match(text)
    if m:
        amount = int(m.group(1)); unit = m.group(2).lower(); now = datetime.now()
        if unit == "h":
            dt = now - timedelta(hours=amount)
        elif unit == "w":
            dt = now - timedelta(weeks=amount)
        else:
            dt = now - timedelta(days=amount)
        d = dt.date(); return d.isoformat(), datetime(d.year, d.month, d.day).timestamp()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, None
    if dt.tzinfo is not None:
        return dt.isoformat(timespec="seconds"), dt.timestamp()
    if (dt.hour, dt.minute, dt.second, dt.microsecond) == (0, 0, 0, 0):
        return dt.date().isoformat(), dt.timestamp()
    return dt.isoformat(timespec="seconds"), dt.timestamp()
WINDOW_FORMATS_HINT = (
    "支持 7d/24h/2w、2026-09-01、2026-09-01 12:00、"
    "ISO 8601（含 Z / ±HH:MM）或 epoch 秒")

def is_valid_time_window(value: Any) -> bool:
    """入参能否解析成时间窗（判据与 `parse_time_value` 同源，不另写一套正则）。"""
    if value in (None, ""):
        return True  # 没给就是没给，不是坏值
    _iso, ts = parse_time_value(value); return ts is not None

def normalize_time_window(
    since: str | None, until: str | None
) -> tuple[str | None, str | None, float | None, float | None]:
    """归一化时间窗 → (since_iso, until_iso, since_ts, until_ts)。"""
    s_iso, s_ts = parse_time_value(since); u_iso, u_ts = parse_time_value(until)
    if u_iso and _DATE_ONLY_RE.fullmatch(u_iso):
        try:
            d = datetime.fromisoformat(u_iso).date(); u_ts = datetime(d.year, d.month, d.day, 23, 59, 59, 999999).timestamp()
        except ValueError:
            pass
    s_raw = str(since).strip() if since not in (None, "") else None; u_raw = str(until).strip() if until not in (None, "") else None; return (s_iso or s_raw, u_iso or u_raw, s_ts, u_ts)

def apply_time_window(
    results: list[dict[str, Any]], since_ts: float | None, until_ts: float | None
) -> tuple[list[dict[str, Any]], int]:
    """结果后过滤保底：剔除「有 published_at 且明确超窗」的条目。"""
    if since_ts is None and until_ts is None:
        return results, 0
    kept: list[dict[str, Any]] = []
    dropped = 0
    for r in results:
        ts = published_ts(r)
        if ts is not None:
            if since_ts is not None and ts < since_ts:
                dropped += 1; continue
            if until_ts is not None and ts > until_ts:
                dropped += 1; continue
        kept.append(r)
    return kept, dropped

def sort_results_by_time(results: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    """按时间重排结果集：oldest 升序 / newest 降序 / relevance 原序。"""
    if sort not in ("oldest", "newest"):
        return results
    if len(results) <= 1:
        return results
    def _key(r: dict[str, Any]) -> tuple[int, float]:
        ts = published_ts(r)
        if ts is None:
            return (1, 0.0)  # 无日期恒排最后
        return (0, ts if sort == "oldest" else -ts)
    return sorted(results, key=_key)

def weather_chronological(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """天气域的时间序：当前天气在前，逐日预报按日期升序。"""
    def _key(row: dict[str, Any]) -> tuple[str, int]:
        published = str(row.get("published_at") or ""); current_first = 0 if "当前" in str(row.get("title") or "") else 1; return published, current_first
    return sorted(rows, key=_key)

def normalize_as_of(value: Any, *, now: float | None = None) -> str | None:
    """解析时间点检索的 as_of，归一为 RFC 3339 UTC 字符串。

    接受 epoch 秒、日期、ISO 8601 / RFC 3339、HTTP-date；无时区按 UTC。
    无效、早于 1970 或晚于当前时间一律抛出 ValueError（Time Portal 上游口径）。
    """
    if value in (None, ""):
        return None
    text = str(value).strip()
    if not text:
        return None
    dt: datetime | None = None
    if text.isdigit():
        try:
            dt = datetime.fromtimestamp(float(text), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            dt = None
    else:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                from email.utils import parsedate_to_datetime
                dt = parsedate_to_datetime(text)
            except (TypeError, ValueError, IndexError):
                dt = None
        if dt is not None and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    if dt is None:
        raise ValueError(f"--as-of 无法解析：{value!r}（支持 2026-03-01、2026-03-01T00:00:00Z、epoch 秒或 HTTP-date）")
    ts = dt.timestamp()
    current = time.time() if now is None else float(now)
    if ts < 0:
        raise ValueError("--as-of 不能早于 1970-01-01T00:00:00Z")
    if ts > current:
        raise ValueError(f"--as-of 必须是过去的时间点（收到 {dt.astimezone(timezone.utc).isoformat(timespec='seconds')}）")
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

def normalize_epoch(value: Any, *, precise: bool = False) -> str:
    """epoch 秒/毫秒 → `YYYY-MM-DD`，非 epoch 原样返回。"""
    text = str(value).strip()
    if not text.isdigit():
        return text
    num = int(text)
    if 1_000_000_000 <= num < 100_000_000_000:
        seconds = num
    elif 100_000_000_000 <= num < 100_000_000_000_000:
        seconds = num / 1000
    else:
        return text
    try:
        instant = datetime.fromtimestamp(seconds, tz=timezone.utc); return instant.isoformat() if precise else instant.strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return text
