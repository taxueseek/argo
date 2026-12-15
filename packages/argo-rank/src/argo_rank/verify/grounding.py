# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Deterministic excerpt anchoring, ungrounded number gate, and magnitude unit normalization."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

__all__ = [
    "fold_digits",
    "check_ungrounded_numbers",
    "extract_anchored_context",
    "normalize_magnitude_unit",
]

_CJK_MAGNITUDES: dict[str, float] = {
    "千": 1e3, "万": 1e4, "十万": 1e5, "百万": 1e6, "千万": 1e7,
    "亿": 1e8, "十亿": 1e9, "百亿": 1e10, "千亿": 1e11, "万亿": 1e12,
}
_EN_MAGNITUDES: dict[str, float] = {
    "thousand": 1e3, "million": 1e6, "millions": 1e6,
    "billion": 1e9, "billions": 1e9, "trillion": 1e12, "trillions": 1e12,
}
_ALL_MAGNITUDES: dict[str, float] = {**_CJK_MAGNITUDES, **_EN_MAGNITUDES}
_NUM_RE = r"[-+]?\d[\d,，]*(?:\.\d+)?"
_UNIT_ALT = (
    "万亿|千亿|百亿|十亿|千万|百万|十万|亿|万|千"
    "|trillions|trillion|billions|billion|millions|million|thousand"
)
_NUM_UNIT_PAIR_RE = re.compile(rf"({_NUM_RE})\s*({_UNIT_ALT})", re.IGNORECASE)
_TARGET_UNIT_RE = re.compile(rf"({_UNIT_ALT})", re.IGNORECASE)
_PREAMBLE_RE = re.compile(r"Markdown Content:\s*")


def fold_digits(text: str) -> str:
    """NFKC-fold full-width digits and strip thousand separators."""
    folded = unicodedata.normalize("NFKC", text or "")
    return folded.replace(",", "").replace("，", "")


def check_ungrounded_numbers(page_text: str, value: str, *, min_digits: int = 3) -> list[str]:
    """Return digit tokens of length >= min_digits in `value` that do not appear in `page_text`."""
    if not value:
        return []
    tokens = [t for t in re.findall(r"\d+", fold_digits(value)) if len(t) >= min_digits]
    if not tokens:
        return []
    folded_page = fold_digits(page_text)
    return [t for t in dict.fromkeys(tokens) if t not in folded_page]


def extract_anchored_context(
    page_text: str,
    value: str,
    *,
    entity: str = "",
    window: int = 120,
) -> dict[str, Any]:
    """Locate the occurrence of `value` closest to `entity` and return {excerpt, span, excerpt_sha1}."""
    if not page_text or not value:
        return {"excerpt": "", "span": None, "excerpt_sha1": ""}
    haystack = page_text
    preamble = _PREAMBLE_RE.search(haystack)
    body_start = preamble.end() if preamble else 0

    def _positions(needle: str) -> list[int]:
        if not needle or len(needle.strip()) < 2:
            return []
        exact = [m.start() for m in re.finditer(re.escape(needle), haystack)]
        if exact:
            return exact
        low_h = haystack.lower()
        return [m.start() for m in re.finditer(re.escape(needle.lower()), low_h)]

    def _prefer_body(positions: list[int]) -> list[int]:
        in_body = [p for p in positions if p >= body_start]
        return in_body or positions

    val_pos = _prefer_body(_positions(value))
    if not val_pos:
        folded_val = fold_digits(value).strip()
        if folded_val and folded_val != value:
            val_pos = _prefer_body(_positions(folded_val))
    if not val_pos:
        return {"excerpt": "", "span": None, "excerpt_sha1": ""}
    ent_pos = _prefer_body(_positions(entity)) if entity else []
    if ent_pos:
        anchor = min(val_pos, key=lambda v: min(abs(v - e) for e in ent_pos))
    else:
        anchor = val_pos[0]
    start = max(0, anchor - window)
    end = min(len(haystack), anchor + len(value) + window)
    excerpt = " ".join(haystack[start:end].split())
    sha1 = f"sha1:{hashlib.sha1(excerpt.encode('utf-8')).hexdigest()}"
    return {"excerpt": excerpt, "span": [start, end], "excerpt_sha1": sha1}


def _parse_float(raw: Any) -> float | None:
    try:
        return float(fold_digits(str(raw)).strip())
    except (TypeError, ValueError):
        return None


def _format_num(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.6f}".rstrip("0").rstrip(".")


def normalize_magnitude_unit(
    value: str | float | int,
    excerpt: str,
    target_unit: str,
) -> dict[str, Any]:
    """Conservatively scale a quoted source number to `target_unit` when matched in `excerpt`."""
    raw_str = str(value).strip()
    num = _parse_float(raw_str)
    if num is None or not excerpt or not target_unit:
        return {"normalized": raw_str, "changed": False, "factor": 1.0}
    tm = _TARGET_UNIT_RE.search(target_unit)
    if not tm:
        return {"normalized": raw_str, "changed": False, "factor": 1.0}
    target_scale = _ALL_MAGNITUDES.get(tm.group(1).lower())
    if not target_scale:
        return {"normalized": raw_str, "changed": False, "factor": 1.0}
    for m in _NUM_UNIT_PAIR_RE.finditer(excerpt):
        src_num = _parse_float(m.group(1))
        src_unit = m.group(2).lower()
        src_scale = _ALL_MAGNITUDES.get(src_unit)
        if src_num is None or not src_scale:
            continue
        if abs(src_num - num) <= 1e-6 and abs(src_scale - target_scale) > 1e-6:
            factor = src_scale / target_scale
            scaled = num * factor
            return {
                "normalized": _format_num(scaled),
                "changed": True,
                "factor": factor,
                "source_unit": m.group(2),
                "target_unit": tm.group(1),
            }
    return {"normalized": raw_str, "changed": False, "factor": 1.0}
