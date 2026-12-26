#!/usr/bin/env python3
"""统一分发器 —— 渠道动作路由、后端有序回退、统一错误码信封。

设计（原创）：
- 调用方只给「渠道 + 动作 + 参数」，分发器按 channels 声明的后端链依次尝试；
  任一后端返回非空结果即停；全失败回统一错误码（稳定码 + 人话 hint）。
- 后端实现与既有三运行时同源：direct_api 走 serp_spec.Tier-0 与各站公开
  只读接口；preset_api 走 site_profiles 同源预设（browse navigate-then-eval，
  含 XHR 回退）；browser 走 browse_adapter.search/fetch（其内部 browse→ego→
  webbridge 已有序回退）；web_body 走正文提取保底。
- 细动作（subtitle/comments/quotes/issues/detail 等）在此按站实装：
  能走结构化接口的走接口，需要页面渲染的走浏览器 eval 提取，撞墙时以
  NEED_LOGIN 码上抛并带登录引导（从不代登、从不读密码库）。
- 输出信封：{schema_version, ok, channel, action, backend, items/count/text,
  error:{code,message,hint}}。ok 以是否拿到非空结果为准，与退出码一致。
"""
from __future__ import annotations
import json, sys, urllib.parse, urllib.request
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
_CORE = _HERE.parents[2] / "scripts"
for _p in (_HERE, _CORE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

try:  # 出口调度唯一入口（与 serp_spec 同款，禁直连 urlopen）
    from net_proxy import open_url as _open_url
except ImportError:  # pragma: no cover
    import urllib.request as _ur
    _open_url = _ur.urlopen

SCHEMA_VERSION = 1

# 统一错误码（稳定字符串，agent 据此分支，不解析散文）
OK = "ok"
BAD_INPUT = "bad_input"          # 参数缺失/动作未知
NOT_FOUND = "not_found"          # 目标不存在（视频/帖子已删等）
NEED_LOGIN = "need_login"        # 需登录态（撞墙或接口要求登录）
RESTRICTED = "restricted"        # 被限权/风控（重登同号通常无效）
RATE_LIMITED = "rate_limited"    # 频控
UPSTREAM_BROKEN = "upstream_broken"  # 上游工具/页面改版导致取数失败
EMPTY_RESULT = "empty_result"    # 链路全通但无结果（非错误，ok=true 时 count=0）

DEFAULT_HINTS = {
    NEED_LOGIN: "该动作需要登录态：请在浏览器打开站点完成登录后重试（不代替登录）",
    RESTRICTED: "账号疑似被平台限权：建议切换正常活跃账号，或先退回公开检索",
    RATE_LIMITED: "平台频控：降低频率稍后重试",
    UPSTREAM_BROKEN: "上游接口或页面结构变化：回报时附渠道与动作名便于定位",
}


class ReachError(Exception):
    """带统一错误码的失败，由分发器转信封（不向调用方抛散文）。"""

    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code, self.message = code, message
        self.hint = hint or DEFAULT_HINTS.get(code, "")


def _http_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "argo-search/2.1", "Accept": "application/json"})
    with _open_url(req, timeout=timeout) as resp:  # 走出口调度（认 config.yaml 的 network.proxy），禁直连 urlopen
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _has(items: Any) -> bool:
    return bool(items) and items != [] and items != {} and items != ""


# ── 后端实现：每个函数返回 (structured_items_or_None, text_or_None)；取不到抛 ReachError ──

