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
    """引擎按 spec 声明是否可能返回 published_at（feed / output_map 口径）。

    2026-12-26 起不再门控时间窗：缓存键只看请求是否带窗，结果侧后过滤按行里实际的
    published_at 生效（见 search_entry.prepare）。本表只反映 spec 声明，手写 builder 回传
    published_at 的引擎不在其中，产品代码已不调用，留给测试核对声明口径。"""
    return eng in TIME_CAPABLE_ENGINES or eng in _spec_time_engines()

_MONTH_ABBR = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_YM_RE = re.compile(r"^(\d{4})-(\d{1,2})$")
_SEP_YMD_RE = re.compile(r"^(?P<year>\d{4})(?P<sep>[./])(?P<month>\d{1,2})(?P=sep)(?P<day>\d{1,2})$")
_YMD_ABBR_RE = re.compile(r"^(\d{4}) ([A-Za-z]{3})\.? (\d{1,2})$")
_YEAR_MIN, _YEAR_MAX = 1900, 2100   # 年份口径单真源：输入侧与数据侧同认 1900-2100
def _in_year_range(year: int) -> bool:
    return _YEAR_MIN <= year <= _YEAR_MAX
def _calendar_ts(year: int, month: int, day: int) -> float | None:
    """日历日 → 当天本地零点 epoch；年份越界或日历非法返回 None。"""
    if not _in_year_range(year):
        return None
    try:
        return datetime(year, month, day).timestamp()
    except ValueError:
        return None


def _compact_date_ts(text: str) -> float | None:
    """8 位紧凑日期（``20261226``）→ 当天本地零点 epoch；日历非法返回 None。

    与 ``published_ts`` 的数据侧口径同源：形似紧凑日期但日历非法（如 ``20261332``）
    不得落到 epoch 分支变成 1970-08 的假日期（输入侧 ``parse_time_value`` 与
    数据侧 ``published_ts`` 共用这一份判据，避免两处语义漂移）。
    """
    if len(text) != 8 or not text.isdigit():
        return None
    yr, mo, dy = int(text[:4]), int(text[4:6]), int(text[6:8])
    if _in_year_range(yr) and 1 <= mo <= 12 and 1 <= dy <= 31:
        return _calendar_ts(yr, mo, dy)
    return None
def _epoch_seconds_ts(text: str) -> float | None:
    """10 位 epoch 秒串 → float；其余位数与紧凑日期笔误一律返回 None（输入/数据两侧共用）。"""
    if len(text) != 10 or not text.isdigit():
        return None
    # 「19xx/20xx 开头且第 5-6 位像月份」的 10 位数更像打多尾数的紧凑日期（如 2026122666
    # 会被算成 2034 年），按笔误拒绝。真实 epoch 秒当前首位是 1，不会误伤。
    if text.startswith(("19", "20")) and 1 <= int(text[4:6]) <= 12:
        return None
    try:
        ts = float(text); datetime.fromtimestamp(ts, tz=timezone.utc)
        return ts
    except (ValueError, OSError):
        return None
