#!/usr/bin/env python3
"""conn_pool.py — http.client 连接池：keep-alive 复用的进程级实现。"""
from __future__ import annotations
import queue, threading, time
from typing import Any
from urllib.parse import urlparse
_MAX_IDLE_PER_KEY = 4
_MAX_IDLE_TOTAL = 32
_IDLE_TTL_S = 30.0
_lock = threading.Lock()
_pools: dict[tuple, "queue.LifoQueue"] = {}
_live: dict[tuple, int] = {}
_total_idle = 0
def _pool_enabled() -> bool:
    from engine_env import env_flag
    return env_flag("ARGO_HTTP_POOL", default=True)
def _default_port(scheme: str) -> int: return 443 if scheme == "https" else 80
def key_for(parsed: Any, proxy_url: str | None) -> tuple:
    """连接的复用键。parsed 为 urlparse 结果。"""
    scheme = (getattr(parsed, "scheme", "") or "https").lower(); host = (getattr(parsed, "hostname", "") or "").lower(); port = getattr(parsed, "port", None) or _default_port(scheme); return (scheme, host, port, proxy_url or "")
def _close(conn: Any) -> None:
    try:
        conn.close()
    except Exception:
        pass
def _sock_alive(conn: Any) -> bool:
    sock = getattr(conn, "sock", None)
    if sock is None: return False
    try:
        fd = sock.fileno()
        if fd == -1: return False
        # 仅对真实 socket.socket 做非阻塞 FIN 探活，避免单测假 socket（返回任意整数 fd）误撞宿主 fd。
        import select, socket as _socket
        if isinstance(sock, _socket.socket):
            r, _, _ = select.select([sock], [], [], 0.0)
            return not r
        return True
    except Exception:
        return False
def borrow(parsed: Any, timeout: float, proxy_url: str | None, factory: Any) -> tuple[Any, tuple, bool]:
    """借一条到目标主机的连接。返回 (conn, key, reused)。"""
    global _total_idle
    try:
        from engine_budget import clamp_timeout
        timeout = clamp_timeout(timeout)
    except ImportError:
        pass
    key = key_for(parsed, proxy_url); reused = None
    if _pool_enabled():
        with _lock:
            q = _pools.get(key)
            if q is not None:
                while True:
                    try:
                        conn, t = q.get_nowait()
                    except queue.Empty:
                        if _live.get(key, 0) <= 0:
                            _pools.pop(key, None); _live.pop(key, None)
                        break
                    _total_idle -= 1; stale = (not _sock_alive(conn) or (time.monotonic() - t) > _IDLE_TTL_S)
                    if stale:
                        _close(conn); _live[key] = _live.get(key, 1) - 1
                        if _live[key] <= 0:
                            _live.pop(key, None)
                            if q.empty(): _pools.pop(key, None)
                        continue
                    reused = conn; break
    if reused is not None:
        sock = getattr(reused, "sock", None)
        if sock is not None:
            try:
                sock.settimeout(timeout)
            except Exception:
                pass
        return reused, key, True
    conn = factory(parsed, timeout, proxy_url)
    with _lock: _live[key] = _live.get(key, 0) + 1
    return conn, key, False
def borrow_via_net_proxy(parsed: Any, timeout: float, proxy_url: str | None) -> tuple[Any, tuple, bool]:
    """便捷入口：工厂固定为 net_proxy.open_connection。"""
    def _factory(p: Any, t: float, px: str | None) -> Any:
        from net_proxy import open_connection
        conn, _via = open_connection(p, t, px); return conn
    return borrow(parsed, timeout, proxy_url, _factory)
def _evict_coldest_locked(now: float) -> list[tuple[tuple, Any]]:
    """调用方须持 _lock：优先清理全部过期连接；若仍满池，再淘汰最老的一条冷连接。"""
    global _total_idle
    evicted: list[tuple[tuple, Any]] = []
    # 1. 先清过期连接
    for k in list(_pools.keys()):
        q = _pools[k]
        kept: list[tuple[Any, float]] = []
        while True:
            try:
                c, ts = q.get_nowait()
            except queue.Empty:
                break
            if (now - ts) > _IDLE_TTL_S or not _sock_alive(c):
                _total_idle -= 1
                evicted.append((k, c))
            else:
                kept.append((c, ts))
        for item in reversed(kept):
            q.put(item)
        if q.empty() and _live.get(k, 0) <= 0:
            _pools.pop(k, None)
    # 2. 若总闲置数仍达上限，淘汰最老的一条冷连接，把槽位留给刚还回的热连接
    if _total_idle >= _MAX_IDLE_TOTAL:
        oldest_key: tuple | None = None
        oldest_ts = float("inf")
        for k, q in _pools.items():
            if not q.queue:
                continue
            # LifoQueue 底层 list 的 [0] 是最早入池的冷连接
            _, ts = q.queue[0]
            if ts < oldest_ts:
                oldest_ts = ts
                oldest_key = k
        if oldest_key is not None:
            q = _pools[oldest_key]
            c, _ = q.queue.pop(0)
            _total_idle -= 1
            evicted.append((oldest_key, c))
            if q.empty() and _live.get(oldest_key, 0) <= 0:
                _pools.pop(oldest_key, None)
    for k, _ in evicted:
        if k in _live:
            _live[k] -= 1
            if _live[k] <= 0:
                _live.pop(k, None)
                q = _pools.get(k)
                if q is not None and q.empty(): _pools.pop(k, None)
    return evicted

