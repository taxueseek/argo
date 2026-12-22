#!/usr/bin/env python3
"""research_gates.py — dossier 可判定检查。"""
from __future__ import annotations
import re
from collections import Counter
from typing import Any
from urllib.parse import urlparse
import engine_states
from research_dossier import coverage_reason_detail
def _host_of(url: str) -> str:
    if not url: return ""
    try:
        host = urlparse(url).netloc.lower().split(":", 1)[0]
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host
def _check_source_diversity(sources: list[dict[str, Any]]) -> dict[str, Any]:
    hosts = []
    for s in sources:
        if not isinstance(s, dict): continue
        host = _host_of(s.get("url") or "")
        if host: hosts.append(host)
    if len(hosts) < 3: return {"triggered": False, "max_share": 0.0, "max_host": ""}
    counts = Counter(hosts); max_host, max_count = counts.most_common(1)[0]; share = max_count / len(hosts)
    return {"triggered": share > 0.6, "max_share": round(share, 3), "max_host": max_host}
def _check_freshness(sources: list[dict[str, Any]]) -> dict[str, Any]:
    now_ts = __import__("time").time(); stale_count = 0; total = 0
    for s in sources:
        if not isinstance(s, dict): continue
        total += 1; date_str = (s.get("published_time") or s.get("modified_time") or s.get("date") or "")
        if not date_str: continue
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            age_days = (datetime.now(timezone.utc) - dt).days
            if age_days > 365: stale_count += 1
        except Exception:
            continue
    if total < 2: return {"triggered": False, "stale_ratio": 0.0, "stale_count": 0}
    ratio = stale_count / total
    return {"triggered": ratio > 0.5, "stale_ratio": round(ratio, 3), "stale_count": stale_count}
def _check_fact_consistency(dossier: dict[str, Any]) -> dict[str, Any]:
    fa = dossier.get("fact_alignment") or {}; conflicts = fa.get("fact_conflicts") or []
    return {"triggered": len(conflicts) >= 2, "conflict_count": len(conflicts)}
