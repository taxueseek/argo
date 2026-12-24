#!/usr/bin/env python3
"""免 key（keyless）通道构建器：官方匿名额度源。"""
from __future__ import annotations
from search_outcome import make_error_outcome
import json, re, urllib.request
from typing import Any
from engines_base import http_open, safe_search
from engines_builders_tech import _mcp_error_of, _parse_mcp_wire
_KEENABLE_MCP_URL = "https://api.keenable.ai/mcp"
_KEENABLE_BLOCK_RE = re.compile(r"\n\s*-{3,}\s*\n")
def _keenable_block_to_result(block: str) -> dict[str, Any] | None:
    text = (block or "").strip()
    if not text: return None
    title = re.search(r"(?m)^Title:\s*(.+?)\s*$", text)
    url = re.search(r"(?m)^URL:\s*(\S+)\s*$", text)
    if not title or not url: return None
    published = re.search(r"(?m)^Published:\s*(\S+)", text)
    body = ""
    m = re.search(r"(?ms)^Snippets:\s*\n?(.*)$", text)
    if m: body = m.group(1)
    body = re.sub(r"\[\.\.\.\]", " ", body); body = re.sub(r"\s+", " ", body).strip()
    row: dict[str, Any] = {"title": title.group(1).strip()[:200], "url": url.group(1).strip(), "snippet": body[:300], "source": "keenable_free"}
    if published: row["published_at"] = published.group(1).strip()[:32]
    return row
def _build_keenable_free_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout
        arguments: dict[str, Any] = {"query": query, "mode": "realtime"}
        # 与 keyed 通道同一契约（见 query_operators.compile_provider_params）：
        # site: 在路由前已被剥离，不下推就退化成裸关键词，平台限定查询全落空。
        from query_operators import compile_provider_params
        arguments.update(compile_provider_params("keenable_free", query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until"), depth=kwargs.get("depth", "fast")))
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_web_pages", "arguments": arguments}}).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " "AppleWebKit/537.36 (KHTML, like Gecko) " "Chrome/120.0.0.0 Safari/537.36"}
        req = urllib.request.Request(_KEENABLE_MCP_URL, data=body, headers=headers)
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: raw = resp.read().decode("utf-8", "replace")
        except Exception as e:
            return make_error_outcome("keenable_free", f"keenable_free mcp: {type(e).__name__}: {e}", source="keenable_free")
        data = _parse_mcp_wire(raw)
        if not isinstance(data, dict): return make_error_outcome("keenable_free", "keenable_free: 响应不是可解析的 MCP 应答", source="keenable_free")
        mcp_err = _mcp_error_of(data)
        if mcp_err: return make_error_outcome("keenable_free", mcp_err, source="keenable_free")
        content = ((data.get("result") or {}).get("content") or []); text = "".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
        if not text.strip(): return []
        out: list[dict[str, Any]] = []
        for block in _KEENABLE_BLOCK_RE.split("\n" + text):
            row = _keenable_block_to_result(block)
            if row: out.append(row)
            if len(out) >= max(1, int(n)): break
        return out
    return _engine
