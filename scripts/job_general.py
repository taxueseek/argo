#!/usr/bin/env python3
"""job_general.py — 通用全行业与国家级免密钥直连招聘源（由 job.py 统一调度）。"""
from __future__ import annotations

import json
import re
import urllib.request
import xml.etree.ElementTree as ET
import html as _html
from datetime import datetime, timezone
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
    hit = _hit(q, _UK_CITIES)
    loc_q = hit[0] if hit else ""
    kw = _role_keyword(q) or ((q or "").strip().split()[0] if (q or "").strip() else "")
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
    kw = _role_keyword(q) or ((q or "").strip().split()[0] if (q or "").strip() else "")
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


# 这些接口不索引中文职位名。只把查询里出现的中文职位换成它们能检索的英文词；没有对应就原样送。
_ROLE_EN = (
    ("护工", "nurse"), ("护士", "nurse"), ("医师", "doctor"), ("医生", "doctor"),
    ("药师", "pharmacist"), ("幼师", "teacher"), ("教师", "teacher"), ("老师", "teacher"),
    ("会计", "accountant"), ("出纳", "accountant"), ("收银", "cashier"), ("司机", "driver"),
    ("厨师", "cook"), ("电工", "electrician"), ("焊工", "welder"), ("工程师", "engineer"),
    ("开发", "developer"),
)
# 每行：(查询里会出现的地名, 上游过滤参数, 写进 location 的地名)。
# 瑞典、英国沿用各自的源。挪威、瑞士、新加坡不进 EURES，避免同一职位打两次。
_NAV_CITIES = (
    (("奥斯陆", "oslo"), "OSLO", "奥斯陆 Oslo"),
    (("卑尔根", "bergen"), "BERGEN", "卑尔根 Bergen"),
)
_NAV_COUNTRY = (("挪威", "norway"), "", "挪威 Norway")
_CH_CITIES = (
    (("苏黎世", "zurich", "zürich"), "ZH", "苏黎世 Zurich"),
    (("日内瓦", "geneva", "genève", "geneve"), "GE", "日内瓦 Geneva"),
    (("巴塞尔", "basel"), "BS", "巴塞尔 Basel"),
)
_CH_COUNTRY = (("瑞士", "switzerland"), "", "瑞士 Switzerland")
_SG_PLACE = (("新加坡", "singapore"), "", "新加坡 Singapore")
_UK_CITIES = (
    (("伦敦", "london"), "London", "伦敦 London"),
    (("曼彻斯特", "manchester"), "Manchester", "曼彻斯特 Manchester"),
    (("伯明翰", "birmingham"), "Birmingham", "伯明翰 Birmingham"),
    (("爱丁堡", "edinburgh"), "Edinburgh", "爱丁堡 Edinburgh"),
    (("格拉斯哥", "glasgow"), "Glasgow", "格拉斯哥 Glasgow"),
    (("布里斯托", "bristol"), "Bristol", "布里斯托 Bristol"),
    (("利兹", "leeds"), "Leeds", "利兹 Leeds"),
    (("利物浦", "liverpool"), "Liverpool", "利物浦 Liverpool"),
    (("牛津", "oxford"), "Oxford", "牛津 Oxford"),
    (("剑桥", "cambridge"), "Cambridge", "剑桥 Cambridge"),
)
_SE_CITIES = (
    (("斯德哥尔摩", "stockholm"), "Stockholm", "斯德哥尔摩 Stockholm"),
    (("哥德堡", "gothenburg"), "Gothenburg", "哥德堡 Gothenburg"),
    (("马尔默", "malmo", "malmö"), "Malmo", "马尔默 Malmo"),
    (("乌普萨拉", "uppsala"), "Uppsala", "乌普萨拉 Uppsala"),
)
_EURES_COUNTRIES = (
    (("德国", "柏林", "慕尼黑", "法兰克福", "汉堡", "斯图加特", "科隆", "berlin", "munich", "frankfurt", "hamburg", "stuttgart", "cologne", "germany"), "DE", "德国 Germany"),
    (("法国", "巴黎", "里昂", "马赛", "paris", "lyon", "marseille", "france"), "FR", "法国 France"),
    (("荷兰", "阿姆斯特丹", "鹿特丹", "海牙", "amsterdam", "rotterdam", "the hague", "netherlands", "holland"), "NL", "荷兰 Netherlands"),
    (("丹麦", "哥本哈根", "奥胡斯", "copenhagen", "aarhus", "denmark"), "DK", "丹麦 Denmark"),
    (("芬兰", "赫尔辛基", "helsinki", "finland"), "FI", "芬兰 Finland"),
    (("爱尔兰", "都柏林", "科克", "dublin", "cork", "ireland"), "IE", "爱尔兰 Ireland"),
    (("意大利", "罗马", "米兰", "都灵", "rome", "milan", "turin", "italy"), "IT", "意大利 Italy"),
    (("西班牙", "马德里", "巴塞罗那", "madrid", "barcelona", "spain"), "ES", "西班牙 Spain"),
    (("葡萄牙", "里斯本", "波尔图", "lisbon", "porto", "portugal"), "PT", "葡萄牙 Portugal"),
    (("奥地利", "维也纳", "格拉茨", "vienna", "graz", "austria"), "AT", "奥地利 Austria"),
    (("比利时", "布鲁塞尔", "安特卫普", "brussels", "antwerp", "belgium"), "BE", "比利时 Belgium"),
)
def _place_token_list() -> tuple:
    found = []
    for table in (_NAV_CITIES, _CH_CITIES, _EURES_COUNTRIES, _UK_CITIES, _SE_CITIES):
        for tokens, _param, _label in table:
            found.extend(tokens)
    found.extend(_NAV_COUNTRY[0])
    found.extend(_CH_COUNTRY[0])
    found.extend(_SG_PLACE[0])
    return tuple(dict.fromkeys(found))


