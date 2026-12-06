#!/usr/bin/env python3
"""fact_crosscheck.py — 数字交叉验证（方案 A）。"""
from __future__ import annotations
import re
from typing import Any
_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*" r"(亿|万|千|百|元|美元|股|%|％|倍|年|月|日|个|家|人|吨|克|千克|米|千米|平方|立方)?")
def _core_indicators() -> frozenset[str]:
    from text_lexicon import core_indicators
    return core_indicators()
_CAREER_MARKERS = ("职业生涯", "生涯", "历史总", "累计", "总数")
_YEAR_RE = re.compile(r"(19|20)\d{2}")
_SEASON_RE = re.compile(r"\d{4}\s*赛季|赛季|单季|本季")
def _normalize_value(value: float, unit: str) -> float:
    if unit == "亿": return value * 1e8
    if unit == "万": return value * 1e4
    if unit == "千": return value * 1e3
    if unit == "百": return value * 1e2
    return float(value)
def _extract_indicator(text: str) -> str:
    if not text: return ""
    for ind in sorted(_core_indicators(), key=len, reverse=True):
        if ind and ind in text: return ind
    return ""
def _extract_scope(text: str) -> str:
    if not text: return ""
    if any(m in text for m in _CAREER_MARKERS): return "career"
    m = _YEAR_RE.search(text)
    if m: return m.group(0)
    if _SEASON_RE.search(text): return "season"
    return ""
def _indicator_near(text: str, start: int, end: int, window: int = 12) -> str:
    lo = max(0, start - window); hi = min(len(text), end + window // 2)
    win = text[lo:hi]
    num_pos = start - lo  # 数字在窗口内的偏移
    best = ""
    best_key = None  # (距离, -长度)
    for ind in _core_indicators():
        if not ind: continue
        pos = win.find(ind)
        while pos != -1:
            dist = abs(pos - num_pos); key = (dist, -len(ind))
            if best_key is None or key < best_key: best_key = key; best = ind
            pos = win.find(ind, pos + 1)
    return best
def _extract_numbers(text: str) -> list[dict[str, Any]]:
    if not text: return []
    scope = _extract_scope(text)
    out: list[dict[str, Any]] = []
    for m in _NUMBER_RE.finditer(text):
        try:
            value = float(m.group(1))
        except ValueError:
            continue
        unit = m.group(2) or ""
        if unit in ("年", "月", "日") and 1900 <= value <= 2100: continue
        if not unit and 1900 <= value <= 2100 and len(m.group(1)) == 4: continue
        indicator = _indicator_near(text, m.start(), m.end())
        out.append({"value": value, "unit": unit, "raw": m.group(0), "indicator": indicator, "scope": scope})
    return out
def _values_conflict(vals: list[float], rel_tol: float = 0.05) -> bool:
    if len(vals) < 2: return False
    lo, hi = min(vals), max(vals); base = max(abs(hi), 1e-9); return (hi - lo) / base > rel_tol
def _comparable_buckets(items: list[tuple[float, str, str]]) -> list[list[tuple[float, str]]]:
    scoped: dict[str, list[tuple[float, str]]] = {}
    for norm, scope, src in items: scoped.setdefault(scope or "__none__", []).append((norm, src))
    nones = scoped.get("__none__", [])
    buckets: list[list[tuple[float, str]]] = []
    for scope, lst in scoped.items():
        if scope != "__none__": buckets.append(lst + nones)
    if nones and not buckets: buckets.append(nones)
    return buckets
def crosscheck_numbers(query: str, candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """交叉验证候选中的数字是否矛盾。"""
    empty: dict[str, Any] = {"has_conflict": False, "conflict": False, "sources": [], "values": [], "suggestion": "", "indicator": ""}
    if not candidates: return empty
    query_ind = _extract_indicator(query or "")
    groups: dict[str, list[tuple[float, str, str]]] = {}
    for c in candidates:
        text = f"{c.get('title', '')} {c.get('snippet', '')}"
        for n in _extract_numbers(text):
            ind = n["indicator"]
            if not ind: continue
            if query_ind and ind != query_ind: continue
            norm = _normalize_value(n["value"], n["unit"]); groups.setdefault(ind, []).append((norm, n["scope"], str(c.get("source", ""))))
    for ind, items in groups.items():
        for bucket in _comparable_buckets(items):
            vals = [v for v, _ in bucket]
            if _values_conflict(vals):
                srcs = [s for _, s in bucket]
                sug = (f"同一指标「{ind}」下多源数值分歧 " f"（{min(vals):g} ~ {max(vals):g}），建议 fetch 原文核对口径后再引用。")
                return {"has_conflict": True, "conflict": True, "sources": srcs, "values": vals, "suggestion": sug, "indicator": ind}
    return empty
