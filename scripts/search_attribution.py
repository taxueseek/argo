"""search_attribution.py — 引擎级耗时归因（可观测性，不参与检索决策）。"""
from __future__ import annotations
from typing import Any, Iterable
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
DEFAULT_TOP_N = 3
def top_engine_latency(engine_latency: dict[str, Any] | None, top_n: int = DEFAULT_TOP_N) -> list[list[Any]]:
    """把 {引擎: 耗时ms} 取最慢 top_n，输出 [[引擎, 耗时ms], ...]（降序）。"""
    if not engine_latency: return []
    pairs = [(e, round(v)) for e, v in engine_latency.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    pairs.sort(key=lambda kv: (-kv[1], str(kv[0])))
    return [[e, v] for e, v in pairs[:max(0, int(top_n))]]
def usage_log_attribution(engine_latency: dict[str, Any] | None, top_n: int = DEFAULT_TOP_N, engine_outcomes: Iterable[dict[str, Any]] | None = None, decision: dict[str, Any] | None = None) -> dict[str, Any]:
    """usage_log query 流的归因字段（慢源 Top-N + 各引擎交付条数 + 失败归类）。"""
    outcomes = list(engine_outcomes) if engine_outcomes is not None else None; called, skips = split_called_and_skipped(outcomes)
    out: dict[str, Any] = {"engine_latency_top": top_engine_latency(engine_latency, top_n), "errors": 0, "failure_kinds": [], "engine_errors": {}, "engine_skips": {}}
    counts = engine_result_counts(outcomes)
    if counts: out["engine_results"] = counts
    out["failure_kinds"] = failure_kinds(called); errs = engine_errors(called); out["engine_errors"] = errs; out["errors"] = len(errs); out["engine_skips"] = engine_skips(skips); statuses = engine_error_status(called)
    if statuses: out["engine_error_status"] = statuses
    out["route"] = route_from_decision(decision); return out
def route_from_decision(decision: dict[str, Any] | None) -> dict[str, Any]:
    """路由决策要点 ``{engine, engines, confidence, domain, lang, reason}``。"""
    d = decision if isinstance(decision, dict) else {}; feats = d.get("features") if isinstance(d.get("features"), dict) else {}; engines = d.get("engines") or d.get("engines_combo") or []
    engines = [str(e) for e in engines][:6] if isinstance(engines, list) else []
    out = {"engine": d.get("engine") or (engines[0] if engines else None), "engines": engines, "confidence": d.get("confidence"), "domain": d.get("domain"), "lang": feats.get("primary_lang") or feats.get("effective_lang"), "reason": str(d.get("reason") or "")[:120]}
    return out
def split_called_and_skipped(engine_outcomes: Iterable[dict[str, Any]] | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把 outcome 分成「真调用过的」与「被调度跳过的」两组（保序）。"""
    called: list[dict[str, Any]] = []
    skips: list[dict[str, Any]] = []
    for o in (engine_outcomes or []):
        if not isinstance(o, dict): continue
        (skips if str(o.get("status") or "").startswith(engine_states.OUTCOME_SKIPPED_PREFIX) else called).append(o)
    return called, skips
def engine_skips(skips: Iterable[dict[str, Any]] | None, limit: int = 8) -> dict[str, str]:
    """按引擎提取调度跳过原因 ``{engine: "status: detail"}``（供零结果归因）。"""
    out: dict[str, str] = {}
    for o in (skips or []):
        if not isinstance(o, dict): continue
        eng = str(o.get("engine") or "").strip()
        if not eng or eng in out: continue
        detail = str(o.get("detail") or "").strip()
        out[eng] = f"{o.get('status')}: {detail[:60]}" if detail else str(o.get("status"))
        if len(out) >= limit: break
    return out
_SYNTHETIC_ENGINES: frozenset[str] = frozenset({"dead_primary", "dead_backup", "fast_backup", "slow_backup", "slow_primary", "quick_primary", "fast_primary"})
def is_synthetic_run(engines: Iterable[str] | None) -> bool:
    """这组引擎是否来自基准/测试的合成组合（有一个即判合成）。"""
    return any(str(e) in _SYNTHETIC_ENGINES for e in (engines or []))
SKIPPED_SOURCE_STATUSES: frozenset[str] = frozenset({engine_states.OUTCOME_SKIPPED_QUOTA, engine_states.OUTCOME_SKIPPED_MISSING_ENV, engine_states.OUTCOME_QUOTA_EXHAUSTED, engine_states.OUTCOME_AUTH_FAILED, engine_states.OUTCOME_SKIPPED_POLICY, engine_states.OUTCOME_SKIPPED_BUDGET, engine_states.OUTCOME_SKIPPED_CIRCUIT_OPEN})
def skipped_sources(engine_outcomes: Iterable[dict[str, Any]] | None, limit: int = 4) -> list[str]:
    """空结果时被跳过/鉴权失败的引擎名（去重、保序、限量）。"""
    out: list[str] = []
    seen: set[str] = set()
    for o in (engine_outcomes or []):
        if not isinstance(o, dict): continue
        if str(o.get("status") or "") not in SKIPPED_SOURCE_STATUSES: continue
        name = str(o.get("engine") or "?")
        if name not in seen: seen.add(name); out.append(name)
        if len(out) >= max(0, int(limit)): break
    return out
def zero_result_recovery_note(recovery: Any, engine_outcomes: Iterable[dict[str, Any]] | None) -> str | None:
    """恢复链触发但没救回来时的局限声明；不需要声明时返回 None。"""
    if not isinstance(recovery, dict) or not recovery.get("triggered") \
            or recovery.get("recovered"):
        return None
    note = recovery.get("note") or "no note"; skipped = skipped_sources(engine_outcomes)
    if skipped: return ("recovery triggered but no usable strategy (" f"{note}); empty results came from skipped/failed sources " f"({', '.join(skipped)}) — see failures; this is not necessarily " "a no-recall query")
    return ("recovery triggered but no usable strategy (" f"{note}); empty results likely mean the query had no recall — " "try rephrasing")
def engine_result_counts(engine_outcomes: Iterable[dict[str, Any]] | None, limit: int = 8) -> dict[str, int]:
    """每个引擎交付的有效结果条数 {引擎: 条数}，与 engine_latency_top 配对读。"""
    out: dict[str, int] = {}
    for o in (engine_outcomes or []):
        if not isinstance(o, dict) or not o.get("engine"): continue
        n = o.get("results_count"); n = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0; name = str(o["engine"])
        if name in out: out[name] = max(out[name], n)
        elif len(out) < max(0, int(limit)): out[name] = n
    return out
def _failure_rows(engine_outcomes: Iterable[dict[str, Any]] | None, limit: int = 8) -> list[dict[str, Any]]:
    try:
        from output_transparency import build_failures
    except ImportError:  # pragma: no cover - 单文件分发时的降级
        return []
    return build_failures({"engine_outcomes": list(engine_outcomes or [])}, limit=limit)
def failure_kinds(engine_outcomes: Iterable[dict[str, Any]] | None, limit: int = 6) -> list[str]:
    """本次调用的失败类别（去重、稳定排序），写进 usage_log 供长期归因。"""
    rows = _failure_rows(engine_outcomes, limit=limit); return sorted({str(r.get("category") or "unknown") for r in rows})
def engine_errors(engine_outcomes: Iterable[dict[str, Any]] | None, limit: int = 8) -> dict[str, str]:
    """按引擎提取失败归因映射 ``{engine: "category: detail"}``，供坏例账本定责。"""
    out: dict[str, str] = {}
    for r in _failure_rows(engine_outcomes, limit=limit):
        eng = str(r.get("engine") or "").strip()
        if not eng or eng in out: continue
        cat = str(r.get("category") or "unknown").strip(); detail = str(r.get("detail") or "").strip()
        out[eng] = f"{cat}: {detail[:80]}" if detail else cat
    return out
def engine_error_status(engine_outcomes: Iterable[dict[str, Any]] | None, limit: int = 8) -> dict[str, int]:
    """按引擎提取原始 HTTP 状态码 ``{engine: status}``。"""
    out: dict[str, int] = {}
    for r in _failure_rows(engine_outcomes, limit=limit):
        eng = str(r.get("engine") or "").strip(); st = r.get("http_status")
        if eng and st is not None and eng not in out: out[eng] = int(st)
    return out
def aggregate_slow_engines(rows: Iterable[dict[str, Any]], top_n: int = 5) -> list[dict[str, Any]]:
    """聚合多行日志的 engine_latency_top → 按累计耗时的慢源排行。"""
    total: dict[str, int] = {}
    peak: dict[str, int] = {}
    hits: dict[str, int] = {}
    for row in rows:
        entries = row.get("engine_latency_top")
        if not isinstance(entries, (list, tuple)): continue
        for item in entries:
            if not (isinstance(item, (list, tuple)) and len(item) == 2): continue
            eng, ms = item
            if not isinstance(eng, str) or not isinstance(ms, (int, float)) \
                    or isinstance(ms, bool):
                continue
            total[eng] = total.get(eng, 0) + int(ms); peak[eng] = max(peak.get(eng, 0), int(ms)); hits[eng] = hits.get(eng, 0) + 1
    ranked = sorted(total.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"engine": e, "total_ms": t, "max_ms": peak.get(e, 0), "queries": hits.get(e, 0)} for e, t in ranked[:max(0, int(top_n))]]
