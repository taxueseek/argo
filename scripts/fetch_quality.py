#!/usr/bin/env python3
"""fetch_quality.py — 抓取结果的质量信号计算（fetch_v3 第三级）。"""
from __future__ import annotations
import re
from typing import Any
from urllib.parse import urlparse
def assess(result: dict) -> dict:
    """公开入口：为抓取结果补充质量信号并返回同一 dict。"""
    return _assess_quality(result)
def _assess_quality(result: dict) -> dict:
    try:
        from github_meta import apply_meta_to_result
        apply_meta_to_result(result, result.get("url", ""))
    except (ImportError, KeyError, TypeError, ValueError):
        pass
    url = result.get("url", ""); content = result.get("content", ""); html = result.get("html", ""); source_type, is_official = _classify_domain(url)
    page_type = _detect_page_type(html, content, url); quality_content = content; quality_basis = "delivered"
    if result.get("truncated") and result.get("full_text_path"):
        try:
            from fulltext_store import load_path
            archived = load_path(result["full_text_path"])
            if archived: quality_content = archived; quality_basis = "fulltext"
        except Exception:
            pass
    quality_score = _compute_quality(quality_content, html); content_ok = quality_score > 0.25 and len(quality_content) > 80; is_stale = False; content_age_days = -1; security = {}; gate_failed = False
    if content:
        try:
            from content_security import scrub_to_dict
            security = scrub_to_dict(content)
        except Exception:
            gate_failed = True
    quarantined = gate_failed or bool(security.get("quarantined"))
    if quarantined:
        cleaned = None if gate_failed else security.get("cleaned_content")
        if isinstance(cleaned, str) and cleaned: result["content_quarantine_reason"] = "threat_detected"
        else:
            from fulltext_store import GATE_UNAVAILABLE_TEXT
            cleaned = GATE_UNAVAILABLE_TEXT; result["content_quarantine_reason"] = "gate_unavailable"
        content = cleaned; result["content"] = cleaned; result["length"] = len(cleaned)
    content_ok = content_ok and not quarantined
    result.update({"quality_breakdown": quality_breakdown(quality_content, html), "quality_basis": quality_basis, "content_ok": content_ok, "page_type": page_type, "source_type": source_type, "is_official": is_official, "is_stale": is_stale, "content_age_days": content_age_days, "quality_score": quality_score, "content_security": security, "content_quarantined": quarantined})
    return result
def _classify_domain(url: str) -> tuple[str, bool]:
    try:
        host = urlparse(url).netloc.lower().split(":")[0]
    except Exception:
        return "unknown", False
    if host.endswith(".gov") or ".gov." in host: return "gov", True
    if host.endswith(".edu") or host.endswith(".ac.uk"): return "edu", True
    if "github.com" in host or host.endswith(".github.io"): return "github", True
    if host.startswith("docs.") or host.startswith("developer."): return "docs-site", True
    if "stackoverflow" in host or "stackexchange" in host: return "qa", False
    if any(m in host for m in ("forum", "community", "discourse")): return "forum", False
    if host in ("reddit.com", "www.reddit.com", "old.reddit.com"): return "forum", False
    if any(host == d or host.endswith("." + d) for d in ("nytimes.com", "bbc.com", "reuters.com", "theguardian.com", "bloomberg.com", "techcrunch.com", "theverge.com")): return "news", False
    return "unknown", False
def _detect_page_type(html: str, content: str, url: str = "") -> str:
    try:
        from content_signals import detect_page_type
        return detect_page_type(html, url, content).get("page_type", "unknown")
    except Exception:
        return "unknown"
QUALITY_FORMULA_VERSION = 3
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff" r"\u3040-\u30ff\uac00-\ud7af]")
_CJK_WORDS_PER_CHAR = 0.5
def effective_words(content: str) -> int:
    """有效词数：拉丁文按空白切词，CJK 按字折算。"""
    if not content: return 0
    cjk = len(_CJK_RE.findall(content)); latin = len(_CJK_RE.sub(" ", content).split()); return latin + int(cjk * _CJK_WORDS_PER_CHAR)
def quality_breakdown(content: str, html: str = "") -> dict:
    """质量分的**分项依据**：每个分量得了多少、为什么。"""
    if not content: return {"total": 0.0, "version": QUALITY_FORMULA_VERSION, "terms": {}, "bonus": 0.0, "inputs": {"chars": 0, "word_count": 0, "cjk_chars": 0, "text_density": 0.0, "has_structure": False, "html": bool(html)}, "drag": "empty"}
    cjk_chars = len(_CJK_RE.findall(content)); word_count = effective_words(content); text_density = len(content.replace(" ", "").replace("\n", "")) / max(len(content), 1); has_structure = bool(re.search(r'[.!?。！？].{10,}[.!?。！？]', content))
    terms = {"word_count": 0.4 * min(word_count / 500, 1.0), "density": 0.3 * text_density, "structure": 0.2 * (1.0 if has_structure else 0.0), "length": 0.1 * (1.0 if len(content) > 1000 else 0.0)}
    score = min(1.0, sum(terms.values())); bonus = 0.0
    if html:
        low = html.lower()
        if re.search(r'<(article|main)\b', low):
            bonus += 0.08                      # 语义主内容标签：最强信号
        p_count = low.count("<p")
        if p_count >= 5:
            bonus += 0.05                      # 真实文章由 <p> 组成
        elif p_count >= 2: bonus += 0.02
        a_count = low.count("<a ")
        if a_count > word_count / 10:
            bonus -= 0.05                      # 链接密度过高 → 更像列表页
        bonus = max(-0.1, min(0.15, bonus))
    weights = {"word_count": 0.4, "density": 0.3, "structure": 0.2, "length": 0.1}
    drag = max(weights, key=lambda k: weights[k] - terms[k])
    if bonus < 0: drag = "structure"
    return {"total": round(min(1.0, max(0.0, score + bonus)), 2), "version": QUALITY_FORMULA_VERSION, "terms": {k: round(v, 3) for k, v in terms.items()}, "bonus": round(bonus, 3), "inputs": {"chars": len(content), "word_count": word_count, "cjk_chars": cjk_chars, "text_density": round(text_density, 3), "has_structure": has_structure, "html": bool(html)}, "drag": drag if score + bonus < 0.85 else None}
def _compute_quality(content: str, html: str) -> float: return quality_breakdown(content, html)["total"]
def guard_empty_unknown_result(result: dict[str, Any]) -> dict[str, Any]:
    """修正「成功但零正文」的假成功（如二进制页被当 HTML 抓回、空壳页被识别为 article）。

    2026-12-24 收口：此前只翻 page_type=unknown 的空正文，已识别类型（article 等）
    的空正文仍以 success=True 交付空内容，下游赢家判据只看 success 即误判。
    空正文对用户一律无价值，故不论 page_type 是否已知都翻为显式失败；
    有正文的结果不受影响（误伤面为零）。
    """
    if result.get("success") and not (result.get("content") or "").strip(): result["success"] = False; result["error"] = result.get("error") or ("抓取成功但正文为空（URL 可能指向二进制文件或需专用解析器）")
    return result
