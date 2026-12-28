#!/usr/bin/env python3
"""天气数据源构建器：Open-Meteo 全球天气（免认证）。"""
from __future__ import annotations
import logging, re, threading, time, urllib.parse
from typing import Any
from engines_base import safe_search, rank_score
from engines_http import http_json as _http_json
logger = logging.getLogger("unified_search.engines")
_GEOCODE_CACHE: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
_GEOCODE_LOCK = threading.Lock()
_GEOCODE_TTL_S = 86400.0
_GEOCODE_MAX = 256


def _cached_geocode(place_q: str, lang: str, timeout: float, engine: str, count: int = 3) -> list[dict[str, Any]]:
    """城市地理编码进程内缓存（24h TTL / 256 槽 LRU），把高频天气查询从 2 跳减为 1 跳。"""
    key = (place_q.strip().lower(), lang, id(_http_json))
    now = time.monotonic()
    with _GEOCODE_LOCK:
        hit = _GEOCODE_CACHE.get(key)
        if hit is not None and (now - hit[0]) < _GEOCODE_TTL_S:
            # 刷新 LRU 顺序
            _GEOCODE_CACHE.pop(key, None)
            _GEOCODE_CACHE[key] = hit
            return hit[1]
    geo = _http_json(
        f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(place_q)}&count={count}&language={lang}",
        timeout,
        engine=engine,
    )
    places = [p for p in (geo.get("results") or [])[:1] if p.get("latitude") is not None and p.get("longitude") is not None]
    with _GEOCODE_LOCK:
        _GEOCODE_CACHE.pop(key, None)
        _GEOCODE_CACHE[key] = (now, places)
        while len(_GEOCODE_CACHE) > _GEOCODE_MAX:
            _GEOCODE_CACHE.pop(next(iter(_GEOCODE_CACHE)), None)
    return places


def _has_explicit_place(query: str) -> bool:
    """判断天气问句是否包含地名或坐标；纯泛问（如「今日天气如何」）无地名，避免白发 geocode 阻塞 2.5s。"""
    raw = (query or "").strip()
    if not raw:
        return False
    if _GEO_COORD_RE.fullmatch(raw):
        return True
    stripped = _GEO_NOISE_RE.sub(" ", _FORECAST_SPAN_RE.sub(" ", raw)).strip()
    return bool(stripped)
_GEO_COORD_RE = re.compile(r"-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?")
_GEO_NOISE_RE = re.compile(r"(天气|气温|温度|多少度|预报|怎么样|如何|下雨|降水|雪|晴|阴|" r"今[天日晚]|明[天日晚]|后[天日]|昨[天日]|现在|实时|当前|查询|" r"的|了|呢|吗|\?|？|，|,|。|\s|" r"(?i:\b(?:weather|forecast|temperature)\s+in\b)|" r"(?i:\b(?:weather|forecast|temperature|degrees?)\b)|" r"(?i:\b(?:cuaca|prakiraan|hari\s+ini|besok|sekarang)\b)|" r"(?:อากาศ|พยากรณ์|อุณหภูมิ|วันนี้|พรุ่งนี้)|" r"(?i:\b(?:thời\s+tiết|hôm\s+nay|ngày\s+mai)\b))+")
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
_AQ_WORD_RE = re.compile(
    r"(?i)(空气质量|空气污染|污染指数|pm\s*2\s*\.?\s*5|pm\s*10|"
    r"\baqi\b|air\s*quality|"
    r"怎么样|如何|现在|今天|实时|当前|查询|的|了|呢|吗|[?？，,。])"
)
def aq_place(query: str) -> str:
    """剥掉空气质量问句，留地名。坐标原样返回。"""
    raw = (query or "").strip()
    if _GEO_COORD_RE.fullmatch(raw): return raw
    cleaned = re.sub(r"\s+", " ", _AQ_WORD_RE.sub(" ", raw)).strip()
    return geo_core(cleaned or raw)
