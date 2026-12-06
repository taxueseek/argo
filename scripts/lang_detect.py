#!/usr/bin/env python3
"""lang_detect.py — 查询语言检测（统一多语种判定）"""
from __future__ import annotations
import re
from typing import Any
_RE_HAN = re.compile(r"[\u4e00-\u9fff]")
_RE_KANA = re.compile(r"[\u3040-\u30ff]")          # 平假名 + 片假名
_RE_HANGUL = re.compile(r"[\uac00-\ud7af]")        # 谚文音节
_RE_LATIN = re.compile(r"[A-Za-z]")
_RE_CYRILLIC = re.compile(r"[\u0400-\u04ff]")      # 西里尔（俄/乌/保等）
_RE_THAI = re.compile(r"[\u0e00-\u0e7f]")          # 泰文
_RE_ARABIC = re.compile(r"[\u0600-\u06ff]")        # 阿拉伯
_RE_HEBREW = re.compile(r"[\u0590-\u05ff]")        # 希伯来
_RE_GREEK = re.compile(r"[\u0370-\u03ff]")         # 希腊
_RE_DEVANAGARI = re.compile(r"[\u0900-\u097f]")    # 天城体（印地/梵）
_RE_LATIN_EXT = re.compile(r"[\u00c0-\u024f]")     # 拉丁扩展（é ü ñ 等）
_RE_HAN_RUN = re.compile(r"[\u4e00-\u9fff]+")
_RE_KANA_RUN = re.compile(r"[\u3040-\u30ff]+")
_RE_HANGUL_RUN = re.compile(r"[\uac00-\ud7af]+")
_RE_LATIN_RUN = re.compile(r"[A-Za-z]+")
_RE_CYRILLIC_RUN = re.compile(r"[\u0400-\u04ff]+")
_RE_THAI_RUN = re.compile(r"[\u0e00-\u0e7f]+")
_RE_ARABIC_RUN = re.compile(r"[\u0600-\u06ff]+")
_RE_HEBREW_RUN = re.compile(r"[\u0590-\u05ff]+")
_RE_GREEK_RUN = re.compile(r"[\u0370-\u03ff]+")
_RE_DEVANAGARI_RUN = re.compile(r"[\u0900-\u097f]+")
_RE_LATIN_EXT_RUN = re.compile(r"[\u00c0-\u024f]+")
def _count_run(pat: re.Pattern[str], text: str) -> int: return sum(m.end() - m.start() for m in pat.finditer(text))
LANG_LABELS = {"zh": "中文", "en": "英文", "ja": "日文", "ko": "韩文", "latin": "拉丁语系", "cyrillic": "西里尔语系", "thai": "泰语", "arabic": "阿拉伯语", "hebrew": "希伯来语", "greek": "希腊语", "devanagari": "印地语系", "mixed": "混合", "other": "其他"}
_LANG_TO_SCRIPT: dict[str, str] = {"zh": "cjk", "ja": "kana", "ko": "hangul", "en": "latin", "latin": "latin", "cyrillic": "cyrillic", "thai": "thai", "arabic": "arabic", "hebrew": "hebrew", "greek": "greek", "devanagari": "devanagari", "mixed": "mixed", "other": "other"}
NON_LATIN_LANGS = frozenset({"zh", "ja", "ko", "cyrillic", "thai", "arabic", "hebrew", "greek", "devanagari"})
ENGINE_LANG_PARAM_VALUES: dict[str, dict[str, str]] = {
    "setlang": {  # Bing
        "ja": "ja-JP", "ko": "ko-KR", "en": "en-US", "latin": "en-US",
        "zh": "zh-Hans", "cyrillic": "ru-RU", "thai": "th-TH",
        "arabic": "ar", "hebrew": "he", "greek": "el", "devanagari": "hi",
        "mixed": "en-US", "other": "en-US",
    },
    "mkt": {  # Bing 市场码（比 setlang 更强制结果区域，修复 ja/ko 返回中文站问题）
        "ja": "ja-JP", "ko": "ko-KR", "en": "en-US", "latin": "en-US",
        "zh": "zh-CN", "cyrillic": "ru-RU", "thai": "th-TH",
        "arabic": "ar-SA", "hebrew": "he-IL", "greek": "el-GR", "devanagari": "hi-IN",
        "mixed": "en-US", "other": "en-US",
    },
    "hl": {  # Google
        "ja": "ja", "ko": "ko", "en": "en", "latin": "en",
        "zh": "zh-CN", "cyrillic": "ru", "thai": "th",
        "arabic": "ar", "hebrew": "iw", "greek": "el", "devanagari": "hi",
        "mixed": "en", "other": "en",
    },
    "lang": {  # Yandex
        "ja": "ja", "ko": "ko", "en": "en", "latin": "en", "zh": "zh",
        "cyrillic": "ru", "thai": "th",
        "arabic": "ar", "hebrew": "he", "greek": "el", "devanagari": "hi",
        "mixed": "en", "other": "en",
    },
    "uselang": {  # Wikipedia
        "ja": "ja", "ko": "ko", "en": "en", "latin": "en", "zh": "zh",
        "cyrillic": "ru", "thai": "th",
        "arabic": "ar", "hebrew": "he", "greek": "el", "devanagari": "hi",
        "mixed": "en", "other": "en",
    },
    "region": {  # ddgs -r region（{country}-{lang} 形态）
        "ja": "jp-ja", "ko": "kr-ko", "en": "us-en", "latin": "us-en",
        "zh": "cn-zh", "cyrillic": "ru-ru", "thai": "th-th",
        "arabic": "sa-ar", "hebrew": "il-he", "greek": "gr-el", "devanagari": "in-hi",
        "mixed": "us-en", "other": "us-en",
    },
}
_JA_KANJI_ONLY_SIGNALS = (
    "非同期", "処理", "予報", "検索", "天気", "株式", "映画", "配信",
    "報道", "速報", "転職", "面接", "給料", "応募", "卒業", "受験",
    "大学院", "授業", "講義", "宿題", "就活", "新卒", "口座", "振込",
    "残高", "通帳", "介護", "処方", "発熱", "予定", "営業", "退職",
    "支払", "申告", "円高", "円安", "株価", "参議院", "衆議院", "住民票",
    "印鑑", "免許", "交番", "弁護士", "捜査", "容疑者", "津波", "断水",
    "変電", "給湯", "残業", "有給", "退院", "受診", "処方箋", "薬局",
    "予約", "出張", "帰省", "新幹線", "改札", "切符", "乗車", "納期",
    "発注", "受注", "出荷", "納品", "売上", "仕入", "原価", "在庫",
    "領収書", "請求書", "見積",
    "人工知能", "機械学習", "深層学習", "情報処理", "開発環境", "実行",
    "変数", "関数", "引数", "配列", "例外", "継承", "抽象", "再帰",
)
_JA_SHINJITAI_ONLY = frozenset("亀亜伝価児円処剣剤単厳営団囲図圧塩壊売変奨実寛対専帯帰庁広弾徴応悪戦戸択拠挙挟摂斉斎桟検楽権歓歯気沢浄済渋滝犠獣産畳発糸経継続総縁縄縦繊聡聴臓芸荘薬蛍覚観証読譲賛転軽辺逓遅郷醸鉄鉱鋳関闘険雑顕駅騒験")
_RE_JA_SHINJITAI = re.compile("[" + "".join(sorted(_JA_SHINJITAI_ONLY)) + "]")
def _has_ja_only_kanji(text: str) -> bool: return _RE_JA_SHINJITAI.search(text) is not None
def detect_language(query: str) -> str:
    """返回主语言标签：zh / en / ja / ko / latin / cyrillic / thai / arabic /"""
    if not query or not query.strip(): return "other"
    total_chars = len("".join(query.split()))
    if total_chars == 0: return "other"
    han = _count_run(_RE_HAN_RUN, query); kana = _count_run(_RE_KANA_RUN, query); hangul = _count_run(_RE_HANGUL_RUN, query); latin = _count_run(_RE_LATIN_RUN, query)
    latin_ext = _count_run(_RE_LATIN_EXT_RUN, query); cyrillic = _count_run(_RE_CYRILLIC_RUN, query); thai = _count_run(_RE_THAI_RUN, query); arabic = _count_run(_RE_ARABIC_RUN, query)
    hebrew = _count_run(_RE_HEBREW_RUN, query); greek = _count_run(_RE_GREEK_RUN, query); devanagari = _count_run(_RE_DEVANAGARI_RUN, query)
    if kana / total_chars >= 0.15: return "ja"
    if hangul / total_chars >= 0.15: return "ko"
    if kana and han and han / total_chars >= 0.3:
        return "ja"  # 汉字 + 少量假名（如「東京の天気」）
    if thai / total_chars >= 0.2: return "thai"
    if arabic / total_chars >= 0.2: return "arabic"
    if hebrew / total_chars >= 0.2: return "hebrew"
    if greek / total_chars >= 0.2: return "greek"
    if devanagari / total_chars >= 0.2: return "devanagari"
    if cyrillic / total_chars >= 0.2: return "cyrillic"
    if han and (_has_ja_only_kanji(query) or any(w in query for w in _JA_KANJI_ONLY_SIGNALS)): return "ja"
    if han / total_chars >= 0.3: return "zh"
    if han and latin: return "mixed"
    if (latin + latin_ext) / total_chars >= 0.5:
        if latin_ext / total_chars >= 0.08: return "latin"
        return "en" if latin else "latin"
    return "other"
