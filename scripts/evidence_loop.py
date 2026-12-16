#!/usr/bin/env python3
"""evidence_loop.py — 证据完整链路（P0）：fetch 后正文吸收分回写 + URL→证据分缓存 + 高后果门控"""
from __future__ import annotations
import os, time
from typing import Any, Callable, Optional
def _log(message: str) -> None:
    import logging
    logging.getLogger("unified_search.evidence_loop").debug(message)
def _verify_budget_s() -> float:
    try:
        raw = os.environ.get("ARGO_VERIFY_BUDGET_S", "5") or "5"; value = float(raw)
    except ValueError:
        return 5.0
    return value if value > 0 else 0.0
HIGH_CONSEQUENCE_DOMAINS: frozenset[str] = frozenset({"stock_query", "us_stock", "fund_query", "financial_news", "macro_data", "crypto_search", "jin10_flash", "cls_telegraph_search", "company_search", "medical", "chem_search", "legal", "us_legal", "wenshu_query", "fact_check", "aviation_weather"})
EVIDENCE_DEFAULT_TTL = 3600
EVIDENCE_DOC_TTL = 86400      # docs/reference 长 TTL（正文稳定）
EVIDENCE_NEWS_TTL = 600       # news/realtime 短 TTL（正文常更新）
def is_high_consequence_domain(domain: str | None) -> bool:
    """域是否高后果（finance/health/legal/事实安全）。"""
    return bool(domain and domain in HIGH_CONSEQUENCE_DOMAINS)
_SENT_END = ("。", "！", "？", "；", ".", "!", "?", ";", "\n")
def summarize_for_agent(content: str, max_chars: int = 800) -> str:
    """正文 → ≤max_chars 的 Agent 档摘要；空正文/过短原样返回。"""
    if not content or not content.strip(): return ""
    text = content.strip()
    if len(text) <= max_chars: return text
    window = text[:max_chars]
    best = -1
    for mark in _SENT_END:
        idx = window.rfind(mark)
        if idx > best: best = idx
    if best >= max_chars * 0.3: return window[: best + 1].strip()
    return window.strip()
def extract_fetch_evidence(fetch_result: dict[str, Any]) -> Optional[dict[str, Any]]:
    """从 fetch_v3 结果提取正文级证据分。"""
    if not fetch_result: return None
    if not fetch_result.get("success"): return None
    content = fetch_result.get("content") or ""
    if not content.strip(): return None
    if fetch_result.get("content_quarantined"): return None
    title = fetch_result.get("title") or ""; url = fetch_result.get("url") or ""
    if not url: return None
    evidence: dict[str, Any] = {}
    seo_signals: dict[str, Any] = {}
    try:
        from content_signals import (compute_content_quality, score_clickbait, score_grounding_delta, score_title_body_consistency, score_template_repetition)
        qual = compute_content_quality(content, title); evidence = dict(qual)
        seo_signals = {"clickbait": score_clickbait(title), "title_body": score_title_body_consistency(title, content), "template": score_template_repetition(content), "grounding": score_grounding_delta(content, title=title)}
    except Exception as e:  # pragma: no cover - 防御降级
        _log(f"compute_content_quality 失败: {type(e).__name__}")
    absorption = evidence.get("absorption_score")
    if absorption is not None and seo_signals:
        discount = 1.0; cb = seo_signals.get("clickbait") or {}; tb = seo_signals.get("title_body") or {}; gd = seo_signals.get("grounding") or {}
        if cb.get("score", 0) >= 0.5:
            discount *= 0.90                      # 标题党（弱信号）：-10%
        if tb.get("mismatch"): cov = float(tb.get("coverage") or 0.0); discount *= (0.70 + 0.30 * min(cov / 0.5, 1.0))
        if gd.get("is_ungrounded"):
            discount *= 0.85                      # 差集验货空洞/复读（AUC 0.882, 零误杀）：-15%
        absorption = round(max(0.0, float(absorption) * discount), 3)
    return {
        "url": url,
        "absorption": absorption,
        "summary": summarize_for_agent(content),
        "quality_score": evidence.get("quality_score", fetch_result.get("quality_score")),
        "content_ok": evidence.get("content_ok", fetch_result.get("content_ok")),
        "word_count": evidence.get("word_count", len(content)),
        "evidence_flags": {k: bool(evidence.get(k)) for k in ("has_numbers", "has_definition", "has_comparison", "has_howto", "has_disclose", "is_qa_format")},
        "seo_signals": seo_signals or None,
        "page_type": fetch_result.get("page_type"),
        "source_type": fetch_result.get("source_type"),
        "fetch_method": fetch_result.get("fetch_method"),
        "cached": bool(fetch_result.get("cached", False)),
    }
