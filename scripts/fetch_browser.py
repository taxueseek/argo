#!/usr/bin/env python3
"""fetch_browser.py — fetch 降档链浏览器统一路由层（Chrome CDP / Blood / ego）。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import engine_states


def fail_result(url: str, error: str, method: str = engine_states.FETCH_BROWSER) -> dict:
    return {"url": url, "content": "", "html": "", "title": "", "length": 0, "success": False, "error": error, "fetch_method": method}


def ok_result(url: str, text: str, html: str, title: str, max_chars: int, method: str, extra: dict | None = None) -> dict:
    from fulltext_store import slice_text
    delivered = slice_text(text or "", max_chars)
    html_limit = (max_chars * 2) if (max_chars and max_chars > 0) else 0
    res = {"url": url, "content": delivered, "html": slice_text(html or "", html_limit) if html_limit else "",
           "title": title or "", "length": len(delivered), "full_length": len(text) if text else 0,
           "truncated": bool(text) and len(text) > len(delivered), "success": bool(delivered),
           "error": None if delivered else "empty content", "fetch_method": method}
    if extra:
        res.update(extra)
    return res


def browser_fetch(url: str, max_chars: int = 8000, timeout: float = 15.0, actions: list[dict] | None = None,
                  auth_profile: str | None = None, hard_deadline_s: float | None = None) -> dict:
    """使用浏览器驱动抓取（支持页面交互）。后端由 ARGO_FETCH_BROWSER 选择：
    =blood / =ego 时走只读后端（无登录态、无交互）；其余走 Chrome CDP。
    登录态 profile 恒走 CDP（只读后端无 profile 隔离契约，不冒充登录态）。
    """
    if not actions and not auth_profile:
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
                    return getattr(_m, _fn_name)(url, max_chars, timeout=timeout, **_kw)
            except (ImportError, OSError, RuntimeError) as _be_err:
                import logging as _logging
                _logging.getLogger("unified_search").debug(f"{_mod_name} 不可用回落下一步: {type(_be_err).__name__}")
    try:
        from chrome_cdp import ChromeCDP
    except ImportError:
        return fail_result(url, "chrome_cdp not available")
    try:
        cdp = ChromeCDP(auto_start=True, user_data_dir=auth_profile)
    except Exception as e:
        err = f"Chrome failed to start: {str(e)[:100]}"
        if auth_profile: err += "（登录态 profile 启动失败：关掉占用它的 Chrome，或 argo auth logout 后重登）"
        return fail_result(url, err)
    try:
        cdp.navigate(url, wait_until="networkidle", timeout=max(float(timeout or 15.0), 2.0))
        if actions: cdp.execute_actions(actions)
        html = cdp.get_html(); text = cdp.get_text(); title = cdp.get_title(); final_url = cdp.get_url() or url
        extra = None
        if auth_profile:
            from browser_auth import detect_page_auth_state, touch
            auth_state = detect_page_auth_state(final_url, title or "", text or "")
            if engine_states.is_page_auth_non_retryable(auth_state):
                return {**fail_result(final_url, f"authenticated fetch blocked ({auth_state})", engine_states.FETCH_CHROME_CDP),
                        "title": title or "", "login_state_used": True, "cache_eligible": False,
                        "auth_state": auth_state, "retryable": False, "handoff_required": True}
            extra = {"login_state_used": True, "cache_eligible": False, "auth_state": auth_state}
            touch(url)
        return ok_result(final_url, text or "", html or "", title or "", max_chars, engine_states.FETCH_CHROME_CDP, extra=extra)
    except Exception as e:
        return fail_result(url, f"CDP error: {str(e)[:100]}")
    finally:
        try:
            cdp.stop()
        except Exception:
            pass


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
