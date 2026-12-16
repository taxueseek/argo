#!/usr/bin/env python3
"""engines_mcp.py — MCP 通用连接器适配器（spec type: mcp）。"""
from __future__ import annotations
import json, os, queue, re, select, subprocess, threading, time, urllib.error, urllib.request
from typing import Any
from engine_env import allowed_placeholders_for, build_child_env
from engine_budget import (BudgetExhausted, clamp_timeout as _clamp_timeout, remaining as _budget_remaining)
from engines_base import (_apply_url_kind, _ensure_engine_source, _get_logger, _header_meaningful, _parse_http_payload, _resolve, http_open, safe_search)
_PROTOCOL_VERSION = "2025-06-18"
_TRANSPORTS = ("http", "stdio")
_JSON_RE = re.compile(r"^data:\s*(.+?)\s*$")
def _parse_jsonrpc_body(text: str) -> dict[str, Any] | None:
    try:
        obj = json.loads(text)
        if isinstance(obj, dict): return obj
    except (json.JSONDecodeError, ValueError):
        pass
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"): continue
        payload = line[5:].strip()
        if not payload: continue
        try:
            obj = json.loads(payload)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict): return obj
    return None
def _client_info() -> dict[str, str]:
    try:
        import argo_search
        version = str(argo_search.__version__)
    except Exception:
        version = "unknown"
    return {"name": "argo", "version": version}