def _be_direct_api(channel: Any, action_name: str, params: dict[str, Any], ctx: dict[str, Any]) -> tuple[Any, str | None]:
    """Tier-0 直连与各站公开只读接口。"""
    from serp_spec import direct_api_search  # noqa: PLC0415
    if action_name == "search" and (dr := direct_api_search(channel.name, str(params.get("query") or ""), int(params.get("n") or 8))) is not None:
        return dr.get("results") or [], None
    if channel.name == "v2ex":
        if action_name == "hot":
            data = _http_json("https://www.v2ex.com/api/topics/hot.json")
            items = [{"title": t.get("title") or "", "url": t.get("url") or "", "text": (t.get("content") or "")[:500]} for t in (data or [])]
            return items, None
        if action_name == "read":
            url = str(params.get("url") or "")
            tid = (url.rstrip("/").rsplit("/", 1)[-1] or "").split("?")[0]
            if not tid.isdigit():
                raise ReachError(BAD_INPUT, f"V2EX 帖子链接需含数字 topic id: {url}")
            topic = _http_json(f"https://www.v2ex.com/api/topics/show.json?id={tid}")
            replies = _http_json(f"https://www.v2ex.com/api/replies/show.json?topic_id={tid}&page=1")
            items = [{"title": topic.get("title") or "", "url": url,
                      "text": topic.get("content") or ""}] if isinstance(topic, dict) else []
            for r in (replies or []):
                items.append({"title": f"{(r.get('member') or {}).get('username', '')} 的回复",
                              "url": url, "text": r.get("content") or ""})
            return items, None
    if channel.name == "bilibili" and action_name == "detail":
        bvid = _bvid_of(str(params.get("url") or ""))
        data = _http_json(f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}")
        if data.get("code") != 0:
            raise ReachError(UPSTREAM_BROKEN, f"B站详情接口返回 code={data.get('code')} message={data.get('message')}")
        d = data.get("data") or {}
        items = [{"title": d.get("title") or "", "url": f"https://www.bilibili.com/video/{bvid}",
                  "published_at": _iso(d.get("pubdate")), "text": d.get("desc") or ""}]
        return items, None
    raise ReachError(UPSTREAM_BROKEN, f"渠道 {channel.name} 动作 {action_name} 无直连后端实现")


def _be_preset_api(channel: Any, action_name: str, params: dict[str, Any], ctx: dict[str, Any]) -> tuple[Any, str | None]:
    """同源登录态预设（走 browse 通道 navigate-then-eval，含既有 XHR 回退）。"""
    import browse_adapter as ba  # noqa: PLC0415
    import site_profiles  # noqa: PLC0415
    profile = site_profiles.get_profile(channel.profile or channel.name)
    if profile is None or not profile.api_url_template:
        raise ReachError(UPSTREAM_BROKEN, f"渠道 {channel.name} 未声明同源预设")
    query = str(params.get("query") or "")
    n = int(params.get("n") or 10)
    spec = site_profiles.resolve_preset_api(channel.name, query, n=n)
    r = ba.api(spec["api_url"], origin=spec["origin"], timeout=int(ctx.get("timeout") or 90),
               health_probe_url=profile.health_probe_url)
    if not r.get("ok"):
        raise ReachError(UPSTREAM_BROKEN, str(r.get("error") or "预设 API 调用失败")[:300])
    payload = r.get("payload") or {}
    if payload.get("data_type") == "error":
        # 雪球等站同源请求被挡时多半是本浏览器无其登录态——报 need_login 给登录引导，
        # 不误报上游损坏（实测本机无雪球登录态，fetch/XHR 双通道均被挡）
        raise ReachError(NEED_LOGIN, f"预设 API 无响应（多半未登录）: {str(payload.get('data'))[:160]}")
    items = _preset_items(channel.name, payload.get("data"))
    return items, None


