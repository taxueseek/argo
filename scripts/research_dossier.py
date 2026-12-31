#!/usr/bin/env python3
"""research_dossier.py — 取证包合成。"""
from __future__ import annotations
import os, re
from typing import Any
from urllib.parse import urlparse, parse_qsl, urlunparse
import engine_states
try:
    from evidence import compute_credibility
except ImportError:  # pragma: no cover
    compute_credibility = None  # type: ignore
try:
    from evidence import score_authority
except ImportError:  # pragma: no cover
    score_authority = None  # type: ignore
try:
    from fact_align import align_facts
except ImportError:  # pragma: no cover
    align_facts = None  # type: ignore
_COVERAGE_OK_MIN = 2
_COVERAGE_PARTIAL_MIN = 1
def detect_cross_references(results: list[dict[str, Any]], min_sources: int = 2, min_ngram_len: int = 3) -> list[dict[str, Any]]:
    """检测多个来源的交叉引用（n-gram 重叠）。"""
    ngram_sources: dict[str, set[str]] = {}
    for r in results:
        url = r.get("url", ""); domain = urlparse(url).netloc.lower() if url else "unknown"
        if domain.startswith("www."): domain = domain[4:]
        text = f"{r.get('title', '')} {r.get('snippet', '')}"; en_tokens = re.findall(r"[a-zA-Z]+", text.lower()); cn_chars = re.findall(r"[\u4e00-\u9fff]+", text); cn_tokens = []
        for seg in cn_chars:
            for i in range(len(seg) - min_ngram_len + 1): cn_tokens.append(seg[i:i + min_ngram_len])
        all_tokens = en_tokens + cn_tokens
        for n in range(min_ngram_len, min(min_ngram_len + 1, len(all_tokens) + 1)):
            for i in range(len(all_tokens) - n + 1):
                ngram = " ".join(all_tokens[i:i + n])
                if len(ngram) >= 4: ngram_sources.setdefault(ngram, set()).add(domain)
    cross_refs = []
    for ngram, domains in ngram_sources.items():
        if len(domains) >= min_sources: cross_refs.append({"ngram": ngram, "source_count": len(domains), "domains": sorted(domains)})
    cross_refs.sort(key=lambda x: x["source_count"], reverse=True)
    return cross_refs[:10]
def _primary_cluster_count(results: list[dict[str, Any]], source_grades: dict[str, Any] | None = None) -> int:
    """独立一手簇数：先按一手判据（与 research_control.is_primary_result 同口径）
    取一手集，再按正文独立性聚类数簇。同源转载到不同站只算一簇。

    聚类器 cluster_sources 要求每行带 key 与 url 且文本 ≥40 字才走正文相似度；
    本地取证摘要常短于此，故短文本退回 canonical URL 判同源（不同 URL 即不同簇，
    宁可多算簇也不把独立短摘要误并）。空结果为 0。"""
    if not results:
        return 0
    try:
        from research_control import is_primary_result
    except ImportError:
        return len({r.get("url") for r in results if isinstance(r, dict) and r.get("url")})
    primaries = [r for r in results if isinstance(r, dict) and is_primary_result(r, source_grades)]
    usable = [r for r in primaries if r.get("url")]
    if not usable:
        return 0
    rows = [{"key": f"P{i + 1}", "url": str(r.get("url")), "claim": str(r.get("snippet") or r.get("title") or ""), "excerpt": ""} for i, r in enumerate(usable)]
    try:
        from source_independence import cluster_sources
        clustered = cluster_sources(rows)
        # 聚类器对 <40 字文本的簇粒度仍可能把不同 URL 的短摘要误并（exact_text）；
        # 用 canonical URL 数兜下界：簇数不低于 URL 去重数与 1 的较大者中的较小者——
        # 若簇数 < URL 数且存在短文本，取 URL 数，避免短摘要素并伤覆盖。
        url_count = len({canonical_url(str(r.get("url"))) for r in usable})
        cluster_count = int(clustered.get("independent_cluster_count") or 0)
        short = any(len(str(r.get("snippet") or r.get("title") or "")) < 40 for r in usable)
        if short and cluster_count < url_count:
            return url_count
        return max(cluster_count, 1)
    except Exception:
        return len({canonical_url(str(r.get("url"))) for r in usable})


