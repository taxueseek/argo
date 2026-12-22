#!/usr/bin/env python3
"""test_weather_semantic_split.py — 天气域「温度/预报」量词义项的路由精度门。

## 为什么要这道门（2026-12-22 实测回归）

`weather_query` 的第一条触发词含「温度 / weather / forecast / temperature」
三个跨语言裸词。它们除气象义项外还有两个高频义项，命中后**主域锁死天气引擎
组合**（`qweather / byted / weather_cn / weather / open_meteo`，无一通用源），
且 `early_stop_min_results: 1` 会在第一条命中后早停：

  1. 技术量测义（temperature coefficient / critical temperature / room
     temperature / 温度系数 / 室温 / 临界温度）
     —— 实测 `room temperature ionic conductivity`、`temperature coefficient
     of resistance`、`melting point and boiling temperature of tungsten`、
     `critical temperature superconductor`、`how to set temperature in
     pytorch softmax`、`温度系数 材料`、`硫化物 温度 系数` 全部落天气域，
     返回「当前 30°C」这类无关结果。
  2. 商业预测义（earnings forecast / sales forecast / revenue forecast / 营收
     预测 / 销量预测）
     —— 实测 `sales forecast q4` 落天气域；`earnings forecast 2026` 虽由
     `us_fundamentals` 抢回主位，但天气域仍占次域槽位。

此前四轮修天气误判（气候议题、雨雪构词、泰语会议语境、图片让位）都是「往一条
unless 长字符串里加词」，覆盖不了「量词义项」这个开放类——同一个结构问题的
重复修补。本次收敛为两个语义宏（`@technical_measure` / `@business_forecast`），
并由本文件把「误判消失」与「真查询不受误伤」两个方向同时钉住。

与既有门的分工（不重复实现，避免两套门禁各自漂移）：
  - `test_domain_rule_schema.py`：条目形态、字段白名单、unless 反例、宏挂载契约
  - `test_domain_pattern_precision.py`：历史误判集与对照面的存量回归
  - 本文件：**只**锁「量词义项」这一族的双向判据
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from route_domains import match_domains  # noqa: E402

# ── 误判面：量词义项不得命中 weather_query ────────────────────────────────────
# 每条都实测过：修复前主域为 weather_query。
TECHNICAL_MEASURE_QUERIES = [
    "sulfide solid electrolyte ionic conductivity 25 mS/cm room temperature",
    "room temperature ionic conductivity",
    "temperature coefficient of resistance",
    "melting point and boiling temperature of tungsten",
    "critical temperature superconductor",
    "how to set temperature in pytorch softmax",
    "temperature coefficient 材料 热膨胀",
    "硫化物 温度 系数",
    "室温 离子电导率 测量",
    "临界温度 超导体 是多少",
    "温度 对 半导体 迁移率 影响",
]

BUSINESS_FORECAST_QUERIES = [
    "sales forecast q4",
    "earnings forecast 2026",
    "revenue forecast 2027",
    "营收 预测 2027",
    "销量 预测 方法",
]
# 关于「让位后落到哪个域」的实测记录（非断言，供后人判断是否需要补域）：
#   room temperature ionic conductivity / temperature coefficient of resistance /
#     critical temperature superconductor → 无域命中 → general_search（合理，
#     通用检索能拿到 Nature/期刊原文）
#   sales forecast q4 / revenue forecast 2027 → 无域命中 → general_search
#   earnings forecast 2026 → us_fundamentals（正确）
#   how to set temperature in pytorch softmax → english_tech（正确）
#   「温度系数 材料」「硫化物 温度 系数」「室温 离子电导率 测量」→ chinese_general
# 其中中文技术量测句目前落到 chinese_general 而非学术/技术域，属**能力缺口**
# （没有对应的量测/材料域），不是误判；本文件只锁「不得锁进天气域」。

# ── 对照面：真天气查询不得被误伤 ─────────────────────────────────────────────
LEGITIMATE_WEATHER_QUERIES = [
    "北京 今天 天气",
    "上海 天气 怎么样",
    "北京 天气",
    "上海天气 未来一周",
    "北京 温度",
    "明天 气温 多少度",
    "temperature in tokyo",
    "what is the weather in tokyo tomorrow",
    "tokyo weather forecast",
    "東京の天気",
    "서울 날씨",
    "what's the forecast for tomorrow",
    "forecast 明天 降水 概率",
]
# 已知无关缺口（不属本次修复范围，故不列入上面的对照面）：
# `will it rain tomorrow` 在本域没有裸 rain 触发词，修复前后都落 general_search。
# 收它需要新增「rain」触发词并配图片让位表，属独立改动，不在量词义项这一族内。


def _domain(query: str) -> str | None:
    hits = match_domains(query, max_n=3)
    return hits[0].get("name") if hits else None


@pytest.mark.parametrize("query", TECHNICAL_MEASURE_QUERIES)
def test_technical_measure_does_not_hijack_weather(query):
    """技术量测义项不得锁进天气域（修复前 11/11 全部误判）。"""
    assert _domain(query) != "weather_query", (
        f"{query!r} 仍命中 weather_query：技术量测义项未让位。"
        "触发词上的 unless 必须含 @technical_measure"
    )


@pytest.mark.parametrize("query", BUSINESS_FORECAST_QUERIES)
def test_business_forecast_does_not_hijack_weather(query):
    """商业预测义项不得锁进天气域（修复前 sales/earnings/revenue forecast 误判）。"""
    assert _domain(query) != "weather_query", (
        f"{query!r} 仍命中 weather_query：商业预测义项未让位。"
        "触发词上的 unless 必须含 @business_forecast"
    )


@pytest.mark.parametrize("query", LEGITIMATE_WEATHER_QUERIES)
def test_legitimate_weather_queries_still_route(query):
    """让位不得把真天气查询一起废掉——只锁误判消失等于允许把域改废。"""
    assert _domain(query) == "weather_query", (
        f"{query!r} 不再命中 weather_query（实际 {_domain(query)!r}），"
        "unless 收窄过度"
    )


def test_both_macros_are_declared_and_attached():
    """两个语义宏必须在 route_domains 声明，且挂在 weather_query 的第一条触发词上。

    回退验证：把 unless 里的宏名删掉、或改回手写词串，本用例红。
    """
    from route_domains import _UNLESS_MACROS, _pattern_entries, _split_pattern_entry
    from config import get_domains

    for macro in ("@technical_measure", "@business_forecast"):
        assert macro in _UNLESS_MACROS, f"宏 {macro} 未在 route_domains._UNLESS_MACROS 声明"

    weather = next(d for d in get_domains() if d.get("name") == "weather_query")
    entries = _pattern_entries(weather)
    # 量词共享词那一条（温度/temperature/forecast）才是两个语义宏的挂载点
    shared = [p for p in entries
              if isinstance(p, dict)
              and re.search(r"温度|temperature|forecast", str(p.get("match") or ""))]
    assert shared, "weather_query 缺少「温度/forecast」量词共享条目"
    unless = _split_pattern_entry(shared[0])[1] or ""
    # 展开后的 unless 必须真的含两个义项族的判据词
    assert "coefficient" in unless and "临界温度" in unless, (
        "@technical_measure 展开后缺判据词（量词义项会再次误判）"
    )
    assert "forecast" in unless and "预测" in unless, (
        "@business_forecast 展开后缺判据词（商业预测义项会再次误判）"
    )


ACADEMIC_DEGREE_QUERIES = [
    "From which Boston University did pharmacist George F. Archambault earn a law degree?",
    "In which university did Vujica Lazović defend his master's degree in 1994?",
    "What is the name of the campus where she completed her bachelor's degree?",
    "From which Louisiana university did Manuel Esquivel earn his B.S. degree?",
    "Le Chatelier's thermoelectric pyrometer degrees calibration",
]


@pytest.mark.parametrize("query", ACADEMIC_DEGREE_QUERIES)
def test_degree_non_weather_senses_do_not_hijack_weather(query):
    """学位/量测语境下的 degree(s) 不得锁进天气域（SimpleQA 实测 8/8 误判）。"""
    assert _domain(query) != "weather_query", (
        f"{query!r} 仍命中 weather_query：degree 的学位/量测义项未让位"
    )


@pytest.mark.parametrize("query", [
    "30 degrees in tokyo",
    "how many degrees in Beijing tomorrow",
])
def test_weather_degrees_queries_still_route(query):
    """真气象度数查询仍须命中 weather_query。"""
    assert _domain(query) == "weather_query"


def test_unless_list_merge_preserves_group_boundaries():
    """unless 列表合并不得盲剥外层 `(?:...)` 导致括号失衡或分支优先级被篡改。"""
    from route_domains import _split_pattern_entry
    _m, unless = _split_pattern_entry({"match": "foo", "unless": ["(?:^a)x(?:b$)", "^z$"]})
    comp = re.compile(unless)
    assert comp.search("axb") is not None
    assert comp.search("z") is not None
    assert comp.search("axz") is None
