#!/usr/bin/env python3
"""route_lang.py — 语言判定与「按语言选源」策略的唯一实现。"""
from __future__ import annotations
import re, sys
from typing import Any
from config import get_engines, load_config
from engine_families import (engine_langs, engines_demote_for_lang, family_of, lang_allows, lang_hint_from_query)
try:
    from argo_engine_registry import get_registry as _get_registry
except Exception:  # 注册中心不可用时语言选源退化为「无本地子引擎」
    _get_registry = None
_RE_CHINESE = re.compile(r"[一-鿿]")
_RE_KANA = re.compile(r"[\u3040-\u30ff]")
_RE_HANGUL = re.compile(r"[\uac00-\ud7af]")
_RE_COMPARE = re.compile(r"\b(vs|versus)\b|(对比|比较|区别|相比|哪个好)", re.I)
_RE_TECH = re.compile(r"\b(api|python|javascript|typescript|code|react|vue|node|rust|go|" r"golang|docker|kubernetes|linux|git|sql|error|bug|debug|exception|" r"function|class|async|thread|database|algorithm|programming|framework|library)\b|" r"(函数|方法|类|库|框架|报错|调试|编程|代码|开发|技术|源码|架构)", re.I)
_RE_QUESTION = re.compile(r"\b(how|what|why|when|where|which|who)\b|" r"(怎么|什么|为什么|如何|哪里|哪个|谁|多少|几|吗|呢)", re.I)
_RE_DEPTH = re.compile(r"\b(deep|comprehensive|review|survey|research|paper|thesis)\b|" r"(对比分析|深度|全面|详细|深入|系统|完整|综述|研究|探究|详解|论文)", re.I)
_LANG_OVERRIDE_MAP: dict[str, tuple[str, ...]] = {"en": ("用英文", "用英语", "in english", "english version", "english only", "英語で"), "ja": ("用日文", "用日语", "in japanese", "日本語で", "日本语"), "ko": ("用韩文", "用韩语", "in korean", "한국어로"), "zh": ("用中文", "用汉语", "in chinese", "中文版"), "cyrillic": ("用俄语", "用俄文", "in russian", "по-русски")}
def _detect_lang_override(query: str) -> str | None:
    if not query: return None
    ql = query.lower()
    for lang, keys in _LANG_OVERRIDE_MAP.items():
        for key in keys:
            if key in ql: return lang
    return None
def apply_lang_override(features: dict[str, Any], langs: list[str]) -> dict[str, Any]:
    """查询操作符 lang: 覆盖自动检测（2026-10-17 query_operators 契约层）。"""
    valid = [x.strip().lower() for x in (langs or []) if x and x.strip()]
    if not valid: return features
    out = dict(features); out["primary_lang"] = valid[0]; out["effective_lang"] = valid[0]; out["operator_langs"] = valid; return out
def extract_features(query: str) -> dict[str, Any]:
    """提取查询特征向量。"""
    total = len(query); chinese = len(_RE_CHINESE.findall(query)); latin = len(re.findall(r"[A-Za-z]", query)); ratio = chinese / max(total, 1); primary_lang = "mixed"; script = "other"; is_latin = False
    try:
        from lang_detect import detect_language, detect_script
        primary_lang = detect_language(query); script = detect_script(query); is_latin = primary_lang in ("en", "latin")
    except ImportError:
        kana = len(_RE_KANA.findall(query)); hangul = len(_RE_HANGUL.findall(query))
        if kana / max(total, 1) >= 0.15: primary_lang = "ja"; script = "kana"
        elif hangul / max(total, 1) >= 0.15: primary_lang = "ko"; script = "hangul"
        elif ratio > 0.3: primary_lang = "zh"; script = "cjk"
        elif latin / max(total, 1) > 0.5: primary_lang = "en"; script = "latin"; is_latin = True
        else:
            primary_lang = "mixed"; script = "mixed"
    features: dict[str, Any] = {"chinese_ratio": ratio, "english_ratio": latin / max(total, 1), "length": total, "primary_lang": primary_lang, "script": script, "is_latin": is_latin, "lang_override": _detect_lang_override(query), "has_compare": bool(_RE_COMPARE.search(query)), "has_technical": bool(_RE_TECH.search(query)), "has_question": bool(_RE_QUESTION.search(query)), "has_depth_word": bool(_RE_DEPTH.search(query)), "has_geo": False, "has_negation": False, "intents": []}
    try:
        from query_understanding import _understand_cached as understand
        qu = understand(query); features["has_geo"] = bool(qu.geo); features["has_negation"] = bool(qu.exclude_terms); features["intents"] = list(qu.intents)
    except ImportError:
        pass  # query_understanding 不可用，保留默认值
    except Exception as e:
        import logging
        logging.getLogger("unified_search.route").debug(f"查询理解特征跳过: {type(e).__name__}")
    features["effective_lang"] = effective_lang(features, query); return features
