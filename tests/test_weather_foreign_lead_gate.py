#!/usr/bin/env python3
"""test_weather_foreign_lead_gate.py — 外语天气查询领队与地名抽取门（离线）。

背景（2026-12-22 实测）：泰语「อากาศ กรุงเทพ」路由到 weather_query 却由中文源
byted 领队（[byted, weather, weather_cn] 无全球源 open_meteo），交付层回落网页
噪声；印尼语裸「cuaca Jakarta hari ini」只有「prakiraan cuaca」双词形，整串落
general_search；且 byted 的零交集多条网页行在 min_results=1 下触发早停、把领队
open_meteo 取消掉。

本门钉住：
- 非中文天气查询由 open_meteo 领队，中文查询顺序不变；
- 裸 cuaca 进 weather_query；量词义项（temperature/forecast）不被误吞（与
  test_weather_semantic_split 互补，此处只验路由面）；
- geo_core/wx 地名抽取剥掉泰/印尼/越天气噪声词，留地名；
- open_meteo 泰语地名走 th 地理编码语言（zh/en 查泰语地名恒空，实测）；
- 多条零交集网页行在 min_results 判据下拒停（早停守卫），结构化单条放行。

回退验证：把 route_policy 天气领队规则、config 裸 cuaca 条目、geo 噪声正则与
query_signals 覆盖判据分别还原，本文件对应组必红。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from engines_builders_weather import _geocode_lang_for, geo_core  # noqa: E402
from query_signals import results_sufficient  # noqa: E402
from route import route_query  # noqa: E402
from wx import _parse_location  # noqa: E402


def _combo(q: str):
    r = route_query(q, mode="auto", depth="fast", context="search")
    return r.get("domain"), list(r.get("engines_combo") or [])


def test_foreign_weather_led_by_open_meteo():
    for q in ["อากาศ กรุงเทพ", "weather in bangkok", "thời tiết Hà Nội", "พยากรณ์อากาศกรุงเทพ"]:
        dom, combo = _combo(q)
        assert dom == "weather_query", (q, dom, combo)
        assert combo and combo[0] == "open_meteo", (q, combo)


def test_indonesian_bare_cuaca_routes_to_weather():
    dom, combo = _combo("cuaca Jakarta hari ini")
    assert dom == "weather_query"
    assert combo and combo[0] == "open_meteo"


def test_chinese_weather_order_unchanged():
    dom, combo = _combo("北京今天天气怎么样")
    assert dom == "weather_query"
    assert combo and combo[0] == "open_meteo"  # 中文既有前置，不被本规则改序


def test_measure_senses_not_swallowed_by_weather_lead_rule():
    for q in ["room temperature ionic conductivity", "sales forecast q4"]:
        dom, _combo_list = _combo(q)
        assert dom != "weather_query", (q, dom)


def test_geo_core_strips_foreign_weather_noise():
    assert geo_core("อากาศ กรุงเทพ") == "กรุงเทพ"
    assert geo_core("cuaca Jakarta hari ini") == "Jakarta"
    assert geo_core("weather in bangkok") == "bangkok"
    assert geo_core("พยากรณ์อากาศกรุงเทพ") == "กรุงเทพ"
    assert geo_core("北京天气") == "北京"
    assert _parse_location(["อากาศ กรุงเทพ"]) == "กรุงเทพ"
    assert _parse_location(["cuaca Jakarta hari ini"]) == "Jakarta"


def test_geocode_lang_for_thai_place():
    assert _geocode_lang_for("กรุงเทพมหานคร") == "th"
    assert _geocode_lang_for("Jakarta") == "en"
    assert _geocode_lang_for("北京") == "zh"


def test_multi_row_zero_overlap_rejected_for_early_stop():
    # 泰语查询 + 3 条英文网页行（零泰语词交集）：计数达标也须拒停（继续等领队）。
    garbage = [
        {"title": "Bangkok weather forecast, national weather forecast - Weather",
         "snippet": "Weather forecast for Bangkok today", "source": "byted"},
        {"title": "World Weather Information Service",
         "snippet": "weather information service", "source": "byted"},
        {"title": "Bangkok hotels guide",
         "snippet": "best hotels in Bangkok", "source": "byted"},
    ]
    assert results_sufficient(garbage, mode="auto", min_results=1, query="อากาศ กรุงเทพ", domain="weather_query") is False
    # 非天气域维持纯计数契约（合成行零交集不得拒停，见 test_tail_completion）。
    assert results_sufficient(garbage, mode="auto", min_results=1, query="อากาศ กรุงเทพ") is True


def test_structured_single_row_still_sufficient():
    # 结构化/答案型单条（数值行词面天然零交集）：既有契约不变，计数即够。
    assert results_sufficient(
        [{"title": "irrelevant title", "snippet": "body text", "source": "worldbank"}],
        mode="auto", min_results=1, query="china gdp 2024") is True
    # 泰语天气结构化行（含地名与预报词）覆盖判正，放行。
    good = [{"title": "กรุงเทพมหานคร · ไทย 当前天气",
             "snippet": "当前 30°C · 多云 · 风速 10km/h", "source": "open_meteo"}]
    assert results_sufficient(good, mode="auto", min_results=1, query="อากาศ กรุงเทพ") is True
