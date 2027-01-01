#!/usr/bin/env python3
"""output_tokens.py — 交付文本的 token 粗估（让「优化前后」可比）。

只做一件事：把交付正文折成一个 token 量级整数，挂在抓取结果的
`token_estimate` 字段上。它不是计费口径：
  - CJK 字符按 1 字 ≈ 1 token（保守上界，与 cl100k 类分词器实测偏差 ±20%）；
  - 其余字符按 4 字符 ≈ 1 token。
够用来回答「这次改动省了没有」，不能当账单，也不进任何预算闸门。

自明契约：只对成功且有正文的结果产出（幂等）；失败或无正文的结果不产出该字段。
"""
from __future__ import annotations
import re
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")

def estimate_tokens(text: str) -> int:
    """CJK 按 1 字符 ≈ 1 token、其余按 4 字符 ≈ 1 token 折算；空文本为 0。"""
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    return int(cjk + (len(text) - cjk) / 4)

def attach_token_estimate(result: dict) -> dict:
    """给抓取结果补 token_estimate（只补成功且有正文的结果，幂等）。"""
    if isinstance(result, dict) and result.get("success") and result.get("content"):
        result["token_estimate"] = estimate_tokens(str(result["content"]))
    return result
