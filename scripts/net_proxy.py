#!/usr/bin/env python3
"""net_proxy.py — 出口调度：代理解析与按域规则（支持 ARGO_PROXY / ARGO_GDELT_PROXY）。"""
from __future__ import annotations
import logging, os, re
from typing import TYPE_CHECKING, Any
if TYPE_CHECKING:  # 仅注解引用（ParseResult/HTTPConnection）；运行时按需惰性导入
    from http.client import HTTPConnection
    from urllib.parse import ParseResult
logger = logging.getLogger("unified_search.net_proxy")
_cfg_cache: dict[str, Any] | None = None
_cfg_stamp: float | None = None
def _argo_env(name: str) -> str:
    try:
        from engine_env import get_env
        return str(get_env(name, "") or "").strip()
    except Exception:
        return os.environ.get(name, "").strip()
_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
def _interp_env(value: str) -> str | None:
    v = value.strip()
    if v.startswith("${") and v.endswith("}"): v = _argo_env(v[2:-1])
    elif "${" in v:
        missing = False
        def _sub(m: "re.Match[str]") -> str:
            nonlocal missing
            val = _argo_env(m.group(1)).strip()
            if not val or val.lower() == "direct": missing = True
            return val
        v = _ENV_REF_RE.sub(_sub, v)
        if missing: return None
    return None if v.lower() == "direct" else (v or None)
def _network_cfg() -> dict[str, Any]:
    global _cfg_cache, _cfg_stamp
    try:
        from config import config_stamp, load_config
        stamp = config_stamp()
        if _cfg_cache is not None and _cfg_stamp == stamp: return _cfg_cache
        cfg = load_config() or {}; net = (cfg.get("network") or {}) if isinstance(cfg, dict) else {}; proxy = (net.get("proxy") or {}) if isinstance(net, dict) else {}
        _cfg_cache = {"url": str(proxy.get("url") or "").strip(), "rules": proxy.get("rules") or {}}
        _cfg_stamp = stamp; return _cfg_cache
    except Exception:
        return {"url": "", "rules": {}}
def resolve_proxy(url: str, override: str | None = None, include_standard_env: bool = True) -> str | None:
    """返回该 URL 应使用的代理 URL；None=直连。优先级见模块 docstring。"""
    import urllib.parse, urllib.request
    if override is not None: return None if str(override).strip().lower() == "direct" else override
    host = (urllib.parse.urlparse(url if "//" in url else "https://" + url) .hostname or "").lower()
    cfg = _network_cfg()
    for domain, val in (cfg.get("rules") or {}).items():
        d = str(domain).lower().strip()
        if d and (host == d or host.endswith("." + d)): return _interp_env(str(val))
    argo = _argo_env("ARGO_PROXY")
    if argo: return None if argo.lower() == "direct" else argo
    cu = str(cfg.get("url") or "").strip()
    if cu: return _interp_env(cu)
    if not include_standard_env: return None
    try:
        scheme = urllib.parse.urlparse(url if "//" in url else "https://" + url).scheme or "https"
        proxies = urllib.request.getproxies(); px = proxies.get(scheme) or proxies.get("all")
        if px and not urllib.request.proxy_bypass(host): return px
    except Exception:
        pass
    return None
def _matched_rule_value(url: str) -> str | None:
    try:
        import urllib.parse
        host = (urllib.parse.urlparse(url if "//" in url else "https://" + url) .hostname or "").lower()
        for domain, val in (_network_cfg().get("rules") or {}).items():
            d = str(domain).lower().strip()
            if d and (host == d or host.endswith("." + d)): return str(val)
    except Exception:
        return None
    return None
def explicit_direct(url: str) -> bool:
    """argo 级配置是否**显式**要求该 URL 直连（而不是「恰好没配代理」）。"""
    val = _matched_rule_value(url)
    if val is not None: return _interp_env(val) is None
    argo = _argo_env("ARGO_PROXY")
    if argo: return argo.lower() == "direct"
    cu = str(_network_cfg().get("url") or "").strip()
    if cu: return _interp_env(cu) is None
    return False
