#!/usr/bin/env python3
"""fetch_jina.py — r.jina.ai 阅读器层（fetch_v3 第一级C）。"""
from __future__ import annotations
import re, sys
from pathlib import Path
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
import engine_states
from engine_env import env_flag, get_env
from engines_http import lazy_logger
def enabled() -> bool:
    """r.jina.ai 阅读器级开关：ARGO_FETCH_JINA=0 关闭，默认开启。"""
    return env_flag("ARGO_FETCH_JINA")
def has_api_key() -> bool:
    """是否已配置 Jina API Key（供 L1 阶梯排序优先走自有配额车道）。"""
    return bool(get_env("ARGO_JINA_API_KEY").strip())
def fetch(url: str, max_chars: int = 8000, timeout: float = 8.0) -> dict | None:
    """r.jina.ai 阅读器（有 Key 用 Key，无 Key 走免 Key 兜底）。"""
    import fetch_v3  # 延迟导入：复用 _make_result / _looks_like_markdown，避免循环引用
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=min(timeout, 10.0), max_retries=0, jitter=False)
        headers = {"User-Agent": "argo-fetch-v3/1.0 (+local-research; jina-reader)", "Accept": "text/plain", "X-Respond-With": "markdown", "X-Timeout": str(int(min(max(timeout, 1.0), 180.0)))}
        if max_chars and max_chars > 0: headers["X-Token-Budget"] = str(max(1024, int(max_chars * 1.5)))
        api_key = get_env("ARGO_JINA_API_KEY").strip()
        if api_key: headers["Authorization"] = f"Bearer {api_key}"
        resp = client.get(f"https://r.jina.ai/{url}", extra_headers=headers)
    except Exception as e:
        lazy_logger("unified_search.fetch_jina").warning("jina reader 失败（%s），降级 Parallel/Wayback/浏览器", e); return None
    if resp.get("status", 0) != 200 or not resp.get("text"): return None
    raw = resp["text"]; title = ""
    m = re.search(r"^Title:\s*(.+)$", raw[:2000], re.MULTILINE)
    if m: title = m.group(1).strip()[:200]
    if "Markdown Content:" in raw: raw = raw.split("Markdown Content:", 1)[1].lstrip()
    if not fetch_v3._looks_like_markdown(raw): return None
    from fulltext_store import finalize_delivery
    result = fetch_v3._make_result(url, "", max_chars, engine_states.FETCH_JINA_READER); result["content"] = raw; finalize_delivery(url, result, max_chars); result["title"] = title
    resp_headers = {str(k).lower(): v for k, v in (resp.get("headers") or {}).items()}
    quota = {k: v for k, v in resp_headers.items() if k.startswith(("x-ratelimit", "x-usage"))}
    if quota:
        result["jina_quota"] = quota; remaining = resp_headers.get("x-ratelimit-remaining")
        if remaining and str(remaining).strip().isdigit() and int(remaining) < 50: result["jina_low_quota"] = True
    return result
