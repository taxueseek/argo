#!/usr/bin/env python3
"""lang_capability.py — 语言能力画像：让路由按「引擎在某语言下真的行」来选。"""
from __future__ import annotations
import json
import time
from pathlib import Path
from typing import Any
_PROFILE_PATH = Path(__file__).resolve().parent.parent / "data" / "lang_matrix" / "lang_capability.json"
MAX_AGE_S = 30 * 24 * 3600
BOOST_GOOD = 1.15      # 实测该语言下良好 → 提权
PENALTY_NOISE = 0.85   # 实测该语言下噪声 → 降权
NEUTRAL = 1.0          # 无数据 → 不动
_cache: dict[str, Any] = {}

def _load() -> dict[str, Any] | None:
    """读能力画像（带进程内缓存）。缺失/损坏/过期返回 None。"""
    if "profile" in _cache:
        return _cache["profile"]
    profile = None
    try:
        st = _PROFILE_PATH.stat()
        if time.time() - st.st_mtime <= MAX_AGE_S:
            data = json.loads(_PROFILE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                profile = data
    except Exception:
        profile = None
    _cache["profile"] = profile; return profile

def available() -> bool:
    """画像是否可用。False 时调用方应完全按原行为处理。"""
    return _load() is not None

def engines_for_lang(lang: str) -> set[str]:
    """该语言下实测良好的引擎集合（画像缺失时返回空集）。"""
    p = _load()
    if not p:
        return set()
    langs = p.get("lang_engines") or {}; members = _expand_lang(lang)
    out: set[str] = set()
    for m in members:
        for e in (langs.get(m) or []):
            out.add(e)
    return out

def noise_engines_for_lang(lang: str) -> set[str]:
    """该语言下实测为噪声的引擎（用于降权）。"""
    p = _load()
    if not p:
        return set()
    per_lang = ((p.get("summary") or {}).get("per_lang")) or {}; members = _expand_lang(lang)
    out: set[str] = set()
    for m in members:
        for e in (per_lang.get(m, {}).get("noise_engines") or []):
            out.add(e)
    return out
_FAMILY = {
    "latin": ("en", "de", "fr", "es", "pt", "it", "nl", "pl", "tr", "vi"),
    "cyrillic": ("ru",),
}

def _expand_lang(lang: str) -> tuple[str, ...]:
    """**仅当输入是语系标签**时展开为具体语种成员；具体语种原样返回。"""
    if not lang:
        return ()
    if lang in _FAMILY:
        return _FAMILY[lang]
    return (lang,)

def score_adjust(engine: str, lang: str) -> float:
    """返回该引擎在该语言下的权重系数（1.0 表示不调整）。"""
    if not engine or not lang:
        return NEUTRAL
    p = _load()
    if not p:
        return NEUTRAL
    if engine in engines_for_lang(lang):
        return BOOST_GOOD
    if engine in noise_engines_for_lang(lang):
        return PENALTY_NOISE
    return NEUTRAL

def reload() -> None:
    """清空缓存（测试与画像更新后调用）。"""
    _cache.pop("profile", None)
