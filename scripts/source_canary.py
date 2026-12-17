#!/usr/bin/env python3
"""source_canary.py — 分层真实探活，并把结果写入源生命周期状态与实测快照。

三种选源口径：
  --tier T0/T1/T2   按 canary tier 轮转（默认，线上用）
  --engines a,b,c   指定源
  --all             所有带探针的启用源（spec.canary_query 或 ENGINE_CANARY_QUERIES 兜底）

`--write-report` 把本次结果写成 contracts/engine_canary_report.json 快照；
gen_engine_catalog.py 读这份快照，在引擎目录里给出「最近 24 小时实测通过 N 个」。
"""
from __future__ import annotations
import argparse, json, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
from cli_io import dumps  # noqa: E402
from config import load_config  # noqa: E402
from engine_validate import ENGINE_CANARY_QUERIES, check_contracts, run_health  # noqa: E402
from source_lifecycle import (  # noqa: E402
    record_result,
    select_canary_engines,
    select_quarantined_recovery_targets,
)
REPORT_PATH = ROOT / "contracts" / "engine_canary_report.json"
REPORT_SCHEMA = 1
WINDOW_HOURS = 24
def collect_targets(cfg: dict[str, Any], *, tier: str, day: int, shards: int) -> list[str]:
    specs = {name: spec for name, spec in (cfg.get("engines") or {}).items() if isinstance(spec, dict)}
    return select_canary_engines(specs, tier=tier, day=day, shards=shards)
def collect_all_targets(cfg: dict[str, Any]) -> list[str]:
    """所有带探针的启用源（spec.canary_query 或兜底表），按名字排序。"""
    out: list[str] = []
    for name, spec in sorted((cfg.get("engines") or {}).items()):
        if not isinstance(spec, dict) or spec.get("enabled", True) is False: continue
        if spec.get("canary_query") or name in ENGINE_CANARY_QUERIES: out.append(name)
    return out
def _probe(engine: str, timeout: float) -> dict[str, Any]:
    issues = check_contracts(engine)
    if issues: health = {"ok": False, "status": "fail", "error": "; ".join(issues)}
    else:
        health = run_health(engine, timeout=timeout)
    status = str(health.get("status") or "error")
    if health.get("ok") and status == "pass":
        result = "pass"
        ok: bool | None = True
    elif status == "skipped": result = "skipped"; ok = None
    else:
        result = "fail"; ok = False
    reason = str(health.get("error") or status); state = record_result(engine, ok, reason)
    return {"engine": engine, "result": result, "reason": reason, "latency_ms": health.get("latency_ms"), "count": health.get("count"), "lifecycle": state}
def run_canary(targets: list[str], *, timeout: float = 10.0, strict: bool = False, jobs: int = 1) -> dict[str, Any]:
    if jobs > 1 and len(targets) > 1:
        with ThreadPoolExecutor(max_workers=jobs, thread_name_prefix="argo-canary") as pool:
            reports = list(pool.map(lambda e: _probe(e, timeout), targets))
    else:
        reports = [_probe(engine, timeout) for engine in targets]
    counts = {"pass": 0, "fail": 0, "skipped": 0}
    for row in reports: counts[row["result"]] += 1
    ok = counts["fail"] == 0 and (not strict or counts["skipped"] == 0)
    return {"ok": ok, "counts": counts, "reports": reports}
def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
def build_report(reports: list[dict[str, Any]], *, generated_at: str | None = None, window_hours: int = WINDOW_HOURS) -> dict[str, Any]:
    """把一轮 canary 的 reports 折成可提交的实测快照。"""
    ts = generated_at or _iso_now()
    engines: dict[str, Any] = {}
    for r in reports:
        engines[str(r["engine"])] = {
            "result": r.get("result"),
            "reason": str(r.get("reason") or ""),
            "latency_ms": r.get("latency_ms"),
            "count": r.get("count"),
            "checked_at": ts,
        }
    return {"schema": REPORT_SCHEMA, "generated_at": ts, "window_hours": int(window_hours), "engines": engines}
