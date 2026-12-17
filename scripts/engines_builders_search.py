#!/usr/bin/env python3
"""专用构建器：通用搜索 API（parallel.ai / you.com）——按官方文档保持一致"""
from __future__ import annotations
from search_outcome import make_error_outcome
import json, os, re, sys, urllib.error, urllib.request
from typing import Any
from engines_base import safe_search, http_open, mcp_error_of as _mcp_error_of
from engine_env import get_env
from engines_http import lazy_logger
logger = lazy_logger()
_PARALLEL_URL = "https://api.parallel.ai/v1/search"
def _parallel_key() -> str: return get_env(["ARGO_PARALLEL_API_KEY", "PARALLEL_API_KEY"])
def _parallel_mode(query: str, depth: str) -> str:
    if depth == "deep": return "advanced"
    return "basic"
def _build_parallel_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, depth: str = "fast", **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; key = _parallel_key()
        if not key: return make_error_outcome("parallel", "PARALLEL_API_KEY 未设置", source="parallel")
        limit = max(1, int(n or 5))
        try:
            from query_variants import generate_query_variations
            queries = generate_query_variations(query)[:3] or [query]
        except Exception:
            queries = [query]
        body = {"objective": f"Find the latest, most relevant information about: {query}", "search_queries": queries, "mode": _parallel_mode(query, depth), "advanced_settings": {"max_results": min(limit, 20), "excerpt_settings": {"max_chars_per_result": 300}}}
        from query_operators import compile_provider_params
        _p_hints = compile_provider_params("parallel", query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until"), depth=depth)
        if _p_hints.get("source_policy"): body["advanced_settings"]["source_policy"] = _p_hints["source_policy"]
        req = urllib.request.Request(_PARALLEL_URL, data=json.dumps(body).encode("utf-8"), headers={"X-Api-Key": key, "Content-Type": "application/json"})
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            logger.warning(f"parallel 请求失败: {e}")
            return []
        results: list[dict[str, Any]] = []
        for item in (data.get("results") or [])[:limit]:
            title = str(item.get("title") or "")[:200]
            url = str(item.get("url") or "")
            if not (title or url): continue
            excerpts = item.get("excerpts") or []
            snippet = str(excerpts[0])[:300] if excerpts else ""
            results.append({"title": title, "url": url, "snippet": snippet, "source": "parallel", "published_at": str(item.get("publish_date") or "")[:64]})
        return results
    return _engine
_PARALLEL_FREE_MCP_URL = "https://search.parallel.ai/mcp"
def _build_parallel_free_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; limit = max(1, int(n or 5))
        try:
            from query_variants import generate_query_variations
            queries = generate_query_variations(query)[:3] or [query]
        except Exception:
            queries = [query]
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "web_search", "arguments": {"objective": f"Find the latest, most relevant information about: {query}", "search_queries": queries}}}
        try:
            from http_client import HttpClient
            client = HttpClient(timeout=to, max_retries=0, jitter=False)
            resp = client.post(_PARALLEL_FREE_MCP_URL, body=body, extra_headers={"Content-Type": "application/json"})
        except ImportError:
            return []
        if resp.get("status", 0) >= 400 or not resp.get("text"):
            try:
                from engines_base import _note_http_failure
                _note_http_failure("parallel_free", resp.get("status") or 0, resp.get("text") or resp.get("error", ""))
            except Exception:
                pass
            return []
        try:
            data = json.loads(resp["text"])
        except (ValueError, TypeError):
            return []
        mcp_err = _mcp_error_of(data, source="parallel_free")
        if mcp_err:
            logger.warning(f"parallel_free 上游错误: {mcp_err}")
            return make_error_outcome("parallel_free", mcp_err, source="parallel_free")
        inner: dict[str, Any] = {}
        for block in (data.get("result", {}).get("content") or []):
            text = block.get("text", "") if isinstance(block, dict) else str(block)
            try:
                parsed = json.loads(text)
            except (ValueError, TypeError):
                continue
            if isinstance(parsed, dict) and parsed.get("results"): inner = parsed; break
        results: list[dict[str, Any]] = []
        for item in (inner.get("results") or [])[:limit]:
            title = str(item.get("title") or "")[:200]
            url = str(item.get("url") or "")
            if not (title or url): continue
            excerpts = item.get("excerpts") or []
            snippet = str(excerpts[0])[:300] if excerpts else ""
            results.append({"title": title, "url": url, "snippet": snippet, "source": "parallel_free", "published_at": str(item.get("publish_date") or "")[:64]})
        return results
    return _engine
_SELTZ_URL = "https://api.seltz.ai/v1/search"
def _seltz_key() -> str: return get_env(["ARGO_SELTZ_API_KEY", "SELTZ_API_KEY"])
_SELTZ_SCOPES = ("news", "wikipedia", "people", "companies")
def _build_seltz_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15); scope = str(spec.get("scope") or "").strip().lower()
    if scope and scope not in _SELTZ_SCOPES:
        logger.warning(f"seltz: 未知 scope {scope!r}（上游会返回 404），本轮不传 scope")
        scope = ""
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        key = _seltz_key()
        if not key: return make_error_outcome("seltz", "SELTZ_API_KEY 未设置", source="seltz")
        to = _timeout or timeout; limit = max(1, int(n or 5))
        body: dict[str, Any] = {"query": query, "max_results": min(limit, 10)}
        if scope: body["scope"] = scope
        req = urllib.request.Request(_SELTZ_URL, data=json.dumps(body).encode("utf-8"), headers={"x-api-key": key, "Content-Type": "application/json"})
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            logger.warning(f"seltz 请求失败: {e}")
            return []
        results: list[dict[str, Any]] = []
        for item in (data.get("documents") or [])[:limit]:
            url = str(item.get("url") or ""); content = str(item.get("content") or "")
            title = str(item.get("title") or "") or content.split("\n")[0].lstrip("# ").strip()[:120]
            if not (title or url): continue
            results.append({"title": title[:200], "url": url, "snippet": content[:300], "source": "seltz", "published_at": str(item.get("published_date") or "")[:64]})
        return results
    return _engine
