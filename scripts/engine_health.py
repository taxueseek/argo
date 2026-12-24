#!/usr/bin/env python3
"""engine_health.py — 引擎运行时健康画像（失效证据的一等公民化）。"""
from __future__ import annotations
import argparse, json, sys, time
from pathlib import Path
from typing import Any
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_io import dumps  # noqa: E402
from circuit_breaker import AUTH_DISABLE_AFTER  # noqa: E402
import engine_states
def _verdict(st: dict[str, Any]) -> tuple[str, str]:
    state = st.get("state", engine_states.BREAKER_CLOSED)
    if st.get("auth_disabled") or (state == engine_states.BREAKER_DISABLED and st.get("auth_streak", 0) >= AUTH_DISABLE_AFTER): cat = (st.get("last_attribution") or {}).get("category") or engine_states.FAILURE_AUTH; return (engine_states.HEALTH_AUTH_DOWN, f"结构性失败（{cat}）已停用：修凭证/改代码后 " f"`argo engine revive <name>` 或换 key 自动恢复")
    if st.get("suspected_stale"): return (engine_states.HEALTH_SUSPECT, "疑似失效：历史常非空，近期连续空结果且跨查询（上游退役/改版" "被吞成空结果的典型形态），已降权；一次真实成功即解除")
    if state == engine_states.BREAKER_DISABLED: return (engine_states.HEALTH_AUTO_DISABLED, "连续失败达阈值已自动禁用；1h 后自动探测回归，" "`argo engine revive <name>` 可提前复活")
    # status() 给出 cooldown_remain；open 落盘但冷却已过 = 下次调用即探测，不是「正在冷却」。缺该键（原始状态字典）按仍在冷却处理。
    if state == engine_states.BREAKER_OPEN and (st.get("cooldown_remain", 1) or 0) > 0: return (engine_states.HEALTH_FLAPPING, "处于熔断冷却（瞬时类，60s 后自动探测）")
    failures = int(st.get("failures") or 0)
    if failures > 0: return (engine_states.HEALTH_WATCH, f"近期有 {failures} 次失败（未熔断），观察")
    return (engine_states.HEALTH_UNKNOWN, "无失败记录（低流量或一直健康；证据不足不下结论）")
def picture() -> dict[str, dict[str, Any]]:
    """全引擎运行时画像：只含熔断器里有证据的引擎（无证据不进画像）。"""
    from circuit_breaker import get_breaker
    br = get_breaker()
    out: dict[str, dict[str, Any]] = {}
    for eng in br.snapshot().keys():
        st = br.status(eng); verdict, reason = _verdict(st)
        if verdict == engine_states.HEALTH_UNKNOWN and not st.get("failures"): continue
        out[eng] = {"verdict": verdict, "reason": reason, "state": st.get("state", engine_states.BREAKER_CLOSED), "failures": int(st.get("failures") or 0), "opens": int(st.get("opens") or 0), "auth_streak": int(st.get("auth_streak") or 0), "last_kind": st.get("last_kind"), "last_attribution": st.get("last_attribution"), "last_fail": st.get("last_fail"), "suspected_stale": bool(st.get("suspected_stale")), "auth_disabled": bool(st.get("auth_disabled"))}
    return out
def summary() -> dict[str, Any]:
    """分诊汇总：按严重度排序的问题源 + 各类计数。"""
    pic = picture()
    counts: dict[str, int] = {}
    for v in pic.values(): counts[v["verdict"]] = counts.get(v["verdict"], 0) + 1
    offenders = sorted(pic.items(), key=lambda kv: (engine_states.health_severity_index(kv[1]["verdict"]), -(kv[1].get("failures") or 0)))
    return {"generated_at": time.time(), "engines_with_evidence": len(pic), "counts": counts, "offenders": [{"engine": eng, **info} for eng, info in offenders if info["verdict"] != engine_states.HEALTH_WATCH], "watch_count": counts.get(engine_states.HEALTH_WATCH, 0)}
def _render_text(rep: dict[str, Any]) -> str:
    lines: list[str] = []
    counts = rep["counts"]
    if not counts: lines.append("熔断器无任何失效证据（全部引擎健康或从未被踩到）。"); return "\n".join(lines)
    head = "、".join(f"{k} {v}" for k, v in counts.items()); lines.append(f"引擎运行时画像（零请求，来自熔断器落盘）：{head}")
    for o in rep["offenders"]:
        attr = o.get("last_attribution") or {}
        detail = str(attr.get("detail") or attr.get("reason") or "")[:60]
        last = time.strftime("%m-%d %H:%M", time.localtime(o["last_fail"])) \
            if o.get("last_fail") else "?"
        lines.append(f"  [{o['verdict']}] {o['engine']}  " f"fail={o['failures']} opens={o['opens']} last={last}" + (f"  {detail}" if detail else "")); lines.append(f"      {o['reason']}")
    return "\n".join(lines)
def _baseline_path(override: str | Path | None = None) -> Path:
    if override: return Path(override)
    import argo_paths as _paths
    return _paths.state_path("engine_health_baseline.json")