def load_report(path: Path | None = None) -> dict[str, Any] | None:
    try: data = json.loads((path or REPORT_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError): return None
    if not isinstance(data, dict) or not isinstance(data.get("engines"), dict): return None
    return data
def _parse_ts(text: Any) -> datetime | None:
    try: return datetime.fromisoformat(str(text))
    except (TypeError, ValueError): return None
def measured_summary(report: dict[str, Any] | None) -> dict[str, Any]:
    """实测口径：只认快照生成时间前 window_hours 内完成的条目，过期条目不计。"""
    empty: dict[str, Any] = {"probed": 0, "pass": 0, "fail": 0, "skipped": 0, "generated_at": None, "date": None}
    if not isinstance(report, dict) or not isinstance(report.get("engines"), dict): return empty
    gen = _parse_ts(report.get("generated_at"))
    if gen is None: return empty
    try: window_h = float(report.get("window_hours") or WINDOW_HOURS)
    except (TypeError, ValueError): window_h = float(WINDOW_HOURS)
    cutoff = gen - timedelta(hours=window_h)
    counts = {"pass": 0, "fail": 0, "skipped": 0}; probed = 0
    for row in report["engines"].values():
        if not isinstance(row, dict): continue
        res = str(row.get("result") or "")
        if res not in counts: continue
        checked = _parse_ts(row.get("checked_at")) or gen
        a, b, c = (checked.replace(tzinfo=None), cutoff.replace(tzinfo=None), gen.replace(tzinfo=None)) if (checked.tzinfo is None) != (gen.tzinfo is None) else (checked, cutoff, gen)
        if a < b or a > c: continue
        counts[res] += 1; probed += 1
    return {"probed": probed, **counts, "generated_at": report.get("generated_at"), "date": gen.date().isoformat()}
def maybe_run_background_canary(*, interval_s: float = 86400.0, timeout: float = 8.0) -> bool:
    """daemon 空闲期调用：按 24h 节流异步跑一次 T0 分层探活，结果写入 source_lifecycle。"""
    import os, threading, time
    if os.environ.get("PYTEST_CURRENT_TEST"): return False
    try:
        import argo_paths
        stamp = argo_paths.ensure_state_dir() / "canary_t0_last_run"
        if stamp.exists() and (time.time() - stamp.stat().st_mtime) < interval_s: return False
        stamp.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        return False
    def _worker() -> None:
        try:
            cfg = load_config(include_local=False); day = date.today().timetuple().tm_yday
            targets = list(collect_targets(cfg, tier="T0", day=day % 7, shards=7))
            for q_eng in select_quarantined_recovery_targets(max_targets=3):
                if q_eng not in targets: targets.append(q_eng)
            if targets: run_canary(targets, timeout=timeout, strict=False)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError):
            pass
    threading.Thread(target=_worker, name="argo-canary-t0", daemon=True).start(); return True
def write_report(report: dict[str, Any], path: Path | None = None) -> Path:
    from argo_paths import atomic_write_text
    target = path or REPORT_PATH; target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, json.dumps(report, ensure_ascii=False, indent=2) + "\n", mode=0o644)
    return target
def main() -> int:
    parser = argparse.ArgumentParser(description="Argo 分层源 canary"); parser.add_argument("--tier", choices=("T0", "T1", "T2"), default="T1"); parser.add_argument("--engines", help="逗号分隔引擎，覆盖分层选择")
    parser.add_argument("--all", action="store_true", help="所有带探针的启用源（spec.canary_query 或兜底表）"); parser.add_argument("--write-report", action="store_true", help="把本次结果写入 contracts/engine_canary_report.json 快照")
    parser.add_argument("--jobs", type=int, default=1, help="并发探活数（默认 1，顺序执行）")
    parser.add_argument("--day", type=int, default=date.today().timetuple().tm_yday); parser.add_argument("--shards", type=int, default=7); parser.add_argument("--shard", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=10.0); parser.add_argument("--strict", action="store_true", help="skipped 也返回非零退出码"); parser.add_argument("--dry-run", action="store_true", help="只打印选中源，不联网")
    parser.add_argument("--json", action="store_true"); args = parser.parse_args()
    if args.shards < 1: parser.error("--shards 必须为正数")
    if args.jobs < 1: parser.error("--jobs 必须为正数")
    shard = args.day % args.shards if args.shard is None else args.shard
    if shard < 0 or shard >= args.shards: parser.error("--shard 超出范围")
    cfg = load_config(include_local=False)
    if args.engines: targets = [name.strip() for name in args.engines.split(",") if name.strip()]
    elif args.all: targets = collect_all_targets(cfg)
    else: targets = collect_targets(cfg, tier=args.tier, day=shard, shards=args.shards)
    if args.dry_run:
        payload = {"tier": args.tier, "day": shard, "shards": args.shards, "targets": targets}
        print(dumps(payload) if args.json else "\n".join(targets)); return 0
    report = run_canary(targets, timeout=args.timeout, strict=args.strict, jobs=args.jobs)
    report.update({"tier": args.tier, "day": shard, "shards": args.shards})
    if args.write_report:
        snapshot = build_report(report["reports"]); write_report(snapshot)
        report["snapshot"] = measured_summary(snapshot)
    print(dumps(report)); return 0 if report["ok"] else 1
if __name__ == "__main__": raise SystemExit(main())