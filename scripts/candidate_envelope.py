#!/usr/bin/env python3
"""candidate_envelope.py — 候选交接包（统一候选交接 schema）"""
from __future__ import annotations
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Any
from urllib.parse import urlparse
from video_meta import VIDEO_PLATFORMS, parse_duration_seconds
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
_TZ_CN = timezone(timedelta(hours=8))
SKILL_REGISTRY_ENGINES = frozenset({"redskill", "skillsmp", "clawhub", "explainx", "skills_sh", "dshopen", "deepseek1024", "dsh_hub"})
SKILL_REGISTRY_LIMITATION = ("Skill directory hits are marketplace listings, not verified packages; " "check the upstream reference before installing.")
def canonicalize_url(url: str) -> str:
    """URL 归一化（薄转发到 url_canon 唯一来源）。"""
    from url_canon import canonical_url as _impl
    return _impl(url)
def _candidate_id(platform: str, url: str, source_id: str | None = None, canon: str | None = None) -> str:
    if source_id: return f"{platform}:{source_id}"
    raw = (canon if canon is not None else canonicalize_url(url)) or url or ""
    h = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"{platform}:{h}"
def _platform_of(url: str, source: str) -> str:
    host = (urlparse(url).netloc or "").lower()
    if "github.com" in host: return "github"
    if "zhihu.com" in host: return "zhihu"
    if "xiaohongshu.com" in host or "xhslink.com" in host: return "xiaohongshu"
    if "bilibili.com" in host: return "bilibili"
    if "weibo.com" in host: return "weibo"
    if "youtube.com" in host or "youtu.be" in host: return "youtube"
    if "douyin.com" in host: return "douyin"
    if "kuaishou.com" in host: return "kuaishou"
    if "vimeo.com" in host: return "vimeo"
    if "v.qq.com" in host: return "tencent_video"
    if "youku.com" in host: return "youku"
    if "iqiyi.com" in host: return "iqiyi"
    if "ixigua.com" in host or "xigua.com" in host: return "xigua"
    if host in {"x.com", "twitter.com"} or host.endswith(".x.com"): return "x"
    if "mp.weixin.qq.com" in host: return "wechat"
    if source and source.startswith("local_"): return "web"
    return "web"
def _login_state_of(item: dict[str, Any], source: str = "") -> bool:
    if item.get("login_state_used") is True: return True
    if item.get("cache_eligible") is False: return True
    auth = item.get("auth_partition")
    if isinstance(auth, str) and auth.lower().startswith("login"): return True
    blob = " ".join(str(x) for x in (source, item.get("source"), item.get("_engine"), item.get("engine"), item.get("backend"), item.get("fetch_method")) if x).lower()
    return "ego-browser" in blob or "ego_browser" in blob or "browser_api" in blob
def verification_of(item: dict[str, Any]) -> dict[str, Any]:
    """核验状态：这条候选是「只有 snippet 线索」还是「原文已取到」。"""
    opened = bool(item.get("local_body") or item.get("has_fetched_evidence") or item.get("post_fetch_absorption") is not None)
    return {"status": (engine_states.VERIFICATION_OPENED if opened else engine_states.VERIFICATION_CANDIDATE), "opened_original": opened, "checked_at": None}
def result_to_candidate(item: dict[str, Any], query: str, rank: int, route_reason: str | None = None, retrieved_at: str | None = None) -> dict[str, Any]:
    url = item.get("url") or ""; source = item.get("source") or item.get("_engine") or ""; platform = _platform_of(url, source); canon = canonicalize_url(url) or url
    social = item.get("social_meta") if isinstance(item.get("social_meta"), dict) else {}; duration_seconds = parse_duration_seconds(social.get("duration")) if social else None
    if duration_seconds is None: duration_seconds = parse_duration_seconds(item.get("duration"))
    if social.get("content_type") == "video" or platform in VIDEO_PLATFORMS: content_type = "video"
    elif social: content_type = "social_post"
    else:
        content_type = "web_page"
    metrics = {"likes": next((social[k] for k in ("likes", "like_count") if social.get(k) is not None), None), "comments": social.get("comments") if social else None, "collects": social.get("collects") if social else None, "shares": social.get("shares") or social.get("retweets"), "views": next((social[k] for k in ("views", "play", "play_count") if social.get(k) is not None), None)}
    for k, v in list(metrics.items()):
        if v is None: metrics[k] = None
        elif v == "": metrics[k] = None
    retrieved = retrieved_at or datetime.now(_TZ_CN).isoformat(); login_used = _login_state_of(item, source); limitations = ["snippet is a discovery clue, not verified body text"]
    if login_used: limitations.append("login_state_used: not eligible for public SearchCache")
    return {
        "candidate_id": _candidate_id(platform, url, canon=canon),
        "query": query,
        "platform": platform,
        "backend": source or "unknown",
        "rank": rank,
        "title": item.get("title") or "",
        "url": url,
        "canonical_url": canon,
        "snippet": (item.get("snippet") or "")[:300],
        "author": social.get("author") if social else None,
        "published_at": item.get("published_at") or social.get("published_at"),
        "content_type": content_type,
        "duration_seconds": duration_seconds,
        "language": None,
        "metrics": metrics,
        "access": {"visibility": "authenticated" if login_used else "public", "login_state_used": login_used},
        "verification": verification_of(item),
        "provenance": {"source_id": social.get("id") if social else None, "retrieved_at": retrieved, "route_reason": route_reason, "score": item.get("score"), "credibility_fast": item.get("credibility_fast"), "selection": item.get("selection"), "absorption": item.get("absorption"), "consensus_engines": item.get("consensus_engines"), "traceability": item.get("traceability")},
        "limitations": limitations,
    }