# 每个原因码一句「为什么」+ 一条可执行动作。词表收口在这里，blind_spots 与
# quality_gate_results 的失败项共用同一份，避免两处各写一句、各自漂移。
COVERAGE_REASON_DETAIL: dict[str, tuple[str, str]] = {
    engine_states.COVERAGE_REASON_NO_RESULTS: (
        "该维度一条结果都没有",
        "换源或扩写查询词后重跑该维度",
    ),
    engine_states.COVERAGE_REASON_NO_PRIMARY: (
        "有结果但全部是转述或聚合页，无一手来源",
        "对候选 URL 执行 argo fetch / --verify 抓取原文，或改用一手源（论文/监管/标准）",
    ),
    engine_states.COVERAGE_REASON_SINGLE_PRIMARY: (
        "仅一簇一手来源，尚无第二个独立出处交叉印证",
        "再找一家不同主机的一手来源，或 argo fetch 核验现有这一簇",
    ),
    engine_states.COVERAGE_REASON_TWO_PLUS_PRIMARY: (
        "两个及以上独立一手来源",
        "",
    ),
}


def coverage_reason_detail(reason_code: str) -> tuple[str, str]:
    """原因码 → (一句为什么, 下一步动作)。未知码 fail-closed 返回空动作。"""
    return COVERAGE_REASON_DETAIL.get(reason_code, ("", ""))


def blind_spot_of(cm: dict[str, Any]) -> dict[str, Any]:
    """把一条 coverage_map 条目转成 blind_spot，reason 必须与成因一致。

    2026-12-22 实测缺陷：有 4 条转述结果、零一手的维度被写成「无结果」，
    读者会误判为检索失败。现在按 reason_code 分档表述，并保留 error 维度
    的「失败（…）」前缀（PR #59 的契约，test_research_smoke 有锁）。
    """
    code = str(cm.get("reason_code") or "")
    why, _action = coverage_reason_detail(code)
    if cm.get("error"):
        return {"dimension": cm.get("dimension", ""), "code": code,
                "status": cm.get("status", ""), "reason": f"失败（{cm['error']}）"}
    if cm.get("status") == engine_states.COVERAGE_PARTIAL and int(cm.get("engine_count") or 0) <= 1:
        engines = "、".join(str(e) for e in (cm.get("engines") or [])) or "单引擎"
        return {"dimension": cm.get("dimension", ""), "code": code,
                "status": cm.get("status", ""),
                "reason": f"{why}（结果全部来自 {engines}）"}
    return {"dimension": cm.get("dimension", ""), "code": code,
            "status": cm.get("status", ""), "reason": why or "未覆盖"}


def coverage_reason(
    sr: dict[str, Any], source_grades: dict[str, Any] | None = None
) -> str:
    """覆盖原因码（2026-12-22）：说清「为什么是这个 status」。

    三态 status 只说结论，不说成因，而两种 NOT_COVERED 的下一步动作相反：

        no_results   一条结果都没有 → 换源/扩查询
        no_primary   有结果但全是转述或聚合页 → `--verify` 抓原文

    MECE 判据（与 coverage_status 逐值对拍，由 tests/test_coverage_reason_gate.py
    与 test_state_registry.py 双向锁）：

        COVERED      ← two_plus_primary
        PARTIAL      ← single_primary
        NOT_COVERED  ← no_results | no_primary（按「有无结果行」二分）
    """
    results = sr.get("results") or []
    clusters = _primary_cluster_count(results, source_grades)
    if clusters >= _COVERAGE_OK_MIN:
        return engine_states.COVERAGE_REASON_TWO_PLUS_PRIMARY
    if clusters >= _COVERAGE_PARTIAL_MIN:
        return engine_states.COVERAGE_REASON_SINGLE_PRIMARY
    if not results:
        return engine_states.COVERAGE_REASON_NO_RESULTS
    return engine_states.COVERAGE_REASON_NO_PRIMARY


