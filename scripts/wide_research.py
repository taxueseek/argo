#!/usr/bin/env python3
"""wide_research.py — 广泛研究的机器侧原语（skill 形态）。"""
from __future__ import annotations
import argparse, copy, hashlib, json, os, re, sys, tempfile, threading, time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_io import dumps  # noqa: E402
import engine_states  # noqa: E402
from cite_bind import check_report, combine_reports  # noqa: E402
from wide_research_presets import (  # noqa: E402
    VALID_PRESETS,
    audit_industry_report,
    build_industry_tracks,
    build_preset_tracks,
    detect_preset,
    explain_preset_detection,
    persist_html_report,
)
from source_independence import cluster_sources  # noqa: E402
from url_canon import canonical_url  # noqa: E402
from research_gates import CoverageStallTracker  # noqa: E402
from research_work_packages import stage_work_packages  # noqa: E402
from query_operators import attach_scope_to_items, query_scope_report, resolve_query_scope  # noqa: E402
from clifford_interaction import (  # noqa: E402
    analyze_tracks_clifford, attach_source_keys, build_synthesis_brief,
    clifford_enabled, clifford_gate_warnings, plan_clifford_followups,
)
MAX_SOURCES_PER_TRACK = 8
MAX_FINDINGS_PER_TRACK = 8
MAX_DISAGREEMENTS = 6
MAX_GAPS = 6
CLIP = {"title": 240, "url": 2000, "source_type": 80, "claim": 1000, "excerpt": 1200, "limitations": 480, "summary": 2500, "finding": 1200, "disagreement": 1000, "gap": 1000}
def _clip(value: Any, limit: int, default: str = "") -> str:
    text = str(value if value is not None else default).strip()
    return text[:limit]
def _safe_slice(text: str, limit: int) -> str:
    """截断但不切断数字串（「1995」被切成「199」会让 cite_bind 误判 unsupported）。"""
    if len(text) <= limit: return text
    cut = limit
    while cut > 0 and text[cut - 1].isdigit() and text[cut].isdigit():
        cut -= 1
    return text[:cut]
def normalize_track(raw: Any, index: int) -> dict[str, Any] | None:
    """对齐插件 normalizeTrack：id/title/question 必需，rationale/depends_on 及可选路由提示透传。"""
    if not isinstance(raw, dict): return None
    title = _clip(raw.get("title"), 120); question = _clip(raw.get("question"), 800)
    if not title or not question: return None
    track_id = _clip(raw.get("id") or f"track-{index + 1}", 64); track_id = re.sub(r"[^a-z0-9_-]+", "-", track_id.lower()).strip("-") or f"track-{index + 1}"
    out: dict[str, Any] = {"id": track_id, "title": title, "question": question, "rationale": _clip(raw.get("rationale"), 360, "Independent evidence-collection angle."), "depends_on": [str(d).strip() for d in (raw.get("depends_on") or []) if str(d).strip()][:8]}
    intent = str(raw.get("intent") or "").strip().lower()
    if intent in ("academic", "social", "news"):
        out["intent"] = intent
    raw_boost = raw.get("engines_boost")
    if isinstance(raw_boost, (list, tuple)):
        boost = [str(e).strip() for e in raw_boost if str(e).strip()][:6]
        if boost:
            out["engines_boost"] = boost
    return out
def normalize_tracks(raw: Any, maximum: int = 9) -> list[dict[str, Any]]:
    """接受 list / JSON 字符串 / {"tracks": [...]}，去重、截断到 maximum。"""
    if raw is None or raw == "": return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text: return []
        if not text.startswith(("[", "{")):
            p = Path(text).expanduser()
            if p.is_file(): text = p.read_text(encoding="utf-8")
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"tracks 不是合法 JSON: {exc}") from exc
    if isinstance(raw, dict): raw = raw.get("tracks") or []
    if not isinstance(raw, list): raise ValueError("tracks 须为数组")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        if len(out) >= maximum: break
        track = normalize_track(item, i)
        if not track or track["id"] in seen: continue
        seen.add(track["id"]); out.append(track)
    return out
def stage_tracks(tracks: list[dict[str, Any]]) -> tuple[list[list[dict[str, Any]]], list[str]]:
    """轨道分层。work package 的分层逻辑与轨道同构：id/question/depends_on。"""
    packages = [{"id": t["id"], "question": t["question"], "depends_on": t["depends_on"]} for t in tracks]
    stages, warnings = stage_work_packages(packages)
    by_id = {t["id"]: t for t in tracks}
    return [[by_id[p["id"]] for p in stage if p["id"] in by_id] for stage in stages], warnings
def normalize_source(raw: Any) -> dict[str, Any] | None:
    """对齐插件 normalizeSource：title/url/claim 必需，仅 http(s) 入账。"""
    if not isinstance(raw, dict): return None
    title = _clip(raw.get("title"), CLIP["title"]); url = _clip(raw.get("url"), CLIP["url"]); claim = _clip(raw.get("claim"), CLIP["claim"])
    if not title or not url or not claim: return None
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"): return None
    confidence = str(raw.get("confidence") or "low").lower()
    if confidence not in ("high", "medium"): confidence = "low"
    return {"title": title, "url": url, "source_type": _clip(raw.get("source_type") or raw.get("sourceType"), CLIP["source_type"], "web"), "claim": claim, "excerpt": _clip(raw.get("excerpt"), CLIP["excerpt"], "No excerpt supplied."), "confidence": confidence, "limitations": _clip(raw.get("limitations"), CLIP["limitations"], "Not independently verified by the orchestrator.")}
def normalize_track_result(raw: Any, track_id: str) -> dict[str, Any]:
    """对齐插件 normalizeResearch 的字段与截断。error 轨道保留错误信息。"""
    record = raw if isinstance(raw, dict) else {}
    sources: list[dict[str, Any]] = []
    for item in (record.get("sources") or [])[:MAX_SOURCES_PER_TRACK]:
        source = normalize_source(item)
        if source: sources.append(source)
    error = _clip(record.get("error"), 800) or None; raw_status = str(record.get("status") or "").strip().lower()
    if raw_status == "cancelled_straggler":
        status = "cancelled_straggler"
        if not error: error = "cancelled_straggler: exceeded quorum grace window"
    elif error: status = "failed"
    else:
        status = "completed"
    return {"track_id": track_id, "status": status, "summary": _clip(record.get("summary"), CLIP["summary"], "No usable summary returned."), "findings": [_clip(f, CLIP["finding"]) for f in (record.get("findings") or [])[:MAX_FINDINGS_PER_TRACK]], "sources": sources, "disagreements": [_clip(d, CLIP["disagreement"]) for d in (record.get("disagreements") or [])[:MAX_DISAGREEMENTS]], "gaps": [_clip(g, CLIP["gap"]) for g in (record.get("gaps") or [])[:MAX_GAPS]], "error": error}
