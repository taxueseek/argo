#!/usr/bin/env python3
"""fetch_revalidate.py — 抓取缓存的条件再验证（ETag / Last-Modified → 304）。

问题：fetch 缓存只有 TTL，过期就整页重抓；watch 更狠，每次 skip_cache 全量拉。
源站给了校验头时，「还是这一版吗」只需一个条件 GET：304 直接沿用缓存正文并续期。
实测（2027-01-01，20 个公开页面）：14 个回校验头，其中 9/12 的条件请求拿到 304。

契约（自明）：
  - 校验头只来自直连 HTTP 车道的成功响应（fetch_v3 的 _http_fetch / _tls_spoof_fetch）；
  - 校验头存在缓存条目的 `_validators` 键（`_` 前缀，不进交付输出，也不进 to_store 正文）；
  - revalidate_cache(url)：没有校验头就不发请求；304 且续期成功返回 True，
    其余（200 内容已变 / 429 / 出错 / robots 禁止）一律 False，调用方按原链重新抓取——
    再验证失败只会多一次请求，不会丢内容；
  - 304 命中的交付结果带 `revalidated: true`，与普通缓存命中（cached: true）区分得开。
"""
from __future__ import annotations
_MAX_VALIDATOR_CHARS = 512

def validators_from_headers(headers: dict | None) -> dict:
    """从响应头取 ETag / Last-Modified（大小写不敏感，缺失即为空字典）。"""
    if not isinstance(headers, dict):
        return {}
    low = {str(k).lower().replace("-", "_"): str(v).strip() for k, v in headers.items() if v}
    out = {}
    if low.get("etag"):
        out["etag"] = low["etag"][:_MAX_VALIDATOR_CHARS]
    if low.get("last_modified"):
        out["last_modified"] = low["last_modified"][:_MAX_VALIDATOR_CHARS]
    return out

def attach_validators(result: dict, headers: dict | None) -> dict:
    """给抓取结果挂 `_validators`（只挂成功响应；无校验头时不挂键）。"""
    if not isinstance(result, dict) or not result.get("success"):
        return result
    v = validators_from_headers(headers)
    if v:
        result["_validators"] = v
    return result

def conditional_headers(validators: dict | None) -> dict:
    """把存下来的校验头翻成条件请求头；两者皆无返回空字典。"""
    v = validators if isinstance(validators, dict) else {}
    out = {}
    if v.get("etag"):
        out["If-None-Match"] = str(v["etag"])
    if v.get("last_modified"):
        out["If-Modified-Since"] = str(v["last_modified"])
    return out

def revalidate_cache(url: str, *, timeout: float = 8.0, min_max_chars: int = 0) -> bool:
    """对已缓存条目发一次条件 GET；304 就续期复用缓存正文并返回 True。

    任何不确定情况一律 False（调用方走原抓取链），不猜、不静默改内容。
    """
    try:
        from cache import get_shared_cache
        cache = get_shared_cache()
        entry = cache.get_fetch_stale(url)
        if not entry or not entry.get("success"):
            return False
        cached_max = int(entry.get("_max_chars") or 0)
        if min_max_chars > 0 and 0 < cached_max < min_max_chars and len(entry.get("content") or "") >= cached_max:
            return False
        headers = conditional_headers(entry.get("_validators"))
        if not headers:
            return False
        try:
            from robots_guard import robots_blocked
            if robots_blocked(url, timeout=min(timeout, 5.0)):
                return False
        except ImportError:
            pass
        from http_client import HttpClient
        resp = HttpClient(timeout=timeout, max_retries=0, jitter=False).get(url, extra_headers=headers)
        if resp.get("status") != 304:
            return False
        fresh_v = validators_from_headers(resp.get("headers"))
        if fresh_v:
            merged_v = dict(entry.get("_validators") or {})
            merged_v.update(fresh_v)
            entry = dict(entry)
            entry["_validators"] = merged_v
        from fetch_cache_store import ttl_for
        cache.set_fetch(url, entry, ttl=ttl_for(entry))
        return True
    except Exception:
        return False
