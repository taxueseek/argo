#!/usr/bin/env python3
"""批次十二构建器：CN 通用搜索补源（2026-09-28，9044621）。"""
from __future__ import annotations
import json, logging, re, urllib.request
from typing import Any
from engines_base import http_open, safe_search, _parse_html_links_selectolax
logger = logging.getLogger("unified_search.engines")
def _make_cn_serp_engine(spec: dict[str, Any], *, source: str, url_prefix: str, selector: str, headers: dict[str, str], label: str, exclude: tuple[str, ...] = (), require_http: bool = False) -> Any:
    timeout = spec.get("timeout", 10)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        import urllib.parse as up
        from query_operators import compile_provider_params
        compiled = compile_provider_params(source, query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until"), depth=kwargs.get("depth", "fast"))
        effective_q = str(compiled.get("q") or query)
        req = urllib.request.Request(url_prefix + up.quote(effective_q), headers=headers)
        try:
            with http_open(req, timeout=_timeout or timeout, engine=spec.get("_name", "")) as resp:
                page = resp.read().decode("utf-8", "replace")
            return _parse_html_links_selectolax(page, selector, source=source, limit=n, exclude_substrings=exclude, require_http=require_http)
        except Exception as e:
            logger.warning(f"{label}失败: {e}")
            return []
    return _engine
def _build_so_engine(spec: dict[str, Any]) -> Any:
    return _make_cn_serp_engine(spec, source="so", url_prefix="https://www.so.com/s?q=", selector="h3 a[href]", headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.so.com/"}, label="360 搜索")
def _build_shenma_engine(spec: dict[str, Any]) -> Any:
    return _make_cn_serp_engine(spec, source="shenma", url_prefix="https://m.sm.cn/s?q=", selector='a[class*="result"][href]', headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1", "Referer": "https://m.sm.cn/"}, label="神马搜索", exclude=("sm.cn",), require_http=True)
def _build_repology_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; cleaned = re.sub(r"[，,。？！?\s]+", " ", query or "").strip(); tokens = [t for t in cleaned.split(" ") if t and not any(w in t.lower() for w in ("包", "版本", "依赖", "软件", "package", "version"))]
        q = tokens[0] if tokens else (cleaned.split(" ")[0] if cleaned else "")
        if not q: return []
        import urllib.parse as up
        url = f"https://repology.org/api/v1/projects/?search={up.quote(q)}"
        from engines_base import _http_get_raw
        raw = _http_get_raw(url, {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}, to, engine="repology")
        if not raw: return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(data, dict): return []
        results: list[dict[str, Any]] = []
        for proj_name, entries in list(data.items())[:n]:
            if not isinstance(entries, list) or not entries: continue
            newest_ver = ""; repos_summary = []
            for item in entries:
                if not isinstance(item, dict): continue
                v = item.get("version") or ""; repo = item.get("repo") or ""; status = item.get("status") or ""
                if status == "newest" and not newest_ver: newest_ver = v
                if any(k in repo for k in ("debian", "arch", "nix", "homebrew", "alpine", "fedora", "ubuntu")):
                    if len(repos_summary) < 4: repos_summary.append(f"{repo}: {v}")
            if not newest_ver and entries: newest_ver = entries[0].get("version", "?")
            repo_text = " · ".join(repos_summary) if repos_summary else f"共收录于 {len(entries)} 个仓库"
            snippet = f"最新版本: {newest_ver} | 主要发行版: {repo_text}"
            results.append({"title": f"{proj_name} (Repology 跨发行版包详情)", "url": f"https://repology.org/project/{proj_name}/versions", "snippet": snippet, "source": "repology"})
        return results
    return _engine
_GREP_APP_MCP_URL = "https://mcp.grep.app"
def _grep_app_arguments(query: str, n: int, engine_params: dict[str, Any] | None = None) -> dict[str, Any]:
    """把参数映射为 grep.app searchGitHub 的 arguments；未给的可选过滤不下发。"""
    args: dict[str, Any] = {"query": query, "perPage": max(1, min(int(n), 10))}
    p = engine_params if isinstance(engine_params, dict) else {}
    for key in ("repo", "path"):
        val = p.get(key)
        if isinstance(val, str) and val.strip(): args[key] = val.strip()
    lang = p.get("language", p.get("lang"))
    if lang:
        if isinstance(lang, str): langs = [x.strip() for x in lang.split(",") if x.strip()]
        elif isinstance(lang, (list, tuple)): langs = [str(x).strip() for x in lang if str(x).strip()]
        else: langs = [str(lang).strip()]
        if langs: args["language"] = langs
    for key in ("useRegexp", "matchCase", "matchWholeWords"):
        if key in p and p[key] not in (None, ""):
            val = p[key]
            args[key] = val if isinstance(val, bool) else str(val).strip().lower() in ("1", "true", "yes", "on")
    return args
def _build_grep_app_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, engine_params: dict[str, Any] | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        from engines_builders_tech import _parse_mcp_wire, _mcp_error_of
        from search_outcome import make_error_outcome
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "searchGitHub", "arguments": _grep_app_arguments(q, n, engine_params)}}
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")}
        req = urllib.request.Request(_GREP_APP_MCP_URL, data=body, headers=headers)
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "grep_app")) as resp: raw = resp.read().decode("utf-8", "replace")
        except Exception as e:
            logger.warning(f"grep_app MCP 请求失败: {e}")
            return make_error_outcome("grep_app", f"grep_app MCP 请求失败: {e}", source="grep_app")
        data = _parse_mcp_wire(raw)
        if not isinstance(data, dict):
            return make_error_outcome("grep_app", "grep_app MCP 响应解析失败", source="grep_app")
        mcp_err = _mcp_error_of(data)
        if mcp_err:
            logger.warning(f"grep_app MCP 上游错误: {mcp_err}")
            return make_error_outcome("grep_app", mcp_err, source="grep_app")
        result = data.get("result")
        if not isinstance(result, dict):
            return make_error_outcome("grep_app", "grep_app MCP 缺少 result 字段", source="grep_app")
        content = result.get("content") or []
        results: list[dict[str, Any]] = []
        for item in content:
            if not isinstance(item, dict): continue
            text = item.get("text") or ""
            if not text: continue
            repo_m = re.search(r"Repository:\s*(\S+)", text)
            path_m = re.search(r"Path:\s*(\S+)", text)
            url_m = re.search(r"URL:\s*(\S+)", text)
            snip_m = re.search(r"Snippets:\s*(.*)", text, re.S)
            repo = repo_m.group(1) if repo_m else ""; path = path_m.group(1) if path_m else ""; url = url_m.group(1) if url_m else ""
            snippet = snip_m.group(1).strip() if snip_m else text[:250]
            if not url: continue
            title = f"{repo}: {path}" if repo and path else (path or repo or "code snippet")
            row: dict[str, Any] = {"title": title, "url": url, "snippet": snippet[:350], "source": "grep_app"}
            if repo: row["repo"] = repo
            if path: row["path"] = path
            results.append(row)
            if len(results) >= n: break
        return results
    return _engine
