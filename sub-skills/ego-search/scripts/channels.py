#!/usr/bin/env python3
"""渠道注册表 —— 声明式平台能力面（分级 + 细动作 + 有序后端）。

设计（原创，化用渠道化思想）：
- 每平台是一个「渠道」：声明等级（default/login_only/experimental）、
  can_handle(url) 路由、细动作表（动作→有序后端列表）、登录画像引用。
- 新增渠道只需在 CHANNELS 里加一条声明，不动分发器与 CLI。
- 后端是有序回退链标识：direct_api（Tier-0 直连）→ browser（浏览器 SERP，
  四运行时 browse→kaze→ego→webbridge 已在 run_with_fallback 内有序回退）
  → preset_api（同源登录态预设）→ web_body（网页正文保底）。
  分发器按声明顺序尝试，失败换下一个；全部失败才回统一错误码。
- 登录面复用 site_profiles 画像（Cookie 只读探针、受限码、健康探针 URL），
  本模块不重复定义、不碰密码、不代登；撞墙信号由 browse_adapter 的 wall 体系标注。

动作粒度（与通用 search/fetch 并存，细动作走结构化取数）：
  search   搜列表        read     读单页/单帖正文
  detail   结构化详情    subtitle 视频字幕
  comments 评论/回复     quotes   行情报价
"""
from __future__ import annotations
import urllib.parse
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Action:
    """一个渠道动作：名称、说明、参数名、有序后端标识、超时（秒，慢动作如字幕转宽限）。"""
    name: str
    help: str
    params: tuple[str, ...] = ("query",)
    backends: tuple[str, ...] = ("direct_api", "browser")
    timeout: int = 120


@dataclass(frozen=True)
class Channel:
    """渠道声明。domains 用于 can_handle 路由（URL host 命中即归属本渠道）。"""
    name: str                       # 渠道键，如 "bilibili"
    title: str                      # 中文名
    level: str                      # default / login_only / experimental
    domains: tuple[str, ...]        # 路由域名
    actions: tuple[Action, ...] = ()
    profile: str = ""               # site_profiles 画像键（有登录态复用时填）
    note: str = ""                  # 一句话边界说明（进 channels 能力表）


def _hosts(*ds: str) -> tuple[str, ...]:
    return tuple(ds)


CHANNELS: tuple[Channel, ...] = (
    Channel("bilibili", "B 站", "default", _hosts("bilibili.com", "b23.tv"),
            (Action("search", "搜视频", ("query",), ("preset_api", "browser")),
             Action("detail", "视频详情（含分P）", ("url",), ("preset_api", "browser")),
             Action("subtitle", "字幕（需登录）", ("url",), ("preset_api", "browser"))),
            profile="bilibili", note="字幕需登录态；搜索/详情公开接口直取，无登录亦可"),
    Channel("youtube", "YouTube", "default", _hosts("youtube.com", "youtu.be"),
            (Action("search", "搜视频", ("query",), ("browser",)),
             Action("subtitle", "字幕", ("url",), ("browser",))),
            note="字幕走播放页字幕轨提取（无转写 Key 时取决于视频自带字幕）"),
    Channel("v2ex", "V2EX", "default", _hosts("v2ex.com"),
            (Action("search", "搜帖子", ("query",), ("browser",)),
             Action("read", "读帖含回复", ("url",), ("direct_api", "browser")),
             Action("hot", "热门帖子", (), ("direct_api",))),
            note="热帖与帖详情含回复走公开只读接口；搜索走站内搜索页浏览器提取"),
    Channel("github", "GitHub", "default", _hosts("github.com", "raw.githubusercontent.com"),
            (Action("search", "搜仓库", ("query",), ("direct_api", "browser")),
             Action("read", "读仓库/文件", ("url",), ("browser", "web_body")),
             Action("issues", "读 issue/PR（含评论）", ("url",), ("direct_api", "browser"))),
            note="搜仓走 Tier-0 直连；深挖走三运行时浏览器"),
    Channel("xueqiu", "雪球", "login_only", _hosts("xueqiu.com"),
            (Action("search", "搜股票/帖子", ("query",), ("preset_api", "browser")),
             Action("quotes", "实时行情", ("query",), ("preset_api",))),
            profile="xueqiu", note="行情不用登录；热帖/搜索 SERP 需登录（撞墙标注 wall）"),
    Channel("xiaohongshu", "小红书", "login_only", _hosts("xiaohongshu.com", "xhslink.com"),
            (Action("search", "搜笔记", ("query",), ("browser",)),
             Action("read", "读笔记正文", ("url",), ("browser",)),
             Action("comments", "看评论", ("url",), ("browser",))),
            profile="xiaohongshu", note="全站需登录；无登录态时秒级标注 wall，不空等、不绕过"),
    Channel("zhihu", "知乎", "default", _hosts("zhihu.com", "zhuanlan.zhihu.com"),
            (Action("search", "搜问答/专栏", ("query",), ("preset_api", "browser")),
             Action("read", "读问答/专栏正文", ("url",), ("browser", "web_body"))),
            profile="zhihu", note="搜索走登录态同源预设；阅读走浏览器提取"),
    Channel("web", "网页", "default", _hosts("*"),
            (Action("read", "读任意网页正文", ("url",), ("browser", "web_body")),),
            note="保底渠道：任意 URL 按链接路由到具体渠道，路由不到时落此渠道读正文"),
)

_BY_NAME: dict[str, Channel] = {c.name: c for c in CHANNELS}


def get_channel(name: str) -> Channel | None:
    return _BY_NAME.get((name or "").strip().lower())


def match_channel(url: str) -> Channel | None:
    """按 URL host 路由渠道；web 渠道（domains 含 *）只作兜底，不参与命中。"""
    raw = (url or "").strip().lower()
    host = (urllib.parse.urlparse(raw).hostname if "://" in raw else raw.split("/", 1)[0].split(":", 1)[0].strip(".")) or ""
    for ch in CHANNELS:
        if ch.name == "web":
            continue
        if any(host == d or host.endswith("." + d) for d in ch.domains):
            return ch
    return None


def get_action(channel: Channel, action: str) -> Action | None:
    return next((a for a in channel.actions if a.name == action), None)


def list_channels() -> list[dict[str, Any]]:
    """渠道能力表（channels 命令输出）：分级、动作、后端链、登录要求一目了然。"""
    out: list[dict[str, Any]] = []
    for ch in CHANNELS:
        out.append({
            "name": ch.name, "title": ch.title, "level": ch.level,
            "domains": list(ch.domains),
            "login_required": ch.level == "login_only",
            "profile": ch.profile or None,
            "actions": [{"name": a.name, "help": a.help, "params": list(a.params),
                         "backends": list(a.backends)} for a in ch.actions],
            "note": ch.note,
        })
    return out