def evaluate_dossier_gates(dossier: dict[str, Any]) -> dict[str, Any]:
    """对取证包跑可判定谓词。返回 passed / conclusion_cap / failures / warnings。"""
    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    sources = dossier.get("sources") or dossier.get("citations") or []; url_count = sum(1 for s in sources if isinstance(s, dict) and s.get("url"))
    if url_count == 0: failures.append({"id": "no_sources", "detail": "可用 URL 为 0"})
    uncovered = [cm for cm in (dossier.get("coverage_map") or []) if isinstance(cm, dict) and cm.get("status") == engine_states.COVERAGE_NOT_COVERED]
    if uncovered:
        # 2026-12-22：失败项必须说清「为什么没覆盖」并给出可执行动作。三态 status
        # 只有结论，而 no_results 与 no_primary 的下一步相反（前者换源扩查询，
        # 后者抓原文），只给维度名会让 Agent 只能猜。
        def _infer_reason_code(cm: dict[str, Any]) -> str:
            explicit = str(cm.get("reason_code") or "")
            if explicit:
                return explicit
            if int(cm.get("result_count") or 0) == 0:
                return engine_states.COVERAGE_REASON_NO_RESULTS
            return engine_states.COVERAGE_REASON_NO_PRIMARY

        reasons: dict[str, str] = {}
        actions: list[str] = []
        for idx_cm, cm in enumerate(uncovered, 1):
            base_key = str(cm.get("dimension") or cm.get("sub_query") or "?")
            key = base_key
            if key in reasons:
                sub_q = str(cm.get("sub_query") or "").strip()
                key = f"{base_key} ({sub_q})" if sub_q and f"{base_key} ({sub_q})" not in reasons else f"{base_key}#{idx_cm}"
            code = _infer_reason_code(cm)
            reasons[key] = code
            _why, action = coverage_reason_detail(code)
            if action and action not in actions:
                actions.append(action)
        failures.append({
            "id": "uncovered_dimensions",
            "detail": "、".join(str(cm.get("dimension") or cm.get("sub_query") or "?")
                                for cm in uncovered[:8]),
            "count": len(uncovered),
            "reasons": reasons,
            "next_evidence_action": "；".join(actions),
        })
    fetch_required = bool(dossier.get("fetch_required")); verify_report = dossier.get("verify") or {}
    verified = bool(verify_report.get("verified")) if isinstance(verify_report, dict) \
        else bool(verify_report)
    if not verified: el = dossier.get("evidence_loop") or {}; verified = int(el.get("verified_count") or 0) > 0
    if fetch_required and not verified: failures.append({"id": "fetch_required_unverified", "detail": "高后果取证尚未 --verify / fetch"})
    fa = dossier.get("fact_alignment") or {}; conflicts = fa.get("fact_conflicts") or []
    if conflicts: warnings.append({"id": "fact_conflicts", "detail": f"{len(conflicts)} 组事实冲突未校准", "count": len(conflicts)})
    diversity = _check_source_diversity(sources)
    if diversity["triggered"]: warnings.append({"id": "low_source_diversity", "detail": (f"单一域名 {diversity['max_host']} 占比 " f"{diversity['max_share']:.0%}，来源多样性不足"), "max_host": diversity["max_host"], "max_share": diversity["max_share"]})
    # 单引擎塌缩（2026-12-22）：检索只落在 1 个引擎上时，`gaps` 里只有一句
    # 「来源多样性不足」，而 gaps 不进 quality_gate_results——只看 gate 的消费方
    # 完全看不到检索塌缩这一「结论为什么不可信」的直接原因。
    #
    # 判据是**整包口径**（`source_distribution` 的引擎数），不是逐维度：单维度
    # 只走一个引擎是正常的（比如指定了 priority_sources 的包），而整包只有一个
    # 引擎说明这次取证没有任何第二视角。与 low_source_diversity 的区别：那条判
    # 域名占比（同域多篇），本条判引擎数（换引擎能不能拿到别的视角）。
    _dist = dossier.get("source_distribution") or {}
    if isinstance(_dist, dict) and len(_dist) == 1:
        _only = next(iter(_dist))
        warnings.append({
            "id": "single_engine_collapse",
            "detail": f"整包来源只有 1 个引擎（{_only}），无第二视角可交叉印证",
            "engines": [_only],
            "engine_count": 1,
        })
    freshness = _check_freshness(sources)
    if freshness["triggered"]: warnings.append({"id": "stale_content_heavy", "detail": (f"过时内容占比 {freshness['stale_ratio']:.0%}" f"（{freshness['stale_count']} 条），时效性不足"), "stale_ratio": freshness["stale_ratio"], "stale_count": freshness["stale_count"]})
    consistency = _check_fact_consistency(dossier)
    if consistency["triggered"]: warnings.append({"id": "fact_consistency_low", "detail": (f"{consistency['conflict_count']} 组事实冲突未校准，" f"结论可靠性不足"), "conflict_count": consistency["conflict_count"]})
    rec = dossier.get("recomputed_values") or []
    if dossier.get("recompute_expected") and not rec: warnings.append({"id": "recompute_skipped", "detail": "工作包声明 recompute 但未运行（未授权或执行失败）"})
    elif rec:
        snippet_nums: set[float] = set()
        try:
            from recompute import extract_values as _extract
        except ImportError:
            _extract = None
        for s in (dossier.get("sources") or []):
            if not isinstance(s, dict): continue
            text = f"{s.get('title') or ''} {s.get('snippet') or ''}"
            if _extract is not None: snippet_nums.update(_extract(text))
        for rv in rec:
            if not rv.get("ok") or not rv.get("values"): continue
            if snippet_nums and not (set(rv["values"]) & snippet_nums): warnings.append({"id": "recompute_conflict", "detail": (f"重算值 {rv['values']} 与检索来源数字无交集" f"（包 {rv.get('package_id') or '?'}），以重算为准")})
    grades = dossier.get("source_grades") or {}
    if grades:
        leads = dossier.get("source_leads") or dossier.get("verification_records") or []; has_primary = any(isinstance(r, dict) and r.get("evidence_tier") == "primary" for r in leads); local_primary = bool(dossier.get("local_sources"))
        if not has_primary and not local_primary: warnings.append({"id": "no_primary_sources", "detail": "有 source_grades 但零一手命中"})
    if dossier.get("stall_state") and isinstance(dossier["stall_state"], dict):
        if dossier["stall_state"].get("stop_recommended"): warnings.append({"id": "coverage_stalled", "detail": (f"研究覆盖连续停滞（{dossier['stall_state'].get('stop_reason') or 'coverage_stalled'}），" "建议停止扩展检索并直接基于现有已验证证据收尾汇总")})
    from research_control import apply_search_control_gates
    apply_search_control_gates(dossier, failures, warnings)
    if failures: cap = engine_states.CONCLUSION_CAP_LOW
    elif warnings: cap = engine_states.CONCLUSION_CAP_MEDIUM
    else:
        cap = engine_states.CONCLUSION_CAP_HIGH
    out = {"passed": not failures, "conclusion_cap": cap, "failures": failures, "warnings": warnings}
    for failure in failures:
        if failure.get("conclusion_label") == "未知": out["conclusion_label"] = "未知"; break
    stall = dossier.get("stall_state")
    if isinstance(stall, dict) and stall.get("stop_recommended"): out["stop_recommended"] = True; out["stop_reason"] = str(stall.get("stop_reason") or "coverage_stalled")
    return out