def build_coverage(engine_outcomes: list[dict[str, Any]] | None, max_results: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for o in engine_outcomes or []:
        status = o.get("status") or "unknown"; n = int(o.get("results_count") or 0); eng = o.get("engine") or ""; login_used = bool(o.get("login_state_used")) or _login_state_of(o if isinstance(o, dict) else {}, str(eng))
        out.append({"backend": o.get("engine"), "status": status, "returned": n, "truncated": n >= max_results if n else False, "latency_ms": o.get("latency_ms"), "login_state_used": login_used, "detail": o.get("detail"), "limitations": (["empty or failed backend"] if status not in engine_states.CONTRIBUTING_OUTCOMES else [])})
    return out
def _route_login_used(search_result: dict[str, Any], candidates: list[dict[str, Any]] | None = None) -> bool:
    return bool(search_result.get("login_state_used") is True or search_result.get("cache_eligible") is False or _login_state_of(search_result, str(search_result.get("engine") or "")) or any((c.get("access") or {}).get("login_state_used") for c in (candidates or [])))
def _has_engagement_signal(search_result: dict[str, Any], candidates: list[dict[str, Any]] | None) -> bool:
    """仅在社交域或候选实际携带互动指标时触发互动指标免责声明。"""
    dom = str(search_result.get("domain") or "").lower()
    if any(tok in dom for tok in ("social", "sentiment", "hot_trending", "community", "forum", "xiaohongshu", "reddit", "twitter", "weibo", "zhihu")):
        return True
    for c in candidates or []:
        if not isinstance(c, dict):
            continue
        metrics = c.get("metrics")
        if isinstance(metrics, dict) and any(v is not None for v in metrics.values()):
            return True
    return False
def build_limitations(search_result: dict[str, Any], extra_limitations: list[str] | None = None, candidates: list[dict[str, Any]] | None = None) -> list[str]:
    """结果局限声明——agent 判断「这批结果能用到什么程度」的依据。"""
    limitations = list(extra_limitations or [])
    if _has_engagement_signal(search_result, candidates):
        limitations.append("Do not treat engagement metrics as factual correctness.")
    else:
        limitations.append("Search snippets are unverified excerpts; fetch primary sources before making high-stakes claims.")
    if search_result.get("early_stopped") \
            and not isinstance(search_result.get("funnel"), dict):
        limitations.append("early_stopped: later engines in combo may not have run.")
    if search_result.get("recovery"): limitations.append("recovery path used; results may come from fallback engines.")
    if search_result.get("cached"): limitations.append(f"served from cache level={search_result.get('cache_level')}")
    if search_result.get("semantic_hit"): limitations.append("semantic cache hit: results are reused from a similar query " f"({search_result.get('semantic_query')!r}, " f"similarity={search_result.get('semantic_similarity')}), " "not from this exact query.")
    if _skill_registry_used(search_result): limitations.append(SKILL_REGISTRY_LIMITATION)
    if _route_login_used(search_result, candidates): limitations.append("login_state_used: do not write to public SearchCache")
    site_filter = search_result.get("site_filter")
    if isinstance(site_filter, dict):
        include = "/".join(site_filter.get("sites") or []) or "-"; exclude = "/".join(site_filter.get("exclude_sites") or []); detail = f"site={include}" + (f" exclude_site={exclude}" if exclude else "")
        limitations.append(f"site filter applied ({detail}): " f"{int(search_result.get('site_filtered') or 0)} out-of-scope results dropped.")
    return limitations
def _skill_registry_used(search_result: dict[str, Any]) -> bool:
    names: set[str] = set()
    used = search_result.get("engines_used")
    if isinstance(used, list): names.update(str(x) for x in used)
    for key in ("engine", "engines"):
        val = search_result.get(key)
        if isinstance(val, str) and val: names.add(val)
        elif isinstance(val, list): names.update(str(x) for x in val)
    return bool(names & SKILL_REGISTRY_ENGINES)
def attach_envelope(search_result: dict[str, Any], *, query: str | None = None, input_kind: str = "keyword", route_reason: str | None = None, extra_limitations: list[str] | None = None) -> dict[str, Any]:
    """在原 search 结果上附加 envelope 字段（原地扩展并返回）。"""
    q = query or search_result.get("query") or ""; results = search_result.get("results") or []; retrieved = datetime.now(_TZ_CN).isoformat()
    candidates = [result_to_candidate(r, q, rank=i + 1, route_reason=route_reason or search_result.get("domain"), retrieved_at=retrieved) for i, r in enumerate(results) if isinstance(r, dict) and "error" not in r]
    max_results = int(search_result.get("count") or len(results) or 5); coverage = build_coverage(search_result.get("engine_outcomes"), max_results=max_results)
    route_login = _route_login_used(search_result, candidates); limitations = build_limitations(search_result, extra_limitations, candidates)
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for c in candidates:
        key = c.get("canonical_url") or c.get("url") or c.get("candidate_id")
        if key in seen: continue
        seen.add(key); deduped.append(c)
    search_result["schema_version"] = "1.0"; search_result["input_kind"] = input_kind; search_result["candidates"] = deduped; search_result["coverage"] = coverage; search_result["limitations"] = limitations
    search_result.setdefault("routes", [{"platform": "web", "backend": search_result.get("engine"), "engines": search_result.get("engines_combo") or search_result.get("engines"), "mode": search_result.get("mode"), "login_state_used": bool(route_login), "status": (engine_states.ENVELOPE_ROUTE_COMPLETED if not search_result.get("errors") else engine_states.ENVELOPE_ROUTE_PARTIAL), "limitations": limitations[:3]}])
    return search_result