def _preset_items(site: str, data: Any) -> list[dict[str, Any]]:
    """各站预设响应 → 统一 item（title/url/text）。"""
    items: list[dict[str, Any]] = []
    if site == "bilibili" and isinstance(data, dict):
        # 真实结构：data.result[] 是分组 [{result_type, data:[条目...]}]，视频在 result_type=video 组
        for group in ((data.get("data") or {}).get("result") or [])[:20]:
            if not isinstance(group, dict):
                continue
            rows = group.get("data") if isinstance(group.get("data"), list) else [group]
            for v in rows:
                if not isinstance(v, dict) or not (v.get("title") or v.get("bvid")):
                    continue  # 过滤空壳条目（分组头等非视频行）
                import re as _re  # noqa: PLC0415
                title = _re.sub(r"<[^>]+>", "", v.get("title") or "").strip()  # 剥 <em class=keyword> 高亮标签
                bv = v.get("bvid") or ""
                url = (f"https://www.bilibili.com/video/{bv}" if bv else "") or v.get("arcurl") or ""
                items.append({"title": title, "url": url,
                              "author": (v.get("author") or ""), "text": (v.get("description") or "")[:300]})
            items = [it for it in items if it.get("url")]  # 只留可跳转条目（activity 等非视频分组行无 bvid 天然淘汰）
    elif site == "xueqiu" and isinstance(data, dict):
        inner = data.get("data") if isinstance(data.get("data"), dict) else data
        for s in (inner.get("items") or inner.get("stocks") or [])[:20]:
            if not isinstance(s, dict):
                continue
            sym = s.get("symbol") or s.get("code") or ""
            title = s.get("name") or sym
            if not title:
                continue
            items.append({"title": title, "url": f"https://xueqiu.com/S/{sym}" if sym else "",
                          "text": f"{sym} 现价 {s.get('current') or s.get('price') or ''}".strip()})
    elif site == "zhihu" and isinstance(data, dict):
        for h in (data.get("data") or [])[:20]:
            if not isinstance(h, dict):
                continue
            obj = h.get("object") or {}
            if not (obj.get("title") or obj.get("url")):
                continue
            items.append({"title": obj.get("title") or "", "url": obj.get("url") or "",
                          "text": ((obj.get("excerpt") or obj.get("content") or "")[:300])})
    return items


def _browser_search_with_fallback(engine: str, query: str, n: int, timeout: int) -> dict[str, Any]:
    """浏览器搜索：browse 优先，未就绪或失败时回退 kaze（避免仅跑 Kaze 时整条通道不可用）。"""
    import browse_adapter as ba  # noqa: PLC0415
    r = ba.search(query, engine=engine, n=n, timeout=timeout)
    if r.get("ok"):
        return r
    try:
        import kaze_adapter as ka  # noqa: PLC0415
        if (ka.available() or {}).get("available"):
            kr = ka.search(query, engine=engine, n=n, timeout=timeout)
            if kr.get("ok"):
                return kr
    except (ImportError, OSError, RuntimeError):
        pass
    return r


def _browser_fetch_with_fallback(url: str, timeout: int) -> dict[str, Any]:
    """浏览器抓取：browse 优先，未就绪或失败时回退 kaze。"""
    import browse_adapter as ba  # noqa: PLC0415
    r = ba.fetch(url, timeout=timeout)
    if r.get("ok"):
        return r
    try:
        import kaze_adapter as ka  # noqa: PLC0415
        if (ka.available() or {}).get("available"):
            kr = ka.fetch(url, timeout=timeout)
            if kr.get("ok"):
                return kr
    except (ImportError, OSError, RuntimeError):
        pass
    return r


