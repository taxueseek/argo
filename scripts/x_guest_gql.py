#!/usr/bin/env python3
"""x_guest_gql.py — X 未认证 Guest GraphQL 精读热备通道（零登录、零 Key、纯标准库）。

定位：作为 FxTwitter 的独立源站降级通道（单帖 / 作者串 / X Article），
复用 Argo 统一的 net_proxy（代理与预算）与 url_safety（SSRF 防护）。
核心协议与 queryId 自愈机制借鉴自 nyanshiba/muse-tan（MIT）。
"""
from __future__ import annotations

import html as htmlmod
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fxtwitter_api import expand_tco_links  # noqa: E402
from net_proxy import open_url  # noqa: E402
from url_safety import check_url  # noqa: E402
from x_article_fetch import extract_article_markdown  # noqa: E402

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
# X Web 客户端公开 App Bearer（非用户凭据，配 guest token 仅读公开数据）
PUBLIC_WEB_BEARER = (
    "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs"
    "%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)
QUERY_IDS: dict[str, str] = {
    "TweetResultByRestId": "crh53lQpIWmyLnuFHbQZBA",
    "TweetDetail": "iWMJEy_rWIJ0kgAUcIY2Og",
    "ArticleByTweetId": "cdlQRFp3jA0rkHZOQqZM7Q",
}
_RID_RELAY_FLAGS = (
    "__relay_internal__pv__xclientsfeaturesappviewerisloggedinrelayprovider",
    "__relay_internal__pv__replydownvoteenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetcomponentspostctapostctafetchenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetcomponentsgrokanalyzepostrelayprovider",
    "__relay_internal__pv__xclientsfeaturestranslationgroktranslatedpostenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestranslationnoteautotranslationenabledrelayprovider",
    "__relay_internal__pv__brandpartnerlabelenabledrelayprovider",
    "__relay_internal__pv__brandpartnerreviewenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetcomponentsmediavideochaptersfetchenabledrelayprovider",
    "__relay_internal__pv__composerv2enabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetliveeventpostcontextliveeventpostcontextenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetsportspostcontextenabledrelayprovider",
)
_DETAIL_RELAY_FLAGS = (
    _RID_RELAY_FLAGS[0],
    "__relay_internal__pv__xclientsfeaturestweetcomponentssupplementaryframeenabledrelayprovider",
    *_RID_RELAY_FLAGS[1:],
    "__relay_internal__pv__timelineuserbioautotranslationrelayprovider",
)
_UNAVAILABLE_KINDS: dict[str, tuple[str, str]] = {
    "Protected": ("protected", "protected account"),
    "Suspended": ("suspended", "suspended account"),
    "NsfwLoggedOut": ("sensitive", "sensitive content (login required)"),
    "NsfwViewerHasNoStatedAge": ("sensitive", "sensitive content (age restricted)"),
    "NsfwViewerIsUnderage": ("sensitive", "sensitive content (age restricted)"),
    "Blocked": ("blocked", "blocked"),
    "Bounced": ("rules_violation", "rules violation"),
    "BounceDeleted": ("rules_violation", "rules violation"),
    "ExclusiveTweet": ("subscribers_only", "subscribers only"),
    "PremiumTweet": ("subscribers_only", "subscribers only"),
}
_MAX_BODY_BYTES = 16 * 1024 * 1024
_QUERY_REFRESH_COOLDOWN_S = 60.0
_QUERY_REFRESH_CHUNK_CAP = 25
_PARENT_WALK_CAP = 50
_guest_token: str | None = None
_last_refresh_at: float = 0.0


class XGuestGqlError(Exception):
    """Guest GraphQL 调用或帖子不可用错误（带细粒度 kind 分类）。"""

    def __init__(self, detail: str, *, kind: str = "transport_error", status: int | None = None):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.status = status


def _obj(v: Any) -> dict[str, Any]: return v if isinstance(v, dict) else {}
def _arr(v: Any) -> list[Any]: return v if isinstance(v, list) else []
def _str(v: Any) -> str | None: return v if isinstance(v, str) else None
def _int(v: Any) -> int | None: return v if isinstance(v, int) and not isinstance(v, bool) else None
def _valid_id(v: Any) -> str | None: return v if isinstance(v, str) and re.fullmatch(r"[0-9]+", v) else None
def _id_key(pid: str) -> tuple[int, str]: return (len(pid), pid)


def _http_request(url: str, *, method: str = "GET", headers: dict[str, str] | None = None,
                  timeout: float = 15.0, max_bytes: int = _MAX_BODY_BYTES) -> tuple[int, bytes]:
    ok, reason = check_url(url)
    if not ok:
        raise XGuestGqlError(f"URL 被安全策略拒绝: {reason}", kind="policy_refused")
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with open_url(req, timeout=timeout) as resp:
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise XGuestGqlError(f"响应超过 {max_bytes} 字节上限", kind="response_too_large")
            return int(getattr(resp, "status", 200) or 200), data
    except urllib.error.HTTPError as e:
        body = e.read(65536) if hasattr(e, "read") else b""
        return int(e.code), body
    except XGuestGqlError:
        raise
    except Exception as e:
        raise XGuestGqlError(f"network: {e}", kind="transport_error") from e


def _activate_guest_token(timeout: float = 15.0) -> str:
    status, body = _http_request(
        "https://api.twitter.com/1.1/guest/activate.json",
        method="POST",
        headers={"authorization": f"Bearer {PUBLIC_WEB_BEARER}", "user-agent": BROWSER_UA},
        timeout=timeout,
    )
    if status != 200:
        raise XGuestGqlError(f"guest token activation HTTP {status}", kind=f"http_{status}", status=status)
    try:
        token = json.loads(body.decode("utf-8", "replace")).get("guest_token")
    except Exception as e:
        raise XGuestGqlError(f"guest token JSON 解析失败: {e}", kind="transport_error") from e
    if not isinstance(token, str) or not token:
        raise XGuestGqlError("guest token 缺失", kind="transport_error")
    return token


def _get_guest_token(force: bool = False, timeout: float = 15.0) -> str:
    global _guest_token
    if force:
        _guest_token = None
    if not _guest_token:
        _guest_token = _activate_guest_token(timeout=timeout)
    return _guest_token


def _extract_query_ids(js_text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r"params:\{id:`([^`]+)`,metadata:\{\},name:`([^`]+)`,operationKind:`query`", js_text):
        out[m.group(2)] = m.group(1)
    return out


def _chunk_hrefs(page_html: str) -> list[str]:
    m = re.search(r'routeChunkHrefs":\s*(\[[^\]]*\])', page_html)
    if not m:
        return []
    hrefs = re.findall(r"https://abs\.twimg\.com/[^\"\\\s]+\.js", m.group(1))
    return list(dict.fromkeys(hrefs))[:_QUERY_REFRESH_CHUNK_CAP]


def _refresh_query_ids(seed_id: str, timeout: float = 15.0) -> bool:
    global _last_refresh_at
    now = time.monotonic()
    if now - _last_refresh_at < _QUERY_REFRESH_COOLDOWN_S:
        return False
    _last_refresh_at = now
    deadline = now + max(3.0, timeout)
    try:
        status, body = _http_request(
            f"https://x.com/x/status/{urllib.parse.quote(seed_id, safe='')}",
            headers={"user-agent": BROWSER_UA, "accept": "text/html,*/*;q=0.8", "accept-language": "en"},
            timeout=min(10.0, deadline - time.monotonic()),
        )
    except XGuestGqlError:
        return False
    if status != 200:
        return False
    updated = False
    found: dict[str, str] = {}
    for href in _chunk_hrefs(body.decode("utf-8", "replace")):
        rem = deadline - time.monotonic()
        if rem <= 1.0:
            break
        try:
            cs, cb = _http_request(
                href,
                headers={"user-agent": BROWSER_UA, "accept": "application/javascript,*/*;q=0.8"},
                timeout=min(6.0, rem),
                max_bytes=32 * 1024 * 1024,
            )
        except XGuestGqlError:
            continue
        if cs != 200:
            continue
        for name, qid in _extract_query_ids(cb.decode("utf-8", "replace")).items():
            if name in QUERY_IDS:
                found[name] = qid
        if len(found) == len(QUERY_IDS):
            break
    for name, qid in found.items():
        if QUERY_IDS[name] != qid:
            QUERY_IDS[name] = qid
            updated = True
    return updated


def _token_rejected(status: int, data: Any) -> bool:
    if status == 403:
        return True
    errors = data.get("errors") if isinstance(data, dict) else None
    return any(isinstance(e, dict) and e.get("code") in (239, 32) for e in (errors or []))


def _gql_once(op: str, query_id: str, variables: dict[str, Any], guest: str, timeout: float) -> tuple[int, Any]:
    params = "variables={}&features={}".format(
        urllib.parse.quote(json.dumps(variables, separators=(",", ":")), safe=""),
        urllib.parse.quote("{}", safe=""),
    )
    url = f"https://x.com/i/api/graphql/{query_id}/{op}?{params}"
    status, body = _http_request(
        url,
        headers={
            "authorization": f"Bearer {PUBLIC_WEB_BEARER}",
            "x-guest-token": guest,
            "user-agent": BROWSER_UA,
            "accept": "application/json",
        },
        timeout=timeout,
    )
    try:
        return status, json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return status, None


def gql(op: str, variables: dict[str, Any], seed_id: str, *, timeout: float = 15.0) -> dict[str, Any]:
    guest = _get_guest_token(timeout=timeout)
    status, data = _gql_once(op, QUERY_IDS[op], variables, guest, timeout)
    if _token_rejected(status, data):
        guest = _get_guest_token(force=True, timeout=timeout)
        status, data = _gql_once(op, QUERY_IDS[op], variables, guest, timeout)
    if status in (404, 422):
        before = QUERY_IDS[op]
        if _refresh_query_ids(seed_id, timeout=timeout) and QUERY_IDS[op] != before:
            status, data = _gql_once(op, QUERY_IDS[op], variables, guest, timeout)
    if status != 200:
        raise XGuestGqlError(f"HTTP {status}", kind=f"http_{status}", status=status)
    if not isinstance(data, dict):
        raise XGuestGqlError("invalid JSON", kind="transport_error")
    if data.get("errors") and data.get("data") is None:
        msg = str((data["errors"][0] or {}).get("message") or "graphql error") if isinstance(data["errors"], list) and data["errors"] else "graphql error"
        raise XGuestGqlError(msg[:160], kind="graphql_error")
    return data


def _rid_vars(rest_id: str) -> dict[str, Any]:
    return {"restId": rest_id, "withFocalTweet": False, **{k: False for k in _RID_RELAY_FLAGS}}


def _detail_vars(focal_id: str) -> dict[str, Any]:
    return {
        "focalTweetId": focal_id,
        "rankingMode": "Relevance",
        "referrer": "tweet",
        "withRuxInjections": False,
        "withFocalTweet": True,
        **{k: False for k in _DETAIL_RELAY_FLAGS},
    }


def _created_at_iso(details: dict[str, Any]) -> str | None:
    ms = details.get("created_at_ms")
    if not isinstance(ms, (int, float)) or isinstance(ms, bool):
        return None
    try:
        dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{int(ms) % 1000:03d}Z"
    except (OverflowError, OSError, ValueError):
        return None


def _user_info(obj: dict[str, Any]) -> dict[str, Any]:
    user = _obj(_obj(_obj(obj.get("core")).get("user_results")).get("result"))
    ucore, uleg = _obj(user.get("core")), _obj(user.get("legacy"))
    handle = _str(ucore.get("screen_name")) or _str(uleg.get("screen_name")) or ""
    name = _str(ucore.get("name")) or _str(uleg.get("name")) or ""
    return {"screen_name": handle, "name": name, "url": f"https://x.com/{handle}" if handle else None}


def _collect_links_and_media(obj: dict[str, Any], index_texts: list[str]) -> tuple[list[tuple[str, str]], dict[str, list[dict[str, Any]]]]:
    links: list[tuple[str, str]] = []; seen: set[str] = set()
    def _add(tco: Any, url: Any) -> None:
        if isinstance(tco, str) and isinstance(url, str) and tco.startswith("https://t.co/") and url and tco not in seen:
            seen.add(tco); links.append((tco, url))
    for raw in _arr(obj.get("url_entities")):
        u = _obj(raw); _add(u.get("url"), u.get("expanded_url"))
    note = _obj(_obj(_obj(obj.get("note_tweet")).get("note_tweet_results")).get("result"))
    es = _obj(note.get("entity_set"))
    for raw in _arr(es.get("urls")): u = _obj(raw); _add(u.get("url"), u.get("expanded_url"))
    for raw in _arr(es.get("media")): m = _obj(raw); _add(m.get("url"), m.get("expanded_url") or m.get("media_url_https"))
    for raw in _arr(_obj(_obj(obj.get("legacy")).get("entities")).get("urls")): u = _obj(raw); _add(u.get("url"), u.get("expanded_url"))
    photos: list[dict[str, Any]] = []; videos: list[dict[str, Any]] = []; all_media: list[dict[str, Any]] = []
    for raw in _arr(obj.get("media_entities2")):
        m = _obj(raw); murl = _str(m.get("media_url_https")); exp = _str(m.get("expanded_url")); url = exp or murl
        tco = _str(m.get("url")); indices = _arr(m.get("indices"))
        if not tco and len(indices) >= 2:
            s0, s1 = _int(indices[0]), _int(indices[1])
            if s0 is not None and s1 is not None and s1 > s0:
                for tx in index_texts:
                    sl = tx[s0:s1]
                    if re.fullmatch(r"https://t\.co/\w+", sl): tco = sl; break
        if tco and url: _add(tco, url)
        mtype = m.get("type")
        if mtype == "photo" and murl:
            info = _obj(m.get("original_info"))
            item = {"type": "photo", "url": murl, "width": _int(info.get("width")), "height": _int(info.get("height"))}
            photos.append(item); all_media.append(item)
        elif mtype in ("video", "animated_gif"):
            variants = _arr(_obj(m.get("video_info")).get("variants"))
            fmts = [{"url": v.get("url"), "container": "mp4" if "mp4" in str(v.get("content_type") or "") else "m3u8", "bitrate": v.get("bitrate") or 0} for v in variants if isinstance(v, dict) and v.get("url")]
            item = {"type": "video" if mtype == "video" else "gif", "url": fmts[0]["url"] if fmts else murl, "formats": fmts}
            videos.append(item); all_media.append(item)
    return links, {"all": all_media, "photos": photos, "videos": videos}


def _parse_result(result: Any, id_hint: str | None = None) -> tuple[str, dict[str, Any]]:
    if not isinstance(result, dict):
        return "unavailable", {"kind": "reason_unknown", "detail": "reason unknown", "id": _valid_id(id_hint)}
    obj = result; visibility = None
    for _ in range(6):
        if obj.get("__typename") in ("TweetWithVisibilityResults", "TweetPreviewDisplay"):
            inter = _obj(obj.get("tweet_interstitial")) or _obj(obj.get("contextualTweetInterstitial"))
            if inter and not visibility:
                disp = _str(inter.get("display_type"))
                txt = _str(_obj(inter.get("text")).get("text")) or _str(_obj(inter.get("notice")).get("text"))
                visibility = f"visibility restricted ({disp})" if disp else (htmlmod.unescape(txt) if txt else "visibility restricted")
            nxt = obj.get("tweet")
            if not isinstance(nxt, dict): break
            obj = nxt; continue
        break
    typename = obj.get("__typename")
    if typename == "TweetUnavailable":
        kind, detail = _UNAVAILABLE_KINDS.get(str(obj.get("unavailable_reason") or ""), ("reason_unknown", str(obj.get("unavailable_reason") or "reason unknown")))
        return "unavailable", {"kind": kind, "detail": detail, "id": _valid_id(obj.get("rest_id")) or _valid_id(id_hint)}
    if typename == "TweetTombstone":
        tomb = _obj(obj.get("tombstone"))
        raw = _str(_obj(tomb.get("text")).get("text")) or _str(_obj(_obj(tomb.get("blurredMediaTombstone")).get("text")).get("text"))
        if raw:
            txt = htmlmod.unescape(raw)
            kind = "sensitive" if re.search(r"age-restricted", txt, re.I) else "tombstone"
            return "unavailable", {"kind": kind, "detail": txt[:160], "id": _valid_id(obj.get("rest_id")) or _valid_id(id_hint)}
        return "unavailable", {"kind": "reason_unknown", "detail": "reason unknown", "id": _valid_id(obj.get("rest_id")) or _valid_id(id_hint)}
    if typename and typename != "Tweet" and not (obj.get("details") or obj.get("core") or obj.get("legacy")):
        return "unavailable", {"kind": "reason_unknown", "detail": "reason unknown", "id": _valid_id(obj.get("rest_id")) or _valid_id(id_hint)}

    pid = _valid_id(obj.get("rest_id")) or _valid_id(id_hint) or ""
    details = _obj(obj.get("details")); counts = _obj(obj.get("counts"))
    note = _obj(_obj(_obj(obj.get("note_tweet")).get("note_tweet_results")).get("result"))
    raw_note = _str(note.get("text"))
    raw_text = _str(details.get("full_text")) or _str(_obj(obj.get("legacy")).get("full_text")) or ""
    links, media = _collect_links_and_media(obj, [s for s in (raw_note, raw_text) if s])
    body_text = expand_tco_links(htmlmod.unescape(raw_note or raw_text), links)
    author = _user_info(obj)
    parent = _valid_id(_obj(obj.get("reply_to_results")).get("rest_id")) or _valid_id(_obj(obj.get("legacy")).get("in_reply_to_status_id_str"))
    art_res = _obj(_obj(_obj(obj.get("article")).get("article_results")).get("result"))
    art_obj = art_res if art_res else None
    quote_obj = None
    qwrap = _obj(obj.get("quoted_tweet_results"))
    if qwrap.get("result"):
        qkind, qval = _parse_result(qwrap.get("result"), _valid_id(qwrap.get("rest_id")))
        if qkind == "tweet" and qval.get("id"): quote_obj = qval
    st: dict[str, Any] = {
        "id": pid,
        "url": f"https://x.com/{author['screen_name'] or 'i/web'}/status/{pid}" if pid else "",
        "text": body_text,
        "created_at": _created_at_iso(details),
        "likes": _int(counts.get("favorite_count")),
        "reposts": _int(counts.get("retweet_count")),
        "replies": _int(counts.get("reply_count")),
        "views": _int(_obj(obj.get("views")).get("count")),
        "author": author,
        "media": media,
        "is_note_tweet": raw_note is not None,
        "is_article": art_obj is not None,
        "article": art_obj,
        "replying_to": {"status": parent} if parent else None,
        "quote": quote_obj,
        "visibility": visibility,
        "provider": "x_guest_gql",
    }
    if art_obj:
        art_md = extract_article_markdown(art_obj)
        if art_md and (not st["text"] or st["text"].startswith("https://t.co/") or "x.com/i/article/" in st["text"]):
            st["text"] = art_md
    return "tweet", st


def fetch_article_body(status_id: str, seed_id: str, *, timeout: float = 15.0) -> str:
    data = gql("ArticleByTweetId", {"restId": status_id}, seed_id, timeout=timeout)
    container = _obj(_obj(data.get("data")).get("tweet_result_by_rest_id"))
    obj = container.get("result")
    if not isinstance(obj, dict):
        raise XGuestGqlError("no article body", kind="reason_unknown")
    for _ in range(6):
        if obj.get("__typename") in ("TweetWithVisibilityResults", "TweetPreviewDisplay"):
            nxt = obj.get("tweet")
            if not isinstance(nxt, dict): break
            obj = nxt; continue
        break
    art = _obj(_obj(_obj(obj.get("article")).get("article_results")).get("result"))
    md = extract_article_markdown(art)
    if not md:
        raise XGuestGqlError("no article body", kind="reason_unknown")
    return md


def _complete_article_if_needed(st: dict[str, Any], seed_id: str, timeout: float, notes: list[str]) -> None:
    if not st.get("is_article"):
        return
    # 若已有非空正文且非纯短链/文章摘要，无需再请求 ArticleByTweetId
    art = st.get("article")
    if isinstance(art, dict) and isinstance(art.get("content_state"), dict) and art["content_state"].get("blocks"):
        return
    try:
        md = fetch_article_body(str(st["id"]), seed_id, timeout=timeout)
        if md:
            st["text"] = md
    except XGuestGqlError as e:
        notes.append(f"article {st.get('id')} full text unavailable ({e.detail})")


def get_status(status_id: str, *, timeout: float = 15.0) -> dict[str, Any]:
    """读取单条推文（含 Note Tweet 与 X Article 完整重建），返回与 fxtwitter_api 对齐的字典。"""
    data = gql("TweetResultByRestId", _rid_vars(status_id), status_id, timeout=timeout)
    container = _obj(_obj(data.get("data")).get("tweet_result_by_rest_id"))
    if not container or not container.get("result"):
        raise XGuestGqlError("post unavailable (deleted or nonexistent)", kind="reason_unknown", status=404)
    kind, val = _parse_result(container["result"], status_id)
    if kind != "tweet":
        raise XGuestGqlError(val.get("detail") or val.get("kind") or "unavailable", kind=val.get("kind") or "reason_unknown")
    notes: list[str] = []
    _complete_article_if_needed(val, status_id, timeout, notes)
    if not val.get("text") and not (val.get("media") or {}).get("all") and not val.get("quote"):
        raise XGuestGqlError("empty body", kind="empty_body")
    return {
        "raw": data,
        "status": val,
        "author": val.get("author"),
        "thread": [],
        "diagnostics": {"chain_ok": True, "incomplete": notes, "provider": "x_guest_gql"},
    }


def _parse_detail_entries(data: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    payload = _obj(data.get("data"))
    out: list[tuple[str, dict[str, Any]]] = []; seen: set[str] = set()
    def _push(res: Any, entry_id: Any = None) -> None:
        if res is None: return
        hint = None
        if isinstance(entry_id, str):
            m = re.search(r"tweet-([0-9]+)$", entry_id) or re.search(r"([0-9]{15,})$", entry_id)
            if m: hint = m.group(1)
        parsed = _parse_result(res, hint)
        pid = parsed[1].get("id")
        if pid:
            if pid in seen: return
            seen.add(pid)
        out.append(parsed)
    tcv = _obj(payload.get("threaded_conversation_with_injections_v2"))
    for raw_ins in _arr(tcv.get("instructions")):
        for raw_entry in _arr(_obj(raw_ins).get("entries")):
            entry = _obj(raw_entry); content = _obj(entry.get("content")); ctype = content.get("__typename")
            if ctype == "TimelineTimelineItem":
                _push(_obj(_obj(content.get("itemContent")).get("tweet_results")).get("result"), entry.get("entry_id"))
            elif ctype == "TimelineTimelineModule":
                for raw_item in _arr(content.get("items")):
                    it = _obj(raw_item)
                    _push(_obj(_obj(_obj(it.get("item")).get("itemContent")).get("tweet_results")).get("result"), it.get("entry_id"))
    return out


def get_thread(status_id: str, *, timeout: float = 15.0, include_replies: bool = False,
               max_detail_calls: int = 3) -> dict[str, Any]:
    """向上回溯至 root 并有限次调用 TweetDetail 拼装作者主串与回复。"""
    deadline = time.monotonic() + max(5.0, timeout)
    notes: list[str] = []; walked: list[dict[str, Any]] = []; seen: set[str] = set(); cur: str | None = status_id
    while cur and cur not in seen and len(walked) < _PARENT_WALK_CAP:
        rem = deadline - time.monotonic()
        if rem <= 1.0:
            notes.append("parent walk stopped: timeout budget reached"); break
        seen.add(cur)
        try:
            b = get_status(cur, timeout=min(10.0, rem))
        except XGuestGqlError as e:
            if not walked: raise
            notes.append(f"parent {cur} unavailable ({e.detail})"); break
        st = b["status"]; walked.append(st)
        rep = st.get("replying_to")
        cur = rep.get("status") if isinstance(rep, dict) else None
    walked.sort(key=lambda p: _id_key(str(p.get("id") or "")))
    root = walked[0]; root_author = ((root.get("author") or {}).get("screen_name") or "").lower()
    post_map: dict[str, dict[str, Any]] = {str(p["id"]): p for p in walked if ((p.get("author") or {}).get("screen_name") or "").lower() == root_author}
    reply_map: dict[str, dict[str, Any]] = {str(p["id"]): p for p in walked if str(p["id"]) not in post_map}

    # 有界 TweetDetail 扩展作者下行自回链（与可选回复）
    focused: set[str] = set(); detail_calls = 0; raw_details: list[dict[str, Any]] = []
    targets = [status_id]
    if str(root["id"]) not in targets: targets.append(str(root["id"]))
    while detail_calls < max_detail_calls and targets:
        rem = deadline - time.monotonic()
        if rem <= 1.0: break
        tid = targets.pop(0)
        if tid in focused: continue
        focused.add(tid); detail_calls += 1
        try:
            ddata = gql("TweetDetail", _detail_vars(tid), status_id, timeout=min(10.0, rem))
            raw_details.append(ddata)
        except XGuestGqlError as e:
            notes.append(f"TweetDetail failed for {tid} ({e.detail})"); continue
        cand_same: dict[str, dict[str, Any]] = {}; cand_other: dict[str, dict[str, Any]] = {}
        for kind, val in _parse_detail_entries(ddata):
            if kind != "tweet" or not val.get("id"): continue
            pid = str(val["id"])
            if pid in post_map or pid in reply_map: continue
            if ((val.get("author") or {}).get("screen_name") or "").lower() == root_author: cand_same[pid] = val
            else: cand_other[pid] = val
        # 闭包并入与主串连通的作者自回帖
        changed = True
        while changed:
            changed = False
            for pid, tw in list(cand_same.items()):
                par = (tw.get("replying_to") or {}).get("status") if isinstance(tw.get("replying_to"), dict) else None
                if par in post_map:
                    post_map[pid] = tw; cand_same.pop(pid); changed = True
        if include_replies:
            for pid, tw in list(cand_other.items()):
                par = (tw.get("replying_to") or {}).get("status") if isinstance(tw.get("replying_to"), dict) else None
                if par in post_map or par in reply_map: reply_map[pid] = tw
            for pid, tw in cand_same.items():
                par = (tw.get("replying_to") or {}).get("status") if isinstance(tw.get("replying_to"), dict) else None
                if par in reply_map: reply_map[pid] = tw
        newest = max(post_map.keys(), key=_id_key)
        if newest not in focused and newest not in targets: targets.append(newest)

    thread_posts = sorted(post_map.values(), key=lambda p: _id_key(str(p.get("id") or "")))
    for p in thread_posts:
        _complete_article_if_needed(p, status_id, max(3.0, deadline - time.monotonic()), notes)
    replies = sorted(reply_map.values(), key=lambda p: _id_key(str(p.get("id") or ""))) if include_replies else []
    present = {str(p["id"]) for p in thread_posts}
    chain_ok = all(i == 0 or ((p.get("replying_to") or {}).get("status") in present) for i, p in enumerate(thread_posts) if isinstance(p.get("replying_to"), dict) and p["replying_to"].get("status"))
    return {
        "raw": {"provider": "x_guest_gql", "detail_calls": detail_calls, "details": raw_details},
        "status": thread_posts[0] if thread_posts else root,
        "author": (thread_posts[0] if thread_posts else root).get("author"),
        "thread": thread_posts,
        "replies": replies,
        "diagnostics": {"chain_ok": chain_ok, "incomplete": notes, "provider": "x_guest_gql"},
    }
