# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Zero-dependency CJK/Latin tokenization, 64-bit SimHash, and Jaccard primitives."""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache

__all__ = [
    "tokenize_cjk_latin",
    "normalize_title_suffix",
    "simhash64",
    "hamming64",
    "jaccard_similarity",
]

_SITE_SUFFIX_RE = re.compile(
    r"\s*[-_|·—–:：]\s*"
    r"(知乎|知乎专栏|百度百家号|腾讯新闻|网易|新浪|搜狐|头条|简书|CSDN|掘金|"
    r"博客园|oschina|开源中国|bilibili|哔哩哔哩|微信公众号|微信|微博|小红书|"
    r"豆瓣|贴吧|虎嗅|36氪|少数派)"
    r"[\u4e00-\u9fffA-Za-z]{0,6}\s*$"
)


def normalize_title_suffix(title: str) -> str:
    """Strip trailing site attribution suffixes (e.g. 'X - 知乎' -> 'X')."""
    if not title:
        return title
    return _SITE_SUFFIX_RE.sub("", title)


_CJK_OR_ALNUM_RE = re.compile(r"[\u4e00-\u9fff]+|[a-z0-9]+")


def tokenize_cjk_latin(
    text: str,
    *,
    stopwords: frozenset[str] | set[str] | None = None,
    keep_single_cjk: bool = True,
) -> list[str]:
    """Single-pass regex tokenizer: Latin/alnum words + overlapping CJK 2-grams."""
    low = (text or "").lower()
    if not low:
        return []
    stop = stopwords or frozenset()
    tokens: list[str] = []
    for run in _CJK_OR_ALNUM_RE.findall(low):
        if "\u4e00" <= run[0] <= "\u9fff":
            if stop:
                kept = [c for c in run if c not in stop]
                n = len(kept)
                if n == 1:
                    if keep_single_cjk:
                        tokens.append(kept[0])
                elif n >= 2:
                    tokens.extend(kept[i] + kept[i + 1] for i in range(n - 1))
            else:
                n = len(run)
                if n == 1:
                    if keep_single_cjk:
                        tokens.append(run)
                else:
                    tokens.extend(run[i : i + 2] for i in range(n - 1))
        elif not stop or run not in stop:
            tokens.append(run)
    return tokens


@lru_cache(maxsize=2048)
def simhash64(text: str) -> int:
    """Compute a 64-bit SimHash fingerprint (zero external dependencies)."""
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
    """Hamming distance between two 64-bit fingerprints."""
    return (int(a) ^ int(b)).bit_count()


def jaccard_similarity(a: str, b: str) -> float:
    """Set Jaccard similarity in [0.0, 1.0] over unified CJK/Latin tokens."""
    sa = set(tokenize_cjk_latin(a))
    sb = set(tokenize_cjk_latin(b))
    if not sa or not sb:
        return 0.0
    inter = len(sa & sb)
    union = len(sa) + len(sb) - inter
    return inter / union if union else 0.0