_PLACE_TOKENS = _place_token_list()


def _token_in(text: str, token: str) -> bool:
    if not text or not token:
        return False
    if token.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(token.lower())}(?![a-z0-9])", text.lower()) is not None
    return token in text


def _hit(text: str, rows: tuple) -> tuple | None:
    for tokens, param, label in rows:
        if any(_token_in(text, t) for t in tokens):
            return param, label
    return None


def place_applies(backend: str, text: str) -> bool:
    """城市串是否该启用这个国家级源。job.search 只用它决定要不要发请求。"""
    if backend == "nav_no":
        return _hit(text, _NAV_CITIES) is not None or any(_token_in(text, t) for t in _NAV_COUNTRY[0])
    if backend == "jobroom_ch":
        return _hit(text, _CH_CITIES) is not None or any(_token_in(text, t) for t in _CH_COUNTRY[0])
    if backend == "mcf_sg":
        return any(_token_in(text, t) for t in _SG_PLACE[0])
    if backend == "eures":
        return _hit(text, _EURES_COUNTRIES) is not None
    return False


def _role_keyword(q: str) -> str:
    """去掉地名后的职位词。中文职位换成上游能检索的英文词，并保留中英混合中的拉丁核心词（如 AI工程师 → AI engineer）。"""
    text = q or ""
    for phrase in sorted(_PLACE_TOKENS, key=len, reverse=True):
        if phrase.isascii():
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])", " ", text, flags=re.I)
        else:
            text = text.replace(phrase, " ")
    raw = " ".join(text.split())
    if not raw:
        return ""
    latin = re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*", raw)
    for zh, en in sorted(_ROLE_EN, key=lambda item: len(item[0]), reverse=True):
        if zh in raw:
            prefix = [w for w in latin[:2] if w.lower() != en.lower()]
            return " ".join((*prefix, en)) if prefix else en
    if latin:
        return " ".join(latin[:3])
    return raw[:40]


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def _employer_name(emp) -> str:
    if isinstance(emp, dict):
        return str(emp.get("name") or "").strip()
    if isinstance(emp, str):
        return emp.strip()
    return ""


