#!/usr/bin/env python3
"""FxTwitter / FxEmbed 原始客户端（零 Key，只读）。"""
from __future__ import annotations
import json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from typing import Any
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from net_proxy import open_url  # noqa: E402
from url_safety import check_url  # noqa: E402
try:
    from engine_budget import BudgetExhausted as _BudgetExhausted, sleep as _budget_sleep
except ImportError:  # pragma: no cover - 预算模块缺失时退回裸睡眠
    _BudgetExhausted = ()  # type: ignore[assignment,misc]
    _budget_sleep = time.sleep  # type: ignore[assignment]
DEFAULT_BASES = ("https://api.fxtwitter.com", "https://api.fixupx.com")
USER_AGENT = "argo-tweet/1.0 (+https://github.com/taxueseek/argo; FxTwitter read-only)"
_TWEET_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:twitter\.com|x\.com|fxtwitter\.com|fixupx\.com)" r"/(?:i/web/status|[^/\s]+/status)/(\d{1,25})", re.I)
_STATUS_ID_RE = re.compile(r"^\d{1,25}$")
class FxTwitterError(Exception):
    """上游/网络错误。code 为 HTTP 状态码（有则填），status 保留原始串。"""
    def __init__(self, message: str, *, code: int | None = None, status: str | None = None): super().__init__(message); self.code = code; self.status = status
def extract_status_id(text: str, *, min_digits: int = 1) -> str | None:
    """从 URL 或纯 ID 里取 status id；取不到返回 None。"""
    if not text: return None
    m = _TWEET_URL_RE.search(text.strip())
    if m: return m.group(1)
    s = text.strip()
    if _STATUS_ID_RE.match(s) and len(s) >= min_digits: return s
    return None
def http_get(url: str, *, headers: dict[str, str] | None = None, timeout: float = 15, max_retries: int = 2) -> tuple[bytes, int]:
    """GET 一个 URL，带 429/网络重试。发请求前过 SSRF 守卫。"""
    ok, reason = check_url(url)
    if not ok: raise FxTwitterError(f"URL 被安全策略拒绝: {reason}")
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers: hdrs.update(headers)
    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with open_url(req, timeout=timeout) as resp: return resp.read(), int(getattr(resp, "status", 200) or 200)
        except _BudgetExhausted as e:
            raise FxTwitterError(f"budget exhausted: {e}") from e
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code == 429 and attempt < max_retries:
                try:
                    wait = int(e.headers.get("Retry-After", "5"))
                except (TypeError, ValueError):
                    wait = 5
                _budget_sleep(min(wait, 30)); continue
            body = e.read() if hasattr(e, "read") else b""
            raise FxTwitterError(f"HTTP {e.code}: {body[:200]!r}", code=e.code, status=str(e.code)) from e
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            last_err = e
            if attempt < max_retries: _budget_sleep(2 ** attempt + 0.3); continue
            raise FxTwitterError(f"network: {e}") from e
    raise FxTwitterError(f"failed after retries: {last_err}")
def _get_json(path: str, *, bases: tuple[str, ...] = DEFAULT_BASES, timeout: float = 15) -> dict[str, Any]:
    if not path.startswith("/"): path = "/" + path
    errors: list[str] = []
    for base in bases:
        url = base.rstrip("/") + path
        try:
            body, _ = http_get(url, timeout=timeout); data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                errors.append(f"{base}: non-object json")
                continue
            code = data.get("code", 200)
            if code not in (200, None, "200"):
                if str(code).isdigit() and int(code) in (401, 404): raise FxTwitterError(str(data.get("message") or code), code=int(code))
                errors.append(f"{base}: code={code} {data.get('message') or ''}")
                continue
            return data
        except FxTwitterError as e:
            if e.code in (401, 404): raise
            errors.append(f"{base}: {e}")
            continue
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            errors.append(f"{base}: bad json {e}")
            continue
    raise FxTwitterError("; ".join(errors) or "all bases failed")