def _feature_labels(features: dict[str, Any]) -> str:
    labels = []; cr = features.get("chinese_ratio", 0); primary = features.get("primary_lang")
    if primary and primary not in ("en", "latin", "mixed", "other"): labels.append(_lang_label(primary) or "中文")
    elif cr > 0.6: labels.append("中文")
    elif cr < 0.1: labels.append(_lang_label(features.get("primary_lang")) or "英文")
    for key, name in (("has_technical", "技术向"), ("has_compare", "对比分析"), ("has_depth_word", "深度研究"), ("has_question", "问答型")):
        if features.get(key): labels.append(name)
    return " + ".join(labels) if labels else "通用查询"
def _lang_label(lang: Any) -> str | None:
    if not lang or lang in ("en", "latin", "mixed", "other"): return None
    try:
        from lang_detect import LANG_LABELS
    except ImportError:  # 语言模块不可用：不编造语种名，交给调用方兜底
        return None
    return LANG_LABELS.get(lang)
def _inject_multilingual_backup(engines_combo: list[str], enabled: set[str], features: dict) -> list[str]:
    if effective_lang(features) not in ("ja", "ko"): return engines_combo
    if "anysearch" not in enabled or not engines_combo: return engines_combo
    if "anysearch" in engines_combo:
        if engines_combo.index("anysearch") <= 1: return engines_combo
        engines_combo = [e for e in engines_combo if e != "anysearch"]
    return engines_combo[:1] + ["anysearch"] + engines_combo[1:]
_enabled_local_memo: tuple[float, list[str]] | None = None
def _enabled_local_engines() -> list[str]:
    global _enabled_local_memo
    if _get_registry is None: return []
    try:
        from config import config_stamp, get_engines, load_config
        stamp = config_stamp()
        if _enabled_local_memo is not None and _enabled_local_memo[0] == stamp: return list(_enabled_local_memo[1])
        cfg = load_config(); engines = get_engines(cfg) or {}; fast_local = [e for e, spec in engines.items() if e.startswith("local_") and e != "local_search" and isinstance(spec, dict) and spec.get("enabled", True)]
        if fast_local: _enabled_local_memo = (stamp, fast_local); return list(fast_local)
        res = [e for e in _get_registry().list_local_engines(available_only=False) if isinstance(engines.get(e), dict) and engines[e].get("enabled", True)]; _enabled_local_memo = (stamp, res); return list(res)
    except Exception:
        return []
def _select_language_engines(features: dict | None = None) -> list[str]:
    if _get_registry is None or not features: return []
    primary_lang = features.get("primary_lang", ""); chinese_ratio = features.get("chinese_ratio", 0); sub_engines = _enabled_local_engines()
    if not sub_engines: return []
    lang_override = features.get("lang_override")
    if lang_override:
        if lang_override == "ja": return [e for e in ["local_bing"] if e in sub_engines][:2]
        if lang_override == "ko": return [e for e in ["local_bing"] if e in sub_engines][:2]
        if lang_override == "zh": return [e for e in ["local_bing"] if e in sub_engines]
        return [e for e in ["local_bing"] if e in sub_engines]
    if primary_lang == "ja": return [e for e in ["local_bing"] if e in sub_engines][:2]
    if primary_lang == "ko": return [e for e in ["local_bing"] if e in sub_engines][:2]
    if chinese_ratio > 0.1: return [e for e in ["local_bing"] if e in sub_engines]
    if primary_lang in ("cyrillic", "thai", "arabic", "hebrew", "greek", "devanagari"): return [e for e in ["local_bing"] if e in sub_engines]
    if primary_lang in ("mixed", "other", ""):
        prefer: list[str] = []
        try:
            from lang_pref import prefer_langs
            prefer = prefer_langs(query_lang=primary_lang)
        except ImportError:
            prefer = ["zh", "en"]
        top = prefer[0] if prefer else "en"
        if top == "ja": return [e for e in ["local_bing"] if e in sub_engines]
        if top == "ko": return [e for e in ["local_bing"] if e in sub_engines]
        if top == "zh": return [e for e in ["local_bing"] if e in sub_engines]
        return [e for e in ["local_bing"] if e in sub_engines]
    if features.get("has_depth_word"): return [e for e in ["local_arxiv", "local_semantic_scholar"] if e in sub_engines]
    return []
def _merge_language_engines(engine_list: list[str], features: dict | None, lang_engines: list[str]) -> list[str]:
    if not features: return engine_list
    result = list(engine_list)
    if effective_lang(features) in ("ja", "ko"):
        cn_noise = {"bocha", "byted", "wechat_sogou", "zhihu", "zhihu_global", "baidu_baike"}; result = [e for e in result if e not in cn_noise]
        for eng in lang_engines[:2]:
            if eng not in result: result.append(eng)
        return result
    if any(e.startswith("local_") for e in result): return result
    for eng in lang_engines[:2]:
        if eng not in result: result.append(eng)
    return result
