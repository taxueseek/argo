#!/usr/bin/env python3
"""source_audit.py — 源健康度审计（`argo doctor` 的实现）。"""
from __future__ import annotations
import json, os, sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
def _usage_dir() -> Path:
    override = os.environ.get("ARGO_USAGE_LOG_DIR")
    if override: return Path(override)
    try:
        import usage_log
        return usage_log.usage_log_dir()
    except Exception:
        return Path.home() / ".cache" / "unified-search" / "usage_log"
def _load_query_log(days: int) -> list[dict]:
    d = _usage_dir(); path = d / "query.jsonl"
    if not path.exists(): return []
    cutoff = datetime.now().timestamp() - days * 86400; rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line: continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = r.get("ts", "")
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if dt.timestamp() < cutoff: continue
        except Exception:
            pass
        rows.append(r)
    return rows
def _load_route_log(days: int) -> list[dict]:
    d = _usage_dir(); path = d / "route.jsonl"
    if not path.exists(): return []
    cutoff = datetime.now().timestamp() - days * 86400; rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line: continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = r.get("ts", "")
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if dt.timestamp() < cutoff: continue
        except Exception:
            pass
        rows.append(r)
    return rows
def _query_fingerprint(row: dict[str, Any]) -> str:
    q = str(row.get("query") or "").strip()
    if q: return f"{q}\x00{row.get('domain') or ''}"
    return str(row.get("ts") or "")
def _engine_usage(days: int = 90) -> dict[str, dict[str, Any]]:
    queries = _load_query_log(days); routes = _load_route_log(days)
    stats: dict[str, dict[str, Any]] = defaultdict(lambda: {"route_hits": 0, "sampled_hits": 0, "calls": 0, "results": 0, "errors": 0, "domains": set(), "hit_fps": set()})
    for r in routes:
        engines = r.get("engines") or r.get("engines_used") or []
        if isinstance(engines, str): engines = [engines]
        for e in engines:
            stats[e]["sampled_hits"] += 1; dom = r.get("domain")
            if dom: stats[e]["domains"].add(dom)
    for r in queries:
        used = r.get("engines_used") or []
        if isinstance(used, str): used = [used]
        count = r.get("count") or 0; er = r.get("engine_results") or {}
        for e in used:
            stats[e]["calls"] += 1; _fp = _query_fingerprint(r); _seen = stats[e]["hit_fps"]
            if _fp not in _seen: _seen.add(_fp); stats[e]["route_hits"] += 1
            n = er.get(e)
            if isinstance(n, int):
                if n > 0: stats[e]["results"] += 1
            elif count > 0: stats[e]["results"] += 1
        for f in (r.get("failures") or []):
            if isinstance(f, dict) and f.get("engine"): stats[f["engine"]]["errors"] += 1
    return dict(stats)
