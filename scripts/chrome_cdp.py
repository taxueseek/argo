#!/usr/bin/env python3
"""chrome_cdp.py — 零依赖 Chrome DevTools Protocol 驱动"""
from __future__ import annotations
import json
import socket
import ssl
import subprocess
import tempfile
import time
import os
import signal
import hashlib
import struct
import re
from typing import Any
from urllib.parse import urlparse

def _http_read_response(sock: socket.socket, timeout: float = 10.0) -> dict:
    """从 socket 读取一个完整的 HTTP/1.1 响应（含 chunked body）。"""
    sock.settimeout(timeout); data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    if not data:
        return {"status": 0, "headers": {}, "body": b""}
    header_end = data.index(b"\r\n\r\n")
    header_bytes = data[:header_end].decode("utf-8", errors="replace")
    body = data[header_end + 4:]
    lines = header_header = header_bytes.split("\r\n"); status_line = lines[0]; status = int(status_line.split()[1]); headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    if headers.get("transfer-encoding") == "chunked":
        decoded = b""
        while body:
            crlf = body.index(b"\r\n")
            size_hex = body[:crlf].decode("ascii").split(";")[0].strip()
            chunk_size = int(size_hex, 16)
            if chunk_size == 0:
                break
            decoded += body[crlf + 2:crlf + 2 + chunk_size]
            body = body[crlf + 2 + chunk_size + 2:]  # skip chunk + \r\n
        body = decoded
    elif "content-length" in headers:
        content_length = int(headers["content-length"])
        while len(body) < content_length:
            chunk = sock.recv(min(65536, content_length - len(body)))
            if not chunk:
                break
            body += chunk
        body = body[:content_length]
    return {"status": status, "headers": headers, "body": body}