def get_status(status_id: str, *, timeout: float = 15) -> dict[str, Any]:
    """单条。返回 {raw, status, author, thread?}——主走 FxTwitter/FixupX，失败时回退 vxtwitter 镜像。"""
    try:
        data = _get_json(f"/2/status/{status_id}", timeout=timeout); status = data.get("status") or data.get("tweet") or data
        if not isinstance(status, dict): raise FxTwitterError("missing status object")
        return {"raw": data, "status": status, "author": data.get("author") or status.get("author"), "thread": data.get("thread")}
    except FxTwitterError as fx_err:
        if fx_err.code in (401, 404): raise
        vx_url = f"https://api.vxtwitter.com/i/status/{status_id}"
        try:
            body, _ = http_get(vx_url, timeout=timeout); vdata = json.loads(body.decode("utf-8"))
            if isinstance(vdata, dict) and vdata.get("text") is not None:
                norm = {"id": str(vdata.get("tweetID") or status_id), "url": vdata.get("tweetURL") or f"https://x.com/i/status/{status_id}", "text": vdata.get("text") or "", "created_at": vdata.get("date"), "likes": vdata.get("likes"), "reposts": vdata.get("retweets"), "replies": vdata.get("replies"), "author": {"name": vdata.get("user_name"), "screen_name": vdata.get("user_screen_name")}, "media": {"all": [{"url": u, "type": "video" if str(u).endswith(".mp4") else "photo"} for u in (vdata.get("mediaURLs") or [])]}}
                return {"raw": vdata, "status": norm, "author": norm["author"], "thread": None, "provider": "vxtwitter"}
        except (FxTwitterError, ValueError, TypeError):
            pass
        raise fx_err
def get_thread(status_id: str, *, timeout: float = 15) -> dict[str, Any]:
    """作者连发的串。"""
    data = _get_json(f"/2/thread/{status_id}", timeout=timeout); thread = data.get("thread")
    return {"raw": data, "status": data.get("status") if isinstance(data.get("status"), dict) else {}, "thread": thread if isinstance(thread, list) else [], "author": data.get("author")}
def get_conversation(status_id: str, *, timeout: float = 15) -> dict[str, Any]:
    """对话：主帖 / 串 / 回复分段。"""
    data = _get_json(f"/2/conversation/{status_id}", timeout=timeout)
    return {"raw": data, "status": data.get("status") if isinstance(data.get("status"), dict) else {}, "thread": data.get("thread") if isinstance(data.get("thread"), list) else [], "replies": data.get("replies") if isinstance(data.get("replies"), list) else [], "author": data.get("author"), "cursor": data.get("cursor")}
def _list_page(path: str, *, cursor: str | None = None, timeout: float = 15) -> dict[str, Any]:
    if cursor: sep = "&" if "?" in path else "?"; path = f"{path}{sep}cursor={urllib.parse.quote(cursor)}"
    try:
        data = _get_json(path, timeout=timeout)
    except FxTwitterError as e:
        if e.code == 404: return {"raw": {"code": 404, "results": [], "message": str(e)}, "results": [], "cursor": {}, "code": 404}
        raise
    results = data.get("results")
    if not isinstance(results, list): tweets = data.get("tweets"); results = tweets if isinstance(tweets, list) else []
    return {"raw": data, "results": results, "cursor": data.get("cursor") if isinstance(data.get("cursor"), dict) else {}, "code": data.get("code", 200)}
def _paginate(path: str, *, limit: int = 20, timeout: float = 15, max_pages: int = 5) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    all_results: list[Any] = []
    pages_raw: list[dict[str, Any]] = []
    cursor_bottom: str | None = None
    for _ in range(max_pages):
        page = _list_page(path, cursor=cursor_bottom, timeout=timeout); pages_raw.append(page["raw"]); batch = page["results"] or []; all_results.extend(batch)
        if len(all_results) >= limit: break
        cur = page.get("cursor") or {}; nxt = cur.get("bottom") if isinstance(cur, dict) else None
        if not nxt or not batch or str(nxt) == cursor_bottom: break
        cursor_bottom = str(nxt)
    return {"results": all_results[:limit], "raw_pages": pages_raw, "raw": pages_raw[0] if len(pages_raw) == 1 else {"pages": pages_raw, "code": 200}, "cursor": (pages_raw[-1].get("cursor") if pages_raw else {})}
def get_quotes(status_id: str, *, limit: int = 20, timeout: float = 15) -> dict[str, Any]:
    """引用该帖的 status 列表（是推文，不是用户）。"""
    page = _paginate(f"/2/status/{status_id}/quotes", limit=limit, timeout=timeout)
    return {"raw": page["raw"], "results": [r for r in page["results"] if isinstance(r, dict)], "cursor": page.get("cursor"), "kind": "quotes"}
def get_reposts(status_id: str, *, limit: int = 20, timeout: float = 15) -> dict[str, Any]:
    """转发该帖的用户 profile 列表（是用户，不是推文）。"""
    page = _paginate(f"/2/status/{status_id}/reposts", limit=limit, timeout=timeout)
    return {"raw": page["raw"], "results": [r for r in page["results"] if isinstance(r, dict)], "cursor": page.get("cursor"), "kind": "reposts"}