def audit(days: int = 90, verbose: bool = False) -> dict[str, Any]:
    """审计全部源，返回建议清单与摘要。"""
    try:
        import engines
        all_specs = engines.get_all_engine_specs() if hasattr(engines, "get_all_engine_specs") else {}
    except Exception:
        all_specs = {}
    if not all_specs:
        from yaml_load import loads as yaml_loads
        spec_dir = Path(__file__).parent.parent / "engines" / "specs"
        for f in spec_dir.glob("*.yaml"):
            try:
                d = yaml_loads(f.read_text(encoding="utf-8"))
                if isinstance(d, dict) and d.get("engine_id"): all_specs[d["engine_id"]] = d
            except Exception:
                continue
    usage = _engine_usage(days)
    demote: list[dict] = []      # 建议停用
    review: list[dict] = []      # 建议降级 explicit_only
    quarantine: list[dict] = []  # 建议隔离
    info: list[dict] = []        # 提示
    for name, spec in sorted(all_specs.items()):
        explicit = bool(spec.get("explicit_only")); enabled = spec.get("enabled", True); cost_per_call = spec.get("cost_per_call", 0.0) or 0.0; u = usage.get(name, {})
        sampled_hits = u.get("sampled_hits", 0); flow_hits = u.get("route_hits", 0); route_hits = sampled_hits + flow_hits; calls = u.get("calls", 0)
        results = u.get("results", 0); errors = u.get("errors", 0); result_rate = (results / calls) if calls > 0 else 0.0; value_score = route_hits * result_rate
        record = {"engine": name, "explicit_only": explicit, "enabled": enabled, "route_hits": route_hits, "sampled_hits": sampled_hits, "flow_hits": flow_hits, "calls": calls, "results": results, "errors": errors, "result_rate": round(result_rate, 3), "value_score": round(value_score, 2), "cost_per_call": cost_per_call, "domains": sorted(u.get("domains", set()))}
        if not enabled: continue
        required_env = spec.get("required_env") or []
        if isinstance(required_env, str): required_env = [required_env]
        missing_group = []
        for group in required_env:
            names = group if isinstance(group, list) else [group]
            if not any(os.environ.get(n) for n in names): missing_group.append(names)
        if missing_group and not explicit:
            shown = ', '.join('/'.join(g[:3]) for g in missing_group[:3])
            record["reason"] = f"需密钥未配置: {shown}"
            info.append(record); continue
        if explicit:
            continue  # 显式专用源不进自动路由，不参与去留判定
        if route_hits == 0: record["reason"] = f"{days} 天 0 次路由命中"; demote.append(record)
        elif value_score < 5:
            record["reason"] = f"价值分 {value_score} < 5（命中 {route_hits} 次，交付率 {result_rate:.0%}）"
            review.append(record)
        elif calls > 0 and result_rate < 0.2:
            record["reason"] = f"交付率 {result_rate:.0%} < 20%（命中 {route_hits} 次，错误 {errors} 次）"
            quarantine.append(record)
    if not os.environ.get("ARGO_CONTACT_EMAIL", "").strip():
        info.append({"engine": "openalex/crossref", "explicit_only": False, "enabled": True, "route_hits": 0, "sampled_hits": 0, "flow_hits": 0, "calls": 0, "results": 0, "errors": 0, "result_rate": 0.0, "value_score": 0.0, "cost_per_call": 0.0, "domains": ["academic"], "reason": "建议配置 ARGO_CONTACT_EMAIL 进入学术礼貌池，避免匿名 HTTP 429 与 9s 慢池"})
    return {"days": days, "total_specs": len(all_specs), "enabled_specs": sum(1 for s in all_specs.values() if s.get("enabled", True)), "explicit_specs": sum(1 for s in all_specs.values() if s.get("explicit_only")), "used_engines": len(usage), "demote": demote, "review": review, "quarantine": quarantine, "info": info}
def render(report: dict, verbose: bool = False) -> str:
    """渲染审计报告（人读）。"""
    lines: list[str] = []
    lines.append(f"源健康度审计（过去 {report['days']} 天）"); lines.append(f"  收录 {report['total_specs']} 个源，启用 {report['enabled_specs']} 个，" f"显式专用 {report['explicit_specs']} 个，日志出现 {report['used_engines']} 个"); lines.append("")
    if report["demote"]:
        lines.append(f"  建议停用（{len(report['demote'])} 个，0 命中）：")
        for r in report["demote"][:10]: lines.append(f"    - {r['engine']}: {r['reason']}")
        if len(report["demote"]) > 10: lines.append(f"    ... 另有 {len(report['demote']) - 10} 个")
        lines.append("")
    if report["review"]:
        lines.append(f"  建议降级为 explicit_only（{len(report['review'])} 个，低价值）：")
        for r in report["review"][:10]: lines.append(f"    - {r['engine']}: {r['reason']}")
        if len(report["review"]) > 10: lines.append(f"    ... 另有 {len(report['review']) - 10} 个")
        lines.append("")
    if report["quarantine"]:
        lines.append(f"  建议隔离（{len(report['quarantine'])} 个，低交付率）：")
        for r in report["quarantine"]: lines.append(f"    - {r['engine']}: {r['reason']}")
        lines.append("")
    if report["info"]:
        lines.append(f"  提示（{len(report['info'])} 个，需密钥未配置）：")
        for r in report["info"][:5]: lines.append(f"    - {r['engine']}: {r['reason']}")
        if len(report["info"]) > 5: lines.append(f"    ... 另有 {len(report['info']) - 5} 个")
        lines.append("")
    if not (report["demote"] or report["review"] or report["quarantine"]): lines.append("  ✔ 全部源健康，无去留建议"); lines.append("")
    lines.append("  运行 `argo doctor --fix` 自动执行停用与隔离；降级需人工判断。"); lines.append("  对交付率异常的声明式源，可运行 `python3 scripts/engine_validate.py -e <id> --diagnose`" " (或 `--fix`) 探测结构漂移并输出建议补丁（只读预览）；" "确认无误后手动更新 `engines/specs/<id>.yaml`。")
    return "\n".join(lines)