def _add_language_engines(engine_list: list[str], features: dict | None = None) -> list[str]: return _merge_language_engines(engine_list, features, _select_language_engines(features))
_SOCIAL_ZH_GENERAL = ("anysearch", "local_bing")
def _specs_snapshot() -> dict:
    mod = sys.modules.get("engines")
    if mod is None: return {}
    return getattr(mod, "_engine_specs", None) or {}
def _route_specs() -> dict:
    """路由期轻量只读引擎规格表：优先复用已加载的 engines._engine_specs，冷启动回落 config.get_engines()（不导入 engines）。"""
    snap = _specs_snapshot()
    if snap:
        return snap
    try:
        from config import get_engines
        loaded = get_engines()
        return loaded if isinstance(loaded, dict) else {}
    except (ImportError, OSError, ValueError, RuntimeError):
        return {}
def _move_to_tail(combo: list[str], excluded) -> list[str]: excl = set(excluded); keep = [e for e in combo if e not in excl]; tail = [e for e in combo if e in excl]; return keep + tail
def _lang_aware_combo_order(combo: list[str], features: dict | None, domain_name: str | None, enabled: set[str], query: str = "") -> list[str]:
    if not combo or not features: return combo
    zh_ratio = features.get("chinese_ratio") or 0; primary_lang = features.get("primary_lang"); is_zh = primary_lang == "zh" or (primary_lang not in ("ja", "ko") and zh_ratio > 0.15)
    specs = _route_specs()
    if is_zh:
        ordered = _move_to_tail(combo, engines_demote_for_lang(combo, "zh", specs))
        if domain_name == "social":
            for g in _SOCIAL_ZH_GENERAL:
                if g in enabled and g in ordered: ordered = [g] + [e for e in ordered if e != g]; break
        if domain_name == "zhihu_content" and "zhihu_global" in ordered:
            rest = [e for e in ordered if e not in ("zhihu", "zhihu_global")]
            if "zhihu" in ordered: ordered = ["zhihu", "zhihu_global"] + rest
            else:
                ordered = ["zhihu_global"] + rest
    elif primary_lang in ("en", "ja", "ko"): ordered = _move_to_tail(combo, engines_demote_for_lang(combo, primary_lang or "en", specs))
    else:
        ordered = combo
    _lang = _family_lang(features, query)
    if _lang and _lang not in ("zh", "en", "ja", "ko", "mixed", "other"): ordered = _move_to_tail(ordered, engines_demote_for_lang(ordered, _lang, specs))
    return _filter_lang_bound_family(ordered, features, specs, query)
def effective_lang(features: dict | None, query: str = "") -> str:
    """统一的路由、选源与学习器分桶有效语言解析。"""
    feats = features or {}; override = str(feats.get("lang_override") or "").strip().lower()
    if override: return override
    lang = str(feats.get("primary_lang") or "").strip().lower()
    if lang in ("", "en", "latin", "mixed", "other"):
        hint = lang_hint_from_query(query)
        if hint: return hint
        cached = str(feats.get("effective_lang") or "").strip().lower()
        if cached and cached not in ("", "en", "latin", "mixed", "other"): return cached
    return lang
def _family_lang(features: dict | None, query: str = "") -> str: return effective_lang(features, query)
def _filter_lang_bound_family(combo: list[str], features: dict | None, specs: dict[str, dict[str, Any]] | None, query: str = "") -> list[str]:
    if not combo or not features: return combo
    lang = _family_lang(features, query)
    if not lang or lang in ("mixed", "other"): return combo
    keep: list[str] = []
    for eng in combo:
        spec = specs.get(eng); lang_bound = family_of(eng, spec) == "world_news"; lang_exclusive = eng in _LANG_EXCLUSIVE_ENGINES
        if (lang_bound or lang_exclusive) and not lang_allows(eng, lang, spec): continue
        keep.append(eng)
    return keep
_LANG_EXCLUSIVE_ENGINES: frozenset[str] = frozenset({
    "cnii",      # 日本学术总库（ja）：中文/英文查询拿不到任何可用结果
})
_LANG_PREFERRED_ENGINES: dict[str, list[str]] = {"ja": ["local_bing"], "ko": ["local_bing"]}
_LANG_AUX_ENGINES: dict[str, list[str]] = {"ja": ["hatena_bookmark", "qiita"]}
def _lang_must_keep(features: dict | None, enabled: set[str], combo: list[str] | None = None, query: str = "") -> list[str]:
    if not features or not enabled: return []
    lang = _family_lang(features, query)
    if combo and lang:
        bound = [e for e in combo if e in enabled and family_of(e, None) == "world_news" and lang_allows(e, lang, None)]
        if bound: return bound[:1]
    if combo and lang:
        exclusive = [e for e in combo if e in enabled and e in _LANG_EXCLUSIVE_ENGINES and lang_allows(e, lang, None)]
        if exclusive: return exclusive
    preferred = _LANG_PREFERRED_ENGINES.get(lang, [])
    for eng in preferred:
        if eng in enabled: return [eng]
    return []
