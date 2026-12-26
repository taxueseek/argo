#!/usr/bin/env python3
"""url_safety.py — URL 请求安全校验（SSRF 防护）"""
from __future__ import annotations
import ipaddress, re, socket, time, urllib.parse
from urllib.parse import urlparse
_PRIVATE_NETWORKS_V4 = [
    "0.0.0.0/8",        # 本网络
    "10.0.0.0/8",       # 私有
    "100.64.0.0/10",    # CGNAT
    "127.0.0.0/8",      # 环回
    "169.254.0.0/16",   # 链路本地
    "172.16.0.0/12",    # 私有
    "192.168.0.0/16",   # 私有
    "192.0.0.0/24",     # IETF 协议分配
    "192.0.2.0/24",     # TEST-NET-1
    "198.18.0.0/15",    # 基准测试
    "198.51.100.0/24",  # TEST-NET-2
    "203.0.113.0/24",   # TEST-NET-3
    "224.0.0.0/4",      # 组播
    "240.0.0.0/4",      # 保留
]
_PRIVATE_NETWORKS_V6 = [
    "::1/128",          # 环回
    "::/128",           # 未指定
    "fc00::/7",         # 唯一本地地址 ULA
    "fe80::/10",        # 链路本地
    "ff00::/8",         # 组播
    "2001:db8::/32",    # 文档
    "64:ff9b::/96",     # NAT64 前缀
]
_PRIVATE_NETWORKS = [ipaddress.ip_network(n) for n in _PRIVATE_NETWORKS_V4 + _PRIVATE_NETWORKS_V6]
_FAKE_IP_NETWORKS = [
    ipaddress.ip_network("198.18.0.0/15"),      # Clash/Surge fake-ip 默认 v4 段
    ipaddress.ip_network("fdfe:dcba:9876::/64"),  # Clash fake-ip 默认 v6 段
]
_PRIVATE_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".corp", ".intranet")
_LOCALHOST_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}
def allow_private() -> bool:
    """是否显式放行私有地址（ARGO_ALLOW_PRIVATE_URLS=1）。"""
    from engine_env import env_flag
    return env_flag("ARGO_ALLOW_PRIVATE_URLS", default=False, expand=False, strict=True)
def is_private_ip(ip_str: str) -> bool:
    """判断 IP 是否属于私有 / 特殊用途段。"""
    try:
        ip = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None: ip = ip.ipv4_mapped
    return any(ip in net for net in _PRIVATE_NETWORKS)
def is_fake_ip_address(ip_str: str) -> bool:
    """判断 IP 是否属于 fake-ip 代理占位段。"""
    try:
        ip = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None: ip = ip.ipv4_mapped
    return any(ip in net for net in _FAKE_IP_NETWORKS)
def host_is_private_name(host: str) -> bool:
    """主机名级判断：localhost / 裸主机名 / 内网域名后缀（IPv6 字面量按 IP 网段判定）。"""
    h = (host or "").strip().strip("[]").rstrip(".").lower()
    if not h: return True
    if h in _LOCALHOST_NAMES: return True
    if ":" in h:
        # IPv6 字面量不含点号，不能按裸主机名一刀切判私网，交由 ipaddress 精确归属。
        try:
            ipaddress.ip_address(h)
            return is_private_ip(h)
        except ValueError:
            return True
    if "." not in h:
        return True  # 裸主机名（如 intranet、router）默认视为内网
    return h.endswith(_PRIVATE_HOST_SUFFIXES)
_NUMERIC_HOST_RE = re.compile(r"^[0-9a-fA-FxX.]+$")
def _normalize_numeric_host(host: str) -> str | None:
    if not host or not _NUMERIC_HOST_RE.match(host) or ":" in host:
        return None  # IPv6 字面量交给 ipaddress / getaddrinfo 处理
    def _to_int(seg: str) -> int | None:
        try:
            if seg.lower().startswith("0x"): return int(seg, 16)
            if len(seg) > 1 and seg.startswith("0"): return int(seg, 8)
            return int(seg, 10)
        except ValueError:
            return None
    if "." in host:
        segs = host.split(".")
        if len(segs) not in (2, 3, 4): return None
        nums: list[int] = []
        for s in segs:
            v = _to_int(s)
            if v is None: return None
            nums.append(v)
        if len(nums) == 4:
            if any(v > 255 for v in nums): return None
            return ".".join(str(p) for p in nums)
        if len(nums) == 2:
            if nums[0] > 255 or nums[1] > 0xFFFFFF: return None
            v = (nums[0] << 24) | nums[1]
        else:
            if nums[0] > 255 or nums[1] > 255 or nums[2] > 0xFFFF: return None
            v = (nums[0] << 24) | (nums[1] << 16) | nums[2]
        return ".".join(str((v >> s) & 0xFF) for s in (24, 16, 8, 0))
    v = _to_int(host)
    if v is None or v > 0xFFFFFFFF: return None
    return ".".join(str((v >> s) & 0xFF) for s in (24, 16, 8, 0))