def ttl_for_fetch_result(fetch_result: dict[str, Any]) -> int:
    """按页面类型选证据缓存 TTL（与 fetch_v3 写正文缓存的策略保持一致）。"""
    st = fetch_result.get("source_type") or fetch_result.get("page_type") or ""
    if st in ("news", "realtime"): return EVIDENCE_NEWS_TTL
    if st in ("docs", "documentation", "reference"): return EVIDENCE_DOC_TTL
    return EVIDENCE_DEFAULT_TTL
def store_fetch_evidence(url: str, evidence: dict[str, Any], cache: Any | None = None, ttl: int | None = None) -> None:
    """写 URL → 正文级证据分缓存（独立 kind，与 fetch 正文缓存隔离）。"""
    if not evidence: return
    try:
        from cache import SearchCache
        c = cache if cache is not None else SearchCache(); c.set_evidence(url, evidence, ttl=ttl if ttl is not None else EVIDENCE_DEFAULT_TTL)
    except Exception as e:  # pragma: no cover
        _log(f"store_fetch_evidence 失败: {type(e).__name__}")
def lookup_fetch_evidence(url: str, cache: Any | None = None) -> Optional[dict[str, Any]]:
    """读 URL → 正文级证据分缓存。未命中返回 None。"""
    try:
        from cache import SearchCache
        c = cache if cache is not None else SearchCache(); hit = c.get_evidence(url)
        if hit:
            out = {k: v for k, v in hit.items() if not str(k).startswith("_")}
            return out
    except Exception as e:  # pragma: no cover
        _log(f"lookup_fetch_evidence 失败: {type(e).__name__}")
    return None
def backfill_results(results: list[dict[str, Any]], cache: Any | None = None) -> list[dict[str, Any]]:
    """对搜索结果回填已核验证据（若 URL 有证据缓存）。"""
    for r in results:
        if not isinstance(r, dict): continue
        url = r.get("url") or ""
        if not url: continue
        ev = lookup_fetch_evidence(url, cache)
        if ev and ev.get("absorption") is not None:
            r["has_fetched_evidence"] = True; r["post_fetch_absorption"] = ev.get("absorption")
            if ev.get("summary"): r["summary"] = ev["summary"]
            r["fetched_evidence"] = {k: ev.get(k) for k in ("quality_score", "word_count", "content_ok", "page_type", "fetch_method", "evidence_flags")}
    return results
def gate_results(results: list[dict[str, Any]], domain: str | None, cache: Any | None = None) -> dict[str, Any]:
    """证据门控：标记哪些结果建议核验 + 是否高后果域。"""
    backfill_results(results, cache); verified_count = 0
    suggested: list[str] = []
    for r in results:
        if not isinstance(r, dict): continue
        url = r.get("url") or ""; serp = bool(r.get("authority_tier") == "serp") or bool(r.get("evidence_flags", {}).get("is_serp"))
        if r.get("has_fetched_evidence"): verified_count += 1; r["fetch_suggested"] = False; continue
        is_serp_url = False
        if url:
            try:
                from serp_guard import is_serp_or_jump_url
                is_serp_url = is_serp_or_jump_url(url)
            except Exception:  # pragma: no cover
                is_serp_url = False
        if serp or is_serp_url or not url: r["fetch_suggested"] = False; continue
        r["fetch_suggested"] = True; suggested.append(str(r.get("full_text_url") or url))
    hc = is_high_consequence_domain(domain)
    return {"fetch_required": hc, "high_consequence_domain": domain if hc else None, "suggested": suggested, "verified_count": verified_count, "pending_count": len(suggested)}
