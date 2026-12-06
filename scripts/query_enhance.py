#!/usr/bin/env python3
"""query_enhance.py — 首轮查询增强（无 LLM）：归一化 + 拆词变体 + 复杂度门控"""
from __future__ import annotations
import re
_FULL_TO_HALF = str.maketrans("，。！？：；（）【】《》“”‘’％＋－", ",.!?:;()[]<>\"\"''%+-")
_FULL_ALNUM = str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ" "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ￥～", "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" "abcdefghijklmnopqrstuvwxyz¥~")
_FULL_SPACE = str.maketrans("\u3000", " ")
_MODEL_SLASH = re.compile(r"(?<=[0-9A-Za-z]\.[0-9])\/")
def normalize_query(query: str) -> str:
    """词形规范化：全角→半角（标点+字母数字）、按「点号版本」拆斜杠、压缩多余空格。"""
    if not query or not isinstance(query, str): return query
    q = query.translate(_FULL_TO_HALF).translate(_FULL_ALNUM).translate(_FULL_SPACE); q = _MODEL_SLASH.sub(" ", q); q = re.sub(r"\s+", " ", q).strip(); return q
def retrieval_variants(query: str, max_n: int = 3) -> list[str]:
    """返回有序检索变体：归一化主词 + 拆连字符型号词 + 概念/同义词。"""
    if not query or not isinstance(query, str): return []
    base = normalize_query(query); out = [base]; split_hyphen = re.sub(r"(?<=[A-Za-z])\-(?=[0-9])", " ", base); split_hyphen = re.sub(r"\s+", " ", split_hyphen).strip()
    if split_hyphen and split_hyphen != base: out.append(split_hyphen)
    concept = _concept_variant(base)
    if concept and concept not in out: out.append(concept)
    seen = set(); uniq = []
    for v in out:
        k = v.strip().lower()
        if k not in seen: seen.add(k); uniq.append(v)
    return uniq[:max_n]
def _concept_variant(base: str) -> str | None:
    try:
        from query_variants import CONCEPT_MAP, ACRONYM_MAP
    except ImportError:
        return None
    ql = base.lower()
    for word, alts in CONCEPT_MAP.items():
        if word in ql and alts:
            target = alts[0]
            if target.lower() == ql: continue
            return re.sub(r"\b" + re.escape(word) + r"\b", target, base, count=1, flags=re.IGNORECASE)
    for word, full in ACRONYM_MAP.items():
        if word in ql: return re.sub(r"\b" + re.escape(word) + r"\b", full, base, count=1, flags=re.IGNORECASE)
    return None
_MULTI_HOP = re.compile(r"对比|比较|区别|差异|为什么|导致|原因|vs|versus|between|compared|" r"impact\s+of|effect\s+of|influence|relationship|影响|关系|关联|如何影响|" r"列举|有哪些|总结|回顾|evolution|timeline|历程|归因|走势|趋势", re.I)
def complexity_gate(query: str, qu=None) -> str:
    """返回查询复杂度：low / medium / high。"""
    if not query or not isinstance(query, str): return "low"
    ql = query.strip(); length = len(ql); multi_hop = bool(_MULTI_HOP.search(ql)); intent_cnt = 0; conf = 0.0; multi_splits = 0
    if qu is not None: intent_cnt = len(getattr(qu, "intents", []) or []); conf = float(getattr(qu, "confidence", 0.0) or 0.0); multi_splits = len(getattr(qu, "multi_intent_splits", []) or [])
    if multi_hop or intent_cnt >= 2 or multi_splits >= 2 or length > 60: return "high"
    if length <= 24 and intent_cnt <= 1 and not multi_hop: return "low"
    if conf >= 0.6 and length <= 30 and not multi_hop: return "low"
    return "medium"