def _be_browser(channel: Any, action_name: str, params: dict[str, Any], ctx: dict[str, Any]) -> tuple[Any, str | None]:
    """浏览器后端：search/read 走 browse → kaze 有序回退；细动作走页面 eval 结构化提取。"""
    timeout = int(ctx.get("timeout") or 90)
    if action_name == "search":
        r = _browser_search_with_fallback(channel.name, str(params.get("query") or ""), int(params.get("n") or 8), timeout)
        if not r.get("ok"):
            raise ReachError(UPSTREAM_BROKEN, str(r.get("error") or "browser search failed")[:300])
        p = r.get("payload") or {}
        if p.get("wall"):
            raise ReachError(NEED_LOGIN, f"页面撞登录/验证墙（{p['wall']}）", hint=f"在浏览器登录{channel.title}后重试，或改用公开面")
        return p.get("results") or [], None
    if action_name in ("read", "detail", "comments", "issues", "subtitle"):
        url = str(params.get("url") or "")
        if not url:
            raise ReachError(BAD_INPUT, f"动作 {action_name} 需要 url 参数")
        if action_name == "subtitle":
            text = _channel_subtitle(channel.name, url, timeout)
            return None, text
        r = _browser_fetch_with_fallback(url, timeout)
        if not r.get("ok"):
            raise ReachError(UPSTREAM_BROKEN, str(r.get("error") or "browser fetch failed")[:300])
        p = r.get("payload") or {}
        if action_name == "comments":
            return _channel_comments(channel.name, url, timeout), p.get("content") or ""
        if action_name == "issues":
            return _channel_issues(url, timeout), p.get("content") or ""
        return [{"title": p.get("title") or "", "url": p.get("url") or url, "text": p.get("content") or ""}], None
    raise ReachError(UPSTREAM_BROKEN, f"渠道 {channel.name} 动作 {action_name} 无浏览器后端实现")


def _be_web_body(channel: Any, action_name: str, params: dict[str, Any], ctx: dict[str, Any]) -> tuple[Any, str | None]:
    """网页正文保底：任意 URL 直取正文（browse → kaze 回退，不走搜索）。"""
    url = str(params.get("url") or "")
    if not url:
        raise ReachError(BAD_INPUT, "web_body 需要 url 参数")
    r = _browser_fetch_with_fallback(url, int(ctx.get("timeout") or 90))
    if not r.get("ok"):
        raise ReachError(UPSTREAM_BROKEN, str(r.get("error") or "web fetch failed")[:300])
    p = r.get("payload") or {}
    return [{"title": p.get("title") or "", "url": p.get("url") or url, "text": p.get("content") or ""}], None


BACKENDS = {"direct_api": _be_direct_api, "preset_api": _be_preset_api, "browser": _be_browser, "web_body": _be_web_body}


# ── 站内细动作实装（结构化接口优先，页面提取兜底）──

def _bvid_of(url: str) -> str:
    import re  # noqa: PLC0415
    m = re.search(r"BV[0-9A-Za-z]{10}", url or "")
    if not m:
        raise ReachError(BAD_INPUT, "B站链接或 BV 号不合法（需含 BV 开头的 12 位视频 id）")
    return m.group(0)


def _iso(ts: Any) -> str:
    try:
        import datetime as _dt  # noqa: PLC0415
        return _dt.datetime.fromtimestamp(int(ts), _dt.timezone.utc).date().isoformat()
    except Exception:
        return ""


