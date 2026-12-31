#!/usr/bin/env python3
"""result_lang.py — 结果侧语言判定与噪声识别（语言能力的第一性机制）。"""
from __future__ import annotations
import re
from typing import Any
from query_signals import cjk_term_hit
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
# 查询词元的加权口径：区分「题眼词」与「年份/泛词」。
# 背景（2026-12-19 实测）：查询 "DeepSeek-AI arXiv 2026" 的词元里
# deepseek/ai/arxiv 才是判别信号，2026 是泛词。旧实现纯子串命中率下
# 一个题眼都没命中的竞赛论文标题（"Second MOASEI Competition ... 2026"）
# 与真论文同为低分，一组 10 条全噪声却能以 avg 恰过 0.2 逃过噪声门。
# - 长词元（>=6）与专名（含数字的复合词，如 arxiv 含 x 的短词不算）权重 2，
#   年份类纯数字词元权重 0.25，其余 1；
# - 查询还含内容词元时，只命中年份泛词不算相关（见 relevance）。
# 词元切分按书写系统分段（2026-12-31 外部反馈 #100）：
# - `医保2026` / `AI医保` / `PD-1医保` 里的中文与拉丁/数字各自成段，否则整段
#   并成一个词元，页面里的中文或拉丁片段都命不中；
# - 字符类取自模块顶部 `_RANGES`（书写系统唯一真源）：西里尔/阿拉伯/希伯来/希腊/
#   天城文/泰文与拉丁一样按段切。此前只认拉丁+数字+CJK，查询里只要带了年份或拉丁，
#   其他文字的题眼词就整个消失、只剩年份词元，「年份泛词」规则随之失效；
# - 段的最小长度按书写系统定：CJK/假名/谚文 2 字即成词（`医保`、`集采` 是真词，
#   回到 v2.28.0 的 `[...CJK]{2,}` 口径），其余文字（含拉丁/数字）仍要 3 字
#   （`ai`、`pd` 这类双字母片段不是判别信号）。
def _range_union(names: set[str]) -> str:
    """`_RANGES` 里指定书写系统的字符类拼成一个方括号类（不抄第二份码位范围）。"""
    return "".join(pat[1:-1] for name, pat in _RANGES if name in names)
_CJK_CLASS = _range_union({"han", "kana", "hangul"})
_WORD_CLASS = _range_union({name for name, _ in _RANGES} - {"han", "kana", "hangul"}) + "0-9"
_QUERY_RUN_RE = re.compile(rf"[{_CJK_CLASS}]+|[{_WORD_CLASS}]+")
_CJK_RUN_RE = re.compile(rf"[{_CJK_CLASS}]+")
def script_segments(text: str) -> list[str]:
    """按书写系统切段（转小写）：CJK 段与其余文字段各自成段（查询切分唯一真源）。"""
    return _QUERY_RUN_RE.findall((text or "").lower())
def is_cjk_segment(tok: str) -> bool:
    """段是否 CJK/假名/谚文（切分已保证段内同书写系统）。"""
    return bool(_CJK_RUN_RE.fullmatch(tok))
_YEAR_TOKEN = re.compile(r"^(19|20)\d{2}$")
def _min_token_len(tok: str) -> int:
    """词元成词的最小长度：CJK/假名/谚文 2 字，其余文字（含拉丁/数字）3 字。"""
    return 2 if _CJK_RUN_RE.fullmatch(tok) else 3
def _query_tokens(query: str) -> list[tuple[str, float]]:
    """提取查询词元与权重：长词/复合专名权重 2，年份词 0.25，其余 1。"""
    seen: list[tuple[str, float]] = []
    used: set[str] = set()
    segments = script_segments(query)
    for idx, raw_tok in enumerate(segments):
        # 四位年份后紧贴的量词不并入主题词（「2026年新能源汽车」→ 词元「新能源汽车」）：
        # 正文常省略年份量词，把它留在词项里会让整条查询永远对不上；「年度/年份/年化/年代」是词根，不剥。
        tok = raw_tok
        if idx and len(raw_tok) > 2 and raw_tok[0] == "年" and raw_tok[1] not in "度份化代" and re.fullmatch(r"\d{4}", segments[idx - 1]):
            tok = raw_tok[1:]
        if len(tok) < _min_token_len(tok) or tok in used: continue
        used.add(tok)
        if _YEAR_TOKEN.match(tok): w = 0.25
        elif len(tok) >= 6 or (any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok)): w = 2.0
        else: w = 1.0
        seen.append((tok, w))
    return seen
def _token_hit(tok: str, blob: str) -> bool:
    """词元在结果文本里是否算命中：CJK 段按单词命中口径（cjk_term_hit），其余按子串。"""
    if not is_cjk_segment(tok):
        return tok in blob
    return cjk_term_hit(tok, blob)
def relevance(query: str, item: dict[str, Any]) -> float:
    """查询词元在结果中的加权命中率（0~1）。

    年份词是泛词：查询还含内容词元、却一个内容词元都没命中时，只命中年份的
    页面不算相关（返回 0）——否则「医保 2026」会让只含 `2026` 的无关页拿正分。
    查询本身只有年份词时照常按覆盖率计分。
    """
    blob = ((item.get("title") or "") + " " + (item.get("snippet") or "")).lower()
    if not blob.strip(): return 0.0
    toks = _query_tokens(query)
    if not toks:
        words = [w for w in re.split(r"\s+", query) if len(w) >= 3]
        if words: return sum(1 for w in words if w in blob) / len(words)
        return 0.0
    content_toks = [t for t, _ in toks if not _YEAR_TOKEN.match(t)]
    if content_toks and not any(_token_hit(t, blob) for t in content_toks): return 0.0
    tot = sum(w for _, w in toks)
    return sum(w for t, w in toks if _token_hit(t, blob)) / tot if tot else 0.0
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
    low_frac = (sum(1 for x in rels if x < NOISE_RELEVANCE) / len(rels)) if rels else 0.0
    if avg_rel >= OK_RELEVANCE and low_frac < 0.5: verdict = "ok"
    elif avg_rel < NOISE_RELEVANCE or (avg_rel < OK_RELEVANCE and low_frac >= 0.6):
        verdict = "noise"
        if lang_match is False: reasons.append("语言不符且相关度低 → 噪声")
        else:
            reasons.append("语言相符但相关度极低 → 引擎未按查询检索（静默降级）")
        if low_frac >= 0.6: reasons.append(f"抽样中 {round(low_frac * 100)}% 条目相关度 < {NOISE_RELEVANCE}")
    else:
        verdict = "low"; reasons.append("相关度偏低")
    return {"lang": lang, "lang_profile": prof, "lang_match": lang_match, "relevance": avg_rel, "low_frac": round(low_frac, 3), "verdict": verdict, "sampled": len(head), "reasons": reasons}
_SCRIPT_FAMILY = {"latin": {"en", "de", "fr", "es", "pt", "it", "nl", "pl", "tr", "vi", "latin"}, "cyrillic": {"ru", "uk", "bg", "cyrillic"}}
def _family_of(lang: str) -> str | None:
    for fam, members in _SCRIPT_FAMILY.items():
        if lang in members: return fam
    return None
def _lang_compatible(actual: str, expected: str) -> bool:
    if not actual or not expected: return False
    if actual == expected: return True
    fa, fe = _family_of(actual), _family_of(expected); return fa is not None and fa == fe