def _http_request(host: str, port: int, path: str,
                  method: str = "GET", body: str = "",
                  headers: dict | None = None, timeout: float = 10.0) -> dict:
    """发送 HTTP/1.1 请求并读取完整响应。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM); sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        hdrs = {"Host": host, "Connection": "close"}
        if headers:
            hdrs.update(headers)
        if body:
            hdrs["Content-Length"] = str(len(body.encode()))
        request_line = f"{method} {path} HTTP/1.1\r\n"
        header_block = "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
        raw = request_line + header_block + "\r\n"
        if body:
            raw += body
        sock.sendall(raw.encode()); return _http_read_response(sock, timeout)
    finally:
        sock.close()

def _ws_handshake(sock: socket.socket, path: str, host: str) -> None:
    """完成 WebSocket 握手。"""
    key = os.urandom(16)
    import base64
    ws_key = base64.b64encode(key).decode()
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {ws_key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"\r\n"
    )
    sock.sendall(request.encode()); data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk

def _ws_send(sock: socket.socket, payload: str) -> None:
    """发送一个 WebSocket 文本帧（masked）。"""
    data = payload.encode("utf-8"); frame = bytearray()
    frame.append(0x81)  # FIN + text opcode
    mask_key = os.urandom(4); length = len(data)
    if length < 126:
        frame.append(0x80 | length)  # mask bit set
    elif length < 65536:
        frame.append(0x80 | 126); frame.extend(struct.pack(">H", length))
    else:
        frame.append(0x80 | 127); frame.extend(struct.pack(">Q", length))
    frame.extend(mask_key); masked = bytearray(b ^ mask_key[i % 4] for i, b in enumerate(data)); frame.extend(masked); sock.sendall(frame)

def _ws_recv(sock: socket.socket, timeout: float = 5.0) -> str | None:
    """接收一个 WebSocket 帧，返回文本 payload。"""
    sock.settimeout(timeout)
    try:
        header = sock.recv(2)
        if len(header) < 2:
            return None
        opcode = header[0] & 0x0F; masked = (header[1] & 0x80) != 0; length = header[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", sock.recv(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", sock.recv(8))[0]
        if masked:
            mask_key = sock.recv(4)
        payload = b""
        while len(payload) < length:
            chunk = sock.recv(min(65536, length - len(payload)))
            if not chunk:
                break
            payload += chunk
        if masked:
            payload = bytearray(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        if opcode == 0x1:  # text
            return payload.decode("utf-8", errors="replace")
        return None
    except socket.timeout:
        return None

class _CDPSession:
    """单个 target 的 CDP WebSocket 连接。"""
    def __init__(self, host: str, port: int, ws_path: str, timeout: float = 15.0):
        self.host = host; self.port = port; self.timeout = timeout; self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM); self._sock.settimeout(timeout)
        self._sock.connect((host, port)); _ws_handshake(self._sock, ws_path, host); self._msg_id = 0
        self._pending: dict[int, str] = {}  # id -> 已收数据
        self._event_handlers: list = []
    def on_event(self, cb) -> None:
        """订阅 CDP 事件帧：cb(method, params)。异常只吞不抛（观察者不能反过来打断命令路）。"""
        self._event_handlers.append(cb)
    def _dispatch(self, msg: dict) -> None:
        method = msg.get("method"); params = msg.get("params") or {}
        for cb in self._event_handlers:
            try:
                cb(method, params)
            except Exception:
                pass
    def pump(self, duration: float = 0.2) -> None:
        """只读事件 duration 秒并分发（无挂起命令时的观察窗口）。"""
        deadline = time.time() + duration
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            text = _ws_recv(self._sock, timeout=min(0.1, remaining))
            if text is None:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if "id" in msg:
                continue
            self._dispatch(msg)
    def send(self, method: str, params: dict | None = None) -> dict | None:
        """发送 CDP 命令并等待对应 id 的响应。"""
        self._msg_id += 1; msg_id = self._msg_id
        cmd = json.dumps({"id": msg_id, "method": method, "params": params or {}})
        _ws_send(self._sock, cmd); deadline = time.time() + self.timeout
        while time.time() < deadline:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            text = _ws_recv(self._sock, timeout=min(1.0, remaining))
            if text is None:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if "id" not in msg:
                self._dispatch(msg); continue
            if msg.get("id") == msg_id:
                if "error" in msg:
                    return {"error": msg["error"]}
                return msg.get("result", {})
        return {"error": "timeout", "method": method}
    def close(self) -> None:
        try:
            self._sock.close()
        except Exception:
            pass

class _ChromeProcess:
    """启动/管理 Chrome 进程（默认 headless；可带持久 profile / 可见窗口）。"""
    def __init__(self, port: int = 0, chrome_path: str | None = None,
                 headless: bool = True, user_data_dir: str | None = None,
                 start_url: str = "about:blank"):
        self.port = port or self._find_free_port(); self.chrome_path = chrome_path or self._find_chrome(); self.headless = headless
        self._proc: subprocess.Popen | None = None
        self._persistent = user_data_dir is not None
        self._user_data_dir = user_data_dir or os.path.join(
            tempfile.gettempdir(), f"argo_chrome_{self.port}")
        self._start_url = start_url
    @staticmethod
    def _find_free_port() -> int:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.bind(("", 0)); port = s.getsockname()[1]; s.close(); return port
    @staticmethod
    def _find_chrome() -> str:
        candidates = [
            os.environ.get("CHROME_PATH", ""),
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/snap/bin/google-chrome",
            "/snap/bin/chromium",
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
        import shutil
        for name in ("google-chrome", "google-chrome-stable",
                     "chromium", "chromium-browser"):
            hit = shutil.which(name)
            if hit:
                return hit
        raise FileNotFoundError("Chrome not found. Install Chrome/Edge or set CHROME_PATH / chrome_path.")
    def start(self) -> None:
        """启动 Chrome with remote debugging（headless 由 self.headless 决定）。"""
        import shutil
        if not self._persistent and os.path.isdir(self._user_data_dir):
            shutil.rmtree(self._user_data_dir, ignore_errors=True)
        cmd = [self.chrome_path]
        if self.headless:
            cmd.append("--headless=new")
        cmd += [
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--disable-extensions",
            "--disable-background-networking",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self._user_data_dir}",
            "--window-size=1280,800",
            self._start_url,
        ]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(30):
                time.sleep(0.3)
                try:
                    resp = _http_request("localhost", self.port, "/json/version", timeout=2)
                    if resp["status"] == 200 and resp["body"]:
                        return
                except Exception:
                    pass
            raise RuntimeError(f"Chrome CDP failed to start on port {self.port}")
        except BaseException:
            try:
                self._proc.kill()
            except Exception:
                pass
            self._proc = None; raise
    def stop(self) -> None:
        if self._proc:
            try:
                self._proc.terminate(); self._proc.wait(timeout=5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
    def __enter__(self):
        self.start(); return self
    def __exit__(self, *args):
        self.stop()

class NetworkIdleTracker:
    """消费 CDP Network/Page 事件，维护 in-flight 计数，回答「网络静默了吗」。"""
    def __init__(self):
        self.inflight = 0; self.load_fired = False
    def feed(self, method: str | None, params: dict) -> None:
        if method == "Network.requestWillBeSent":
            if not params.get("redirectResponse"):
                self.inflight += 1
        elif method in ("Network.loadingFinished", "Network.loadingFailed"):
            self.inflight = max(0, self.inflight - 1)
        elif method == "Page.loadEventFired":
            self.load_fired = True
    def idle(self, ready_state: str | None) -> bool:
        if self.inflight > 0:
            return False
        if self.load_fired:
            return True
        return ready_state == "complete"

class NetworkCapture:
    """轻量 CDP 网络流捕获器：按 URL 模式记录目标 XHR/GraphQL 响应 requestId。"""
    def __init__(self, url_patterns: list[str] | tuple[str, ...]):
        self._patterns = [p for p in url_patterns if p]
        self._matched: dict[str, dict[str, Any]] = {}
        self.finished_ids: list[str] = []
    def feed(self, method: str | None, params: dict) -> None:
        if method == "Network.responseReceived":
            req_id = params.get("requestId"); resp = params.get("response") or {}; url = str(resp.get("url") or "")
            if req_id and url and any(p in url for p in self._patterns):
                self._matched[str(req_id)] = {
                    "request_id": str(req_id),
                    "url": url,
                    "status": int(resp.get("status") or 0),
                    "mime_type": str(resp.get("mimeType") or ""),
                }
        elif method == "Network.loadingFinished":
            req_id = str(params.get("requestId") or "")
            if req_id in self._matched and req_id not in self.finished_ids:
                self.finished_ids.append(req_id)
    def pending_entries(self, max_items: int = 20) -> list[dict[str, Any]]:
        ids = self.finished_ids[:max_items] if self.finished_ids else list(self._matched.keys())[:max_items]
        return [self._matched[rid] for rid in ids if rid in self._matched]

class ChromeCDP:
    """高级 CDP 封装：页面交互 + 内容提取。"""
    def __init__(self, port: int = 0, chrome_path: str | None = None,
                 auto_start: bool = True, user_data_dir: str | None = None,
                 headless: bool = True):
        self._chrome = _ChromeProcess(port=port, chrome_path=chrome_path,
                                      headless=headless,
                                      user_data_dir=user_data_dir)
        self._session: _CDPSession | None = None
        self._target_id: str | None = None
        self._net: NetworkIdleTracker | None = None
        self._capture: NetworkCapture | None = None
        if auto_start:
            try:
                self.start()
            except BaseException:
                try:
                    self._chrome.stop()
                except Exception:
                    pass
                raise
    def start(self) -> None:
        """启动 Chrome 并建立 CDP 会话。"""
        self._chrome.start(); resp = _http_request("localhost", self._chrome.port, "/json", timeout=5); targets = json.loads(resp["body"]); page_targets = [t for t in targets if t.get("type") == "page"]
        if not page_targets:
            raise RuntimeError("No page target found")
        self._target_id = page_targets[0]["id"]; ws_url = page_targets[0]["webSocketDebuggerUrl"]
        scheme_end = ws_url.index("://") + 3
        host_end = ws_url.index("/", scheme_end)
        ws_path = ws_url[host_end:]
        self._session = _CDPSession("localhost", self._chrome.port, ws_path); self._session.send("Page.enable"); self._session.send("Runtime.enable")
        try:
            self._session.send("Network.enable")
        except Exception:
            pass  # 老内核不认 Network domain：等待策略自动退化，不致命
        self._net = NetworkIdleTracker(); self._session.on_event(self._on_event)
    def _on_event(self, method, params) -> None:
        if self._net is not None:
            self._net.feed(method, params)
        if self._capture is not None:
            self._capture.feed(method, params)
    def start_network_capture(self, url_patterns: list[str] | tuple[str, ...]) -> NetworkCapture:
        """开启指定 URL 子串的网络流捕获（适用于 GraphQL/XHR 数据直取）。"""
        self._capture = NetworkCapture(url_patterns); return self._capture
    def stop_network_capture(self) -> None:
        self._capture = None
    def collect_captured_json(self, max_items: int = 20) -> list[dict[str, Any]]:
        """拉取已捕获请求的响应体并解析 JSON（单条解析失败跳过，不中断整批）。"""
        if self._capture is None or self._session is None:
            return []
        import base64
        out: list[dict[str, Any]] = []
        for meta in self._capture.pending_entries(max_items=max_items):
            try:
                res = self._session.send("Network.getResponseBody", {"requestId": meta["request_id"]})
            except OSError:
                continue
            if not isinstance(res, dict) or "body" not in res:
                continue
            raw = res.get("body") or ""
            if res.get("base64Encoded"):
                try:
                    raw = base64.b64decode(raw).decode("utf-8", errors="replace")
                except (ValueError, UnicodeDecodeError):
                    continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            out.append({
                "url": meta["url"],
                "status": meta["status"],
                "data": data,
            })
        return out
    def stop(self) -> None:
        if self._session:
            self._session.close(); self._session = None
        self._chrome.stop()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.stop()
    def navigate(self, url: str, wait_until: str = "networkidle",
                 timeout: float = 10.0) -> None:
        """导航到 URL，可选等待加载状态。"""
        self._net = NetworkIdleTracker()  # 新导航新口径：上一页的计数不带入
        self._session.send("Page.navigate", {"url": url})
        if wait_until == "networkidle":
            self._wait_network_idle(timeout=timeout)
        elif wait_until == "load":
            self.wait_for_event("Page.loadEventFired", timeout=timeout)
    def _wait_network_idle(self, timeout: float = 10.0, quiet: float = 0.5) -> bool:
        """真 networkidle：事件计数 + readyState 兜底，静默 quiet 秒算稳。"""
        if self._net is None or self._session is None:
            time.sleep(0.5); return False
        deadline = time.time() + timeout
        quiet_since: float | None = None
        last_probe = 0.0
        ready: str | None = None
        while time.time() < deadline:
            self._session.pump(0.1); now = time.time()
            if now - last_probe >= 0.5:
                last_probe = now
                try:
                    ready = self.evaluate("document.readyState")
                except Exception:
                    ready = None
            if self._net.idle(ready):
                if quiet_since is None:
                    quiet_since = now
                elif now - quiet_since >= quiet:
                    return True
            else:
                quiet_since = None
        return False
    def wait_for_event(self, event_method: str, timeout: float = 10.0) -> bool:
        """等待特定 CDP 事件。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            text = _ws_recv(self._session._sock, timeout=min(1.0, deadline - time.time()))
            if text:
                try:
                    msg = json.loads(text)
                    if msg.get("method") == event_method:
                        return True
                except json.JSONDecodeError:
                    pass
        return False
    def click(self, selector: str) -> bool:
        """点击匹配 CSS 选择器的元素。"""
        js = f"""
        (() => {{
            const el = document.querySelector('{selector}');
            if (!el) return false;
            el.click();
            return true;
        }})()
        """
        r = self.evaluate(js); return r is True
    def fill(self, selector: str, text: str) -> bool:
        """填写 input/textarea 的值并触发 input 事件。"""
        escaped = text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
        js = f"""
        (() => {{
            const el = document.querySelector('{selector}');
            if (!el) return false;
            el.value = '{escaped}';
            el.dispatchEvent(new Event('input', {{bubbles: true}}));
            el.dispatchEvent(new Event('change', {{bubbles: true}}));
            return true;
        }})()
        """
        r = self.evaluate(js); return r is True
    def press(self, key: str) -> None:
        """模拟按键（Enter、Tab、Escape 等）。"""
        key_map = {"Enter": "Enter", "Tab": "Tab", "Escape": "Escape",
                   "Backspace": "Backspace", "ArrowDown": "ArrowDown"}
        kp = key_map.get(key, key)
        self._session.send("Input.dispatchKeyEvent", {
            "type": "keyDown",
            "key": kp,
            "code": kp,
            "windowsVirtualKeyCode": 13 if key == "Enter" else 0,
        })
        self._session.send("Input.dispatchKeyEvent", {
            "type": "keyUp", "key": kp, "code": kp,
        })
    def scroll(self, times: int = 3) -> None:
        """向下滚动页面。"""
        for _ in range(times):
            self.evaluate("window.scrollBy(0, window.innerHeight)"); time.sleep(0.3)
    def wait(self, ms: int) -> None:
        """等待指定毫秒。"""
        time.sleep(ms / 1000.0)
    def wait_selector(self, selector: str, timeout: float = 10.0) -> bool:
        """等待选择器匹配的元素出现。"""
        deadline = time.time() + timeout; js = f"document.querySelector('{selector}') !== null"
        while time.time() < deadline:
            r = self.evaluate(js)
            if r is True:
                return True
            time.sleep(0.3)
        return False
    def evaluate(self, expression: str) -> Any:
        """在页面上下文执行 JS 表达式并返回结果。"""
        r = self._session.send("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
        })
        if r and "result" in r:
            val = r["result"].get("value"); return val
        return None
    def fetch_json(self, url: str, method: str = "GET",
                   headers: dict | None = None, body: str | None = None) -> dict | None:
        """页面内带凭证 fetch（A2「浏览器代发请求」）。"""
        try:
            expr = (
                "(async () => {"
                f"const r = await fetch({json.dumps(url)},"
                f"{{method:{json.dumps(method)},"
                f"credentials:'include',"
                f"headers:{json.dumps(headers or {'Accept': 'application/json'})},"
                + (f"body:{json.dumps(body)}," if body is not None else "")
                + "});"
                "const t = await r.text();"
                "return {status:r.status, body:t};"
                "})()"
            )
            r = self._session.send("Runtime.evaluate", {
                "expression": expr,
                "awaitPromise": True,
                "returnByValue": True,
            })
        except Exception:
            return None
        if not r or "error" in r or r.get("exceptionDetails"):
            return None
        val = (r.get("result") or {}).get("value")
        if isinstance(val, dict) and "status" in val and "body" in val:
            return val
        return None
    def get_html(self) -> str:
        """获取当前页面完整 HTML。"""
        r = self.evaluate("document.documentElement.outerHTML"); return r or ""
    def get_text(self) -> str:
        """获取页面可见文本。"""
        r = " " * 0
        r = self.evaluate("document.body ? document.body.innerText : ''")
        return r or ""
    def get_title(self) -> str:
        """获取页面标题。"""
        r = self.evaluate("document.title"); return r or ""
    def get_url(self) -> str:
        """获取当前 URL。"""
        r = self.evaluate("window.location.href"); return r or ""
    def screenshot(self, path: str | None = None, full_page: bool = False) -> str:
        """截图并保存为 PNG，返回文件路径。"""
        params: dict[str, Any] = {"format": "png"}
        if full_page:
            height = self.evaluate("document.documentElement.scrollHeight") or 800
            self._session.send("Emulation.setDeviceMetricsOverride", {
                "width": 1280, "height": int(height), "deviceScaleFactor": 1, "mobile": False
            })
            params["clip"] = {"x": 0, "y": 0, "width": 1280, "height": int(height), "scale": 1}
        r = self._session.send("Page.captureScreenshot", params)
        if r and "data" in r:
            import base64
            data = base64.b64decode(r["data"])
            path = path or os.path.join(
                tempfile.gettempdir(), f"argo_screenshot_{int(time.time())}.png")
            with open(path, "wb") as f:
                f.write(data)
            if full_page:
                self._session.send("Emulation.clearDeviceMetricsOverride")
            return path
        return ""
    def execute_actions(self, actions: list[dict]) -> dict:
        """执行 Hound 风格的 actions 数组。"""
        results = []
        for action in actions:
            try:
                if "click" in action:
                    ok = self.click(action["click"])
                    results.append({"click": action["click"], "ok": ok})
                elif "fill" in action:
                    params = action["fill"]; ok = self.fill(params["selector"], params["text"])
                    results.append({"fill": params["selector"], "ok": ok})
                elif "press" in action:
                    self.press(action["press"])
                    results.append({"press": action["press"], "ok": True})
                elif "scroll" in action:
                    self.scroll(action["scroll"])
                    results.append({"scroll": action["scroll"], "ok": True})
                elif "wait" in action:
                    self.wait(action["wait"])
                    results.append({"wait": action["wait"], "ok": True})
                elif "wait_selector" in action:
                    ok = self.wait_selector(action["wait_selector"])
                    results.append({"wait_selector": action["wait_selector"], "ok": ok})
                elif "evaluate" in action:
                    val = self.evaluate(action["evaluate"])
                    results.append({"evaluate": action["evaluate"], "result": val})
                else:
                    results.append({"action": action, "ok": False, "error": "unknown action"})
            except Exception as e:
                results.append({"action": action, "ok": False, "error": str(e)[:100]})
                return {"success": False, "results": results, "error": str(e)[:100]}
        all_ok = all(r.get("ok", True) for r in results)
        return {"success": all_ok, "results": results}
if __name__ == "__main__":
    import sys
    url = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"
    with ChromeCDP() as cdp:
        print(f"Navigating to {url}..."); cdp.navigate(url)
        print(f"Title: {cdp.get_title()}")
        print(f"URL: {cdp.get_url()}")
        text = cdp.get_text()
        print(f"Text length: {len(text)}")
        print(f"First 200 chars: {text[:200]}")