def _load_baseline(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8")); return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
def _save_baseline(path: Path, pic: dict[str, dict[str, Any]]) -> None:
    import argo_paths as _paths
    from engine_fingerprint import compute_engine_fingerprint
    snap = {eng: {"verdict": info["verdict"], "failures": info.get("failures", 0), "env_fp": compute_engine_fingerprint(eng)} for eng, info in pic.items()}
    _paths.atomic_write_json(path, {"generated_at": time.time(), "engines": snap})
def diff_regressions(*, baseline_path: str | Path | None = None, save_baseline: bool = False) -> dict[str, Any]:
    """对比当前健康画像与上次基线，只报告真回归与已恢复引擎。"""
    path = _baseline_path(baseline_path); prev_doc = _load_baseline(path)
    prev_engines: dict[str, dict[str, Any]] = prev_doc.get("engines") or {}
    cur = picture()
    regressions: list[dict[str, Any]] = []
    recovered: list[dict[str, Any]] = []
    for eng, info in cur.items():
        cur_v = info["verdict"]
        if cur_v in (engine_states.HEALTH_WATCH, engine_states.HEALTH_UNKNOWN): continue
        prev = prev_engines.get(eng) or {}; prev_v = prev.get("verdict") or engine_states.HEALTH_UNKNOWN; cur_rank = engine_states.health_severity_index(cur_v); prev_rank = engine_states.health_severity_index(prev_v)
        if prev_v in (engine_states.HEALTH_WATCH, engine_states.HEALTH_UNKNOWN) or cur_rank < prev_rank: regressions.append({"engine": eng, "previous_verdict": prev_v, "current_verdict": cur_v, "failures": info.get("failures", 0), "reason": info.get("reason", ""), "last_attribution": info.get("last_attribution")})
    for eng, prev in prev_engines.items():
        prev_v = prev.get("verdict") or engine_states.HEALTH_UNKNOWN
        if prev_v in (engine_states.HEALTH_WATCH, engine_states.HEALTH_UNKNOWN): continue
        cur_info = cur.get(eng); cur_v = (cur_info or {}).get("verdict") or engine_states.HEALTH_UNKNOWN
        if cur_info is None or engine_states.health_severity_index(cur_v) > engine_states.health_severity_index(prev_v): recovered.append({"engine": eng, "previous_verdict": prev_v, "current_verdict": cur_v})
    regressions.sort(key=lambda r: (engine_states.health_severity_index(r["current_verdict"]), -int(r.get("failures") or 0)))
    recovered.sort(key=lambda r: r["engine"])
    if save_baseline: _save_baseline(path, cur)
    return {"generated_at": time.time(), "baseline_exists": bool(prev_doc), "baseline_generated_at": prev_doc.get("generated_at"), "baseline_saved": bool(save_baseline), "regression_count": len(regressions), "recovered_count": len(recovered), "regressions": regressions, "recovered": recovered}
def _render_regressions_text(rep: dict[str, Any]) -> str:
    lines: list[str] = []
    if not rep["regressions"] and not rep["recovered"]: note = "（首次建立基线）" if not rep["baseline_exists"] else ""; lines.append(f"无新增回归或恢复引擎{note}。"); return "\n".join(lines)
    lines.append(f"引擎健康回归差分：新增回归 {rep['regression_count']} · 已恢复 {rep['recovered_count']}")
    for r in rep["regressions"]:
        lines.append(f"  [回归] {r['engine']}  {r['previous_verdict']} → {r['current_verdict']}  " f"fail={r['failures']}")
        if r.get("reason"): lines.append(f"      {r['reason']}")
    for r in rep["recovered"]: lines.append(f"  [恢复] {r['engine']}  {r['previous_verdict']} → {r['current_verdict']}")
    return "\n".join(lines)
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="argo engine-health", description="引擎运行时健康画像（零请求，来自熔断器落盘证据）"); ap.add_argument("--json", action="store_true", help="JSON 输出"); ap.add_argument("--engine", default=None, help="只看指定引擎（诊断单源；默认全量分诊）")
    ap.add_argument("--regressions", action="store_true", help="对比上次健康基线，只输出真回归与已恢复引擎"); ap.add_argument("--save-baseline", action="store_true", help="将当前健康画像写入基线（可与 --regressions 合用）")
    ap.add_argument("--baseline-path", default=None, help="自定义基线文件路径（测试用）"); args = ap.parse_args(argv)
    if args.regressions or args.save_baseline: rep = diff_regressions(baseline_path=args.baseline_path, save_baseline=args.save_baseline); print(dumps(rep) if args.json else _render_regressions_text(rep)); return 0
    rep = summary()
    if args.engine:
        rep["offenders"] = [o for o in rep["offenders"] if o.get("engine") == args.engine]; single = picture().get(args.engine)
        rep["single"] = single or {"verdict": engine_states.HEALTH_UNKNOWN, "reason": "熔断器无该引擎的失效证据（低流量或一直健康）"}
        if args.json: print(dumps(rep))
        else:
            s = rep["single"]; print(f"[{s['verdict']}] {args.engine}\n  {s['reason']}")
        return 0
    print(dumps(rep) if args.json else _render_text(rep)); return 0
if __name__ == "__main__": sys.exit(main())