def get_profile(handle: str, *, timeout: float = 15) -> dict[str, Any]:
    handle = handle.strip().lstrip("@"); data = _get_json(f"/2/profile/{urllib.parse.quote(handle)}", timeout=timeout)
    return {"raw": data, "user": data.get("user") or data.get("profile") or data}
def get_timeline(handle: str, *, limit: int = 20, with_replies: bool = False, timeout: float = 15) -> dict[str, Any]:
    """用户最近推文时间线（吸收自 x-post-reader，零 Key）。"""
    h = urllib.parse.quote(handle.strip().lstrip("@")); q = urllib.parse.urlencode({"count": max(1, min(int(limit), 100)), "with_replies": "1" if with_replies else "0"})
    page = _paginate(f"/2/profile/{h}/statuses?{q}", limit=limit, timeout=timeout)
    return {"raw": page["raw"], "results": [r for r in page["results"] if isinstance(r, dict)], "cursor": page.get("cursor"), "kind": "timeline"}
def get_user_media(handle: str, *, limit: int = 20, timeout: float = 15) -> dict[str, Any]:
    """用户带媒体帖子列表（吸收自 x-post-reader，零 Key）。"""
    h = urllib.parse.quote(handle.strip().lstrip("@")); page = _paginate(f"/2/profile/{h}/media?count={max(1, min(int(limit), 100))}", limit=limit, timeout=timeout)
    return {"raw": page["raw"], "results": [r for r in page["results"] if isinstance(r, dict)], "cursor": page.get("cursor"), "kind": "media"}
def get_followers(handle: str, *, limit: int = 50, timeout: float = 15) -> dict[str, Any]:
    """用户粉丝列表（吸收自 x-post-reader，零 Key）。"""
    h = urllib.parse.quote(handle.strip().lstrip("@")); page = _paginate(f"/2/profile/{h}/followers?count={max(1, min(int(limit), 100))}", limit=limit, timeout=timeout)
    return {"raw": page["raw"], "results": [it.get("user") if isinstance(it.get("user"), dict) else it for it in page["results"] if isinstance(it, dict)], "cursor": page.get("cursor"), "kind": "followers"}
def get_following(handle: str, *, limit: int = 50, timeout: float = 15) -> dict[str, Any]:
    """用户关注列表（吸收自 x-post-reader，零 Key）。"""
    h = urllib.parse.quote(handle.strip().lstrip("@")); page = _paginate(f"/2/profile/{h}/following?count={max(1, min(int(limit), 100))}", limit=limit, timeout=timeout)
    return {"raw": page["raw"], "results": [it.get("user") if isinstance(it.get("user"), dict) else it for it in page["results"] if isinstance(it, dict)], "cursor": page.get("cursor"), "kind": "following"}
def get_trending(*, limit: int = 20, timeout: float = 15) -> dict[str, Any]:
    """X 热门话题（吸收自 x-post-reader，零 Key）。"""
    data = _get_json(f"/2/trends?count={max(1, min(int(limit), 50))}", timeout=timeout)
    trends = data.get("trends") if isinstance(data.get("trends"), list) else []
    return {"raw": data, "results": trends[:limit], "kind": "trending"}
def search_users(query: str, *, limit: int = 20, timeout: float = 15) -> dict[str, Any]:
    """搜 X 用户（吸收自 x-post-reader，零 Key）。"""
    q = urllib.parse.urlencode({"q": query, "count": max(1, min(int(limit), 100))})
    page = _paginate(f"/2/search/users?{q}", limit=limit, timeout=timeout)
    return {"raw": page["raw"], "results": [it.get("user") if isinstance(it.get("user"), dict) else it for it in page["results"] if isinstance(it, dict)], "cursor": page.get("cursor"), "kind": "search_users"}
