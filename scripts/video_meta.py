#!/usr/bin/env python3
"""video_meta.py — 视频来源识别与时长归一（零依赖纯函数）。"""
from __future__ import annotations
import re
from typing import Any
from urllib.parse import urlparse
_VIDEO_HOSTS: dict[str, str] = {"youtube.com": "youtube", "youtu.be": "youtube", "bilibili.com": "bilibili", "b23.tv": "bilibili", "douyin.com": "douyin", "iesdouyin.com": "douyin", "kuaishou.com": "kuaishou", "vimeo.com": "vimeo", "v.qq.com": "tencent_video", "youku.com": "youku", "iqiyi.com": "iqiyi", "ixigua.com": "xigua", "xigua.com": "xigua", "ted.com": "ted"}
VIDEO_PLATFORMS = frozenset({"youtube", "bilibili", "douyin", "kuaishou", "vimeo", "tencent_video", "youku", "iqiyi", "xigua", "ted"})
def _host_of(url: str) -> str:
    try:
        host = (urlparse(url).netloc or "").lower().split("@")[-1]
    except (ValueError, AttributeError):
        return ""
    return host.split(":")[0]
def video_platform(url: str) -> str | None:
    """URL → 视频平台名；不是单条视频页返回 None。"""
    if not url: return None
    host = _host_of(url)
    if not host: return None
    platform = None
    for domain, name in _VIDEO_HOSTS.items():
        if host == domain or host.endswith("." + domain): platform = name; break
    if platform is None: return None
    try:
        path = urlparse(url).path or ""
    except (ValueError, AttributeError):
        path = ""
    if platform == "bilibili":
        if host == "b23.tv" or host.endswith(".b23.tv"): return platform
        if path.startswith("/video/") or path.startswith("/bangumi/"): return platform
        return None
    if platform == "youtube":
        if host == "youtu.be" or host.endswith(".youtu.be"): return platform
        if any(path.startswith(p) for p in ("/watch", "/shorts/", "/embed/", "/live/")): return platform
        return None
    if platform == "douyin":
        if host.startswith("v.") or host.startswith("v-"): return platform
        return platform if "/video/" in path else None
    if platform == "kuaishou": return platform if ("/short-video/" in path or "/fw/photo/" in path) else None
    if platform == "vimeo": return platform if re.search(r"/\d+", path) else None
    if platform == "tencent_video": return platform if ("/x/page/" in path or "/x/cover/" in path) else None
    if platform == "youku": return platform if "/v_show/" in path else None
    if platform == "iqiyi": return platform if "/v_" in path else None
    if platform == "xigua": return platform if "/video/" in path else None
    if platform == "ted": return platform if "/talks/" in path else None
    return platform
def is_video_url(url: str) -> bool:
    """是否单条视频页（视频平台 + 视频路径）。"""
    return video_platform(url) is not None
def parse_duration_seconds(value: Any) -> int | None:
    """把视频时长归一成秒。"""
    if value is None or isinstance(value, bool): return None
    if isinstance(value, (int, float)): return int(value) if value >= 0 else None
    text = str(value).strip()
    if not text: return None
    if re.fullmatch(r"\d+(?:\.\d+)?", text): return int(float(text))
    if re.fullmatch(r"\d+(?::\d+){1,2}", text):
        total = 0
        for part in text.split(":"): total = total * 60 + int(part)
        return total
    m = re.search(r"(?:(\d+)\s*(?:小时|时))?\s*(?:(\d+)\s*(?:分钟|分))?\s*(?:(\d+)\s*秒)?", text)
    if m and any(m.groups()): hours = int(m.group(1) or 0); minutes = int(m.group(2) or 0); seconds = int(m.group(3) or 0); return hours * 3600 + minutes * 60 + seconds
    return None
def result_duration_seconds(item: dict[str, Any]) -> int | None:
    """从一条搜索结果里取时长（social_meta 优先，其次顶层与 metrics）。"""
    if not isinstance(item, dict): return None
    for container in (item.get("social_meta"), item, item.get("metrics")):
        if not isinstance(container, dict): continue
        for key in ("duration_seconds", "duration"):
            seconds = parse_duration_seconds(container.get(key))
            if seconds is not None: return seconds
    return None
def is_video_result(item: dict[str, Any]) -> bool:
    """一条结果是否是视频（引擎声明的 content_type 优先，其次 URL 判据）。"""
    if not isinstance(item, dict): return False
    social = item.get("social_meta")
    if isinstance(social, dict) and social.get("content_type") == "video": return True
    return is_video_url(item.get("url") or "")
def filter_video_results(results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """只保留视频结果，返回 (保留, 剔除数)。"""
    kept: list[dict[str, Any]] = []
    dropped = 0
    for item in results:
        if is_video_result(item): kept.append(item)
        else:
            dropped += 1
    return kept, dropped
def filter_duration(results: list[dict[str, Any]], min_seconds: int | None = None, max_seconds: int | None = None) -> tuple[list[dict[str, Any]], int, int]:
    """按时长过滤，返回 (保留, 剔除数, 时长未知且保留数)。"""
    kept: list[dict[str, Any]] = []
    filtered = 0; unknown = 0
    for item in results:
        seconds = result_duration_seconds(item)
        if seconds is None: unknown += 1; kept.append(item); continue
        if min_seconds is not None and seconds < min_seconds: filtered += 1; continue
        if max_seconds is not None and seconds > max_seconds: filtered += 1; continue
        kept.append(item)
    return kept, filtered, unknown
