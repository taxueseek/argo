#!/usr/bin/env python3
"""fetch_render_tinyfish.py — TinyFish 直连渲染层（fetch_v3 第二级A）。"""
from __future__ import annotations
import json, os, urllib.request
from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
TINYFISH_METHOD = "tinyfish"
_ENDPOINT = "https://api.fetch.tinyfish.ai"
_MAX_ERR_CHARS = 100
def _result(url: str, *, success: bool, error: str | None = None, content: str = "", title: str = "") -> dict:
    return {
        "url": url,
        "content": content,
        "html": "",          # 本层只产 markdown，无 raw html
        "title": title,
        "length": len(content),
        "success": success,
        "error": error,
        "fetch_method": TINYFISH_METHOD,
    }
def enabled() -> bool:
    """渲染层开关：ARGO_FETCH_TINYFISH=0 关闭，默认开启。"""
    try:
        from engine_env import env_flag
        return env_flag("ARGO_FETCH_TINYFISH")
    except ImportError:
        return os.environ.get("ARGO_FETCH_TINYFISH", "1").strip().lower() not in ("0", "false", "no", "off")
def _api_key() -> str:
    try:
        from engine_env import get_env
        return get_env("TINYFISH_API_KEY")
    except ImportError:
        return (os.environ.get("ARGO_TINYFISH_API_KEY") or os.environ.get("TINYFISH_API_KEY", ""))
def fetch(url: str, max_chars: int = 8000, timeout: float = 8.0) -> dict:
    """TinyFish 免费渲染（直连 HTTP，无外部 CLI 依赖）。"""
    api_key = _api_key().strip()
    if not api_key: return _result(url, success=False, error="TINYFISH_API_KEY not configured")
    body = json.dumps({"urls": [url], "format": "markdown"}).encode("utf-8")
    req = urllib.request.Request(_ENDPOINT, data=body, headers={"X-API-Key": api_key, "Content-Type": "application/json"}, method="POST")
    try:
        with open_url(req, timeout=timeout) as resp: raw = resp.read().decode("utf-8")
        data = json.loads(raw)
    except Exception as e:
        return _result(url, success=False, error=str(e)[:_MAX_ERR_CHARS])
    results = data.get("results") or []; errors = data.get("errors") or []; err_msg = ""
    if errors: e0 = errors[0]; err_msg = (e0.get("message") or e0.get("error") if isinstance(e0, dict) else str(e0))
    item = results[0] if results and isinstance(results[0], dict) else {}
    if not item: return _result(url, success=False, error=(err_msg or "tinyfish empty result")[:_MAX_ERR_CHARS])
    text = (item.get("text") or "").strip()
    if not text: return _result(url, success=False, error=(err_msg or "tinyfish empty content")[:_MAX_ERR_CHARS])
    from fulltext_store import finalize_delivery
    out = _result(url, success=True, content=text, title=item.get("title") or ""); return finalize_delivery(url, out, max_chars)