def host_is_private(host: str) -> bool:
    """综合判断主机是否私有：先主机名，再数字字面量，最后 DNS 解析。"""
    if host_is_private_name(host): return True
    norm = _normalize_numeric_host(host)
    if norm is not None: return is_private_ip(norm)
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return True
    seen = set()
    for info in infos:
        ip = info[4][0]
        if ip in seen: continue
        seen.add(ip)
        if is_fake_ip_address(ip): continue
        if is_private_ip(ip): return True
    return False
def check_url(url: str) -> tuple[bool, str]:
    """校验 URL 是否可安全请求。返回 (ok, reason)。"""
    if not url or not isinstance(url, str): return False, "空 URL"
    try:
        parsed = urlparse(url)
    except ValueError as e:
        return False, f"URL 解析失败: {e}"
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"): return False, f"仅允许 http/https，收到 {scheme or '空'} scheme"
    host = parsed.hostname or ""
    if not host: return False, "URL 缺少主机名"
    if allow_private(): return True, ""
    if host_is_private_name(host): return False, f"主机名指向本机/内网: {host}"
    if host_is_private(host): return False, f"目标 IP 属于私有/保留段: {host}"
    return True, ""
def is_safe_fetch_url(url: str) -> bool:
    """便捷布尔封装：仅 http/https 且目标非私有地址。"""
    ok, _ = check_url(url); return ok
def max_redirects() -> int:
    """最大重定向跳数（默认 5，合法 1-20，越界回落默认）。"""
    try:
        from engine_env import get_env
        val = int(str(get_env(["ARGO_MAX_REDIRECTS"])).strip())
    except (TypeError, ValueError):
        return 5
    return val if 0 < val <= 20 else 5
def check_redirect_target(url: str, start: float) -> dict | None:
    """校验重定向目标是否可安全请求；被拦截返回统一错误 dict，放行返回 None。"""
    ok, reason = check_url(url)
    if ok: return None
    return {"status": 0, "headers": {}, "text": "", "url": url, "elapsed_ms": int((time.time() - start) * 1000), "error": f"重定向目标被 SSRF 防护拦截: {reason}"}
def resolve_redirect_chain(url: str, headers: dict, timeout: float, limit: int | None = None) -> str | None:
    """逐跳安全跟随重定向：每跳目标都过 SSRF 校验（curl 通道用）。"""
    if limit is None: limit = max_redirects()
    current = url
    for _ in range(limit):
        ok, _reason = check_url(current)
        if not ok: return None
        parsed = urlparse(current)
        if parsed.scheme not in ("http", "https"): return None
        try:
            from net_proxy import open_connection, request_selector, resolve_proxy
            proxy_url = resolve_proxy(current); conn, via_proxy = open_connection(parsed, timeout, proxy_url); path = parsed.path or "/"
            if parsed.query: path += "?" + parsed.query
            conn.request("HEAD", request_selector(parsed, path, via_proxy), headers=headers); resp = conn.getresponse(); status = resp.status; location = resp.getheader("Location"); conn.close()
        except Exception as exc:
            if type(exc).__name__ == "BudgetExhausted": raise
            return None
        if status not in (301, 302, 303, 307, 308) or not location: return current
        current = urllib.parse.urljoin(current, location)
    return None
def _is_ip_literal(host: str) -> bool:
    h = (host or "").strip().strip("[]")
    if not h: return False
    if ":" in h:            # IPv6（含 ::ffff:a.b.c.d）
        return True
    parts = h.split("."); return len(parts) == 4 and all(p.isdigit() for p in parts)
def resolve_public_addresses(host: str) -> list[str]:
    """解析主机名 → 公网地址名单（过滤私网/保留段；fake-ip 占位段放行）。"""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for info in infos:
        ip = info[4][0]
        if ip in seen: continue
        seen.add(ip)
        if is_fake_ip_address(ip):      # 代理接管域名（占位段），不可直达内网
            out.append(ip); continue
        if is_private_ip(ip): continue
        out.append(ip)
    return out
def pin_host(host: str) -> str | None:
    """返回要钉扎的公网 IP；IP 字面量或显式放行私网时返回 None。"""
    if allow_private() or _is_ip_literal(host): return None
    addrs = resolve_public_addresses(host)
    if not addrs: raise OSError(f"SSRF 防护：{host} 无可连的公网地址")
    return addrs[0]
