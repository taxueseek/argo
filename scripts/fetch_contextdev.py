#!/usr/bin/env python3
"""fetch_contextdev.py — Context.dev 云端抓取层（fetch_v3 第二级云渲染车道）。

底层传输统一走 contextdev.py：POST https://api.context.dev/v1/web/scrape，
请求 markdown 并保留 mainContentOnly。免 Key 可用（限流、不计费）；配置
CONTEXT_DEV_API_KEY（或 ARGO_CONTEXT_DEV_API_KEY）后带 Authorization 走账号额度。
成本：免 Key 不计费；配 Key 后 1 credit/请求（免费组织 1000 credits/月）。
"""
from __future__ import annotations
import os, sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
import contextdev
try:
    import engine_states
    CONTEXTDEV_METHOD = engine_states.FETCH_CONTEXTDEV
except Exception:  # engine_states 词表未收录时兜底，避免 import 失败拖垮整链
    CONTEXTDEV_METHOD = "contextdev"

_MAX_ERR_CHARS = 200


def _result(url: str, *, success: bool, error: str | None = None, content: str = "",
            title: str = "", extra: dict | None = None) -> dict:
    out = {
        "url": url,
        "content": content,
        "html": "",            # 本层只请求 markdown，无 raw html
        "title": title,
        "length": len(content),
        "success": success,
        "error": error,
        "fetch_method": CONTEXTDEV_METHOD,
    }
    if extra:
        out.update(extra)
    return out


def enabled() -> bool:
    """抓取层开关：ARGO_FETCH_CONTEXTDEV=0 关闭，默认开启（同 jina/crawl4ai 口径）。"""
    try:
        from engine_env import env_flag
        return env_flag("ARGO_FETCH_CONTEXTDEV")
    except ImportError:
        return os.environ.get("ARGO_FETCH_CONTEXTDEV", "1").strip().lower() not in ("0", "false", "no", "off")


def _api_key() -> str:
    """可选 Key：ARGO_CONTEXT_DEV_API_KEY 优先，其次 CONTEXT_DEV_API_KEY（含 env 文件热读）。"""
    return contextdev.api_key()


def _opener(req, timeout: float = 20.0, engine: str = "contextdev"):
    """模块级 open_url 转发，保留测试对 fetch_contextdev.open_url 的替换点。"""
    return open_url(req, timeout=timeout)


def fetch(url: str, max_chars: int = 8000, timeout: float | None = None) -> dict:
    """Context.dev 云端抓取（JS 渲染 + 代理升级）；失败返回 success=False 供主链降级。

    timeout=None 表示直调未传参：走常规下限 20s（实测重页 1.6~12.5s，上限 45s
    与主链默认 deadline 留出降级余量）；上层显式传入剩余预算时紧贴传入值
    （至少 2s 可操作窗），不再被下限穿透总预算——与 fetch_ego 紧预算口径同根
    （2026-12-24 收口，此前只修了 ego）。
    """
    if timeout is None:
        req_timeout = 20.0
    else:
        _t = float(timeout)
        req_timeout = max(_t, 2.0) if _t < 15.0 else min(max(_t, 20.0), 45.0)
    try:
        data = contextdev.scrape(url, timeout=req_timeout, opener=_opener)
    except contextdev.ContextDevError as e:
        return _result(url, success=False, error=str(e)[:_MAX_ERR_CHARS])
    if not isinstance(data, dict):
        return _result(url, success=False, error="contextdev: 响应非对象")
    md = data.get("markdown")
    if not isinstance(md, dict) or md.get("success") is not True:
        return _result(url, success=False,
                       error=contextdev.error_detail(data, md=md if isinstance(md, dict) else None))
    text = str(md.get("data") or "").strip()
    if not text:
        return _result(url, success=False, error="contextdev empty content")
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    title = str(meta.get("title") or "").strip()[:200]
    extra: dict = {}
    if data.get("partial") or data.get("isPartial"):
        extra["contextdev_partial"] = True
    req_id = data.get("request_id")
    if req_id:
        extra["contextdev_request_id"] = str(req_id)[:80]
    out = _result(url, success=True, content=text, title=title, extra=extra)
    from fulltext_store import finalize_delivery
    return finalize_delivery(url, out, max_chars)