def _fmt_measure(value: Any, digits: int) -> str | None:
    if value is None: return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if digits == 0: return str(int(round(number)))
    return f"{number:.{digits}f}"
def build_open_meteo_aq_engine(spec: dict[str, Any]) -> Any:
    """Open-Meteo 空气质量（地理编码 + 当前 PM2.5 / PM10 / 美欧 AQI）。"""
    timeout = spec.get("timeout", 12); name = spec.get("_name", "open_meteo_aq")
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; place_q = aq_place(query)
        if not place_q: return []
        if _GEO_COORD_RE.fullmatch(place_q):
            lat_s, lon_s = [part.strip() for part in place_q.split(",", 1)]
            label, country, lat, lon = place_q, "", lat_s, lon_s
        else:
            lang = _geocode_lang_for(place_q)
            try:
                places = _cached_geocode(place_q, lang, to, engine=name, count=1)
            except Exception as exc:
                logger.warning(f"Open-Meteo 空气质量地理编码失败: {exc}")
                return []
            if not places: return []
            place = places[0]; lat, lon = place["latitude"], place["longitude"]
            label, country = place.get("name") or place_q, place.get("country") or ""
        try:
            data = _http_json(f"https://air-quality-api.open-meteo.com/v1/air-quality?latitude={lat}&longitude={lon}&current=pm2_5,pm10,us_aqi,european_aqi&timezone=auto", to, engine=name)
        except Exception as exc:
            logger.warning(f"Open-Meteo 空气质量失败: {exc}")
            return []
        cur = data.get("current") or {}; parts = []
        pm25, pm10 = _fmt_measure(cur.get("pm2_5"), 1), _fmt_measure(cur.get("pm10"), 1)
        us_aqi, eu_aqi = _fmt_measure(cur.get("us_aqi"), 0), _fmt_measure(cur.get("european_aqi"), 0)
        if pm25: parts.append(f"PM2.5 {pm25} µg/m³")
        if pm10: parts.append(f"PM10 {pm10} µg/m³")
        if us_aqi: parts.append(f"美国 AQI {us_aqi}")
        if eu_aqi: parts.append(f"欧洲 AQI {eu_aqi}")
        if not parts: return []
        where = f"{label} · {country}".strip(" ·")
        return [{"title": f"{where} 空气质量", "url": f"https://open-meteo.com/en/docs/air-quality-api?latitude={lat}&longitude={lon}", "snippet": " · ".join(parts)[:300], "published_at": str(cur.get("time") or "")[:10], "source": "open_meteo_aq", "score": rank_score(0.7, 0)}][:max(1, int(n or 1))]
    return _engine
def _geocode_lang_for(place_q: str) -> str:
    """按地名词形选地理编码语言：泰语地名只认 th 语言包（实测 zh/en 查「กรุงเทพ」恒空，
    th 命中「กรุงเทพมหานคร」；印尼语地名 zh/en 均可）。其余回落 zh/en 既有口径。"""
    if any("\u0e00" <= c <= "\u0e7f" for c in place_q or ""):
        return "th"
    return "zh" if any("\u4e00" <= c <= "\u9fff" for c in place_q or "") else "en"
def build_open_meteo_engine(spec: dict[str, Any]) -> Any:
    """Open-Meteo 全球天气（geocoding + current + daily forecast，免认证）。"""
    timeout = spec.get("timeout", 12)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        if not _has_explicit_place(query):
            return []
        to = _timeout or timeout; forecast_days = forecast_span(query); place_q = geo_core(query); lang = _geocode_lang_for(place_q)
        if _GEO_COORD_RE.fullmatch(place_q):
            lat_s, lon_s = [part.strip() for part in place_q.split(",", 1)]
            places = [{"latitude": lat_s, "longitude": lon_s, "name": place_q, "country": ""}]
        else:
            try:
                places = _cached_geocode(place_q, lang, to, engine=spec.get("_name", ""), count=3)
            except Exception as e:
                logger.warning(f"Open-Meteo geocode 失败: {e}")
                return []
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
