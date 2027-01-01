#!/usr/bin/env python3
"""fetch_cache_store.py — 抓取结果落缓存（fetch_v3 写入段的单一收口）。

自 fetch_v3 原样抽出（模块体积门禁，行为与抽出前一致）：
  - 只落成功结果；html 与 `_` 前缀内部键不入库（`_max_chars` 与 `_validators` 另写）；
  - TTL 由 ttl_for() 决定：新闻/实时 600s、文档类 86400s、其余 FETCH_DEFAULT_TTL；
  - 证据分随条目缓存（FETCH_EVIDENCE_KEY）；
  - 任何异常都不打断调用方（沿用原 try/except 语义）。
"""
from __future__ import annotations
from except_sets import OPT_IMPORT, SHAPE_BENIGN

def ttl_for(result: dict) -> int:
    """按页面类型定 fetch 缓存 TTL（写入与条件再验证续期共用这一处）。"""
    from cache import FETCH_DEFAULT_TTL
    st = (result.get("source_type") or result.get("page_type") or "")
    if st in ("news", "realtime"):
        return 600
    if st in ("docs", "documentation", "reference"):
        return 86400
    return FETCH_DEFAULT_TTL

def store_fetch_cache(result: dict, url: str, max_chars: int) -> None:
    """把一次成功抓取写入共享 fetch 缓存（幂等；异常不抛出）。"""
    if not isinstance(result, dict) or not result.get("success"):
        return
    try:
        from cache import get_shared_cache, FETCH_EVIDENCE_KEY
        to_store = {k: v for k, v in result.items() if k not in ("html",) and not str(k).startswith("_")}
        to_store["_max_chars"] = max_chars
        if result.get("_validators"):
            to_store["_validators"] = result["_validators"]
        try:
            from evidence_loop import extract_fetch_evidence
            ev = extract_fetch_evidence(result)
            if ev:
                to_store[FETCH_EVIDENCE_KEY] = {k: v for k, v in ev.items() if k != "url"}
        except OPT_IMPORT + SHAPE_BENIGN:
            pass
        get_shared_cache().set_fetch(url, to_store, ttl=ttl_for(result))
    except Exception:
        pass
