#!/usr/bin/env python3
"""技能目录构建器 —— explainx 与 skills.sh 两个新源的接入实现。"""
from __future__ import annotations
import json, math, re, urllib.parse, urllib.request
from typing import Any
from engines_http import UA
from engines_base import safe_search, http_open, rank_score
_ZH_TO_EN_SKILL_TERMS: tuple[tuple[str, str], ...] = (
    ("架构图", "architecture diagram"),
    ("流程图", "flowchart diagram"),
    ("思维导图", "mindmap"),
    ("时序图", "sequence diagram"),
    ("画图", "diagram"),
    ("可视化", "visualization chart"),
    ("图表", "chart"),
    ("海报", "poster"),
    ("浏览器", "browser"),
    ("自动化", "automation"),
    ("记忆", "memory"),
    ("爬虫", "scraper crawl"),
    ("抓取", "fetch scrape"),
    ("网页", "web"),
    ("公众号", "wechat"),
    ("微信", "wechat"),
    ("视频", "video"),
    ("字幕", "caption subtitle"),
    ("论文", "academic paper"),
    ("学术", "academic"),
    ("文献", "literature citation"),
    ("金融", "finance stock"),
    ("股票", "stock"),
    ("审查", "code review"),
    ("体检", "audit health"),
    ("调试", "debug"),
    ("测试", "testing"),
    ("表格", "spreadsheet excel csv"),
    ("文档", "document"),
    ("技能", "skill"),
    ("渲染", "render"),
    ("翻译", "translation translate"),
    ("邮件", "email mail"),
    ("摘要", "summary summarize"),
    ("投资", "invest investing"),
    ("图片", "image"),
    ("下载", "download"),
    ("剪辑", "video editing"),
)
def _normalize_en_catalog_query(query: str) -> str:
    q = (query or "").strip()
    if not q or q.isascii(): return q
    en_bits: list[str] = re.findall(r"[A-Za-z0-9_+-]{2,}", q)
    remaining = q
    for zh, en in _ZH_TO_EN_SKILL_TERMS:
        if zh in remaining:
            if en not in en_bits: en_bits.append(en)
            remaining = remaining.replace(zh, " ")
    return " ".join(en_bits) if en_bits else q
def _skill_rank_score(rank: int, popularity: Any = 0, is_official: bool = False) -> float:
    try:
        pop = max(0, int(popularity or 0))
    except (TypeError, ValueError):
        pop = 0
    pop_bonus = min(0.14, 0.026 * math.log10(1 + pop)) if pop > 0 else 0.0; off_bonus = 0.04 if is_official else 0.0; base = min(0.92, 0.72 + pop_bonus + off_bonus); return rank_score(base, rank)
_EXPLAINX_URL = "https://explainx.ai/api/skills"
_SKILLS_SH_URL = "https://www.skills.sh/api/search"
_SKILLS_SH_PAGE = "https://skills.sh/"
_SKILLSMP_URL = "https://skillsmp.com/api/v1/skills/search"
_CLAWHUB_URL = "https://clawhub.ai/api/search"
_CLAWHUB_PAGE = "https://clawhub.ai"
def _normalize_epoch(val: Any) -> str:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return ""
    if n <= 0: return ""
    if n > 10_000_000_000: n //= 1000
    try:
        import time as _t
        return _t.strftime("%Y-%m-%d", _t.gmtime(n))
    except (OverflowError, OSError, ValueError):
        return ""
def _get_json(url: str, timeout: float, engine: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with http_open(req, timeout=timeout, engine=engine) as resp: return json.loads(resp.read())
def _build_explainx_engine(spec: dict[str, Any]) -> Any:
    timeout = float(spec.get("timeout", 15))
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs: Any) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = _normalize_en_catalog_query(query)
        if not q: return []
        url = f"{_EXPLAINX_URL}?q={urllib.parse.quote(q)}&limit={max(1, n)}"; data = _get_json(url, to, "explainx"); skills = data.get("skills") if isinstance(data, dict) else None
        if not isinstance(skills, list): return []
        results: list[dict[str, Any]] = []
        for rank, s in enumerate(skills[: max(1, n)]):
            if not isinstance(s, dict): continue
            owner = s.get("repoOwner") or ""; repo = s.get("repoName") or ""
            if not owner or not repo: continue
            installs = s.get("totalInstalls") or 0; weekly = s.get("weeklyInstalls"); category = s.get("category") or ""; is_official = bool(s.get("isOfficial")); bits = [f"安装 {installs}"]
            if weekly is not None and weekly != installs: bits.append(f"本周 +{weekly}")
            if is_official: bits.append("官方")
            summary = " · ".join(bits)
            if category: summary = f"{category}｜{summary}"
            results.append({"title": s.get("name") or "", "url": f"https://github.com/{owner}/{repo}", "snippet": summary, "source": "explainx", "score": _skill_rank_score(rank, installs, is_official), "upstream": f"{owner}/{repo}", "metadata": {"category": category, "totalInstalls": installs, "weeklyInstalls": weekly, "isOfficial": is_official}})
        results.sort(key=lambda r: -r["score"])
        return results
    return _engine