def give_back(key: tuple, conn: Any) -> None:
    """还回一条健康连接（响应体已读干）。满池时先淘汰过期/最老冷连接，保住热连接。"""
    global _total_idle
    if not _pool_enabled() or not _sock_alive(conn): discard(key, conn); return
    now = time.monotonic()
    evicted: list[tuple[tuple, Any]] = []
    with _lock:
        if _total_idle >= _MAX_IDLE_TOTAL:
            evicted = _evict_coldest_locked(now)
        q = _pools.get(key)
        if q is not None and q.qsize() >= _MAX_IDLE_PER_KEY:
            over = True
        elif _total_idle >= _MAX_IDLE_TOTAL:
            over = True
        else:
            over = False
            if q is None:
                q = _pools.setdefault(key, queue.LifoQueue())
            q.put((conn, now)); _total_idle += 1
    for _k, c in evicted:
        _close(c)
    if over:
        _close(conn)
        with _lock:
            if key in _live:
                _live[key] -= 1
                if _live[key] <= 0:
                    _live.pop(key, None)
                    q = _pools.get(key)
                    if q is not None and q.empty(): _pools.pop(key, None)
def discard(key: tuple, conn: Any) -> None:
    """丢弃一条连接（陈旧 / 响应体未读干 / 异常路径）。不计 idle。"""
    _close(conn)
    with _lock:
        if key in _live:
            _live[key] -= 1
            if _live[key] <= 0:
                _live.pop(key, None)
                q = _pools.get(key)
                if q is not None and q.empty(): _pools.pop(key, None)
def stats() -> dict:
    with _lock: return {"keys": len(_pools), "idle": _total_idle, "live": dict(_live), "enabled": _pool_enabled()}
def clear() -> None:
    """清空所有 idle 连接（测试隔离 / 进程退出前用）。"""
    global _total_idle
    with _lock:
        for q in _pools.values():
            while True:
                try:
                    conn, _t = q.get_nowait()
                except queue.Empty:
                    break
                _close(conn)
        _pools.clear(); _total_idle = 0; _live.clear()


class _PooledResponse:
    """urllib 响应轻量适配：响应体读干后归还连接池，支持 with / read / status / headers / geturl。"""

    def __init__(self, body: bytes, status: int, headers: Any, url: str) -> None:
        import io
        self._buf = io.BytesIO(body); self.status = status; self.code = status; self.headers = headers; self._url = url

    def read(self, amt: int | None = None) -> bytes:
        return self._buf.read() if amt is None else self._buf.read(amt)

    def readline(self, *a: Any) -> bytes:
        return self._buf.readline(*a)

    def geturl(self) -> str:
        return self._url

    def getheader(self, name: str, default: Any = None) -> Any:
        return self.headers.get(name, default) if self.headers is not None else default

    def close(self) -> None:
        self._buf.close()

    def __enter__(self) -> "_PooledResponse":
        return self

    def __exit__(self, *_a: Any) -> None:
        self.close()


_MAX_POOLED_BODY_BYTES = 16 * 1024 * 1024
_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_STALE_CONN_ERRORS = (BrokenPipeError, ConnectionResetError)


