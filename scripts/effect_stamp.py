#!/usr/bin/env python3
"""effect_stamp.py — 效果戳（Effect Stamp）：每个引擎对世界做了什么，由声明派生，不靠调用方猜。

对应《Introduction to Algebraic Agent》的 effect row：把「效果」变成一等公民，
并行 / 缓存 / 预算 / 审批都从同一个标签推导，而不是散落在各处的 if。

五层效果（MECE，按副作用强度递增）：
  :pure        本地计算，无外部效果（可并行、可缓存）
  :read-net    免费只读网络观测（幂等、可缓存、可并行）
  :paid        消耗配额/预算的只读观测（幂等、可并行，但计费）
  :write-local 写本地状态（note / ledger / archive）
  :world       不透明外部效果（recompute 执行、浏览器/CUA、登录态操作）

派生规则（单一真源，不新增配置面）：
  1. 显式 effect: 声明优先；写错直接 ValueError（不静默忽略）；
  2. type ∈ WORLD_TYPES → :world；type ∈ WRITE_TYPES → :write-local；type ∈ PURE_TYPES → :pure；
  3. cost_tier ∈ {paid, api} 或 cost_per_call > 0 → :paid；
  4. 其余 → :read-net（搜索/抓取引擎的默认档）。

自明性：argo list-engines --detail 的每一行都带 effect；docs/ENGINE_CAPABILITIES.md 的
「效果戳」一节由本模块派生（gen_capability_matrix.py 生成，过期会被测试拦下）。
"""
from __future__ import annotations

from typing import Any, Iterable

EFFECTS: tuple[str, ...] = ("pure", "read-net", "paid", "write-local", "world")

# 效果强度序（越大越重）：用于 effect_row 汇总与策略比较。
EFFECT_RANK: dict[str, int] = {name: i for i, name in enumerate(EFFECTS)}

# 只读观测：幂等、可缓存、可并行（svs 讨论帖：「Read-only tool calls can be parallelized」）。
READ_ONLY_EFFECTS: frozenset[str] = frozenset({"pure", "read-net", "paid"})

PURE_TYPES: frozenset[str] = frozenset({"calc", "local", "local_index", "local_doc_index", "index"})
WRITE_TYPES: frozenset[str] = frozenset({"note", "ledger", "archive"})
WORLD_TYPES: frozenset[str] = frozenset({"browser", "cua", "exec", "recompute", "shell"})
PAID_TIERS: frozenset[str] = frozenset({"paid", "api"})

DEFAULT_EFFECT = "read-net"


def normalize_effect(value: Any) -> str:
    """规范化效果名（去冒号/空白/大小写）；未知效果直接 ValueError（fail-fast）。"""
    e = str(value or "").strip().lstrip(":").lower()
    if e not in EFFECT_RANK:
        raise ValueError(f"未知效果 {value!r}；可选：{', '.join(EFFECTS)}")
    return e


def effect_of(spec: dict[str, Any] | None) -> str:
    """引擎声明的效果戳（派生，不手工维护）。"""
    s = spec if isinstance(spec, dict) else {}
    if s.get("effect") is not None:
        return normalize_effect(s.get("effect"))
    etype = str(s.get("type") or "").strip().lower()
    if etype in WORLD_TYPES:
        return "world"
    if etype in WRITE_TYPES:
        return "write-local"
    if etype in PURE_TYPES:
        return "pure"
    tier = str(s.get("cost_tier") or "").strip().lower()
    if tier in PAID_TIERS:
        return "paid"
    cpc = s.get("cost_per_call")
    if isinstance(cpc, (int, float)) and not isinstance(cpc, bool) and cpc > 0:
        return "paid"
    return DEFAULT_EFFECT


def is_parallel_safe(effect: str) -> bool:
    """只读观测可并行；写本地与外部世界是不透明屏障。"""
    return normalize_effect(effect) in READ_ONLY_EFFECTS


def is_cacheable(effect: str) -> bool:
    """幂等只读观测可缓存（写本地/外部世界不可缓存）。"""
    return normalize_effect(effect) in READ_ONLY_EFFECTS


def requires_budget(effect: str) -> bool:
    """是否计入付费预算。"""
    return normalize_effect(effect) == "paid"


def requires_authorization(effect: str) -> bool:
    """:world 默认拒绝，需显式授权位（如 recompute 的 --allow-exec）。"""
    return normalize_effect(effect) == "world"


def effect_row(effects: Iterable[str]) -> dict[str, Any]:
    """把一组效果压成 effect row（文章里的「效果行」）：计数 + 三个判定位。"""
    counts = {name: 0 for name in EFFECTS}
    for raw in effects:
        counts[normalize_effect(raw)] += 1
    present = [name for name in EFFECTS if counts[name]]
    return {
        "counts": counts,
        "paid": counts["paid"],
        "world": counts["world"],
        "parallel_safe": all(is_parallel_safe(e) for e in present),
        "cacheable": all(is_cacheable(e) for e in present),
        "authorization_required": counts["world"] > 0,
    }

