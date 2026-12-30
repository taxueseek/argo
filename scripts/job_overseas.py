#!/usr/bin/env python3
"""job_overseas.py — 海外岗位查询的上游约束：雇主直招域、地名英译、ATS 看板源（由 job.py 调用）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# 海外查询的雇主直招域：ATS 平台（一家公司一个看板，岗位页可直达）+ 大厂招聘官网。
# 海外通用搜索源（exa/tavily）把它作为 includeDomains 下推给上游，引擎只在这些域里召回单个岗位页，
# 不再把 LinkedIn / Indeed / Reed 这类聚合索引页送进结果。
EMPLOYER_DOMAINS = (
    "greenhouse.io", "ashbyhq.com", "lever.co", "workable.com", "smartrecruiters.com",
    "myworkdayjobs.com", "icims.com", "recruitee.com", "teamtailor.com", "breezy.hr",
    "personio.de", "personio.com", "successfactors.com",
    "jobs.apple.com", "amazon.jobs", "metacareers.com", "careers.microsoft.com", "careers.google.com",
)

# ATS 看板直连（免 key）：一家公司一个看板，岗位自带结构化地点。
GREENHOUSE_BOARDS = ["asana", "stripe", "airbnb", "reddit", "shopify", "duolingo", "figma", "cloudflare", "datadog", "mongodb", "notion", "instacart", "pinterest", "doordash", "pagerduty", "box", "adobe", "godaddy", "docusign", "dropbox", "anthropic", "databricks", "scaleai", "discord"]
ASHBY_BOARDS = ["notion", "openai", "figma", "linear", "vercel", "airtable", "plaid", "ramp", "rippling", "paddle", "perplexity", "midjourney", "cohere", "elevenlabs"]
LEVER_BOARDS = ["kraken", "outreach", "palantir"]

# 全球远程岗源：索引里没有城市维度，城市查询下推不了地点约束（实测 11 组海外城市查询 0 条留存）。
# 城市查询直接跳过；查询里写明 remote/远程，或 --engine free 显式指定时仍会跑。
# arbeitnow 大量返回带明确城市 location 的德国/欧洲本地岗（实测 Berlin 查询命中大量 Berlin 本地岗），不列入纯远程源
REMOTE_ONLY_BACKENDS = frozenset({"remotive", "jobicy", "himalayas", "weworkremotely", "workingnomads", "remoteok", "jobspresso", "hn_yc"})
_REMOTE_HINT_RE = re.compile(r"remote|远程|居家|在家|work from home", re.I)


def is_remote_query(q: str) -> bool:
    """查询是否明确在找远程岗位（城市查询跳过全球远程岗源的唯一豁免）。"""
    return bool(_REMOTE_HINT_RE.search(q or ""))


_ALIASES: dict | None = None
_KNOWN_PLACES: set[str] | None = None


def is_known_place(text: str) -> bool:
    """text 是否为地名（城市/国家中文键，或 city_aliases 里的英文城市/国家别名）。"""
    global _KNOWN_PLACES
    if _KNOWN_PLACES is None:
        data = _load_alias_data()
        keys = {str(k).strip().lower() for group in ("cities", "countries") for k in (data.get(group) or {})}
        keys.update(str(v).strip().lower() for group in ("cities", "countries") for vals in (data.get(group) or {}).values() for v in vals if isinstance(v, str))
        _KNOWN_PLACES = keys
    return (text or "").strip().lower() in _KNOWN_PLACES


def _load_alias_data() -> dict:
    global _ALIASES
    if _ALIASES is None:
        try:
            _ALIASES = json.loads((_DATA_DIR / "city_aliases.json").read_text(encoding="utf-8"))
        except Exception:
            _ALIASES = {}
    return _ALIASES


def english_place(city: str) -> str:
    """中文地名 → 上游接口认的英文写法（城市别名优先，其次国家别名）；查不到返回空串。"""
    s = (city or "").strip()
    _load_alias_data()
    for group in ("cities", "countries"):
        names = (_ALIASES.get(group) or {}).get(s)
        if names:
            return names[0]
    return s if s.isascii() else ""


def _word_in(hay: str, w: str) -> bool:
    """ASCII 词按词边界匹配，中文按子串（与 job._hit_word 同口径）。"""
    if w.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", hay) is not None
    return w in hay


def _board_terms(role: str, cwords: list) -> tuple[list, list]:
    """看板查询拆成（职位词, 城市英文词）：城市词为空时不限地点。"""
    tokens = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*|[一-龥]{2,}", role or "")]
    return tokens, [w.lower() for w in cwords if w.isascii()]


def _board_match(title: str, loc: str, tokens: list, places: list) -> bool:
    """看板岗位匹配：职位词命中标题，给了城市词时地点也必须命中（地点约束在源头判，不留给下游地区过滤）。"""
    if places and not any(_word_in((loc or "").lower(), w) for w in places):
        return False
    return not tokens or any(_word_in((title or "").lower(), t) for t in tokens)


def search_greenhouse(role: str, cwords: list, n: int, *, get, collect) -> list:
    tokens, places = _board_terms(role, cwords)

    def _one(board: str):
        d = get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?per_page=30&content=true", timeout=8)
        rows = []
        for j in d.get("jobs", []):
            lo = j.get("location") or {}
            loc = lo.get("name", "") if isinstance(lo, dict) else (lo if isinstance(lo, str) else "")
            if _board_match(j.get("title", ""), loc, tokens, places):
                rows.append({"title": j.get("title", ""), "url": j.get("absolute_url", ""), "snippet": loc[:200], "location": loc, "date": "", "trusted": True, "_platform": "Greenhouse"})
        return rows
    return collect(GREENHOUSE_BOARDS, _one, 6)[: n * 3]  # 6s 预算：个别看板慢不拖垮整条查询


def search_ashby(role: str, cwords: list, n: int, *, get, collect) -> list:
    tokens, places = _board_terms(role, cwords)

    def _one(board: str):
        d = get(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true", timeout=8)
        rows = []
        for j in d.get("jobs", []) or []:
            loc = j.get("location") or ""
            if _board_match(j.get("title", ""), str(loc), tokens, places):
                rows.append({"title": j.get("title", ""), "url": j.get("jobUrl", "") or j.get("applyUrl", ""), "snippet": f"{loc} | {'远程' if j.get('isRemote') else '坐班'} | {j.get('employmentType', '')}"[:200], "location": str(loc), "date": (j.get("publishedAt") or "")[:10]})
        return rows
    return collect(ASHBY_BOARDS, _one, 6)[: n * 3]


def search_lever(role: str, cwords: list, n: int, *, get, collect, ts2date) -> list:
    tokens, places = _board_terms(role, cwords)

    def _one(board: str):
        d = get(f"https://api.lever.co/v0/postings/{board}?mode=json", timeout=6)
        rows = []
        for j in d:
            cats = j.get("categories") or {}
            loc = cats.get("location", "") if isinstance(cats, dict) else ""
            if _board_match(j.get("text") or "", str(loc), tokens, places):
                rows.append({"title": j.get("text", ""), "url": j.get("hostedUrl", ""), "snippet": str(loc)[:200], "location": str(loc), "date": ts2date(j.get("createdAt"))})
        return rows
    return collect(LEVER_BOARDS, _one, 6)[: n * 3]