def _channel_subtitle(site: str, url: str, timeout: int) -> str:
    """字幕：B站登录态播放接口字幕轨 / YouTube 播放页字幕轨。取不到明确报码，不静默空。"""
    import browse_adapter as ba  # noqa: PLC0415
    if site == "bilibili":
        bvid = _bvid_of(url)
        # 字幕列表在登录态播放接口（x/player/v2）内，含 subtitle.subtitles[].subtitle_url
        nav = ba._open_tab("https://www.bilibili.com", timeout=timeout)
        if not nav.get("ok"):
            raise ReachError(UPSTREAM_BROKEN, "打开 B 站首页失败")
        tab = nav["tab"]
        try:
            code = ("await (async (bvid) => {"
                    "const v = await (await fetch('https://api.bilibili.com/x/web-interface/view?bvid=' + bvid, {credentials:'include'})).json();"
                    "const cid = ((v.data || {}).pages || []).find(p => p.page === 1)?.cid;"
                    "if (!cid) return {error: 'no_cid'};"
                    "const p = await (await fetch('https://api.bilibili.com/x/player/v2?bvid=' + bvid + '&cid=' + cid, {credentials:'include'})).json();"
                    "const subs = (((p.data || {}).subtitle || {}).subtitles || []);"
                    "if (!subs.length) return {error: 'no_subtitle_track'};"
                    "const s = subs.find(x => (x.lan || '').startsWith('zh')) || subs[0];"
                    "const subUrl = (s.subtitle_url || '').startsWith('//') ? ('https:' + s.subtitle_url) : s.subtitle_url;"
                    "const t = await (await fetch(subUrl)).json();"
                    "const lines = (t.body || []).map(x => x.content || '').filter(Boolean);"
                    "return {text: lines.join('\\n'), lan: s.lan_doc || s.lan || ''};"
                    f"}})({json.dumps(bvid)})")
            r = ba._eval(tab, code, timeout=timeout)
            if not r.get("ok"):
                raise ReachError(UPSTREAM_BROKEN, str(r.get("error") or "字幕接口调用失败")[:300])
            v = r.get("value") if isinstance(r.get("value"), dict) else {}
            if v.get("error") == "no_subtitle_track":
                raise ReachError(NOT_FOUND, "该视频无字幕轨（UP 主未上传且平台未生成）")
            text = v.get("text") or ""
            if not text:
                raise ReachError(NEED_LOGIN, "字幕接口未返回内容，多半需先在浏览器登录 B 站", hint="在浏览器登录 B 站后重试字幕")
            return text
        finally:
            ba._close_tab(tab)
    if site == "youtube":
        nav = ba._open_tab(url, timeout=timeout)
        if not nav.get("ok"):
            raise ReachError(UPSTREAM_BROKEN, "打开 YouTube 播放页失败")
        tab = nav["tab"]
        try:
            r = ba._eval(tab, "(() => { const t = [...document.querySelectorAll('ytd-transcript-segment-renderer .segment-text')].map(e => e.innerText || '').filter(Boolean); return t.join('\\n'); })()", timeout=timeout)
            text = str(r.get("value") or "") if r.get("ok") else ""
            if not text:
                raise ReachError(NOT_FOUND, "未取到字幕文本（面板未展开或视频无字幕轨）")
            return text
        finally:
            ba._close_tab(tab)
    raise ReachError(UPSTREAM_BROKEN, f"渠道 {site} 未实装字幕动作")


def _channel_comments(site: str, url: str, timeout: int) -> list[dict[str, Any]]:
    """评论/回复：页面渲染后结构化提取。"""
    import browse_adapter as ba  # noqa: PLC0415
    if site == "xiaohongshu":
        nav = _open_and_settle(url, timeout)
        tab = nav
        try:
            if (wall := ba._wall_hit(tab)):
                raise ReachError(NEED_LOGIN, f"页面撞登录墙（{wall}）")
            r = ba._eval(tab, "(() => [...document.querySelectorAll('.comment-item, .parent-comment')].slice(0, 30).map(e => ({author: (e.querySelector('.author,[data-author]')?.innerText || '').trim(), text: (e.querySelector('.content')?.innerText || e.innerText || '').trim().slice(0, 500)})))()", timeout=timeout)
            v = r.get("value") if r.get("ok") else []
            return v if isinstance(v, list) else []
        finally:
            ba._close_tab(tab)
    raise ReachError(UPSTREAM_BROKEN, f"渠道 {site} 未实装评论动作")


def _channel_issues(url: str, timeout: int) -> list[dict[str, Any]]:
    """GitHub issue/PR（含评论）：REST 接口结构化取（公开只读，无需登录）。"""
    path = urllib.parse.urlparse(url).path.strip("/").split("/")
    if len(path) < 4 or path[2] not in ("issues", "pull"):
        raise ReachError(BAD_INPUT, "GitHub issue/PR 链接需含 /issues/ 或 /pull/ 与编号")
    repo, kind, num = "/".join(path[:2]), path[2], path[3]
    api = f"https://api.github.com/repos/{repo}/{'pulls' if kind == 'pull' else 'issues'}/{num}"
    item = _http_json(api)
    out = [{"title": item.get("title") or "", "url": url, "author": (item.get("user") or {}).get("login") or "",
            "text": (item.get("body") or "")[:4000]}]
    comments = _http_json(f"{api}/comments?per_page=30")
    for c in (comments or [])[:30]:
        out.append({"title": f"{(c.get('user') or {}).get('login', '')} 的评论", "url": url,
                    "author": (c.get("user") or {}).get("login") or "", "text": (c.get("body") or "")[:2000]})
    return out