def reorder_by_evidence(results: list[dict[str, Any]], pre_scores: dict[str, float] | None = None, weight: float = 0.35) -> dict[str, Any]:
    """把正文级证据分回写进排序（2026-09-27 新增，补上闭环缺口）。"""
    if not results: return {"reordered": False, "adjusted": [], "moved": 0}
    try:
        weight = float(weight)
    except (TypeError, ValueError):
        weight = 0.35
    weight = max(0.0, min(1.0, weight))
    adjusted: list[dict[str, Any]] = []
    old_order = [(r.get("url") or "") for r in results]
    for r in results:
        if not isinstance(r, dict): continue
        if not r.get("has_fetched_evidence"): continue
        q = r.get("post_fetch_absorption")
        if q is None: q = r.get("absorption")
        try:
            quality = float(q)
        except (TypeError, ValueError):
            continue
        quality = max(0.0, min(1.0, quality))
        try:
            base = float(r.get("score") or 0.0)
        except (TypeError, ValueError):
            continue
        shortfall = max(0.0, (0.5 - quality) / 0.5); factor = 1.0 - weight * shortfall; new_score = base * factor
        if new_score == base:
            continue                    # 无变化：不记入 adjusted（避免噪声）
        r["score"] = round(new_score, 4); dims = r.get("rerank_dims")
        if isinstance(dims, dict): dims["post_fetch_quality"] = round(quality, 3)
        adjusted.append({"url": r.get("url") or "", "pre_score": round(base, 4), "post_score": round(new_score, 4), "quality": round(quality, 3)})
    if not adjusted: return {"reordered": False, "adjusted": [], "moved": 0}
    changed = any(a["pre_score"] != a["post_score"] for a in adjusted)
    if changed: results.sort(key=lambda r: r.get("score", 0) or 0, reverse=True)
    new_order = [(r.get("url") or "") for r in results]; moved = sum(1 for i, u in enumerate(new_order) if i < len(old_order) and u != old_order[i])
    if pre_scores is not None:
        for a in adjusted: a["delta"] = round(a["post_score"] - a["pre_score"], 4)
    return {"reordered": changed, "adjusted": adjusted, "moved": moved}
