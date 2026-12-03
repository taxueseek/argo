#!/usr/bin/env python3
"""wide_research.py — 广泛研究的机器侧原语（skill 形态）。

与 DSH 插件 `@taxueseek/argo-dsh` 的 wide_research 共用同一套证据语义，
但宿主能力不同：插件靠 ctx.subagents 派 worker、outputSchema 拿结构化
结果；skill 形态的宿主只有 bash，所以这里只做**确定性机器侧**：

  stage  — 轨道按 depends_on 分阶段（复用 research_work_packages 的分层）
  merge  — 各轨道 worker 产出 → 跨轨道来源账本（URL 去重、http(s) 门）
           → 宽表门禁（failures→low / warnings→medium / 干净→high；
             可选 --cite-bind 做引用句绑定核验）
           → Markdown 报告落盘

规划（拆轨道）、worker 取证、综合写作这三步是模型判断，不属于机器，
协议见 references/research-protocol.md 的「广泛研究（skill 形态）」一节。

用法：
  python3 scripts/wide_research.py stage --tracks '<json 数组>'
  python3 scripts/wide_research.py merge --run-dir <dir> [--question ...] [--write-report]

merge 的输入是 <run-dir>/tracks/<track-id>.json，每个文件形如：
  {"track_id": "...", "summary": "...", "findings": [...],
   "sources": [{"title","url","source_type","claim","excerpt",
                "confidence","limitations"}],
   "disagreements": [...], "gaps": [...], "error": 可选}
输出（stdout，--json）：账本 + stats + quality_gate_results + report_path。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_io import dumps  # noqa: E402
import engine_states  # noqa: E402
from cite_bind import check_report, combine_reports  # noqa: E402
from wide_research_presets import (  # noqa: E402
    audit_industry_report,
    build_industry_tracks,
    persist_html_report,
)
from source_independence import cluster_sources  # noqa: E402
from url_canon import canonical_url  # noqa: E402
from research_gates import CoverageStallTracker  # noqa: E402
from research_work_packages import stage_work_packages  # noqa: E402

MAX_SOURCES_PER_TRACK = 8
MAX_FINDINGS_PER_TRACK = 8
MAX_DISAGREEMENTS = 6
MAX_GAPS = 6
CLIP = {
    "title": 240,
    "url": 2000,
    "source_type": 80,
    "claim": 1000,
    "excerpt": 1200,
    "limitations": 480,
    "summary": 2500,
    "finding": 1200,
    "disagreement": 1000,
    "gap": 1000,
}


def _clip(value: Any, limit: int, default: str = "") -> str:
    text = str(value if value is not None else default).strip()
    return text[:limit]


def normalize_track(raw: Any, index: int) -> dict[str, Any] | None:
    """对齐插件 normalizeTrack：id/title/question 必需，rationale/depends_on 可选。"""
    if not isinstance(raw, dict):
        return None
    title = _clip(raw.get("title"), 120)
    question = _clip(raw.get("question"), 800)
    if not title or not question:
        return None
    track_id = _clip(raw.get("id") or f"track-{index + 1}", 64)
    track_id = re.sub(r"[^a-z0-9_-]+", "-", track_id.lower()).strip("-") or f"track-{index + 1}"
    return {
        "id": track_id,
        "title": title,
        "question": question,
        "rationale": _clip(raw.get("rationale"), 360, "Independent evidence-collection angle."),
        "depends_on": [str(d).strip() for d in (raw.get("depends_on") or []) if str(d).strip()][:8],
    }


def normalize_tracks(raw: Any, maximum: int = 9) -> list[dict[str, Any]]:
    """接受 list / JSON 字符串 / {"tracks": [...]}，去重、截断到 maximum。"""
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if not text.startswith(("[", "{")):
            p = Path(text).expanduser()
            if p.is_file():
                text = p.read_text(encoding="utf-8")
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"tracks 不是合法 JSON: {exc}") from exc
    if isinstance(raw, dict):
        raw = raw.get("tracks") or []
    if not isinstance(raw, list):
        raise ValueError("tracks 须为数组")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        if len(out) >= maximum:
            break
        track = normalize_track(item, i)
        if not track or track["id"] in seen:
            continue
        seen.add(track["id"])
        out.append(track)
    return out


def build_cross_lingual_tracks(question: str, maximum: int = 4) -> list[dict[str, Any]]:
    """为溯源与多语言任务自动构建分阶段跨语言长程轨道。"""
    q = (question or "").strip()
    has_tracing = bool(re.search(
        r"(?:溯源|起源|出处|最初|源头|提出者|发明|草案|历史沿革|origin|provenance|root cause|first proposed|specification|rfc|cve)",
        q, re.I
    ))
    tracks = []
    tracks.append({
        "id": "track-primary-lang",
        "title": "原语言背景与核心定义",
        "question": f"{q} 背景 定义 现状",
        "rationale": "Primary language overview and conceptual framing.",
        "depends_on": [],
    })
    if has_tracing or len(tracks) < maximum:
        tracks.append({
            "id": "track-origin-trace",
            "title": "源头出处与权威一手规范长程溯源",
            "question": f"{q} original paper inception specification first proposed RFC official repository",
            "rationale": "Cross-lingual long-range tracing for primary sources, papers, or official specifications.",
            "depends_on": ["track-primary-lang"],
        })
        tracks.append({
            "id": "track-cross-reconciliation",
            "title": "多语言证据交叉对账与互补验证",
            "question": f"{q} milestone benchmark evaluation comparison timeline",
            "rationale": "Cross-lingual reconciliation of evidence, timeline differences, and complementary facts.",
            "depends_on": ["track-origin-trace"],
        })
    return tracks[:maximum]



def stage_tracks(tracks: list[dict[str, Any]]) -> tuple[list[list[dict[str, Any]]], list[str]]:
    """轨道分层。work package 的分层逻辑与轨道同构：id/question/depends_on。"""
    packages = [
        {"id": t["id"], "question": t["question"], "depends_on": t["depends_on"]}
        for t in tracks
    ]
    stages, warnings = stage_work_packages(packages)
    by_id = {t["id"]: t for t in tracks}
    return [[by_id[p["id"]] for p in stage if p["id"] in by_id] for stage in stages], warnings


def normalize_source(raw: Any) -> dict[str, Any] | None:
    """对齐插件 normalizeSource：title/url/claim 必需，仅 http(s) 入账。"""
    if not isinstance(raw, dict):
        return None
    title = _clip(raw.get("title"), CLIP["title"])
    url = _clip(raw.get("url"), CLIP["url"])
    claim = _clip(raw.get("claim"), CLIP["claim"])
    if not title or not url or not claim:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return None
    confidence = str(raw.get("confidence") or "low").lower()
    if confidence not in ("high", "medium"):
        confidence = "low"
    return {
        "title": title,
        "url": url,
        "source_type": _clip(raw.get("source_type") or raw.get("sourceType"), CLIP["source_type"], "web"),
        "claim": claim,
        "excerpt": _clip(raw.get("excerpt"), CLIP["excerpt"], "No excerpt supplied."),
        "confidence": confidence,
        "limitations": _clip(raw.get("limitations"), CLIP["limitations"],
                             "Not independently verified by the orchestrator."),
    }


def normalize_track_result(raw: Any, track_id: str) -> dict[str, Any]:
    """对齐插件 normalizeResearch 的字段与截断。error 轨道保留错误信息。"""
    record = raw if isinstance(raw, dict) else {}
    sources: list[dict[str, Any]] = []
    for item in (record.get("sources") or [])[:MAX_SOURCES_PER_TRACK]:
        source = normalize_source(item)
        if source:
            sources.append(source)
    error = _clip(record.get("error"), 800) or None
    raw_status = str(record.get("status") or "").strip().lower()
    if raw_status == "cancelled_straggler":
        status = "cancelled_straggler"
        if not error:
            error = "cancelled_straggler: exceeded quorum grace window"
    elif error:
        status = "failed"
    else:
        status = "completed"
    return {
        "track_id": track_id,
        "status": status,
        "summary": _clip(record.get("summary"), CLIP["summary"], "No usable summary returned."),
        "findings": [_clip(f, CLIP["finding"]) for f in (record.get("findings") or [])[:MAX_FINDINGS_PER_TRACK]],
        "sources": sources,
        "disagreements": [_clip(d, CLIP["disagreement"]) for d in (record.get("disagreements") or [])[:MAX_DISAGREEMENTS]],
        "gaps": [_clip(g, CLIP["gap"]) for g in (record.get("gaps") or [])[:MAX_GAPS]],
        "error": error,
    }


def load_track_results(run_dir: Path, tracks: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """读 <run-dir>/tracks/*.json。给了 --tracks 时交叉校验：缺失产出的轨道记失败行，
    防 worker 静默丢失（没写文件 = 没完成，门禁必须看见）。"""
    tracks_dir = run_dir / "tracks"
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    if tracks_dir.is_dir():
        for path in sorted(tracks_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                results.append(normalize_track_result({"error": f"轨道文件不可读: {exc}"}, path.stem))
                seen.add(path.stem)
                continue
            track_id = str(raw.get("track_id") or path.stem)
            seen.add(track_id)
            results.append(normalize_track_result(raw, track_id))
    elif tracks is None:
        raise FileNotFoundError(f"找不到轨道产出目录: {tracks_dir}")
    if tracks:
        for track in tracks:
            if track["id"] not in seen:
                results.append(normalize_track_result(
                    {"error": f"worker 未产出结果文件（{tracks_dir}/{track['id']}.json 不存在）"},
                    track["id"],
                ))
    if not results:
        raise FileNotFoundError(f"{tracks_dir} 下没有任何轨道产出 (*.json)")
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
            if normalized in seen:
                continue
            seen.add(normalized)
            key = f"S{len(sources) + 1}"
            sources.append({**source, "key": key})
            keys.append(key)
        ledger.append({
            "track_id": result["track_id"],
            "status": result.get("status") or ("failed" if result["error"] else "completed"),
            "summary": result["summary"],
            "findings": result["findings"],
            "source_keys": keys,
            "disagreements": result["disagreements"],
            "gaps": result["gaps"],
            "error": result["error"],
        })
    return sources, ledger


def plan_followup(
    ledger: list[dict[str, Any]],
    tracks: list[dict[str, Any]] | None = None,
    max_tracks: int = 2,
) -> list[dict[str, Any]]:
    """门禁驱动的单轮靶向补漏规划（对齐 JS buildFollowUpPlan）。"""
    limit = max(0, int(max_tracks))
    if limit == 0 or not ledger:
        return []
    by_id = {t["id"]: t for t in (tracks or [])}
    follow_ups: list[dict[str, Any]] = []
    seen: set[str] = set()

    for row in ledger:
        if len(follow_ups) >= limit:
            break
        if not row.get("error"):
            continue
        tid = row["track_id"]
        fid = f"{tid}-followup"
        if fid in seen:
            continue
        seen.add(fid)
        base = by_id.get(tid, {})
        title = base.get("title") or tid
        question = base.get("question") or f"Retry research track {tid}"
        follow_ups.append({
            "id": fid,
            "title": f"补漏：{title}",
            "question": question,
            "rationale": f"Targeted retry after track failure ({str(row['error'])[:120]}).",
            "depends_on": [],
        })

    for row in ledger:
        if len(follow_ups) >= limit:
            break
        gaps = row.get("gaps") or []
        if not gaps:
            continue
        top_gap = str(gaps[0]).strip()
        if not top_gap:
            continue
        tid = row["track_id"]
        fid = f"{tid}-gap"
        if fid in seen:
            continue
        seen.add(fid)
        base = by_id.get(tid, {})
        title = base.get("title") or tid
        question = base.get("question") or tid
        follow_ups.append({
            "id": fid,
            "title": f"缺口补证：{title}",
            "question": f"{question} — 重点核实缺口：{top_gap}",
            "rationale": f"Targeted follow-up for reported evidence gap: {top_gap[:180]}",
            "depends_on": [],
        })

    return follow_ups


def evaluate_gates(
    sources: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    caveats: list[str],
    unanswered: list[str],
    cite_bind: dict[str, Any] | None = None,
    independence: dict[str, Any] | None = None,
    extra_warnings: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """对齐插件 evaluateGates 的可判定谓词（recompute 门由 research.py 工作包链路负责）。

    cite_bind 传入时把引用句绑定结果并入门禁：hard_failure（dangling /
    unsupported / quote_mismatch）落 failures→low，needs_review 落 warnings
    →medium，正文零引用标记记 citation_bind_no_anchors→medium。无引用锚点
    的纯叙述句只提示复核，不凭空指控伪造。
    independence 传入时把来源独立性审计并入门禁：转载通稿聚成单簇后，
    独立性总和 <2 或簇数 <2 记 warning→medium；单源账本同样落这条
    warning；真正独立的来源行为不变。
    """
    failures: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    completed = [row for row in ledger if not row["error"]]
    failed = [row for row in ledger if row["error"]]

    if not sources:
        failures.append({"id": "no_sources", "detail": "No usable sources with real URLs were returned."})
    if not completed:
        failures.append({"id": "no_completed_tracks", "detail": "No research track completed."})
    if failed and completed:
        warnings.append({
            "id": "partial_track_failure",
            "detail": f"{len(failed)} of {len(ledger)} track(s) failed; report covers completed tracks only.",
        })
    stragglers = [row for row in ledger if row.get("status") == "cancelled_straggler"]
    if stragglers:
        warnings.append({
            "id": "straggler_cutoff",
            "detail": f"{len(stragglers)} straggler track(s) cancelled after quorum grace window.",
        })
    if sources and all(s["confidence"] != "high" for s in sources):
        warnings.append({"id": "no_high_confidence_sources",
                         "detail": "No source reached high confidence; treat claims as unverified."})
    if len(caveats) + len(unanswered) >= max(3, (len(sources) + 1) // 2):
        warnings.append({"id": "high_uncertainty",
                         "detail": f"{len(caveats)} caveats and {len(unanswered)} unanswered questions exceed the evidence threshold."})

    # 内容农场与镜像站占优检查
    farm_markers = ("ctolib.com", "coder.work", "voidcn.com", "it1352.com", "oommake.com", "py4u.net",
                    "wenku.zone", "chinadmd.com", "jb51.net", "pc6.com", "onlinedown.net")
    farm_hits = [s for s in sources if any(m in str(s.get("url", "")).lower() for m in farm_markers)]
    if farm_hits and len(farm_hits) >= (len(sources) + 1) // 2:
        warnings.append({
            "id": "content_farm_dominant",
            "detail": f"{len(farm_hits)} sources originate from content farms or SEO scraper mirrors; evidence quality severely degraded.",
        })

    if cite_bind is not None:
        counts = cite_bind.get("verdicts") or {}
        hard = sum(int(counts.get(k) or 0) for k in ("dangling", "unsupported", "quote_mismatch"))
        if hard:
            failures.append({
                "id": "citation_bind_failed",
                "detail": (
                    f"{hard} citation sentence(s) failed binding verification "
                    f"({counts.get('dangling') or 0} dangling, "
                    f"{counts.get('unsupported') or 0} unsupported, "
                    f"{counts.get('quote_mismatch') or 0} quote mismatch); "
                    "do not publish until the report citations are patched"
                ),
            })
        if counts.get("needs_review"):
            warnings.append({
                "id": "citation_bind_needs_review",
                "detail": f"{counts['needs_review']} citation sentence(s) lack a checkable numeric or quoted anchor; review manually.",
            })
        if not int(cite_bind.get("total") or 0):
            # 开了门禁却一个引用标记都没有：无从判定不等于通过，按待复核降档。
            warnings.append({
                "id": "citation_bind_no_anchors",
                "detail": "report text contains no recognizable citation markers; --cite-bind could not verify anything",
            })

    if independence is not None:
        score = float(independence.get("total_independence") or 0.0)
        clusters = int(independence.get("independent_cluster_count") or 0)
        # 单源也走同一条判据：一个出处的独立性总和 1.0 < 2，本就不构成交叉印证。
        if sources and (score < 2.0 or clusters < 2):
            warnings.append({
                "id": "syndication_inflated_consensus",
                "detail": (
                    f"{len(sources)} ledger sources collapse to {clusters} independent "
                    f"cluster(s) with total independence {score:.2f}; treat consensus as "
                    "single-source and find an independent primary"
                ),
            })

    if extra_warnings:
        warnings.extend(extra_warnings)

    cap = (engine_states.CONCLUSION_CAP_LOW if failures
           else (engine_states.CONCLUSION_CAP_MEDIUM if warnings
                 else engine_states.CONCLUSION_CAP_HIGH))
    return {"passed": not failures, "conclusion_cap": cap, "failures": failures, "warnings": warnings}


def annotate_source_independence(
    ledger: list[dict[str, Any]], independence: dict[str, Any]
) -> list[dict[str, Any]]:
    """把来源独立性审计结果摊回账本：每个 source_keys 条目带分数与同源自标注。"""
    assignments = independence.get("assignments") or {}
    for row in ledger:
        annotated: list[dict[str, Any]] = []
        for key in row.get("source_keys") or []:
            record = assignments.get(key) or {}
            root = str(record.get("root") or "")
            item: dict[str, Any] = {
                "key": key,
                "independence": float(record.get("independence") or 1.0),
            }
            if root and root != key:
                item["same_source_as"] = root
            annotated.append(item)
        row["source_independence"] = annotated
    return ledger


def render_report(
    question: str,
    summary: str,
    answer: str,
    sources: list[dict[str, Any]],
    warnings: list[str],
    *,
    conclusion_cap: str = "",
    caveats: list[str] | None = None,
    unanswered: list[str] | None = None,
    independence: dict[str, Any] | None = None,
) -> str:
    """对齐插件 renderReport 的报告骨架（含顶层结论封顶与显式 Unresolved 区）。"""
    assignments = (independence or {}).get("assignments") or {}
    bibliography_lines: list[str] = []
    for s in sources:
        record = assignments.get(s["key"]) or {}
        root = str(record.get("root") or "")
        suffix = f"（同源自 [{root}]，独立性 {float(record.get('independence') or 1.0):.2f}）" \
            if root and root != s["key"] else ""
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
    ts = time.strftime("%Y%m%d-%H%M%S")
    path = run_dir / f"{ts}-{slug}.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


def cmd_stage(args: argparse.Namespace) -> int:
    preset = (getattr(args, "preset", "") or "").strip().lower()
    if preset == "industry":
        question = (getattr(args, "question", "") or "").strip()
        if not question:
            print("wide_research: --preset industry 需要提供 --question <目标行业>", file=sys.stderr)
            return 2
        tracks = build_industry_tracks(question, args.max_tracks)
    else:
        if not getattr(args, "tracks", ""):
            print("wide_research: 需要提供 --tracks 或 --preset industry --question <目标行业>", file=sys.stderr)
            return 2
        tracks = normalize_tracks(args.tracks, args.max_tracks)
    if len(tracks) < 2:
        print("wide_research: 至少需要两条有效轨道（id/title/question）", file=sys.stderr)
        return 2
    stages, warnings = stage_tracks(tracks)
    payload: dict[str, Any] = {
        "stages": [[t["id"] for t in stage] for stage in stages],
        "tracks": tracks,
        "warnings": warnings,
        "hint": "每个阶段内的轨道并行取证；下一阶段等上一阶段完成。worker 产出写 <run-dir>/tracks/<track-id>.json。",
    }
    if preset:
        payload["preset"] = preset
        payload["protocol_ref"] = "references/domain-industry.md"
    print(dumps(payload))
    return 0


def _parse_lines(raw: str) -> list[str]:
    """接受 JSON 数组或每行一条；给 agent 留最低门槛的输入方式。"""
    raw = (raw or "").strip()
    if not raw:
        return []
    if raw[0] == "[":
        try:
            return [str(c) for c in json.loads(raw)][:12]
        except json.JSONDecodeError:
            pass
    return [line.strip() for line in raw.splitlines() if line.strip()][:12]


def _write_json_atomic(path: Path, payload: Any, *, indent: int | None = 2) -> None:
    """原子写 JSON 文件（写临时文件后 rename 覆盖，避免半写盘）。"""
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=indent), encoding="utf-8")
    tmp.replace(path)


def _load_synthesis_inputs(
    args: argparse.Namespace,
) -> tuple[str, str, list[str], list[str]] | None:
    """加载综合正文、摘要、caveats 与 unanswered；文件不可读或非法 JSON 返回 None。"""
    summary = args.summary or ""
    answer = args.answer or ""
    if not args.synthesis:
        return summary, answer, _parse_lines(args.caveats), _parse_lines(args.unanswered)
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
    summary = _clip(synth.get("executive_summary") or synth.get("executiveSummary"), CLIP["summary"]) or summary
    answer = str(synth.get("answer") or answer)
    caveats = [str(c)[:CLIP["disagreement"]] for c in (synth.get("caveats") or [])[:12]]
    unanswered = [
        str(c)[:CLIP["gap"]]
        for c in (synth.get("unanswered_questions") or synth.get("unansweredQuestions") or [])[:12]
    ]
    return summary, answer, caveats, unanswered


def _update_coverage_stall(
    run_dir: Path,
    sources: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    gates: dict[str, Any],
) -> dict[str, Any]:
    """跨轮续算覆盖停滞传感器；重渲染（无新轨且无新证据）不计停滞。"""
    stall_path = run_dir / "stall_state.json"
    tracker = CoverageStallTracker(max_stalled_rounds=1)
    saved_state: dict[str, Any] | None = None
    if stall_path.exists():
        try:
            saved_state = json.loads(stall_path.read_text(encoding="utf-8"))
            tracker.restore_state(saved_state)
        except (json.JSONDecodeError, OSError) as exc:
            print(f"wide_research: 停滞状态文件不可读，按新传感器续算: {exc}", file=sys.stderr)
            saved_state = None

    track_ids = {row["track_id"] for row in ledger}
    urls = {s.get("url") for s in sources if s.get("url")}
    facts = {f for row in ledger for f in row["findings"]}
    is_rerender = (
        saved_state is not None
        and track_ids <= set(saved_state.get("seen_tracks") or [])
        and urls <= set(saved_state.get("seen_opened") or [])
        and facts <= set(saved_state.get("seen_facts") or [])
    )

    if is_rerender:
        snap = tracker.export_state()
        stall_state = {
            "progressed": False,
            "stalled_rounds": snap["stalled_rounds"],
            "stop_recommended": snap["stopped"],
            "delta_opened": 0,
            "delta_slots": 0,
            "delta_facts": 0,
            "total_opened": len(snap["seen_opened"]),
            "total_slots": len(snap["seen_slots"]),
            "total_facts": len(snap["seen_facts"]),
            "finalized_readonly": True,
        }
    else:
        stall_state = tracker.observe_round(
            opened_urls=[s.get("url") for s in sources if s.get("url")],
            grounded_facts=[f for row in ledger for f in row["findings"]],
        )
        try:
            blob = tracker.export_state()
            blob["seen_tracks"] = sorted(track_ids)
            _write_json_atomic(stall_path, blob, indent=None)
        except OSError as exc:
            print(f"wide_research: 停滞状态写盘失败（本轮不跨轮续算）: {exc}", file=sys.stderr)

    if stall_state.get("stop_recommended") and any(not row["error"] for row in ledger):
        gates["warnings"].append({
            "id": "coverage_stalled",
            "detail": (
                "研究覆盖连续停滞（本轮零新增来源/findings），"
                "建议停止扩展检索并基于现有已验证证据收尾汇总"
            ),
        })
        if not gates["failures"]:
            gates["conclusion_cap"] = engine_states.CONCLUSION_CAP_MEDIUM
    return stall_state


def cmd_merge(args: argparse.Namespace) -> int:
    tracks = normalize_tracks(args.tracks, 9) if args.tracks else []
    run_dir = Path(args.run_dir).expanduser()
    results = load_track_results(run_dir, tracks or None)
    sources, ledger = build_ledger(results)
    # 来源独立性审计默认开启：只下调虚假共识，真正独立来源行为不变。
    independence = cluster_sources(sources)
    annotate_source_independence(ledger, independence)

    loaded = _load_synthesis_inputs(args)
    if loaded is None:
        return 2
    summary, answer, caveats, unanswered = loaded

    # 门禁必须核即将落盘的正文；未给 answer 时回退轨道摘要，再跑引用核验。
    pointer_only = bool(getattr(args, "pointer_only", False))
    write_report = bool(args.write_report or pointer_only)
    if write_report and not answer:
        answer = "\n\n".join(
            f"### {row['track_id']}\n{row['summary']}"
            + ("".join(f"\n- {f}" for f in row["findings"]))
            for row in ledger if not row["error"]
        )

    cite_bind: dict[str, Any] | None = None
    cite_bind_path: str | None = None
    if getattr(args, "cite_bind", False):
        primary = check_report("\n".join(p for p in (summary, answer) if p), sources)
        appendix = "\n".join([*caveats, *unanswered])
        cite_bind = combine_reports(
            primary,
            check_report(appendix, sources, review_narrative=False) if appendix.strip() else None,
        )
        bind_file = run_dir / "cite-bind.json"
        try:
            _write_json_atomic(bind_file, cite_bind)
            cite_bind_path = str(bind_file)
        except OSError as exc:
            print(f"wide_research: 引用绑定结果写盘失败: {exc}", file=sys.stderr)
            return 2

    independence_path: str | None = None
    ind_file = run_dir / "source-independence.json"
    try:
        _write_json_atomic(ind_file, independence)
        independence_path = str(ind_file)
    except OSError as exc:
        print(f"wide_research: 来源独立性审计结果写盘失败: {exc}", file=sys.stderr)
        return 2

    preset = (getattr(args, "preset", "") or "").strip().lower()
    extra_warnings = audit_industry_report(answer, caveats, unanswered) if preset == "industry" else None
    gates = evaluate_gates(sources, ledger, caveats, unanswered, cite_bind, independence, extra_warnings=extra_warnings)
    stall_state = _update_coverage_stall(run_dir, sources, ledger, gates)

    warnings = [w["detail"] for w in gates["warnings"]]
    write_html = bool(getattr(args, "write_html", False))
    if write_html:
        write_report = True
    report = ""
    report_path = None
    html_report_path = None
    if write_report:
        report = render_report(
            args.question or "Wide Research",
            summary,
            answer,
            sources,
            warnings,
            conclusion_cap=gates["conclusion_cap"],
            caveats=caveats,
            unanswered=unanswered,
            independence=independence,
        )
        report_path = persist_report(run_dir, args.question or "wide-research", report)
        if write_html and report_path:
            html_report_path = persist_html_report(report_path, args.question or "Wide Research", report)

    stats = {
        "plannedTracks": len(ledger),
        "completedTracks": sum(1 for r in ledger if not r["error"]),
        "failedTracks": sum(1 for r in ledger if r["error"]),
        "sourceCount": len(sources),
        "independentSourceScore": independence["total_independence"],
        "independentClusters": independence["independent_cluster_count"],
    }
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
            "citations_for_review": (cite_bind["verdicts"]["needs_review"] if cite_bind else 0),
        }))
        return 1 if cite_bind and cite_bind["hard_failure"] else 0

    print(dumps({
        "question": args.question or "",
        "delivery_mode": "inline",
        "stats": stats,
        "sources": sources,
        "ledger": ledger,
        "caveats": caveats,
        "unanswered_questions": unanswered,
        "warnings": warnings,
        "quality_gate_results": gates,
        "stall_state": stall_state,
        "report": report,
        "report_path": report_path,
        "html_report_path": html_report_path,
        "cite_bind": cite_bind,
        "cite_bind_path": cite_bind_path,
        "source_independence": independence,
        "source_independence_path": independence_path,
    }))
    return 1 if cite_bind and cite_bind["hard_failure"] else 0


def cmd_followup(args: argparse.Namespace) -> int:
    tracks = normalize_tracks(args.tracks, 9) if args.tracks else []
    run_dir = Path(args.run_dir).expanduser()
    results = load_track_results(run_dir, tracks or None)
    sources, ledger = build_ledger(results)
    gates = evaluate_gates(sources, ledger, [], [])
    follow_ups = plan_followup(ledger, tracks, args.max_tracks)
    print(dumps({
        "follow_up_tracks": follow_ups,
        "triggered": bool(follow_ups),
        "conclusion_cap": gates["conclusion_cap"],
        "warnings": [w["id"] for w in gates["warnings"]],
    }))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wide_research", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_stage = sub.add_parser("stage", help="轨道按 depends_on 分阶段")
    p_stage.add_argument("--tracks", default="", help="轨道 JSON 数组（内联或文件路径）；使用 --preset 时可省略")
    p_stage.add_argument("--preset", choices=("industry",), default="", help="内置领域 MECE 拆轨预设（industry）")
    p_stage.add_argument("--question", default="", help="配合 --preset 使用的目标研究主题")
    p_stage.add_argument("--max-tracks", type=int, default=9)
    p_stage.add_argument("--json", action="store_true", help="兼容仓库 CLI 惯例；输出本就是 JSON")
    p_stage.set_defaults(func=cmd_stage)

    p_merge = sub.add_parser("merge", help="轨道产出 → 账本 + 门禁 + 报告")
    p_merge.add_argument("--run-dir", required=True, help="本次研究运行目录（含 tracks/*.json）")
    p_merge.add_argument("--tracks", default="", help="轨道 JSON（与 stage 同输入），用于交叉校验缺失产出")
    p_merge.add_argument("--question", default="")
    p_merge.add_argument("--preset", choices=("industry",), default="", help="启用对应领域门禁（industry：证伪条件与量化口径检查）")
    p_merge.add_argument("--summary", default="", help="执行摘要（模型写）")
    p_merge.add_argument("--answer", default="", help="综合正文 Markdown（模型写）")
    p_merge.add_argument("--synthesis", default="", help="综合 JSON 文件（answer/executive_summary/caveats/unanswered_questions）")
    p_merge.add_argument("--cite-bind", action="store_true", help="启用引用句绑定门禁（标记解析、数字完整匹配、引号逐字匹配）；硬失败非零退出并降 cap 到 low")
    p_merge.add_argument("--caveats", default="", help="JSON 数组或每行一条（无 --synthesis 时生效）")
    p_merge.add_argument("--unanswered", default="", help="JSON 数组或每行一条（无 --synthesis 时生效）")
    p_merge.add_argument("--write-report", action="store_true", help="报告落盘 <run-dir>/<ts>-<slug>.md")
    p_merge.add_argument("--write-html", action="store_true", help="同时生成离线单文件 HTML 研报（自动开启 --write-report）")
    p_merge.add_argument("--pointer-only", action="store_true", help="落盘报告并仅向 stdout 返回极简指针（省主会话上下文）")
    p_merge.add_argument("--json", action="store_true", help="兼容仓库 CLI 惯例；输出本就是 JSON")
    p_merge.set_defaults(func=cmd_merge)

    p_fu = sub.add_parser("followup", help="基于已落盘轨道产出与门禁，生成最多 1 轮靶向补漏轨道")
    p_fu.add_argument("--run-dir", required=True, help="本次研究运行目录（含 tracks/*.json）")
    p_fu.add_argument("--tracks", default="", help="原轨道 JSON，用于恢复标题与问题")
    p_fu.add_argument("--max-tracks", type=int, default=2, help="最多补漏轨道数（默认 2）")
    p_fu.add_argument("--json", action="store_true", help="兼容仓库 CLI 惯例；输出本就是 JSON")
    p_fu.set_defaults(func=cmd_followup)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
