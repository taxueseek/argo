#!/usr/bin/env python3
"""fetch_contextdev.py — Context.dev 云端抓取层（fetch_v3 第二级云渲染车道）。

接口：POST https://api.context.dev/v1/web/scrape
  body: {"url": ..., "formats": {"markdown": true}, "sharedParams": {"mainContentOnly": true}}
响应：{markdown: {requested, success, data}, metadata: {title, ...}, ...}
失败：HTTP 非 200 或 markdown.success=false，提取 message / error_code。
认证：免 Key 可用（限流、不计费）；配置 CONTEXT_DEV_API_KEY（或 ARGO_CONTEXT_DEV_API_KEY）
      后带 Authorization: Bearer 走账号额度。
成本：免 Key 不计费；配 Key 后 1 credit/请求（免费组织 1000 credits/月）。
"""
from __future__ import annotations
import json, os, sys, urllib.error, urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
try:
    import engine_states
    CONTEXTDEV_METHOD = engine_states.FETCH_CONTEXTDEV
except Exception:  # engine_states 词表未收录时兜底，避免 import 失败拖垮整链
    CONTEXTDEV_METHOD = "contextdev"

_ENDPOINT = "https://api.context.dev/v1/web/scrape"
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
    """可选 Key：优先 ARGO_CONTEXT_DEV_API_KEY，其次 CONTEXT_DEV_API_KEY（含 env 文件热读）。"""
    try:
        from engine_env import get_env
        return get_env("ARGO_CONTEXT_DEV_API_KEY").strip()
    except ImportError:
        return ""


def _error_message(raw: str, status: int | None = None, md: dict | None = None) -> str:
    """从响应体提取可读错误（message / error_code），截断后透传。"""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        text = raw.strip()
        if text:
            return text[:_MAX_ERR_CHARS]
        return f"HTTP {status}" if status else "contextdev empty response"
    if isinstance(md, dict):
        parts = [p for p in (str(md.get("error_code") or "").strip(),
                             str(md.get("message") or "").strip()) if p]
        if parts:
            return ": ".join(parts)[:_MAX_ERR_CHARS]
    if isinstance(data, dict):
        msg = data.get("message")
        if isinstance(msg, list):
            msg = "; ".join(str((m or {}).get("message") if isinstance(m, dict) else m) for m in msg)
        code = data.get("error_code")
        parts = [p for p in (str(code or "").strip(), str(msg or "").strip()) if p]
        if parts:
            return ": ".join(parts)[:_MAX_ERR_CHARS]
    if status:
        return f"HTTP {status}"
    return "contextdev empty response"


def fetch(url: str, max_chars: int = 8000, timeout: float = 8.0) -> dict:
    """Context.dev 云端抓取（JS 渲染 + 代理升级）；失败返回 success=False 供主链降级。"""
    api_key = _api_key()
    # 云端含渲染/代理升级阶梯，实测重页 1.6~12.5s；下限 20s 防误杀，
    # 上限 45s 与主链默认 deadline（ARGO_FETCH_DEADLINE_S=60）留出降级余量。
    req_timeout = min(max(float(timeout or 8.0), 20.0), 45.0)
    payload = {
        "url": url,
        "formats": {"markdown": True},
        "sharedParams": {"mainContentOnly": True},
    }
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(_ENDPOINT, data=body, headers=headers, method="POST")
    try:
        with open_url(req, timeout=req_timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", "replace") if hasattr(e, "read") else ""
        except Exception:
            err_body = ""
        msg = _error_message(err_body, e.code) if err_body else f"HTTP {e.code}"
        return _result(url, success=False,
                       error=f"contextdev HTTP {e.code}: {msg[:_MAX_ERR_CHARS]}")
    except Exception as e:
        return _result(url, success=False,
                       error=f"contextdev: {str(e)[:_MAX_ERR_CHARS]}")
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return _result(url, success=False, error="contextdev: 响应非 JSON")
    if not isinstance(data, dict):
        return _result(url, success=False, error=_error_message(raw))
    md = data.get("markdown")
    if not isinstance(md, dict) or md.get("success") is not True:
        return _result(url, success=False, error=_error_message(raw, md=md if isinstance(md, dict) else None))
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
