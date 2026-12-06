#!/usr/bin/env python3
"""usage_privacy.py — 使用日志落盘前的个人信息擦除（默认开，不可关）。"""
from __future__ import annotations
import re
from typing import Any
_HOME_RE = re.compile(
    r'(?i)(?P<prefix>(?:/Users/|/home/|[A-Z]:[\\/]+Users[\\/]+))(?P<user>[^/"\\\s]+)')
_CRED_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|sig|signature|api[_-]?key|access[_-]?token)"
    r"(\s*[=:]\s*)(?!\s)[^\s&,\"']{3,}")
_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b")
_URLQ_RE = re.compile(r"(https?://[^\s?\"'<>&]+)\?[^\s\"'<>]*")
_ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_LONGNUM_RE = re.compile(r"(?<!\d)\d{8,}(?!\d)")
_RULES: tuple[tuple[re.Pattern[str], Any], ...] = (
    (_HOME_RE, lambda m: f"{m.group('prefix')}<home>"),
    (_URLQ_RE, lambda m: f"{m.group(1)}?<urlq>"),
    (_CRED_RE, lambda m: f"{m.group(1)}{m.group(2)}<cred>"),
    (_EMAIL_RE, "<email>"),
    (_ID_RE, "<id>"),
    (_PHONE_RE, "<phone>"),
    (_IPV4_RE, "<ip>"),
    (_LONGNUM_RE, "<num>"),
)

def scrub_text(text: str) -> str:
    """擦除一段文本里可识别的个人标识；非字符串原样返回。"""
    if not isinstance(text, str) or not text:
        return text
    out = text
    for pat, repl in _RULES:
        out = pat.sub(repl, out)
    return out

def scrub_data(obj: Any) -> Any:
    """递归擦除 dict / list 里所有字符串值（键不动）。"""
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, dict):
        return {k: scrub_data(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub_data(v) for v in obj]
    return obj