def pooled_open(req: Any, timeout: float = 10.0, *, engine: str = "") -> Any | None:
    """尝试经 keep-alive 连接池执行 urllib.request.Request；不适用时返回 None 由调用方回退 open_url。"""
    if not _pool_enabled():
        return None
    import http.client, io, urllib.error, urllib.request
    from net_proxy import explicit_direct, request_selector, resolve_proxy

    url = getattr(req, "full_url", "") or ""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    try:
        from url_safety import host_is_private_name, is_private_ip
        if host_is_private_name(parsed.hostname) or is_private_ip(parsed.hostname):
            return None  # localhost / .local / 内网 IP 自托管引擎交回 open_url，避免误触公网 SSRF 校验
    except ImportError:
        pass
    px = None if explicit_direct(url) else resolve_proxy(url, include_standard_env=True)
    if px:
        px_parsed = urlparse(px)
        if px_parsed.scheme.startswith("socks") or px_parsed.username or px_parsed.password:
            return None  # socks 或带凭证代理交回 urllib ProxyHandler 处理
    method = (req.get_method() if hasattr(req, "get_method") else "GET").upper()
    data = getattr(req, "data", None)
    if data is not None and not isinstance(data, (bytes, bytearray)):
        return None
    headers = dict(req.header_items()) if hasattr(req, "header_items") else {}
    lower_keys = {k.lower() for k in headers}
    if "connection" not in lower_keys:
        headers["Connection"] = "keep-alive"
    # 对齐 urllib 默认 opener 的两个隐式请求头：本路径绕过了 OpenerDirector，调用方没显式
    # 设置时此前会裸发（2026-12-25 实测池路径无 user-agent / accept-encoding，回退
    # open_url 则带 Python-urllib/x.y 与 identity）。GitHub API 等对缺 User-Agent 直接 403。
    if "user-agent" not in lower_keys:
        headers["User-Agent"] = f"Python-urllib/{urllib.request.__version__}"
    if "accept-encoding" not in lower_keys:
        headers["Accept-Encoding"] = "identity"
    if data is not None and "content-type" not in lower_keys:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    can_retry_stale = method in _IDEMPOTENT_METHODS
    try:
        from engine_budget import clamp_timeout
        timeout = clamp_timeout(timeout, engine=engine)
    except ImportError:
        pass
    for attempt in range(2):
        conn, key, reused = borrow_via_net_proxy(parsed, timeout, px)
        settled = False
        try:
            selector = request_selector(parsed, path, bool(px))
            conn.request(method, selector, body=data, headers=headers)
            resp = conn.getresponse()
            body = resp.read(_MAX_POOLED_BODY_BYTES + 1)
            if len(body) > _MAX_POOLED_BODY_BYTES:
                discard(key, conn); settled = True
                return None if can_retry_stale else _PooledResponse(body[:_MAX_POOLED_BODY_BYTES], int(resp.status), resp.headers, url)
            status = int(resp.status); hdrs = resp.headers
            ce = (hdrs.get("Content-Encoding") or "").strip().lower()
            if ce in ("gzip", "x-gzip", "deflate", "br") and body:
                from decompress_guard import decompress_limited
                # 解压与上限收口到 decompress_guard：超上限抛 DecompressLimitError，
                # 损坏/截断抛 DecompressError（不返回截断数据），由 http_open 归因并上报。
                decompressed = decompress_limited(body, ce, _MAX_POOLED_BODY_BYTES)
                if decompressed is not None:
                    body = decompressed
                    # 剥离 Content-Encoding 与旧 Content-Length，防止下游 engines_http 二次 gzip.decompress 崩溃。
                    if isinstance(hdrs, dict):
                        hdrs = {k: v for k, v in hdrs.items() if k.lower() not in ("content-encoding", "content-length")}
                    else:
                        new_hdrs = http.client.HTTPMessage()
                        for k, v in hdrs.items():
                            if k.lower() not in ("content-encoding", "content-length"):
                                new_hdrs.add_header(k, v)
                        hdrs = new_hdrs
            will_close = getattr(resp, "will_close", False) or (hdrs.get("Connection", "").lower() == "close")
            if will_close:
                discard(key, conn)
            else:
                give_back(key, conn)
            settled = True
            if status in (301, 302, 303, 307, 308):
                # 仅幂等方法允许回退 open_url 跟重定向，禁止对已发出的 POST 静默重放
                if can_retry_stale:
                    return None
                raise urllib.error.HTTPError(url, status, resp.reason or "", hdrs, io.BytesIO(body))
            if status >= 400:
                raise urllib.error.HTTPError(url, status, resp.reason or "", hdrs, io.BytesIO(body))
            return _PooledResponse(body, status, hdrs, url)
        except urllib.error.HTTPError:
            raise
        except (http.client.RemoteDisconnected, http.client.BadStatusLine, *_STALE_CONN_ERRORS):
            discard(key, conn); settled = True
            if reused and can_retry_stale and attempt == 0:
                continue  # 仅对幂等请求在复用连接被对端关闭时建新连接重试一次
            raise
        finally:
            if not settled:
                discard(key, conn)
    return None
