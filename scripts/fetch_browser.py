#!/usr/bin/env python3
"""fetch_browser.py — fetch 降档链第二级B：Chrome CDP 浏览器档"""
from __future__ import annotations
import engine_states
def _fail(url: str, error: str) -> dict: return {"url": url, "content": "", "html": "", "title": "", "length": 0, "success": False, "error": error, "fetch_method": engine_states.FETCH_BROWSER}
def browser_fetch(url: str, max_chars: int = 8000, timeout: float = 15.0, actions: list[dict] | None = None,
                  auth_profile: str | None = None, hard_deadline_s: float | None = None) -> dict:
    """使用浏览器驱动抓取（支持页面交互）。后端由 ARGO_FETCH_BROWSER 选择：
    =ego 时走 ego 任务空间只读后端（无登录态、无交互）；其余走 Chrome CDP。
    登录态 profile 恒走 CDP（ego 无 profile 隔离契约，不冒充登录态）。

    hard_deadline_s：fetch_v3 降级链的剩余总墙钟预算（秒），仅 ego 后端需要——
    ego 会把请求级 15s 在慢路径放大到 goto30/proc50，需用剩余总预算硬收口子进程；
    CDP 不放大超时（navigate 直接用已被 _level_timeout 夹过的 timeout），无需此参数。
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
        return _fail(url, "chrome_cdp not available")
    try:
        cdp = ChromeCDP(auto_start=True, user_data_dir=auth_profile)
    except Exception as e:
        err = f"Chrome failed to start: {str(e)[:100]}"
        if auth_profile: err += "（登录态 profile 启动失败：关掉占用它的 Chrome，或 argo auth logout 后重登）"
        return _fail(url, err)
    try:
        # 穿透收口：此前不传 timeout 走 navigate 默认 10s + 会话 15s，紧预算下整单超限；
        # 现把上层预算夹进导航等待（至少留 2s 可操作窗，与 ego 紧预算口径一致）。
        cdp.navigate(url, wait_until="networkidle", timeout=max(float(timeout or 15.0), 2.0))
        if actions: cdp.execute_actions(actions)
        html = cdp.get_html(); text = cdp.get_text(); title = cdp.get_title(); final_url = cdp.get_url() or url
        from fulltext_store import slice_text
        delivered = slice_text(text or "", max_chars); html_limit = (max_chars * 2) if (max_chars and max_chars > 0) else 0
        result = {"url": final_url, "content": delivered, "html": slice_text(html or "", html_limit), "title": title or "", "length": len(delivered), "full_length": len(text) if text else 0, "truncated": bool(text) and len(text) > len(delivered), "success": bool(text), "error": None if text else "empty content", "fetch_method": engine_states.FETCH_CHROME_CDP}
        if auth_profile:
            from browser_auth import detect_page_auth_state, touch
            auth_state = detect_page_auth_state(final_url, title or "", text or "")
            if engine_states.is_page_auth_non_retryable(auth_state):
                return {"url": final_url, "content": "", "html": "", "title": title or "", "length": 0, "success": False, "error": f"authenticated fetch blocked ({auth_state})", "fetch_method": engine_states.FETCH_CHROME_CDP, "login_state_used": True, "cache_eligible": False, "auth_state": auth_state, "retryable": False, "handoff_required": True}
            result.update({"login_state_used": True, "cache_eligible": False, "auth_state": auth_state})
            touch(url)
        return result
    except Exception as e:
        return _fail(url, f"CDP error: {str(e)[:100]}")
    finally:
        try:
            cdp.stop()
        except Exception:
            pass
