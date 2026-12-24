#!/usr/bin/env python3
"""免 key（keyless）通道构建器：官方匿名 REST JSON 源。

文档：https://docs.keenable.ai/api-reference/search
无 Key 调用 POST https://api.keenable.ai/v1/search/public（Header: X-Keenable-Title: Argo），
直接返回结构化 JSON（results: [{title, url, snippet, published_at, acquired_at}]），
替代旧版 MCP 文本块正则解析。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from engines_base import http_open, safe_search
from search_outcome import make_error_outcome

_KEENABLE_PUBLIC_SEARCH_URL = "https://api.keenable.ai/v1/search/public"
_KEENABLE_APP_TITLE = "Argo"
_DEFAULT_SNIPPET_MAX_LEN = 400


def _keenable_error_detail(raw: str) -> str:
    """从 Keenable JSON 错误响应提取 code 与 message；非 JSON 截断原文。"""
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        obj = json.loads(text)
    except ValueError:
        return text[:200]
    if isinstance(obj, dict):
        # 官方错误体形如 {"error": "Bad request", "message": "...", "code": "..."}：
        # error 是短标签、message 才是具体原因；同时兼容嵌套 error 对象。
        err = obj.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or obj.get("code") or "").strip()
            msg = str(err.get("message") or obj.get("message") or "").strip()
        else:
            code = str(obj.get("code") or "").strip()
            msg = str(obj.get("message") or "").strip() or (err.strip() if isinstance(err, str) else "")
        detail = f"{code}: {msg}" if (code and msg) else (code or msg)
        if detail:
            return detail[:200]
    return text[:200]


def _keenable_item_to_result(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    title = str(item.get("title") or "").strip()
    url = str(item.get("url") or "").strip()
    if not title or not url:
        return None
    snippet = " ".join(str(item.get("snippet") or "").split())[:_DEFAULT_SNIPPET_MAX_LEN]
    row: dict[str, Any] = {
        "title": title[:200],
        "url": url,
        "snippet": snippet,
        "source": "keenable_free",
    }
    pub = str(item.get("published_at") or "").strip()
    if pub:
        row["published_at"] = pub[:32]
    return row


def _build_keenable_free_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)

    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout
        max_results = max(1, min(int(n), 50))
        payload: dict[str, Any] = {
            "query": query,
            "max_results": max_results,
            "snippet_max_length": _DEFAULT_SNIPPET_MAX_LEN,
        }
        # 与 keyed 通道同一契约（见 query_operators.compile_provider_params）：
        # site: 在路由前已被剥离，不下推就退化成裸关键词，平台限定查询全落空。
        from query_operators import compile_provider_params
        payload.update(compile_provider_params(
            "keenable_free", query,
            operators=kwargs.get("operators"),
            since=kwargs.get("since"),
            until=kwargs.get("until"),
            depth=kwargs.get("depth", "fast"),
        ))
        headers = {
            "Content-Type": "application/json",
            "X-Keenable-Title": _KEENABLE_APP_TITLE,
        }
        req = urllib.request.Request(
            _KEENABLE_PUBLIC_SEARCH_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", "replace")
            except (OSError, ValueError):
                err_body = ""
            detail = _keenable_error_detail(err_body)
            msg = f"keenable_free HTTP {e.code}" + (f": {detail}" if detail else "")
            return make_error_outcome("keenable_free", msg, source="keenable_free")
        except Exception as e:
            return make_error_outcome("keenable_free", f"keenable_free rest: {type(e).__name__}: {e}", source="keenable_free")
        try:
            data = json.loads(raw)
        except ValueError:
            return make_error_outcome("keenable_free", "keenable_free: 响应不是可解析的 JSON", source="keenable_free")
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return make_error_outcome("keenable_free", "keenable_free: 响应缺少 results 列表", source="keenable_free")
        out: list[dict[str, Any]] = []
        for item in data["results"]:
            row = _keenable_item_to_result(item)
            if row:
                out.append(row)
            if len(out) >= max_results:
                break
        return out

    return _engine
