#!/usr/bin/env python3
"""engine_probe_adapt.py — 通用搜索 API 与 MCP 源自动探测、自适配与用户级落盘内核。

职责：
  1. 解析 curl / HTTP REST 端点，自动脱敏鉴权头并推断 JSON 结果路径与字段映射；
  2. 连接任意 MCP server（Streamable HTTP 或 stdio），自动握手、tools/list 挑搜索工具、
     试跑 canary、嗅探 JSON/text 响应并合成声明式 `type: mcp` spec；
  3. 统一管理用户级外置源目录（`~/.config/argo/engines/*.yaml`），供 CLI、MCP、DSH、AGY 共享。

安全与正确性边界：
  - 绝不将 curl/header 中的明文密钥写入 YAML（自动替换为 `{ARGO_<ID>_API_KEY}`）；
  - 新合成源一律标 `synthesized: true` 与 `explicit_only: true`，不静默污染自动路由；
  - 探测失败或 `isError` 一律 fail-visible 返回诊断信息，不编造条目或伪造映射。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from engine_env import build_child_env, user_engines_dir  # noqa: E402
from engines_base import http_open  # noqa: E402
from engines_mcp import _HttpChannel, _StdioChannel  # noqa: E402

_ENGINE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")
_QUERY_KEYS = ("query", "q", "search", "keyword", "keywords", "term", "text", "prompt", "input")
_LIMIT_KEYS = ("limit", "count", "num", "perPage", "per_page", "maxResults", "max_results", "size", "top_k", "topK")
_TITLE_KEYS = ("title", "name", "heading", "headline", "subject", "path", "id")
_URL_KEYS = ("url", "link", "href", "html_url", "uri", "permalink", "web_url")
_SUMMARY_KEYS = ("snippet", "description", "summary", "content", "text", "abstract", "body", "excerpt")
_ARRAY_KEYS = ("results", "items", "data", "hits", "organic", "web", "entries", "records", "documents", "docs", "list")
_AUTH_HEADER_KEYS = ("authorization", "x-api-key", "api-key", "apikey", "x-auth-token", "x-token")
_SEARCH_TOOL_HINTS = ("search", "query", "find", "lookup", "grep", "web", "retrieve", "discover")


def sanitize_engine_id(raw: str, prefix: str = "custom") -> str:
    """将域名、工具名或用户输入规范化为合法 engine_id。"""
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", (raw or "").strip().lower()).strip("_-")
    if not cleaned:
        cleaned = prefix
    if not cleaned[0].isalnum():
        cleaned = f"{prefix}_{cleaned}"
    cleaned = cleaned[:63]
    if len(cleaned) < 2:
        cleaned = f"{prefix}_{cleaned}"
    return cleaned


def validate_engine_id(engine_id: str) -> str:
    if not isinstance(engine_id, str) or not _ENGINE_ID_RE.match(engine_id):
        raise ValueError(f"非法 engine_id: {engine_id!r}（仅允许小写字母、数字、下划线与连字符，长度 2-63）")
    return engine_id


def _slug_from_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "api").lower()
    host = re.sub(r"^(www|api|mcp)\.", "", host)
    base = host.split(".")[0] or "custom"
    return sanitize_engine_id(base)


def _env_var_for(engine_id: str) -> str:
    token = re.sub(r"[^A-Z0-9]+", "_", engine_id.upper()).strip("_")
    return f"ARGO_{token}_API_KEY"


def _scrub_headers(headers: dict[str, str], engine_id: str) -> tuple[dict[str, str], list[str], dict[str, str]]:
    """脱敏认证头：返回 (spec_headers, required_env, runtime_headers)。"""
    spec_headers: dict[str, str] = {}
    required_env: list[str] = []
    runtime_headers: dict[str, str] = {}
    env_name = _env_var_for(engine_id)

    for k, v in headers.items():
        if not k or not isinstance(v, str):
            continue
        kl = k.lower()
        runtime_headers[k] = v
        if kl in _AUTH_HEADER_KEYS:
            if "{" in v and "}" in v:
                spec_headers[k] = v
                for m in re.findall(r"\{([A-Z][A-Z0-9_]+)\}", v):
                    if m not in required_env:
                        required_env.append(m)
            elif kl == "authorization" and v.lower().startswith("bearer "):
                spec_headers[k] = f"Bearer {{{env_name}}}"
                if env_name not in required_env:
                    required_env.append(env_name)
            else:
                spec_headers[k] = f"{{{env_name}}}"
                if env_name not in required_env:
                    required_env.append(env_name)
        else:
            spec_headers[k] = v
    return spec_headers, required_env, runtime_headers


# ── curl 解析 ─────────────────────────────────────────────────────────────────

def parse_curl(curl_text: str) -> dict[str, Any]:
    """解析常见 curl 命令为结构化 HTTP 请求描述（url / method / headers / body / canary）。"""
    cleaned = re.sub(r"\\\s*\n", " ", curl_text.strip())
    tokens = shlex.split(cleaned)
    if not tokens:
        raise ValueError("curl 命令为空")
    if tokens[0] == "curl":
        tokens = tokens[1:]

    method = ""
    url = ""
    headers: dict[str, str] = {}
    data_parts: list[str] = []
    force_get = False

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-X", "--request") and i + 1 < len(tokens):
            method = tokens[i + 1].upper()
            i += 2
        elif tok in ("-H", "--header") and i + 1 < len(tokens):
            hdr = tokens[i + 1]
            if ":" in hdr:
                hk, hv = hdr.split(":", 1)
                headers[hk.strip()] = hv.strip()
            i += 2
        elif tok in ("-d", "--data", "--data-raw", "--data-binary", "--data-urlencode") and i + 1 < len(tokens):
            data_parts.append(tokens[i + 1])
            i += 2
        elif tok == "--json" and i + 1 < len(tokens):
            data_parts.append(tokens[i + 1])
            headers.setdefault("Content-Type", "application/json")
            headers.setdefault("Accept", "application/json")
            i += 2
        elif tok in ("-G", "--get"):
            force_get = True
            i += 1
        elif tok == "--url" and i + 1 < len(tokens):
            url = tokens[i + 1]
            i += 2
        elif tok.startswith("-"):
            # 跳过带参未知短/长选项（保守只跳过明确带值的常见 flag）
            if tok in ("-u", "--user", "-A", "--user-agent", "-e", "--referer", "-m", "--max-time", "--connect-timeout"):
                i += 2
            else:
                i += 1
        else:
            if not url and (tok.startswith("http://") or tok.startswith("https://")):
                url = tok
            i += 1

    if not url:
        raise ValueError("未在 curl 命令中识别到 http(s) URL")

    raw_body = "&".join(data_parts) if len(data_parts) > 1 else (data_parts[0] if data_parts else "")
    json_body: dict[str, Any] | None = None
    if raw_body:
        try:
            parsed_body = json.loads(raw_body)
            if isinstance(parsed_body, dict):
                json_body = parsed_body
        except (json.JSONDecodeError, ValueError):
            pass

    if not method:
        method = "GET" if (force_get or not raw_body) else "POST"

    # 从 URL query 或 JSON body 识别 canary 和参数模板
    parsed_url = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed_url.query, keep_blank_values=True)
    params_template: dict[str, Any] = {}
    detected_canary = ""
    for k, vals in qs.items():
        val = vals[0] if vals else ""
        if k.lower() in _QUERY_KEYS:
            if val and not detected_canary:
                detected_canary = val
            params_template[k] = "{query}"
        elif k.lower() in _LIMIT_KEYS:
            params_template[k] = "{n}"
        else:
            params_template[k] = val

    body_template: dict[str, Any] | None = None
    if json_body is not None:
        body_template = {}
        for k, v in json_body.items():
            if k.lower() in _QUERY_KEYS and isinstance(v, str):
                if v and not detected_canary:
                    detected_canary = v
                body_template[k] = "{query}"
            elif k.lower() in _LIMIT_KEYS:
                body_template[k] = "{n}"
            else:
                body_template[k] = v

    base_url = urllib.parse.urlunparse(parsed_url._replace(query=""))
    return {
        "url": base_url,
        "method": method,
        "headers": headers,
        "params": params_template,
        "body": body_template,
        "canary": detected_canary,
    }


# ── JSON 结果路径与字段自动嗅探 ───────────────────────────────────────────────

def _pick_key(sample: dict[str, Any], candidates: tuple[str, ...]) -> str:
    lower_map = {k.lower(): k for k in sample.keys()}
    for cand in candidates:
        if cand in lower_map:
            val = sample[lower_map[cand]]
            if isinstance(val, (str, int, float)) and str(val).strip():
                return lower_map[cand]
    return ""


def infer_json_output_map(payload: Any) -> dict[str, Any]:
    """从任意 JSON 响应中自动推断 items_path 与 item_title/item_url/item_summary。"""
    def _score_list(lst: list[Any]) -> tuple[int, dict[str, str]]:
        dict_items = [x for x in lst if isinstance(x, dict)]
        if not dict_items:
            return 0, {}
        sample = dict_items[0]
        title_k = _pick_key(sample, _TITLE_KEYS)
        url_k = _pick_key(sample, _URL_KEYS)
        summary_k = _pick_key(sample, _SUMMARY_KEYS)
        score = (3 if title_k else 0) + (4 if url_k else 0) + (2 if summary_k else 0)
        if score == 0:
            return 0, {}
        mapping: dict[str, str] = {}
        if title_k:
            mapping["item_title"] = title_k
        if url_k:
            mapping["item_url"] = url_k
        if summary_k:
            mapping["item_summary"] = summary_k
        return score, mapping

    best: tuple[int, str, dict[str, str]] = (0, "", {})

    def _walk(node: Any, prefix: str, depth: int) -> None:
        nonlocal best
        if depth > 4:
            return
        if isinstance(node, list):
            score, mapping = _score_list(node)
            if score > best[0]:
                best = (score, prefix, mapping)
            return
        if isinstance(node, dict):
            # 常见结果容器键优先遍历
            keys = sorted(node.keys(), key=lambda k: (0 if k.lower() in _ARRAY_KEYS else 1, k))
            for k in keys:
                sub_prefix = f"{prefix}.{k}" if prefix else k
                _walk(node[k], sub_prefix, depth + 1)

    _walk(payload, "", 0)
    if best[0] == 0:
        return {}
    out: dict[str, Any] = {"mode": "json"}
    if best[1]:
        out["items"] = best[1]
    out.update(best[2])
    return out


def infer_text_output_map(text: str) -> dict[str, Any]:
    """对常见结构化纯文本响应推断正则 output_map；无法可靠匹配返回空 dict。"""
    if not text or not text.strip():
        return {}
    # 模式 1：Repository / Path / URL 分块（如 grep.app）
    if "Repository:" in text and "URL:" in text and "Path:" in text:
        return {
            "mode": "text",
            "text_split": r"\n(?=Repository: )",
            "item_title_regex": r"Path: (.+)",
            "item_url_regex": r"URL: (\S+)",
            "item_summary_regex": r"(?s)--- Snippet 1[^\n]*---\n(.*)",
        }
    # 模式 2：Markdown 链接行 [title](https://...)
    md_links = re.findall(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", text)
    if md_links:
        return {
            "mode": "text",
            "text_split": r"\n(?=\s*(?:[-*]|\d+\.)\s+\[)",
            "item_title_regex": r"\[([^\]]+)\]\(https?://",
            "item_url_regex": r"\]\((https?://[^\s)]+)\)",
        }
    # 模式 3：Title: ... / URL: ... 键值块
    if re.search(r"(?im)^title\s*:", text) and re.search(r"(?im)^url\s*:\s*https?://", text):
        return {
            "mode": "text",
            "text_split": r"\n\s*\n+",
            "item_title_regex": r"(?im)^title\s*:\s*(.+)$",
            "item_url_regex": r"(?im)^url\s*:\s*(\S+)$",
            "item_summary_regex": r"(?im)^(?:snippet|summary|description)\s*:\s*(.+)$",
        }
    return {}


# ── HTTP 探测与自适配 ─────────────────────────────────────────────────────────

def _render_template(obj: Any, query: str, n: int) -> Any:
    if isinstance(obj, str):
        if obj == "{n}":
            return n
        return obj.replace("{query}", query).replace("{n}", str(n))
    if isinstance(obj, dict):
        return {k: _render_template(v, query, n) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_render_template(v, query, n) for v in obj]
    return obj


def probe_and_adapt_http(
    *,
    url: str = "",
    curl_text: str = "",
    engine_id: str = "",
    method: str = "",
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    canary: str = "python",
    timeout: float = 15.0,
) -> dict[str, Any]:
    """探测 HTTP API 并合成经实测的声明式 spec。"""
    parsed = parse_curl(curl_text) if curl_text.strip() else {}
    final_url = url or parsed.get("url") or ""
    if not final_url:
        raise ValueError("必须提供 url 或 curl_text")
    final_method = (method or parsed.get("method") or "GET").upper()
    merged_headers = dict(parsed.get("headers") or {})
    if headers:
        merged_headers.update(headers)
    final_params = dict(parsed.get("params") or {})
    if params:
        final_params.update(params)
    final_body = body if body is not None else parsed.get("body")
    final_canary = canary or parsed.get("canary") or "python"

    eid = validate_engine_id(engine_id or _slug_from_url(final_url))
    spec_headers, required_env, runtime_headers = _scrub_headers(merged_headers, eid)

    # 若既无 params 又无 body，GET 默认注入 q={query}
    if not final_params and final_body is None and final_method == "GET":
        final_params = {"q": "{query}"}

    # 构造实际探测请求
    req_url = final_url
    rendered_params = _render_template(final_params, final_canary, 5)
    if rendered_params:
        sep = "&" if "?" in req_url else "?"
        req_url = f"{req_url}{sep}{urllib.parse.urlencode(rendered_params)}"

    req_body_bytes: bytes | None = None
    req_headers = {"Accept": "application/json", **runtime_headers}
    if final_body is not None:
        rendered_body = _render_template(final_body, final_canary, 5)
        req_body_bytes = json.dumps(rendered_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(req_url, data=req_body_bytes, headers=req_headers, method=final_method)
    status_code = 0
    raw_text = ""
    try:
        with http_open(req, timeout=timeout, engine=eid) as resp:
            status_code = getattr(resp, "status", 200)
            raw_text = resp.read().decode("utf-8", "replace")
    except Exception as exc:
        return {
            "ok": False,
            "engine_id": eid,
            "stage": "probe",
            "error": str(exc),
            "required_env": required_env,
        }

    try:
        payload = json.loads(raw_text)
    except (json.JSONDecodeError, ValueError):
        return {
            "ok": False,
            "engine_id": eid,
            "stage": "parse",
            "status_code": status_code,
            "error": "响应不是有效 JSON（当前自动适配仅支持 JSON REST API）",
            "sample_preview": raw_text[:400],
            "required_env": required_env,
        }

    output_map = infer_json_output_map(payload)
    if not output_map:
        return {
            "ok": False,
            "engine_id": eid,
            "stage": "infer_output_map",
            "status_code": status_code,
            "error": "未能从响应 JSON 中识别出包含 title/url 的结果数组，请手工指定 output_map",
            "sample_preview": raw_text[:400],
            "required_env": required_env,
        }

    spec: dict[str, Any] = {
        "engine_id": eid,
        "type": "http",
        "enabled": True,
        "explicit_only": True,
        "synthesized": True,
        "cost_tier": "paid" if required_env else "free",
        "label": f"{eid}（自定义 HTTP 源）",
        "family": "web_general",
        "priority": 30,
        "qps": 1,
        "period": "second",
        "timeout": int(timeout),
        "url": final_url,
        "method": final_method,
        "canary_query": final_canary,
        "output_map": {k: v for k, v in output_map.items() if k != "mode"},
    }
    if final_params:
        spec["params"] = final_params
    if final_body is not None:
        spec["body"] = final_body
    if spec_headers:
        spec["headers"] = spec_headers
    if required_env:
        spec["required_env"] = required_env

    # 用标准解析器复验输出条数
    from engines_base import _parse_http_payload
    parsed_items = _parse_http_payload(raw_text, "json", eid, 5, spec["output_map"], spec)
    return {
        "ok": bool(parsed_items),
        "engine_id": eid,
        "stage": "done" if parsed_items else "verify_empty",
        "status_code": status_code,
        "sample_count": len(parsed_items),
        "sample_items": parsed_items[:3],
        "required_env": required_env,
        "spec": spec,
    }


# ── MCP 探测与自适配 ──────────────────────────────────────────────────────────

def _pick_mcp_search_tool(tools: list[dict[str, Any]], requested_tool: str = "") -> dict[str, Any] | None:
    if requested_tool:
        for t in tools:
            if t.get("name") == requested_tool:
                return t
        return None
    best_score = -1
    best_tool: dict[str, Any] | None = None
    for t in tools:
        name = str(t.get("name") or "").lower()
        desc = str(t.get("description") or "").lower()
        schema = t.get("inputSchema") or {}
        props = schema.get("properties") if isinstance(schema, dict) else {}
        prop_names = {k.lower() for k in props.keys()} if isinstance(props, dict) else set()
        score = 0
        if any(h in name for h in _SEARCH_TOOL_HINTS):
            score += 5
        if any(h in desc for h in _SEARCH_TOOL_HINTS):
            score += 2
        if prop_names & set(_QUERY_KEYS):
            score += 4
        if score > best_score:
            best_score = score
            best_tool = t
    return best_tool if best_score > 0 else (tools[0] if len(tools) == 1 else None)


def _build_mcp_arguments(tool_meta: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """根据工具 inputSchema 生成 arguments 模板（含 {query} 与可选 {n}）。"""
    schema = tool_meta.get("inputSchema") or {}
    props = schema.get("properties") if isinstance(schema, dict) else {}
    if not isinstance(props, dict) or not props:
        return {"query": "{query}"}, "query"
    lower_map = {k.lower(): k for k in props.keys()}
    args_tpl: dict[str, Any] = {}
    q_key = ""
    for cand in _QUERY_KEYS:
        if cand in lower_map:
            q_key = lower_map[cand]
            args_tpl[q_key] = "{query}"
            break
    if not q_key:
        # 兜底取第一个 string 类型必填参数
        required = schema.get("required") or []
        for req_k in required:
            if req_k in props and props[req_k].get("type", "string") == "string":
                q_key = req_k
                args_tpl[q_key] = "{query}"
                break
    if not q_key:
        q_key = next(iter(props.keys()))
        args_tpl[q_key] = "{query}"
    for cand in _LIMIT_KEYS:
        if cand in lower_map:
            args_tpl[lower_map[cand]] = "{n}"
            break
    return args_tpl, q_key


def _extract_mcp_preview(result: dict[str, Any]) -> tuple[Any | None, str]:
    """返回 (json_payload_or_none, raw_text)。"""
    if isinstance(result.get("structuredContent"), (dict, list)):
        return result["structuredContent"], ""
    texts: list[str] = []
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            texts.append(block["text"])
    joined = "\n".join(texts).strip()
    if joined:
        try:
            parsed = json.loads(joined)
            if isinstance(parsed, (dict, list)):
                return parsed, joined
        except (json.JSONDecodeError, ValueError):
            pass
    return None, joined


def probe_and_adapt_mcp(
    *,
    transport: str = "http",
    url: str = "",
    command: list[str] | None = None,
    tool: str = "",
    headers: dict[str, str] | None = None,
    env_vars: dict[str, str] | None = None,
    engine_id: str = "",
    canary: str = "python",
    timeout: float = 20.0,
) -> dict[str, Any]:
    """连接 MCP Server，自动发现工具、试跑 canary、推断 output_map 并合成 spec。"""
    if transport not in ("http", "stdio"):
        raise ValueError(f"不支持的 MCP transport: {transport!r}")
    if transport == "http" and not url:
        raise ValueError("transport=http 时必须提供 url")
    if transport == "stdio" and (not command or not isinstance(command, list)):
        raise ValueError("transport=stdio 时必须提供非空 command 列表")

    default_slug = _slug_from_url(url) if transport == "http" else sanitize_engine_id(Path(command[0]).stem)
    eid = validate_engine_id(engine_id or f"{default_slug}_mcp")
    spec_headers, required_env, runtime_headers = _scrub_headers(headers or {}, eid)

    channel: Any = None
    try:
        if transport == "http":
            channel = _HttpChannel(url, runtime_headers, timeout=timeout, eng=eid)
        else:
            extra_env = dict(env_vars or {})
            child_env = build_child_env(list(extra_env.keys()))
            child_env.update(extra_env)
            channel = _StdioChannel(command, child_env, timeout=timeout)

        channel.handshake()
        tools = channel.list_tools()
        if not tools:
            return {"ok": False, "engine_id": eid, "stage": "list_tools", "error": "MCP Server 未暴露任何工具"}

        picked = _pick_mcp_search_tool(tools, requested_tool=tool)
        if picked is None:
            return {
                "ok": False,
                "engine_id": eid,
                "stage": "pick_tool",
                "error": f"未找到匹配的搜索工具（requested={tool!r}），请显式指定 --tool",
                "available_tools": [t.get("name") for t in tools],
            }

        tool_name = str(picked["name"])
        args_tpl, _ = _build_mcp_arguments(picked)
        rendered_args = _render_template(args_tpl, canary, 5)
        result = channel.call_tool(tool_name, rendered_args)
    except Exception as exc:
        return {
            "ok": False,
            "engine_id": eid,
            "stage": "mcp_call",
            "error": str(exc),
            "required_env": required_env,
        }
    finally:
        if channel is not None and hasattr(channel, "close"):
            channel.close()

    if not isinstance(result, dict):
        return {"ok": False, "engine_id": eid, "stage": "mcp_result", "error": "tools/call 返回为空"}
    if result.get("isError"):
        _, err_text = _extract_mcp_preview(result)
        return {
            "ok": False,
            "engine_id": eid,
            "stage": "mcp_tool_error",
            "tool": tool_name,
            "error": f"MCP 工具返回 isError: {err_text[:300]}",
        }

    json_payload, raw_text = _extract_mcp_preview(result)
    output_map = infer_json_output_map(json_payload) if json_payload is not None else infer_text_output_map(raw_text)
    if not output_map:
        return {
            "ok": False,
            "engine_id": eid,
            "stage": "infer_output_map",
            "tool": tool_name,
            "available_tools": [t.get("name") for t in tools],
            "needs_manual_output_map": True,
            "error": "已连通并拿到返回，但未能自动推断 output_map，请根据 sample_preview 手工补充正则或字段路径",
            "sample_preview": raw_text[:500] if raw_text else json.dumps(json_payload, ensure_ascii=False)[:500],
        }

    spec: dict[str, Any] = {
        "engine_id": eid,
        "type": "mcp",
        "enabled": True,
        "explicit_only": True,
        "synthesized": True,
        "cost_tier": "paid" if required_env else "free",
        "label": f"{tool_name}（MCP 连接器）",
        "family": "web_general",
        "priority": 30,
        "qps": 1,
        "period": "second",
        "timeout": int(timeout),
        "transport": transport,
        "tool": tool_name,
        "arguments": args_tpl,
        "canary_query": canary,
        "output_map": output_map,
    }
    if transport == "http":
        spec["url"] = url
        if spec_headers:
            spec["headers"] = spec_headers
    else:
        spec["command"] = list(command or [])
    if required_env:
        spec["required_env"] = required_env

    # 用真实 MCP 结果解析逻辑复验
    from engines_mcp import _result_to_items
    parsed_items = _result_to_items(result, spec, eid, 5)

    return {
        "ok": bool(parsed_items),
        "engine_id": eid,
        "stage": "done" if parsed_items else "verify_empty",
        "tool": tool_name,
        "available_tools": [t.get("name") for t in tools],
        "sample_count": len(parsed_items),
        "sample_items": parsed_items[:3],
        "required_env": required_env,
        "spec": spec,
    }


# ── 用户级自定义源落盘与管理 ──────────────────────────────────────────────────

def save_user_engine(spec: dict[str, Any], *, overwrite: bool = False) -> Path:
    """将引擎 spec 原子写入用户级目录 `~/.config/argo/engines/<engine_id>.yaml`。"""
    import yaml

    eid = validate_engine_id(str(spec.get("engine_id") or ""))
    target_dir = user_engines_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{eid}.yaml"
    if target.exists() and not overwrite:
        raise FileExistsError(f"用户引擎声明已存在: {target}（使用 overwrite=True 覆盖）")

    payload = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{eid}.", suffix=".tmp", dir=str(target_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def list_user_engines() -> list[dict[str, Any]]:
    """列出用户级外置源目录中的所有自定义引擎。"""
    from yaml_load import loads as _yaml_loads

    target_dir = user_engines_dir()
    if not target_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(target_dir.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        try:
            data = _yaml_loads(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            items.append({"engine_id": path.stem, "path": str(path), "error": str(exc)})
            continue
        if not isinstance(data, dict):
            continue
        eid = str(data.get("engine_id") or path.stem)
        items.append({
            "engine_id": eid,
            "type": str(data.get("type") or ("http" if data.get("url") else "unknown")),
            "label": str(data.get("label") or eid),
            "enabled": bool(data.get("enabled", True)),
            "explicit_only": bool(data.get("explicit_only", False)),
            "synthesized": bool(data.get("synthesized", False)),
            "transport": str(data.get("transport") or ""),
            "url": str(data.get("url") or ""),
            "tool": str(data.get("tool") or ""),
            "required_env": list(data.get("required_env") or []),
            "path": str(path),
        })
    return items


def delete_user_engine(engine_id: str) -> bool:
    """删除用户级外置源目录中的指定引擎。"""
    eid = validate_engine_id(engine_id)
    target = user_engines_dir() / f"{eid}.yaml"
    if not target.is_file():
        return False
    target.unlink()
    return True


def _parse_kv_headers(raw_headers: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw_headers or []:
        if ":" in item:
            k, v = item.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Argo 通用自定义源探测与管理 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_mcp = sub.add_parser("probe-mcp", help="探测并适配 MCP 搜索源")
    p_mcp.add_argument("--transport", choices=("http", "stdio"), default="http")
    p_mcp.add_argument("--url", default="")
    p_mcp.add_argument("--command", nargs="+", default=None)
    p_mcp.add_argument("--tool", default="")
    p_mcp.add_argument("--header", action="append", default=[])
    p_mcp.add_argument("--id", dest="engine_id", default="")
    p_mcp.add_argument("--canary", default="python")
    p_mcp.add_argument("--timeout", type=float, default=20.0)
    p_mcp.add_argument("--save", action="store_true")
    p_mcp.add_argument("--overwrite", action="store_true")

    p_http = sub.add_parser("probe-http", help="探测并适配 HTTP/curl 搜索 API")
    p_http.add_argument("--url", default="")
    p_http.add_argument("--curl", default="")
    p_http.add_argument("--method", default="")
    p_http.add_argument("--header", action="append", default=[])
    p_http.add_argument("--id", dest="engine_id", default="")
    p_http.add_argument("--canary", default="python")
    p_http.add_argument("--timeout", type=float, default=15.0)
    p_http.add_argument("--save", action="store_true")
    p_http.add_argument("--overwrite", action="store_true")

    sub.add_parser("list", help="列出用户级自定义源")

    p_del = sub.add_parser("delete", help="删除用户级自定义源")
    p_del.add_argument("--id", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "list":
        print(json.dumps({"ok": True, "dir": str(user_engines_dir()), "engines": list_user_engines()}, ensure_ascii=False))
        return 0
    if args.cmd == "delete":
        removed = delete_user_engine(args.id)
        print(json.dumps({"ok": removed, "engine_id": args.id}, ensure_ascii=False))
        return 0 if removed else 1
    if args.cmd == "probe-mcp":
        res = probe_and_adapt_mcp(
            transport=args.transport,
            url=args.url,
            command=args.command,
            tool=args.tool,
            headers=_parse_kv_headers(args.header),
            engine_id=args.engine_id,
            canary=args.canary,
            timeout=args.timeout,
        )
    else:
        res = probe_and_adapt_http(
            url=args.url,
            curl_text=args.curl,
            method=args.method,
            headers=_parse_kv_headers(args.header),
            engine_id=args.engine_id,
            canary=args.canary,
            timeout=args.timeout,
        )
    if args.save and res.get("ok") and isinstance(res.get("spec"), dict):
        saved = save_user_engine(res["spec"], overwrite=args.overwrite)
        res["saved_path"] = str(saved)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
