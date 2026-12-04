#!/usr/bin/env python3
"""source_lifecycle.py — 搜索源的分层 canary、隔离与恢复状态。

源注册只说明「已接线」，不说明「当前能交付」。本模块把 canary 分层与
隔离状态放在一处：路由和状态页面读取同一份事实，canary Runner 只写结果。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Iterable

T0_ENGINES = frozenset({
    "anysearch", "tavily_free", "parallel_free", "firecrawl", "dshopen",
    "deepseek1024", "dsh_hub", "explainx", "skills_sh", "skillsmp", "clawhub",
})
VALID_TIERS = ("T0", "T1", "T2")
QUARANTINE_FAILURES = 2
_STATE_VERSION = 1
_LOG = logging.getLogger("unified_search")
_CACHE_LOCK = threading.Lock()
_CACHE_KEY: tuple[str, int, int] | None = None
_CACHE_STATE: dict[str, Any] | None = None


def _state_path() -> Path:
    from argo_paths import state_path
    return state_path("source_lifecycle.json")


def _empty_state() -> dict[str, Any]:
    return {"version": _STATE_VERSION, "engines": {}}


def _load_unlocked() -> dict[str, Any]:
    global _CACHE_KEY, _CACHE_STATE
    path = _state_path()
    try:
        stat = path.stat()
    except FileNotFoundError:
        _CACHE_KEY = None
        _CACHE_STATE = _empty_state()
        return _CACHE_STATE
    except OSError as exc:
        _LOG.warning("source lifecycle stat failed: %s", exc)
        _CACHE_KEY = None
        _CACHE_STATE = _empty_state()
        return _CACHE_STATE
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key == _CACHE_KEY and _CACHE_STATE is not None:
        return _CACHE_STATE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("engines"), dict):
            raise ValueError("source lifecycle state must contain engines object")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        _LOG.warning("source lifecycle state ignored: %s", exc)
        data = _empty_state()
    _CACHE_KEY = key
    _CACHE_STATE = data
    return data


def load_state() -> dict[str, Any]:
    with _CACHE_LOCK:
        return json.loads(json.dumps(_load_unlocked(), ensure_ascii=False))


def _save_unlocked(state: dict[str, Any]) -> None:
    global _CACHE_KEY, _CACHE_STATE
    from argo_paths import atomic_write_json
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, state)
    stat = path.stat()
    _CACHE_KEY = (str(path), stat.st_mtime_ns, stat.st_size)
    _CACHE_STATE = json.loads(json.dumps(state, ensure_ascii=False))


def reset_state() -> None:
    global _CACHE_KEY, _CACHE_STATE
    with _CACHE_LOCK:
        try:
            _state_path().unlink(missing_ok=True)
        except OSError as exc:
            _LOG.warning("source lifecycle reset failed: %s", exc)
        _CACHE_KEY = None
        _CACHE_STATE = _empty_state()


def canary_tier(spec: dict[str, Any]) -> str:
    """按显式声明、关键源、成本与路由语义决定 canary  tier。"""
    explicit = str(spec.get("canary_tier") or "").upper()
    if explicit in VALID_TIERS:
        return explicit
    engine = str(spec.get("engine_id") or spec.get("name") or "")
    if engine in T0_ENGINES:
        return "T0"
    if not spec.get("enabled", True):
        return "T2"
    if spec.get("explicit_only"):
        return "T2"
    if str(spec.get("cost_tier") or "free") not in ("free", ""):
        return "T2"
    return "T1"


def select_canary_engines(
    specs: dict[str, dict[str, Any]],
    *,
    tier: str = "T1",
    day: int = 0,
    shards: int = 7,
) -> list[str]:
    """确定性轮转：同一 day/shard 得到同一集合，完整周期覆盖该 tier。"""
    if tier not in VALID_TIERS:
        raise ValueError(f"unknown canary tier {tier!r}")
    if shards < 1:
        raise ValueError("shards must be positive")
    names = sorted(
        name for name, spec in specs.items()
        if isinstance(spec, dict) and canary_tier({"engine_id": name, **spec}) == tier
    )
    if tier == "T0":
        return names
    slot = day % shards
    return [name for index, name in enumerate(names) if index % shards == slot]


def lifecycle_status(engine: str) -> dict[str, Any]:
    return load_state()["engines"].get(engine, {
        "state": "active", "failures": 0, "reason": "",
    })


def is_quarantined(engine: str) -> bool:
    return lifecycle_status(engine).get("state") == "quarantined"


def quarantined_engines() -> set[str]:
    return {
        name for name, row in load_state()["engines"].items()
        if row.get("state") == "quarantined"
    }


def record_result(engine: str, ok: bool | None, reason: str = "") -> dict[str, Any]:
    """记录一次 canary：True 恢复，False 累计契约失败，None 表示跳过。"""
    if ok is not None and not isinstance(ok, bool):
        raise TypeError("ok must be bool or None")
    now = time.time()
    with _CACHE_LOCK:
        state = _load_unlocked()
        row = state["engines"].get(engine) or {
            "state": "active", "failures": 0, "reason": "",
        }
        if ok is True:
            row.update({
                "state": "active", "failures": 0, "reason": "",
                "last_ok": now, "last_reason": reason,
            })
        elif ok is False:
            row["failures"] = int(row.get("failures") or 0) + 1
            row["last_failure"] = now
            row["last_reason"] = reason
            if row["failures"] >= QUARANTINE_FAILURES:
                row["state"] = "quarantined"
                row["quarantined_at"] = now
                row["reason"] = reason
        else:
            row["last_skip"] = now
            row["last_reason"] = reason
        state["engines"][engine] = row
        _save_unlocked(state)
        return json.loads(json.dumps(row, ensure_ascii=False))


def restore_engine(engine: str, reason: str = "manual restore") -> dict[str, Any]:
    now = time.time()
    with _CACHE_LOCK:
        state = _load_unlocked()
        row = state["engines"].get(engine) or {
            "state": "active", "failures": 0, "reason": "",
        }
        row.update({
            "state": "active", "failures": 0, "reason": "",
            "last_restore": now, "last_reason": reason,
        })
        state["engines"][engine] = row
        _save_unlocked(state)
        return json.loads(json.dumps(row, ensure_ascii=False))


def iter_canary_specs(cfg: dict[str, Any], tier: str) -> Iterable[tuple[str, dict[str, Any]]]:
    for name, spec in (cfg.get("engines") or {}).items():
        if isinstance(spec, dict) and canary_tier({"engine_id": name, **spec}) == tier:
            yield name, spec


def main() -> int:
    import argparse
    from cli_io import dumps

    parser = argparse.ArgumentParser(description="Argo 源生命周期状态")
    parser.add_argument("--engine", help="只看单个引擎")
    parser.add_argument("--restore", metavar="ENGINE", help="手动恢复指定引擎")
    parser.add_argument("--reason", default="manual restore")
    # 无 --json 开关：本命令的输出本来就是 JSON（cli_io.dumps 是唯一出口）。
    # 曾声明 `--json` 却无人读取，用户敲了它以为切换了格式，实际行为零变化
    # （tests/test_cli_switches_are_live 抓到的死开关，2026-12-04 删除）。
    args = parser.parse_args()
    if args.restore:
        payload = restore_engine(args.restore, args.reason)
    elif args.engine:
        payload = lifecycle_status(args.engine)
    else:
        payload = load_state()
    print(dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