def _ms_date(raw) -> str:
    try:
        ms = int(raw)
    except (TypeError, ValueError):
        return ""
    seconds = ms / 1000 if ms > 10_000_000_000 else ms
    try:
        return datetime.fromtimestamp(seconds, timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def _iso_day(raw: str) -> str:
    day = (raw or "")[:10]
    return day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""


def search_eures(q: str, n: int) -> list:
    """欧盟公共就业服务 EURES 匿名 JSON。只按国家代码过滤。

    城市词表本身带国名，所以点名「阿姆斯特丹」时召回的是荷兰职位，不是只限该市。
    """
    kw = _role_keyword(q)
    if not kw:
        return []
    hit = _hit(q, _EURES_COUNTRIES)
    body = {"keywords": [{"keyword": kw, "specificSearchCode": "EVERYWHERE"}], "resultsPerPage": max(5, min(n * 3, 20)), "page": 1}
    code, label = ("", "")
    if hit:
        code, label = hit
        body["locationCodes"] = [code]
    data = _post_json("https://europa.eu/eures/api/jv-searchengine/public/jv-search/search", body, {"Accept-Language": "en"}, timeout=12)
    if not isinstance(data, dict):
        raise RuntimeError("EURES 返回的不是 JSON 对象")
    out = []
    for jv in data.get("jvs") or []:
        if not isinstance(jv, dict):
            continue
        title = _plain(jv.get("title") or "")
        jid = jv.get("id")
        if not title or not jid:
            continue
        loc_map = jv.get("locationMap") if isinstance(jv.get("locationMap"), dict) else {}
        if code and code not in loc_map:
            continue
        nuts = ""
        values = list(loc_map.values()) if loc_map else []
        if values and isinstance(values[0], list) and values[0]:
            nuts = str(values[0][0])
        loc = " ".join(x for x in (label, nuts) if x)
        emp = _employer_name(jv.get("employer"))
        sched = jv.get("positionScheduleCodes") or []
        sched_s = ",".join(str(x) for x in sched) if isinstance(sched, list) else str(sched or "")
        preset = {**({"company": emp} if emp else {})}
        out.append({"title": title[:120], "url": "https://europa.eu/eures/portal/jv-se/jv-details/" + quote(str(jid), safe=""), "snippet": f"{loc} | {sched_s} | {_plain(jv.get('description') or '')[:160]}".strip(" |")[:200], "location": loc, "date": _ms_date(jv.get("creationDate")), "trusted": True, "official": True, "_platform": "EURES(官方)", "_preset_fields": preset})
        if len(out) >= n * 3:
            break
    return out


def search_nav_no(q: str, n: int) -> list:
    """挪威 NAV Arbeidsplassen 官方免密钥 JSON。点名奥斯陆或卑尔根时按 municipal 过滤。"""
    kw = _role_keyword(q)
    if not kw:
        return []
    city_hit = _hit(q, _NAV_CITIES)
    municipal = city_hit[0] if city_hit else ""
    label = city_hit[1] if city_hit else _NAV_COUNTRY[2]
    url = f"https://arbeidsplassen.nav.no/stillinger/api/search?q={quote(kw)}&size={max(5, min(n * 3, 20))}"
    if municipal:
        url += "&municipal=" + quote(municipal)
    data = json.loads(_get_raw(url, timeout=12))
    out = []
    for h in ((data.get("hits") or {}).get("hits") or []):
        src = h.get("_source") or {}
        title = (src.get("title") or "").strip()
        uid = src.get("uuid")
        if not title or not uid:
            continue
        loc_list = src.get("locationList") if isinstance(src.get("locationList"), list) else []
        loc0 = loc_list[0] if loc_list and isinstance(loc_list[0], dict) else {}
        place = " ".join(str(loc0.get(k) or "") for k in ("city", "municipal", "county")).strip()
        if municipal and municipal.lower() not in place.lower():
            continue
        emp = _employer_name(src.get("employer"))
        due = _iso_day(str((src.get("properties") or {}).get("applicationdue") or "")) if isinstance(src.get("properties"), dict) else ""
        preset = {**({"company": emp} if emp else {}), **({"valid_through": due} if due else {})}
        out.append({"title": title[:120], "url": f"https://arbeidsplassen.nav.no/stillinger/stilling/{uid}", "snippet": f"{place} {label} | {emp}".strip(" |")[:200], "location": f"{place} {label}".strip(), "date": _iso_day(str(src.get("published") or "")), "trusted": True, "official": True, "_platform": "NAV NO(官方)", "_preset_fields": preset})
        if len(out) >= n * 3:
            break
    return out


def search_jobroom_ch(q: str, n: int) -> list:
    """瑞士 job-room 官方免密钥 JSON。点名苏黎世、日内瓦、巴塞尔时按州代码过滤。"""
    kw = _role_keyword(q)
    if not kw:
        return []
    city_hit = _hit(q, _CH_CITIES)
    canton = city_hit[0] if city_hit else ""
    label = city_hit[1] if city_hit else _CH_COUNTRY[2]
    body = {"keywords": [kw]}
    if canton:
        body["cantonCodes"] = [canton]
    data = _post_json(f"https://www.job-room.ch/jobadservice/api/jobAdvertisements/_search?page=0&size={max(5, min(n * 3, 20))}", body, timeout=12)
    rows = data if isinstance(data, list) else []
    out = []
    for row in rows:
        ad = (row or {}).get("jobAdvertisement") or {}
        jc = ad.get("jobContent") or {}
        desc0 = ((jc.get("jobDescriptions") or [{}])[0]) if isinstance(jc.get("jobDescriptions"), list) else {}
        title = _plain((desc0 or {}).get("title") or "")
        jid = ad.get("id")
        if not title or not jid:
            continue
        locj = jc.get("location") if isinstance(jc.get("location"), dict) else {}
        if canton and (locj.get("cantonCode") or "") != canton:
            continue
        city = str(locj.get("city") or "")
        comp = _employer_name(jc.get("company"))
        pub = ad.get("publication") if isinstance(ad.get("publication"), dict) else {}
        ext = str(jc.get("externalUrl") or "")
        url = ext if ext.startswith("http") else f"https://www.job-room.ch/job-search/{jid}"
        end = _iso_day(str(pub.get("endDate") or ""))
        preset = {**({"company": comp} if comp else {}), **({"valid_through": end} if end else {})}
        out.append({"title": title[:120], "url": url, "snippet": f"{city} {label} | {comp}".strip(" |")[:200], "location": f"{city} {label}".strip(), "date": _iso_day(str(pub.get("startDate") or "")), "trusted": True, "official": True, "_platform": "job-room CH(官方)", "_preset_fields": preset})
        if len(out) >= n * 3:
            break
    return out


def search_mcf_sg(q: str, n: int) -> list:
    """新加坡 MyCareersFuture 官方免密钥 JSON。薪资用公布区间；声明隐藏薪资的不填。"""
    kw = _role_keyword(q)
    if not kw:
        return []
    data = _post_json("https://api.mycareersfuture.gov.sg/v2/search", {"search": kw, "page": 0}, timeout=12)
    if not isinstance(data, dict):
        raise RuntimeError("MyCareersFuture 返回的不是 JSON 对象")
    out = []
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        url = meta.get("jobDetailsUrl") or ""
        if not title or not str(url).startswith("http") or not _match_kw(title, kw):
            continue
        comp = _employer_name(item.get("postedCompany"))
        addr = item.get("address") if isinstance(item.get("address"), dict) else {}
        district = str(addr.get("district") or addr.get("city") or "")
        sal = ""
        if not meta.get("isHideSalary"):
            pay = item.get("salary") if isinstance(item.get("salary"), dict) else {}
            lo, hi = pay.get("minimum"), pay.get("maximum")
            unit = pay.get("type")
            if isinstance(unit, dict):
                unit = unit.get("salaryType") or ""
            if lo or hi:
                sal = f"SGD {lo}-{hi} {unit}".strip()
        preset = {**({"company": comp} if comp else {}), **({"salary": sal} if sal else {})}
        out.append({"title": title[:120], "url": url, "snippet": f"{district} {_SG_PLACE[2]} | {comp} | {sal}".strip(" |")[:200], "location": f"{district} {_SG_PLACE[2]}".strip(), "date": _iso_day(str(meta.get("newPostingDate") or "")), "trusted": True, "official": True, "_platform": "MyCareersFuture SG(官方)", "_preset_fields": preset})
        if len(out) >= n * 3:
            break
    return out


def search_workable(q: str, n: int, *, location: str = "") -> list:
    """Workable 公开岗位搜索 API（免 key，唯一带 query 的全局岗位搜索接口）。

    location 非空时下推给上游按地区过滤（实测 query 带中文地名会召回全球岗位）。
    """
    # 缺 Accept: application/json + Referer 会被上游按匿名流量限流（实测 429，带齐即 200）
    url = f"https://jobs.workable.com/api/v1/jobs?query={quote(q)}" + (f"&location={quote(location)}" if location else "")
    d = json.loads(_get_raw(url, {"Accept": "application/json", "Referer": "https://jobs.workable.com/"}, timeout=12))
    out = []
    for j in d.get("jobs") or []:
        title = (j.get("title") or "").strip()
        url = j.get("url") or ""
        if not title or not url:
            continue
        comp = ((j.get("company") or {}).get("title") or "").strip()
        locs = j.get("locations") or []
        loc = str(locs[0]) if locs else ""
        if not loc:
            lo = j.get("location") or {}
            loc = ", ".join(str(x) for x in (lo.get("city"), lo.get("subregion"), lo.get("countryName")) if x) if isinstance(lo, dict) else str(lo)
        desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", j.get("socialSharingDescription") or j.get("description") or "")).strip()
        preset = {**({"company": comp} if comp else {})}
        out.append({"title": title[:120], "url": url, "snippet": desc[:200], "location": loc, "date": (j.get("created") or "")[:10], "trusted": True, "_platform": "Workable", "_preset_fields": preset})
        if len(out) >= n * 3:
            break
    return out


def search_jobspresso(q: str, n: int) -> list:
    """Jobspresso 全球远程岗位 RSS（免 key）。"""
    root = ET.fromstring(_get_raw("https://jobspresso.co/jobs/feed/", timeout=12))
    out = []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        if not title or not link or not _match_kw(title, q):
            continue
        creator = (it.findtext("{http://purl.org/dc/elements/1.1/}creator") or "").strip()
        comp, _, loc = creator.partition("<br>")
        loc = re.sub(r"<[^>]+>", "", loc).replace("⚲", "").replace("&nbsp;", " ").strip()
        desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", it.findtext("description") or "")).strip()
        out.append({"title": title[:120], "url": link, "snippet": (desc or loc)[:200], "location": loc, "date": _rss_date(it.findtext("pubDate") or ""), "trusted": True, "_platform": "Jobspresso", "_preset_fields": {**({"company": comp.strip()} if comp.strip() else {})}})
        if len(out) >= n * 3:
            break
    return out


_WELLFOUND_NEXT_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def search_wellfound(q: str, n: int) -> list:
    """Wellfound（原 AngelList Talent）创业公司岗位：解析页面 __NEXT_DATA__ 内嵌 JSON（免 key）。"""
    m = _WELLFOUND_NEXT_RE.search(_get_raw("https://wellfound.com/jobs", timeout=15))
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except Exception:
        return []
    listings, startups = [], {}
    def _walk(o):
        if isinstance(o, dict):
            t = o.get("__typename")
            if t == "JobListing":
                listings.append(o)
            elif t == "Startup" and o.get("id"):
                startups[str(o["id"])] = o
            for v in o.values():
                _walk(v)
        elif isinstance(o, list):
            for x in o:
                _walk(x)
    _walk(data)
    out = []
    for j in listings:
        title = (j.get("title") or "").strip()
        jid, slug = j.get("id"), j.get("slug") or ""
        if not title or not jid or not _match_kw(title, q):
            continue
        ref = str((j.get("startup") or {}).get("__ref") or "")
        comp = ((startups.get(ref.split(":")[-1]) or {}).get("name") or "").strip()
        loc = ", ".join(str(x) for x in (j.get("locationNames") or []) if x)
        if j.get("remote"):
            loc = (loc + " | 远程").strip(" |")
        comp_txt = (j.get("compensation") or "").strip()
        preset = {**({"company": comp} if comp else {}), **({"salary": comp_txt} if comp_txt else {})}
        out.append({"title": title[:120], "url": f"https://wellfound.com/jobs/{jid}-{slug}", "snippet": f"{loc} | {comp_txt}".strip(" |")[:200], "location": loc, "date": "", "trusted": True, "_platform": "Wellfound", "_preset_fields": preset})
        if len(out) >= n * 3:
            break
    return out


_CHINAJOB_JSON_RE = re.compile(r'<input[^>]*value="(\[[^"]{200,}\])"', re.S)


def search_chinajob(q: str, n: int) -> list:
    """中国公共招聘网（人社部）岗位列表：页面内嵌 JSON（免 key，官方源）。"""
    kw = (q or "").strip().split()[0] if (q or "").strip() else ""
    html = _get_raw(f"http://job.mohrss.gov.cn/cjobs/jobinfolist/listJobinfolist?pageNo=1&textfield={quote(kw)}&orderType=score", timeout=12)
    m = _CHINAJOB_JSON_RE.search(html)
    if not m:
        return []
    try:
        rows = json.loads(_html.unescape(m.group(1)))
    except Exception:
        return []
    out = []
    for x in rows:
        title = (x.get("aca112") or "").strip()
        jid = x.get("acb200")
        if not title or not jid:
            continue
        comp = (x.get("aab004") or "").strip()
        loc = (x.get("acb202") or "").strip()
        desc = re.sub(r"\s+", " ", x.get("acb22a") or "").strip()
        lo, hi = x.get("acb241") or 0, x.get("acb242") or 0
        sal = (f"{lo}元以上/月" if lo == hi else f"{lo}-{hi}元/月") if (lo or hi) else ""
        preset = {**({"company": comp} if comp else {}), **({"salary": sal} if sal else {})}
        out.append({"title": title[:120], "url": f"http://job.mohrss.gov.cn/cjobs/htmls/cb21gwPages/{jid}.html", "snippet": f"{loc} | {comp} | {desc}".strip(" |")[:200], "location": loc, "date": "", "trusted": True, "official": True, "_platform": "中国公共招聘网(官方)", "_preset_fields": preset})
        if len(out) >= n * 3:
            break
    return out
