#!/usr/bin/env python3
"""cjk_tokens — 中英混排查询的信号切分（长中文串按重叠 2-gram 展开）。"""
from __future__ import annotations
import re
__all__ = ["CJK_RE", "SIGNAL_RE", "cjk_ngrams", "cjk_term_grams", "signal_tokens"]
SIGNAL_RE = re.compile(r"[A-Z]{2,}|[a-zA-Z]{3,}|[\u4e00-\u9fff]+")
CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
MIN_CJK = 2
def cjk_ngrams(run: str, n: int = MIN_CJK) -> list[str]:
    """中文串 → 重叠 n-gram；不长于 n 时原样返回（长度门槛由调用方把）。"""
    if len(run) <= n: return [run]
    return [run[i:i + n] for i in range(len(run) - n + 1)]
def cjk_term_grams(text: str, n: int = MIN_CJK) -> list[str]:
    """只取中文串的 n-gram——供「用中文查中文标题」的调用方（如 V2EX 节点反查）。"""
    return [g for run in CJK_RE.findall(text or "") if len(run) >= MIN_CJK for g in cjk_ngrams(run, n)]
def signal_tokens(text: str, stop: "frozenset | set | None" = None, n: int = MIN_CJK) -> list[str]:
    """查询/文本 → 信号 token 列表（全部小写，已按 `stop` 过滤）。"""
    stop = stop or frozenset()
    out: list[str] = []
    for tok in SIGNAL_RE.findall(text or ""):
        if CJK_RE.fullmatch(tok):
            if len(tok) < MIN_CJK:
                continue  # 单字不成词
            out.extend(g for g in cjk_ngrams(tok, n) if g not in stop); continue
        low = tok.lower()
        if (tok.isupper() and len(tok) >= 2) or low not in stop: out.append(low)
    return out
