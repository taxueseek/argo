#!/usr/bin/env python3
"""stats_cli.py — `argo stats`：使用日志与反馈状态的读出口。"""
from __future__ import annotations
import argparse, json, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import usage_log  # noqa: E402
from cli_io import dumps  # noqa: E402
from search_attribution import aggregate_slow_engines  # noqa: E402
def _query_summary(n: int) -> dict:
    rows = usage_log.tail("query", n)
    if not rows: return {"samples": 0, "result_rate": None, "avg_elapsed_ms": None, "recovered": 0, "top_engines": [], "slowest_engines": [], "recent": []}
    counts = [r.get("count", 0) for r in rows]; lat = [r.get("elapsed_ms") for r in rows if isinstance(r.get("elapsed_ms"), (int, float))]
    engines: Counter = Counter()
    for r in rows:
        for e in (r.get("engines_used") or [])[:8]: engines[e] += 1
    return {"samples": len(rows), "result_rate": round(sum(1 for c in counts if c) / len(rows), 3), "avg_elapsed_ms": round(sum(lat) / len(lat)) if lat else None, "recovered": sum(1 for r in rows if r.get("recovered")), "top_engines": engines.most_common(5), "slowest_engines": aggregate_slow_engines(rows), "recent": [{"query": r.get("query"), "count": r.get("count"), "elapsed_ms": r.get("elapsed_ms")} for r in rows[-5:]]}
def _stream_summary(name: str, n: int) -> dict:
    rows = usage_log.tail(name, n)
    return {"samples": len(rows), "recent": rows[-3:]}
def _health_summary() -> dict:
    try:
        import engine_health
        return engine_health.summary()
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
def _router_shadow_summary(n: int) -> dict:
    try:
        from router_select import shadow_summary

        return shadow_summary(n)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
def build_report(n: int) -> dict:
    return {"data_dir": str(usage_log.stream_dir()), "privacy": "本地使用日志 JSONL，仅本机不外发；ARGO_USAGE_LOG=0 可整体关闭", "query": _query_summary(n), "recovery": _stream_summary("recovery", n), "route": _stream_summary("route", n), "merge": _stream_summary("merge", n), "engine_health": _health_summary(), "router_shadow": _router_shadow_summary(n), "hints": ["流量回放/审计：argo search --archive（完整候选归档）", "引擎健康：argo stats 的 engine_health 段 / scripts/engine_health.py --json", "复活被 auth/破位停用的引擎：argo engine revive <name>", "新旧选源顺序差异：argo stats router-shadow（切 ARGO_ROUTER_V2=on 之前看）", "关闭日志：ARGO_USAGE_LOG=0"]}
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="argo stats", description="使用日志与反馈状态（本地使用日志只读出口）"); ap.add_argument("section", nargs="?", choices=["router-shadow"], help="只输出某一段：router-shadow = 新旧选源顺序的影子对比汇总"); ap.add_argument("-n", type=int, default=50, help="回看最近 N 条（默认 50）"); ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args(argv); n = max(1, min(args.n, 500)); report = _router_shadow_summary(n) if args.section == "router-shadow" else build_report(n); out = dumps(report); print(out if args.json else out); return 0
if __name__ == "__main__": sys.exit(main())
