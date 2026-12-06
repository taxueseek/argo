#!/usr/bin/env python3
"""network_aware.py — 网络环境感知（v2.7 新增）"""
from __future__ import annotations
import time
from typing import Any
_LATENCY_WINDOW = 24 * 3600
_FAST_THRESHOLD_MS = 800.0     # 平均 < 0.8s → 快网
_SLOW_THRESHOLD_MS = 3000.0    # 平均 > 3s → 慢网
_TIMEOUT_SCALE_MIN = 0.8
_TIMEOUT_SCALE_MAX = 1.8
_cache: dict[str, Any] = {}
def _avg_latency(learner: Any, engines: list[str]) -> float | None:
    latencies: list[float] = []
    for e in engines:
        try:
            score = learner.get_score(e); lat = _latency_from_db(e)
            if lat is not None: latencies.append(lat)
        except Exception:
            continue
    if not latencies: return None
    return sum(latencies) / len(latencies)
def _latency_from_db(engine: str) -> float | None:
    try:
        from adaptive import DB_PATH, WINDOW_DAYS
        import sqlite3
        cutoff = time.time() - WINDOW_DAYS * 86400; conn = sqlite3.connect(str(DB_PATH), timeout=2)
        try:
            row = conn.execute("SELECT AVG(latency_ms) FROM engine_perf " "WHERE engine = ? AND created_at > ?", (engine, cutoff)).fetchone(); lat = row[0] if row and row[0] is not None else None; return float(lat) if lat else None
        finally:
            conn.close()
    except Exception:
        return None
def network_profile(engines: list[str]) -> dict[str, Any]:
    """推断当前网络环境，返回策略建议。"""
    now = time.time(); cached = _cache.get("profile")
    if cached and now - cached["_ts"] < 60:  # 60s 缓存
        return cached["data"]
    profile: dict[str, Any] = {"network": "unknown", "avg_latency_ms": None, "timeout_scale": 1.0}
    try:
        from adaptive import get_learner
        learner = get_learner(); avg = _avg_latency(learner, engines or [])
        if avg is None: avg = _probe_latency(engines)
        if avg is not None:
            profile["avg_latency_ms"] = round(avg, 1)
            if avg < _FAST_THRESHOLD_MS: profile["network"] = "fast"; profile["timeout_scale"] = _TIMEOUT_SCALE_MIN
            elif avg > _SLOW_THRESHOLD_MS: profile["network"] = "slow"; profile["timeout_scale"] = _TIMEOUT_SCALE_MAX
            else:
                profile["network"] = "normal"; profile["timeout_scale"] = 1.0
    except Exception:
        pass
    _cache["profile"] = {"_ts": now, "data": profile}
    return profile
def _probe_latency(engines: list[str]) -> float | None: return None
def adjusted_timeout(base_timeout: int, engines: list[str]) -> int:
    """按网络环境调整超时预算。"""
    profile = network_profile(engines); scale = profile.get("timeout_scale", 1.0); return max(1, int(base_timeout * scale))
