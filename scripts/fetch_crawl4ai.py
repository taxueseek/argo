#!/usr/bin/env python3
"""fetch_crawl4ai.py — Crawl4AI 云渲染层（fetch_v3 第二级B，TinyFish 之后、本地浏览器之前）。

接口：POST https://api.crawl4ai.com/tools/scrape（Bearer CRAWL4AI_API_KEY）
响应：{data:{markdown, html, final_url, ok, engine, cache, ...}, usage:{credits}}
失败：HTTP 4xx/5xx，body 带 failure:{message, reason, retry}；上游拒绝可达 40s+。
成本：静态页约 0.1 credits、浏览器渲染约 0.8 credits、缓存命中 0.05 credits。
"""
from __future__ import annotations
import json, os, sys, urllib.error, urllib.request
from pathlib import Path
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
try:
    import engine_states
    CRAWL4AI_METHOD = engine_states.FETCH_CRAWL4AI
except Exception:  # engine_states 词表未收录时兜底，避免 import 失败拖垮整链
    CRAWL4AI_METHOD = "crawl4ai"
_ENDPOINT = "https://api.crawl4ai.com/tools/scrape"
_MAX_ERR_CHARS = 200


def _result(url: str, *, success: bool, error: str | None = None, content: str = "",
            title: str = "", html: str = "", extra: dict | None = None) -> dict:
    out = {
        "url": url,
        "content": content,
        "html": html,          # 云端返回原始 HTML（保留，供 _needs_browser / need_html 外的下游）
        "title": title,
        "length": len(content),
        "success": success,
        "error": error,
        "fetch_method": CRAWL4AI_METHOD,
    }
    if extra:
        out.update(extra)
    return out


def enabled() -> bool:
    """渲染层开关：ARGO_FETCH_CRAWL4AI=0 关闭，默认开启（同 jina/tinyfish 口径）。"""
    try:
        from engine_env import env_flag
        return env_flag("ARGO_FETCH_CRAWL4AI")
    except ImportError:
        return os.environ.get("ARGO_FETCH_CRAWL4AI", "1").strip().lower() not in ("0", "false", "no", "off")


def _api_key() -> str:
    try:
        from engine_env import get_env
        return get_env("CRAWL4AI_API_KEY").strip()
    except ImportError:
        return (os.environ.get("ARGO_CRAWL4AI_API_KEY")
                or os.environ.get("CRAWL4AI_API_KEY", "")).strip()


def _failure_message(body: str) -> str:
    """从云端错误 body 提取 failure.message（截断），失败兜底用原文前 200 字。"""
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return body.strip()[:_MAX_ERR_CHARS]
    fail = data.get("failure") if isinstance(data, dict) else None
    if isinstance(fail, dict) and fail.get("message"):
        return str(fail["message"])[:_MAX_ERR_CHARS]
    if isinstance(data, dict) and data.get("error"):
        return str(data["error"])[:_MAX_ERR_CHARS]
    return "crawl4ai empty response"


def fetch(url: str, max_chars: int = 8000, timeout: float | None = None) -> dict:
    """Crawl4AI 云端抓取（支持 JS 渲染；失败返回 success=False 供主链降级）。

    timeout=None 表示直调未传参：走常规下限 30s（冷启动约 8s、上游拒绝可达 40s+）；
    上层（fetch_v3）显式传入剩余预算时紧贴传入值（至少 2s 可操作窗），不再被 30s
    下限穿透总预算——与 fetch_ego 紧预算口径同根（2026-12-24 收口，此前只修了 ego）。
    """
    api_key = _api_key()
    if not api_key:
        return _result(url, success=False, error="CRAWL4AI_API_KEY not configured")
    if timeout is None:
        req_timeout = 30.0
    else:
        _t = float(timeout)
        req_timeout = max(_t, 2.0) if _t < 15.0 else min(max(_t, 30.0), 60.0)
    body = json.dumps({"url": url}).encode("utf-8")
    req = urllib.request.Request(
        _ENDPOINT, data=body,
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json"},
        method="POST")
    try:
        with open_url(req, timeout=req_timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        # 上游 4xx/5xx 的错误 JSON 在 HTTPError body 里，优先取出 failure.message
        try:
            err_body = e.read().decode("utf-8", "replace") if hasattr(e, "read") else ""
        except Exception:
            err_body = ""
        msg = _failure_message(err_body) if err_body else f"HTTP {e.code}"
        return _result(url, success=False,
                       error=f"crawl4ai HTTP {e.code}: {msg[:_MAX_ERR_CHARS]}")
    except Exception as e:
        return _result(url, success=False,
                       error=f"crawl4ai: {str(e)[:_MAX_ERR_CHARS]}")
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return _result(url, success=False, error="crawl4ai: 响应非 JSON")
    inner = data.get("data") if isinstance(data, dict) else None
    if not isinstance(inner, dict):
        return _result(url, success=False, error=_failure_message(raw))
    if inner.get("ok") is False:
        return _result(url, success=False, error=_failure_message(raw))
    text = str(inner.get("markdown") or "").strip()
    if not text:
        return _result(url, success=False, error="crawl4ai empty content")
    title = ""
    html = str(inner.get("html") or "")
    if html:
        import html as _htmllib, re as _re
        m_title = _re.search(r"<title[^>]*>(.*?)</title>", html[:16384], _re.I | _re.S)
        if m_title:
            title = _htmllib.unescape(_re.sub(r"\s+", " ", m_title.group(1))).strip()[:200]
    extra: dict = {}
    engine = inner.get("engine")
    if engine:
        extra["crawl4ai_engine"] = str(engine)[:50]
    cache = inner.get("cache")
    if cache:
        extra["crawl4ai_cache"] = str(cache)[:50]
    usage = data.get("usage") if isinstance(data, dict) else None
    if isinstance(usage, dict) and usage.get("credits") is not None:
        extra["crawl4ai_credits"] = usage["credits"]
    out = _result(url, success=True, content=text, title=title[:200],
                  html=html, extra=extra)
    from fulltext_store import finalize_delivery
    return finalize_delivery(url, out, max_chars)
