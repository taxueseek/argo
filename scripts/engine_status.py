#!/usr/bin/env python3
"""engine_status.py — 引擎状态聚合（list-engines --detail）"""
from __future__ import annotations
import sys
from pathlib import Path
from typing import Any, Iterable
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
from config import load_config, get_cost_tiers  # noqa: E402
from engine_env import env_status_for, is_engine_allowed_by_env  # noqa: E402
from engine_requires import requires_status  # noqa: E402
from engine_admission import load_admission, is_blocked, is_admitted  # noqa: E402
from engine_capabilities import capability_fields as _capability_fields  # noqa: E402
from cli_io import dumps
import engine_states
import time as _time
def _cost_tier_of(engine_id: str, tiers: dict[str, list[str]]) -> str:
    for tier in ("paid", "api", "low", "free"):
        if engine_id in (tiers.get(tier) or []): return tier
    return "free"
def _all_engine_specs(cfg: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    cfg = cfg if cfg is not None else load_config(); engines = cfg.get("engines") or {}
    return {k: v for k, v in engines.items() if isinstance(v, dict)}
def _adaptive_scores_snapshot() -> dict[str, float]:
    try:
        from adaptive import get_learner
        return dict(get_learner().get_ranking())
    except Exception:
        return {}
def _runtime_status(engine_id: str, adaptive_scores: dict[str, float] | None = None, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"breaker": None, "adaptive_score": None, "failure": None}
    try:
        from circuit_breaker import get_breaker
        st = get_breaker().status(engine_id)
        out["breaker"] = {"state": st.get("state", engine_states.BREAKER_CLOSED), "failures": st.get("failures", 0), "cooldown_remain": st.get("cooldown_remain", 0), "last_kind": st.get("last_kind")}
        if st.get("last_kind") and int(st.get("failures") or 0) > 0:
            persisted = st.get("last_attribution")
            if isinstance(persisted, dict) and persisted.get("category"): out["failure"] = persisted
            else:
                from engine_failure import explain as _explain_failure
                out["failure"] = _explain_failure(engine_id, spec=spec, output=str(st.get("last_kind") or ""))
    except Exception:
        pass
    if adaptive_scores is not None: out["adaptive_score"] = adaptive_scores.get(engine_id, 0.5)
    elif adaptive_scores is None:
        try:
            from adaptive import get_learner
            out["adaptive_score"] = get_learner().get_score(engine_id)
        except Exception:
            pass
    return out
def _state_view(engine_id: str, spec: dict[str, Any], config_enabled: bool) -> dict[str, Any] | None:
    """单引擎六层视图 + 选源硬门禁原因（只读诊断，不改变运行状态）。"""
    try:
        from engine_state_view import snapshot_engine
        snapshot = snapshot_engine(engine_id, enabled={engine_id} if config_enabled else set(), mode="auto", domain="general_search")
        out: dict[str, Any] = {
            "admissible": bool(snapshot.admissible),
            "block_reason": snapshot.block_reason,
            "reliability": round(float(snapshot.reliability), 4),
            "score": round(float(snapshot.score), 4),
            "samples": int(snapshot.samples),
            "p75_ms": snapshot.p75_ms,
        }
        try:
            from router_select import gate_reason_for
            out["gate_reason"] = gate_reason_for(engine_id, spec=spec, mode="auto")
        except Exception:
            out["gate_reason"] = None
        return out
    except Exception:
        return None
def _quota_exhausted_marks() -> dict[str, dict[str, Any]]:
    try:
        from quota import get_quota_manager
        return get_quota_manager().remote_exhausted_marks()
    except Exception:
        return {}
def engine_detail(engine_id: str, spec: dict[str, Any] | None = None, tiers: dict[str, list[str]] | None = None, adaptive_scores: dict[str, float] | None = None, quota_marks: dict[str, dict[str, Any]] | None = None, include_state_view: bool = False) -> dict[str, Any]:
    known = True
    if spec is None: specs = _all_engine_specs(); known = engine_id in specs; spec = specs.get(engine_id) or {}
    tiers = tiers if tiers is not None else get_cost_tiers(); env = env_status_for(engine_id, spec); deps = requires_status(spec); adm = load_admission(engine_id)
    blocked = is_blocked(engine_id); admitted = is_admitted(engine_id); config_enabled = bool(spec.get("enabled", True)) if known else False
    disabled_reason = str(spec.get("disabled_reason") or "").strip() if not config_enabled else ""; allowed = env["allowed_by_env"]; env_ok = env["env_ready"]; dep_ok = deps["dep_ready"]
    if quota_marks is None: quota_marks = _quota_exhausted_marks()
    quota_mark = quota_marks.get(engine_id); quota_exhausted = bool(quota_mark)
    from source_lifecycle import lifecycle_status
    lifecycle = lifecycle_status(engine_id); quarantined = lifecycle.get("state") == "quarantined"
    routable = (known and config_enabled and allowed and env_ok and dep_ok and not blocked and not quota_exhausted and not quarantined and not bool(spec.get("explicit_only"))); status = engine_states.ENGINE_STATUS_READY
    if not known: status = engine_states.ENGINE_STATUS_UNKNOWN
    elif not config_enabled: status = engine_states.ENGINE_STATUS_DISABLED
    elif not allowed: status = engine_states.ENGINE_STATUS_ENV_FILTERED
    elif not env_ok: status = engine_states.ENGINE_STATUS_MISSING_KEY
    elif not dep_ok: status = engine_states.ENGINE_STATUS_MISSING_DEP
    elif quota_exhausted: status = engine_states.ENGINE_STATUS_QUOTA_EXHAUSTED
    elif blocked or quarantined: status = engine_states.ENGINE_STATUS_BLOCKED
    elif admitted: status = engine_states.ENGINE_STATUS_ADMITTED
    else:
        status = engine_states.ENGINE_STATUS_READY  # 未验证但可用（兼容）
    return {
        "engine_id": engine_id,
        "enabled": config_enabled,
        **({"disabled_reason": disabled_reason} if disabled_reason else {}),
        "type": spec.get("type", "cli") if known else "unknown",
        "cost_tier": _cost_tier_of(engine_id, tiers),
        "status": status,
        "explicit_only": bool(spec.get("explicit_only")),
        **_capability_fields(spec),
        "env_ready": env_ok,
        "required_env": env["required_env"],
        "missing_env": env["missing_env"],
        "allowed_by_env": allowed,
        "blocked": blocked,
        "admitted": admitted,
        "routable": routable,
        "quota_exhausted": quota_exhausted,
        "quota_exhausted_until": (quota_mark or {}).get("until"),
        "quota_exhausted_reason": (quota_mark or {}).get("reason") or "",
        "quarantined": quarantined,
        "lifecycle": lifecycle,
        "dep_ready": dep_ok,
        "requires": deps["requires"],
        "missing_deps": deps["missing_deps"],
        "dep_fixes": deps["dep_fixes"],
        "admission": {"admitted_at": (adm or {}).get("admitted_at"), "stages_passed": (adm or {}).get("stages_passed") or [], "quality_score": (adm or {}).get("quality_score"), "avg_latency_ms": (adm or {}).get("avg_latency_ms"), "reason": (adm or {}).get("reason") or ""} if adm else None,
        "runtime": _runtime_status(engine_id, adaptive_scores, spec),
        **({"state_view": _state_view(engine_id, spec, config_enabled)} if include_state_view else {}),
    }
def compact_engine_row(row: dict[str, Any]) -> dict[str, Any]:
    """全量清单的瘦身投影：剥掉嵌套转储（runtime/admission），留判定面。"""
    slim: dict[str, Any] = {"engine_id": row.get("engine_id"), "enabled": row.get("enabled"), "type": row.get("type"), "cost_tier": row.get("cost_tier"), "status": row.get("status"), "explicit_only": row.get("explicit_only"), "env_ready": row.get("env_ready"), "routable": row.get("routable"), "quota_exhausted": row.get("quota_exhausted"), "quarantined": row.get("quarantined", False), "dep_ready": row.get("dep_ready")}
    for key in ("missing_env", "missing_deps", "disabled_reason"):
        if row.get(key): slim[key] = row[key]
    if row.get("input_kinds") and row.get("input_kinds") != ["text"]: slim["input_kinds"] = row["input_kinds"]
    if row.get("supports_as_of"): slim["supports_as_of"] = True
    if row.get("requires_as_of"): slim["requires_as_of"] = True
    if row.get("effect"): slim["effect"] = row["effect"]
    if row.get("quota_exhausted") and row.get("quota_exhausted_reason"): slim["quota_exhausted_reason"] = row["quota_exhausted_reason"]
    failure = (row.get("runtime") or {}).get("failure") or {}
    if failure: slim["failure"] = {"category": failure.get("category"), "evidence": failure.get("evidence")}
    return slim
COMPACT_FIELDS: tuple[str, ...] = ("engine_id", "enabled", "type", "cost_tier", "status", "explicit_only", "env_ready", "routable", "quota_exhausted", "quarantined", "dep_ready", "effect", "missing_env", "missing_deps", "disabled_reason", "quota_exhausted_reason", "failure")
def compact_engine_table(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """把逐条投影打成**列式** JSON：{"fields": [...], "rows": [[...], ...]}。"""
    cols: list[list[Any]] = []
    for r in rows: slim = compact_engine_row(r); cols.append([slim.get(f) for f in COMPACT_FIELDS])
    return {"fields": list(COMPACT_FIELDS), "rows": cols}
_DETAIL_MEMO: dict[tuple, tuple[float, list[dict[str, Any]]]] = {}
_DETAIL_MEMO_TTL_S = 1.0
def list_engines_detail(*, routable_only: bool = False, include_disabled: bool = True, engines: Iterable[str] | None = None, include_local: bool = True, include_state_view: bool = False, _force_refresh: bool = False) -> list[dict[str, Any]]:
    """引擎详细状态行。

    全量模式（无 engines 过滤、无 state_view）走 1 秒 TTL 记忆：318 个引擎逐条
    环境判定 + 熔断查询在冷进程实测 325ms，而同一进程内摘要展示与 routable
    清单会重复调用本函数。记忆口径与 config 层 memo 一致（1 秒）——窗口外
    仍全量重算，外部状态变化至多迟 1 秒。带 engines 过滤或 state_view 的
    调用不走记忆（结果集本身不同、且属诊断低频路径）。
    """
    wanted = set(engines) if engines else None
    memo_key = None
    if wanted is None and not include_state_view:
        memo_key = (bool(routable_only), bool(include_disabled), bool(include_local))
        if not _force_refresh:
            hit = _DETAIL_MEMO.get(memo_key)
            if hit is not None and _time.monotonic() - hit[0] < _DETAIL_MEMO_TTL_S:
                return [dict(r) for r in hit[1]]
    cfg = load_config(include_local=include_local); tiers = get_cost_tiers(cfg); specs = _all_engine_specs(cfg)
    adaptive_scores = _adaptive_scores_snapshot(); quota_marks = _quota_exhausted_marks(); rows = []
    for name in sorted(specs.keys()):
        if wanted is not None and name not in wanted: continue
        row = engine_detail(name, specs[name], tiers, adaptive_scores, quota_marks, include_state_view=include_state_view)
        if not include_disabled and not row["enabled"]: continue
        if routable_only and not row["routable"]: continue
        rows.append(row)
    if memo_key is not None:
        _DETAIL_MEMO[memo_key] = (_time.monotonic(), rows)
        return [dict(r) for r in rows]
    return rows
def list_routable_engine_ids() -> list[str]: return [r["engine_id"] for r in list_engines_detail(routable_only=True, include_disabled=False)]
def format_engines_table(rows: list[dict[str, Any]]) -> str:
    lines = [f"{'ENGINE':<22} {'STATUS':<14} {'TIER':<6} {'TYPE':<14} {'ROUTABLE':<8} {'ENV':<28} FAILURE", "-" * 120]
    for r in rows:
        env_note = "ok" if r["env_ready"] else ",".join(r["missing_env"][:2]) or "missing"
        failure = r.get("runtime", {}).get("failure") or {}; fail_note = ""
        if r.get("quota_exhausted"):
            reason = (r.get("quota_exhausted_reason") or "").replace("\n", " ")
            fail_note = f"quota_exhausted: {reason[:40]}".strip(": ")
        elif failure:
            cat = failure.get("category") or ""
            ev = (failure.get("evidence") or "").replace("\n", " ")[:40]
            fail_note = f"{cat}: {ev}".strip(": ")
        lines.append(f"{r['engine_id']:<22} {r['status']:<14} {r['cost_tier']:<6} " f"{str(r['type']):<14} {str(r['routable']):<8} {env_note:<28} {fail_note}")
    lines.append(f"\n总计 {len(rows)} · routable={sum(1 for r in rows if r['routable'])}"); return "\n".join(lines)
def _cli() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Argo 引擎状态"); parser.add_argument("--json", action="store_true"); parser.add_argument("--routable-only", action="store_true"); parser.add_argument("--engine", help="只看单个引擎"); parser.add_argument("--state-view", action="store_true", help="单引擎附加六层状态视图与选源硬门禁原因")
    args = parser.parse_args()
    if args.engine: rows = [engine_detail(args.engine, include_state_view=args.state_view)]
    else:
        rows = list_engines_detail(routable_only=args.routable_only, include_state_view=args.state_view)
    if args.json: print(dumps(rows if len(rows) != 1 else rows[0]))
    else:
        print(format_engines_table(rows))
if __name__ == "__main__": _cli()