class _HttpChannel:
    """Streamable HTTP JSON-RPC 通道（握手/回执/工具调用按 MCP 2025-06-18）。"""
    def __init__(self, url: str, headers: dict[str, str], timeout: float, eng: str = "") -> None:
        self._url = url; self._headers = headers; self._timeout = timeout; self._eng = eng
        self._session: str | None = None
        self._next_id = 1
    def _post(self, payload: dict[str, Any]) -> str:
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self._headers}
        if self._session: headers["Mcp-Session-Id"] = self._session
        req = urllib.request.Request(self._url, data=body, headers=headers, method="POST")
        with http_open(req, timeout=self._timeout, engine=self._eng) as resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid: self._session = sid
            return resp.read().decode("utf-8", "replace")
    def _request(self, method: str, params: dict[str, Any] | None = None, *, notify: bool = False) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if notify: payload.pop("id", None)
        else:
            payload["id"] = self._next_id; self._next_id += 1
        if params is not None: payload["params"] = params
        raw = self._post(payload); return None if notify else _parse_jsonrpc_body(raw)
    def handshake(self) -> None:
        self._request("initialize", {"protocolVersion": _PROTOCOL_VERSION, "capabilities": {}, "clientInfo": _client_info()})
        self._request("notifications/initialized", notify=True)
    def list_tools(self) -> list[dict[str, Any]]:
        obj = self._request("tools/list", {})
        if obj is None: raise RuntimeError("MCP tools/list returned empty response")
        if obj.get("error"):
            err = obj["error"]
            raise RuntimeError(f"MCP tools/list error: {err.get('code')} {err.get('message', '')[:200]}")
        tools = (obj.get("result") or {}).get("tools"); return [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []
    def call_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        obj = self._request("tools/call", {"name": tool, "arguments": arguments})
        if obj is None: return None
        if obj.get("error"):
            err = obj["error"]
            raise RuntimeError(f"MCP tools/call error: {err.get('code')} {err.get('message', '')[:200]}")
        return obj.get("result")
class _StdioChannel:
    """stdio 子进程 JSON-RPC 通道：换行分隔帧 + 跨平台队列截止期读。"""
    def __init__(self, command: list[str], env: dict[str, str], timeout: float) -> None:
        self._timeout = timeout; self._read_buffer = bytearray(); self._proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, shell=False, text=True, encoding="utf-8", bufsize=1)
        self._next_id = 1
        self._start_reader()
    def _start_reader(self) -> None:
        self._read_queue: queue.Queue[bytes | OSError] = queue.Queue(maxsize=16)
        self._read_eof = False
        self._read_stop = threading.Event()
        self._reader = threading.Thread(target=self._read_stdout, name="argo-mcp-stdio", daemon=True)
        self._reader.start()
    def _queue_read(self, chunk: bytes | OSError) -> None:
        while not self._read_stop.is_set():
            try:
                self._read_queue.put(chunk, timeout=0.05)
                return
            except queue.Full:
                continue
    def _read_stdout(self) -> None:
        assert self._proc.stdout is not None
        stream = getattr(self._proc.stdout, "buffer", self._proc.stdout)
        try:
            fd = stream.fileno()
            if os.name == "nt":
                import ctypes
                import msvcrt
                from ctypes import wintypes
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                peek = kernel32.PeekNamedPipe
                peek.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                 ctypes.POINTER(wintypes.DWORD))
                peek.restype = wintypes.BOOL
                handle = msvcrt.get_osfhandle(fd)
            while not self._read_stop.is_set():
                size = 65536
                if os.name == "nt":
                    available = wintypes.DWORD()
                    if not peek(handle, None, 0, None, ctypes.byref(available), None):
                        error = ctypes.get_last_error()
                        if error == 109:  # ERROR_BROKEN_PIPE：所有写端已关闭。
                            self._queue_read(b"")
                            return
                        raise ctypes.WinError(error)
                    if not available.value:
                        self._read_stop.wait(0.05)
                        continue
                    size = min(size, available.value)
                elif not select.select([stream], [], [], 0.05)[0]:
                    continue
                # 单 reader 只读取已就绪字节，持有写端的后代不阻塞 close。
                chunk = os.read(fd, size)
                self._queue_read(chunk)
                if not chunk: return
        except OSError as exc:
            self._queue_read(exc)
    def _exchange(self, payload: dict[str, Any], *, notify: bool) -> dict[str, Any] | None:
        assert self._proc.stdin is not None and self._proc.stdout is not None
        left_budget = _budget_remaining()
        if not notify and left_budget is not None and left_budget <= 0: raise TimeoutError(f"MCP stdio 响应超时（工具 {payload.get('method')}）")
        self._proc.stdin.write(json.dumps(payload) + "\n"); self._proc.stdin.flush()
        if notify: return None
        deadline = time.monotonic() + max(0.0, float(self._timeout)); left_budget = _budget_remaining()
        if left_budget is not None: deadline = min(deadline, time.monotonic() + max(0.0, float(left_budget)))
        while time.monotonic() < deadline:
            newline = self._read_buffer.find(b"\n")
            if newline >= 0:
                line = bytes(self._read_buffer[:newline])
                del self._read_buffer[:newline + 1]
                line = line.strip()
                if not line: continue
                try:
                    obj = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(obj, dict) and obj.get("id") == payload.get("id"): return obj
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self._read_eof: break
            try:
                chunk = self._read_queue.get(timeout=remaining)
            except queue.Empty:
                break
            if isinstance(chunk, OSError): raise chunk
            if not chunk:
                self._read_eof = True
                if self._read_buffer: self._read_buffer.extend(b"\n"); continue
                break
            self._read_buffer.extend(chunk)
        raise TimeoutError(f"MCP stdio 响应超时（工具 {payload.get('method')}）")
    def handshake(self) -> None:
        self._exchange({"jsonrpc": "2.0", "id": self._next_id, "method": "initialize", "params": {"protocolVersion": _PROTOCOL_VERSION, "capabilities": {}, "clientInfo": _client_info()}}, notify=False)
        self._next_id += 1
        self._exchange({"jsonrpc": "2.0", "method": "notifications/initialized"}, notify=True)
    def list_tools(self) -> list[dict[str, Any]]:
        self._next_id += 1
        obj = self._exchange({"jsonrpc": "2.0", "id": self._next_id, "method": "tools/list", "params": {}}, notify=False)
        if obj is None: raise RuntimeError("MCP tools/list returned empty response")
        if obj.get("error"):
            err = obj["error"]
            raise RuntimeError(f"MCP tools/list error: {err.get('code')} {err.get('message', '')[:200]}")
        tools = (obj.get("result") or {}).get("tools"); return [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []
    def call_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        self._next_id += 1
        obj = self._exchange({"jsonrpc": "2.0", "id": self._next_id, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}, notify=False)
        if obj is None: return None
        if obj.get("error"):
            err = obj["error"]
            raise RuntimeError(f"MCP tools/call error: {err.get('code')} {err.get('message', '')[:200]}")
        return obj.get("result")
    def close(self) -> None:
        self._read_stop.set()
        try:
            self._proc.kill()
        except OSError:
            pass
        try:
            self._proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
        self._reader.join(timeout=1.0)
        for stream in (getattr(self._proc, "stdin", None), getattr(self._proc, "stdout", None)):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
def _text_blocks(result: dict[str, Any]) -> str:
    parts = []
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            t = block.get("text")
            if isinstance(t, str) and t.strip(): parts.append(t)
    return "\n\n".join(parts)
def _regex_first(pattern: str, text: str) -> str:
    if not pattern: return ""
    m = re.search(pattern, text); return (m.group(1) if m and m.groups() else m.group(0)) if m else ""
def _text_items(text: str, om: dict[str, Any], eng: str, n: int, spec: dict) -> list[dict[str, Any]]:
    split_re = om.get("text_split") or ""
    try:
        chunks = re.split(split_re, text) if split_re else [text]
    except re.error as e:
        raise ValueError(f"output_map.text_split 非法正则: {e}") from e
    rows: list[dict[str, Any]] = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk: continue
        row = {"title": _regex_first(om.get("item_title_regex", ""), chunk), "url": _regex_first(om.get("item_url_regex", ""), chunk), "snippet": _regex_first(om.get("item_summary_regex", ""), chunk)}
        if not (row["title"] or row["url"] or row["snippet"]): continue
        if row["snippet"]: row["snippet"] = row["snippet"][:300]
        if row["title"]: row["title"] = row["title"][:200]
        rows.append(row)
        if len(rows) >= n: break
    return _apply_url_kind(_ensure_engine_source(rows, eng), spec)
def _result_to_items(result: dict[str, Any] | None, spec: dict, eng: str, n: int) -> list[dict[str, Any]]:
    om = spec.get("output_map") or {}; mode = str(om.get("mode", "json")).lower()
    if not isinstance(result, dict): return []
    if result.get("isError"):
        _get_logger().warning(f"引擎 {eng} MCP 工具 isError: {_text_blocks(result)[:200]}")
        return []
    if mode == "text": return _text_items(_text_blocks(result), om, eng, n, spec)
    data = result.get("structuredContent")
    if data is None:
        blob = _text_blocks(result).strip()
        if not blob: return []
        try:
            data = json.loads(blob)
        except (json.JSONDecodeError, ValueError):
            raise ValueError(f"引擎 {eng} 工具返回非 JSON 文本；纯文本工具须在 output_map 声明 mode: text")
    return _parse_http_payload(json.dumps(data, ensure_ascii=False), "json", eng, n, om, spec)
def _coerce_mcp_arg(resolved: Any, *, as_list: bool = False) -> Any:
    """MCP 参数模板解析值的类型还原；list 参数支持逗号分隔或 JSON 数组。"""
    if isinstance(resolved, list): resolved = " ".join(str(x) for x in resolved)
    s = str(resolved); low = s.strip().lower()
    if as_list:
        raw = s.strip()
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list): return [str(x).strip() for x in parsed if str(x).strip()]
            except (json.JSONDecodeError, ValueError):
                pass
        return [x.strip() for x in raw.split(",") if x.strip()]
    if low == "true": return True
    if low == "false": return False
    try: return int(s)
    except ValueError:
        try: return float(s)
        except ValueError: return s