def published_ts(r: dict[str, Any]) -> float | None:
    """解析结果的 published_at → epoch 秒；无法解析返回 None（恒排最后）。

    认的写法取自 2026-12-26 对 254 个免 key 引擎的活网扫描：ISO、epoch 秒、RSS 的
    RFC 2822（`Sat, 26 Dec 2026 01:14:38 +0300`，17 个新闻源）、四位年份（`1998`）、
    `YYYY-MM`、`YYYY Mon DD`、`YYYY.MM.DD` / `YYYY/MM/DD`（gov_policy 的
    pubtimeStr 口径）。认不出的行原样保留，不因解析不了被时间窗误删。"""
    raw = r.get("published_at")
    if not raw:
        return None
    text = str(raw).strip()
    if text.isdigit():
        # 纯数字只认四种形态（4 位日历年 / 8 位紧凑日期 / 10 位 epoch 秒，与输入侧
        # parse_time_value 同口径；数据侧多一条 13 位毫秒 epoch）。
        # 其余位数（6/7/9/11/12/14+）按秒或毫秒解释会落成 1970/2034/2612/55840 年
        # 假日期，宁可当无日期宽松保留，也不让时间窗误删或误放行。
        if len(text) == 4:
            return _calendar_ts(int(text), 1, 1)
        if len(text) == 8:
            return _compact_date_ts(text)
        if len(text) == 10:
            return _epoch_seconds_ts(text)
        if len(text) == 13:
            val = float(text)
            return val / 1000.0 if val > 1e11 else None
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.timestamp() if _in_year_range(dt.year) else None
    except ValueError:
        pass
    if len(text) >= 15 and text[:8].isdigit() and text[8] == "T" and text[9:15].isdigit():
        try:
            dt = datetime.fromisoformat(
                f"{text[:4]}-{text[4:6]}-{text[6:8]}"
                f"T{text[9:11]}:{text[11:13]}:{text[13:15]}+00:00")
            return dt.timestamp() if _in_year_range(dt.year) else None
        except ValueError:
            pass
    from email.utils import parsedate_to_datetime  # 惰性：冷导入约 4ms，无 RFC 2822 日期不付
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        dt = None
    if dt is not None:
        if not _in_year_range(dt.year): return None
        if dt.tzinfo is not None:
            return dt.timestamp()
        # 无时区与 ISO 路径同口径按本地时间；只有 RFC 2822 的 `-0000` 才明确是 UTC
        if text.rstrip().upper().endswith("-0000"):
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    m = _DATE_RE.match(text)
    if not m:
        sep = _SEP_YMD_RE.match(text)
        if sep:
            return _calendar_ts(int(sep.group("year")), int(sep.group("month")), int(sep.group("day")))
        ym = _YM_RE.match(text)
        if ym:
            return _calendar_ts(int(ym.group(1)), int(ym.group(2)), 1)
        ymd = _YMD_ABBR_RE.match(text)
        month = _MONTH_ABBR.get(ymd.group(2).lower()) if ymd else None
        return _calendar_ts(int(ymd.group(1)), month, int(ymd.group(3))) if month else None
    year = int(m.group(1))
    if not _in_year_range(year): return None
    try:
        return datetime(
            year, int(m.group(2)), int(m.group(3)),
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
        _yr = int(calendar_match.group(1))
        # 年份范围与数据侧同口径（_YEAR_MIN.._YEAR_MAX）：0999 / 1234 这类会算出负
        # epoch，9999 会算出 2533 亿秒，都不该被当成有效时间窗。
        if not _in_year_range(_yr):
            return None, None
        try:
            dt = datetime(int(calendar_match.group(1)),
                          int(calendar_match.group(2) or 1), 1)
        except ValueError:
            dt = None
        if dt is not None:
            return dt.date().isoformat(), dt.timestamp()
        # 形似粗粒度日历但非法（0000 / 2024-99）：不得落到 epoch 分支把 "0000" 当成 1970-01-01
        return None, None
    if text.isdigit():
        # 8 位紧凑日期与 ``published_ts`` 同口径：合法日历日按当天零点解析，
        # 形似紧凑日期但日历非法（20261332）不得落到 epoch 分支变成 1970-08 的假日期。
        if len(text) == 8:
            ts = _compact_date_ts(text)
            if ts is None:
                return None, None
            return datetime.fromtimestamp(ts).date().isoformat(), ts
        # 非承诺位数的纯数字不得落到 epoch 分支：6/7/9 位形似紧凑日期（202612 / 2026122 /
        # 202612266）会被算成 1970/1976 的假日期，11+ 位会算出未来时刻或触发越界；
        # 输入侧只接受 10 位 epoch 秒，判据与数据侧共用 _epoch_seconds_ts。
        ts = _epoch_seconds_ts(text)
        if ts is None:
            return None, None
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds"), ts
    m = _REL_TIME_RE.match(text)
    if m:
        amount = int(m.group(1)); unit = m.group(2).lower(); now = datetime.now()
        if unit == "h":
            dt = (now - timedelta(hours=amount)).replace(microsecond=0)
            # 小时级相对窗保留精确到秒的时间戳，不截断到 00:00:00，避免 --since/--until 2h 错位
            return dt.isoformat(timespec="seconds"), dt.timestamp()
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
    import calendar
    s_iso, s_ts = parse_time_value(since); u_iso, u_ts = parse_time_value(until)
    u_raw_str = str(until).strip() if until not in (None, "") else ""
    # 粗粒度 until 上界（YYYY / YYYY-MM）应锚定到年末/月末，而非 1 月 1 日 / 当月 1 日。
    # 仅在 parse_time_value 已通过门禁（u_ts is not None）时锚定，避免 0999/1234-05/9999 被复活。
    anchored_ym = False
    if u_ts is not None and u_raw_str:
        ym_only = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", u_raw_str)
        if ym_only:
            yr = int(ym_only.group(1))
            mo = int(ym_only.group(2)) if ym_only.group(2) else 12
            try:
                last_day = calendar.monthrange(yr, mo)[1]
                u_iso = f"{yr:04d}-{mo:02d}-{last_day:02d}"
                u_ts = datetime(yr, mo, last_day, 23, 59, 59, 999999).timestamp()
                anchored_ym = True
            except (ValueError, OSError):
                pass
    if not anchored_ym and u_iso and _DATE_ONLY_RE.fullmatch(u_iso):
        try:
            d = datetime.fromisoformat(u_iso).date(); u_ts = datetime(d.year, d.month, d.day, 23, 59, 59, 999999).timestamp()
        except ValueError:
            pass
    s_raw = str(since).strip() if since not in (None, "") else None; u_raw = u_raw_str or None; return (s_iso or s_raw, u_iso or u_raw, s_ts, u_ts)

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

def published_date_coverage(results: list[dict[str, Any]]) -> tuple[int, int]:
    """结果集里（带 published_at 的条数，其中能解析成日期的条数）。

    判据与 ``apply_time_window`` 同源（都走 ``published_ts``）：时间窗告警据此
    区分「引擎没给日期」与「给了日期但都认不出」，不靠字段是否存在来猜。
    """
    dated = [r for r in results if r.get("published_at")]
    return len(dated), sum(1 for r in dated if published_ts(r) is not None)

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

def fmt_epoch(ts: Any, fmt: str) -> str:
    """epoch 秒 → 本地时间串；坏时间戳（字符串/毫秒/越界）返回空串，不拖垮调用方。

    引擎解析里一条坏时间戳此前直接 datetime.fromtimestamp(ts) 抛错，被外层 except
    吞成「整引擎返回空」（2026-12-28 实测：3 条里 1 条字符串 ctime → 引擎 0 条）。
    """
    if ts in (None, ""):
        return ""
    try:
        return datetime.fromtimestamp(float(ts)).strftime(fmt)
    except (TypeError, ValueError, OSError, OverflowError):
        return ""
