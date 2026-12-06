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
        return sock.fileno() != -1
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
                        break
                    _total_idle -= 1; stale = (not _sock_alive(conn) or (time.monotonic() - t) > _IDLE_TTL_S)
                    if stale: _close(conn); _live[key] = _live.get(key, 1) - 1; continue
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
def give_back(key: tuple, conn: Any) -> None:
    """还回一条健康连接（响应体已读干）。超限或开关关闭时直接关闭。"""
    global _total_idle
    if not _pool_enabled() or not _sock_alive(conn): discard(key, conn); return
    with _lock:
        q = _pools.setdefault(key, queue.LifoQueue())
        if q.qsize() >= _MAX_IDLE_PER_KEY or _total_idle >= _MAX_IDLE_TOTAL: over = True
        else:
            over = False; q.put((conn, time.monotonic())); _total_idle += 1
    if over:
        _close(conn)
        with _lock:
            if key in _live:
                _live[key] -= 1
                if _live[key] <= 0: _live.pop(key, None)
def discard(key: tuple, conn: Any) -> None:
    """丢弃一条连接（陈旧 / 响应体未读干 / 异常路径）。不计 idle。"""
    _close(conn)
    with _lock:
        if key in _live:
            _live[key] -= 1
            if _live[key] <= 0: _live.pop(key, None)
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