def _build_mcp_engine(spec: dict[str, Any]) -> Any:
    eng = spec.get("_name", ""); transport = str(spec.get("transport", "")).lower()
    if transport not in _TRANSPORTS: raise ValueError(f"引擎 {eng} type: mcp 需要 transport: http|stdio，得 {transport!r}")
    tool = str(spec.get("tool", "")).strip()
    if not tool: raise ValueError(f"引擎 {eng} type: mcp 必须声明 tool（单一 allowlist）")
    timeout = float(spec.get("timeout", 20)); arguments_template = dict(spec.get("arguments") or {})
    optional_template = dict(spec.get("optional_arguments") or {}); list_arguments = {str(x) for x in (spec.get("list_arguments") or [])}
    allowed = allowed_placeholders_for(eng, spec)
    command: list[str] = []
    if transport == "stdio":
        raw_command = spec.get("command")
        if not isinstance(raw_command, list) or not raw_command or \
                not all(isinstance(c, str) and c.strip() for c in raw_command):
            raise ValueError(f"引擎 {eng} stdio 传输必须声明非空 command 字符串列表（禁 shell）")
        command = [str(c) for c in raw_command]
    elif not str(spec.get("url", "")).strip().startswith(("http://", "https://")): raise ValueError(f"引擎 {eng} http 传输需要合法 url")
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, depth: str = "fast", **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; env = build_child_env(eng, spec) if transport == "stdio" else {}; headers = {}
        extra: dict[str, Any] = dict(kwargs)
        _ep = extra.pop("engine_params", None)
        if isinstance(_ep, dict): extra.update({k: v for k, v in _ep.items() if v is not None and v != ""})
        if transport == "http": headers = {k: v for k, v in ((k, _resolve(str(v), query, n, allowed_env=allowed, **extra)) for k, v in (spec.get("headers") or {}).items()) if _header_meaningful(v)}
        args: dict[str, Any] = {}
        for k, v in arguments_template.items():
            resolved = _resolve(str(v), query, n, allowed_env=allowed, depth=depth, **extra)
            args[k] = _coerce_mcp_arg(resolved, as_list=k in list_arguments)
        for k, v in optional_template.items():
            raw = str(v); resolved = _resolve(raw, query, n, allowed_env=allowed, depth=depth, **extra)
            if resolved == raw and re.fullmatch(r"\{[A-Za-z_][A-Za-z0-9_]*\}", raw): continue
            if resolved is None or str(resolved).strip() == "": continue
            args[k] = _coerce_mcp_arg(resolved, as_list=k in list_arguments)
        channel: Any
        if transport == "stdio":
            try:
                to = _clamp_timeout(to)
            except BudgetExhausted as e:
                _get_logger().warning(f"引擎 {eng} MCP 调用失败: {type(e).__name__}: {e}")
                return []
            channel = _StdioChannel(command, env, to)
        else:
            channel = _HttpChannel(str(spec.get("url")), headers, to, eng=eng)
        try:
            channel.handshake(); result = channel.call_tool(tool, args)
        except (urllib.error.URLError, TimeoutError, RuntimeError, OSError) as e:
            _get_logger().warning(f"引擎 {eng} MCP 调用失败: {type(e).__name__}: {e}")
            return []
        finally:
            if isinstance(channel, _StdioChannel): channel.close()
        return _result_to_items(result, spec, eng, n)
    return _engine