def load_track_results(run_dir: Path, tracks: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """读 <run-dir>/tracks/*.json。给了 --tracks 时交叉校验：缺失产出的轨道记失败行，"""
    tracks_dir = run_dir / "tracks"
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    if tracks_dir.is_dir():
        for path in sorted(tracks_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                results.append(normalize_track_result({"error": f"轨道文件不可读: {exc}"}, path.stem))
                seen.add(path.stem); continue
            track_id = str(raw.get("track_id") or path.stem); seen.add(track_id); results.append(normalize_track_result(raw, track_id))
    elif tracks is None: raise FileNotFoundError(f"找不到轨道产出目录: {tracks_dir}")
    if tracks:
        for track in tracks:
            if track["id"] not in seen: results.append(normalize_track_result({"error": f"worker 未产出结果文件（{tracks_dir}/{track['id']}.json 不存在）"}, track["id"]))
    if not results: raise FileNotFoundError(f"{tracks_dir} 下没有任何轨道产出 (*.json)")
    return results
def build_ledger(results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """跨轨道来源账本：URL 归一去重，S1..Sn 全局编号。返回 (sources, ledger)。"""
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    ledger: list[dict[str, Any]] = []
    for result in results:
        keys: list[str] = []
        for source in result["sources"]:
            normalized = canonical_url(source["url"])
            if normalized in seen: continue
            seen.add(normalized); key = f"S{len(sources) + 1}"
            sources.append({**source, "key": key})
            keys.append(key)
        ledger.append({"track_id": result["track_id"], "status": result.get("status") or ("failed" if result["error"] else "completed"), "summary": result["summary"], "findings": result["findings"], "source_keys": keys, "finding_urls": list(result.get("finding_urls") or []), "disagreements": result["disagreements"], "gaps": result["gaps"], "error": result["error"]})
    return sources, ledger
_RELEVANCE_MIN_DEFAULT = 0.35
_HOMOGENEITY_MAX_DEFAULT = 0.60
def _env_float(name: str, default: float) -> float:
    try:
        from engine_env import get_env
        raw = get_env(name, "")
    except Exception:
        raw = os.environ.get(name, "")
    try:
        value = float(str(raw).strip())
        return value if value > 0 else default
    except (TypeError, ValueError):
        return default
def relevance_threshold() -> float:
    """来源相关性阈值（0-1，BM25F 归一化分）。环境变量 ARGO_WIDE_RELEVANCE_MIN 可覆盖。"""
    return _env_float("ARGO_WIDE_RELEVANCE_MIN", _RELEVANCE_MIN_DEFAULT)
def homogeneity_threshold() -> float:
    """轨道同质化阈值（平均成对 Jaccard）。环境变量 ARGO_WIDE_HOMOGENEITY_MAX 可覆盖。"""
    return _env_float("ARGO_WIDE_HOMOGENEITY_MAX", _HOMOGENEITY_MAX_DEFAULT)
def score_source_relevance(question: str, sources: list[dict[str, Any]]) -> list[float]:
    """按问题给每条来源打相关性分（0-1）。优先复用 rank_signals 的 BM25F，失败退回词覆盖率。"""
    if not sources: return []
    docs = [(str(s.get("title") or ""), f"{s.get('claim') or ''} {s.get('excerpt') or ''}".strip()) for s in sources]
    try:
        from rank_signals import bm25_relevance_scores
        scores = bm25_relevance_scores(question, docs)
        if len(scores) == len(sources):
            return [round(float(x), 3) for x in scores]
    except (ImportError, AttributeError, TypeError, ValueError):
        pass  # 退回词覆盖率兜底（下方实现）
    try:
        from cjk_tokens import signal_tokens
        q_terms = {t for t in signal_tokens(question) if len(t) >= 2}
    except Exception:
        q_terms = {w for w in re.findall(r"[a-z0-9]{2,}", question.lower())}
    out: list[float] = []
    for title, snippet in docs:
        text = f"{title} {snippet}".lower()
        hit = sum(1 for t in q_terms if t in text)
        out.append(round(hit / max(1, len(q_terms)), 3))
    return out
_ANCHOR_STOPWORDS = frozenset({
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
    "about", "with", "from", "that", "this", "these", "those", "have", "does",
    "their", "there", "between", "versus", "compare", "comparison", "difference",
    "differences", "benchmark", "benchmarks", "performance", "analysis", "review",
    "report", "market", "industry", "research", "overview", "guide", "tutorial",
    "architecture", "system", "design", "model", "models", "data", "best",
    "latest", "trend", "trends", "status", "update", "updates", "study",
})
def question_anchor(question: str) -> str:
    """主实体中最长的有效拉丁词（>=4 字符、排除纯数字年份与英文通用词）作为实体锚点；无则返回空串。"""
    head = re.split(r"[（(？?：:，,。；;]|是否", (question or "").strip(), maxsplit=1)[0].strip() or (question or "").strip()
    toks = [
        t for t in re.findall(r"[A-Za-z0-9]+", head)
        if len(t) >= 4 and not t.isdigit() and t.lower() not in _ANCHOR_STOPWORDS
    ]
    return max(toks, key=len).lower() if toks else ""
def _source_text(source: dict[str, Any]) -> str:
    return f"{source.get('title') or ''} {source.get('claim') or ''} {source.get('excerpt') or ''} {source.get('url') or ''}".lower()
def _off_topic_flags(question: str, sources: list[dict[str, Any]], scores: list[float], thr: float) -> list[bool]:
    """离题判定：BM25 低于阈值，或未命中实体锚点（同名人物/同名包等词面误配）。"""
    anchor = question_anchor(question)
    flags: list[bool] = []
    for s, sc in zip(sources, scores):
        off = sc < thr
        if not off and anchor and anchor not in _source_text(s):
            off = True
        flags.append(off)
    return flags
def annotate_relevance(sources: list[dict[str, Any]], question: str, threshold: float | None = None) -> dict[str, Any]:
    """把相关性分写回来源（relevance / off_topic），返回汇总（阈值与计数都进 payload，保持自明）。"""
    thr = relevance_threshold() if threshold is None else float(threshold)
    scores = score_source_relevance(question, sources) if (question or "").strip() else [0.0] * len(sources)
    flags = _off_topic_flags(question, sources, scores, thr) if (question or "").strip() else [True] * len(sources)
    for s, sc, off in zip(sources, scores, flags):
        s["relevance"] = sc; s["off_topic"] = bool(off)
    off = sum(1 for f in flags if f)
    return {"threshold": thr, "anchor": question_anchor(question), "total": len(sources), "relevant": len(sources) - off, "off_topic": off,
            "mean_score": round(sum(scores) / len(scores), 3) if scores else 0.0,
            "max_score": max(scores) if scores else 0.0}
def detect_track_homogenization(results: list[dict[str, Any]], threshold: float | None = None) -> dict[str, Any]:
    """轨道间来源重合度（平均成对 Jaccard）：多轨退化为单次检索时给出可判定的信号。"""
    thr = homogeneity_threshold() if threshold is None else float(threshold)
    sets: list[tuple[str, set[str]]] = []
    for r in results:
        if r.get("error"): continue
        urls = {canonical_url(s["url"]) for s in (r.get("sources") or []) if s.get("url")}
        if urls: sets.append((r["track_id"], urls))
    pairs: list[dict[str, Any]] = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            a, b = sets[i][1], sets[j][1]
            pairs.append({"a": sets[i][0], "b": sets[j][0], "jaccard": round(len(a & b) / max(1, len(a | b)), 3)})
    mean_j = round(sum(p["jaccard"] for p in pairs) / len(pairs), 3) if pairs else 0.0
    return {"mean_jaccard": mean_j, "max_jaccard": round(max((p["jaccard"] for p in pairs), default=0.0), 3),
            "threshold": thr, "homogenized": bool(pairs and mean_j >= thr), "pairs": pairs}
def question_entity(question: str) -> str:
    """取问题的主实体（首个分隔符前的短语），用于构造短而差异化的检索词。"""
    q = (question or "").strip()
    if not q: return ""
    head = re.split(r"[（(？?：:，,。；;]|是否", q, maxsplit=1)[0].strip()
    return (head or q)[:40].strip()
def track_keywords(track: dict[str, Any]) -> str:
    """轨道标题 → 检索关键词（去标点，保留中英文词）。"""
    title = str(track.get("title") or "").strip()
    return re.sub(r"[、，,。；;：:（）()【】/|\[\]]+", " ", title).strip()
def _overrepresented_hosts(results: list[dict[str, Any]], limit: int = 3) -> list[str]:
    """统计跨 >=2 条轨道重复出现的域名（按跨轨频次降序），供同质化重跑下推 -site: 强制换源。"""
    from urllib.parse import urlsplit
    host_tracks: dict[str, set[str]] = {}
    for row in results:
        tid = str(row.get("track_id") or "")
        for s in row.get("sources") or []:
            u = str(s.get("url") or "").strip()
            if not u: continue
            try:
                h = (urlsplit(u).hostname or "").lower().strip(".")
            except ValueError:
                h = ""
            if not h: continue
            host_tracks.setdefault(h, set()).add(tid)
    repeated = [(len(tids), h) for h, tids in host_tracks.items() if len(tids) >= 2]
    repeated.sort(key=lambda x: (-x[0], x[1]))
    return [h for _, h in repeated[:max(0, int(limit))]]


def differentiate_tracks(tracks: list[dict[str, Any]], question: str, *, exclude_hosts: list[str] | None = None) -> list[dict[str, Any]]:
    """同质化轨道的差异化重跑：短查询（主实体 + 轨道关键词），可选通过 exclude_domains 下推排除重复主域（不污染查询文本）。"""
    entity = question_entity(question)
    hosts = [str(h).strip() for h in (exclude_hosts or []) if str(h).strip()]
    out: list[dict[str, Any]] = []
    for t in tracks:
        kw = track_keywords(t)
        if not entity or not kw: continue
        item = {**t, "question": f"{entity} {kw}"[:200]}
        if hosts:
            item["exclude_domains"] = list(hosts)
        out.append(item)
    return out
def _union_track_rows(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """同 track_id 的原结果与差异化重跑结果取并集：优先保留重跑新源，避免满额截断吞掉差异化结果。"""
    base_sources = list(base.get("sources") or [])
    base_urls = {canonical_url(s["url"]) for s in base_sources if s.get("url")}
    extra_findings = list(extra.get("findings") or [])
    extra_furls = list(extra.get("finding_urls") or [])
    new_sources: list[dict[str, Any]] = []
    new_findings: list[str] = []
    new_furls: list[str] = []
    seen_new: set[str] = set()
    for i, s in enumerate(extra.get("sources") or []):
        url = s.get("url")
        if not url: continue
        key = canonical_url(url)
        if key in base_urls or key in seen_new: continue
        seen_new.add(key); new_sources.append(s)
        if i < len(extra_findings):
            new_findings.append(extra_findings[i])
            new_furls.append(extra_furls[i] if i < len(extra_furls) else key)
    # 新源前置确保满额截断后仍保留差异化新增，旧源按原序补齐余量
    sources = (new_sources + base_sources)[:MAX_SOURCES_PER_TRACK]
    findings = (new_findings + list(base.get("findings") or []))[:MAX_FINDINGS_PER_TRACK]
    furls = (new_furls + list(base.get("finding_urls") or []))[:MAX_FINDINGS_PER_TRACK]
    kept_new = min(len(new_sources), MAX_SOURCES_PER_TRACK)
    out = {**base, "sources": sources, "findings": findings, "finding_urls": furls}
    if not extra.get("error") and (extra.get("sources") or []):
        out["error"] = ""
        out["status"] = extra.get("status") or "ok"
        out["gaps"] = list(extra.get("gaps") or [])
    out["summary"] = _clip(f"{base.get('summary') or ''} ｜ 差异化重跑补充 {kept_new} 条来源。", CLIP["summary"])
    return out
def _merge_redispatch(original: list[dict[str, Any]], rediff: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同质化重跑合并：同 track_id 取并集（原结果 + 差异化重跑），保持原轨道顺序。"""
    by_id = {r["track_id"]: r for r in rediff}
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in original:
        tid = row["track_id"]; seen.add(tid)
        cand = by_id.get(tid)
        merged.append(_union_track_rows(row, cand) if cand is not None else row)
    for row in rediff:
        if row["track_id"] not in seen: merged.append(row)
    return merged
def plan_followup(ledger: list[dict[str, Any]], tracks: list[dict[str, Any]] | None = None, max_tracks: int = 2, research_question: str = "", *, clifford_analysis: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """门禁与 Clifford 外积张力驱动的单轮靶向补漏规划（对齐 JS buildFollowUpPlan）。"""
    limit = max(0, int(max_tracks))
    if limit == 0 or not ledger: return []
    by_id = {t["id"]: t for t in (tracks or [])}
    follow_ups: list[dict[str, Any]] = []
    seen: set[str] = set()
    def _inherit_route_hints(base_track: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        if base_track.get("intent"):
            item["intent"] = str(base_track["intent"])
        if base_track.get("engines_boost"):
            item["engines_boost"] = list(base_track["engines_boost"])
        return item
    for row in ledger:
        if len(follow_ups) >= limit: break
        if not row.get("error"): continue
        tid = row["track_id"]; fid = f"{tid}-followup"
        if fid in seen: continue
        seen.add(fid); base = by_id.get(tid, {}); title = base.get("title") or tid; question = base.get("question") or f"Retry research track {tid}"
        follow_ups.append(_inherit_route_hints(base, {"id": fid, "title": f"补漏：{title}", "question": question, "rationale": f"Targeted retry after track failure ({str(row['error'])[:120]}).", "depends_on": []}))
    if clifford_analysis and len(follow_ups) < limit:
        for item in plan_clifford_followups(clifford_analysis, research_question, tracks, max_tracks=limit - len(follow_ups), existing_ids=seen):
            seen.add(item["id"])
            follow_ups.append(item)
    for row in ledger:
        if len(follow_ups) >= limit: break
        gaps = row.get("gaps") or []
        if not gaps: continue
        top_gap = str(gaps[0]).strip()
        if not top_gap: continue
        tid = row["track_id"]; fid = f"{tid}-gap"
        if fid in seen: continue
        seen.add(fid); base = by_id.get(tid, {}); title = base.get("title") or tid; question = base.get("question") or tid
        # 缺口描述若是系统通用空结果提示模板，不拼入检索词（避免污染查询），仅记入 rationale 保持自明
        _is_relevance_gap = ("相关性均低于阈值" in top_gap) or ("均未命中实体锚点" in top_gap)
        _is_generic_gap = _is_relevance_gap or any(m in top_gap for m in ("未检索到可用一手链接", "建议更换关键词", "人工复核"))
        if _is_relevance_gap:
            # 整轨离题：改用短查询（主实体 + 轨道关键词）重查，避免把整段问题原样再搜一遍
            _entity = question_entity(research_question); _kw = track_keywords(base)
            fup_q = f"{_entity} {_kw}".strip()[:200] if (_entity and _kw) else question
        elif _is_generic_gap:
            fup_q = question
        else:
            fup_q = f"{question} {top_gap[:80]}"
        follow_ups.append(_inherit_route_hints(base, {"id": fid, "title": f"缺口补证：{title}", "question": fup_q, "rationale": f"Targeted follow-up for reported evidence gap: {top_gap[:180]}", "depends_on": []}))
    return follow_ups
def evaluate_gates(sources: list[dict[str, Any]], ledger: list[dict[str, Any]], caveats: list[str], unanswered: list[str], cite_bind: dict[str, Any] | None = None, independence: dict[str, Any] | None = None, extra_warnings: list[dict[str, str]] | None = None, *, relevance: dict[str, Any] | None = None, homogenization: dict[str, Any] | None = None, clifford: dict[str, Any] | None = None) -> dict[str, Any]:
    """对齐插件 evaluateGates 的可判定谓词（recompute 门由 research.py 工作包链路负责）。"""
    failures: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    completed = [row for row in ledger if not row["error"]]; failed = [row for row in ledger if row["error"]]
    if not sources: failures.append({"id": "no_sources", "detail": "No usable sources with real URLs were returned."})
    if not completed: failures.append({"id": "no_completed_tracks", "detail": "No research track completed."})
    if failed and completed: warnings.append({"id": "partial_track_failure", "detail": f"{len(failed)} of {len(ledger)} track(s) failed; report covers completed tracks only."})
    stragglers = [row for row in ledger if row.get("status") == "cancelled_straggler"]
    if stragglers: warnings.append({"id": "straggler_cutoff", "detail": f"{len(stragglers)} straggler track(s) cancelled after quorum grace window."})
    if sources and all(s["confidence"] != "high" for s in sources): warnings.append({"id": "no_high_confidence_sources", "detail": "No source reached high confidence; treat claims as unverified."})
    if len(caveats) + len(unanswered) >= max(3, (len(sources) + 1) // 2): warnings.append({"id": "high_uncertainty", "detail": f"{len(caveats)} caveats and {len(unanswered)} unanswered questions exceed the evidence threshold."})
    farm_markers = ("ctolib.com", "coder.work", "voidcn.com", "it1352.com", "oommake.com", "py4u.net", "wenku.zone", "chinadmd.com", "jb51.net", "pc6.com", "onlinedown.net")
    farm_hits = [s for s in sources if any(m in str(s.get("url", "")).lower() for m in farm_markers)]
    if farm_hits and len(farm_hits) >= (len(sources) + 1) // 2: warnings.append({"id": "content_farm_dominant", "detail": f"{len(farm_hits)} sources originate from content farms or SEO scraper mirrors; evidence quality severely degraded."})
    if cite_bind is not None:
        counts = cite_bind.get("verdicts") or {}; hard = sum(int(counts.get(k) or 0) for k in ("dangling", "unsupported", "quote_mismatch"))
        if hard: failures.append({"id": "citation_bind_failed", "detail": (f"{hard} citation sentence(s) failed binding verification " f"({counts.get('dangling') or 0} dangling, " f"{counts.get('unsupported') or 0} unsupported, " f"{counts.get('quote_mismatch') or 0} quote mismatch); " "do not publish until the report citations are patched")})
        if counts.get("needs_review"): warnings.append({"id": "citation_bind_needs_review", "detail": f"{counts['needs_review']} citation sentence(s) lack a checkable numeric or quoted anchor; review manually."})
        if not int(cite_bind.get("total") or 0): warnings.append({"id": "citation_bind_no_anchors", "detail": "report text contains no recognizable citation markers; --cite-bind could not verify anything"})
    if independence is not None:
        score = float(independence.get("total_independence") or 0.0); clusters = int(independence.get("independent_cluster_count") or 0)
        if sources and (score < 2.0 or clusters < 2): warnings.append({"id": "syndication_inflated_consensus", "detail": (f"{len(sources)} ledger sources collapse to {clusters} independent " f"cluster(s) with total independence {score:.2f}; treat consensus as " "single-source and find an independent primary")})
    if relevance and int(relevance.get("total") or 0):
        total = int(relevance["total"]); off = int(relevance.get("off_topic") or 0); rel = int(relevance.get("relevant") or 0)
        thr = float(relevance.get("threshold") or 0.0)
        anchor = str(relevance.get("anchor") or "")
        rule = f"低于阈值 {thr:.2f}" + (f" 或未命中实体锚点「{anchor}」" if anchor else "")
        if rel == 0:
            failures.append({"id": "no_relevant_sources", "detail": (f"全部 {total} 条来源{rule}（最高分 {float(relevance.get('max_score') or 0.0):.2f}）；" "证据与问题不匹配，不得据此下结论。")})
        elif off * 2 >= total:
            warnings.append({"id": "low_relevance_sources", "detail": (f"{total} 条来源中 {off} 条{rule}（仅 {rel} 条直接相关）；" "结论仅基于相关来源，离题来源已在账本标注 off_topic。")})
    if homogenization and (homogenization.get("homogenized") or homogenization.get("detected")):
        mean_j = float(homogenization.get("mean_jaccard") or 0.0)
        thr_j = float(homogenization.get("threshold") or 0.0)
        before_j = float(homogenization.get("before_mean_jaccard") or mean_j)
        if homogenization.get("redifferentiated_tracks"):
            detail = (f"初检轨道来源平均重合度 {before_j:.2f}（阈值 {thr_j:.2f}），多轨退化为单次检索；"
                      f"已用短查询（主实体+轨道关键词）差异化重跑 {len(homogenization['redifferentiated_tracks'])} 条轨道，"
                      f"重合度 {before_j:.2f} → {mean_j:.2f}")
        else:
            detail = f"轨道来源平均重合度 {mean_j:.2f}（阈值 {thr_j:.2f}），多轨退化为单次检索"
        warnings.append({"id": "track_homogenization", "detail": detail + "。"})
    warnings.extend(clifford_gate_warnings(clifford, homogenization))
    if extra_warnings: warnings.extend(extra_warnings)
    cap = (engine_states.CONCLUSION_CAP_LOW if failures else (engine_states.CONCLUSION_CAP_MEDIUM if warnings else engine_states.CONCLUSION_CAP_HIGH))
    return {"passed": not failures, "conclusion_cap": cap, "failures": failures, "warnings": warnings}
def annotate_source_independence(ledger: list[dict[str, Any]], independence: dict[str, Any]) -> list[dict[str, Any]]:
    """把来源独立性审计结果摊回账本：每个 source_keys 条目带分数与同源自标注。"""
    assignments = independence.get("assignments") or {}
    for row in ledger:
        annotated: list[dict[str, Any]] = []
        for key in row.get("source_keys") or []:
            record = assignments.get(key) or {}; root = str(record.get("root") or "")
            item: dict[str, Any] = {"key": key, "independence": float(record.get("independence") or 1.0)}
            if root and root != key: item["same_source_as"] = root
            annotated.append(item)
        row["source_independence"] = annotated
    return ledger
def render_report(question: str, summary: str, answer: str, sources: list[dict[str, Any]], warnings: list[str], *, conclusion_cap: str = "", caveats: list[str] | None = None, unanswered: list[str] | None = None, independence: dict[str, Any] | None = None) -> str:
    """对齐插件 renderReport 的报告骨架（含顶层结论封顶与显式 Unresolved 区）。"""
    assignments = (independence or {}).get("assignments") or {}
    bibliography_lines: list[str] = []
    for s in sources:
        record = assignments.get(s["key"]) or {}; root = str(record.get("root") or "")
        suffix = f"（同源自 [{root}]，独立性 {float(record.get('independence') or 1.0):.2f}）" \
            if root and root != s["key"] else ""
        if s.get("off_topic"):
            suffix += f"（相关性 {float(s.get('relevance') or 0.0):.2f}，低于阈值，疑似离题）"
        bibliography_lines.append(f"- [{s['key']}] {s['title']} — {s['url']}{suffix}")
    bibliography = "\n".join(bibliography_lines) or "- No valid source entries were returned."
    unresolved_parts: list[str] = []
    if caveats:
        unresolved_parts.append("### Caveats & conflicts\n" + "\n".join(f"- {c}" for c in caveats))
    if unanswered:
        unresolved_parts.append("### Unanswered questions\n" + "\n".join(f"- {u}" for u in unanswered))
    unresolved_block = ("\n\n## Unresolved\n" + "\n\n".join(unresolved_parts)) if unresolved_parts else ""
    warning_block = ""
    if warnings:
        warning_block = "\n\n## Execution warnings\n" + "\n".join(f"- {w}" for w in warnings)
    cap_line = f"Conclusion cap: `{conclusion_cap}`\n\n" if conclusion_cap else ""
    return (f"# Wide Research Report\n\n## Executive summary\n{cap_line}{summary}\n\n"
            f"{answer}{unresolved_block}\n\n## Evidence ledger\n{bibliography}{warning_block}")
def persist_report(run_dir: Path, question: str, text: str) -> str:
    slug = re.sub(r"[^\w\u4e00-\u9fa5-]+", "_", question[:40]).strip("_") or "research"
    ts = time.strftime("%Y%m%d-%H%M%S"); path = run_dir / f"{ts}-{slug}.md"; path.write_text(text, encoding="utf-8"); return str(path)
def cmd_stage(args: argparse.Namespace) -> int:
    preset = (getattr(args, "preset", "") or "").strip().lower()
    if preset in VALID_PRESETS:
        question = (getattr(args, "question", "") or "").strip()
        if not question:
            print(f"wide_research: --preset {preset} 需要提供 --question <目标主题>", file=sys.stderr)
            return 2
        tracks = build_preset_tracks(preset, question, args.max_tracks)
    else:
        if not getattr(args, "tracks", ""):
            print("wide_research: 需要提供 --tracks 或 --preset <industry|tech|academic|general> --question <目标主题>", file=sys.stderr)
            return 2
        tracks = normalize_tracks(args.tracks, args.max_tracks)
    if len(tracks) < 2:
        print("wide_research: 至少需要两条有效轨道（id/title/question）", file=sys.stderr)
        return 2
    stages, warnings = stage_tracks(tracks)
    payload: dict[str, Any] = {"stages": [[t["id"] for t in stage] for stage in stages], "tracks": tracks, "warnings": warnings, "hint": "每个阶段内的轨道并行取证；下一阶段等上一阶段完成。worker 产出写 <run-dir>/tracks/<track-id>.json。"}
    if preset:
        payload["preset"] = preset
        if preset == "industry": payload["protocol_ref"] = "references/domain-industry.md"
    print(dumps(payload)); return 0
def _parse_lines(raw: str) -> list[str]:
    raw = (raw or "").strip()
    if not raw: return []
    if raw[0] == "[":
        try:
            return [str(c) for c in json.loads(raw)][:12]
        except json.JSONDecodeError:
            pass
    return [line.strip() for line in raw.splitlines() if line.strip()][:12]
def _write_json_atomic(path: Path, payload: Any, *, indent: int | None = 2) -> None: tmp = path.with_suffix(".json.tmp"); tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=indent), encoding="utf-8"); tmp.replace(path)
def _load_synthesis_inputs(args: argparse.Namespace) -> tuple[str, str, list[str], list[str]] | None:
    summary = args.summary or ""; answer = args.answer or ""
    if not args.synthesis: return summary, answer, _parse_lines(args.caveats), _parse_lines(args.unanswered)
    try:
        raw = Path(args.synthesis).expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        print(f"wide_research: synthesis 文件不可读: {exc}", file=sys.stderr)
        return None
    try:
        synth = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"wide_research: synthesis 不是合法 JSON: {exc}", file=sys.stderr)
        return None
    summary = _clip(synth.get("executive_summary") or synth.get("executiveSummary"), CLIP["summary"]) or summary; answer = str(synth.get("answer") or answer)
    caveats = [str(c)[:CLIP["disagreement"]] for c in (synth.get("caveats") or [])[:12]]
    unanswered = [str(c)[:CLIP["gap"]] for c in (synth.get("unanswered_questions") or synth.get("unansweredQuestions") or [])[:12]]
    return summary, answer, caveats, unanswered
def _update_coverage_stall(run_dir: Path, sources: list[dict[str, Any]], ledger: list[dict[str, Any]], gates: dict[str, Any]) -> dict[str, Any]:
    stall_path = run_dir / "stall_state.json"; tracker = CoverageStallTracker(max_stalled_rounds=1)
    saved_state: dict[str, Any] | None = None
    if stall_path.exists():
        try:
            saved_state = json.loads(stall_path.read_text(encoding="utf-8")); tracker.restore_state(saved_state)
        except (json.JSONDecodeError, OSError) as exc:
            print(f"wide_research: 停滞状态文件不可读，按新传感器续算: {exc}", file=sys.stderr)
            saved_state = None
    track_ids = {row["track_id"] for row in ledger}; urls = {s.get("url") for s in sources if s.get("url")}; facts = {f for row in ledger for f in row["findings"]}
    is_rerender = (saved_state is not None and track_ids <= set(saved_state.get("seen_tracks") or []) and urls <= set(saved_state.get("seen_opened") or []) and facts <= set(saved_state.get("seen_facts") or []))
    if is_rerender:
        snap = tracker.export_state()
        stall_state = {"progressed": False, "stalled_rounds": snap["stalled_rounds"], "stop_recommended": snap["stopped"], "delta_opened": 0, "delta_slots": 0, "delta_facts": 0, "total_opened": len(snap["seen_opened"]), "total_slots": len(snap["seen_slots"]), "total_facts": len(snap["seen_facts"]), "finalized_readonly": True}
    else:
        stall_state = tracker.observe_round(opened_urls=[s.get("url") for s in sources if s.get("url")], grounded_facts=[f for row in ledger for f in row["findings"]])
        try:
            blob = tracker.export_state(); blob["seen_tracks"] = sorted(track_ids); _write_json_atomic(stall_path, blob, indent=None)
        except OSError as exc:
            print(f"wide_research: 停滞状态写盘失败（本轮不跨轮续算）: {exc}", file=sys.stderr)
    if stall_state.get("stop_recommended") and any(not row["error"] for row in ledger):
        gates["warnings"].append({"id": "coverage_stalled", "detail": ("研究覆盖连续停滞（本轮零新增来源/findings），" "建议停止扩展检索并基于现有已验证证据收尾汇总")})
        if not gates["failures"]: gates["conclusion_cap"] = engine_states.CONCLUSION_CAP_MEDIUM
    return stall_state
def cmd_merge(args: argparse.Namespace) -> int:
    tracks = normalize_tracks(args.tracks, 9) if args.tracks else []; run_dir = Path(args.run_dir).expanduser(); results = load_track_results(run_dir, tracks or None)
    sources, ledger = build_ledger(results); independence = cluster_sources(sources); annotate_source_independence(ledger, independence); loaded = _load_synthesis_inputs(args)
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
        primary = check_report("\n".join(p for p in (summary, answer) if p), sources); appendix = "\n".join([*caveats, *unanswered])
        cite_bind = combine_reports(primary, check_report(appendix, sources, review_narrative=False) if appendix.strip() else None); bind_file = run_dir / "cite-bind.json"
        try:
            _write_json_atomic(bind_file, cite_bind); cite_bind_path = str(bind_file)
        except OSError as exc:
            print(f"wide_research: 引用绑定结果写盘失败: {exc}", file=sys.stderr)
            return 2
    independence_path: str | None = None
    ind_file = run_dir / "source-independence.json"
    try:
        _write_json_atomic(ind_file, independence); independence_path = str(ind_file)
    except OSError as exc:
        print(f"wide_research: 来源独立性审计结果写盘失败: {exc}", file=sys.stderr)
        return 2
    preset = (getattr(args, "preset", "") or "").strip().lower(); extra_warnings = audit_industry_report(answer, caveats, unanswered) if preset == "industry" else None
    gates = evaluate_gates(sources, ledger, caveats, unanswered, cite_bind, independence, extra_warnings=extra_warnings); stall_state = _update_coverage_stall(run_dir, sources, ledger, gates)
    warnings = [w["detail"] for w in gates["warnings"]]; write_html = bool(getattr(args, "write_html", False))
    if write_html: write_report = True
    report = ""; report_path = None; html_report_path = None
    if write_report:
        report = render_report(args.question or "Wide Research", summary, answer, sources, warnings, conclusion_cap=gates["conclusion_cap"], caveats=caveats, unanswered=unanswered, independence=independence)
        report_path = persist_report(run_dir, args.question or "wide-research", report)
        if write_html and report_path: html_report_path = persist_html_report(report_path, args.question or "Wide Research", report)
    stats = {"plannedTracks": len(ledger), "completedTracks": sum(1 for r in ledger if not r["error"]), "failedTracks": sum(1 for r in ledger if r["error"]), "sourceCount": len(sources), "independentSourceScore": independence["total_independence"], "independentClusters": independence["independent_cluster_count"]}
    if pointer_only and report_path:
        print(dumps({
            "question": args.question or "",
            "delivery_mode": "pointer",
            "executive_summary": summary,
            "conclusion_cap": gates["conclusion_cap"],
            "passed": gates["passed"],
            "stats": stats,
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
    print(dumps({"question": args.question or "", "delivery_mode": "inline", "stats": stats, "sources": sources, "ledger": ledger, "caveats": caveats, "unanswered_questions": unanswered, "warnings": warnings, "quality_gate_results": gates, "stall_state": stall_state, "report": report, "report_path": report_path, "html_report_path": html_report_path, "cite_bind": cite_bind, "cite_bind_path": cite_bind_path, "source_independence": independence, "source_independence_path": independence_path}))
    return 1 if cite_bind and cite_bind["hard_failure"] else 0
_WIDE_RUN_CACHE_LOCK = threading.Lock()
_WIDE_RUN_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_WIDE_RUN_INFLIGHT: dict[str, threading.Event] = {}
_WIDE_RUN_CACHE_TTL_S = 180.0
_WIDE_RUN_CACHE_MAX = 32

def clear_wide_run_cache() -> None:
    """清空进程内 wide_research run L1 缓存。"""
    with _WIDE_RUN_CACHE_LOCK:
        _WIDE_RUN_CACHE.clear()

def _execute_track_search(track: dict[str, Any], *, max_results: int, timeout: int, depth: str, mode: str, shared_cache: Any, finding_urls_out: dict[str, list[str]] | None = None, track_routes_out: dict[str, dict[str, Any]] | None = None, relevance_question: str | None = None) -> dict[str, Any]:
    """确定性单轨检索执行器：直接调用 Argo super_search，透传轨道意图与源前置，返回标准化 track 结果。"""
    from search import super_search
    track_intent = str(track.get("intent") or "").strip().lower() or None
    track_boost = list(track.get("engines_boost") or []) or None
    search_kwargs: dict[str, Any] = {
        "query": track["question"],
        "n": max_results,
        "timeout": timeout,
        "depth": depth,
        "mode": mode,
        "skip_cache": False,
        "cache": shared_cache,
        "context": "research",
        "envelope": False,
    }
    if track_boost:
        search_kwargs["engines_boost"] = track_boost
    if track_intent:
        search_kwargs["declared_intent"] = track_intent
    if track_intent == "academic":
        search_kwargs["academic_pipe"] = True
    if track.get("exclude_domains"):
        search_kwargs["exclude_domains"] = list(track["exclude_domains"])
    res = super_search(**search_kwargs)
    if track_routes_out is not None:
        track_routes_out[track["id"]] = {
            "domain": res.get("domain") or "",
            "engines_used": list(res.get("engines_used") or []),
            "declared_intent": track_intent,
            "engines_boost": track_boost or [],
            "route_reason": res.get("route_reason") or "",
        }
    hits = res.get("results") or []
    sources: list[dict[str, Any]] = []
    findings: list[str] = []
    finding_urls: list[str] = []
    for h in hits[:MAX_SOURCES_PER_TRACK]:
        url = str(h.get("url") or "").strip()
        title = str(h.get("title") or "").strip()
        snippet = str(h.get("snippet") or "").strip()
        if not (url and title): continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"): continue
        score = float(h.get("score") or 0.0)
        conf = "high" if (score >= 0.72 or len(h.get("consensus_engines") or []) >= 2) else ("medium" if score >= 0.45 else "low")
        claim = _clip(f"{title}：{snippet}" if snippet else title, CLIP["claim"])
        sources.append({
            "title": _clip(title, CLIP["title"]),
            "url": _clip(url, CLIP["url"]),
            "source_type": _clip(h.get("source") or "web", CLIP["source_type"]),
            "claim": claim,
            "excerpt": _clip(snippet or title, CLIP["excerpt"]),
            "confidence": conf,
            "limitations": "Deterministic retrieval snippet; verify primary document for high-stakes claims.",
        })
        if snippet:
            findings.append(_clip(f"{title}：{_safe_slice(snippet, 240)}", CLIP["finding"]))
            finding_urls.append(canonical_url(url))
    if finding_urls_out is not None:
        finding_urls_out[track["id"]] = finding_urls[:MAX_FINDINGS_PER_TRACK]
    gaps: list[str] = []
    if not sources: gaps.append(f"轨道「{track['title']}」未检索到可用一手链接，建议更换关键词或人工复核。")
    elif len(sources) < 2: gaps.append(f"轨道「{track['title']}」仅命中 1 条来源，缺少交叉印证。")
    summary = _clip(f"{track['title']}：命中 {len(sources)} 条信源。" + (f" 首要发现：{findings[0][:200]}" if findings else ""), CLIP["summary"])
    raw_err = None
    if not sources and res.get("errors"):
        errs = res["errors"]
        raw_err = "; ".join(f"{k}: {v}" for k, v in errs.items()) if isinstance(errs, dict) else str(errs)
    row = normalize_track_result({
        "track_id": track["id"], "summary": summary, "findings": findings[:MAX_FINDINGS_PER_TRACK],
        "sources": sources, "disagreements": [], "gaps": gaps, "error": raw_err,
    }, track["id"])
    row["finding_urls"] = finding_urls[:MAX_FINDINGS_PER_TRACK]
    if relevance_question and row["sources"]:
        thr = relevance_threshold()
        scores = score_source_relevance(relevance_question, row["sources"])
        flags = _off_topic_flags(relevance_question, row["sources"], scores, thr)
        for s, sc, off in zip(row["sources"], scores, flags):
            s["relevance"] = sc; s["off_topic"] = bool(off)
        if all(flags):
            anchor = question_anchor(relevance_question)
            if max(scores) >= thr and anchor:
                reason = f"均未命中实体锚点「{anchor}」（最高分 {max(scores):.2f}）"
            else:
                reason = f"相关性均低于阈值 {thr:.2f}（最高 {max(scores):.2f}）"
            row["gaps"].append(f"轨道「{track['title']}」{len(scores)} 条来源{reason}，缺少直接证据。")
    return row

def _cite_bind_enabled(requested: bool, preset_key: str) -> bool:
    """引用句绑定门禁：显式开启 > 环境开关 > 预设条件（industry/academic 自动开启）。

    环境变量 ARGO_WIDE_CITE_BIND：``0`` 强制关闭，``1`` 强制开启，空/auto 按预设。
    自动开启只降结论上限、不让 CLI 以非零退出（显式 --cite-bind 才作为硬门）。
    """
    if requested:
        return True
    try:
        from engine_env import get_env
        raw = str(get_env("ARGO_WIDE_CITE_BIND", "") or "").strip().lower()
    except Exception:
        raw = str(os.environ.get("ARGO_WIDE_CITE_BIND", "") or "").strip().lower()
    if raw in ("0", "false", "no", "off", "disable", "disabled"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return (preset_key or "").strip().lower() in ("industry", "academic")


def run_wide_research(
    question: str,
    *,
    tracks: list[dict[str, Any]] | None = None,
    preset: str = "",
    run_dir: str | Path | None = None,
    max_tracks: int = 6,
    max_results: int = 5,
    timeout: int = 15,
    depth: str = "balanced",
    mode: str = "auto",
    max_workers: int = 6,
    straggler_grace_s: float = 5.0,
    followup: bool = True,
    cite_bind: bool = False,
    write_report: bool = False,
    write_html: bool = False,
    pointer_only: bool = False,
    use_cache: bool | None = None,
) -> dict[str, Any]:
    """端到端确定性多轨并行广泛研究（零 LLM 往返延迟，支持法定人数剪枝与自动补漏）。"""
    q = (question or "").strip()
    if not q: raise ValueError("wide_research run requires a non-empty question")
    _topic, _scope_suffix, _query_ops = resolve_query_scope(q)  # shift-left：入口解析一次，全部轨道（含补漏/差异化重跑）继承同一作用域
    preset_key = (preset or "").strip().lower()
    preset_auto_detected = False
    preset_info: dict[str, Any] | None = None
    if tracks:
        planned = normalize_tracks(tracks, max_tracks)
    else:
        if not preset_key:
            preset_info = explain_preset_detection(_topic)
            preset_key = preset_info["preset"]
            preset_auto_detected = True
        planned = build_preset_tracks(preset_key, _topic, min(max_tracks, 4))
    if len(planned) < 2: raise ValueError("wide_research run 至少需要 2 条有效轨道")
    effective_cite_bind = _cite_bind_enabled(cite_bind, preset_key)
    from cache_guard import no_cache_enabled
    no_cache = use_cache is False or no_cache_enabled()
    in_pytest = use_cache is None and bool(os.environ.get("PYTEST_CURRENT_TEST"))
    ckey = None
    if not no_cache and not in_pytest and not run_dir and not write_report and not write_html and not pointer_only:
        ckey = hashlib.sha1(json.dumps([q.lower(), preset_key, [t["id"] + ":" + t["question"] for t in planned], max_results, depth, mode, bool(followup), bool(effective_cite_bind), relevance_threshold(), homogeneity_threshold(), clifford_enabled()], ensure_ascii=False).encode("utf-8")).hexdigest()
    inflight_ev: threading.Event | None = None
    if ckey is not None:
        while True:
            with _WIDE_RUN_CACHE_LOCK:
                hit = _WIDE_RUN_CACHE.get(ckey)
                if hit is not None and (time.monotonic() - hit[0]) < _WIDE_RUN_CACHE_TTL_S:
                    out = copy.deepcopy(hit[1]); out["wide_cached"] = True; return out
                wait_ev = _WIDE_RUN_INFLIGHT.get(ckey)
                if wait_ev is None:
                    inflight_ev = threading.Event(); _WIDE_RUN_INFLIGHT[ckey] = inflight_ev; break
            wait_ev.wait(timeout=max(5.0, float(timeout)))
    try:
        t0 = time.perf_counter()
        from bounded_run import run_bounded, TaskError
        try:
            from cache import get_shared_cache
            shared_cache = get_shared_cache()
        except Exception:
            shared_cache = None
        _, stage_warnings = stage_tracks(planned)
        do_write = bool(write_report or write_html or pointer_only)
        persist_tracks = bool(run_dir or do_write)
        target_dir = Path(run_dir).expanduser() if run_dir else (Path(tempfile.mkdtemp(prefix="argo-wide-")) if do_write else None)
        tracks_dir = (target_dir / "tracks") if (persist_tracks and target_dir is not None) else None
        if tracks_dir is not None:
            tracks_dir.mkdir(parents=True, exist_ok=True)
        all_results: list[dict[str, Any]] = []
        finding_urls_by_track: dict[str, list[str]] = {}
        track_routes_by_id: dict[str, dict[str, Any]] = {}
        grace = max(0.0, float(straggler_grace_s or 0.0))
        def _dispatch(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
            batch = attach_scope_to_items(batch, _scope_suffix, key="question")
            bound = float(timeout * 2 + 5)
            finished, unfinished = run_bounded(
                batch,
                lambda tr: _execute_track_search(tr, max_results=max_results, timeout=timeout, depth=depth, mode=mode, shared_cache=shared_cache, finding_urls_out=finding_urls_by_track, track_routes_out=track_routes_by_id, relevance_question=_topic),
                bound,
                max_workers=min(len(batch), max(1, int(max_workers))),
                quorum_ratio=0.75 if grace > 0 else None,
                straggler_grace_s=grace if grace > 0 else None,
            )
            out_rows: list[dict[str, Any]] = []
            for tr, val in finished:
                row = normalize_track_result({"error": str(val.exc)}, tr["id"]) if isinstance(val, TaskError) else val
                out_rows.append(row)
                if tracks_dir is not None: _write_json_atomic(tracks_dir / f"{tr['id']}.json", row, indent=2)
            for tr in unfinished:
                row = normalize_track_result({"status": "cancelled_straggler" if grace > 0 else "failed", "error": f"cancelled_straggler (grace {grace:.1f}s)" if grace > 0 else f"timeout (>{bound:.0f}s)"}, tr["id"])
                out_rows.append(row)
                if tracks_dir is not None: _write_json_atomic(tracks_dir / f"{tr['id']}.json", row, indent=2)
            # 账本编号必须可复现：按批次输入顺序返回，而不是线程完成顺序
            by_id = {row["track_id"]: row for row in out_rows}
            return [by_id[tr["id"]] for tr in batch if tr["id"] in by_id]
        # 确定性检索各轨相互独立，合并为单波并行，避免 presets 的 agent 阶段屏障把延迟翻倍
        all_results.extend(_dispatch(planned))
        homogenization = detect_track_homogenization(all_results)
        use_clifford = clifford_enabled()
        clifford_stage1 = analyze_tracks_clifford(all_results, question=_topic) if use_clifford else None
        need_rediff = bool(homogenization["homogenized"] or (clifford_stage1 and clifford_stage1.get("semantic_homogenized")))
        if need_rediff:
            # 多轨退化为单次检索（URL 同质或 Clifford 语义同质）：用短查询（主实体 + 轨道关键词）逐轨差异化重跑，
            # 若用户未用 site: 锁定单站，自动附带 -site:<跨轨高频重复域> 强制上游原生下推换源。
            _excl_hosts = [] if (_query_ops or {}).get("sites") else _overrepresented_hosts(all_results, limit=3)
            diff_tracks = differentiate_tracks(planned, _topic, exclude_hosts=_excl_hosts)
            if diff_tracks:
                before = homogenization["mean_jaccard"]
                all_results = _merge_redispatch(all_results, _dispatch(diff_tracks))
                homogenization = detect_track_homogenization(all_results)
                homogenization["before_mean_jaccard"] = before
                homogenization["redifferentiated_tracks"] = [t["id"] for t in diff_tracks]
                if _excl_hosts: homogenization["excluded_hosts"] = _excl_hosts
                homogenization["detected"] = True
                if clifford_stage1 and clifford_stage1.get("semantic_homogenized"):
                    homogenization["semantic_triggered"] = True
                    homogenization["before_mean_coherence"] = clifford_stage1.get("mean_coherence")
                    clifford_stage1 = analyze_tracks_clifford(all_results, question=_topic)
                if tracks_dir is not None:
                    for _row in all_results: _write_json_atomic(tracks_dir / f"{_row['track_id']}.json", _row, indent=2)
        followup_tracks: list[dict[str, Any]] = []
        if followup:
            _, tmp_ledger = build_ledger(all_results)
            followup_tracks = plan_followup(tmp_ledger, planned, max_tracks=2, research_question=_topic, clifford_analysis=clifford_stage1)
            if followup_tracks: all_results.extend(_dispatch(followup_tracks))
        sources, ledger = build_ledger(all_results)
        relevance = annotate_relevance(sources, _topic)
        url_to_key = {canonical_url(s["url"]): s["key"] for s in sources}
        clifford_final = analyze_tracks_clifford(attach_source_keys(all_results, url_to_key, canonical_url), question=_topic) if use_clifford else None
        independence = cluster_sources(sources); annotate_source_independence(ledger, independence)
        caveats = [d for row in ledger for d in row.get("disagreements") or []][:12]
        if clifford_final:
            for t in clifford_final.get("wedge_tensions") or []:
                detail = str(t.get("detail") or "").strip()
                if detail and detail not in caveats and len(caveats) < 12: caveats.append(detail)
        unanswered = [g for row in ledger for g in row.get("gaps") or []][:12]
        semantic_contradictions = 0
        try:
            import semantic_evidence as _sem
            if _sem.enabled() and sources:
                sem_items = [
                    {"url": s["url"], "title": s.get("title") or "", "text": f"{s.get('claim') or ''} {s.get('excerpt') or ''}".strip()}
                    for s in sources[:6]
                    if (s.get("claim") or s.get("excerpt"))
                ]
                verdicts = _sem.assess_support(_topic, sem_items, allow_heuristic=False) if sem_items else None
                if isinstance(verdicts, dict):
                    for s in sources[:6]:
                        v = verdicts.get(s["url"])
                        if isinstance(v, dict) and v.get("contradicts"):
                            semantic_contradictions += 1
                            note = f"语义核验分歧（{s['key']}）：{s.get('title') or s['url']}"
                            if note not in caveats and len(caveats) < 12:
                                caveats.append(note)
        except Exception:
            pass
        completed_cnt = sum(1 for r in ledger if not r["error"])
        summary = f"围绕「{_topic}」完成 {completed_cnt}/{len(ledger)} 条并行轨道取证，归集 {len(sources)} 条信源（{independence['independent_cluster_count']} 个独立出处）。"
        answer_blocks: list[str] = []
        for row in ledger:
            if row["error"]: continue
            track_furls = row.get("finding_urls") or finding_urls_by_track.get(row["track_id"]) or []
            row_keys = list(row.get("source_keys") or [])
            if not row_keys and track_furls:
                row_keys = list(dict.fromkeys(url_to_key[u] for u in track_furls if u in url_to_key))
            block = [f"### {row['track_id']}", row["summary"]]
            for idx_f, f in enumerate(row.get("findings") or []):
                sk = url_to_key.get(track_furls[idx_f], "") if idx_f < len(track_furls) else ""
                if not sk:
                    sk = row_keys[idx_f] if idx_f < len(row_keys) else (row_keys[0] if row_keys else "")
                block.append(f"- {f}" + (f" [{sk}]" if sk else ""))
            answer_blocks.append("\n".join(block))
        answer = "\n\n".join(answer_blocks)
        cb = check_report("\n".join(p for p in (summary, answer) if p), sources) if effective_cite_bind else None
        extra_warnings = audit_industry_report(answer, caveats, unanswered) if preset_key == "industry" else None
        gates = evaluate_gates(sources, ledger, caveats, unanswered, cb, independence, extra_warnings=extra_warnings, relevance=relevance, homogenization=homogenization, clifford=clifford_final)
        warnings = [*stage_warnings, *(w["detail"] for w in gates["warnings"])]
        report_text = render_report(_topic, summary, answer, sources, warnings, conclusion_cap=gates["conclusion_cap"], caveats=caveats, unanswered=unanswered, independence=independence)
        report_path = persist_report(target_dir, _topic, report_text) if (do_write and target_dir is not None) else None
        html_report_path = persist_html_report(report_path, _topic, report_text) if (write_html and report_path) else None
        stats = {"plannedTracks": len(planned), "followupTracks": len(followup_tracks), "completedTracks": completed_cnt, "failedTracks": len(ledger) - completed_cnt, "sourceCount": len(sources), "independentSourceScore": independence["total_independence"], "independentClusters": independence["independent_cluster_count"], "semanticContradictions": semantic_contradictions, "relevantSourceCount": relevance["relevant"], "offTopicSourceCount": relevance["off_topic"], "homogenizationMeanJaccard": homogenization["mean_jaccard"], "redifferentiatedTracks": len(homogenization.get("redifferentiated_tracks") or []), "cliffordMeanCoherence": clifford_final["mean_coherence"] if clifford_final else None, "cliffordMeanWedge": clifford_final["mean_wedge_norm"] if clifford_final else None, "cliffordTensionCount": len(clifford_final.get("wedge_tensions") or []) if clifford_final else 0, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}
        payload: dict[str, Any] = {
            "question": q, "preset": preset_key or "custom", "run_dir": str(target_dir) if target_dir is not None else "",
            "delivery_mode": "pointer" if (pointer_only and report_path) else "inline",
            "executive_summary": summary, "conclusion_cap": gates["conclusion_cap"], "passed": gates["passed"],
            "stats": stats, "warnings": warnings, "quality_gate_results": gates,
            "report_path": report_path, "html_report_path": html_report_path,
            "cite_bind_auto": bool(effective_cite_bind and not cite_bind),
            "relevance": relevance, "homogenization": homogenization,
            "clifford_interaction": build_synthesis_brief(clifford_final) if clifford_final else None,
            "routing": {
                "preset": preset_key or "custom",
                "preset_auto_detected": preset_auto_detected,
                "preset_reason": (preset_info["reason"] if preset_info else (f"用户显式指定预设 [{preset_key}]" if preset_key else "用户自定义轨道")),
                "preset_signals": (preset_info["matched_signals"] if preset_info else []),
                "track_routes": track_routes_by_id,
            },
        }
        if not (pointer_only and report_path):
            payload.update({"sources": sources, "ledger": ledger, "caveats": caveats, "unanswered_questions": unanswered, "source_independence": independence, "cite_bind": cb, "report": report_text})
        else:
            payload["unresolved_count"] = len(caveats) + len(unanswered)
        if _scope_suffix: payload["query_scope"] = query_scope_report(_scope_suffix, _query_ops)
        if ckey is not None:
            with _WIDE_RUN_CACHE_LOCK:
                if len(_WIDE_RUN_CACHE) >= _WIDE_RUN_CACHE_MAX: _WIDE_RUN_CACHE.pop(next(iter(_WIDE_RUN_CACHE)), None)
                _WIDE_RUN_CACHE[ckey] = (time.monotonic(), copy.deepcopy(payload))
        return payload
    finally:
        if ckey is not None and inflight_ev is not None:
            with _WIDE_RUN_CACHE_LOCK: _WIDE_RUN_INFLIGHT.pop(ckey, None)
            inflight_ev.set()

def cmd_run(args: argparse.Namespace) -> int:
    try:
        tracks = normalize_tracks(args.tracks, args.max_tracks) if args.tracks else None
        payload = run_wide_research(
            args.question, tracks=tracks, preset=args.preset, run_dir=args.run_dir or None,
            max_tracks=args.max_tracks, max_results=args.max_results, timeout=args.timeout,
            depth=args.depth, mode=args.mode, max_workers=args.max_workers,
            straggler_grace_s=args.straggler_grace, followup=not args.no_followup,
            cite_bind=args.cite_bind, write_report=args.write_report,
            write_html=args.write_html, pointer_only=args.pointer_only,
        )
    except (ValueError, OSError) as exc:
        print(f"wide_research run: {exc}", file=sys.stderr); return 2
    print(dumps(payload))
    cb = payload.get("cite_bind")
    # 自动引用绑定只降结论上限；显式 --cite-bind 才作为非零退出硬门。
    return 1 if (bool(getattr(args, "cite_bind", False)) and isinstance(cb, dict) and cb.get("hard_failure")) else 0

def cmd_followup(args: argparse.Namespace) -> int:
    tracks = normalize_tracks(args.tracks, 9) if args.tracks else []; run_dir = Path(args.run_dir).expanduser(); results = load_track_results(run_dir, tracks or None)
    sources, ledger = build_ledger(results)
    q = getattr(args, "question", "") or ""
    clifford_a = analyze_tracks_clifford(results, question=q) if clifford_enabled() else None
    gates = evaluate_gates(sources, ledger, [], [], clifford=clifford_a)
    follow_ups = plan_followup(ledger, tracks, args.max_tracks, research_question=q, clifford_analysis=clifford_a)
    print(dumps({"follow_up_tracks": follow_ups, "triggered": bool(follow_ups), "conclusion_cap": gates["conclusion_cap"], "warnings": [w["id"] for w in gates["warnings"]], "clifford_interaction": build_synthesis_brief(clifford_a) if clifford_a else None}))
    return 0
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wide_research", description=__doc__.splitlines()[0]); sub = parser.add_subparsers(dest="command", required=True); p_stage = sub.add_parser("stage", help="轨道按 depends_on 分阶段")
    p_stage.add_argument("--tracks", default="", help="轨道 JSON 数组（内联或文件路径）；使用 --preset 时可省略"); p_stage.add_argument("--preset", choices=VALID_PRESETS, default="", help="内置领域 MECE 拆轨预设（industry/tech/academic/general）")
    p_stage.add_argument("--question", default="", help="配合 --preset 使用的目标研究主题"); p_stage.add_argument("--max-tracks", type=int, default=9); p_stage.add_argument("--json", action="store_true", help="兼容仓库 CLI 惯例；输出本就是 JSON")
    p_stage.set_defaults(func=cmd_stage); p_merge = sub.add_parser("merge", help="轨道产出 → 账本 + 门禁 + 报告"); p_merge.add_argument("--run-dir", required=True, help="本次研究运行目录（含 tracks/*.json）")
    p_merge.add_argument("--tracks", default="", help="轨道 JSON（与 stage 同输入），用于交叉校验缺失产出"); p_merge.add_argument("--question", default="")
    p_merge.add_argument("--preset", choices=VALID_PRESETS, default="", help="启用对应领域门禁（industry：证伪条件与量化口径检查）"); p_merge.add_argument("--summary", default="", help="执行摘要（模型写）")
    p_merge.add_argument("--answer", default="", help="综合正文 Markdown（模型写）"); p_merge.add_argument("--synthesis", default="", help="综合 JSON 文件（answer/executive_summary/caveats/unanswered_questions）")
    p_merge.add_argument("--cite-bind", action="store_true", help="启用引用句绑定门禁（标记解析、数字完整匹配、引号逐字匹配）；硬失败非零退出并降 cap 到 low"); p_merge.add_argument("--caveats", default="", help="JSON 数组或每行一条（无 --synthesis 时生效）")
    p_merge.add_argument("--unanswered", default="", help="JSON 数组或每行一条（无 --synthesis 时生效）"); p_merge.add_argument("--write-report", action="store_true", help="报告落盘 <run-dir>/<ts>-<slug>.md")
    p_merge.add_argument("--write-html", action="store_true", help="同时生成离线单文件 HTML 研报（自动开启 --write-report）"); p_merge.add_argument("--pointer-only", action="store_true", help="落盘报告并仅向 stdout 返回极简指针（省主会话上下文）")
    p_merge.add_argument("--json", action="store_true", help="兼容仓库 CLI 惯例；输出本就是 JSON"); p_merge.set_defaults(func=cmd_merge); p_fu = sub.add_parser("followup", help="基于已落盘轨道产出与门禁，生成最多 1 轮靶向补漏轨道")
    p_fu.add_argument("--run-dir", required=True, help="本次研究运行目录（含 tracks/*.json）"); p_fu.add_argument("--tracks", default="", help="原轨道 JSON，用于恢复标题与问题"); p_fu.add_argument("--question", default="", help="原研究问题（用于离题短查询补漏）"); p_fu.add_argument("--max-tracks", type=int, default=2, help="最多补漏轨道数（默认 2）")
    p_fu.add_argument("--json", action="store_true", help="兼容仓库 CLI 惯例；输出本就是 JSON"); p_fu.set_defaults(func=cmd_followup)
    p_run = sub.add_parser("run", help="端到端并行多轨广泛研究（零 LLM 延迟，含法定人数剪枝/自动补漏/门禁/HTML）")
    p_run.add_argument("--question", required=True, help="研究主题或核心问题")
    p_run.add_argument("--preset", choices=VALID_PRESETS, default="", help="内置 MECE 预设（industry/tech/academic/general；无 --tracks 时默认 general）")
    p_run.add_argument("--tracks", default="", help="自定义轨道 JSON 数组（内联或路径）")
    p_run.add_argument("--run-dir", default="", help="运行目录（省略则自动创建临时目录）")
    p_run.add_argument("--max-tracks", type=int, default=6); p_run.add_argument("-n", "--max-results", type=int, default=5)
    p_run.add_argument("--timeout", type=int, default=15); p_run.add_argument("--depth", choices=("fast", "balanced", "deep"), default="balanced")
    p_run.add_argument("--mode", choices=("fast", "auto", "deep", "budget"), default="auto"); p_run.add_argument("--max-workers", type=int, default=6)
    p_run.add_argument("--straggler-grace", type=float, default=5.0); p_run.add_argument("--no-followup", action="store_true", help="关闭自动 1 轮靶向补漏")
    p_run.add_argument("--cite-bind", action="store_true"); p_run.add_argument("--write-report", action="store_true"); p_run.add_argument("--write-html", action="store_true"); p_run.add_argument("--pointer-only", action="store_true")
    p_run.add_argument("--json", action="store_true"); p_run.set_defaults(func=cmd_run)
    args = parser.parse_args(argv); return int(args.func(args))
if __name__ == "__main__": raise SystemExit(main())
