#!/usr/bin/env python3
"""fetch_browser.py — fetch 降档链浏览器统一路由层（Chrome CDP / Blood / ego）。

包含三项最小增量能力（方案 A）：
- 匿名只读 ChromeCDP 空闲 TTL 暖池（ARGO_CDP_WARM_POOL=0 关闭；ARGO_CDP_WARM_TTL_S 默认 60s）
- 公开只读渲染短 TTL 内存缓存（ARGO_BROWSER_CACHE_TTL_S 默认 0 关闭，按需设秒数开启）
- 统一阻断与人工交接契约（blocked_reason / auth_state / retryable / handoff_required）
"""
from __future__ import annotations

import atexit
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import os
import threading
import time

import engine_states

_DEFAULT_WARM_TTL_S = 60.0
_DEFAULT_CACHE_TTL_S = 0.0
_CACHE_MAX_ENTRIES = 64
_ANON_WALL_MAX_CHARS = 600


def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "no", "off")


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _warm_pool_enabled() -> bool:
    return _env_bool("ARGO_CDP_WARM_POOL", default=True)


def _warm_ttl_s() -> float:
    return max(0.0, _env_float("ARGO_CDP_WARM_TTL_S", _DEFAULT_WARM_TTL_S))


def _cache_ttl_s() -> float:
    return _env_float("ARGO_BROWSER_CACHE_TTL_S", _DEFAULT_CACHE_TTL_S)


def _stop_quietly(cdp: object) -> None:
    try:
        cdp.stop()  # type: ignore[attr-defined]
    except Exception:
        pass


