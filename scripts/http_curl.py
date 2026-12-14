#!/usr/bin/env python3
"""http_curl.py — curl 子进程回退（GET / POST）。"""
from __future__ import annotations
import subprocess, time
from engine_budget import BudgetExhausted, clamp_timeout, curl_proc_timeout
try:
    from charset_decode import decode_response_body
except ImportError:  # pragma: no cover
    def decode_response_body(raw_body: bytes, content_type: str) -> str: return raw_body.decode("utf-8", "replace")
try:
    from url_safety import resolve_redirect_chain
except ImportError:  # pragma: no cover
    def resolve_redirect_chain(url, headers, timeout, limit=None): return None
def _proxy_arg(url: str) -> str | None:
    try:
        from net_proxy import resolve_proxy
        return resolve_proxy(url)
    except Exception:
        return None
def _parse_output(output: bytes, fallback_url: str) -> tuple[int, str, str]:
    lines = output.rsplit(b"\n", 3)
    if len(lines) >= 3:
        raw_text = lines[0] if len(lines) == 3 else b"\n".join(lines[:-3])
        status_line, url_line, ct_line = lines[-3:]
        status = int(status_line) if status_line.isdigit() and status_line.isascii() else 0; final_url = url_line.decode("utf-8", "replace") or fallback_url
        text = decode_response_body(raw_text, ct_line.decode("latin-1", "replace")); return status, final_url, text
    return 0, fallback_url, output.decode("utf-8", "replace")
def curl_get(url: str, timeout: float, headers: dict[str, str]) -> dict:
    """GET 回退。重定向由 Python 侧安全跟随（每跳校验），curl 自身不跟随。"""
    start = time.time()
    try:
        eff_to = clamp_timeout(timeout); final_url = resolve_redirect_chain(url, headers, eff_to)
    except BudgetExhausted as e:
        return {"status": 0, "headers": {}, "text": "", "url": url, "elapsed_ms": int((time.time() - start) * 1000), "error": str(e)[:200]}
    if final_url is None: return {"status": 0, "headers": {}, "text": "", "url": url, "elapsed_ms": int((time.time() - start) * 1000), "error": "重定向目标被 SSRF 防护拦截"}
    try:
        eff_to = clamp_timeout(timeout)
    except BudgetExhausted as e:
        return {"status": 0, "headers": {}, "text": "", "url": url, "elapsed_ms": int((time.time() - start) * 1000), "error": str(e)[:200]}
    cmd = ["curl", "-s", "--compressed", "--max-redirs", "0", "--max-time", f"{max(0.1, float(eff_to)):.2f}", "-w", "\\n%{http_code}\\n%{url_effective}\\n%{content_type}"]
    proxy = _proxy_arg(final_url)
    if proxy: cmd.extend(["-x", proxy])
    for k, v in headers.items(): cmd.extend(["-H", f"{k}: {v}"])
    cmd.append(final_url)
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=curl_proc_timeout(eff_to)); status, effective_url, text = _parse_output((r.stdout or b"").strip(), url)
        return {"status": status, "headers": {}, "text": text, "url": effective_url, "elapsed_ms": int((time.time() - start) * 1000), "from_cache": False, "via_curl": True}
    except Exception as e:
        return {"status": 0, "headers": {}, "text": "", "url": url, "elapsed_ms": 0, "error": str(e)[:200]}
def curl_post(url: str, payload: bytes | None, timeout: float, headers: dict[str, str]) -> dict:
    """POST 回退（brotli 不可用时）。payload 恒为 bytes，stdout 同样收 bytes。"""
    try:
        eff_to = clamp_timeout(timeout)
    except BudgetExhausted as e:
        return {"status": 0, "headers": {}, "text": "", "url": url, "elapsed_ms": 0, "error": str(e)[:200]}
    cmd = ["curl", "-s", "--compressed", "--max-time", f"{max(0.1, float(eff_to)):.2f}", "-X", "POST", "-w", "\\n%{http_code}\\n%{url_effective}\\n%{content_type}"]
    proxy = _proxy_arg(url)
    if proxy: cmd.extend(["-x", proxy])
    for k, v in headers.items(): cmd.extend(["-H", f"{k}: {v}"])
    if payload is not None: cmd.extend(["--data-binary", "@-"])
    cmd.append(url)
    try:
        r = subprocess.run(cmd, input=payload, capture_output=True, timeout=curl_proc_timeout(eff_to)); status, _effective_url, text = _parse_output((r.stdout or b"").strip(), url)
        return {"status": status, "headers": {}, "text": text, "url": url, "elapsed_ms": 0, "from_cache": False}
    except Exception as e:
        return {"status": 0, "headers": {}, "text": "", "url": url, "elapsed_ms": 0, "error": str(e)[:200]}