def _apply_fix(report: dict[str, Any], days: int, spec_dir: Path | None = None) -> dict[str, Any]:
    import re as _re
    target_dir = spec_dir or (Path(__file__).parent.parent / "engines" / "specs")
    actions: list[dict[str, str]] = []
    for action, items in (("demote", report.get("demote") or []), ("quarantine", report.get("quarantine") or [])):
        for rec in items:
            name = rec.get("engine") or ""; path = target_dir / f"{name}.yaml"
            if not path.is_file():
                actions.append({"engine": name, "action": action, "status": "spec 不存在"})
                continue
            text = path.read_text(encoding="utf-8"); reason = (f"{action} by argo doctor --fix " f"({rec.get('reason', '')}；审计窗口 {days} 天)")
            if _re.search(r"^enabled:\s*false", text, _re.M) and action in text:
                actions.append({"engine": name, "action": action, "status": "已停用（跳过）"})
                continue
            if _re.search(r"^enabled:\s*true", text, _re.M): text = _re.sub(r"^enabled:\s*true.*$", "enabled: false", text, count=1, flags=_re.M)
            else:
                text = _re.sub(r"^(engine_id:.*)$", r"\1\nenabled: false", text, count=1, flags=_re.M)
            if _re.search(r"^disabled_reason:", text, _re.M): text = _re.sub(r"^disabled_reason:.*$", lambda _: f"disabled_reason: {reason}", text, count=1, flags=_re.M)
            else:
                text = _re.sub(r"^(enabled: false.*)$", lambda m: f"{m.group(1)}\ndisabled_reason: {reason}", text, count=1, flags=_re.M)
            path.write_text(text, encoding="utf-8")
            actions.append({"engine": name, "action": action, "status": "已停用"})
    return {"actions": actions}
def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="源健康度审计（基于真实使用日志给出去留建议）"); parser.add_argument("--days", type=int, default=90, help="审计窗口（天），默认 90"); parser.add_argument("--json", action="store_true", help="JSON 输出")
    parser.add_argument("--verbose", action="store_true", help="显示全部明细"); parser.add_argument("--fix", action="store_true", help="执行 demote（停用）与 quarantine（隔离）")
    args = parser.parse_args(); report = audit(days=args.days, verbose=args.verbose)
    if args.fix:
        fixed = _apply_fix(report, args.days)
        if args.json:
            try:
                import cli_io
                print(cli_io.dumps(fixed))
            except ImportError:
                print(json.dumps(fixed, ensure_ascii=False, separators=(",", ":")))
        else:
            print(f"已执行 {len(fixed['actions'])} 项动作：")
            for a in fixed["actions"][:20]: print(f"  - {a['engine']}: {a['action']} → {a['status']}")
            if len(fixed["actions"]) > 20: print(f"  ... 另有 {len(fixed['actions']) - 20} 项")
            print("\n改写 spec 后请同步派生件：python3 scripts/sync_backends.py")
        return 0
    if args.json:
        try:
            import cli_io
            print(cli_io.dumps(report))
        except ImportError:
            print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    else:
        print(render(report, verbose=args.verbose))
    return 0
if __name__ == "__main__": sys.exit(main())