def coverage_status(sr: dict[str, Any], source_grades: dict[str, Any] | None = None) -> str:
    """覆盖三档：独立一手簇数 ≥2 → COVERED，=1 → PARTIAL，0 → NOT_COVERED。

    与停止口径同源（两个不同一手即停），条数不再是判据；协议明文「链接条数
    不是停止条件」就此与实现对齐。此前以结果条数 ≥3 判 COVERED。

    本函数只判 status；成因见 `coverage_reason`（两者必须对拍，改一处要改两处）。"""
    results = sr.get("results") or []
    clusters = _primary_cluster_count(results, source_grades)
    if clusters >= _COVERAGE_OK_MIN: return engine_states.COVERAGE_COVERED
    if clusters >= _COVERAGE_PARTIAL_MIN: return engine_states.COVERAGE_PARTIAL
    return engine_states.COVERAGE_NOT_COVERED
def evidence_tier(source: str, source_grades: dict[str, Any] | None) -> str:
    if not source: return "unknown"
    grades = source_grades or {}
    for tier, items in (("primary", grades.get("primary") or grades.get("一手") or []), ("secondary", grades.get("secondary") or grades.get("权威") or []), ("tertiary", grades.get("tertiary") or grades.get("参考") or [])):
        if not isinstance(items, list): continue
        for it in items:
            if not isinstance(it, str): continue
            if source == it or source.startswith(it) or it in source: return tier
    s = source.lower()
    if any(k in s for k in ("arxiv", "openalex", "crossref", "semantic_scholar", "pubmed", "europepmc", "github", "cninfo", "fred", "worldbank", "nbs_stats", "sina_quote", "tencent_quote", "corpus")): return "primary"
    if any(k in s for k in ("zhihu", "eastmoney", "byted", "bocha", "octen", "cls_telegraph", "em_global_news", "jin10")): return "secondary"
    if any(k in s for k in ("twitter", "reddit", "weibo", "bilibili", "xiaohongshu", "douban", "v2ex", "hackernews", "local_sogou", "local_baidu")): return "tertiary"
    return "unknown"
def canonical_url(url: str) -> str:
    """URL 归一化（薄转发到 url_canon 唯一来源），供同源去重。"""
    from url_canon import canonical_url as _impl
    return _impl(url)
