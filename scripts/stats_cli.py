#!/usr/bin/env python3
"""stats_cli.py — `argo stats`：使用日志与反馈状态的读出口。"""
from __future__ import annotations
import argparse, json, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import usage_log  # noqa: E402
from cli_io import dumps, ensure_utf8_stdio  # noqa: E402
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
# 建档建议阈值：搜索命中 ≥ 该值且尚无档案 → 建议跑 `argo site audit`。
# 只建议不执行（本命令只读）；阈值是经验数，宁低勿高——误建议的代价
# 只是一次无用的审计，漏建议则错过复用机会。
DOMAIN_PROFILE_SUGGEST_THRESHOLD = 20
def _domains_summary(n: int, suggest_threshold: int = DOMAIN_PROFILE_SUGGEST_THRESHOLD) -> dict:
    """按域名聚合搜索命中与抓取计数（只读现有日志，不新建记录、不外发）。

    数据源两处，均已过 usage_privacy 脱敏：
    - 搜索命中：query 流没有逐条结果网址（engine_results 只有引擎名与计数），
      故用 cache_hit 流的 domain 字段（路由域，如 chinese_general）做代理计数，
      并在输出里明示口径，避免把路由域误读成网站域名。
    - 抓取计数：fetch 流（fetch 出口记账）逐条带 url，聚合只取域名丢路径与
      查询串；与 site 档案的站点键（scheme://host）对齐，可直接据此建档。
    无档案的两类站（搜索高频但从未抓取）只出现在 search_domains 段，
    fetch_domains 段才给建档建议——建议的前提是真被抓取过。
    """
    from urllib.parse import urlparse
    cache_rows = usage_log.tail("cache_hit", n)
    fetch_rows = usage_log.tail("fetch", n)
    search_domains: Counter = Counter()
    for r in cache_rows:
        d = r.get("domain")
        if isinstance(d, str) and d:
            search_domains[d] += 1
    fetch_domains: Counter = Counter()
    fetch_origins: Counter = Counter()
    for r in fetch_rows:
        u = r.get("url")
        if not isinstance(u, str) or not u:
            continue
        try:
            p = urlparse(u)
        except ValueError:
            continue
        host = (p.netloc or "").lower()
        if not host:
            continue
        fetch_domains[host] += 1
        fetch_origins[f"{p.scheme or 'https'}://{host}"] += 1
    # 已有档案的站点不再建议重复建档（读 site 档案的键集，只读）。
    profiled: set[str] = set()
    try:
        import site_profile as _sp
        profiled = set((_sp._load().get("sites") or {}).keys())
    except (ImportError, OSError, ValueError, TypeError):
        profiled = set()
    suggestions = [
        {"origin": origin, "fetch_count": cnt,
         "action": f"argo site audit {origin}"}
        for origin, cnt in fetch_origins.most_common()
        if cnt >= suggest_threshold and origin not in profiled
    ]
    return {
        "samples": {"cache_hit": len(cache_rows), "fetch": len(fetch_rows)},
        "search_domains": search_domains.most_common(20),
        "fetch_domains": fetch_domains.most_common(20),
        "suggest_threshold": suggest_threshold,
        "profile_suggestions": suggestions,
        "note": "search_domains 是路由域代理计数（query 流无逐条结果网址）；fetch_domains 才是真实抓取域名（只取 host、丢路径与查询串）。建议仅提示建档，不自动执行；已有档案的站点不再重复建议。",
    }
def build_report(n: int) -> dict:
    return {"data_dir": str(usage_log.stream_dir()), "privacy": "本地使用日志 JSONL，仅本机不外发；ARGO_USAGE_LOG=0 可整体关闭", "query": _query_summary(n), "recovery": _stream_summary("recovery", n), "route": _stream_summary("route", n), "merge": _stream_summary("merge", n), "domains": _domains_summary(n), "engine_health": _health_summary(), "router_shadow": _router_shadow_summary(n), "hints": ["流量回放/审计：argo search --archive（完整候选归档）", "按域名看常用站与建档建议：argo stats domains", "引擎健康：argo stats 的 engine_health 段 / scripts/engine_health.py --json", "复活被 auth/破位停用的引擎：argo engine revive <name>", "新旧选源顺序差异：argo stats router-shadow（切 ARGO_ROUTER_V2=on 之前看）", "关闭日志：ARGO_USAGE_LOG=0"]}
def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()  # 入口第一件事：钉住 stdout/stderr 编码（见 cli_io）
    ap = argparse.ArgumentParser(prog="argo stats", description="使用日志与反馈状态（本地使用日志只读出口）"); ap.add_argument("section", nargs="?", choices=["router-shadow", "domains"], help="只输出某一段：router-shadow = 新旧选源顺序影子对比；domains = 按域名聚合常用站与建档建议"); ap.add_argument("-n", type=int, default=50, help="回看最近 N 条（默认 50）"); ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args(argv); n = max(1, min(args.n, 500)); report = _router_shadow_summary(n) if args.section == "router-shadow" else _domains_summary(n) if args.section == "domains" else build_report(n); out = dumps(report); print(out if args.json else out); return 0
if __name__ == "__main__": sys.exit(main())