class _WarmCDPPool:
    """单槽位匿名只读 ChromeCDP 暖池：复用常驻进程，空闲超时自动回收。

    仅服务无 auth_profile、无 actions 的只读请求，绝不跨登录态复用；
    并发请求若槽位已借出，则走一次性临时实例，避免共享 WebSocket 竞态。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cdp: object | None = None
        self._idle_since: float = 0.0
        self._timer: threading.Timer | None = None

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _schedule_timer_locked(self, ttl_s: float) -> None:
        self._cancel_timer_locked()
        if ttl_s <= 0:
            return
        timer = threading.Timer(ttl_s, self._evict_if_idle, args=(ttl_s,))
        timer.daemon = True
        timer.start()
        self._timer = timer

    def _evict_if_idle(self, ttl_s: float) -> None:
        stale = None
        with self._lock:
            self._timer = None
            if self._cdp is not None and (time.monotonic() - self._idle_since) >= ttl_s:
                stale = self._cdp
                self._cdp = None
                self._idle_since = 0.0
        if stale is not None:
            _stop_quietly(stale)

    def acquire(self) -> object | None:
        ttl_s = _warm_ttl_s()
        stale = None
        with self._lock:
            self._cancel_timer_locked()
            cdp = self._cdp
            if cdp is None:
                return None
            self._cdp = None
            if ttl_s > 0 and (time.monotonic() - self._idle_since) >= ttl_s:
                stale = cdp
            else:
                return cdp
        if stale is not None:
            _stop_quietly(stale)
        return None

    def release(self, cdp: object, *, healthy: bool) -> None:
        ttl_s = _warm_ttl_s()
        if not healthy or not _warm_pool_enabled() or ttl_s <= 0:
            _stop_quietly(cdp)
            return
        evicted = None
        with self._lock:
            if self._cdp is not None:
                evicted = cdp
            else:
                self._cdp = cdp
                self._idle_since = time.monotonic()
                self._schedule_timer_locked(ttl_s)
        if evicted is not None:
            _stop_quietly(evicted)

    def close(self) -> None:
        cdp = None
        with self._lock:
            self._cancel_timer_locked()
            cdp = self._cdp
            self._cdp = None
            self._idle_since = 0.0
        if cdp is not None:
            _stop_quietly(cdp)


class _RenderCache:
    """有界短 TTL 公开渲染内存缓存（仅缓存无登录态、无交互的成功结果）。"""

    def __init__(self, max_entries: int = _CACHE_MAX_ENTRIES) -> None:
        self._lock = threading.Lock()
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[str, int, bool], tuple[float, dict]] = OrderedDict()

    def get(self, url: str, max_chars: int, *, include_html: bool = True) -> dict | None:
        ttl_s = _cache_ttl_s()
        if ttl_s <= 0:
            return None
        key = (url, int(max_chars or 0), bool(include_html))
        now = time.monotonic()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            ts, payload = item
            if (now - ts) >= ttl_s:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            out = dict(payload)
        out["browser_cached"] = True
        return out

    def put(self, url: str, max_chars: int, result: dict, *, include_html: bool = True) -> None:
        ttl_s = _cache_ttl_s()
        if ttl_s <= 0:
            return
        if (
            not result.get("success")
            or result.get("cache_eligible") is False
            or result.get("login_state_used")
            or result.get("handoff_required")
        ):
            return
        key = (url, int(max_chars or 0), bool(include_html))
        snapshot = dict(result)
        snapshot.pop("browser_cached", None)
        with self._lock:
            self._entries[key] = (time.monotonic(), snapshot)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_WARM_POOL = _WarmCDPPool()
_RENDER_CACHE = _RenderCache()
atexit.register(_WARM_POOL.close)


def close_warm_cdp() -> None:
    """主动关闭空闲中的匿名暖池 ChromeCDP 进程。"""
    _WARM_POOL.close()


def clear_browser_runtime_state() -> None:
    """清空渲染缓存并关闭暖池（供测试与排障使用）。"""
    _RENDER_CACHE.clear()
    _WARM_POOL.close()


def _blocked_result(
    final_url: str,
    title: str,
    auth_state: str,
    method: str,
    *,
    authenticated: bool,
) -> dict:
    label = "authenticated fetch blocked" if authenticated else "browser fetch blocked"
    res = {
        **fail_result(final_url, f"{label} ({auth_state})", method),
        "title": title or "",
        "blocked_reason": auth_state,
        "auth_state": auth_state,
        "retryable": False,
        "handoff_required": True,
        "cache_eligible": False,
    }
    if authenticated:
        res["login_state_used"] = True
    return res


def _maybe_block_anonymous(result: dict) -> dict:
    """对匿名只读结果做统一阻断识别：命中明确验证页/短登录墙则 fail-fast 并标注 handoff_required。"""
    if not result.get("success") or result.get("handoff_required"):
        return result
    from browser_auth import _SEC_VERIFY_URL_RE, _SIGNED_OUT_URL_RE, detect_page_auth_state

    final_url = str(result.get("url") or "")
    title = str(result.get("title") or "")
    text = str(result.get("content") or "")
    auth_state = detect_page_auth_state(final_url, title, text)
    if not engine_states.is_page_auth_non_retryable(auth_state):
        return result
    url_hit = bool(_SEC_VERIFY_URL_RE.search(final_url) or _SIGNED_OUT_URL_RE.search(final_url))
    if url_hit or len(text.strip()) < _ANON_WALL_MAX_CHARS:
        return _blocked_result(
            final_url,
            title,
            auth_state,
            str(result.get("fetch_method") or engine_states.FETCH_BROWSER),
            authenticated=False,
        )
    return result


def fail_result(url: str, error: str, method: str = engine_states.FETCH_BROWSER) -> dict:
    return {"url": url, "content": "", "html": "", "title": "", "length": 0, "success": False, "error": error, "fetch_method": method}


def ok_result(url: str, text: str, html: str, title: str, max_chars: int, method: str,
              extra: dict | None = None, *, include_html: bool = True) -> dict:
    from fulltext_store import slice_text
    raw_text = text or ""
    if html:
        from github_meta import apply_meta_to_content
        raw_text = apply_meta_to_content(raw_text, html, url)
    delivered = slice_text(raw_text, max_chars)
    html_limit = (max_chars * 2) if (include_html and max_chars and max_chars > 0) else 0
    res = {"url": url, "content": delivered, "html": slice_text(html or "", html_limit) if html_limit else "",
           "title": title or "", "length": len(delivered), "full_length": len(raw_text),
           "truncated": bool(raw_text) and len(raw_text) > len(delivered), "success": bool(delivered),
           "error": None if delivered else "empty content", "fetch_method": method}
    if extra:
        res.update(extra)
    return res


def browser_fetch(url: str, max_chars: int = 8000, timeout: float = 15.0, actions: list[dict] | None = None,
                  auth_profile: str | None = None, hard_deadline_s: float | None = None,
                  include_html: bool = True) -> dict:
    """使用浏览器驱动抓取（支持页面交互）。后端由 ARGO_FETCH_BROWSER 选择：
    =blood / =ego 时走只读后端（无登录态、无交互）；其余走 Chrome CDP。
    登录态 profile 恒走 CDP（只读后端无 profile 隔离契约，不冒充登录态）。
    include_html=False 时跳过 CDP DOM 拉取并清空 html 字段，省去额外往返与载荷开销。
    """
    cacheable_call = not actions and not auth_profile
    if cacheable_call:
        cached = _RENDER_CACHE.get(url, max_chars, include_html=include_html)
        if cached is not None:
            return cached

    if cacheable_call:
        for _mod_name, _en_name, _fn_name in (
            ("fetch_blood", "blood_enabled", "blood_fetch"),
            ("fetch_ego", "ego_enabled", "ego_fetch"),
        ):
            try:
                _m = __import__(_mod_name)
                if getattr(_m, _en_name)():
                    _kw = {"hard_deadline_s": hard_deadline_s}
                    if _mod_name == "fetch_ego":
                        _kw["actions"] = actions
                    res = _maybe_block_anonymous(getattr(_m, _fn_name)(url, max_chars, timeout=timeout, **_kw))
                    if not include_html and res.get("html"):
                        res = {**res, "html": ""}
                    _RENDER_CACHE.put(url, max_chars, res, include_html=include_html)
                    return res
            except (ImportError, OSError, RuntimeError) as _be_err:
                import logging as _logging
                _logging.getLogger("unified_search").debug(f"{_mod_name} 不可用回落下一步: {type(_be_err).__name__}")
    try:
        from chrome_cdp import ChromeCDP
    except ImportError:
        return fail_result(url, "chrome_cdp not available")

    use_pool = cacheable_call and _warm_pool_enabled()
    # 暖池实例是跨请求复用的常驻进程：它可能在空闲期死掉（Chrome 崩溃/被杀/OOM）。
    # 复用实例失败时丢弃并重试一次全新实例——否则一次死实例会把本可成功的抓取
    # 直接判成失败（2026-12-28 实测：暖池复用死实例 r2 success=False，无重试）。
    for attempt in (0, 1):
        cdp = _WARM_POOL.acquire() if use_pool else None
        warm_reused = cdp is not None
        if cdp is None:
            try:
                cdp = ChromeCDP(auto_start=True, user_data_dir=auth_profile)
            except Exception as e:
                err = f"Chrome failed to start: {str(e)[:100]}"
                if auth_profile: err += "（登录态 profile 启动失败：关掉占用它的 Chrome，或 argo auth logout 后重登）"
                return fail_result(url, err)

        healthy = False
        retry_fresh = False
        try:
            cdp.navigate(url, wait_until="networkidle", timeout=max(float(timeout or 15.0), 2.0))
            if actions: cdp.execute_actions(actions)
            html = cdp.get_html() if include_html else ""
            text = cdp.get_text(); title = cdp.get_title(); final_url = cdp.get_url() or url
            healthy = True
            extra = {"browser_warm_reused": warm_reused} if use_pool else None
            if auth_profile:
                from browser_auth import detect_page_auth_state, touch
                auth_state = detect_page_auth_state(final_url, title or "", text or "")
                if engine_states.is_page_auth_non_retryable(auth_state):
                    return _blocked_result(final_url, title or "", auth_state, engine_states.FETCH_CHROME_CDP, authenticated=True)
                extra = {"login_state_used": True, "cache_eligible": False, "auth_state": auth_state}
                touch(url)
            res = ok_result(final_url, text or "", html or "", title or "", max_chars, engine_states.FETCH_CHROME_CDP,
                            extra=extra, include_html=include_html)
            if cacheable_call:
                res = _maybe_block_anonymous(res)
                _RENDER_CACHE.put(url, max_chars, res, include_html=include_html)
            return res
        except Exception as e:
            if warm_reused and attempt == 0:
                retry_fresh = True  # 暖池实例可能已死：丢弃后换全新实例重试一次
            else:
                return fail_result(url, f"CDP error: {str(e)[:100]}")
        finally:
            if use_pool:
                _WARM_POOL.release(cdp, healthy=healthy and not retry_fresh)
            else:
                _stop_quietly(cdp)
    return fail_result(url, "CDP error: warm pool retry exhausted")


def browser_fetch_batch(urls: list[str], max_chars: int = 8000, timeout: float = 15.0,
                        concurrency: int = 6, hard_deadline_s: float | None = None) -> list[dict]:
    """批量只读浏览器抓取：Blood 启用时走原生 `-j N` 单进程并发；否则线程池并发调用 browser_fetch。"""
    if not urls:
        return []
    try:
        import fetch_blood
        if fetch_blood.blood_enabled():
            return fetch_blood.blood_fetch_batch(urls, max_chars=max_chars, timeout=timeout,
                                                 concurrency=concurrency, hard_deadline_s=hard_deadline_s)
    except (ImportError, OSError, RuntimeError):
        pass
    workers = max(1, min(int(concurrency or 4), len(urls)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda u: browser_fetch(u, max_chars=max_chars, timeout=timeout, hard_deadline_s=hard_deadline_s), urls))
