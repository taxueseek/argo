#!/usr/bin/env python3
"""phrase_filter.py — 短语精确匹配后置过滤（Step 3，argo 普适性改进）。"""
from __future__ import annotations
import re
from typing import Any
_QUOTED = re.compile(r'"([^"]{2,})"')
_FOLD_TRANS = str.maketrans({"-": " ", "_": " "})
def _fold(s: str) -> str: return re.sub(r"\s+", " ", s.lower().translate(_FOLD_TRANS)).strip()
def extract_phrases(query: str) -> list[str]:
    """提取 query 里的引号短语（去首尾空白、去重、保序）。无则空列表。"""
    if not query or not isinstance(query, str): return []
    query = query.replace("\u201c", '"').replace("\u201d", '"')
    out: list[str] = []
    seen: set[str] = set()
    for m in _QUOTED.finditer(query):
        p = m.group(1).strip(); k = p.lower()
        if p and k not in seen: seen.add(k); out.append(p)
    return out
def apply_phrase_filter(results: list[dict[str, Any]], phrases: list[str]) -> tuple[list[dict[str, Any]], int]:
    """按短语（任一命中，大小写不敏感）过滤 title+snippet；返回 (结果, 剔除数)。"""
    if not phrases or not results: return results, 0
    pl = [p for p in (_fold(p) for p in phrases) if p]; kept = []
    for r in results:
        text = _fold(f"{r.get('title', '')} {r.get('snippet', '')}")
        if any(p in text for p in pl): kept.append(r)
    if not kept:
        return results, 0  # 回退：不过滤，保留原结果
    return kept, len(results) - len(kept)
