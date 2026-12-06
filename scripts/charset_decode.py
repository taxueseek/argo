#!/usr/bin/env python3
"""charset_decode.py — 响应体解码：响应头声明 > HTML meta 嗅探 > 严格猜测链。"""
from __future__ import annotations
import re
def _header_charset(content_type: str) -> str | None:
    import codecs
    if "charset=" in content_type:
        charset = content_type.split("charset=")[-1].strip().split(";")[0].strip().strip('"\'')
        try:
            codecs.lookup(charset); return charset
        except (LookupError, ValueError):
            pass
    return None
def _charset_of(content_type: str) -> str: return _header_charset(content_type) or "utf-8"
_PRESCAN_WINDOW = 2048
_HIGH_BYTE_SAMPLE = 65536
_HIGH_BYTE_RATIO = 0.1  # 西文页零星弯引号 <2%，GBK 中文页即便混排标记也 >10%
_META_TAG_RE = re.compile(rb"<meta\b[^>]*>", re.I)
_META_CHARSET_ATTR_RE = re.compile(
    rb"""[\s"']charset\s*=\s*["']?\s*([a-zA-Z0-9._\-]+)""", re.I)
_CONTENT_TYPE_META_RE = re.compile(
    rb"""(?:http-equiv|name)\s*=\s*["']?content-type["']?""", re.I)
_CONTENT_ATTR_RE = re.compile(
    rb"""content\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
def _sniff_meta_charset(raw_body: bytes) -> str:
    window = raw_body[:_PRESCAN_WINDOW]
    if b"<meta" not in window.lower(): return ""
    candidates: list[str] = []
    for tag in _META_TAG_RE.finditer(window):
        tag_bytes = tag.group(0)
        if _CONTENT_TYPE_META_RE.search(tag_bytes):
            m = _CONTENT_ATTR_RE.search(tag_bytes)
            if m:
                value = next(g for g in m.groups() if g is not None); text = value.decode("ascii", "ignore"); idx = text.lower().find("charset=")
                if idx >= 0:
                    name = text[idx + 8:].split(";")[0].strip().strip("\"'")
                    candidates.append(name)
            continue
        if _CONTENT_ATTR_RE.search(tag_bytes): continue
        m = _META_CHARSET_ATTR_RE.search(b" " + tag_bytes)
        if m: candidates.append(m.group(1).decode("ascii", "ignore"))
    import codecs
    for name in candidates:
        try:
            codecs.lookup(name); return name
        except (LookupError, ValueError):
            continue
    return ""
def decode_response_body(raw_body: bytes, content_type: str) -> str:
    """按「响应头声明 > HTML meta 嗅探 > 严格解码链」解出文本，任何失败都不丢 body。"""
    declared = _header_charset(content_type)
    if declared is not None: return raw_body.decode(declared, errors="replace")
    sniffed = _sniff_meta_charset(raw_body)
    if sniffed and sniffed.lower() not in ("utf-8", "utf8", "ascii", "us-ascii"): return raw_body.decode(sniffed, errors="replace")
    try:
        return raw_body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        pass
    sample = raw_body[:_HIGH_BYTE_SAMPLE]
    if sample and sum(1 for b in sample if b >= 0x80) / len(sample) >= _HIGH_BYTE_RATIO:
        for enc in ("gb18030", "big5"):
            try:
                return raw_body.decode(enc, errors="strict")
            except (UnicodeDecodeError, ValueError):
                continue
    return raw_body.decode("utf-8", errors="replace")
