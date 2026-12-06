#!/usr/bin/env python3
"""safe_conn.py — 解析即锁定的 HTTP/HTTPS 连接类（DNS rebinding / TOCTOU 防护）"""
from __future__ import annotations
import http.client
from url_safety import pin_host
class SafeHTTPConnection(http.client.HTTPConnection):
    """解析即锁定的 HTTP 连接：TCP 只连校验过的公网 IP，Host 头仍用原域名。"""
    def connect(self):
        pinned = pin_host(self.host)
        if pinned is None: return super().connect()
        host = self.host; self.host = pinned
        try:
            super().connect()
        finally:
            self.host = host
class SafeHTTPSConnection(http.client.HTTPSConnection):
    """解析即锁定的 HTTPS 连接：TCP 钉公网 IP，SNI/证书校验仍用原域名。"""
    def connect(self):
        pinned = pin_host(self.host)
        if pinned is None: return super().connect()
        host = self.host; self.host = pinned
        try:
            http.client.HTTPConnection.connect(self)      # 仅 TCP
        finally:
            self.host = host
        server_hostname = self._tunnel_host or host; self.sock = self._context.wrap_socket(self.sock, server_hostname=server_hostname)
