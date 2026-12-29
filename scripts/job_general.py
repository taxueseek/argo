#!/usr/bin/env python3
"""job_general.py — 通用全行业与国家级免密钥直连招聘源（由 job.py 统一调度）。"""
from __future__ import annotations

import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import quote

from net_proxy import http_get, open_url

_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def _get_raw(url: str, headers: dict | None = None, timeout: int = 10) -> str:
    body, _ = http_get(url, {"User-Agent": _UA, "Accept": "application/json, application/xml, text/xml, */*", **(headers or {})}, timeout=timeout)
    return body.decode("utf-8", errors="replace")


def _post_json(url: str, body: dict, headers: dict | None = None, timeout: int = 10) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": _UA, "Accept": "application/json", **(headers or {})},
    )
    with open_url(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def _match_kw(text: str, q: str) -> bool:
    tokens = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*|[\u4e00-\u9fa5]{2,}", q or "")]
    if not tokens:
        return True
    hay = (text or "").lower()
    for t in tokens:
        if t.isascii() and len(t) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", hay):
                return True
        elif t in hay:
            return True
    return False


def _rss_date(raw: str) -> str:
    if not raw:
        return ""
    try:
        return parsedate_to_datetime(raw).date().isoformat()
    except Exception:
        return raw[:10]


def search_ncss_24365(q: str, n: int, *, core_kws, split_city, prioritize_city, ts2date) -> list:
    """教育部国家大学生就业服务平台（24365）官方免密钥 JSON，全国全行业含月薪区间。"""
    _, cwords = split_city(q); ps = max(20, min(n * 4, 40)); rows = []
    for kw in core_kws(q):
        d = json.loads(_get_raw(f"https://www.ncss.cn/student/jobs/jobslist/ajax/?jobName={quote(kw)}&limit={ps}&offset=1", {"Referer": "https://www.ncss.cn/student/jobs/index.html"}))
        rows = (d.get("data") or {}).get("list") or []
        if rows:
            break
    out = []
    for x in rows:
        jid = x.get("jobId")
        if not jid:
            continue
        loc = (x.get("areaCodeName") or "").strip(); comp = (x.get("recName") or "").strip(); edu = (x.get("degreeName") or "").strip()
        lo, hi = x.get("lowMonthPay"), x.get("highMonthPay")
        sal = f"{int(float(lo))}-{int(float(hi))}K" if lo and hi and float(hi) > 0 else ""
        preset = {**({"company": comp} if comp else {}), **({"salary": sal} if sal else {}), **({"education": edu} if edu else {})}
        out.append({"title": x.get("jobName") or "", "url": f"https://www.ncss.cn/student/jobs/{quote(str(jid))}/detail.html", "snippet": f"{loc} | {comp} | {sal} | {edu}".strip(" |")[:200], "location": loc, "date": ts2date(x.get("updateDate") or x.get("publishDate")), "trusted": True, "official": True, "_platform": "新职业24365(官方)", "_preset_fields": preset})
    return prioritize_city(out, cwords, n * 3)


def search_iguopin(q: str, n: int, *, core_kws, split_city, prioritize_city) -> list:
    """国聘官网免密钥 JSON，覆盖全国央企、国企与地方国资全行业。"""
    _, cwords = split_city(q); ps = max(20, min(n * 4, 40)); rows = []
    for kw in core_kws(q):
        d = _post_json("https://gp-api.iguopin.com/api/jobs/v1/list", {"page": 1, "page_size": ps, "keyword": kw}, {"Referer": "https://www.iguopin.com/"})
        rows = (d.get("data") or {}).get("list") or []
        if rows:
            break
    out = []
    for x in rows:
        jid = x.get("job_id")
        if not jid:
            continue
        comp = (x.get("company_name") or "").strip(); edu = (x.get("education_cn") or "").strip(); exp = (x.get("experience_cn") or "").strip()
        dl = x.get("district_list") or []
        loc = " ".join(c.get("area_cn") or c.get("name") or "" for c in dl if isinstance(c, dict)).strip() if isinstance(dl, list) else str(x.get("city_cn") or "")
        lo, hi = x.get("min_wage") or 0, x.get("max_wage") or 0
        sal = f"{lo}-{hi}{x.get('wage_unit_cn') or '元/月'}" if hi and float(hi) > 0 else ""
        preset = {**({"company": comp} if comp else {}), **({"salary": sal} if sal else {}), **({"education": edu} if edu else {}), **({"experience": exp} if exp else {})}
        out.append({"title": x.get("job_name") or "", "url": f"https://www.iguopin.com/job/detail?id={quote(str(jid))}", "snippet": f"{loc} | {comp} | {sal} | {edu} | {exp}".strip(" |")[:200], "location": loc, "date": (x.get("update_time") or x.get("create_time") or "")[:10], "trusted": True, "official": True, "_platform": "国聘(官方)", "_preset_fields": preset})
    return prioritize_city(out, cwords, n * 3)


def search_eleduck(q: str, n: int, *, split_city) -> list:
    """电鸭社区免密钥 JSON，国内远程与灵活用工直连源。"""
    role, _ = split_city(q)
    d = json.loads(_get_raw("https://svc.eleduck.com/api/v1/posts?category=5&page=1", {"Referer": "https://eleduck.com/"}))
    out = []
    for x in d.get("posts") or []:
        if x.get("closed") or x.get("deleted") or not x.get("id"):
            continue
        title = x.get("title") or ""; summary = (x.get("summary") or "").replace("\n", " ").strip()
        if not _match_kw(f"{title} {summary}", role):
            continue
        out.append({"title": title[:120], "url": f"https://eleduck.com/posts/{x['id']}", "snippet": f"远程 | {summary}"[:200], "location": "远程", "date": (x.get("published_at") or "")[:10], "trusted": True, "_platform": "电鸭(远程)"})
    return out[: n * 3]


def search_hn_yc(q: str, n: int) -> list:
    """Hacker News / YC 创业公司官方直招（Algolia 免密钥 JSON）。"""
    d = json.loads(_get_raw(f"https://hn.algolia.com/api/v1/search_by_date?tags=job&query={quote(q)}&hitsPerPage={max(10, n * 3)}"))
    out = []
    for h in d.get("hits") or []:
        title = h.get("title") or ""
        url = h.get("url") or (f"https://news.ycombinator.com/item?id={h.get('objectID')}" if h.get("objectID") else "")
        if not title or not url:
            continue
        out.append({"title": title[:120], "url": url, "snippet": f"YC/HN Job | {title}"[:200], "location": "", "date": (h.get("created_at") or "")[:10], "trusted": True, "_platform": "YC/HN"})
    return out[: n * 3]


def search_workingnomads(q: str, n: int) -> list:
    """Working Nomads 全球远程多行业免密钥 JSON。"""
    rows = json.loads(_get_raw("https://www.workingnomads.com/api/exposed_jobs/", timeout=12))
    out = []
    for j in rows if isinstance(rows, list) else []:
        title = j.get("title") or ""; comp = j.get("company_name") or ""; tags = j.get("tags") or ""; loc = j.get("location") or ""
        if not _match_kw(f"{title} {tags} {j.get('category_name') or ''}", q):
            continue
        out.append({"title": f"{title} @ {comp}".strip(" @")[:120], "url": j.get("url") or "", "snippet": f"{loc} | {tags}"[:200], "location": loc, "date": (j.get("pub_date") or "")[:10], "trusted": True, "_platform": "WorkingNomads", "_preset_fields": {**({"company": comp} if comp else {})}})
        if len(out) >= n * 3:
            break
    return out


def search_weworkremotely(q: str, n: int) -> list:
    """We Work Remotely 全球远程多行业官方 RSS XML。"""
    root = ET.fromstring(_get_raw("https://weworkremotely.com/remote-jobs.rss", timeout=12))
    out = []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip(); link = (it.findtext("link") or "").strip()
        region = (it.findtext("region") or "").strip(); skills = (it.findtext("skills") or "").strip(); cat = (it.findtext("category") or "").strip()
        if not title or not link or not _match_kw(f"{title} {skills} {cat}", q):
            continue
        out.append({"title": title[:120], "url": link, "snippet": f"{region} | {cat} | {skills}".strip(" |")[:200], "location": region, "date": _rss_date(it.findtext("pubDate") or ""), "trusted": True, "_platform": "WeWorkRemotely"})
        if len(out) >= n * 3:
            break
    return out


def search_nhs_uk(q: str, n: int) -> list:
    """英国 NHS 国民医疗服务体系官方全英医疗招聘 XML API（支持按英国城市精准筛选）。"""
    parts = (q or "").strip().split()
    kw = parts[0] if parts else ""
    loc_q = parts[-1] if len(parts) > 1 else ""
    url_q = f"https://www.jobs.nhs.uk/api/v1/search_xml?keyword={quote(kw)}" + (f"&location={quote(loc_q)}" if loc_q else "")
    root = ET.fromstring(_get_raw(url_q, timeout=12))
    out = []
    for v in root.findall(".//vacancyDetails")[: n * 3]:
        title = (v.findtext("title") or "").strip(); url = (v.findtext("url") or "").strip()
        emp = (v.findtext("employer") or "").strip(); sal = (v.findtext("salary") or "").strip(); close = (v.findtext("closeDate") or "")[:10]
        if not title or not url:
            continue
        loc_str = f"{loc_q} UK United Kingdom".strip()
        preset = {**({"company": emp} if emp else {}), **({"salary": sal} if sal else {}), **({"valid_through": close} if close else {})}
        out.append({"title": title[:120], "url": url, "snippet": f"{loc_str} | {emp} | {sal} | close:{close}".strip(" |")[:200], "location": loc_str, "date": (v.findtext("postDate") or "")[:10], "trusted": True, "official": True, "_platform": "NHS UK(官方)", "_preset_fields": preset})
    return out


def search_sweden_jobtech(q: str, n: int) -> list:
    """瑞典国家就业局（JobTech / Platsbanken）官方免密钥全行业 JSON API。"""
    kw = (q or "").strip().split()[0] if (q or "").strip() else ""
    d = json.loads(_get_raw(f"https://jobsearch.api.jobtechdev.se/search?q={quote(kw)}&limit={max(10, n * 3)}", timeout=12))
    out = []
    for h in d.get("hits") or []:
        title = h.get("headline") or ""; url = h.get("webpage_url") or ""
        emp = ((h.get("employer") or {}).get("name") or "").strip()
        loc = ((h.get("workplace_address") or {}).get("municipality") or "Sweden").strip()
        deadline = (h.get("application_deadline") or "")[:10]
        if not title or not url:
            continue
        preset = {**({"company": emp} if emp else {}), **({"valid_through": deadline} if deadline else {})}
        out.append({"title": title[:120], "url": url, "snippet": f"{loc} | {emp} | deadline:{deadline}".strip(" |")[:200], "location": loc, "date": (h.get("publication_date") or "")[:10], "trusted": True, "official": True, "_platform": "JobTech SE(官方)", "_preset_fields": preset})
    return out[: n * 3]
