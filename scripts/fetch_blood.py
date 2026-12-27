#!/usr/bin/env python3
"""fetch_blood.py — Blood Browser 轻量只读渲染后端（ARGO_FETCH_BROWSER=blood 时启用）。

设计边界（Blood Browser 官方自述 pre-alpha，内部 TLS 未经第三方安全审计）：
- 仅用于公开 HTTP(S) URL 的无登录只读提取，不挂载 Cookie / Profile / 认证头
- 入口先过 url_safety.check_url SSRF 校验，禁用 --insecure
- 支持单页 `render`、多页原生并发 `render -j N`（JSONL）、以及受控 `BloodServer` 常驻暖池
"""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import time

import engine_states
from fetch_browser import fail_result, ok_result
from url_safety import check_url

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _fail(url: str, error: str) -> dict:
    return fail_result(url, error, engine_states.FETCH_BLOOD)


def blood_bin() -> str | None:
    """解析 blood-browser 可执行路径（ARGO_BLOOD_BIN 优先，否则 PATH）。"""
    override = os.environ.get("ARGO_BLOOD_BIN", "").strip()
    if override:
        return override if os.path.isfile(override) and os.access(override, os.X_OK) else None
    return shutil.which("blood-browser")


def blood_enabled() -> bool:
    """ARGO_FETCH_BROWSER=blood 且本机存在可执行 blood-browser 时启用。"""
    return os.environ.get("ARGO_FETCH_BROWSER", "").strip().lower() == "blood" and blood_bin() is not None


def _timeouts(timeout: float, hard_deadline_s: float | None) -> tuple[float, int, int]:
    req_s = max(float(timeout or 15.0), 2.0)
    proc_s = req_s + 5.0
    if hard_deadline_s is not None and hard_deadline_s > 0:
        proc_s = min(proc_s, float(hard_deadline_s))
        req_s = min(req_s, proc_s)
    timeout_ms = int(max(1000.0, req_s * 1000.0))
    return proc_s, timeout_ms, int(min(timeout_ms * 0.4, 3000.0))


