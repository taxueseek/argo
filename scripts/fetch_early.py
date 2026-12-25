#!/usr/bin/env python3
"""fetch_early.py — fetch 降级链的前置早退段（知乎回答 / 视频页 / 专用 URL 分发）。

为什么单独拆出来（2026-12-24）：这三段此前内联在 fetch_v3.fetch_v3 里，每次
给它们补契约（预算贯穿、空正文守卫）都要动那个已经 1100+ 行的祖父文件。
它们其实是同一段可独立描述的逻辑：**按 URL 特征提前决定走专用提取器，
并把结果归一为降级链可消费的信封**。拆出来后：

- fetch_v3 只留一次 `try_early_fetch(...)` 调用，主链不再关心三类早退的细节；
- 三类早退共用同一条空正文守卫，新增第四类早退不会再漏掉守卫
  （此前知乎/视频/专用分发三条 return 都绕过了 guard_empty_unknown_result）。

契约：
- 命中并返回 dict（已过空正文守卫）；未命中返回 None，由调用方继续走通用降级链。
- 空正文一律 success=False：专用通道「成功但零正文」对下游无价值，
  而赢家判据只看 success，留着就是假成功。
- 预算口径与 fetch_v3 其余通道一致：deadline_s 为整条链的剩余总墙钟预算。
"""
from __future__ import annotations

from typing import Any

import engine_states
import fetch_quality as _quality
from clock_bridge import clock

# 质量评估的良性异常集：与 fetch_v3.SHAPE_BENIGN 同口径（结构不符不算抓取失败）。
# 这里不 import fetch_v3（会成环），按同一组类型列出，语义变更时两处一起改。
_SHAPE_BENIGN = (AttributeError, IndexError, KeyError, TypeError, ValueError)


def _strip(result: dict, need_html: bool) -> dict:
    """模型/CLI 默认只要正文；html 只在调用方显式需要时保留（与 fetch_v3 同口径）。"""
    if not need_html and isinstance(result, dict):
        result.pop("html", None)
    return result


def _guarded(result: dict) -> dict:
    """空正文翻显式失败：不论 page_type 是否已知，零正文一律无价值。"""
    return _quality.guard_empty_unknown_result(result)


def try_early_fetch(url: str, *, max_chars: int, timeout: float, deadline_s: float,
                    need_html: bool, actions: list[dict] | None,
                    force_browser: bool, use_browser_fallback: bool,
                    answer_offset: int | None = None,
                    assess_quality: Any = None, optimize_url: Any = None) -> dict | None:
    """三类前置早退的统一入口；未命中返回 None。

    assess_quality / optimize_url 由 fetch_v3 注入（避免循环导入）：
    前者是降级链统一的质量评估，后者是 URL 规整。
    """
    def _early_timeout(requested: float) -> float:
        """前置分发与 robots 探测的 timeout：受同一总预算约束（关闭预算时原样）。"""
        return requested if deadline_s <= 0 else min(requested, max(deadline_s - (clock() - _t0), 1.0))

    _t0 = clock()
    # 1) 知乎回答：answer_offset 显式指定或 URL 形态命中即走专用链
    from zhihu_answer_fetch import fetch_answer, match_answer
    if answer_offset is not None or (not need_html and not actions and match_answer(url)):
        ans = fetch_answer(url, offset=answer_offset, max_chars=max_chars, timeout=timeout,
                           deadline_s=deadline_s, browser=force_browser or use_browser_fallback)
        return _strip(_guarded(ans), need_html)

    if optimize_url is not None:
        url = optimize_url(url)
    if need_html or actions or force_browser:
        return None

    # 2) 视频页（B 站 / YouTube）：元数据与字幕提取
    try:
        from video_fetch import fetch_video
        video = fetch_video(url, max_chars=max_chars, timeout=_early_timeout(timeout))
    except _SHAPE_BENIGN:
        video = None
    if video is not None:
        if (not video.get("success") or not video.get("content_ok")) and video.get("fetch_method") == "youtube_oembed":
            # 预算已耗尽就不再追加云端抓取（与下方公众号通道同规），落回原 youtube_oembed 结果。
            _left = (deadline_s - (clock() - _t0)) if deadline_s > 0 else None
            try:
                import fetch_keenable
                if fetch_keenable.enabled() and (_left is None or _left > 0):
                    kb = fetch_keenable.fetch(url, max_chars=max_chars, timeout=_early_timeout(timeout))
                    if isinstance(kb, dict) and kb.get("success") and (kb.get("content") or "").strip() and kb.get("content_ok") is not False:
                        if assess_quality is not None:
                            # 回退结果过不了质量门（如挑战页短桩 content_ok=False）就不采纳，
                            # 保留原 youtube_oembed 元数据；page_type/source_type 必须在评估
                            # 之后写回——assess_quality 会按域名把它们改判成 unknown。
                            try:
                                assessed = assess_quality(dict(kb))
                            except _SHAPE_BENIGN:
                                assessed = None
                            if assessed is not None:
                                kb = assessed if assessed.get("content_ok") else None
                        if kb is not None:
                            kb["page_type"] = "video"; kb["source_type"] = "video"; kb["cached"] = False
                            kb["video_fallback_from"] = "youtube_oembed"
                            return _strip(_guarded(kb), need_html)
            except _SHAPE_BENIGN:
                pass
        declared_ok = video.get("content_ok")
        if assess_quality is not None:
            try:
                video = assess_quality(video)
            except _SHAPE_BENIGN:
                pass
        video["content_ok"] = bool(declared_ok)
        video["page_type"] = "video"; video["source_type"] = "video"; video["cached"] = False
        return _strip(_guarded(video), need_html)

    # 3) 专用 URL 分发（公众号 / 推文 / X Article / arXiv / PDF）
    from fetch_dispatch import dispatch_specialized_fetch
    # 公众号通道的预算按条件展开（与 ego 的 _ego_budget_kw 同款）：仅在该通道确实
    # 命中时传，其余情况不传新 kwarg——既有窄桩签名与外部直接调用保持逐字节一致。
    budget_kw: dict = {}
    if deadline_s > 0:
        try:
            from fetch_dispatch import classify_specialized_url
            if classify_specialized_url(url) == "wechat":
                left = deadline_s - (clock() - _t0)
                if left <= 0:
                    return _strip({
                        "url": url, "title": "", "content": "", "html": "",
                        "length": 0, "full_length": 0, "truncated": False,
                        "success": False,
                        "error": "总预算耗尽，公众号通道未启动",
                        "fetch_method": engine_states.FETCH_WECHAT_FAILED,
                        "dispatch_handler": "wechat",
                        "cached": False,
                    }, need_html)
                budget_kw = {"deadline_s": left}
        except _SHAPE_BENIGN:
            budget_kw = {}
    spec = dispatch_specialized_fetch(url, max_chars=max_chars,
                                      timeout=_early_timeout(timeout), **budget_kw)
    if spec is not None:
        if spec.get("success") and assess_quality is not None:
            try:
                spec = assess_quality(spec)
            except _SHAPE_BENIGN:
                pass
        spec["cached"] = False
        return _strip(_guarded(spec), need_html)
    return None