def verify_results(results: list[dict[str, Any]], query: str, cache: Any | None = None, fetch_fn: Callable[..., dict[str, Any]] | None = None, top_k: int = 3, max_chars: int = 8000, timeout: float = 4.0) -> dict[str, Any]:
    """对 top_k 未核验结果显式 fetch，回填证据分并产出 evidence_revision 分布。"""
    if fetch_fn is None:
        try:
            from fetch_v3 import fetch_v3
            def _verify_fetch(url: str, max_chars: int, timeout: float) -> dict: return fetch_v3(url, max_chars=max_chars, timeout=timeout, use_browser_fallback=False, deadline_s=8.0)
            fetch_fn = _verify_fetch
        except ImportError as e:  # pragma: no cover
            return {"error": f"fetch_v3 不可用: {e}", "verified": [], "revision_summary": {}, "pending": [], "skipped_cached": 0}
    try:
        top_k = int(top_k)
    except (TypeError, ValueError):
        top_k = 3
    if top_k <= 0: top_k = 3
    verified: list[dict[str, Any]] = []
    pending: list[str] = []
    skipped_cached = 0
    revisions: list[float] = []
    def _record_verify(r: dict, ev: dict, verified: list, revisions: list) -> None:
        pre = float(r.get("post_fetch_absorption") if r.get("post_fetch_absorption") is not None else r.get("absorption") or 0.0); post = float(ev["absorption"] or 0.0); delta = round(post - pre, 3); revisions.append(delta)
        verified.append({"url": r.get("url") or "", "title": (r.get("title") or "")[:120], "pre_absorption": round(pre, 3), "post_absorption": round(post, 3), "delta": delta, "content_ok": ev.get("content_ok"), "fetch_method": ev.get("fetch_method"), "word_count": ev.get("word_count")})
        r["has_fetched_evidence"] = True; r["post_fetch_absorption"] = round(post, 3)
        if ev.get("summary"): r["summary"] = ev["summary"]
        r["fetch_suggested"] = False
    from concurrent.futures import ThreadPoolExecutor, as_completed
    targets = []
    for r in results[:top_k]:
        if not isinstance(r, dict): continue
        url = r.get("url") or ""
        if not url: continue
        if lookup_fetch_evidence(url, cache) is not None: skipped_cached += 1; continue
        targets.append(r)
    def _fetch_one(r: dict) -> tuple[dict, dict | None, str]:
        url = r.get("url") or ""
        try:
            fr = fetch_fn(url, max_chars=max_chars, timeout=timeout)
        except Exception as e:  # pragma: no cover
            _log(f"verify fetch 异常 {url}: {type(e).__name__}")
            return r, None, ""
        text = (fr.get("content") or "") if isinstance(fr, dict) else ""; return r, extract_fetch_evidence(fr), text
    scored_inputs: list[dict[str, Any]] = []
    def _consume(r: dict, ev: dict | None, text: str) -> None:
        if ev is None: pending.append(r.get("url") or ""); return
        _record_verify(r, ev, verified, revisions)
        if text.strip(): scored_inputs.append({"url": r.get("url") or "", "title": r.get("title") or "", "text": text})
    budget_s = _verify_budget_s()
    if targets and budget_s > 0:
        from bounded_run import TaskError, run_bounded
        finished, unfinished = run_bounded(targets, _fetch_one, budget_s, max_workers=min(len(targets), 6))
        for item, value in finished:
            if isinstance(value, TaskError):
                _log(f"verify fetch 任务异常 {item.get('url') or ''}: " f"{type(value.exc).__name__}")
                pending.append(item.get("url") or ""); continue
            _consume(*value)
        for item in unfinished: pending.append(item.get("url") or "")
    elif len(targets) > 1:
        with ThreadPoolExecutor(max_workers=min(len(targets), 3)) as ex:
            futures = [ex.submit(_fetch_one, r) for r in targets]
            for fut in as_completed(futures): _consume(*fut.result())
    else:
        for r in targets: _consume(*_fetch_one(r))
    semantic_meta: dict[str, Any] | None = None
    if scored_inputs:
        try:
            from semantic_evidence import (assess_support, assess_source_types, assess_substantive_discussion, enabled as _semantic_enabled)
            if _semantic_enabled():
                with ThreadPoolExecutor(max_workers=3) as _sem_ex:
                    _f_sup = _sem_ex.submit(assess_support, query, scored_inputs, allow_heuristic=True)
                    _f_typ = _sem_ex.submit(assess_source_types, scored_inputs, allow_heuristic=True)
                    _f_sub = _sem_ex.submit(assess_substantive_discussion, query, scored_inputs, allow_heuristic=True)
                    support = _f_sup.result()
                    source_types = _f_typ.result()
                    substantive_map = _f_sub.result()
                primary_count = 0; substantive_count = 0; passing_count = 0
                result_by_url = {r.get("url") or "": r for r in results}
                def _apply_adjustment(url: str, delta: float) -> None:
                    row = result_by_url.get(url)
                    if row is None: return
                    base = row.get("post_fetch_absorption")
                    if base is None: base = row.get("absorption") or 0.0
                    try:
                        adjusted = max(0.0, min(1.0, float(base) + delta))
                    except (TypeError, ValueError):
                        return
                    row["post_fetch_absorption"] = round(adjusted, 3)
                if support:
                    for item in verified:
                        info = support.get(item.get("url") or "")
                        if info: item["semantic_support"] = info
                    for r in results:
                        info = support.get(r.get("url") or "")
                        if info: r["semantic_support"] = info
                if source_types:
                    for item in verified:
                        st = source_types.get(item.get("url") or "")
                        if st:
                            item["source_type"] = st
                            if st.get("is_primary"):
                                primary_count += 1; item["post_absorption"] = min(1.0, (item.get("post_absorption") or 0.0) + 0.20)
                                if "delta" in item: item["delta"] = round(item["post_absorption"] - (item.get("pre_absorption") or 0.0), 3)
                                _apply_adjustment(item.get("url") or "", 0.20)
                    for r in results:
                        st = source_types.get(r.get("url") or "")
                        if st: r["source_type"] = st
                if substantive_map:
                    for item in verified:
                        sub = substantive_map.get(item.get("url") or "")
                        if sub:
                            item["discussion_depth"] = sub
                            if sub.get("is_substantive"):
                                substantive_count += 1; item["substantive_discussion"] = True; item["post_absorption"] = min(1.0, (item.get("post_absorption") or 0.0) + 0.15)
                                if "delta" in item: item["delta"] = round(item["post_absorption"] - (item.get("pre_absorption") or 0.0), 3)
                                _apply_adjustment(item.get("url") or "", 0.15)
                            elif sub.get("is_passing_mention"):
                                passing_count += 1; item["passing_mention"] = True; item["post_absorption"] = max(0.0, (item.get("post_absorption") or 0.0) - 0.10)
                                if "delta" in item: item["delta"] = round(item["post_absorption"] - (item.get("pre_absorption") or 0.0), 3)
                                _apply_adjustment(item.get("url") or "", -0.10)
                    for r in results:
                        sub = substantive_map.get(r.get("url") or "")
                        if sub:
                            r["discussion_depth"] = sub
                            if sub.get("is_substantive"): r["substantive_discussion"] = True
                            elif sub.get("is_passing_mention"): r["passing_mention"] = True
                if any((primary_count, substantive_count, passing_count)): revisions = [v["delta"] for v in verified if "delta" in v]
                if support or source_types or substantive_map:
                    c_count = sum(1 for x in (support or {}).values() if x.get("contradicts"))
                    semantic_meta = {"scored": len(support or source_types or substantive_map or {}), "supports": sum(1 for x in (support or {}).values() if x.get("supports")), "contradicts": c_count, "primary_sources": primary_count, "substantive_discussions": substantive_count, "passing_mentions": passing_count}
                    if c_count > 0: semantic_meta["contradiction_alert"] = True; semantic_meta["contradiction_warning"] = (f"检测到权威信源反驳当前查询前提（{c_count} 条条目与主张冲突）")
        except Exception as e:  # fail-open：语义层不阻断核验
            _log(f"语义证据层失败: {type(e).__name__}")
    summary: dict[str, Any] = {"n": len(revisions)}
    if revisions:
        summary.update({"improved": sum(1 for d in revisions if d > 0.02), "unchanged": sum(1 for d in revisions if abs(d) <= 0.02), "degraded": sum(1 for d in revisions if d < -0.02), "mean_delta": round(sum(revisions) / len(revisions), 3), "median_delta": round(sorted(revisions)[len(revisions) // 2], 3), "max_delta": round(max(revisions), 3), "min_delta": round(min(revisions), 3)})
    out: dict[str, Any] = {"query": query, "verified": verified, "revision_summary": summary, "pending": pending, "skipped_cached": skipped_cached}
    if semantic_meta is not None: out["semantic"] = semantic_meta
    return out
