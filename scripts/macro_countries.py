#!/usr/bin/env python3
"""macro_countries.py — 宏观域的「国家词」判定与国名/代码表。"""
from __future__ import annotations
import re
__all__ = ["WORLDBANK_COUNTRIES", "match_country", "is_foreign_macro_query"]
WORLDBANK_COUNTRIES: dict[str, str] = {
    "中国": "CHN", "china": "CHN", "美国": "USA", "usa": "USA", "us": "USA",
    "united states": "USA", "america": "USA", "日本": "JPN", "japan": "JPN",
    "德国": "DEU", "germany": "DEU", "英国": "GBR", "uk": "GBR",
    "united kingdom": "GBR", "britain": "GBR", "法国": "FRA", "france": "FRA",
    "印度": "IND", "india": "IND", "巴西": "BRA", "brazil": "BRA",
    "俄罗斯": "RUS", "russia": "RUS", "韩国": "KOR", "korea": "KOR",
    "south korea": "KOR", "加拿大": "CAN", "canada": "CAN",
    "澳大利亚": "AUS", "australia": "AUS", "意大利": "ITA", "italy": "ITA",
    "西班牙": "ESP", "spain": "ESP", "世界": "WLD", "world": "WLD",
    "global": "WLD", "欧元区": "EMU", "eurozone": "EMU", "香港": "HKG",
    "hong kong": "HKG", "台湾": "TWN", "taiwan": "TWN", "新加坡": "SGP",
    "singapore": "SGP",
}
def match_country(query: str, mapping: dict[str, str]) -> str:
    """大小写不敏感国家匹配（中文原名 + 英文别名）。"""
    low = query.lower()
    for name, code in mapping.items():
        if name in query and (not name.isascii() or len(name) > 3): return code
        if name.isascii():
            if len(name) <= 3:
                if re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", low): return code
            elif name in low: return code
    return ""
_NON_US_COUNTRIES: dict[str, str] = {name: code for name, code in WORLDBANK_COUNTRIES.items() if code != "USA"}
_US_COUNTRIES: dict[str, str] = {name: code for name, code in WORLDBANK_COUNTRIES.items() if code == "USA"}
def is_foreign_macro_query(query: str) -> bool:
    """查询是否明确指向非美国国家/地区。"""
    q = query or ""
    if (not match_country(q, _US_COUNTRIES) and any(term in q for term in ("国家统计局", "统计局", "国内", "我国"))): return True
    return bool(match_country(query, _NON_US_COUNTRIES))
