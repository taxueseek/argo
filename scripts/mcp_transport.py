#!/usr/bin/env python3
"""mcp_transport.py — MCP JSON-RPC 分发 + stdio 帧协议（P2-4 拆分自 mcp_server.py）。"""
from __future__ import annotations
import json, sys, threading
from typing import Any
from mcp_handlers import _TL_REDACTED, _warm_core_async, execute_tool
from mcp_tools import listed_tools, sanitize_tool
try:
    from secret_guard import redact_data
except ImportError:  # pragma: no cover - 脱敏模块不可用时不得静默放行
    def redact_data(data): raise RuntimeError("secret_guard 不可用：拒绝输出未经脱敏的工具结果")
def _redact_response(response: dict[str, Any]) -> dict[str, Any]:
    if getattr(_TL_REDACTED, "obj", None) is response:
        _TL_REDACTED.obj = None
        return response
    return redact_data(response)
try:
    import hot_state  # 代码/配置指纹自重启（失效则退化为旧行为：进程常驻）
except Exception:  # pragma: no cover
    hot_state = None  # type: ignore[assignment]
ARGO_MCP_VERSION = "2.28.0"
_response_format = "content-length"  # 根据客户端请求自动切换
_stdout_lock = threading.Lock()
def handle_rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
    """处理 JSON-RPC 请求。"""
    if method == "initialize":
        _warm_core_async()
        return {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "argo", "version": ARGO_MCP_VERSION},
            "instructions": ("Argo：日常四件套见 tools/list（argo_search 统一检索，URL 在 " "results[].url；argo_fetch 抓取；argo_research 深度取证，" "内建 academic/finance 等 topic profile、不调外部 skill；" "argo_screenshot 截图）。argo_search 用 domain 切社交/招聘/本机。" "其余工具默认不注入 schema，ARGO_MCP_TOOLS=all 打开：" "local_search/local_read/recompute/evidence/clarify/crawl/" "pdf/social_search/article/job/extract/preflight/answer/" "watch/cite/code。"),
        }
    elif method == "tools/list":
        _warm_core_async()
        return {"tools": [sanitize_tool(t) for t in listed_tools()]}
    elif method == "tools/call":
        tool_name = params.get("name", ""); arguments = params.get("arguments")
        if not isinstance(arguments, dict): arguments = {}
        allowed = {t["name"] for t in listed_tools()}
        if tool_name not in allowed:
            return {"error": {"code": -32601, "message": f"Unknown or disabled tool: {tool_name}"}}
        return _redact_response(execute_tool(tool_name, arguments))
    elif method == "ping": return {}
    elif method.startswith("notifications/"): return None
    else:
        return {"error": {"code": -32601, "message": f"Method not found: {method}"}}
def run_stdio():
    """运行 MCP stdio 服务。MCP 帧协议：Content-Length: N\\r\\n\\r\\n{json}"""
    import sys, os
    from concurrent.futures import ThreadPoolExecutor, wait as _wait_futures
    global _response_format
    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="argo-mcp")
    inflight: set = set()
    inflight_lock = threading.Lock()
    def _release_inflight(f):
        with inflight_lock: inflight.discard(f)
    def _dispatch(req_id, meth, prms):
        try:
            response = handle_rpc(meth, prms)
            if response is None: return
            if isinstance(response, dict) and "error" in response and "content" not in response:
                err = response["error"]
                _send_error(req_id, int(err.get("code", -32000) or -32000), str(err.get("message", "internal error")))
                return
            if req_id is not None: _send_response({"jsonrpc": "2.0", "id": req_id, "result": response})
        except Exception as e:
            _send_error(req_id, -32000, f"Internal error: {e}")
    sys.stderr.write("[argo-mcp] ready, waiting for stdin\n"); sys.stderr.flush()
    while True:
        request_id = None
        try:
            if hot_state is not None and hot_state.should_reload():
                with inflight_lock: pending_futs = list(inflight)
                if pending_futs: _wait_futures(pending_futs)
                sys.stderr.write("[argo-mcp] fingerprint changed → self-exec reload\n"); sys.stderr.flush()
                if hot_state.self_exec(): continue
            header = sys.stdin.buffer.readline()
            if not header:
                sys.stderr.write("[argo-mcp] EOF on stdin, exiting\n"); sys.stderr.flush()
                break  # EOF
            header_str = header.decode("utf-8", errors="replace").strip()
            if not header_str: continue
            if not header_str.startswith("Content-Length:"):
                _response_format = "ndjson"
                try:
                    request = json.loads(header_str)
                except json.JSONDecodeError:
                    _send_error(None, -32700, "Parse error"); continue
            else:
                _response_format = "content-length"
                try:
                    length = int(header_str.split(":", 1)[1].strip())
                except ValueError:
                    _send_error(None, -32700, "Invalid Content-Length"); continue
                while True:
                    hdr_line = sys.stdin.buffer.readline()
                    if not hdr_line or hdr_line in (b"\r\n", b"\n"): break
                if length <= 0 or length > 10_000_000:
                    _send_error(None, -32600, "Invalid Request: Content-Length out of bounds")
                    continue
                body = sys.stdin.buffer.read(length).decode("utf-8", errors="replace")
                try:
                    request = json.loads(body)
                except json.JSONDecodeError:
                    _send_error(None, -32700, "Parse error"); continue
            if not isinstance(request, dict): _send_error(None, -32600, "Invalid Request"); continue
            method = request.get("method", ""); params = request.get("params", {}); request_id = request.get("id")
            if pool is not None and method == "tools/call":
                fut = pool.submit(_dispatch, request_id, method, params)
                with inflight_lock: inflight.add(fut)
                fut.add_done_callback(_release_inflight)
            else:
                _dispatch(request_id, method, params)
        except json.JSONDecodeError:
            _send_error(None, -32700, "Parse error")
        except KeyboardInterrupt:
            sys.stderr.write("[argo-mcp] interrupted, exiting\n"); sys.stderr.flush(); break
        except Exception as e:
            _send_error(request_id, -32000, f"Internal error: {e}")
    if pool is not None:
        pool.shutdown(wait=True, cancel_futures=False)
    sys.stdout.flush(); os._exit(0)
def _send_response(response: dict):
    data = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
    with _stdout_lock:
        if _response_format == "ndjson": sys.stdout.write(data + "\n")
        else:
            encoded = data.encode("utf-8")
            sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode() + encoded)
        sys.stdout.flush()
def _send_error(request_id, code: int, message: str):
    resp = {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    _send_response(resp)