class CoverageStallTracker:
    """研究覆盖高水位线停滞传感器。"""
    def __init__(self, max_stalled_rounds: int = 2) -> None:
        self._max_stalled_rounds = max(0, int(max_stalled_rounds)); self._stalled_rounds = 0; self._stopped = False
        self._seen_opened: set[str] = set()
        self._seen_slots: set[str] = set()
        self._seen_facts: set[str] = set()
        self._task_bindings: list[dict[str, str]] = []
    def bind_evidence(self, task_id: str, evidence_id: str, relation: str = "supports") -> None:
        rel = relation if relation in ("supports", "contradicts", "context") else "context"
        rec = {"task_id": str(task_id), "evidence_id": str(evidence_id), "relation": rel}
        if rec not in self._task_bindings: self._task_bindings.append(rec)
    @property
    def task_bindings(self) -> list[dict[str, str]]: return list(self._task_bindings)
    def observe_round(self, *, opened_urls: list[str] | set[str] = (), covered_slots: list[str] | set[str] = (), grounded_facts: list[str] | set[str] = ()) -> dict[str, Any]:
        """记录一轮完整检索波次的结果快照，返回停滞状态与增量统计。"""
        opened = {str(u).strip() for u in opened_urls if str(u).strip()}; slots = {str(s).strip() for s in covered_slots if str(s).strip()}
        facts = {str(f).strip() for f in grounded_facts if str(f).strip()}; new_opened = opened - self._seen_opened; new_slots = slots - self._seen_slots; new_facts = facts - self._seen_facts; self._seen_opened.update(opened)
        self._seen_slots.update(slots); self._seen_facts.update(facts)
        if new_opened or new_slots or new_facts: self._stalled_rounds = 0
        elif self._max_stalled_rounds > 0: self._stalled_rounds += 1
        if self._max_stalled_rounds > 0 and self._stalled_rounds >= self._max_stalled_rounds: self._stopped = True
        return {"new_opened_count": len(new_opened), "new_slots_count": len(new_slots), "new_facts_count": len(new_facts), "stalled_rounds": self._stalled_rounds, "stop_recommended": self._stopped, "stop_reason": f"coverage_stalled_x{self._stalled_rounds}" if self._stopped else "", "total_opened": len(self._seen_opened), "total_slots": len(self._seen_slots), "total_facts": len(self._seen_facts)}
    def export_state(self) -> dict[str, Any]:
        """导出可 JSON 持久化的传感器状态（跨进程轮次续算用）。"""
        return {"seen_opened": sorted(self._seen_opened), "seen_slots": sorted(self._seen_slots), "seen_facts": sorted(self._seen_facts), "stalled_rounds": self._stalled_rounds, "stopped": self._stopped, "max_stalled_rounds": self._max_stalled_rounds}
    def restore_state(self, state: dict[str, Any]) -> None:
        """从 export_state 的产物恢复传感器状态；非法字段按缺省处理。"""
        self._seen_opened = {str(u) for u in (state.get("seen_opened") or [])}; self._seen_slots = {str(s) for s in (state.get("seen_slots") or [])}; self._seen_facts = {str(f) for f in (state.get("seen_facts") or [])}
        try:
            self._stalled_rounds = max(0, int(state.get("stalled_rounds") or 0))
        except (TypeError, ValueError):
            self._stalled_rounds = 0
        self._stopped = bool(state.get("stopped"))
        try:
            self._max_stalled_rounds = max(0, int(state.get("max_stalled_rounds")))
        except (TypeError, ValueError):
            self._max_stalled_rounds = max(0, int(self._max_stalled_rounds))