def detect_script(query: str) -> str:
    """返回书写系统类别，与 detect_language 同源映射。"""
    return _LANG_TO_SCRIPT.get(detect_language(query), "other")
def is_non_latin_lang(lang: str) -> bool:
    """主语言是否为非拉丁书写系统（需要跨语言回退/语言引擎补充）。"""
    return lang in NON_LATIN_LANGS
def engine_lang_param(param: str, query: str, preferred_lang: str = "") -> str:
    """按查询主语言返回引擎语言参数取值；无法判定或无映射时返回空串。"""
    table = ENGINE_LANG_PARAM_VALUES.get(param)
    if not table: return ""
    lang = detect_language(query)
    if preferred_lang and lang in ("mixed", "other"):
        if preferred_lang in table: return table[preferred_lang]
    return table.get(lang, "")
def language_features(query: str) -> dict[str, Any]:
    """返回与 route.extract_features 兼容的语言特征字段。"""
    if not query: query = ""
    total = max(len(query), 1); chinese = len(_RE_HAN.findall(query)); latin = len(_RE_LATIN.findall(query)) + len(_RE_LATIN_EXT.findall(query)); primary_lang = detect_language(query); script = _LANG_TO_SCRIPT.get(primary_lang, "other")
    return {"primary_lang": primary_lang, "script": script, "is_latin": primary_lang in ("en", "latin"), "chinese_ratio": round(chinese / total, 4), "english_ratio": round(latin / total, 4), "length": total}
