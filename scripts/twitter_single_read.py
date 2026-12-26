"""按 ID 读取公开推文：FxTwitter 主通道 + 未认证 Guest GraphQL 降级通道。

2026-12-19 起 cdn.syndication.twimg.com/tweet-result 全局返回 HTTP 403，
故切换为 FxTwitter /2/status 为主、x_guest_gql 为独立源站兜底。
"""
from __future__ import annotations
import http.client, json, re, time, urllib.error
import engine_states as st
from engines_base import note_failure
from fxtwitter_api import FxTwitterError, http_get, status_text
ENGINE = "twitter_syndication"
FX_SOURCE = f"{ENGINE}/fxtwitter"
GQL_SOURCE = f"{ENGINE}/x_guest_gql"
_RESTRICTED = re.compile(r"private|protected|forbidden|unauthori[sz]ed|not found|does not exist|deleted|log[ -]?in|sign[ -]?in|not authorized|authentication required|tweet (?:is )?unavailable", re.I)
class ReadFailure(Exception):
    def __init__(self, reason, *, temporary=False, category=st.FAILURE_UPSTREAM, status=None): super().__init__(reason); self.temporary = temporary; self.category = category; self.status = status
def _request(url, headers, timeout):
    try:
        raw, code = http_get(url, headers=headers, timeout=timeout, max_retries=0)
    except FxTwitterError as exc:
        code = exc.code
        if code is None:
            network = isinstance(exc.__cause__, (OSError, urllib.error.URLError))
            raise ReadFailure("network failure" if network else "request refused", temporary=network, category=st.FAILURE_NETWORK if network else st.FAILURE_BLOCKED) from exc
        if _RESTRICTED.search(str(exc)): raise ReadFailure(f"restricted response (HTTP {code})", category=st.FAILURE_BLOCKED, status=code) from exc
        raw = b""
    except http.client.HTTPException as exc:
        raise ReadFailure("incomplete response", temporary=True, category=st.FAILURE_NETWORK) from exc
    if code != 200:
        category = {401: st.FAILURE_AUTH, 403: st.FAILURE_BLOCKED, 429: st.FAILURE_RATE_LIMITED}
        raise ReadFailure(f"HTTP {code}", temporary=code in (408, 429) or 500 <= code < 600, category=category.get(code, st.FAILURE_UPSTREAM), status=code)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        denied = _RESTRICTED.search(raw[:4096].decode("utf-8", errors="replace"))
        raise ReadFailure("restricted response" if denied else "invalid JSON", temporary=not denied) from None
    if data == {} or data is None: raise ReadFailure("empty response", temporary=True)
    if not isinstance(data, dict): raise ReadFailure("unexpected response shape")
    return data
def _format_row(data, tweet_id, source):
    if not isinstance(data, dict) or data.get("__typename", "Tweet") != "Tweet" or data.get("errors") or data.get("error"): raise ReadFailure("tweet unavailable")
    author = data.get("author") or data.get("user") or {}
    if not isinstance(author, dict) or author.get("protected") or data.get("protected"): raise ReadFailure("author unavailable")
    if str(data.get("id") or data.get("id_str") or "") != tweet_id: raise ReadFailure("unverified tweet ID")
    text = status_text(data)
    if not text: raise ReadFailure("missing tweet text")
    handle = author.get("screen_name") or ""
    if not isinstance(handle, str) or not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", handle): handle = ""
    container = data.get("media") if isinstance(data.get("media"), dict) else data.get("entities")
    media = (container.get("all") or container.get("media")) if isinstance(container, dict) else None
    media = data.get("mediaDetails") or media
    label = "FxTwitter" if source == FX_SOURCE else ("GuestGQL" if source == GQL_SOURCE else "")
    snippet = [label, data.get("created_at"), author.get("name"), text[:280]]
    if isinstance(media, list) and media: snippet.append(f"（含 {len(media)} 项媒体）")
    return [{"title": (f"@{handle}: {text[:80]}" if handle else text[:80])[:100], "url": f"https://x.com/{handle or 'i/web'}/status/{tweet_id}", "snippet": " | ".join(s for s in snippet if isinstance(s, str) and s), "source": source, "score": 0.9}]
def _result(data, tweet_id, source):
    if source == FX_SOURCE:
        if data.get("code") not in (None, 200, "200") or data.get("error") or data.get("errors"): raise ReadFailure("FxTwitter rejected lookup")
        data = data.get("status") or data.get("tweet")
    return _format_row(data, tweet_id, source)
def _fallback_gql(tweet_id, timeout):
    import x_guest_gql as gql
    try:
        bundle = gql.get_status(tweet_id, timeout=timeout)
    except gql.XGuestGqlError as exc:
        cat = st.FAILURE_BLOCKED if exc.kind in ("protected", "suspended", "sensitive", "blocked", "rules_violation", "subscribers_only", "policy_refused") else (st.FAILURE_RATE_LIMITED if exc.status == 429 else st.FAILURE_UPSTREAM)
        raise ReadFailure(exc.detail, category=cat, status=exc.status) from exc
    return _format_row(bundle.get("status"), tweet_id, GQL_SOURCE)
def read_tweet(tweet_id, token, timeout):
    deadline = time.monotonic() + timeout
    reasons = []
    # 主通道：FxTwitter /2/status（免登录且覆盖 Note Tweet 与 X Article）
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0: raise ReadFailure("timeout", category=st.FAILURE_NETWORK)
        data = _request(f"https://api.fxtwitter.com/2/status/{tweet_id}", {}, remaining * 0.6)
        return _result(data, tweet_id, FX_SOURCE)
    except ReadFailure as exc:
        reasons.append(f"{FX_SOURCE}: {exc}")
        if not exc.temporary:
            note_failure(ENGINE, exc.category, "tweet-read-failed", "; ".join(reasons), status=exc.status); return []
    # 临时故障时降级至未认证 Guest GraphQL 源站通道
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0: raise ReadFailure("timeout", category=st.FAILURE_NETWORK)
        return _fallback_gql(tweet_id, remaining)
    except ReadFailure as exc:
        reasons.append(f"{GQL_SOURCE}: {exc}")
        note_failure(ENGINE, exc.category, "tweet-read-failed", "; ".join(reasons), status=exc.status); return []
