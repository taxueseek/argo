#!/usr/bin/env python3
"""verify_with.py — 主查+核对配对：一个查询类型配一个核对引擎。"""
from __future__ import annotations
import re, time
from typing import Any, Callable
from urllib.parse import urlparse
_VERIFY_RULES: tuple[tuple[re.Pattern[str], str], ...] = ((re.compile(r"价格|售价|报价|多少钱|卖多少|费用|收费|price|pricing|cost", re.IGNORECASE), "exa"), (re.compile(r"参数|配置|规格|spec|specification|对比", re.IGNORECASE), "exa"))
def pick_verify_engine(query: str, domain: str | None = None) -> str | None:
    """按查询特征选核对引擎；无规则命中返回 None（调用方明确 skipped）。"""
    if not query: return None
    for pat, engine in _VERIFY_RULES:
        if pat.search(query): return engine
    return None
def _domain_of(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:  # pragma: no cover
        return ""
def run_verify_search(query: str, engine: str, n: int = 5, timeout: int = 10) -> dict[str, Any]:
    """单引擎核对检索（与 `--engine <名>` 同一条路径）。失败抛给调用方。"""
    from search import super_search  # 懒加载：search 模块重（~百 ms），仅开启时付
    out = super_search(query, engine=engine, n=n, mode="fast", quiet=True, timeout=timeout, include_local=False); return out.get("results") or []
def attach_verify_with(results: dict[str, Any], query: str, engine: str = "auto", n: int = 5, timeout: int = 10, runner: Callable[..., list[dict]] | None = None) -> dict[str, Any]:
    """执行核对并写 results["verify_with"] 段。"""
    chosen = engine
    if engine in ("auto", ""):
        chosen = pick_verify_engine(query, results.get("domain"))
        if not chosen: return {"engine": None, "skipped": "no_rule"}
    run = runner or run_verify_search; t0 = time.perf_counter()
    try:
        vres = run(query, chosen, n=n, timeout=timeout)
    except Exception as e:  # fail-open：核对失败不影响主搜索交付
        return {"engine": chosen, "skipped": f"error:{type(e).__name__}", "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}
    elapsed = round((time.perf_counter() - t0) * 1000, 1)
    for r in vres or []:
        if isinstance(r, dict): r["verify_provenance"] = True
    main_domains = {_domain_of(r.get("url") or "") for r in (results.get("results") or []) if isinstance(r, dict)}
    verify_domains = {_domain_of(r.get("url") or "") for r in (vres or []) if isinstance(r, dict)} - {""}; overlap = sorted(d for d in verify_domains if d in main_domains)
    return {"engine": chosen, "elapsed_ms": elapsed, "results": vres or [], "overlap": {"domains": overlap, "count": len(overlap)}}
