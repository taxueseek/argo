#!/usr/bin/env python3
"""source_canary.py — 分层真实探活，并把结果写入源生命周期状态。"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cli_io import dumps  # noqa: E402
from config import load_config  # noqa: E402
from engine_validate import check_contracts, run_health  # noqa: E402
from source_lifecycle import (  # noqa: E402
    record_result,
    select_canary_engines,
)


def collect_targets(cfg: dict[str, Any], *, tier: str, day: int, shards: int) -> list[str]:
    specs = {
        name: spec for name, spec in (cfg.get("engines") or {}).items()
        if isinstance(spec, dict)
    }
    return select_canary_engines(specs, tier=tier, day=day, shards=shards)


def run_canary(targets: list[str], *, timeout: float = 10.0, strict: bool = False) -> dict[str, Any]:
    reports: list[dict[str, Any]] = []
    counts = {"pass": 0, "fail": 0, "skipped": 0}
    for engine in targets:
        issues = check_contracts(engine)
        if issues:
            health = {
                "ok": False,
                "status": "fail",
                "error": "; ".join(issues),
            }
        else:
            health = run_health(engine, timeout=timeout)
        status = str(health.get("status") or "error")
        if health.get("ok") and status == "pass":
            result = "pass"
            ok: bool | None = True
        elif status == "skipped":
            result = "skipped"
            ok = None
        else:
            result = "fail"
            ok = False
        reason = str(health.get("error") or status)
        state = record_result(engine, ok, reason)
        counts[result] += 1
        reports.append({
            "engine": engine,
            "result": result,
            "reason": reason,
            "latency_ms": health.get("latency_ms"),
            "count": health.get("count"),
            "lifecycle": state,
        })
    ok = counts["fail"] == 0 and (not strict or counts["skipped"] == 0)
    return {"ok": ok, "counts": counts, "reports": reports}


def maybe_run_background_canary(*, interval_s: float = 86400.0, timeout: float = 8.0) -> bool:
    """daemon 空闲期调用：按 24h 节流异步跑一次 T0 分层探活，结果写入 source_lifecycle。"""
    import os
    import threading
    import time
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    try:
        import argo_paths
        stamp = argo_paths.ensure_state_dir() / "canary_t0_last_run"
        if stamp.exists() and (time.time() - stamp.stat().st_mtime) < interval_s:
            return False
        stamp.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        return False

    def _worker() -> None:
        try:
            cfg = load_config(include_local=False)
            day = date.today().timetuple().tm_yday
            targets = collect_targets(cfg, tier="T0", day=day % 7, shards=7)
            if targets:
                run_canary(targets, timeout=timeout, strict=False)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError):
            pass

    threading.Thread(target=_worker, name="argo-canary-t0", daemon=True).start()
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Argo 分层源 canary")
    parser.add_argument("--tier", choices=("T0", "T1", "T2"), default="T1")
    parser.add_argument("--engines", help="逗号分隔引擎，覆盖分层选择")
    parser.add_argument("--day", type=int, default=date.today().timetuple().tm_yday)
    parser.add_argument("--shards", type=int, default=7)
    parser.add_argument("--shard", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--strict", action="store_true", help="skipped 也返回非零退出码")
    parser.add_argument("--dry-run", action="store_true", help="只打印选中源，不联网")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.shards < 1:
        parser.error("--shards 必须为正数")
    shard = args.day % args.shards if args.shard is None else args.shard
    if shard < 0 or shard >= args.shards:
        parser.error("--shard 超出范围")
    cfg = load_config(include_local=False)
    targets = (
        [name.strip() for name in args.engines.split(",") if name.strip()]
        if args.engines else collect_targets(cfg, tier=args.tier, day=shard, shards=args.shards)
    )
    if args.dry_run:
        payload = {"tier": args.tier, "day": shard, "shards": args.shards, "targets": targets}
        print(dumps(payload) if args.json else "\n".join(targets))
        return 0
    report = run_canary(targets, timeout=args.timeout, strict=args.strict)
    report.update({"tier": args.tier, "day": shard, "shards": args.shards})
    print(dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
