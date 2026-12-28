#!/usr/bin/env python3
"""test_effect_stamp.py — 效果戳（P0）门禁：每个引擎都有派生效果，且派生规则可证。

锁三件事：
1. 全覆盖：324 个引擎声明逐个有 effect，且都在 EFFECTS 词表内（无遗漏、无野生值）；
2. 派生而非手写：config.yaml 里没有 effect: 字段（改 type/cost_tier 自动跟着变，不会漂移）；
3. 规则可证：type/cost_tier/cost_per_call → 效果的映射逐条钉死，写错 effect 直接 ValueError。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from effect_stamp import (  # noqa: E402
    EFFECTS, effect_of, effect_row, is_cacheable, is_parallel_safe,
    normalize_effect, requires_authorization, requires_budget,
)


@pytest.mark.parametrize("spec,expected", [
    ({}, "read-net"),
    ({"type": "http", "cost_tier": "free"}, "read-net"),
    ({"type": "rss_feed"}, "read-net"),
    ({"type": "browser"}, "world"),
    ({"type": "cua"}, "world"),
    ({"type": "exec"}, "world"),
    ({"type": "note"}, "write-local"),
    ({"type": "ledger"}, "write-local"),
    ({"type": "calc"}, "pure"),
    ({"type": "http", "cost_tier": "paid"}, "paid"),
    ({"type": "http", "cost_tier": "api"}, "paid"),
    ({"type": "http", "cost_tier": "free", "cost_per_call": 0.01}, "paid"),
    ({"type": "http", "cost_tier": "free", "cost_per_call": 0.0}, "read-net"),
    ({"type": "http", "cost_tier": "low", "cost_per_call": 0.0}, "read-net"),
    ({"type": "http", "effect": ":world"}, "world"),  # 显式声明优先
])
def test_derivation_rules(spec, expected):
    assert effect_of(spec) == expected


def test_invalid_explicit_effect_raises_not_silently_ignored():
    with pytest.raises(ValueError):
        effect_of({"effect": "bogus"})
    with pytest.raises(ValueError):
        normalize_effect("nope")


def test_every_engine_has_effect_in_vocabulary():
    from config import load_config
    engines = load_config(include_local=True).get("engines") or {}
    assert len(engines) > 300, f"引擎声明数异常：{len(engines)}"
    bad = {n: effect_of(s) for n, s in engines.items() if not isinstance(s, dict) or effect_of(s) not in EFFECTS}
    assert not bad, f"效果戳缺失或越界：{bad}"
    # 现状：引擎只落在只读两档（:read-net / :paid）；:world 等留给 recompute 一类原语
    seen = {effect_of(s) for s in engines.values() if isinstance(s, dict)}
    assert seen <= {"read-net", "paid"}, f"出现未预期的引擎效果层：{seen}"


def test_effect_is_derived_not_declared_in_config():
    """单一真源：config.yaml 不写 effect，改 type/cost_tier 自动跟着变。"""
    from config import load_config
    engines = load_config(include_local=True).get("engines") or {}
    declared = [n for n, s in engines.items() if isinstance(s, dict) and "effect" in s]
    assert not declared, f"effect 应由 type/cost_tier 派生，不应手写：{declared[:5]}"


def test_effect_row_summary():
    row = effect_row(["read-net", "read-net", "paid"])
    assert row["counts"]["read-net"] == 2 and row["paid"] == 1 and row["world"] == 0
    assert row["parallel_safe"] is True and row["cacheable"] is True
    assert row["authorization_required"] is False

    mixed = effect_row(["read-net", "world"])
    assert mixed["parallel_safe"] is False and mixed["authorization_required"] is True
    assert effect_row([])["parallel_safe"] is True  # 空计划无副作用


def test_effect_predicates():
    assert is_parallel_safe("read-net") and is_cacheable("paid")
    assert not is_parallel_safe("world") and not is_cacheable("write-local")
    assert requires_budget("paid") and not requires_budget("read-net")
    assert requires_authorization("world") and not requires_authorization("paid")


def test_capability_fields_and_engine_detail_expose_effect():
    from engine_capabilities import capability_fields
    from engine_status import engine_detail, list_engines_detail
    assert capability_fields({"type": "http", "cost_tier": "free"})["effect"] == "read-net"
    assert engine_detail("deepseek_search")["effect"] == "paid"
    rows = list_engines_detail()
    missing = [r["engine_id"] for r in rows if r.get("effect") not in EFFECTS]
    assert not missing, f"list-engines --detail 缺 effect：{missing[:5]}"

