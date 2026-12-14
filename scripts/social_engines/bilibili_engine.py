#!/usr/bin/env python3
"""B站搜索引擎"""
from __future__ import annotations
import html, json, os, re, sys, urllib.parse
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from search_outcome import make_error_outcome  # noqa: E402
from net_proxy import http_get  # noqa: E402
from video_meta import parse_duration_seconds  # noqa: E402
_TZ_CN = timezone(timedelta(hours=8))
def _duration_bucket(min_seconds, max_seconds):
    if min_seconds is None and max_seconds is None: return None
    if min_seconds is None: return 1 if max_seconds <= 600 else None
    if max_seconds is None: return 4 if min_seconds >= 3600 else None
    if min_seconds >= 3600: return 4
    if 600 <= min_seconds and max_seconds <= 1800: return 2
    if 1800 <= min_seconds and max_seconds <= 3600: return 3
    if max_seconds <= 600: return 1
    return None
def _format_play(count) -> str:
    try:
        n = int(count)
    except (TypeError, ValueError):
        return ""
    if n >= 10000:
        text = f"{n / 10000:.1f}万"
        return text.replace(".0万", "万")
    return str(n)
def _published_iso(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts), tz=_TZ_CN).isoformat()
    except (TypeError, ValueError, OSError):
        return ""
def _clean_title(raw: str) -> str: text = re.sub(r"<[^>]+>", "", raw or ""); return html.unescape(text).strip()
def _snippet_of(item: dict, title: str) -> str:
    meta = []; author = (item.get("author") or "").strip(); duration = (item.get("duration") or "").strip(); play = _format_play(item.get("play"))
    if author: meta.append(f"UP主 {author}")
    if duration: meta.append(f"时长 {duration}")
    if play: meta.append(f"播放 {play}")
    desc = (item.get("description") or "").strip(); parts = meta + ([desc] if desc else [])
    return " · ".join(parts)[:300] or title[:300]
def search(query: str, n: int = 5, min_duration=None, max_duration=None) -> list[dict]:
    """通过 B站搜索 API 搜索。"""
    bucket = _duration_bucket(min_duration, max_duration); filtered = min_duration is not None or max_duration is not None; pages = 3 if filtered and bucket is None else 1; page_size = 20 if pages > 1 else min(20, max(n, 1))
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36", "Referer": "https://www.bilibili.com"}
    results: list[dict] = []
    seen: set[str] = set()
    last_error: Exception | None = None
    for page in range(1, pages + 1):
        params = {"keyword": query, "page": page, "pagesize": page_size}
        if bucket is not None: params["duration"] = bucket
        url = ("https://api.bilibili.com/x/web-interface/search/all/v2?" + urllib.parse.urlencode(params))
        try:
            body, _ = http_get(url, headers, timeout=10, max_retries=2); data = json.loads(body.decode("utf-8"))
        except Exception as e:
            last_error = e; break
        for item in _parse_bilibili_response(data, n, min_duration=min_duration, max_duration=max_duration):
            url_key = item.get("url") or ""
            if url_key in seen: continue
            seen.add(url_key); results.append(item)
        if len(results) >= n: break
    if results: return results[:n]
    if last_error is not None: return make_error_outcome("bilibili", f"bilibili {type(last_error).__name__}: {last_error}", source="bilibili")
    return []
def _parse_bilibili_response(data: dict, n: int, min_duration=None, max_duration=None) -> list[dict]:
    results = []; data_data = data.get("data", {})
    for result_type in data_data.get("result", []):
        if result_type.get("result_type") != "video": continue
        for item in result_type.get("data", []):
            duration_text = item.get("duration", ""); seconds = parse_duration_seconds(duration_text)
            if seconds is not None:
                if min_duration is not None and seconds < min_duration: continue
                if max_duration is not None and seconds > max_duration: continue
            title = _clean_title(item.get("title", "")); play = item.get("play", 0)
            results.append({
                "title": title[:100] + ("..." if len(title) > 100 else ""),
                "url": f"https://www.bilibili.com/video/{item.get('bvid', '')}",
                "snippet": _snippet_of(item, title),
                "source": "bilibili",
                "score": max(1.0 - len(results) * 0.1, 0.1),
                "social_meta": {"platform": "bilibili", "content_type": "video", "author": item.get("author", ""), "duration": duration_text, "duration_seconds": seconds, "play_count": play, "danmu_count": item.get("video_review", 0), "like_count": item.get("like", 0), "favorite_count": item.get("favorites", 0), "coin_count": item.get("coin", 0), "share_count": item.get("share", 0), "published_at": _published_iso(item.get("pubdate")), "bvid": item.get("bvid", "")}
            })
            if len(results) >= n: break
        if len(results) >= n: break
    return results
def main():
    import argparse
    parser = argparse.ArgumentParser(description="Bilibili search engine"); parser.add_argument("action", nargs="?", default="search"); parser.add_argument("query", nargs="?"); parser.add_argument("-n", type=int, default=5)
    parser.add_argument("--min-duration", type=int, default=None, help="最小时长（秒）"); parser.add_argument("--max-duration", type=int, default=None, help="最大时长（秒）"); parser.add_argument("--json", action="store_true"); args = parser.parse_args()
    if not args.query: print("[]"); return
    results = search(args.query, args.n, min_duration=args.min_duration, max_duration=args.max_duration)
    if args.json: print(json.dumps(results, ensure_ascii=False))
    else:
        for i, r in enumerate(results, 1):
            print(f"### {i}. {r['title']}")
            print(f"- **URL**: {r['url']}")
            print(f"- {r['snippet'][:200]}")
            print()
if __name__ == "__main__": main()
