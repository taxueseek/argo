#!/usr/bin/env python3
"""fetch_jsrun.py — fetch 降级链第一级E：V8 JS 执行（js-run 轻量车道）。"""
from __future__ import annotations
import sys
from pathlib import Path
import engine_states
from engine_env import env_flag
def _jsrun_enabled() -> bool: return env_flag("ARGO_FETCH_JSRUN")
_MINI_RACER_OK: bool | None = None
def _mini_racer_available() -> bool:
    global _MINI_RACER_OK
    if _MINI_RACER_OK is None:
        import importlib.util
        _MINI_RACER_OK = importlib.util.find_spec("py_mini_racer") is not None
    return _MINI_RACER_OK
def _jsrun_challenge_fetch(url: str, html: str, max_chars: int = 8000, timeout: float = 8.0, backoff_budget_s: float | None = None) -> dict:
    if not html or not _mini_racer_available(): return {}
    import re as _re
    import time as _time
    scripts = _re.findall(r'<script[^>]*>(.*?)</script>', html, _re.DOTALL | _re.IGNORECASE)
    if not scripts: return {}
    challenge_scripts = []
    for s in scripts:
        if _re.search(r'navigator|document\.cookie|btoa|atob|setTimeout|__INITIAL_STATE__|challenge', s, _re.IGNORECASE): challenge_scripts.append(s)
    if not challenge_scripts: return {}
    try:
        _skill_dir = Path(__file__).parent.parent / "sub-skills" / "js-run" / "scripts"
        if str(_skill_dir) not in sys.path: sys.path.insert(0, str(_skill_dir))
        from jsrun import JsRun
    except (ImportError, OSError):
        return {}
    try:
        with JsRun() as jr:
            for script in challenge_scripts:
                try:
                    jr.run(script, timeout_ms=3000)
                except Exception:
                    continue
            jr.advance(5000); cookie = jr.get_cookie()
        if not cookie or len(cookie) < 10: return {}
        from curl_cffi import requests as _cr
        _bo_deadline = (_time.monotonic() + backoff_budget_s if backoff_budget_s is not None and backoff_budget_s > 0 else None); session = _cr.Session(impersonate="chrome")
        try:
            last_err = ""
            for attempt in range(1, 4):
                req_to = float(timeout)
                if _bo_deadline is not None:
                    left_bo = _bo_deadline - _time.monotonic()
                    if left_bo < 0.2: break
                    req_to = min(req_to, left_bo)
                try:
                    from engine_budget import clamp_timeout as _clamp_to
                    req_to = _clamp_to(req_to, "fetch_jsrun")
                except ImportError:
                    pass
                except TimeoutError as e:
                    last_err = str(e)[:200]
                    break
                try:
                    resp = session.get(url, headers={"Cookie": cookie}, timeout=req_to)
                    if resp.status_code == 200 and len(resp.text.strip()) >= 100:
                        from fulltext_store import finalize_delivery
                        return finalize_delivery(url, {"url": url, "content": resp.text, "html": "", "title": "", "length": len(resp.text), "success": True, "error": None, "fetch_method": engine_states.FETCH_JSRUN_CHALLENGE, "jsrun_cookie": cookie[:100]}, max_chars)
                    last_err = f"HTTP {resp.status_code}, {len(resp.text)} 字节"
                except Exception as e:
                    last_err = str(e)[:200]
                if attempt < 3:
                    _sleep = 5 * attempt  # 5s, 10s
                    if _bo_deadline is not None: _sleep = min(_sleep, _bo_deadline - _time.monotonic())
                    if _sleep <= 0: break
                    _time.sleep(_sleep)
            return {}
        finally:
            session.close()
    except Exception:
        pass
    return {}
