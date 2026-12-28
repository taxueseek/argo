#!/usr/bin/env python3
"""plan.py — 离线搜索计划（吸纳 yichen-unified-search 契约）"""
from __future__ import annotations
import argparse, hashlib, os, re, sys, time
from typing import Any, Literal
from urllib.parse import urlparse
from cli_io import dumps
import engine_states
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
ExecutionTier = Literal["daily", "professional", "deep_research"]
URL_INPUT_ENGINES = frozenset({"twitter_syndication", "saucenao", "animetrace", "google_lens", "tracemoe", "byted_global_visual", "deepseek_visual"})
REVERSE_IMAGE_ENGINES = frozenset({"saucenao", "animetrace", "google_lens", "tracemoe", "byted_global_visual", "deepseek_visual"})
LOGIN_REQUIRED_MARKERS: tuple[str, ...] = ("小红书站内", "抖音站内", "chrome 登录", "登录态")
def execution_tier(mode: str = "auto", depth: str = "fast", context: str = "search") -> ExecutionTier:
    """判定执行分层。"""
    ctx = (context or "search").lower()
    if ctx in ("research", "deep_research", "argo_research"): return "deep_research"
    m = (mode or "auto").lower(); d = (depth or "fast").lower()
    if m == "deep" or d == "deep": return "professional"
    return "daily"
def should_attach_plan(mode: str = "auto", depth: str = "fast", context: str = "search", plan_only: bool = False) -> bool:
    """是否在 super_search 响应中附加完整 plan 对象。"""
    if plan_only: return True
    tier = execution_tier(mode, depth, context); return tier == "professional"
def extract_urls(text: str) -> list[str]:
    if not text: return []
    return list(dict.fromkeys(_URL_RE.findall(text)))
def is_pure_url(text: str) -> bool:
    t = (text or "").strip()
    if not t: return False
    return bool(re.fullmatch(r"https?://[^\s]+", t, flags=re.I))
def _is_single_tweet(url: str) -> bool:
    try:
        from engines_builders_intl import extract_tweet_id
        return extract_tweet_id(url) is not None
    except Exception:
        return False  # engines_builders_intl 不可用或解析失败：安全退回「非 tweet URL」
def canonicalize_url(url: str) -> str:
    """URL 归一化（薄转发到 url_canon 唯一来源）。"""
    from url_canon import canonical_url as _impl
    return _impl(url)
def classify_input_kind(query: str, explicit: str = "auto") -> str:
    """keyword | url-seed | known-url。"""
    if explicit and explicit != "auto": return explicit
    urls = extract_urls(query)
    if not urls: return "keyword"
    if is_pure_url(query): return "known-url"
    discover = re.search(r"(搜索|检索|引用|讨论|关联|提到|关于该|关于此|related|discuss|mention|site:)", query or "", re.I)
    return "url-seed" if discover else "known-url"
