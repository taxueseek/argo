#!/usr/bin/env python3
"""mcp_compact.py — MCP 结果载荷裁剪与紧凑压缩协议。"""
from __future__ import annotations
import json
from typing import Any
def _trim_snippet(text: Any, n: int = 120) -> str | None:
    if not text: return None
    s = str(text)
    return s if len(s) <= n else s[:n]
def _compact_search_result(result: dict[str, Any], summary: bool = False) -> dict[str, Any]:
    snip_n = 80 if summary else 160
    out: dict[str, Any] = {"query": result.get("query"), "engine": result.get("engine"), "engines_used": result.get("engines_used") or result.get("engines"), "count": result.get("count"), "elapsed_ms": result.get("elapsed_ms"), "cached": result.get("cached"), "mode": result.get("mode"), "depth": result.get("depth"), "execution_tier": result.get("execution_tier"), "input_kind": result.get("input_kind"), "login_hint": result.get("login_hint")}
    for k in ("as_of", "since", "until", "sort", "anchor_resolve", "identifier_resolve", "query_analysis", "mesh_hint", "sources_queried", "sources_succeeded", "sources_skipped", "sources_errors", "title_recalled", "raw_content"):
        if result.get(k) is not None and result.get(k) != "": out[k] = result[k]
    if not summary and result.get("route_trace"):
        out["route_trace"] = result["route_trace"]
    if result.get("intent_resolution"): out["intent_resolution"] = result["intent_resolution"]
    if result.get("errors"): out["errors"] = result["errors"][:12]
    results = []
    for r in result.get("results") or []:
        if not isinstance(r, dict): continue
        item = {"title": r.get("title"), "url": r.get("url"), "snippet": _trim_snippet(r.get("snippet"), snip_n), "source": r.get("source"), "score": r.get("score")}
        if r.get("published_at"): item["published_at"] = r["published_at"]
        for k in ("image_url", "image_url_preview", "image_license"):
            if r.get(k): item[k] = r[k]
        for k in ("author", "similarity", "tags", "grok_usage"):
            if r.get(k): item[k] = r[k]
        if r.get("channel"): item["channel"] = r["channel"]
        if r.get("_recovered"): item["recovered"] = r["_recovered"]
        for k in ("selection", "absorption", "credibility_fast", "evidence_flags"):
            if k in r: item[k] = r[k]
        for k in ("profile_label", "profile_score", "venue_rank", "citation_velocity", "score_breakdown", "raw_content", "raw_content_status"):
            if r.get(k) is not None: item[k] = r[k]
        for k in ("fetch_suggested", "has_fetched_evidence", "post_fetch_absorption", "syndicated_count"):
            if r.get(k) is not None: item[k] = r[k]
        if r.get("also_seen_on"): item["also_seen_on"] = r["also_seen_on"]
        results.append(item)
    out["results"] = results
    if result.get("fetch_required") is not None: out["fetch_required"] = result["fetch_required"]
    el = result.get("evidence_loop")
    if isinstance(el, dict): out["evidence_loop"] = {"suggested": el.get("suggested") or [], "verified_count": el.get("verified_count") or 0, "pending_count": el.get("pending_count") or 0}
    outcomes = result.get("engine_outcomes") or []
    if outcomes:
        out["engine_outcomes"] = [{"engine": o.get("engine"), "status": o.get("status"), "latency_ms": o.get("latency_ms"), "results_count": o.get("results_count"), **({"error_kind": o["error_kind"]} if o.get("error_kind") else {})} for o in outcomes if isinstance(o, dict)][:12]
        wasted = result.get("wasted_engine_ms")
        if wasted: out["wasted_engine_ms"] = wasted
    if result.get("early_stopped"): out["early_stopped"] = True
    if result.get("minhash_removed"): out["minhash_removed"] = result.get("minhash_removed")
    if result.get("syndication_folded"): out["syndication_folded"] = result.get("syndication_folded")
    from search_output import decorate_compact_payload as _decorate
    _decorate(out, result)
    if result.get("domain_filter"): out["domain_filter"] = result["domain_filter"]
    if result.get("rank_method"): out["rank_method"] = result.get("rank_method")
    if result.get("reranker"): out["reranker"] = result.get("reranker")
    lp = result.get("lang_pref")
    if isinstance(lp, dict): out["lang_pref"] = {"query_lang": lp.get("query_lang"), "system_lang": lp.get("system_lang"), "habit_lang": lp.get("habit_lang"), "prefer_langs": lp.get("prefer_langs"), "engine_lang": lp.get("engine_lang")}
    rec = result.get("recovery")
    if isinstance(rec, dict) and rec.get("triggered"): out["recovery"] = {"recovered": rec.get("recovered"), "level_used": rec.get("level_used"), "strategy_used": rec.get("strategy_used"), "note": rec.get("note")}
    return out
