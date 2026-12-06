#!/usr/bin/env python3
"""天气数据源构建器：Open-Meteo 全球天气（免认证）。"""
from __future__ import annotations
import logging, re, urllib.parse
from typing import Any
from engines_base import safe_search, rank_score
from engines_http import http_json as _http_json
logger = logging.getLogger("unified_search.engines")
_GEO_COORD_RE = re.compile(r"-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?")
_GEO_NOISE_RE = re.compile(r"(天气|气温|温度|多少度|预报|怎么样|如何|下雨|降水|雪|晴|阴|" r"今[天日晚]|明[天日晚]|后[天日]|昨[天日]|现在|实时|当前|查询|" r"的|了|呢|吗|\?|？|，|,|。|\s|" r"(?i:\b(?:weather|forecast|temperature)\s+in\b)|" r"(?i:\b(?:weather|forecast|temperature|degrees?)\b))+")
_FORECAST_SPAN_RE = re.compile(r"(?:未来|接下来|今后)?\s*(\d{1,2})\s*天")
_FORECAST_DEFAULT_DAYS = 3
def forecast_span(query: str) -> int:
    """提取预报天数 → forecast_days（1–16）。无跨度词回落默认值。"""
    m = _FORECAST_SPAN_RE.search(query or "")
    if not m: return _FORECAST_DEFAULT_DAYS
    days = int(m.group(1))
    if days <= 0: return _FORECAST_DEFAULT_DAYS
    return min(days, 16)
def geo_core(query: str) -> str:
    """剥掉天气问句的时间/疑问词，留地名；空则回退原查询（不猜）。"""
    raw = (query or "").strip()
    if _GEO_COORD_RE.fullmatch(raw): return raw
    raw = _FORECAST_SPAN_RE.sub(" ", raw).strip(); q = _GEO_NOISE_RE.sub(" ", raw).strip(); return q or raw
_OM_WMO = {0: "晴", 1: "基本晴", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇", 51: "毛毛雨", 53: "小雨", 55: "中雨", 61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨", 71: "小雪", 73: "中雪", 75: "大雪", 77: "霰", 80: "阵雨", 81: "强阵雨", 82: "暴雨", 85: "阵雪", 86: "强阵雪", 95: "雷暴", 96: "雷暴伴冰雹", 99: "强雷暴伴冰雹"}
def _row_url(base_url: str, day: str = "") -> str:
    if not day: return base_url
    sep = "&" if "?" in base_url else "?"; return f"{base_url}{sep}day={day}"
def build_open_meteo_engine(spec: dict[str, Any]) -> Any:
    """Open-Meteo 全球天气（geocoding + current + daily forecast，免认证）。"""
    timeout = spec.get("timeout", 12)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; forecast_days = forecast_span(query); place_q = geo_core(query); lang = "zh" if any("\u4e00" <= c <= "\u9fff" for c in place_q) else "en"
        try:
            geo = _http_json(f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(place_q)}&count=3&language={lang}", to, engine=spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"Open-Meteo geocode 失败: {e}")
            return []
        places = [p for p in (geo.get("results") or [])[:1] if p.get("latitude") is not None and p.get("longitude") is not None]
        if not places: return []
        def _fetch_place(item: tuple[int, dict[str, Any]]):
            _rk9, place = item; lat, lon = place["latitude"], place["longitude"]
            try:
                wx = _http_json(f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}" f"&current_weather=true&forecast_days={forecast_days}" f"&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max" f"&timezone=auto", to, engine=spec.get("_name", ""))
            except Exception:
                return None
            name = place.get("name", ""); country = place.get("country", "")
            base_url = f"https://open-meteo.com/en/docs?latitude={lat}&longitude={lon}"
            rows = []; cw = wx.get("current_weather") or {}; temp = cw.get("temperature"); windspeed = cw.get("windspeed"); wcode = cw.get("weathercode"); wmo = _OM_WMO.get(wcode, f"code{wcode}")
            if temp is not None: rows.append({"title": f"{name} · {country} 当前天气", "url": _row_url(base_url), "snippet": f"当前 {temp}°C · {wmo} · 风速 {windspeed}km/h"[:300], "published_at": (cw.get("time") or "")[:10]})
            daily = wx.get("daily") or {}; times = daily.get("time") or []; tmax = daily.get("temperature_2m_max") or []; tmin = daily.get("temperature_2m_min") or []; precip = daily.get("precipitation_probability_max") or []
            for i, day in enumerate(times):
                if i >= len(tmax) or i >= len(tmin): break
                parts = [f"{tmin[i]}°C~{tmax[i]}°C"]
                if i < len(precip) and precip[i] is not None: parts.append(f"降雨概率 {precip[i]}%")
                rows.append({"title": f"{name} · {country} {day} 预报", "url": _row_url(base_url, day), "snippet": " · ".join(parts)[:300], "published_at": day})
            return (_rk9, rows)
        one = _fetch_place((0, places[0])); finished = [(0, one)] if isinstance(one, tuple) else []
        ordered = sorted((v for _i, v in finished if isinstance(v, tuple)), key=lambda t: t[0])
        results: list[dict[str, Any]] = []
        rank_base = 0
        for _rk, rows in ordered:
            for row in rows: row["source"] = "open_meteo"; row["score"] = rank_score(0.7, rank_base); results.append(row); rank_base += 1
        return results[:max(1, int(n or 1))]
    return _engine
