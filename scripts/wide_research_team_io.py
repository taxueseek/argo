#!/usr/bin/env python3
"""wide_research_team_io.py — 团队式分阶段子智能体编排与上下文交接（供 wide_research.py 调用）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clifford_interaction import (  # noqa: E402
    analyze_tracks_clifford, attach_source_keys, build_worker_context_packet,
    clifford_enabled, team_roles_enabled,
)
from clifford_team import (  # noqa: E402
    assign_team_roles, build_team_worker_prompt, role_prompt_directive,
)


def _load_prior_results(run_dir: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    tdir = run_dir / "tracks"
    if not tdir.is_dir():
        return out
    for fp in sorted(tdir.glob("*.json")):
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                tid = str(raw.get("track_id") or fp.stem)
                out.append({
                    "track_id": tid, "summary": str(raw.get("summary") or ""),
                    "findings": [str(x) for x in (raw.get("findings") or [])][:8],
                    "finding_urls": [str(x) for x in (raw.get("finding_urls") or [])][:8],
                    "sources": [s for s in (raw.get("sources") or []) if isinstance(s, dict) and s.get("url")][:8],
                    "error": str(raw.get("error") or ""), "gaps": list(raw.get("gaps") or [])[:6],
                    "depends_on": list(raw.get("depends_on") or []),
                })
        except Exception:
            continue
    return out


def _build_stage_team_state(
    all_results: list[dict[str, Any]],
    *,
    question: str,
    planned: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """汇总已完成轨道，产出 Clifford 几何分析 + 每个待派 worker 的个性化上下文包。

    上下文包含：全局共识核心、活跃 wedge 张力、正交盲区方向、GGR 高密度证据锚点（带账本 URL 映射）。
    """
    if not clifford_enabled() or len([r for r in all_results if not r.get("error")]) < 2:
        return None, {}
    analysis = analyze_tracks_clifford(all_results, question=question)
    flat_sources: list[dict[str, Any]] = []
    for r in all_results:
        for s in r.get("sources") or []:
            if isinstance(s, dict) and s.get("url"):
                # 保留原 key/url：analysis 的 ggr_source_scores 按 src.key || url 建索引，
                # 另起 U1.. 编号会让 context packet 的 GGR 证据锚点永远查不到分值。
                key = str(s.get("key") or s.get("url") or f"U{len(flat_sources) + 1}")
                flat_sources.append({**s, "key": key})
    packets: dict[str, str] = {}
    if planned:
        for tr in planned:
            tid = str(tr.get("id") or "")
            role = str(tr.get("role") or "") if team_roles_enabled() else ""
            pkts_text = build_worker_context_packet(analysis, tid, role=role, sources=flat_sources, max_chars=1000)
            packets[tid] = pkts_text
    return analysis, packets


def _decorate_tracks_for_host_dispatch(
    batch: list[dict[str, Any]],
    *,
    question: str,
    stage_index: int,
    all_prior_results: list[dict[str, Any]],
    packets: dict[str, str],
) -> list[dict[str, Any]]:
    """为 stage 子命令输出可直接交给宿主 Task/Agent 工具派发的 prompt 与角色字段。"""
    out: list[dict[str, Any]] = []
    for tr in batch:
        item = dict(tr)
        role = item.get("role") or ("primary_retriever" if team_roles_enabled() else "")
        if team_roles_enabled():
            item["role"] = role
            item["role_directive"] = item.get("role_directive") or role_prompt_directive(role)
        item["worker_prompt"] = build_team_worker_prompt(
            item, question, stage_index=stage_index,
            upstream_results=all_prior_results, clifford_packet=packets.get(item["id"], ""),
            max_sources=8,
        ) if (clifford_enabled() or team_roles_enabled()) else ""
        out.append(item)
    return out


def _resolve_stage_run_dir(raw: str) -> Path | None:
    if not raw:
        return None
    rd = Path(raw).expanduser()
    (rd / "tracks").mkdir(parents=True, exist_ok=True)
    return rd


def _cmd_stage_impl(args: Any, *, stage_index_override: int = 0, preset_tracks_fn: Any, normalize_tracks_fn: Any, stage_tracks_fn: Any, dumps_fn: Any, valid_presets: Any) -> int:
    preset = (getattr(args, "preset", "") or "").strip().lower()
    run_dir = _resolve_stage_run_dir(getattr(args, "run_dir", "") or "")
    if preset in valid_presets:
        question = (getattr(args, "question", "") or "").strip()
        if not question:
            print(f"wide_research: --preset {preset} 需要提供 --question <目标主题>", file=sys.stderr)
            return 2
        tracks = preset_tracks_fn(preset, question, args.max_tracks)
    else:
        if not getattr(args, "tracks", ""):
            print("wide_research: 需要提供 --tracks 或 --preset <industry|tech|academic|general> --question <目标主题>", file=sys.stderr)
            return 2
        tracks = normalize_tracks_fn(args.tracks, args.max_tracks)
    if len(tracks) < 2:
        print("wide_research: 至少需要两条有效轨道（id/title/question）", file=sys.stderr)
        return 2
    if team_roles_enabled():
        tracks = assign_team_roles(tracks)
    stages, warnings = stage_tracks_fn(tracks)
    prior_real = _load_prior_results(run_dir) if run_dir is not None else []
    stage_index = max(0, int(stage_index_override))
    q = (getattr(args, "question", "") or "").strip() or str(tracks[0]["question"])
    _cl, packets = _build_stage_team_state(prior_real, question=q, planned=tracks)

    stages_out = []
    for si, st in enumerate(stages):
        decorated = _decorate_tracks_for_host_dispatch(
            st, question=q, stage_index=si, all_prior_results=prior_real, packets=packets,
        )
        stages_out.append({
            "stage_index": si, "track_ids": [t["id"] for t in st],
            "clifford_context_active": bool(si > 0 and any(packets.values())),
            "dispatch_tracks": decorated,
        })
    done_all = stage_index >= len(stages)
    payload: dict[str, Any] = {
        "stages": [[t["id"] for t in st] for st in stages],
        "tracks": tracks,
        "warnings": warnings,
        "team_mode": "clifford_role_team" if (clifford_enabled() or team_roles_enabled()) else "legacy_parallel",
        "team_roles": {t["id"]: t.get("role", "") for t in tracks},
        "current_stage_index": stage_index,
        "stages_total": len(stages),
        "all_stages_complete": done_all,
        "current_stage": None if done_all else stages_out[stage_index],
        "dispatch_tracks": [] if done_all else stages_out[stage_index]["dispatch_tracks"],
        "remaining_stages": [s["track_ids"] for s in stages_out[stage_index + 1:]] if not done_all else [],
        "stages_detail": stages_out,
        "hint": "将 current_stage.dispatch_tracks 的每条 worker_prompt 作为并行子智能体派发；产出写入 <run-dir>/tracks/<track_id>.json 后，用同一命令加 --stage-index +1 获取下一阶段带 Clifford 上下文与上游交接的 prompt；all_stages_complete=true 后运行 followup 与 merge。",
    }
    if run_dir is not None:
        payload["run_dir"] = str(run_dir)
        (run_dir / "team_plan.json").write_text(json.dumps({"question": q, "tracks": tracks, "preset": preset}, ensure_ascii=False, indent=2), encoding="utf-8")
    if preset:
        payload["preset"] = preset
        if preset == "industry":
            payload["protocol_ref"] = "references/domain-industry.md"
    print(dumps_fn(payload))
    return 0




def decorate_followups_for_host(
    follow_ups: list[dict[str, Any]], results: list[dict[str, Any]],
    clifford_a: dict[str, Any] | None, q: str, max_sources: int = 8,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in follow_ups:
        it = dict(item)
        tid = it["id"]
        pkt = build_worker_context_packet(clifford_a, tid, role=it.get("role", ""), sources=[s for r in results for s in (r.get("sources") or []) if isinstance(s, dict)]) if clifford_a else ""
        it["clifford_context"] = pkt
        it["worker_prompt"] = build_team_worker_prompt(it, q, stage_index=1, upstream_results=results, clifford_packet=pkt, max_sources=max_sources)
        out.append(it)
    return out




def run_merge_command(args: Any, deps: Any) -> int:
    run_dir = Path(args.run_dir).expanduser()
    tracks = deps.normalize_tracks(args.tracks, 9) if args.tracks else []
    if not tracks and (run_dir / "team_plan.json").is_file():
        try:
            saved_plan = json.loads((run_dir / "team_plan.json").read_text(encoding="utf-8"))
            tracks = deps.normalize_tracks(saved_plan.get("tracks") or [], 9)
            if not getattr(args, "question", ""):
                args.question = str(saved_plan.get("question") or "")
            if not getattr(args, "preset", "") and saved_plan.get("preset"):
                args.preset = str(saved_plan["preset"])
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    results = deps.load_track_results(run_dir, tracks or None)
    # 补漏轨道产出（<run-dir>/tracks/<followup-id>.json）不在原始 tracks 列表内，显式纳入审计
    tdir = run_dir / "tracks"
    known_tids = {r["track_id"] for r in results}
    extra_specs: list[dict[str, Any]] = []
    if (run_dir / "followup_tracks.json").is_file():
        try:
            extra_specs = json.loads((run_dir / "followup_tracks.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            extra_specs = []
    extra_ids = {str(s.get("id")) for s in extra_specs if s.get("id")} - known_tids
    if tdir.is_dir():
        for fp in sorted(tdir.glob("*.json")):
            tid_stem = fp.stem
            if tid_stem in known_tids or (tid_stem not in extra_ids and not tid_stem.startswith("wedge-reconcile")):
                continue
            try:
                raw_row = json.loads(fp.read_text(encoding="utf-8"))
                # 兼容子代理返回驼峰 trackId 或 sources[].sourceType 的契约
                if isinstance(raw_row, dict) and not raw_row.get("track_id") and raw_row.get("trackId"):
                    raw_row["track_id"] = str(raw_row["trackId"])
                norm = deps.normalize_track_result(raw_row, raw_row.get("track_id") or tid_stem)
                spec = next((s for s in extra_specs if str(s.get("id")) == tid_stem), {})
                mode = spec.get("clifford_mode") or raw_row.get("clifford_mode")
                if mode:
                    norm["clifford_mode"] = str(mode)
                if spec.get("role") or raw_row.get("role"):
                    norm["role"] = str(spec.get("role") or raw_row.get("role"))
                if norm.get("sources") or norm.get("error"):
                    results.append(norm)
                    known_tids.add(norm["track_id"])
            except (OSError, json.JSONDecodeError):
                continue
    sources, ledger = deps.build_ledger(results); independence = deps.cluster_sources(sources); deps.annotate_source_independence(ledger, independence); loaded = deps._load_synthesis_inputs(args)
    if loaded is None: return 2
    summary, answer, caveats, unanswered = loaded; pointer_only = bool(getattr(args, "pointer_only", False)); write_report = bool(args.write_report or pointer_only)
    if write_report and not answer:
        answer = "\n\n".join(
            f"### {row['track_id']}\n{row['summary']}"
            + ("".join(f"\n- {f}" for f in row["findings"]))
            for row in ledger if not row["error"]
        )
    cite_bind: dict[str, Any] | None = None
    cite_bind_path: str | None = None
    if getattr(args, "cite_bind", False):
        primary = deps.check_report("\n".join(p for p in (summary, answer) if p), sources); appendix = "\n".join([*caveats, *unanswered])
        cite_bind = deps.combine_reports(primary, deps.check_report(appendix, sources, review_narrative=False) if appendix.strip() else None); bind_file = run_dir / "cite-bind.json"
        try:
            deps._write_json_atomic(bind_file, cite_bind); cite_bind_path = str(bind_file)
        except OSError as exc:
            print(f"wide_research: 引用绑定结果写盘失败: {exc}", file=sys.stderr)
            return 2
    independence_path: str | None = None
    ind_file = run_dir / "source-independence.json"
    try:
        deps._write_json_atomic(ind_file, independence); independence_path = str(ind_file)
    except OSError as exc:
        print(f"wide_research: 来源独立性审计结果写盘失败: {exc}", file=sys.stderr)
        return 2
    preset = (getattr(args, "preset", "") or "").strip().lower(); extra_warnings = deps.audit_industry_report(answer, caveats, unanswered) if preset == "industry" else None
    clifford_final, _cl_kw, _cl_cavs = merge_clifford_assessment(results, sources, args.question or "", deps.canonical_url, deps.build_synthesis_brief)
    for _d in _cl_cavs:
        if _d not in caveats and len(caveats) < 12: caveats.append(_d)
    gates = deps.evaluate_gates(sources, ledger, caveats, unanswered, cite_bind, independence, extra_warnings=extra_warnings, **_cl_kw); stall_state = deps._update_coverage_stall(run_dir, sources, ledger, gates)
    warnings = [w["detail"] for w in gates["warnings"]]; write_html = bool(getattr(args, "write_html", False))
    if write_html: write_report = True
    report = ""; report_path = None; html_report_path = None
    if write_report:
        report = deps.render_report(args.question or "Wide Research", summary, answer, sources, warnings, conclusion_cap=gates["conclusion_cap"], caveats=caveats, unanswered=unanswered, independence=independence)
        report_path = deps.persist_report(run_dir, args.question or "wide-research", report)
        if write_html and report_path: html_report_path = deps.persist_html_report(report_path, args.question or "Wide Research", report)
    stats = {"plannedTracks": len(ledger), "completedTracks": sum(1 for r in ledger if not r["error"]), "failedTracks": sum(1 for r in ledger if r["error"]), "sourceCount": len(sources), "independentSourceScore": independence["total_independence"], "independentClusters": independence["independent_cluster_count"]}
    if pointer_only and report_path:
        print(deps.dumps({
            "question": args.question or "",
            "delivery_mode": "pointer",
            "executive_summary": summary,
            "conclusion_cap": gates["conclusion_cap"],
            "passed": gates["passed"],
            "clifford_interaction": deps.build_synthesis_brief(clifford_final) if clifford_final else None,
            "stats": {**stats, "cliffordTensionCount": len(clifford_final.get("wedge_tensions") or []) if clifford_final else 0, "cliffordResolvedTensions": len(clifford_final.get("resolved_tensions") or []) if clifford_final else 0},
            "unresolved_count": len(caveats) + len(unanswered),
            "warnings": warnings,
            "quality_gate_results": gates,
            "stall_state": stall_state,
            "report_path": report_path,
            "html_report_path": html_report_path,
            "cite_bind_path": cite_bind_path,
            "source_independence_path": independence_path,
            "cite_bind_verdicts": cite_bind["verdicts"] if cite_bind else None,
            "citation_recall": cite_bind.get("citation_recall") if cite_bind else None,
            "citation_precision": cite_bind.get("citation_precision") if cite_bind else None,
            "citations_for_review": (cite_bind["verdicts"]["needs_review"] if cite_bind else 0),
        }))
        return 1 if cite_bind and cite_bind["hard_failure"] else 0
    print(deps.dumps({"question": args.question or "", "delivery_mode": "inline", "clifford_interaction": deps.build_synthesis_brief(clifford_final) if clifford_final else None, "stats": {**stats, "cliffordTensionCount": len(clifford_final.get("wedge_tensions") or []) if clifford_final else 0}, "sources": sources, "ledger": ledger, "caveats": caveats, "unanswered_questions": unanswered, "warnings": warnings, "quality_gate_results": gates, "stall_state": stall_state, "report": report, "report_path": report_path, "html_report_path": html_report_path, "cite_bind": cite_bind, "cite_bind_path": cite_bind_path, "source_independence": independence, "source_independence_path": independence_path}))
    return 1 if cite_bind and cite_bind["hard_failure"] else 0



def merge_clifford_assessment(
    results: list[dict[str, Any]], sources: list[dict[str, Any]], question: str,
    canon_fn: Any, build_brief_fn: Any,
) -> tuple[dict[str, Any] | None, dict[str, Any], list[str]]:
    if not clifford_enabled():
        return None, {}, []
    url_to_key = {canon_fn(s["url"]): s["key"] for s in sources if s.get("url")}
    cl = analyze_tracks_clifford(attach_source_keys(results, url_to_key, canon_fn), question=question)
    details = [str(t["detail"]) for t in (cl.get("wedge_tensions") or []) if t.get("status", "active") == "active" and t.get("detail")]
    return cl, {"clifford": cl}, details
