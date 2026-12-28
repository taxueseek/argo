#!/usr/bin/env python3
"""robots_guard.py — robots.txt 尊重层（合规抓取检查）"""
from __future__ import annotations
import threading, time
from typing import TYPE_CHECKING
from urllib.parse import urlparse
if TYPE_CHECKING:  # 仅类型检查用；运行时导入会连带 urllib.request → ssl → email
    from urllib.robotparser import RobotFileParser
try:
    from url_safety import check_url
except ImportError:  # pragma: no cover
    def check_url(url: str) -> tuple[bool, str]: return True, ""
from engine_env import env_flag  # 布尔开关统一判断（见 env_flag 的说明）
_CACHE_TTL = 3600
_CACHE_MAX = 512  # 有界：与 _parser_cache 同纪律（长驻进程防无限增长）
_MAX_ROBOTS_BYTES = 500 * 1024  # RFC 9309 §2.5 上限 500 KiB
_EVICT_INTERVAL_S = 300.0
_last_evict_mono = 0.0
_HTML_SNIFF_PREFIXES = ("<!doctype html", "<html", "<head", "<body", "<script")
_cache: dict[tuple[str, str], tuple[float, "RobotFileParser | None"]] = {}
_lock = threading.Lock()
_ROBOTS_UA = "argo-fetch (+respect-robots; local research agent)"
def _robots_enabled() -> bool: return env_flag("ARGO_RESPECT_ROBOTS")
def _domain_key(url: str) -> tuple[str, str]: p = urlparse(url); return (p.scheme or "https", p.hostname or "")
def _is_html_robots(text: str, content_type: str = "") -> bool:
    if content_type and "html" in content_type.lower(): return True
    head = text.lstrip("\ufeff \t\r\n")[:64].lower()
    return any(head.startswith(p) for p in _HTML_SNIFF_PREFIXES)
def _fetch_robots_txt(host: str, timeout: float) -> str | None:
    url = f"https://{host}/robots.txt"
    try:
        ok, _reason = check_url(url)
        if not ok:
            return None  # 本机 fake-ip/TUN 下解析到保留段被拦 → 容错放行
    except Exception:
        pass
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=timeout, max_retries=0, jitter=False)
        resp = client.get(url, extra_headers={"User-Agent": _ROBOTS_UA})
    except Exception:
        return None
    if resp.get("status", 0) >= 400:
        return None  # 404/5xx 视为无 robots 声明 → 放行
    headers = resp.get("headers") or {}
    ct = ""
    if isinstance(headers, dict):
        ct = str(headers.get("Content-Type") or headers.get("content-type") or "")
    text = resp.get("text") or ""
    if not text.strip() or _is_html_robots(text, ct):
        return None  # SPA/错误页返回 HTML 时视为无有效 robots 声明，拒绝落盘与解析
    if len(text.encode("utf-8", errors="ignore")) > _MAX_ROBOTS_BYTES:
        text = text.encode("utf-8", errors="ignore")[:_MAX_ROBOTS_BYTES].decode("utf-8", errors="ignore")
    return text
def _get_parser(scheme: str, host: str, timeout: float) -> RobotFileParser | None:
    now = time.monotonic(); key = (scheme, host)
    with _lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < _CACHE_TTL: return cached[1]
    text = _fetch_robots_txt(host, timeout); rp = None
    if text is not None:
        from urllib.robotparser import RobotFileParser
        rp = RobotFileParser(); rp.parse(text.splitlines())
    with _lock:
        if len(_cache) >= _CACHE_MAX:  # 有界：防长驻进程无限增长
            _cache.clear()
        _cache[key] = (now, rp)
    if text is not None: _persist_write(host, text)
    return rp
_PERSIST_TTL = 24 * 3600   # 只读判定用的有效期（仅作建议，抓取侧仍以实时为准）
_PERSIST_MAX = 500         # 落盘主机数上限，超出按 mtime 淘汰
_parser_cache: dict[str, tuple[int, "RobotFileParser"]] = {}
_PARSER_CACHE_MAX = 512
def _parser_for(host: str, f) -> "RobotFileParser | None":
    try:
        st = f.stat()
        mtime_ns = st.st_mtime_ns
        if st.st_size > _MAX_ROBOTS_BYTES * 2:
            return None  # 历史遗留超限 HTML/异常缓存文件，直接跳过不解析
    except OSError:
        return None
    with _lock:
        hit = _parser_cache.get(host)
        if hit is not None and hit[0] == mtime_ns: return hit[1]
    try:
        from urllib.robotparser import RobotFileParser
        text = f.read_text(encoding="utf-8", errors="replace")
        if _is_html_robots(text): return None
        rp = RobotFileParser(); rp.parse(text.splitlines())
    except Exception:
        return None
    with _lock:
        if len(_parser_cache) >= _PARSER_CACHE_MAX:  # 有界：防长驻进程无限增长
            _parser_cache.clear()
        _parser_cache[host] = (mtime_ns, rp)
    return rp
def _persist_dir():
    try:
        import argo_paths
        return argo_paths.ensure_state_dir("robots")
    except Exception:
        return None
def _persist_write(host: str, text: str) -> None:
    d = _persist_dir()
    if d is None or not host: return
    try:
        import argo_paths
        argo_paths.atomic_write_text(d / f"{host}.txt", text); _persist_evict(d)
    except Exception:
        pass
def _persist_evict(d) -> None:
    global _last_evict_mono
    now = time.monotonic()
    if now - _last_evict_mono < _EVICT_INTERVAL_S: return
    _last_evict_mono = now
    try:
        files = sorted((f for f in d.iterdir() if f.suffix == ".txt"), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[_PERSIST_MAX:]: f.unlink()
    except Exception:
        pass
def known_blocked(url: str, max_age: float = _PERSIST_TTL) -> bool | None:
    """只读判定：本地已存有该主机的 robots.txt 时返回其结论。"""
    scheme, host = _domain_key(url)
    if not host: return None
    d = _persist_dir()
    if d is None: return None
    try:
        f = d / f"{host}.txt"
        if not f.is_file(): return None
        if max_age and (time.time() - f.stat().st_mtime) > max_age: return None
        rp = _parser_for(host, f)
        if rp is None: return None
        return not rp.can_fetch("*", url)
    except Exception:
        return None
def robots_blocked(url: str, timeout: float = 5.0) -> bool:
    """URL 是否被目标站 robots.txt 禁止抓取。"""
    if not _robots_enabled(): return False
    scheme, host = _domain_key(url)
    if not host: return False
    rp = _get_parser(scheme, host, timeout)
    if rp is None:
        return False  # 拿不到 robots.txt → 容错放行
    try:
        return not rp.can_fetch("*", url)
    except Exception:
        return False  # 解析异常 → 放行
def crawl_delay(url: str, timeout: float = 5.0) -> float | None:
    """robots.txt 为该站声明的 Crawl-delay（秒）；没有声明或取不到返回 None。"""
    if not _robots_enabled(): return None
    scheme, host = _domain_key(url)
    if not host: return None
    rp = _get_parser(scheme, host, timeout)
    if rp is None: return None
    try:
        value = rp.crawl_delay("*")
    except Exception:
        return None
    if value is None: return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
def clear_cache() -> None:
    """清空 robots.txt 缓存（测试隔离用）。"""
    global _last_evict_mono
    with _lock:
        _cache.clear()
        _parser_cache.clear()
        _last_evict_mono = 0.0
if __name__ == "__main__":
    import sys
    url = sys.argv[1] if len(sys.argv) > 1 else "https://example.com/"
    print(f"robots_blocked({url}) = {robots_blocked(url)}")