_YOU_URL = "https://ydc-index.io/v1/search"
def _you_key() -> str: return get_env(["ARGO_YDC_API_KEY", "YDC_API_KEY"])
def _you_freshness(query: str) -> str:
    try:
        from cache import is_freshness_sensitive_query
        if is_freshness_sensitive_query(query or ""): return "day"
    except Exception:
        pass
    return ""
def _you_language(query: str) -> str:
    try:
        from lang_detect import detect_language
        lang = detect_language(query or "")
        if lang: return {"zh": "zh", "ja": "ja"}.get(lang, "en")
    except Exception:
        pass
    return "zh" if any("\u4e00" <= c <= "\u9fff" for c in (query or "")) else "en"
def _build_you_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; key = _you_key()
        if not key: return make_error_outcome("you", "YDC_API_KEY 未设置", source="you")
        body: dict[str, Any] = {"query": query, "count": max(1, int(n or 5))}
        from query_operators import compile_provider_params, is_evergreen_tech_query
        _y_hints = compile_provider_params("you", query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until")); freshness = "" if is_evergreen_tech_query(query) else _you_freshness(query)
        if freshness: body["freshness"] = freshness
        body["language"] = _y_hints.get("language") or _you_language(query)
        for _k in ("country", "boost_domains"):
            if _k in _y_hints: body[_k] = _y_hints[_k]
        req = urllib.request.Request(_YOU_URL, data=json.dumps(body).encode("utf-8"), headers={"X-API-Key": key, "Content-Type": "application/json"})
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            logger.warning(f"you 请求失败: {e}")
            return []
        results: list[dict[str, Any]] = []
        for kind in ("news", "web"):
            for item in (data.get("results", {}).get(kind) or [])[: max(1, int(n or 5))]:
                title = str(item.get("title") or "")[:200]
                url = str(item.get("url") or "")
                if not (title or url): continue
                results.append({"title": title, "url": url, "snippet": str(item.get("description") or "")[:300], "source": f"you_{kind}", "published_at": str(item.get("page_age") or "")[:10]})
        return results
    return _engine
_CONTEXTDEV_URL = "https://api.context.dev/v1/search"
def _contextdev_key() -> str: return get_env(["ARGO_CONTEXT_DEV_API_KEY", "CONTEXT_DEV_API_KEY"])
def _contextdev_error(e: Exception) -> str:
    code = getattr(e, "code", 0) or 0
    detail = ""
    try:
        raw = e.read().decode("utf-8", errors="replace") if hasattr(e, "read") else ""
        data = json.loads(raw) if raw.strip() else {}
        if isinstance(data, dict):
            ec = str(data.get("error_code") or "").strip(); msg = str(data.get("message") or "").strip()
            detail = f"{ec}: {msg}" if ec and msg else (msg or ec)
        elif raw:
            detail = raw[:200]
    except Exception:
        detail = ""
    if not detail: detail = str(e)[:200]
    return f"contextdev HTTP {code}: {detail}" if code else f"contextdev: {detail}"
def _build_contextdev_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20); hl_chars = int(spec.get("highlights_max_chars") or 600)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, depth: str = "fast", **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; key = _contextdev_key(); limit = max(1, min(int(n or 5), 100 if key else 10))
        index: dict[str, Any] = {"id": "web"}
        try:
            from query_operators import compile_provider_params
            hints = compile_provider_params("contextdev", query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until"), depth=depth)
        except Exception:
            hints = {}
        for k in ("includeDomains", "excludeDomains", "languages", "date"):
            if hints.get(k): index[k] = hints[k]
        if key: index["highlights"] = {"maxCharacters": hl_chars}
        headers = {"Content-Type": "application/json"}
        if key: headers["Authorization"] = f"Bearer {key}"
        body = {"query": str(query or "")[:500], "limit": limit, "index": index}
        req = urllib.request.Request(_CONTEXTDEV_URL, data=json.dumps(body).encode("utf-8"), headers=headers)
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err = _contextdev_error(e); logger.warning(f"contextdev 请求失败: {err}")
            return make_error_outcome("contextdev", err, source="contextdev")
        except Exception as e:
            err = _contextdev_error(e); logger.warning(f"contextdev 请求失败: {err}")
            return make_error_outcome("contextdev", err, source="contextdev")
        results: list[dict[str, Any]] = []
        for item in (data.get("results") or [])[:limit]:
            if not isinstance(item, dict): continue
            title = str(item.get("title") or "")[:200]; url = str(item.get("url") or "")
            if not (title or url): continue
            desc = str(item.get("description") or "").strip()
            raw_hl = item.get("highlights") or []
            hl = [str(x).strip() for x in raw_hl if isinstance(x, str) and x.strip()] if isinstance(raw_hl, list) else []
            snippet = ("\n\n".join(hl) if hl else desc)[:1200]
            results.append({"title": title, "url": url, "snippet": snippet, "source": "contextdev", "published_at": str(item.get("published_at") or "")[:64]})
        return results
    return _engine
