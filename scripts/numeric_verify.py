#!/usr/bin/env python3
"""numeric_verify.py — 数值印证切片：摘要里的关键数字，打开原文确认。"""
from __future__ import annotations
import re
from typing import Any, Callable
import engine_states
_NUM_TOKEN_RE = re.compile(r"\d[\d,，]*(?:\.\d+)?")
_PRICE_PREFIX_RE = re.compile(r"(?:US\$|[$€£¥￥]|RMB|CNY|USD|EUR|GBP|JPY)\s?(\d[\d,，]*(?:\.\d+)?)")
_PRICE_SUFFIX_RE = re.compile(r"(\d[\d,，]*(?:\.\d+)?)\s?(?:元|块钱)")
_PCT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?[%％]")
_MAGNITUDE_RE = re.compile(r"(\d[\d,，]*(?:\.\d+)?)\s*(万亿|千亿|百亿|十亿|千万|百万|十万|亿|万|千|trillions|trillion|billions|billion|millions|million|thousand)", re.IGNORECASE)
_DATE_FULL_RE = re.compile(r"(?:(20\d{2})\s?[年\-/.]\s?)?(\d{1,2})\s?月\s?(\d{1,2})\s?[日号]?")
_DATE_ISO_RE = re.compile(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})")
VERDICTS = (engine_states.NUMERIC_CONFIRMED, engine_states.NUMERIC_PARTIAL, engine_states.NUMERIC_MISSING, engine_states.NUMERIC_UNFETCHABLE)
def _norm_num(s: str) -> str: return s.replace(",", "").replace("，", "").strip()
def extract_critical_numbers(text: str) -> list[dict[str, str]]:
    """从摘要/标题抽关键数字。返回 [{kind, raw, norm}]，按出现顺序去重。"""
    if not text: return []
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    def _add(kind: str, raw: str, norm: str) -> None:
        key = (kind, norm)
        if norm and key not in seen:
            seen.add(key)
            out.append({"kind": kind, "raw": raw, "norm": norm})
    for m in _PRICE_PREFIX_RE.finditer(text): _add("price", m.group(0), _norm_num(m.group(1)))
    for m in _PRICE_SUFFIX_RE.finditer(text): _add("price", m.group(0), _norm_num(m.group(1)))
    for m in _PCT_RE.finditer(text): _add("pct", m.group(0), _norm_num(m.group(1)))
    for m in _MAGNITUDE_RE.finditer(text):
        norm = _norm_num(m.group(1))
        existing = next((item for item in out if item["norm"] == norm), None)
        if existing is None: _add("magnitude", m.group(0), norm)
        elif existing["kind"] == "price": existing["kind"] = "magnitude"; existing["raw"] = m.group(0)
    for m in _DATE_ISO_RE.finditer(text):
        y, mo, d = m.group(1), m.group(2), m.group(3)
        _add("date", m.group(0), f"{y}-{int(mo):02d}-{int(d):02d}")
    for m in _DATE_FULL_RE.finditer(text):
        y, mo, d = m.group(1), m.group(2), m.group(3)
        if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31):
            continue  # 「12 组 3 通道」这类数字+量词不是日期
        norm = f"{int(mo)}月{int(d)}日" + (f"{y}年" if y else ""); _add("date", m.group(0), norm)
    return out
def _page_number_tokens(page: str) -> set[str]: return {_norm_num(t) for t in _NUM_TOKEN_RE.findall(page or "")}
def _page_date_hit(norm: str, page: str) -> bool:
    if not norm: return False
    y = re.search(r"(20\d{2})年", norm); md = re.search(r"(\d{1,2})月(\d{1,2})日", norm)
    cands: list[str] = [norm]
    if y and md:
        yy, mo, d = y.group(1), int(md.group(1)), int(md.group(2))
        cands += [f"{yy}-{mo:02d}-{d:02d}", f"{yy}/{mo:02d}/{d:02d}", f"{yy}年{mo}月{d}日", f"{yy}-{mo}-{d}"]
    if md: cands.append(md.group(0))
    return any(c in page for c in cands)
def _page_magnitude_hit(norm: str, raw: str, page: str, tokens: set[str]) -> bool:
    if norm in tokens: return True
    if not _MAGNITUDE_RE.search(raw or ""): return False
    from evidence_grounding import normalize_magnitude_unit
    for match in _MAGNITUDE_RE.finditer(page or ""):
        converted = normalize_magnitude_unit(match.group(1), match.group(0), raw)
        if converted.get("changed") and converted.get("normalized") == norm: return True
    return False
def _verdict_for(nums: list[dict[str, str]], page: str) -> tuple[str, list[str], list[str]]:
    tokens = _page_number_tokens(page)
    hits: list[str] = []
    misses: list[str] = []
    for n in nums:
        if n["kind"] == "date": hit = _page_date_hit(n["norm"], page)
        elif n["kind"] == "magnitude": hit = _page_magnitude_hit(n["norm"], n["raw"], page, tokens)
        else: hit = n["norm"] in tokens
        (hits if hit else misses).append(n["raw"])
    if not misses: return engine_states.NUMERIC_CONFIRMED, hits, misses
    if hits: return engine_states.NUMERIC_PARTIAL, hits, misses
    return engine_states.NUMERIC_MISSING, hits, misses