def _compact_research_result(report: dict[str, Any], summary: bool = False) -> dict[str, Any]:
    snip_n = 100 if summary else 160
    keys = (
        "query", "query_original", "execution_tier", "topic_profile", "topic_profile_key",
        "discipline", "quality_gates", "report_sections", "source_grades", "disclaimer",
        "academic_discipline", "engines_used", "source_distribution", "elapsed_ms",
        "sub_query_count", "total_sources", "gaps", "mode", "sub_queries",
        "engines_priority", "vertical_engines", "fetch_required",
        "kind", "conclusion_cap", "quality_gate_results", "work_packages",
        "work_package_stages", "protocol", "cross_lingual_trace",
        "search_control", "next_actions", "topic_detection",
    )
    out: dict[str, Any] = {k: report[k] for k in keys if k in report and report[k] is not None}
    _strip = lambda s: s  # noqa: E731
    try:
        from content_boundary import CONTENT_TRUST_UNTRUSTED, strip_boundary_markers
        out["content_trust"] = CONTENT_TRUST_UNTRUSTED; _strip = strip_boundary_markers
    except ImportError:
        pass
    el = report.get("evidence_loop")
    if isinstance(el, dict): out["evidence_loop"] = {"high_consequence_domain": el.get("high_consequence_domain"), "pending_fetch": (el.get("pending_fetch") or [])[:5], "verified_count": el.get("verified_count") or 0, "pending_count": el.get("pending_count") or 0}
    if isinstance(report.get("verify"), dict):
        v = report["verify"]
        out["verify"] = {"revision_summary": v.get("revision_summary") or {}, "pending": (v.get("pending") or [])[:5]}
    findings = []
    for kf in report.get("key_findings") or []:
        if not isinstance(kf, dict): continue
        top = dict(kf.get("top_result") or {})
        if isinstance(top.get("title"), str): top["title"] = _strip(top["title"])
        if top.get("snippet"): top["snippet"] = _strip(_trim_snippet(top.get("snippet"), snip_n))
        findings.append({"aspect": kf.get("aspect"), "strategy": kf.get("strategy"), "top_result": top, "result_count": kf.get("result_count"), "citation_refs": kf.get("citation_refs")})
    out["key_findings"] = findings; sources = []
    for s in report.get("sources") or report.get("citations") or []:
        if not isinstance(s, dict) or not s.get("url"): continue
        sources.append({"ref": s.get("ref") or s.get("id"), "title": _strip(s["title"]) if isinstance(s.get("title"), str) else s.get("title"), "url": s.get("url"), "engine": s.get("engine") or s.get("source"), "snippet": _strip(_trim_snippet(s.get("snippet"), snip_n))})
        if summary and len(sources) >= 10: break
    out["sources"] = sources
    if not summary:
        cits = report.get("citations") or sources
        out["citations"] = [{**c, **({"title": _strip(c["title"])} if isinstance(c.get("title"), str) else {}), **({"snippet": _strip(c["snippet"])} if isinstance(c.get("snippet"), str) else {})} if isinstance(c, dict) else c for c in cits]
        crs = report.get("cross_references") or []
        out["cross_references"] = crs[:5]
    if report.get("coverage_map"): out["coverage_map"] = report["coverage_map"]
    if report.get("verification_records"): out["verification_records"] = report["verification_records"][:12]
    if report.get("blind_spots"): out["blind_spots"] = report["blind_spots"][:8]
    if report.get("topic_pack"): out["topic_pack"] = report["topic_pack"]
    if report.get("research_gaps"): out["research_gaps"] = report["research_gaps"][:12]
    return out
def _cap_extract_output(output: dict[str, Any]) -> dict[str, Any]:
    tables = output.get("tables")
    if isinstance(tables, list):
        if len(tables) > 12:
            output["tables"] = tables[:12]
            output["tables_truncated"] = True
        for t in output["tables"]:
            if isinstance(t, list):
                for i, row in enumerate(t):
                    if isinstance(row, list): t[i] = [str(c)[:300] if c is not None else "" for c in row]
    meta = output.get("metadata")
    if isinstance(meta, dict): output["metadata"] = {k: str(v)[:500] for k, v in meta.items()}
    jsonld = output.get("jsonld")
    if isinstance(jsonld, list):
        capped = []
        for entry in jsonld:
            try:
                text = json.dumps(entry, ensure_ascii=False)
            except (TypeError, ValueError):
                continue
            if len(text) > 4000: capped.append({"_clipped": True, "preview": text[:4000]})
            else:
                capped.append(entry)
        if len(capped) > 8:
            capped = capped[:8]
            output["jsonld_truncated"] = True
        output["jsonld"] = capped
    return output
