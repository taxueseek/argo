#!/usr/bin/env python3
"""job_overseas.py — 海外岗位查询的上游约束：雇主直招域名单与地名英译（由 job.py 调用）。"""
from __future__ import annotations

import json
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

_ALIASES = None


def english_place(city: str) -> str:
    """中文地名 → 上游接口认的英文写法（城市别名优先，其次国家别名）；查不到返回空串。"""
    global _ALIASES
    if _ALIASES is None:
        try:
            _ALIASES = json.loads((_DATA_DIR / "city_aliases.json").read_text(encoding="utf-8"))
        except Exception:
            _ALIASES = {}
    s = (city or "").strip()
    for group in ("cities", "countries"):
        names = (_ALIASES.get(group) or {}).get(s)
        if names:
            return names[0]
    return s if s.isascii() else ""
