#!/usr/bin/env python3
"""fetch_firecrawl.py — Firecrawl /v2/scrape 云端 Markdown 抓取车道。

吸收自 Firecrawl agent-onboarding SKILL.md：
- 支持可选 FIRECRAWL_API_KEY / ARGO_FIRECRAWL_API_KEY，未配置时走 keyless 免费层
- 对 403/429（VPN/代理拦截或限流）做进程内短熔断，避免后续每次抓取白等网络往返
"""
from __future__ import annotations
import json, sys, time
from pathlib import Path
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
import engine_states
from engine_env import env_flag, get_env
from engines_http import lazy_logger

_API_URL = "https://api.firecrawl.dev/v2/scrape"
_COOLDOWN_S = 300.0
_blocked_until: float = 0.0


def _api_key() -> str:
    return (get_env("ARGO_FIRECRAWL_API_KEY") or get_env("FIRECRAWL_API_KEY")).strip()


def enabled() -> bool:
    """开关：默认仅在配置 API Key 时启用（避免无 Key 用户白付公网 403/429 往返）；
    显式设 ARGO_FETCH_FIRECRAWL=1 可强制开启匿名免费层，=0 强制关闭；熔断冷却期内返回 False。
    """
    if time.monotonic() < _blocked_until:
        return False
    return env_flag("ARGO_FETCH_FIRECRAWL", default=has_api_key())


def has_api_key() -> bool:
    """是否已配置 Firecrawl API Key（供 L1 阶梯排序优先走自有配额车道）。"""
    return bool(_api_key())


def reset_cooldown() -> None:
    """清除进程内熔断状态（测试或换 Key 后调用）。"""
    global _blocked_until
    _blocked_until = 0.0


def fetch(url: str, max_chars: int = 8000, timeout: float = 12.0) -> dict | None:
    """调用 Firecrawl /v2/scrape 获取干净 Markdown（公开 PDF/DOCX 亦可）。"""
    global _blocked_until
    if time.monotonic() < _blocked_until:
        return None
    import fetch_v3
    api_key = _api_key()
    headers = {"User-Agent": "argo-fetch-v3/1.0 (+local-research; firecrawl)", "Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {"url": url, "formats": ["markdown"]}
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=min(max(timeout, 2.0), 20.0), max_retries=0, jitter=False)
        resp = client.post(_API_URL, body=payload, extra_headers=headers, json_body=True)
    except Exception as e:
        lazy_logger("unified_search.fetch_firecrawl").warning("firecrawl scrape 失败（%s），继续降级", e)
        return None
    status = int(resp.get("status") or 0)
    if status in (403, 429):
        # 匿名免费层在部分网络/VPN 下返回 403/429，熔断 5 分钟防止拖慢后续抓取
        _blocked_until = time.monotonic() + _COOLDOWN_S
        return None
    if status != 200 or not resp.get("text"):
        return None
    try:
        body = json.loads(resp["text"])
    except (ValueError, TypeError):
        return None
    if not isinstance(body, dict) or not body.get("success"):
        return None
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    md = str(data.get("markdown") or "").strip()
    if not md or not fetch_v3._looks_like_markdown(md):
        return None
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    title = str(meta.get("title") or "").strip()[:200]
    from fulltext_store import finalize_delivery
    result = fetch_v3._make_result(url, "", max_chars, engine_states.FETCH_FIRECRAWL_SCRAPE)
    result["content"] = md
    finalize_delivery(url, result, max_chars)
    result["title"] = title
    result["firecrawl_keyed"] = bool(api_key)
    return result
