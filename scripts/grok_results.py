"""xAI Responses API 搜索结果。只认结构化来源，不把生成文本当帖子或网页原文。"""

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from url_optimize import normalize_url
from url_safety import host_is_private_name, is_private_ip

_COUNTERS = {
    "grok_web": ("web_search_calls",),
    "grok_x": ("x_search_calls", "x_posts_fetched", "x_users_fetched"),
}
_X_TOOLS = ("x_keyword_search", "x_semantic_search", "x_user_search", "x_thread_fetch")
_X_EPOCH_MS = 1_288_834_974_657
_POST = re.compile(r"/([a-zA-Z0-9_]{1,15})/status/([1-9][0-9]{0,18})/?")
_INLINE = re.compile(r"\[\[[0-9]+\]\]\((https?://[^\s)]+)\)")


def _validate(data, engine):
    if not isinstance(data, dict) or engine not in _COUNTERS:
        raise ValueError("Invalid Grok response")
    if data.get("status") != "completed" or data.get("error") or data.get("incomplete_details"):
        raise ValueError("Grok response not completed")
    if not isinstance(data.get("output"), list):
        raise ValueError("Invalid Grok output")
    usage = data.get("usage")
    counts = usage.get("server_side_tool_usage_details") if isinstance(usage, dict) else None
    ran = isinstance(counts, dict) and any(type(counts.get(k)) is int and counts[k] > 0 for k in _COUNTERS[engine])
    for item in data["output"]:
        if not isinstance(item, dict) or item.get("status", "completed") != "completed" or item.get("error"):
            raise ValueError("Grok output not completed")
        if engine == "grok_web":
            ran |= item.get("type") == "web_search_call"
        else:
            ran |= item.get("type") == "custom_tool_call" and item.get("name") in _X_TOOLS
    if not ran:
        raise ValueError("Grok search tool not called")


def _annotations(output):
    for item in output:
        if item.get("type") != "message":
            continue
        if not isinstance(item.get("content"), list):
            raise ValueError("Invalid Grok message")
        for block in item["content"]:
            if not isinstance(block, dict) or block.get("type") != "output_text":
                continue
            text = block.get("text", "")
            notes = block.get("annotations", [])
            if not isinstance(text, str) or not isinstance(notes, list):
                raise ValueError("Invalid Grok annotations")
            # 关闭内联引用时 annotations 也可能列出仅浏览过的来源。
            lines = {}
            for line in text.splitlines():
                start, summary = 0, ""
                for match in _INLINE.finditer(line):
                    summary = line[start : match.start()].strip() or summary
                    lines.setdefault(match[1], summary)
                    start = match.end()
            for note in notes:
                if not isinstance(note, dict) or not isinstance(note.get("url"), str):
                    continue
                url = note["url"]
                summary = lines.get(url, "")
                start, end = note.get("start_index"), note.get("end_index")
                if not summary and type(start) is int and type(end) is int and 0 <= start < end <= len(text):
                    summary = _INLINE.sub("", text[text.rfind("\n", 0, start) + 1 : start]).strip()
                yield url, note.get("title"), summary


def _post(parts, created_at):
    match = _POST.fullmatch(parts.path)
    if not match or parts.netloc.lower() not in ("x.com", "twitter.com", "www.x.com", "www.twitter.com"):
        return None
    handle, tid = match.groups()
    if int(tid) >= 1 << 63:
        return None
    row = {"url": f"https://x.com/{handle}/status/{tid}", "tweet_id": tid, "title": f"X 帖子 {tid}"}
    if handle.lower() != "i":
        row["author"] = handle
    # Snowflake 高 41 位是相对 X 纪元的毫秒数；排除早期顺序 ID 和响应时间之后的日期。
    stamp = ((int(tid) >> 22) + _X_EPOCH_MS) / 1000
    if (
        len(tid) >= 16
        and isinstance(created_at, (int, float))
        and stamp < created_at + 1 <= (_X_EPOCH_MS + 2**41) / 1000
    ):
        row["published_at"] = datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="milliseconds")
    return row


def _result(url, title, engine, created_at):
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\\]", url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.username is not None or parts.port == 0:
            return None
    except ValueError:
        return None
    if engine == "grok_x":
        return _post(parts, created_at)
    host = parts.hostname or ""
    if host_is_private_name(host) or is_private_ip(host):
        return None
    label = title.strip() if isinstance(title, str) else ""
    return {"url": url, "title": label or host + parts.path}


def parse_results(data: dict, engine: str, n: int) -> list[dict]:
    """优先收录回答中的标注；顶层 citations 包含未引用的来源，仅作兜底。"""
    _validate(data, engine)
    citations = data.get("citations", [])
    if not isinstance(citations, list):
        raise ValueError("Invalid Grok citations")
    rows = {}
    for sources in (_annotations(data["output"]), ((url, None, "") for url in citations)):
        for url, title, summary in sources:
            row = _result(url, title, engine, data.get("created_at"))
            if not row:
                continue
            key = row.get("tweet_id") or normalize_url(url)
            row["source"] = engine
            row["snippet"] = (
                f"Grok 生成摘要（非原文）：{summary[:300]}" if summary else "Grok 检索线索（未定位直接引用）"
            )
            first = rows.setdefault(key, row)
            if "author" in row and "author" not in first:
                first.update(author=row["author"], url=row["url"])
        if rows:
            break
    return list(rows.values())[: max(0, n)]
