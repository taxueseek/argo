#!/usr/bin/env python3
"""engines_fields.py — 声明式 output_map 的字段取值与模板渲染（无依赖小模块）。"""
from __future__ import annotations
import re
from typing import Any
def _dig(obj: Any, path: str) -> Any:
    if not path: return obj
    cur = obj
    for seg in path.split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(seg)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict): cur = cur.get(seg)
        else:
            return None
    return cur
def _coerce_field(val: Any, *, max_len: int | None = None) -> str:
    if val is None: return ""
    if isinstance(val, list):
        if not val: return ""
        val = val[0]
    if isinstance(val, dict): return ""
    s = str(val).strip()
    if max_len is not None and len(s) > max_len: return s[:max_len]
    return s
def _resolve_template_token(item: dict, key: str) -> str:
    if key.endswith("|url"):
        val = _coerce_field(_dig(item, key[:-4]))
        if not val: return ""
        import urllib.parse
        return urllib.parse.quote(val, safe="")
    return _coerce_field(_dig(item, key))
def _format_url_template(template: str, item: dict) -> str:
    vals = {m.group(1): _resolve_template_token(item, m.group(1)) for m in re.finditer(r"\{([^}]+)\}", template)}
    if any(not v for v in vals.values()): return ""
    try:
        return re.sub(r"\{([^}]+)\}", lambda m: vals[m.group(1)], template)
    except Exception:
        return ""
def extract_items(data: Any, path: str) -> list:
    """从 JSON 按路径提取列表。path 为 . / $ / [] / 空 且 data 为 list 时直接返回。"""
    if path in ("", ".", "$", "[]"): return data if isinstance(data, list) else []
    if not isinstance(data, dict): return []
    obj = _dig(data, path)
    if isinstance(obj, list): return obj
    if isinstance(obj, dict): return [obj]
    return []
_NUMERIC_VALUE_RE = re.compile(r"[-+]?\d+(\.\d+)?([eE][-+]?\d+)?")
def _coerce_body_value(resolved: str) -> Any:
    lowered = resolved.lower()
    if lowered == "true": return True
    if lowered == "false": return False
    if resolved.lstrip("-").isdigit(): return int(resolved)
    if _NUMERIC_VALUE_RE.fullmatch(resolved): return float(resolved)
    return resolved