def _parse_item(data: object, fallback_url: str, max_chars: int) -> dict:
    if not isinstance(data, dict):
        return _fail(fallback_url, "blood-browser returned unexpected payload")
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    md = str(payload.get("markdown") or "").strip()
    html = str(payload.get("html") or "")
    final_url = str(data.get("url") or fallback_url)
    title = str(data.get("title") or "").strip()
    if not title and html:
        m = _TITLE_RE.search(html[:16384])
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:200]
    err = data.get("error")
    if err and not md:
        return _fail(final_url, str(err)[:160])
    return ok_result(final_url, md, html, title, max_chars, engine_states.FETCH_BLOOD)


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
    proc_s, timeout_ms, settle_ms = _timeouts(timeout, hard_deadline_s)
    cmd = [
        exe, "render", "--outputs", "markdown,html", "--main-only",
        "--block", "image,font,media", "--timeout-ms", str(timeout_ms),
        "--settle-ms", str(settle_ms), url,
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
    try:
        return _parse_item(json.loads((proc.stdout or "").strip()), url, max_chars)
    except (ValueError, TypeError):
        return _fail(url, "blood-browser returned invalid JSON")


def blood_fetch_batch(
    urls: list[str],
    max_chars: int = 8000,
    timeout: float = 15.0,
    concurrency: int = 6,
    hard_deadline_s: float | None = None,
) -> list[dict]:
    """原生 `blood-browser render -j N` 单进程并发抓取公开 URL，逐项先过 url_safety。"""
    if not urls:
        return []
    if len(urls) == 1:
        return [blood_fetch(urls[0], max_chars=max_chars, timeout=timeout, hard_deadline_s=hard_deadline_s)]
    exe = blood_bin()
    if not exe:
        return [_fail(u, "blood-browser not available") for u in urls]
    results: list[dict | None] = [None] * len(urls)
    safe_idx: list[int] = []
    safe_urls: list[str] = []
    for i, u in enumerate(urls):
        ok, reason = check_url(u)
        if ok:
            safe_idx.append(i)
            safe_urls.append(u)
        else:
            results[i] = _fail(u, f"blocked by url_safety: {reason}")
    if not safe_urls:
        return [r for r in results if r is not None]
    proc_s, timeout_ms, settle_ms = _timeouts(timeout, hard_deadline_s)
    jobs = max(1, min(int(concurrency or 4), len(safe_urls), 16))
    cmd = [
        exe, "render", "-j", str(jobs), "--outputs", "markdown,html", "--main-only",
        "--block", "image,font,media", "--timeout-ms", str(timeout_ms),
        "--settle-ms", str(settle_ms), *safe_urls,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=proc_s, check=False)
    except subprocess.TimeoutExpired:
        for i, u in zip(safe_idx, safe_urls):
            results[i] = _fail(u, f"blood-browser batch timeout after {proc_s:.1f}s")
        return [r for r in results if r is not None]
    except OSError as exc:
        for i, u in zip(safe_idx, safe_urls):
            results[i] = _fail(u, f"blood-browser exec error: {exc}")
        return [r for r in results if r is not None]
    parsed_lines: list[dict] = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                parsed_lines.append(obj)
        except (ValueError, TypeError):
            continue
    for pos, (i, u) in enumerate(zip(safe_idx, safe_urls)):
        if pos < len(parsed_lines):
            results[i] = _parse_item(parsed_lines[pos], u, max_chars)
        else:
            err = (proc.stderr or "").strip()[:160] or f"blood-browser exit {proc.returncode}"
            results[i] = _fail(u, err)
    return [r for r in results if r is not None]


class BloodServer:
    """受控本地常驻 Blood 暖池（仅绑 127.0.0.1 随机端口，直连 loopback，退出必回收，零孤儿进程）。"""

    def __init__(self, workers: int = 4, timeout_ms: int = 15000):
        self.workers = max(1, min(int(workers), 16))
        self.timeout_ms = max(1000, int(timeout_ms))
        self._proc: subprocess.Popen | None = None
        self._port: int = 0
        self.base_url: str = ""

    def __enter__(self) -> BloodServer:
        exe = blood_bin()
        if not exe:
            raise RuntimeError("blood-browser not available")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self._port = s.getsockname()[1]
        self.base_url = f"http://127.0.0.1:{self._port}"
        self._proc = subprocess.Popen(
            [exe, "serve", "--host", "127.0.0.1", "--port", str(self._port),
             "--warm-workers", "-j", str(self.workers), "--timeout-ms", str(self.timeout_ms)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=0.5)
                try:
                    conn.request("GET", "/ready")
                    if conn.getresponse().status == 200:
                        return self
                finally:
                    conn.close()
            except OSError:
                time.sleep(0.03)
        self.__exit__(None, None, None)
        raise RuntimeError("blood-browser serve failed to become ready")

    def fetch(self, url: str, max_chars: int = 8000, timeout: float = 15.0) -> dict:
        ok, reason = check_url(url)
        if not ok:
            return _fail(url, f"blocked by url_safety: {reason}")
        req_s = max(float(timeout or 15.0), 2.0)
        timeout_ms = int(req_s * 1000)
        body = json.dumps({
            "url": url, "outputs": ["markdown", "html"], "main_only": True,
            "block": ["image", "font", "media"], "timeout_ms": timeout_ms,
            "settle_ms": int(min(timeout_ms * 0.4, 3000.0)),
        }).encode("utf-8")
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=req_s + 2.0)
            try:
                conn.request("POST", "/v1/render", body=body, headers={"Content-Type": "application/json"})
                resp = conn.getresponse()
                raw = resp.read()
            finally:
                conn.close()
            return _parse_item(json.loads(raw), url, max_chars)
        except Exception as exc:
            return _fail(url, f"blood-browser serve error: {str(exc)[:140]}")

    def __exit__(self, *args) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None