def open_url(req: Any, timeout: float = 10.0):
    """代理感知的 `urllib.request.urlopen` 替身——urllib 类出口的唯一入口。"""
    import urllib.parse, urllib.request
    if isinstance(req, str): req = urllib.request.Request(req)
    try:
        from engine_budget import clamp_timeout
        timeout = clamp_timeout(timeout, "")
    except ImportError:  # pragma: no cover - 模块缺失时退回原行为
        pass
    url = getattr(req, "full_url", "") or ""
    try:
        px = resolve_proxy(url, include_standard_env=False)
    except Exception as e:
        logger.debug("代理解析失败（%s），本次按直连处理：%r", url, e); px = None
    if not px:
        if explicit_direct(url): return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)
        return urllib.request.urlopen(req, timeout=timeout)
    scheme = urllib.parse.urlparse(url).scheme or "https"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({scheme: px}))
    return opener.open(req, timeout=timeout)
def http_get(url: str, headers: dict[str, str] | None = None, timeout: float = 10.0, max_retries: int = 0) -> tuple[bytes, int]:
    """GET 原始字节 + 状态码；出口经 open_url（代理感知）。"""
    import time, urllib.error, urllib.request
    try:
        from engine_budget import BudgetExhausted, sleep as _budget_sleep
    except ImportError:  # pragma: no cover
        BudgetExhausted = ()  # type: ignore[assignment]
        _budget_sleep = time.sleep
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers or {})
            with open_url(req, timeout=timeout) as resp: return resp.read(), int(getattr(resp, "status", 200) or 200)
        except BudgetExhausted:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < max_retries:
                try:
                    wait = int(e.headers.get("Retry-After", "5"))
                except (TypeError, ValueError):
                    wait = 5
                _budget_sleep(min(wait, 30)); continue
            raise
        except (urllib.error.URLError, OSError):
            if attempt < max_retries: _budget_sleep(2 ** attempt + 0.5); continue
            raise
    return b"", 0
def _verified_tls_context():
    import ssl
    ctx = ssl.create_default_context(); ctx.check_hostname = True; ctx.verify_mode = ssl.CERT_REQUIRED; return ctx
def open_connection(parsed: ParseResult, timeout: float, proxy_url: str | None) -> tuple[HTTPConnection, bool]:
    """按是否走代理构造 http.client 连接。返回 (conn, via_proxy)。"""
    import http.client, urllib.parse
    try:
        from engine_budget import clamp_timeout
        timeout = clamp_timeout(timeout)
    except ImportError:
        pass
    target_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not proxy_url:
        try:
            from safe_conn import SafeHTTPConnection, SafeHTTPSConnection
            if parsed.scheme == "https": return SafeHTTPSConnection(parsed.hostname, target_port, timeout=timeout, context=_verified_tls_context()), False
            return SafeHTTPConnection(parsed.hostname, target_port, timeout=timeout), False
        except ImportError:  # pragma: no cover
            pass
        cls = (http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection); return cls(parsed.hostname, target_port, timeout=timeout), False
    p = urllib.parse.urlparse(proxy_url)
    if p.scheme.startswith("socks"): raise ValueError(f"暂不支持 socks 代理（{proxy_url}）：open_connection 仅支持 " "http/https 代理；请改用 http 代理或 ARGO_PROXY=direct")
    proxy_port = p.port or (443 if p.scheme == "https" else 80)
    if parsed.scheme == "https": conn = http.client.HTTPSConnection(p.hostname, proxy_port, timeout=timeout); conn.set_tunnel(parsed.hostname, target_port); return conn, True
    return http.client.HTTPConnection(p.hostname, proxy_port, timeout=timeout), True
def request_selector(parsed: ParseResult, path: str, via_proxy: bool) -> str:
    """http 经代理时请求行必须是绝对 URL（RFC 7230 5.3.2）；https 隧道用相对。"""
    if via_proxy and parsed.scheme == "http":
        port = "" if parsed.port in (None, 80) else f":{parsed.port}"
        return f"http://{parsed.hostname}{port}{path}"
    return path
