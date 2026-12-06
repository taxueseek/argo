#!/usr/bin/env python3
"""result_lang.py — 结果侧语言判定与噪声识别（语言能力的第一性机制）。"""
from __future__ import annotations
import re
from typing import Any
_RANGES = (("han",       r"[\u4e00-\u9fff\u3400-\u4dbf]"), ("kana",      r"[\u3040-\u309f\u30a0-\u30ff]"), ("hangul",    r"[\uac00-\ud7af\u1100-\u11ff]"), ("cyrillic",  r"[\u0400-\u04ff]"), ("arabic",    r"[\u0600-\u06ff\u0750-\u077f]"), ("hebrew",    r"[\u0590-\u05ff]"), ("greek",     r"[\u0370-\u03ff]"), ("thai",      r"[\u0e00-\u0e7f]"), ("devanagari", r"[\u0900-\u097f]"), ("latin",     r"[A-Za-z\u00c0-\u024f]"))
_COMPILED = [(name, re.compile(pat)) for name, pat in _RANGES]
_SCRIPT_TO_LANG = {
    "kana": "ja",       # 含假名必是日语
    "hangul": "ko",     # 含谚文必是韩语
    "cyrillic": "ru",   # 语系级（俄/乌/保共用西里尔）
    "arabic": "ar",
    "hebrew": "he",
    "greek": "el",
    "thai": "th",
    "devanagari": "hi",
}
_SAMPLE_ITEMS = 5
NOISE_RELEVANCE = 0.2      # 相关度低于此 + 语言不符 → 噪声
OK_RELEVANCE = 0.5         # 相关度高于此 → 直接判 ok
def script_profile(text: str) -> dict[str, float]:
    """返回文本的书写系统构成比例（确定性，非概率）。"""
    if not text: return {}
    total = len([c for c in text if not c.isspace()])
    if total == 0: return {}
    counts: dict[str, int] = {}
    for name, rx in _COMPILED:
        n = len(rx.findall(text))
        if n: counts[name] = n
    return {k: round(v / total, 3) for k, v in counts.items()}
def detect_result_lang(text: str) -> str:
    """判定文本语言（确定性判据优先，不确定时如实返回语系级标签）。"""
    prof = script_profile(text)
    if not prof: return "other"
    for script, lang in _SCRIPT_TO_LANG.items():
        if prof.get(script, 0) >= 0.1: return lang
    han = prof.get("han", 0); latin = prof.get("latin", 0)
    if han >= 0.3:
        if _has_japanese_kanji(text): return "ja"
        return "zh"
    if latin >= 0.5: return _latin_subtype(text)
    if han and latin: return "mixed"
    return "other"
_JA_SHINJITAI = frozenset("動報圓學國經濟實會體樂醫藥藝廣齒圖團營覺觀權嚴驗邊賣讀續斷歸歳" "發變驛鐵價劍戰戲戶掛採擴據擔敎廳氣淨獵獸現畫盡硏碎祕莊藏虛號觸" "訓設證評譯護譽豐貨費資質贊贈轉輕載農遲遺鄕醫釋鍾鎖陸險雜靈靜響" "頁順預領頭題顏願類顯風飛餘飯館駐驚骨髮鬧鬥魚鳥麗黃點黨齊龍龜")
_JA_MARKERS = ("の", "・", "､")
def _has_japanese_kanji(text: str) -> bool:
    if any(m in text for m in _JA_MARKERS): return True
    hits = sum(1 for c in text if c in _JA_SHINJITAI); han_count = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    if hits >= 2: return True
    return han_count > 0 and hits / han_count >= 0.15
_LATIN_STOPWORDS = {
    "de": ("der", "die", "und", "ist", "nicht", "ein", "eine", "mit", "für", "auf"),
    "fr": ("le", "la", "les", "est", "une", "pour", "avec", "dans", "sur", "des"),
    "es": ("el", "la", "los", "es", "una", "para", "con", "por", "que", "del"),
    "pt": ("o", "a", "os", "as", "é", "uma", "para", "com", "por", "do"),
    "it": ("il", "la", "è", "una", "per", "con", "che", "del", "sono", "non"),
    "nl": ("de", "het", "een", "van", "is", "niet", "met", "voor", "op", "dat"),
    "en": ("the", "and", "is", "of", "to", "in", "for", "with", "that", "on"),
}
def _latin_subtype(text: str) -> str:
    words = set(re.findall(r"[a-zà-ÿ]+", text.lower()))
    if not words: return "latin"
    scores = {lang: sum(1 for w in sw if w in words) for lang, sw in _LATIN_STOPWORDS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] >= 2 else "latin"
def relevance(query: str, item: dict[str, Any]) -> float:
    """查询词元在结果中的命中率（0~1）。"""
    blob = ((item.get("title") or "") + " " + (item.get("snippet") or "")).lower()
    if not blob.strip(): return 0.0
    toks = [t for t in re.findall(r"[a-z]{3,}", query.lower())]
    if toks: return sum(1 for t in toks if t in blob) / len(toks)
    cjk = re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]{2,}", query)
    if cjk: return sum(1 for c in cjk if c in blob) / len(cjk)
    han = re.findall(r"[\uac00-\ud7af]{2,}", query)
    if han: return sum(1 for c in han if c in blob) / len(han)
    words = [w for w in re.split(r"\s+", query) if len(w) >= 3]
    if words: return sum(1 for w in words if w in blob) / len(words)
    return 0.0
def assess_results(query: str, results: list[dict[str, Any]], *, expected_lang: str | None = None, sample: int = _SAMPLE_ITEMS) -> dict[str, Any]:
    """评估一组结果：主语言、语言匹配、相关度、噪声判定。"""
    if not results: return {"lang": None, "lang_profile": {}, "lang_match": None, "relevance": 0.0, "verdict": "empty", "sampled": 0, "reasons": ["no results"]}
    head = results[:sample]
    blob = " ".join(((r.get("title") or "") + " " + (r.get("snippet") or "")) for r in head); lang = detect_result_lang(blob); prof = script_profile(blob); rels = [relevance(query, r) for r in head]
    avg_rel = round(sum(rels) / len(rels), 3) if rels else 0.0
    reasons: list[str] = []
    lang_match: bool | None = None
    if expected_lang:
        lang_match = _lang_compatible(lang, expected_lang)
        if not lang_match: reasons.append(f"结果语言 {lang} != 期望 {expected_lang}")
    if avg_rel >= OK_RELEVANCE: verdict = "ok"
    elif avg_rel < NOISE_RELEVANCE:
        verdict = "noise"
        if lang_match is False: reasons.append("语言不符且相关度低 → 噪声")
        else:
            reasons.append("语言相符但相关度极低 → 引擎未按查询检索（静默降级）")
    else:
        verdict = "low"; reasons.append("相关度偏低")
    return {"lang": lang, "lang_profile": prof, "lang_match": lang_match, "relevance": avg_rel, "verdict": verdict, "sampled": len(head), "reasons": reasons}
_SCRIPT_FAMILY = {"latin": {"en", "de", "fr", "es", "pt", "it", "nl", "pl", "tr", "vi", "latin"}, "cyrillic": {"ru", "uk", "bg", "cyrillic"}}
def _family_of(lang: str) -> str | None:
    for fam, members in _SCRIPT_FAMILY.items():
        if lang in members: return fam
    return None
def _lang_compatible(actual: str, expected: str) -> bool:
    if not actual or not expected: return False
    if actual == expected: return True
    fa, fe = _family_of(actual), _family_of(expected); return fa is not None and fa == fe
