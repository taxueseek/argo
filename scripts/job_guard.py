#!/usr/bin/env python3
"""job_guard.py — 招聘后端执行前效果策略闸与配额记账。

招聘管线（job.py）是独立 fan-out，不走 engine_dispatch；此前直连 _post/urllib，
ARGO_EFFECT_PRESET=read-only 或 ARGO_EFFECT_DENY=paid 时仍调用 exa/tavily 等付费源，
配额也不记账（2027-01-02 实测）。本模块把这两件事收敛为 JobGuard：
  - run(name, fn, ...) 先按引擎声明的效果戳 check_effect，再调用后端；
    EffectDenied 原样冒出（不记配额），其余异常记一次失败并原样冒出；
  - 每次成功/失败调用进 _QuotaBatch，flush() 与主搜索一样一次性 record_many。
"""
from __future__ import annotations


class JobGuard:
    def __init__(self) -> None:
        from config import get_engines
        from effect_policy import check_effect
        from effect_stamp import effect_of
        from quota import _QuotaBatch
        self._specs = get_engines() or {}
        self._check_effect = check_effect
        self._effect_of = effect_of
        self._batch = _QuotaBatch()

    def run(self, name: str, fn, query: str, num: int, *, overseas: bool = False):
        """效果策略检查 → 调用后端 → 记配额；异常按原样冒出。"""
        from effect_policy import EffectDenied
        spec = self._specs.get(name)
        if not spec:
            import job
            tier = getattr(job, "_BACKEND_COST_TIER", {}).get(name)
            spec = {"cost_tier": tier} if tier else {}
        self._check_effect(self._effect_of(spec), op=f"job:{name}")
        try:
            rows = fn(query, num, overseas=overseas) if (overseas and name in ("exa", "tavily")) else fn(query, num)
        except EffectDenied:
            raise
        except Exception:
            self._batch.add(name, False)
            raise
        self._batch.add(name, bool(rows))
        return rows

    def flush(self) -> None:
        self._batch.flush()