def _build_skillsmp_engine(spec: dict[str, Any]) -> Any:
    timeout = float(spec.get("timeout", 15))
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs: Any) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = _normalize_en_catalog_query(query)
        if not q: return []
        url = (f"{_SKILLSMP_URL}?q={urllib.parse.quote(q)}" f"&limit={max(1, n)}&sortBy=stars"); data = _get_json(url, to, "skillsmp"); skills = (data.get("data") or {}).get("skills") if isinstance(data, dict) else None
        if not isinstance(skills, list): return []
        results: list[dict[str, Any]] = []
        for rank, s in enumerate(skills[: max(1, n)]):
            if not isinstance(s, dict): continue
            github = s.get("githubUrl") or ""; market = s.get("skillUrl") or ""; url_final = github or market
            if not url_final: continue
            stars = s.get("stars") or 0; summary = str(s.get("description") or "")
            if stars: summary = f"★ {stars}｜{summary}" if summary else f"★ {stars}"
            results.append({"title": s.get("name") or "", "url": url_final, "snippet": summary[:400], "source": "skillsmp", "score": _skill_rank_score(rank, stars, False), "published_at": _normalize_epoch(s.get("updatedAt")), "upstream": github or market, "metadata": {"stars": stars, "author": s.get("author") or "", "contentLanguage": s.get("contentLanguage") or ""}})
        results.sort(key=lambda r: -r["score"])
        return results
    return _engine
def _build_clawhub_engine(spec: dict[str, Any]) -> Any:
    timeout = float(spec.get("timeout", 15))
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs: Any) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = _normalize_en_catalog_query(query)
        if not q: return []
        url = f"{_CLAWHUB_URL}?q={urllib.parse.quote(q)}&limit={max(1, n)}"; data = _get_json(url, to, "clawhub"); items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list): return []
        results: list[dict[str, Any]] = []
        for rank, s in enumerate(items[: max(1, n)]):
            if not isinstance(s, dict): continue
            canonical = s.get("canonicalUrl") or ""
            if not canonical: continue
            downloads = s.get("downloads") or 0; official = bool(s.get("official")); summary = str(s.get("summary") or ""); bits = [f"下载 {downloads}"]
            if official: bits.append("官方")
            summary = f"{' · '.join(bits)}｜{summary}" if summary else " · ".join(bits)
            results.append({"title": s.get("displayName") or "", "url": f"https://clawhub.ai{canonical}", "snippet": summary[:400], "source": "clawhub", "score": _skill_rank_score(rank, downloads, official), "published_at": _normalize_epoch(s.get("updatedAt")), "upstream": ((s.get("install") or {}).get("reference")) or "", "metadata": {"downloads": downloads, "official": official, "owner": s.get("owner") or "", "slug": s.get("slug") or "", "version": s.get("version") or ""}})
        results.sort(key=lambda r: -r["score"])
        return results
    return _engine
def _build_skills_sh_engine(spec: dict[str, Any]) -> Any:
    timeout = float(spec.get("timeout", 15))
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs: Any) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = _normalize_en_catalog_query(query)
        if not q: return []
        url = f"{_SKILLS_SH_URL}?q={urllib.parse.quote(q)}&limit={max(1, n)}"; data = _get_json(url, to, "skills_sh"); skills = data.get("skills") if isinstance(data, dict) else None
        if not isinstance(skills, list): return []
        results: list[dict[str, Any]] = []
        for rank, s in enumerate(skills[: max(1, n)]):
            if not isinstance(s, dict): continue
            sid = s.get("id") or ""
            if not sid: continue
            installs = s.get("installs") or 0; source = s.get("source") or ""
            results.append({"title": s.get("name") or "", "url": f"{_SKILLS_SH_PAGE}{sid}", "snippet": f"安装 {installs} · {source}", "source": "skills_sh", "score": _skill_rank_score(rank, installs, False), "upstream": sid, "metadata": {"installs": installs, "source": source}})
        results.sort(key=lambda r: -r["score"])
        return results
    return _engine
