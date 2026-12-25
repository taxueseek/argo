#!/usr/bin/env python3
"""fetch_keenable.py — Keenable 云端抓取层（fetch_v3 L1 车道）。

文档：https://docs.keenable.ai/api-reference/fetch-post
- 有 Key（ARGO_KEENABLE_API_KEY 或 KEENABLE_API_KEY）：
  POST https://api.keenable.ai/v1/fetch（Header: X-API-Key）
- 无 Key（匿名公共池，按 IP 限流）：
  POST https://api.keenable.ai/v1/fetch/public（Header: X-Keenable-Title: Argo）
单次抓 1 个 URL，返回 clean Markdown；失败时返回 success=False 与明确错误供主链降级。
开关：ARGO_FETCH_KEENABLE=0 关闭，默认开启。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import engine_states
from engine_env import env_flag, get_env
from net_proxy import open_url

KEENABLE_FETCH_URL = "https://api.keenable.ai/v1/fetch"
KEENABLE_FETCH_PUBLIC_URL = "https://api.keenable.ai/v1/fetch/public"
KEENABLE_APP_TITLE = "Argo"
_MAX_ERR_CHARS = 240


def enabled() -> bool:
    """抓取层开关：ARGO_FETCH_KEENABLE=0 关闭，默认开启（同 jina/contextdev 口径）。"""
    return env_flag("ARGO_FETCH_KEENABLE")


def _api_key() -> str:
    """读取 Keenable API Key：ARGO_KEENABLE_API_KEY 优先，其次官方标准 KEENABLE_API_KEY。"""
    return (get_env("ARGO_KEENABLE_API_KEY") or get_env("KEENABLE_API_KEY")).strip()


def has_api_key() -> bool:
    """是否已配置 Keenable API Key（供 L1 阶梯排序优先走自有配额车道）。"""
    return bool(_api_key())


def _result(
    url: str,
    *,
    success: bool,
    error: str | None = None,
    content: str = "",
    title: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "url": url,
        "content": content,
        "html": "",
        "title": title,
        "length": len(content),
        "success": success,
        "error": error,
        "fetch_method": engine_states.FETCH_KEENABLE,
    }
    if extra:
        out.update(extra)
    return out


def _format_error(raw: str) -> str:
    """从 Keenable JSON 错误体提取 code 与 message；非 JSON 则截断原文。"""
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        obj = json.loads(text)
    except ValueError:
        return text[:_MAX_ERR_CHARS]
    if isinstance(obj, dict):
        # 官方错误体 error 为短标签字符串、message 为具体原因、code 为机器码；
        # 同时兼容早期嵌套 error: {code, message} 形态。
        err = obj.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or obj.get("code") or "").strip()
            msg = str(err.get("message") or obj.get("message") or "").strip()
        else:
            code = str(obj.get("code") or "").strip()
            msg = str(obj.get("message") or "").strip() or (err.strip() if isinstance(err, str) else "")
        detail = f"{code}: {msg}" if (code and msg) else (code or msg)
        if detail:
            return detail[:_MAX_ERR_CHARS]
    return text[:_MAX_ERR_CHARS]


def _opener(req: urllib.request.Request, timeout: float = 20.0):
    """模块级 open_url 转发，保留测试对 fetch_keenable.open_url 的替换点。"""
    return open_url(req, timeout=timeout)


def _req_timeout(timeout: float | None) -> float:
    """与 fetch_contextdev 同一紧预算口径：显式传入小预算时不穿透总预算。"""
    if timeout is None:
        return 20.0
    t = float(timeout)
    return max(t, 2.0) if t < 15.0 else min(max(t, 20.0), 45.0)


def fetch(url: str, max_chars: int = 8000, timeout: float | None = None) -> dict[str, Any]:
    """调用 Keenable /v1/fetch（有 Key）或 /v1/fetch/public（无 Key）获取 clean Markdown。"""
    key = _api_key()
    endpoint = KEENABLE_FETCH_URL if key else KEENABLE_FETCH_PUBLIC_URL
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-API-Key"] = key
    else:
        headers["X-Keenable-Title"] = KEENABLE_APP_TITLE

    payload: dict[str, Any] = {"urls": [url]}
    if max_chars and max_chars > 0:
        payload["content"] = {"max_chars": int(max_chars)}

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with _opener(req, timeout=_req_timeout(timeout)) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except (OSError, ValueError):
            err_body = ""
        detail = _format_error(err_body)
        msg = f"keenable HTTP {e.code}" + (f": {detail}" if detail else "")
        return _result(url, success=False, error=msg[:_MAX_ERR_CHARS])
    except Exception as e:
        return _result(url, success=False, error=f"keenable {type(e).__name__}: {e}"[:_MAX_ERR_CHARS])

    try:
        data = json.loads(raw)
    except ValueError:
        return _result(url, success=False, error="keenable: 响应非 JSON")

    if not isinstance(data, dict):
        return _result(url, success=False, error="keenable: 响应非对象")

    items = data.get("results")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return _result(url, success=False, error="keenable: 响应缺少 results[0]")

    item = items[0]
    item_err = item.get("error")
    if isinstance(item_err, dict):
        code = str(item_err.get("code") or "").strip()
        emsg = str(item_err.get("message") or "").strip()
        status = item_err.get("status")
        prefix = f"keenable item {status}" if status is not None else "keenable item"
        detail = f"{code}: {emsg}" if (code and emsg) else (code or emsg or "unknown")
        return _result(url, success=False, error=f"{prefix} {detail}"[:_MAX_ERR_CHARS])
    # 上游也可能把 error 写成非空字符串（如 "target timeout"）：不能静默丢弃后误报 empty content。
    if isinstance(item_err, str) and item_err.strip():
        return _result(url, success=False, error=f"keenable item {item_err.strip()}"[:_MAX_ERR_CHARS])

    text = str(item.get("content") or "").strip()
    if not text:
        return _result(url, success=False, error="keenable empty content")

    title = str(item.get("title") or "").strip()[:200]
    extra: dict[str, Any] = {}
    if item.get("truncated") is True:
        extra["keenable_truncated"] = True
    if isinstance(item.get("total_chars"), int):
        extra["keenable_total_chars"] = item["total_chars"]
    if not key:
        extra["keenable_keyless"] = True

    out = _result(url, success=True, content=text, title=title, extra=extra)
    from fulltext_store import finalize_delivery
    return finalize_delivery(url, out, max_chars)
