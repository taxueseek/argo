#!/usr/bin/env python3
"""围墙花园站点画像：只读登录 Cookie 探针 + 声明式同源搜索 API 预设。"""
from __future__ import annotations
import urllib.parse
from dataclasses import dataclass
from typing import Any
@dataclass(frozen=True)
class SiteProfile:
    name: str; domains: tuple[str, ...]; login_url: str; cookie_names: tuple[str, ...]
    api_origin: str = ""; api_url_template: str = ""; api_default_n: int = 10
    public_web_scopes: tuple[str, ...] = (); health_probe_url: str = ""
    restricted_codes: tuple[int, ...] = (); restricted_keywords: tuple[str, ...] = ()
SITE_PROFILES: dict[str, SiteProfile] = {
    "zhihu": SiteProfile("zhihu", ("zhihu.com",), "https://www.zhihu.com/signin", ("z_c0",), "https://www.zhihu.com", "https://www.zhihu.com/api/v4/search_v3?t=general&q={q}&offset=0&limit={n}", 10, ("zhihu.com/question", "zhuanlan.zhihu.com/p"), "https://www.zhihu.com/api/v4/me", (40352, 40362), ("账号异常", "安全验证", "请完成验证")),
    "xiaohongshu": SiteProfile("xiaohongshu", ("xiaohongshu.com", "xhslink.com"), "https://www.xiaohongshu.com/explore", ("web_session", "a1"), "https://www.xiaohongshu.com", "https://www.xiaohongshu.com/search_result?keyword={q}&source=web_search_result_notes", 10, ("xiaohongshu.com/explore", "xiaohongshu.com/discovery/item"), "https://edith.xiaohongshu.com/api/sns/web/v2/user/me", (300011, 300012, -100), ("当前账号存在异常", "请切换账号", "账号异常", "安全限制")),
    "x": SiteProfile("x", ("x.com", "twitter.com"), "https://x.com/i/flow/login", ("auth_token", "ct0"), "", "", 10, ("x.com", "twitter.com"), "", (326, 64), ("account is temporarily locked", "suspended", "unusual activity")),
    "xueqiu": SiteProfile("xueqiu", ("xueqiu.com",), "https://xueqiu.com/", ("xq_a_token", "u"), "https://xueqiu.com", "https://xueqiu.com/query/v1/symbol/search/status.json?q={q}&count={n}&page=1", 10, ("xueqiu.com",), "https://xueqiu.com/account/status.json", (400016, 400018), ("访问过于频繁", "账号异常")),
    "weibo": SiteProfile("weibo", ("weibo.com", "s.weibo.com"), "https://weibo.com/login.php", ("SUB", "SUBP"), "https://weibo.com", "https://weibo.com/ajax/side/search?q={q}", 10, ("weibo.com", "s.weibo.com"), "https://weibo.com/ajax/profile/info", (100003, 20003), ("账号异常", "访问频次过高")),
    "bilibili": SiteProfile("bilibili", ("bilibili.com",), "https://passport.bilibili.com/login", ("SESSDATA", "bili_jct"), "https://www.bilibili.com", "https://api.bilibili.com/x/web-interface/search/all/v2?keyword={q}&page_size={n}", 10, ("bilibili.com/video", "bilibili.com/read"), "https://api.bilibili.com/x/web-interface/nav", (-101, -352, -412), ("风控", "请求被拦截", "未登录")),
}
_ALIASES = {"twitter": "x", "xhs": "xiaohongshu", "bili": "bilibili"}
def get_profile(name: str) -> SiteProfile | None:
    key = (name or "").strip().lower(); return SITE_PROFILES.get(_ALIASES.get(key, key))
def match_site(url_or_host: str) -> SiteProfile | None:
    raw = (url_or_host or "").strip().lower()
    host = ((urllib.parse.urlparse(raw).hostname if "://" in raw else raw.split("/", 1)[0]) or "").strip(".") if raw else ""
    return next((p for p in SITE_PROFILES.values() if host and any(host == d or host.endswith("." + d) for d in p.domains)), None)
def resolve_preset_api(preset: str, query: str, *, n: int = 10) -> dict[str, Any]:
    p = get_profile(preset)
    if p is None: raise ValueError(f"未知站点预设 {preset!r}；支持：{', '.join(list_api_presets())}")
    if not p.api_url_template or not p.api_origin: raise ValueError(f"站点 {p.name} 暂无声明式同源 API 模板，请直接传入 api_url")
    return {"site": p.name, "origin": p.api_origin, "api_url": p.api_url_template.format(q=urllib.parse.quote(query.strip()), n=max(1, min(int(n), 50))), "login_url": p.login_url, "cookie_names": list(p.cookie_names)}
def list_api_presets() -> list[str]: return sorted(k for k, v in SITE_PROFILES.items() if v.api_url_template)