def pick_video_url(video: dict[str, Any], quality: str = "max") -> tuple[str | None, dict[str, Any] | None]:
    """从 video 对象选一个可下载 URL（优先 mp4，跳过 m3u8）。quality: max|min|720。"""
    formats = video.get("formats") if isinstance(video.get("formats"), list) else []
    mp4s: list[dict[str, Any]] = []
    for f in formats:
        if not isinstance(f, dict): continue
        url = f.get("url") or ""
        if not url: continue
        container = (f.get("container") or "").lower()
        if container == "mp4" or url.endswith(".mp4") or "vid/avc1" in url: mp4s.append(f)
    def bitrate(f: dict) -> int:
        try:
            return int(f.get("bitrate") or 0)
        except (TypeError, ValueError):
            return 0
    if mp4s:
        if quality == "min": chosen = min(mp4s, key=bitrate)
        elif quality == "720": ordered = sorted(mp4s, key=bitrate); chosen = ordered[len(ordered) // 2]
        else:
            chosen = max(mp4s, key=bitrate)
        return chosen.get("url"), chosen
    top = video.get("url")
    if top and ".m3u8" not in str(top): return str(top), {"url": top, "container": "mp4"}
    return None, None
def iter_photos(status: dict[str, Any]) -> list[dict[str, Any]]:
    """推文里的图片（media.photos 优先，否则从 media.all 里筛）。"""
    media = status.get("media") if isinstance(status.get("media"), dict) else {}; photos = media.get("photos") or []
    if photos: return [p for p in photos if isinstance(p, dict)]
    out = []
    for item in media.get("all") or []:
        if not isinstance(item, dict): continue
        if item.get("duration") or item.get("formats"):
            continue  # 视频/gif 也躺在 all 里
        if item.get("url") and "video" not in (item.get("type") or ""): out.append(item)
    return out
def iter_videos(status: dict[str, Any]) -> list[dict[str, Any]]:
    """推文里的视频/gif。"""
    media = status.get("media") if isinstance(status.get("media"), dict) else {}; videos = media.get("videos") or []
    if videos: return [v for v in videos if isinstance(v, dict)]
    out = []
    for item in media.get("all") or []:
        if isinstance(item, dict) and (item.get("type") in ("video", "gif") or item.get("formats") or item.get("duration")): out.append(item)
    return out
_BARE_ARTICLE_LINK_RE = re.compile(r"^(?:https?://(?:t\.co/\w+|(?:www\.)?x\.com/i/article/\d+)\s*)+$", re.I)
def expand_tco_links(text: str, links: list[tuple[str, str]]) -> str:
    """单遍最长优先展开 t.co 短链，防止已展开 URL 内含 t.co 时被二次替换。"""
    if not text or not links: return text
    by_tco = {t: u for t, u in links if isinstance(t, str) and isinstance(u, str) and t.startswith("https://t.co/") and u}
    if not by_tco: return text
    pattern = re.compile("|".join(re.escape(k) for k in sorted(by_tco, key=len, reverse=True)))
    return pattern.sub(lambda m: by_tco[m.group(0)], text)
def parent_status_id(status: dict[str, Any]) -> str | None:
    """提取推文的直接父帖 ID（兼容 FxTwitter replying_to dict 与 GraphQL 字段）。"""
    if not isinstance(status, dict): return None
    rep = status.get("replying_to")
    if isinstance(rep, dict):
        sid = rep.get("status") or rep.get("status_id")
        if isinstance(sid, str) and sid.isdigit(): return sid
    for key in ("replying_to_status", "replying_to_status_id", "in_reply_to_status_id_str", "parent"):
        val = status.get(key)
        if isinstance(val, str) and val.isdigit(): return val
    return None
def iter_embedded_quotes(status: dict[str, Any], *, max_depth: int = 5) -> list[dict[str, Any]]:
    """提取推文内嵌的正向引用对象链（区别于反向 /quotes 列表）。"""
    out: list[dict[str, Any]] = []; seen: set[str] = set(); cur = status
    for _ in range(max_depth):
        q = cur.get("quote") if isinstance(cur, dict) else None
        if not isinstance(q, dict): break
        qid = str(q.get("id") or "")
        if qid and qid in seen: break
        if qid: seen.add(qid)
        out.append(q); cur = q
    return out
def status_text(status: dict[str, Any]) -> str:
    if not isinstance(status, dict): return ""
    text = (status.get("text") or "").strip() if isinstance(status.get("text"), str) else ""
    article = status.get("article")
    if isinstance(article, dict) and (not text or _BARE_ARTICLE_LINK_RE.fullmatch(text)):
        from x_article_fetch import extract_article_markdown
        art_md = extract_article_markdown(article)
        if art_md: return art_md
    raw_text = status.get("raw_text")
    if text and isinstance(raw_text, dict) and "https://t.co/" in text:
        pairs = []
        for f in raw_text.get("facets") or []:
            if isinstance(f, dict) and f.get("original") and f.get("replacement"):
                pairs.append((str(f["original"]), str(f["replacement"])))
        if pairs: text = expand_tco_links(text, pairs)
    return text