def _open_and_settle(url: str, timeout: int) -> Any:
    import browse_adapter as ba  # noqa: PLC0415
    nav = ba._open_tab(url, timeout=timeout)
    if not nav.get("ok"):
        raise ReachError(UPSTREAM_BROKEN, str(nav.get("error") or "打开页面失败")[:300])
    ba._cli(["wait_for", "--tab", str(nav["tab"]), "--ms", "2000"], timeout=30)
    return nav["tab"]


# ── 分发主入口 ──

def run_action(channel: Any, action_name: str, params: dict[str, Any], *, timeout: int | None = None) -> dict[str, Any]:
    """按渠道声明后端链有序尝试，产出统一信封。"""
    from channels import get_action  # noqa: PLC0415
    act = get_action(channel, action_name)
    if act is None:
        return _envelope(channel, action_name, backend=None,
                         error=ReachError(BAD_INPUT, f"渠道 {channel.name} 无动作 {action_name}；可用: {', '.join(a.name for a in channel.actions)}"))
    eff_timeout = timeout or act.timeout
    last_err: ReachError | None = None
    tried: list[str] = []
    for be_name in act.backends:
        fn = BACKENDS.get(be_name)
        if fn is None:
            continue
        tried.append(be_name)
        try:
            items, text = fn(channel, action_name, params, {"timeout": eff_timeout})
        except ReachError as exc:
            last_err = exc
            continue
        except Exception as exc:  # noqa: BLE001
            last_err = ReachError(UPSTREAM_BROKEN, f"后端 {be_name} 异常: {str(exc)[:300]}")
            continue
        if _has(items) or (text and text.strip()):
            return _envelope(channel, action_name, backend=be_name, items=items, text=text, tried=tried)
        # 后端跑通但空结果：继续尝试下一后端（空≠可用），全链空则按 empty 收口
    if last_err is not None:
        return _envelope(channel, action_name, backend=tried[-1] if tried else None, error=last_err, tried=tried)
    return _envelope(channel, action_name, backend=tried[-1] if tried else None, items=[], tried=tried)


def _envelope(channel: Any, action_name: str, *, backend: str | None = None, items: Any = None,
              text: str | None = None, error: ReachError | None = None, tried: list[str] | None = None) -> dict[str, Any]:
    env: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "ok": error is None,
                           "channel": channel.name if channel else None, "action": action_name, "backend": backend}
    if tried:
        env["tried_backends"] = tried
    if error is not None:
        env["error"] = {"code": error.code, "message": error.message, "hint": error.hint}
        env["items"] = []
        env["count"] = 0
    else:
        if items is not None:
            env["items"] = items
            env["count"] = len(items) if isinstance(items, list) else 1
        if text:
            env["text"] = text
    return env


def run_read(url: str, *, timeout: int = 120) -> dict[str, Any]:
    """按链接自动选渠道读（read <url>）。路由不到落 web 渠道保底。"""
    from channels import get_channel, match_channel  # noqa: PLC0415
    target = match_channel(url)
    if target is None or get_channel_for(target, "read") is None and get_channel_for(target, "detail") is None:
        target = get_channel("web") or target
    if target is None:
        return _envelope(None, "read", error=ReachError(BAD_INPUT, f"无法路由 URL: {url}"))
    action = "read" if get_channel_for(target, "read") else "detail"
    return run_action(target, action, {"url": url}, timeout=timeout)


def get_channel_for(channel: Any, action: str) -> Any:
    from channels import get_action  # noqa: PLC0415
    return get_action(channel, action)