def numeric_verify_results(results: list[dict[str, Any]], query: str, top_k: int = 3, fetch_fn: Callable[..., dict[str, Any]] | None = None, max_chars: int = 8000, timeout: float = 4.0) -> dict[str, Any]:
    """对 top_k 条「摘要含关键数字」的结果 fetch 原文，比对数字并回填字段。"""
    try:
        top_k = int(top_k)
    except (TypeError, ValueError):
        top_k = 3
    if top_k <= 0: top_k = 3
    if fetch_fn is None:
        from fetch_v3 import fetch_v3
        def _fast_fetch(url: str, max_chars: int, timeout: float) -> dict: return fetch_v3(url, max_chars=max_chars, timeout=timeout, use_browser_fallback=False, deadline_s=8.0)
        fetch_fn = _fast_fetch
    targets: list[tuple[dict, list[dict[str, str]]]] = []
    for r in results:
        if len(targets) >= top_k: break
        if not isinstance(r, dict): continue
        url = r.get("url") or ""
        if not url: continue
        try:
            from serp_guard import is_serp_or_jump_url
            if is_serp_or_jump_url(url): continue
        except Exception:  # pragma: no cover
            pass
        nums = extract_critical_numbers(f"{r.get('title') or ''} {r.get('snippet') or r.get('summary') or ''}")
        if not nums: continue
        targets.append((r, nums))
    def _fetch_one(item: tuple[dict, list[dict[str, str]]]):
        r, _nums = item; url = r.get("url") or ""
        try:
            fr = fetch_fn(url, max_chars=max_chars, timeout=timeout)
        except Exception:  # pragma: no cover
            return None
        page = (fr.get("content") or "") if isinstance(fr, dict) else ""; method = fr.get("fetch_method") if isinstance(fr, dict) else None; return page, method
    from evidence_loop import _verify_budget_s
    budget_s = _verify_budget_s()
    outcomes: list[tuple[dict, list, tuple[str, str] | None]] = []
    pending: list[str] = []
    if not targets: pass
    elif budget_s > 0 and len(targets) > 1:
        from bounded_run import TaskError, run_bounded
        finished, unfinished = run_bounded(targets, _fetch_one, budget_s, max_workers=min(len(targets), 6))
        for item, value in finished:
            if isinstance(value, TaskError): pending.append(item[0].get("url") or ""); continue
            outcomes.append((*item, value))
        for item in unfinished: pending.append(item[0].get("url") or "")
    else:
        for item in targets:
            val = _fetch_one(item)
            if val is None: pending.append(item[0].get("url") or "")
            else:
                outcomes.append((*item, val))
    verified: list[dict[str, Any]] = []
    counts = {v: 0 for v in VERDICTS}
    from evidence_grounding import extract_anchored_context
    for r, nums, val in outcomes:
        page, method = val
        anchored: list[dict[str, Any]] = []
        if not page or len(page.strip()) < 100: verdict, hits, misses = (engine_states.NUMERIC_UNFETCHABLE, [], [n["raw"] for n in nums])
        else:
            verdict, hits, misses = _verdict_for(nums, page)
            entity_hint = (query or "").strip() or str(r.get("title") or "")[:40]
            for h in hits[:3]:
                ctx = extract_anchored_context(page, h, entity=entity_hint)
                if ctx.get("excerpt"): anchored.append({"value": h, **ctx})
        counts[verdict] += 1
        r["numeric_verification"] = {"verdict": verdict, "checked": [n["raw"] for n in nums], **({"anchored_excerpts": anchored} if anchored else {}), "hits": hits, "misses": misses, "fetch_method": method}
        verified.append({"url": r.get("url") or "", "title": (r.get("title") or "")[:120], "verdict": verdict, "hits": hits, "misses": misses, "fetch_method": method})
    for url in pending: counts["unfetchable"] += 1
    return {"query": query, "verified": verified, "summary": {"checked": len(verified), **counts}, "pending": pending}
def reorder_by_numeric(results: list[dict[str, Any]], weight: float = 0.35) -> dict[str, Any]:
    """把数值印证的冲突信号写回排序（只降不升，中性=不动）。"""
    if not results: return {"reordered": False, "adjusted": [], "moved": 0}
    try:
        weight = max(0.0, min(1.0, float(weight)))
    except (TypeError, ValueError):
        weight = 0.35
    adjusted: list[dict[str, Any]] = []
    old_order = [(r.get("url") or "") for r in results]
    for r in results:
        if not isinstance(r, dict): continue
        nv = r.get("numeric_verification") or {}; verdict = nv.get("verdict")
        if verdict not in engine_states.NUMERIC_PENALIZED: continue
        try:
            base = float(r.get("score") or 0.0)
        except (TypeError, ValueError):
            continue
        factor = (1.0 - weight if verdict == engine_states.NUMERIC_MISSING else 1.0 - weight / 2.0); new_score = base * factor
        if new_score == base: continue
        r["score"] = round(new_score, 4)
        adjusted.append({"url": r.get("url") or "", "verdict": verdict, "pre_score": round(base, 4), "post_score": round(new_score, 4)})
    if not adjusted: return {"reordered": False, "adjusted": [], "moved": 0}
    results.sort(key=lambda r: r.get("score", 0) or 0, reverse=True)
    new_order = [(r.get("url") or "") for r in results]; moved = sum(1 for i, u in enumerate(new_order) if i < len(old_order) and u != old_order[i])
    return {"reordered": True, "adjusted": adjusted, "moved": moved}
