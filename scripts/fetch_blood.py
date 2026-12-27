#!/usr/bin/env python3
"""fetch_blood.py — Blood Browser 轻量只读渲染后端（ARGO_FETCH_BROWSER=blood 时启用）。

设计边界（Blood Browser 官方自述 pre-alpha，内部 TLS 未经第三方安全审计）：
- 仅用于公开 HTTP(S) URL 的无登录只读提取，不挂载 Cookie / Profile / 认证头
- 入口先过 url_safety.check_url SSRF 校验，禁用 --insecure
- 单次调用用 `render --outputs markdown,html --main-only --block image,font,media` 一次取全
- 子进程硬超时收口至 hard_deadline_s；失败诚实返回 fetch_method=blood + error
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import engine_states
from url_safety import check_url

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _fail(url: str, error: str) -> dict:
    return {
        "url": url,
        "content": "",
        "html": "",
        "title": "",
        "length": 0,
        "success": False,
        "error": error,
        "fetch_method": engine_states.FETCH_BLOOD,
    }


def blood_bin() -> str | None:
    """解析 blood-browser 可执行路径（ARGO_BLOOD_BIN 优先，否则 PATH）。"""
    override = os.environ.get("ARGO_BLOOD_BIN", "").strip()
    if override:
        return override if os.path.isfile(override) and os.access(override, os.X_OK) else None
    return shutil.which("blood-browser")


def blood_enabled() -> bool:
    """ARGO_FETCH_BROWSER=blood 且本机存在可执行 blood-browser 时启用。"""
    if os.environ.get("ARGO_FETCH_BROWSER", "").strip().lower() != "blood":
        return False
    return blood_bin() is not None


def blood_fetch(
    url: str,
    max_chars: int = 8000,
    timeout: float = 15.0,
    hard_deadline_s: float | None = None,
) -> dict:
    """调用 Blood Browser 提取公开页面 Markdown 与 HTML（无登录态、无交互）。"""
    exe = blood_bin()
    if not exe:
        return _fail(url, "blood-browser not available")
    ok, reason = check_url(url)
    if not ok:
        return _fail(url, f"blocked by url_safety: {reason}")
    req_s = max(float(timeout or 15.0), 2.0)
    proc_s = req_s + 5.0
    if hard_deadline_s is not None and hard_deadline_s > 0:
        proc_s = min(proc_s, float(hard_deadline_s))
        req_s = min(req_s, proc_s)
    timeout_ms = int(max(1000.0, req_s * 1000.0))
    settle_ms = int(min(timeout_ms * 0.4, 3000.0))
    cmd = [
        exe,
        "render",
        "--outputs", "markdown,html",
        "--main-only",
        "--block", "image,font,media",
        "--timeout-ms", str(timeout_ms),
        "--settle-ms", str(settle_ms),
        url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=proc_s, check=False)
    except subprocess.TimeoutExpired:
        return _fail(url, f"blood-browser timeout after {proc_s:.1f}s")
    except OSError as exc:
        return _fail(url, f"blood-browser exec error: {exc}")
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[:160]
        return _fail(url, err or f"blood-browser exit {proc.returncode}")
    raw = (proc.stdout or "").strip()
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return _fail(url, "blood-browser returned invalid JSON")
    if not isinstance(data, dict):
        return _fail(url, "blood-browser returned unexpected payload")
    md = str(data.get("markdown") or "").strip()
    html = str(data.get("html") or "")
    title = ""
    if html:
        m = _TITLE_RE.search(html[:16384])
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:200]
    from fulltext_store import slice_text
    delivered = slice_text(md, max_chars)
    html_limit = (max_chars * 2) if (max_chars and max_chars > 0) else 0
    return {
        "url": url,
        "content": delivered,
        "html": slice_text(html, html_limit),
        "title": title,
        "length": len(delivered),
        "full_length": len(md),
        "truncated": bool(md) and len(md) > len(delivered),
        "success": bool(delivered),
        "error": None if delivered else "empty content",
        "fetch_method": engine_states.FETCH_BLOOD,
    }