# 交接建议里允许出现的非 MCP 工具名：这些是 CLI 子命令（`argo tweet`），不在
# tools/list 里。其余建议必须是对模型可见的工具（见 test_tool_surface_ratchet）。
CLI_HANDOFF_COMMANDS = frozenset({"argo_tweet"})
def build_plan(query: str, mode: str = "auto", depth: str = "fast", max_results: int = 5, engine: str = "auto", input_kind: str = "auto", login_approved: bool = False, context: str = "search", timing: Any = None, decision: dict[str, Any] | None = None) -> dict[str, Any]:
    """离线计划。永不调用搜索后端；永不回调 super_search/research。"""
    kind = classify_input_kind(query, input_kind); urls = extract_urls(query)
    limitations: list[str] = []
    steps: list[dict[str, Any]] = []
    tier = execution_tier(mode, depth, context)
    if kind == "known-url":
        target = urls[0] if urls else query.strip(); suggested = ["argo_fetch"]
        # PDF 走 argo_fetch 的 mode=pdf：独立工具 argo_pdf 已于 2026-12-18 退出模型可见面
        # （tools/list 不再发现），建议列表里再写它，模型只会去调一个看不见的工具。
        # 用 path 而非整条 URL 判扩展名：`a.pdf?x=1` 与 `a.PDF` 同样命中，且不会把
        # 「query 里恰好带 .pdf」的网页误判成 PDF。
        if re.search(r"\.pdf([/?#]|$)", urlparse(target).path or target, re.I):
            suggested.append("argo_fetch(mode=pdf)")
        extra_limits: list[str] = []
        if _is_single_tweet(target):
            suggested.insert(0, "argo_tweet"); suggested.insert(1, "argo_search(engine=twitter_syndication)")
            extra_limits.append("Single tweet: `argo tweet <url|id>` packages it fully without login " "(full text, thread/quotes/reposts, optional --media download); " "argo_search with engine=twitter_syndication returns a lightweight " "single-post result.")
        return {
            "schema_version": "1.0",
            "status": engine_states.PLAN_HANDOFF_REQUIRED,
            "authorization": "not_applicable",
            "input_kind": kind,
            "query": query,
            "execution_tier": tier,
            "requires_confirmation": False,
            "handoff": {"action": "fetch_or_archive", "url": target, "canonical_url": canonicalize_url(target), "suggested_tools": suggested},
            "route": None,
            "steps": [{"action": "handoff_fetch", "url": target, "reason": "known-url is not a multi-engine search query"}],
            "limitations": ["Known URL reading/download/archive is outside multi-engine search.", "Use argo_fetch (mode=pdf for PDFs) for content; use --input-kind url-seed only to discover related public pages.", *extra_limits],
            "mode": mode,
            "depth": depth,
        }
    search_query = query
    if kind == "url-seed":
        limitations.append("URL is a discovery seed only; this plan does not read/download/archive the seed URL itself.")
        if urls and "site:" not in query.lower():
            host = urlparse(urls[0]).netloc
            if host: limitations.append(f"Consider site-index discovery around host={host}; not equal to native full-site index.")
    ql = (query or "").lower(); needs_login = any(s in ql for s in LOGIN_REQUIRED_MARKERS)
    if needs_login and not login_approved:
        return {
            "schema_version": "1.0",
            "status": engine_states.PLAN_NEEDS_AUTHORIZATION,
            "authorization": "explicit_current_turn_login_required",
            "input_kind": kind,
            "query": query,
            "execution_tier": tier,
            "requires_confirmation": True,
            "route": {"platform": "social_native", "backend": "social_engines", "mode": mode, "reason": "native_login_gated_search", "login_state_used": True},
            "steps": [],
            "limitations": ["State platform, exact query, and limit before requesting login authorization.", "One approval does not extend to other platforms or later turns."],
            "mode": mode,
            "depth": depth,
        }
    try:
        if decision is None:
            from route import route_query_cached
            _t_route = time.perf_counter() if timing is not None else None; decision = route_query_cached(search_query, engine_override=engine, mode=mode, depth=depth, context=context)
            if timing is not None and _t_route is not None: timing.add("route", (time.perf_counter() - _t_route) * 1000.0)
    except Exception as e:
        return {"schema_version": "1.0", "status": "invalid_request", "authorization": "not_applicable", "input_kind": kind, "query": query, "execution_tier": tier, "requires_confirmation": False, "route": None, "steps": [], "limitations": [f"route_query failed offline: {type(e).__name__}"], "mode": mode, "depth": depth}
    engines = decision.get("engines_combo") or decision.get("engines") or []; primary = decision.get("engine") or (engines[0] if engines else "auto"); domain = decision.get("domain")
    steps.append({"action": "route", "engine": primary, "engines_combo": engines, "domain": domain, "reason": decision.get("reason")})
    steps.append({"action": "search", "query": search_query, "max_results": max_results, "mode": mode, "depth": depth, "engines": engines})
    if tier in ("professional", "deep_research"):
        steps.append({"action": "optional_verify_top_k", "k": min(3, max_results), "note": "snippet is clue only; fetch before hard claims"})
        if tier == "deep_research":
            steps.insert(0, {"action": "decompose_then_collect", "note": "research path: offline plan once → sub-queries → synthesize; no plan loop"})
            limitations.append("Deep research: plan is offline metadata only; execution continues without user confirmation.")
    else:
        limitations.append("Daily tier: direct search; plan attach skipped; no user confirmation gate.")
    if any(e.startswith("local_") for e in engines): limitations.append("Local engines parse public pages; may be blocked by CAPTCHA/anti-bot.")
    if "octen" in engines: limitations.append("octen requires OCTEN_API_KEY; missing key yields empty results for that engine.")
    if decision.get("parallel"): limitations.append("Parallel multi-engine; early-stop may skip later engines when primary is sufficient.")
    if max_results > 10: limitations.append("Some backends clamp max_results ≤10; request may be truncated per engine.")
    out = {
        "schema_version": "1.0",
        "status": engine_states.PLAN_READY,
        "authorization": "not_required",
        "input_kind": kind,
        "query": query,
        "search_query": search_query,
        "execution_tier": tier,
        "requires_confirmation": False,
        "route": {"platform": "web", "backend": primary, "engines_combo": engines, "domain": domain, "mode": mode, "depth": depth, "reason": decision.get("reason"), "login_state_used": False, "confidence": decision.get("confidence"), "parallel": decision.get("parallel"), "tfidf_scores": decision.get("tfidf_scores") or []},
        "steps": steps,
        "limitations": limitations,
        "decision": {"engine": primary, "engines_combo": engines, "domain": domain, "elapsed_ms": decision.get("elapsed_ms")},
        "mode": mode,
        "depth": depth,
    }
    if timing is not None: out["timing"] = timing.summary()
    return out
def main() -> int:
    p = argparse.ArgumentParser(description="Argo 离线搜索计划（不联网）"); p.add_argument("query", help="查询词或 URL"); p.add_argument("--mode", default="auto", choices=("fast", "auto", "deep", "budget"))
    p.add_argument("--depth", default="fast", choices=("fast", "balanced", "deep")); p.add_argument("--max-results", "-n", type=int, default=5); p.add_argument("--engine", "-e", default="auto")
    p.add_argument("--input-kind", default="auto", choices=("auto", "keyword", "url-seed", "known-url")); p.add_argument("--login-approved", action="store_true")
    p.add_argument("--context", default="search", choices=("search", "research"), help="search=日常/专业分层；research=深度研究分层"); p.add_argument("--json", action="store_true", dest="json_output", default=True); args = p.parse_args()
    plan = build_plan(args.query, mode=args.mode, depth=args.depth, max_results=args.max_results, engine=args.engine, input_kind=args.input_kind, login_approved=args.login_approved, context=args.context); print(dumps(plan))
    return 0 if plan.get("status") in engine_states.PLAN_STATUSES else 1
if __name__ == "__main__": raise SystemExit(main())
