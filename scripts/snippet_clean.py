#!/usr/bin/env python3
"""snippet_clean.py — 交付前的摘要清洗（输出质量层，纯函数）。"""
from __future__ import annotations
import re
__all__ = ["clean_snippet", "NAV_WORDS"]
NAV_WORDS: tuple[str, ...] = ("首页", "登录", "注册", "菜单", "导航", "关于我们", "联系我们", "版权所有", "下载APP", "APP下载", "扫码下载", "返回顶部", "网站地图")
_MD_LEAD = re.compile(r"^\s*(?:[-*+>#]+\s*)+")
_DUP_PREFIX = re.compile(r"^([\u4e00-\u9fff]{2,8})\1")
_NAV_LEAD = re.compile(r"^(?:(?:" + "|".join(map(re.escape, NAV_WORDS)) + r")[\s·|/、,，。:：\-]*)+", re.IGNORECASE)
_NAV_TRAIL = re.compile(r"[\s·|/、,，。:：\-]*(?:(?:" + "|".join(map(re.escape, NAV_WORDS)) + r")[\s·|/、,，。:：\-]*)+$", re.IGNORECASE)
def clean_snippet(text: str) -> str:
    """清洗一条摘要；非字符串或空串原样返回。"""
    if not isinstance(text, str): return text
    s = text.strip()
    if not s: return s
    s = _MD_LEAD.sub("", s); s = _DUP_PREFIX.sub(r"\1", s); s = _NAV_LEAD.sub("", s); s = re.sub(r"\s+", " ", s).strip(); s = _NAV_TRAIL.sub("", s).strip(); return s
