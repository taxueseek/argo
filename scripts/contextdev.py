#!/usr/bin/env python3
"""contextdev.py — Context.dev 服务端唯一适配层。

集中管理 Key 读取、HTTP 请求、错误归一化与四个能力：
  - search: POST /v1/search
  - scrape: POST /v1/web/scrape（单页 Markdown）
  - crawl:  POST /v1/web/crawl（多页 Markdown，最多 500 页）
  - map:    GET  /v1/web/urls（站点 URL 地图）

认证：Key 读取 ARGO_CONTEXT_DEV_API_KEY（兼容 CONTEXT_DEV_API_KEY，含
~/.config/argo/env）；不硬编码、不写日志、不暴露给浏览器。search 与 scrape
免 Key 可用；crawl 与 map 需要 Key。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

API_BASE = "https://api.context.dev/v1"
MAX_ERROR_CHARS = 200


class ContextDevError(Exception):
    """Context.dev 上游、网络、鉴权或输入错误。"""

    def __init__(self, message: str, *, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def api_key() -> str:
    """解析可选 Key：ARGO_CONTEXT_DEV_API_KEY 优先，兼容 CONTEXT_DEV_API_KEY。"""
    try:
        from engine_env import get_env
        return str(get_env(["ARGO_CONTEXT_DEV_API_KEY", "CONTEXT_DEV_API_KEY"]) or "").strip()
    except Exception:
        return ""


def configured() -> bool:
    return bool(api_key())


def crawl_enabled() -> bool:
    """云端爬取总开关：ARGO_CRAWL_CONTEXTDEV=0 关闭（默认开）。"""
    try:
        from engine_env import env_flag
        return env_flag("ARGO_CRAWL_CONTEXTDEV")
    except Exception:
        raw = os.environ.get("ARGO_CRAWL_CONTEXTDEV", "1").strip().lower()
        return raw not in ("0", "false", "no", "off")


def _error_parts(data: Any, md: dict | None = None) -> tuple[str, str]:
    code = ""
    message = ""
    if isinstance(md, dict):
        code = str(md.get("error_code") or "").strip()
        message = str(md.get("message") or "").strip()
    if not code and not message and isinstance(data, dict):
        code = str(data.get("error_code") or "").strip()
        msg = data.get("message")
        if isinstance(msg, list):
            msg = "; ".join(str((m or {}).get("message") if isinstance(m, dict) else m) for m in msg)
        message = str(msg or "").strip()
    return code[:80], message[:MAX_ERROR_CHARS]


def error_detail(data: Any, md: dict | None = None) -> str:
    """从响应体提取 `CODE: message`（不带 contextdev 前缀），供调用方透传。"""
    if isinstance(data, str):
        try:
            data = json.loads(data) if data.strip() else {}
        except (ValueError, TypeError):
            return data.strip()[:MAX_ERROR_CHARS] or "contextdev empty response"
    code, message = _error_parts(data, md=md)
    if code and message:
        return f"{code}: {message}"[:MAX_ERROR_CHARS]
    return (message or code or "contextdev empty response")[:MAX_ERROR_CHARS]


def _error_text(raw: str, *, status: int | None = None, md: dict | None = None) -> str:
    detail = error_detail(raw, md=md)
    if status:
        return f"contextdev HTTP {status}: {detail}"[:MAX_ERROR_CHARS + 32]
    return f"contextdev: {detail}"[:MAX_ERROR_CHARS + 32]


def _request(
    method: str,
    path: str,
    *,
    body: dict | None = None,
    params: dict | None = None,
    timeout: float = 20.0,
    opener: Callable[..., Any] | None = None,
    engine: str = "contextdev",
    require_key: bool = False,
) -> dict:
    """单次 HTTP 请求：统一鉴权、代理入口、超时与错误转换。"""
    key = api_key()
    if require_key and not key:
        raise ContextDevError("contextdev: CONTEXT_DEV_API_KEY 未设置（可改用本地 BFS 或写入 ~/.config/argo/env）")
    url = f"{API_BASE}{path}"
    if params:
        q = {k: v for k, v in params.items() if v is not None and v != ""}
        if q:
            url += "?" + urllib.parse.urlencode(q)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    if opener is None:
        def opener(req, timeout=20.0, engine=""):  # noqa: ANN001 - 统一惰性入口
            from net_proxy import open_url
            return open_url(req, timeout=timeout)
    try:
        with opener(req, timeout=timeout, engine=engine) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", "replace") if hasattr(e, "read") else ""
        except Exception:
            err_body = ""
        parsed_code = ""
        try:
            parsed = json.loads(err_body) if err_body.strip() else {}
            if isinstance(parsed, dict):
                parsed_code = str(parsed.get("error_code") or "").strip()
        except (ValueError, TypeError):
            parsed = None
        msg = _error_text(err_body, status=e.code) if err_body else f"contextdev HTTP {e.code}"
        raise ContextDevError(msg[:MAX_ERROR_CHARS + 32], status=e.code, code=parsed_code) from e
    except ContextDevError:
        raise
    except Exception as e:
        raise ContextDevError(f"contextdev: {str(e)[:MAX_ERROR_CHARS]}") from e
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        raise ContextDevError("contextdev: 响应非 JSON")
    if not isinstance(payload, dict):
        raise ContextDevError("contextdev: 响应非对象")
    return payload


def search(
    query: str,
    *,
    limit: int = 10,
    index: dict | None = None,
    timeout: float = 20.0,
    opener: Callable[..., Any] | None = None,
    engine: str = "contextdev",
) -> dict:
    body = {"query": str(query or "")[:500], "limit": int(limit), "index": index if isinstance(index, dict) else {"id": "web"}}
    data = _request("POST", "/search", body=body, timeout=timeout, opener=opener, engine=engine)
    if data.get("error_code") and not data.get("results"):
        raise ContextDevError(_error_text(data))
    return data


def scrape(
    url: str,
    *,
    timeout: float = 20.0,
    opener: Callable[..., Any] | None = None,
    engine: str = "contextdev",
) -> dict:
    body = {"url": url, "formats": {"markdown": True}, "sharedParams": {"mainContentOnly": True}}
    return _request("POST", "/web/scrape", body=body, timeout=timeout, opener=opener, engine=engine)


def _validate_url(url: str) -> str:
    value = str(url or "").strip()
    if not value.lower().startswith(("http://", "https://")):
        raise ContextDevError("contextdev: url 需以 http:// 或 https:// 开头")
    return value


def _validate_regex(value: str, name: str) -> str:
    text = str(value or "").strip()
    if len(text) > 256:
        raise ContextDevError(f"contextdev: {name} 超过 256 字符上限")
    return text


def crawl(
    url: str,
    *,
    max_pages: int = 10,
    max_depth: int = 2,
    stop_after_ms: int = 30000,
    wait_for_ms: int = 500,
    include_subdomains: bool = False,
    pdf: bool = False,
    url_regex: str = "",
    exclude_url_regex: str = "",
    main_content_only: bool = True,
    timeout: float | None = None,
    opener: Callable[..., Any] | None = None,
    engine: str = "contextdev",
) -> dict:
    """调用 POST /v1/web/crawl；返回原始 JSON，供 crawl.py 做页面映射。"""
    url = _validate_url(url)
    if not crawl_enabled():
        raise ContextDevError("contextdev: ARGO_CRAWL_CONTEXTDEV=0 已关闭云端爬取")
    try:
        pages = int(max_pages)
        depth = int(max_depth)
        stop_ms = int(stop_after_ms)
        wait_ms = int(wait_for_ms)
    except (TypeError, ValueError) as e:
        raise ContextDevError("contextdev: max_pages/max_depth/stop_after_ms 需为整数") from e
    if not 1 <= pages <= 500:
        raise ContextDevError("contextdev: max_pages 需在 1–500 之间；超过 500 页请拆分或使用 Context.dev Batch")
    if depth < 0:
        raise ContextDevError("contextdev: max_depth 不能为负数")
    if not 10000 <= stop_ms <= 110000:
        raise ContextDevError("contextdev: stop_after_ms 需在 10000–110000 之间")
    if not 0 <= wait_ms <= 30000:
        raise ContextDevError("contextdev: wait_for_ms 需在 0–30000 之间")
    url_rx = _validate_regex(url_regex, "url_regex")
    excl_rx = _validate_regex(exclude_url_regex, "exclude_url_regex")
    deadline_ms = min(max(stop_ms + 15000, wait_ms + 10000, 15000), 300000)
    body: dict[str, Any] = {
        "url": url,
        "maxPages": pages,
        "maxDepth": depth,
        "useMainContentOnly": bool(main_content_only),
        "stopAfterMs": stop_ms,
        "waitForMs": wait_ms,
        "timeoutOpts": {"milliseconds": deadline_ms, "behavior": "return-partial"},
    }
    if include_subdomains:
        body["followSubdomains"] = True
    if pdf:
        body["pdf"] = {"shouldParse": True}
    if url_rx:
        body["urlRegex"] = url_rx
    if excl_rx:
        body["excludeUrlRegex"] = excl_rx
    req_timeout = float(timeout) if timeout else deadline_ms / 1000.0 + 15.0
    data = _request("POST", "/web/crawl", body=body, timeout=req_timeout, opener=opener, engine=engine, require_key=True)
    if data.get("error_code") and not data.get("results"):
        raise ContextDevError(_error_text(data))
    return data


def map_urls(
    domain: str,
    *,
    max_links: int = 100,
    include_subdomains: bool = False,
    url_regex: str = "",
    exclude_url_regex: str = "",
    search: str = "",
    timeout: float = 60.0,
    opener: Callable[..., Any] | None = None,
    engine: str = "contextdev",
) -> dict:
    """调用 GET /v1/web/urls；返回站点 URL 清单原始 JSON。"""
    if not crawl_enabled():
        raise ContextDevError("contextdev: ARGO_CRAWL_CONTEXTDEV=0 已关闭云端映射")
    domain = str(domain or "").strip().lower()
    if not domain:
        raise ContextDevError("contextdev: map 需要 domain")
    try:
        links = int(max_links)
    except (TypeError, ValueError) as e:
        raise ContextDevError("contextdev: max_pages 需为整数") from e
    if not 1 <= links <= 100000:
        raise ContextDevError("contextdev: map 的 max_pages 需在 1–100000 之间")
    url_rx = _validate_regex(url_regex, "url_regex")
    excl_rx = _validate_regex(exclude_url_regex, "exclude_url_regex")
    topic = str(search or "").strip()
    if topic and not 2 <= len(topic) <= 200:
        raise ContextDevError("contextdev: map 主题查询需在 2–200 字符之间")
    params: dict[str, Any] = {"domain": domain, "maxLinks": links}
    if include_subdomains:
        params["includeSubdomains"] = "true"
    if url_rx:
        params["urlRegex"] = url_rx
    if excl_rx:
        params["excludeUrlRegex"] = excl_rx
    if topic:
        params["search"] = topic
    data = _request("GET", "/web/urls", params=params, timeout=timeout, opener=opener, engine=engine, require_key=True)
    if data.get("success") is False or (data.get("error_code") and not data.get("urls")):
        raise ContextDevError(_error_text(data))
    return data
