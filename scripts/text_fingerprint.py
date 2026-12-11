#!/usr/bin/env python3
"""text_fingerprint.py — 统一零依赖中英文分词、64-bit SimHash 与 Jaccard 指纹原语。"""
from __future__ import annotations

import hashlib
from functools import lru_cache


def tokenize_cjk_latin(text: str) -> list[str]:
    """单遍扫描切分：英文/数字按词切分，连续 CJK 按重叠 2-gram（单字保留）切分。"""
    low = (text or "").lower()
    if not low:
        return []
    tokens: list[str] = []
    pos = 0
    n = len(low)
    while pos < n:
        ch = low[pos]
        if "\u4e00" <= ch <= "\u9fff":
            end = pos + 1
            while end < n and "\u4e00" <= low[end] <= "\u9fff":
                end += 1
            run = low[pos:end]
            if len(run) == 1:
                tokens.append(run)
            else:
                for i in range(len(run) - 1):
                    tokens.append(run[i : i + 2])
            pos = end
        elif ch.isalnum():
            end = pos + 1
            while end < n and low[end].isalnum():
                end += 1
            tokens.append(low[pos:end])
            pos = end
        else:
            pos += 1
    return tokens


@lru_cache(maxsize=2048)
def simhash64(text: str) -> int:
    """计算 64-bit SimHash 指纹（零外部依赖，适合 >=40 字符长文本 O(1) 汉明剪枝）。"""
    tokens = tokenize_cjk_latin(text)
    if not tokens:
        return 0
    weights = [0] * 64
    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(), "little")
        for bit in range(64):
            if (h >> bit) & 1:
                weights[bit] += 1
            else:
                weights[bit] -= 1
    fp = 0
    for bit, w in enumerate(weights):
        if w > 0:
            fp |= 1 << bit
    return fp


def hamming64(a: int, b: int) -> int:
    """两个 64-bit 指纹的汉明距离。"""
    return (int(a) ^ int(b)).bit_count()


def jaccard_similarity(a: str, b: str) -> float:
    """基于统一中英文切分的集合 Jaccard 相似度（[0.0, 1.0]）。"""
    sa = set(tokenize_cjk_latin(a))
    sb = set(tokenize_cjk_latin(b))
    if not sa or not sb:
        return 0.0
    inter = len(sa & sb)
    union = len(sa) + len(sb) - inter
    return inter / union if union else 0.0