def build_local_sources(file_inputs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """本地一手数据文件入账（来源记录登记，内容不入账）。"""
    if not file_inputs: return []
    out: list[dict[str, Any]] = []
    for i, fi in enumerate(file_inputs, 1):
        path = str(fi.get("path") or "")
        try:
            digest = _sha256_file(path); mtime = int(os.path.getmtime(path))
        except OSError:
            continue
        out.append({"ref": f"[L{i}]", "type": "file", "path": path, "sha256": digest, "size": int(fi.get("size") or os.path.getsize(path)), "mtime": mtime, "kind": fi.get("kind") or "", "role": fi.get("role") or "data", "note": "本地一手文件：已登记哈希与血缘，内容未入库；" "引用时标注文件路径与行号"})
    return out
def _sha256_file(path: str, chunk: int = 256 * 1024) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block: break
            h.update(block)
    return h.hexdigest()
def build_recomputed_values(recompute_results: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """recompute 产物入账：运行记录（含脚本摘要、输出尾部、提取值）。"""
    if not recompute_results: return []
    out = []
    for i, r in enumerate(recompute_results, 1):
        try:
            from recompute import extract_values
            values = extract_values(str(r.get("stdout") or ""))
        except Exception:
            values = []
        out.append({"ref": f"[R{i}]", "package_id": r.get("package_id") or "", "ok": bool(r.get("ok")), "skipped_reason": r.get("skipped_reason"), "timed_out": bool(r.get("timed_out")), "values": values, "stdout_tail": str(r.get("stdout") or "")[-300:], "stderr_tail": str(r.get("stderr") or "")[-200:], "elapsed_ms": r.get("elapsed_ms"), "note": "数值由本地数据重算得出；与检索数字冲突时以重算为准并标注"})
    return out
def _build_source_leads(sub_results: list[dict[str, Any]], source_grades: dict[str, Any] | None) -> list[dict[str, Any]]:
    records = []
    for sr in sub_results:
        results = sr.get("results") or []
        if not results:
            records.append({"claim": sr.get("intent", ""), "evidence_tier": "unknown", "verification_method": engine_states.COVERAGE_REASON_NO_RESULTS, "result": "unverifiable", "reason": engine_states.COVERAGE_REASON_NO_RESULTS})
            continue
        for best in results[:3]:
            url = best.get("url") or ""; source = best.get("source") or ""
            snippet = (best.get("snippet") or best.get("title") or "")[:120]
            try:
                from research_control import is_primary_result
                host_primary = bool(url) and is_primary_result({"url": url, "source": source}, source_grades)
            except Exception:
                host_primary = False
            base_tier = evidence_tier(source, source_grades)
            tier = "primary" if host_primary else base_tier
            method_parts = [f"evidence_tier={tier}"] + (["host_primary"] if host_primary and base_tier != "primary" else [])
            if len(results) >= 2: method_parts.append("multi_source")
            if any(c.isdigit() for c in (snippet or "")): method_parts.append("has_numbers")
            records.append({"claim": snippet or best.get("title") or sr.get("intent", ""), "source": source, "url": url, "evidence_tier": tier, "verification_method": "+".join(method_parts), "result": "unverified_snippet", "reason": "serp_snippet_is_not_a_claim"})
    return records
def _build_cross_verification(merged: list[dict[str, Any]], query: str, sub_results: list[dict[str, Any]]) -> dict[str, Any]:
    base = {"credibility_available": False, "corroboration_level": "unknown", "cross_score": 0.0, "conflicts": [], "unverified_count": 0}
    try:
        if compute_credibility is None: return base
        scored = compute_credibility(merged, query); cross = scored.get("cross_validation") or {}; scored_results = scored.get("results") or []
        if not scored_results: return base
        conflicts: list[dict[str, Any]] = []
        unverified = 0
        for sr in sub_results:
            results = sr.get("results") or []; tiers = []
            for r in results[:5]:
                if not isinstance(r, dict): continue
                t = (r.get("credibility") or {}).get("authority", {}).get("tier")
                if not t and score_authority is not None:
                    try:
                        t = score_authority(r.get("url") or "").get("tier")
                    except Exception:
                        t = None
                if t: tiers.append(t)
            if len(tiers) >= 2 and any(t in ("low", "very_low") for t in tiers): conflicts.append({"dimension": sr.get("intent", ""), "sub_query": sr.get("sub_query", ""), "detail": "同一维度内混入低证据层级来源，需人工复核"})
            if not results: unverified += 1
        return {
            "credibility_available": True,
            "corroboration_level": cross.get("corroboration_level", "unknown"),
            "cross_score": float(cross.get("score", 0.0)),
            "agreement_count": cross.get("agreement_count", 0),
            "unique_domains": cross.get("unique_domains", 0),
            "content_domains": cross.get("content_domains", 0),
            "detail": cross.get("detail", ""),
            "top_sources": [{"url": r.get("url", ""), "source": r.get("source", ""), "final": r.get("credibility", {}).get("final", 0.0)} for r in scored_results[:5] if r.get("url")],
            "conflicts": conflicts,
            "unverified_count": unverified,
        }
    except Exception:
        return base
def build_dossier(query: str, collection: dict[str, Any], gaps: list[str], source_grades: dict[str, Any] | None = None, mode: str = "auto", depth: str = "balanced", file_inputs: list[dict[str, Any]] | None = None, recompute_results: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """合成取证包。兼容旧名 synthesize_report。"""
    from serp_guard import drop_shell_urls
    raw_merged = collection["merged_results"]
    merged = drop_shell_urls(raw_merged)
    filtered_shell_count = max(0, len(raw_merged) - len(merged))
    sub_results = [{**sr, "results": drop_shell_urls(sr.get("results") or [])} for sr in collection["sub_results"]]
    key_findings = []
    for sr in sub_results:
        if sr["results"]:
            best = sr["results"][0]
            key_findings.append({"aspect": sr["intent"], "strategy": sr["strategy"], "top_result": {"title": best.get("title", ""), "url": best.get("url", ""), "snippet": (best.get("snippet", "") or "")[:200], "score": best.get("score", 0), "source": best.get("source", "")}, "result_count": len(sr["results"])})
    source_counts: dict[str, int] = {}
    for r in merged: src = r.get("source", "unknown"); source_counts[src] = source_counts.get(src, 0) + 1
    url_sub_query_count: dict[str, int] = {}
    for sr in sub_results:
        for r in sr.get("results", []):
            cu = canonical_url(r.get("url") or "") or (r.get("url") or "")
            if cu: url_sub_query_count[cu] = url_sub_query_count.get(cu, 0) + 1
    citations = []; sources = []
    seen_canon: set[str] = set()
    ref = 0
    for r in merged:
        url = r.get("url") or ""
        if not url: continue
        canon = canonical_url(url) or url
        if canon in seen_canon: continue
        seen_canon.add(canon); ref += 1; title = r.get("title") or ""; eng = r.get("source") or ""; sq_count = url_sub_query_count.get(canon, 1)
        citations.append({"id": f"[{ref}]", "ref": ref, "title": title, "url": url, "canonical_url": canon, "source": eng, "score": r.get("score", 0), "snippet": (r.get("snippet") or "")[:160] or None, "corroboration": {"sub_query_count": sq_count, "single_source": sq_count <= 1}})
        sources.append({"ref": ref, "title": title[:160], "url": url, "engine": eng, "score": r.get("score"), "snippet": (r.get("snippet") or "")[:160] or None, "corroboration": {"sub_query_count": sq_count, "single_source": sq_count <= 1}})
        if ref >= 15: break
    url_to_ref = {c["url"]: c["ref"] for c in citations if c.get("url")}
    for kf in key_findings:
        top = kf.get("top_result") or {}; u = top.get("url") or ""
        if u and u in url_to_ref: top["ref"] = url_to_ref[u]; kf["citation_refs"] = [url_to_ref[u]]
        else:
            kf["citation_refs"] = []
    all_results = []
    for sr in sub_results: all_results.extend(sr["results"])
    cross_refs = detect_cross_references(all_results); coverage_map = []
    for sr in sub_results:
        results = sr.get("results") or []
        if not isinstance(results, list): results = []
        engines = {r.get("source") for r in results if isinstance(r, dict) and r.get("source")}
        clusters = _primary_cluster_count(results, source_grades)
        if clusters >= _COVERAGE_OK_MIN:
            cm_status, cm_reason = engine_states.COVERAGE_COVERED, engine_states.COVERAGE_REASON_TWO_PLUS_PRIMARY
        elif clusters >= _COVERAGE_PARTIAL_MIN:
            cm_status, cm_reason = engine_states.COVERAGE_PARTIAL, engine_states.COVERAGE_REASON_SINGLE_PRIMARY
        else:
            cm_status = engine_states.COVERAGE_NOT_COVERED
            cm_reason = engine_states.COVERAGE_REASON_NO_RESULTS if not results else engine_states.COVERAGE_REASON_NO_PRIMARY
        cm_item: dict[str, Any] = {"dimension": sr.get("intent", ""), "sub_query": sr.get("sub_query") or sr.get("query") or "", "status": cm_status, "reason_code": cm_reason, "result_count": len(results), "primary_clusters": clusters, "engine_count": len(engines), "engines": sorted(str(e) for e in engines), "package_id": sr.get("package_id")}
        raw_err = sr.get("error")
        if raw_err:
            err_txt = " ".join(str(raw_err).split())
            try:
                from secret_guard import redact_text
                err_txt = redact_text(err_txt)
            except ImportError:
                pass
            cm_item["error"] = err_txt[:80]
        coverage_map.append(cm_item)
    blind_spots = [blind_spot_of(cm) for cm in coverage_map if cm["status"] != engine_states.COVERAGE_COVERED]
    if not blind_spots and coverage_map: blind_spots.append({"dimension": "全局", "reason": "无显式未覆盖维度"})
    source_leads = _build_source_leads(sub_results, source_grades); cross_verification = _build_cross_verification(merged, query, sub_results); fact_alignment = None
    if align_facts is not None:
        try:
            # 2 是冲突的最小来源数：同稿折叠后常只剩 2 条（wire copy + 独立分析），
            # 阈值 3 会让这类取证包直接跳过事实交叉标记（2026-12-28 实测 t03）。
            fact_alignment = align_facts(merged, min_results=2, mode=mode, depth=depth)
        except Exception:
            fact_alignment = None
    # 学术画像层（方案 B）：专题分层 + 三层缺口，只吃 publication 行；<2 篇论文则诚实空
    topic_pack = None; research_gaps = []
    if os.environ.get("ARGO_ACADEMIC_PROFILE", "1") not in ("0", "false", "off"):
        try:
            from academic_profile import annotate_profile_rows, build_topic_pack, extract_gaps
            _pubs = [r for r in merged if isinstance(r, dict) and r.get("entity_type") != "trial"]
            annotate_profile_rows(_pubs)
            topic_pack = build_topic_pack(_pubs)
            research_gaps = extract_gaps(_pubs)
            # 保留口径：有 ≥1 篇论文即保留分层（1 篇的包是线索），缺口独立保留；
            # 0 篇论文时整包诚实空（不把噪声网页包装成学术画像）
            if not topic_pack or not topic_pack.get("counts") or topic_pack["counts"].get("total_publications", 0) < 1:
                topic_pack = None  # 0 篇论文时整包诚实空；research_gaps 独立保留
        except (ImportError, TypeError, ValueError, AttributeError) as _pe:
            import logging as _plg
            _plg.getLogger("unified_search.research").debug(f"dossier 画像层跳过: {type(_pe).__name__}")
            topic_pack = None; research_gaps = []
    out_dossier = {
        "kind": "dossier",
        "query": query,
        "key_findings": key_findings,
        "total_sources": collection["total_results"],
        "engines_used": collection["engines_used"],
        "source_distribution": source_counts,
        "citations": citations,
        "sources": sources,
        "local_sources": build_local_sources(file_inputs),
        "recomputed_values": build_recomputed_values(recompute_results),
        "cross_references": cross_refs,
        "coverage_map": coverage_map,
        "source_leads": source_leads,
        "verification_records": source_leads,
        "cross_verification": cross_verification,
        "fact_alignment": fact_alignment,
        "blind_spots": blind_spots,
        "gaps": gaps,
        "topic_pack": topic_pack,
        "research_gaps": research_gaps,
        "elapsed_ms": collection["elapsed_ms"],
        "sub_query_count": len(sub_results),
        "protocol": "references/research-protocol.md",
    }
    if filtered_shell_count:
        out_dossier["filtered_shell_count"] = filtered_shell_count
    return out_dossier
synthesize_report = build_dossier
