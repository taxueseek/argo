#!/usr/bin/env python3
"""robots_guard.py — robots.txt 尊重层（合规抓取检查）"""
from __future__ import annotations
import os, threading, time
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
_cache: dict[tuple[str, str], tuple[float, "RobotFileParser | None"]] = {}
_lock = threading.Lock()
_ROBOTS_UA = "argo-fetch (+respect-robots; local research agent)"
def _robots_enabled() -> bool: return env_flag("ARGO_RESPECT_ROBOTS")
def _domain_key(url: str) -> tuple[str, str]: p = urlparse(url); return (p.scheme or "https", p.hostname or "")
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
    text = resp.get("text") or ""; return text if text.strip() else None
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
        mtime_ns = f.stat().st_mtime_ns
    except OSError:
        return None
    hit = _parser_cache.get(host)
    if hit is not None and hit[0] == mtime_ns: return hit[1]
    try:
        from urllib.robotparser import RobotFileParser
        text = f.read_text(encoding="utf-8", errors="replace"); rp = RobotFileParser(); rp.parse(text.splitlines())
    except Exception:
        return None
    if len(_parser_cache) >= _PARSER_CACHE_MAX:  # 有界：防长驻进程无限增长
        _parser_cache.clear()
    _parser_cache[host] = (mtime_ns, rp); return rp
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
    with _lock: _cache.clear()
    _parser_cache.clear()
if __name__ == "__main__":
    import sys
    url = sys.argv[1] if len(sys.argv) > 1 else "https://example.com/"
    print(f"robots_blocked({url}) = {robots_blocked(url)}")
