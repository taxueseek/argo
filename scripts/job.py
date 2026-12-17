#!/usr/bin/env python3
"""job.py — 求职岗位搜索 v2：职位 + 地区 → 该地区在招岗位。"""
import argparse, json, os, re, subprocess, sys, threading, time, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from typing import Optional
from engine_env import get_env  # 密钥别名唯一真源（漏 import 曾令全部后端 NameError）
from net_proxy import http_get, open_url  # 出口调度唯一入口（issue #13 同类修复）
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
from cli_io import dumps
PLATFORMS = [("zhipin.com", "BOSS直聘"), ("liepin.com", "猎聘"), ("zhaopin.com", "智联招聘"), ("51job.com", "前程无忧"), ("597.com", "597直聘"), ("jrzp.com", "今日招聘")]
EXTRA = [("jobcn.com", "卓博人才网"), ("yupao.com", "鱼泡直聘"), ("chinahr.com", "中华英才网"), ("job5156.com", "智通人才网"), ("58.com", "58同城"), ("iguopin.com", "国聘"), ("ncss.cn", "新职业24365"), ("91job.org.cn", "校园就业联盟"), ("yingjiesheng.com", "应届生求职网"), ("bysjy.com.cn", "北京高校毕业生就业信息网"), ("jobsdb.com", "JobsDB"), ("jobstreet.com", "JobStreet"), ("hrss.suzhou.gov.cn", "苏州人社局"), ("81rc.81.cn", "军队人才网"), ("gaoxiaojob.com", "高校人才网"), ("jybzp.chsi.com.cn", "教育部直属单位公招"), ("mohrss.gov.cn", "人社部事业单位招聘")]
DOMAINS = [d for d, _ in PLATFORMS] + [d for d, _ in EXTRA]
ALL_LABELS = dict(PLATFORMS + EXTRA)
FREE_DOMAINS = [("remotive.com", "Remotive"), ("remote.co", "Remote.co"), ("himalayas.app", "Himalayas"), ("jobicy.com", "Jobicy"), ("arbeitnow.com", "Arbeitnow"), ("boards-api.greenhouse.io", "Greenhouse"), ("boards.greenhouse.io", "Greenhouse"), ("jobs.ashbyhq.com", "Ashby"), ("jobs.lever.co", "Lever"), ("api.lever.co", "Lever"), ("remoteok.com", "RemoteOK")]
GOV_RE = re.compile(r"(hrss|rsj|rlsbj|srs)\.[\w-]+\.gov\.cn")
GOV_LABEL = "人社局/政府"
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "data")
STALE_DAYS = 365  # 距今超过该天数的岗位标记过期
_INDEX = None
_COUNTRIES = None
def _clean(name: str) -> str:
    name = re.sub(r"(维吾尔自治区|壮族自治区|回族自治区|藏族自治区|蒙古族自治区" r"|特别行政区|自治区|自治州|自治县|自治旗|地区|盟|省|市|区|县|旗|州)$", "", name)
    m = re.search(r"(?:蒙古|维吾尔|哈萨克|柯尔克孜|塔吉克|乌孜别克|俄罗斯|鄂温克|" r"达斡尔|鄂伦春|赫哲|裕固|东乡|保安|撒拉|土族|仡佬|毛南|仫佬|" r"布依|侗|瑶|苗|傣|彝|壮|回|藏|满|白|土家|哈尼|黎|傈僳|佤|畲|" r"高山|拉祜|水|纳西|景颇|羌|布朗|锡伯|阿昌|普米|怒|德昂|京|" r"塔塔尔|独龙|门巴|珞巴|基诺|朝鲜)族", name)
    if m: name = name[:m.start()]
    return name
def _build_index() -> dict:
    idx = {}
    with open(os.path.join(DATA_DIR, "regions_cn.json"), encoding="utf-8") as f: regions = json.load(f)
    for prov in regions:
        p = _clean(prov["name"]); pwords = {p}
        for c in prov.get("children", []):
            c2 = _clean(c["name"]); cwords = {c2, p} | {_clean(d["name"]) for d in c.get("children", [])}; idx.setdefault(c2, set()).update(cwords); pwords.update(cwords)
            for d in c.get("children", []): d2 = _clean(d["name"]); idx.setdefault(d2, set()).update({d2, c2, p})
        idx[p] = pwords  # 省级覆盖全省
    with open(os.path.join(DATA_DIR, "countries.json"), encoding="utf-8") as f: countries = json.load(f)
    for cname, info in countries.items():
        for cty in info["cities"]: idx.setdefault(cty, set()).update({cty, cname})
        idx.setdefault(cname, set()).update(info["cities"])
    return idx
def _load_countries() -> dict:
    global _COUNTRIES
    if _COUNTRIES is None:
        with open(os.path.join(DATA_DIR, "countries.json"), encoding="utf-8") as f: _COUNTRIES = json.load(f)
    return _COUNTRIES
def region_words(city: str) -> list:
    global _INDEX
    if _INDEX is None: _INDEX = _build_index()
    words = set()
    for c in city.split(): words.update(_INDEX.get(c, {c}))
    return [w for w in words if len(w) >= 2]
def is_overseas(city: str) -> bool:
    """city 是否命中海外国家/城市词表（用于自动启用免 key 国际源）。"""
    cdata = _load_countries()
    for c in city.split():
        if c in cdata or any(c in info["cities"] for info in cdata.values()): return True
    return False
INFO_RE = re.compile(r"工资待遇|就业前景|如何入行|怎么样|薪资待遇|工资多少|工资高吗|" r"(多少钱|什么水平|行情|趋势|新闻|资讯|百科|怎么样\?|盘点|一览|指南)")
CLOSED_RE = re.compile(r"职位已关闭|已下线|已停招|招聘已结束|暂停招聘|已下架|停止招聘")
def judge(item: dict, words: list) -> tuple:
    """返回 (level, reason)。words 为空时全部 L1（无地区约束）。"""
    if not words: return 1, "无地区约束"
    url = item.get("url", ""); title = (item.get("title", "") or "").lower(); snippet = (item.get("snippet", "") or "").lower(); words = [w.lower() for w in words]; is_gov = bool(GOV_RE.search(url)); tl = any(w in title for w in words)
    sh = any(w in snippet[:120] for w in words)
    st = any(w in snippet[120:] for w in words)
    if tl: return 1, "标题命中"
    if sh: return 2, "摘要头部命中"
    if st and not is_gov: return 3, "摘要尾部命中"
    if is_gov: return 2, "政府源"
    return 0, "未命中"
_DATE_RE = re.compile(r"(20\d{2})[-年./](\d{1,2})[-月./](\d{1,2})")
def extract_date(item: dict) -> str:
    """从 date 字段 / snippet 提取 YYYY-MM-DD；无则空串。"""
    for key in ("date", "publishedDate", "published_date", "publication_date", "created_at", "dateLastCrawled", "datePublished"):
        v = item.get(key); m = _DATE_RE.search(str(v or ""))
        if m: return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = _DATE_RE.search((item.get("snippet") or "")[:200])
    if m: return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ""
def is_stale(dstr: str) -> bool:
    if not dstr: return False
    try:
        d = date.fromisoformat(dstr); return (date.today() - d).days > STALE_DAYS
    except ValueError:
        return False
_SALARY_RE = re.compile(
    r"\d+(?:\.\d+)?\s*[-~至到]\s*\d+(?:\.\d+)?\s*(?:[kK万]|元)"  # 区间优先
    r"|\d+(?:\.\d+)?\s*[kK万]"
    r"|\d{4,6}\s*元"
    r"|\d+\s*[-~至到]\s*\d+\s*元")
_EDU_RE = re.compile(r"(硕士|博士|本科|大专|中专|高中|初中|学历不限)")
_EXP_RE = re.compile(r"(经验不限|应届生|\d+\s*[-~至到]\s*\d+\s*年|\d+\s*年(?:以上|及)?经验|\d+\s*年经验)")
_COMPANY_RE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9（）()]+?(?:股份有限公司|有限责任公司|有限公司|集团|股份|科技|电子|" r"精密|机械|实业|咨询|事务所|工作室|医院|学校|大学|研究院|中心|厂|科技股份|半导体))")
def parse_fields(item: dict) -> dict:
    """从 title + snippet 提取结构化字段（详情页不可达时的零成本方案）。"""
    hay = (item.get("title") or "") + " " + (item.get("snippet") or "")[:300]
    fields = {}; m = _SALARY_RE.search(hay)
    if m: fields["salary"] = m.group(0).strip()
    m = _EDU_RE.search(hay)
    if m: fields["education"] = m.group(1)
    m = _EXP_RE.search(hay)
    if m: fields["experience"] = m.group(1).strip()
    m = _COMPANY_RE.search(item.get("title") or "")
    if m: fields["company"] = m.group(1).strip()
    return fields
_FP_SALARY = re.compile(r"\d+(?:\.\d+)?\s*[kK万元¥￥]|\d{4,6}\s*元|\d+\s*[-~至到]\s*\d+\s*(?:[kK万元¥￥]|元)")
_FP_SPACE = re.compile(r"\s+")
def fingerprint(item: dict) -> str:
    """规范化标题（去薪资/空白/平台标注）+ 公司名 → 指纹。"""
    t = item.get("title") or ""; t = _FP_SALARY.sub("", t); t = _FP_SPACE.sub("", t)
    t = re.sub(r"[/／]月", "", t)  # 去「9000-14000元/月」残留
    t = re.sub(r"【[^】]*】|「[^」]*」", "", t)  # 去平台标注
    company = item.get("company") or item.get("fields", {}).get("company", "") or ""; return f"{t}|{company}"
JOBS_DIR = os.path.join(DATA_DIR, "jobs")
def _selected_domains(platforms: str) -> Optional[list]:
    if not platforms: return None
    wanted = {p.strip() for p in platforms.split(",")}
    domains = [d for d, _ in PLATFORMS if d.split(".")[0] in wanted]
    if not domains: raise ValueError("未识别的平台，可用: zhipin,liepin,zhaopin,51job,597,jrzp")
    return domains
def snapshot_path(query: str, city: str, platforms: str = "") -> str:
    import hashlib
    key = f"{query}|{city}"
    domains = _selected_domains(platforms)
    if domains: key += "|" + ",".join(domains)
    h = hashlib.md5(key.encode()).hexdigest()[:12]
    return os.path.join(JOBS_DIR, f"{h}.json")
def load_snapshot(path: str) -> Optional[dict]:
    if not os.path.exists(path): return None
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception:
        return None
def save_snapshot(path: str, payload: dict) -> None:
    """写快照（原子写走 argo_paths 唯一来源）。"""
    os.makedirs(JOBS_DIR, exist_ok=True)
    import argo_paths
    argo_paths.atomic_write_json(Path(path), payload, indent=1)
def _post(url: str, body: dict, headers: Optional[dict] = None, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json", **(headers or {})})
    with open_url(req, timeout=timeout) as r: return json.loads(r.read().decode("utf-8"))
def _get(url: str, timeout: int = 20) -> dict:
    body, _ = http_get(url, {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}, timeout=timeout)
    return json.loads(body.decode("utf-8"))
def _norm(item: dict, domains: Optional[list] = None) -> Optional[dict]:
    url = item.get("url", "")
    # 限定平台时按职位链接的主机名判断，直连源也不能跳过筛选。
    if domains:
        try:
            parsed = urlsplit(url or "")
            host = (parsed.hostname or "").rstrip(".")
        except ValueError:
            return None
        if parsed.scheme not in ("http", "https"): return None
        for domain in domains:
            if host == domain or host.endswith("." + domain):
                return {**item, "platform": ALL_LABELS[domain], "date": extract_date(item)}
        return None
    if item.get("trusted"): item["platform"] = item.get("_platform") or "直连源"; item["date"] = extract_date(item); return item
    platform = ""
    url_l = url.lower()  # 域名大小写不敏感（remoteOK.com 实测）
    for d, label in ALL_LABELS.items():
        if d in url_l: platform = label; break
    if not platform:
        for d, label in FREE_DOMAINS:
            if d in url_l: platform = label; break
    if not platform and not GOV_RE.search(url_l):
        return None  # 非白名单 URL：剔除
    if not platform: platform = GOV_LABEL
    item["platform"] = platform; item["date"] = extract_date(item); return item
def _search_exa(q: str, n: int, *, domains: Optional[list] = None) -> list:
    d = _post("https://api.exa.ai/search", {"query": q, "includeDomains": domains or DOMAINS, "numResults": n * 3, "type": "auto"}, {"x-api-key": get_env(["ARGO_EXA_API_KEY", "EXA_API_KEY"])})
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("text") or "")[:200], "date": r.get("publishedDate", "")} for r in d.get("results", [])]
def _search_tavily(q: str, n: int, *, domains: Optional[list] = None) -> list:
    d = _post("https://api.tavily.com/search", {"api_key": get_env(["ARGO_TAVILY_API_KEY", "TAVILY_API_KEY"]), "query": q, "include_domains": domains or DOMAINS, "max_results": n * 3, "search_depth": "basic", "days": 90})
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("content") or "")[:200], "date": ""} for r in d.get("results", [])]
def _search_byted(q: str, n: int, *, domains: Optional[list] = None) -> list:
    out = []; token = get_env(["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"])
    for domain in domains or [d for d, _ in PLATFORMS]:
        try:
            d = _post("https://open.feedcoopapi.com/search_api/web_search", {"Query": f"site:{domain} {q}", "Count": n, "SearchType": "web"}, {"Authorization": f"Bearer {token}"})
        except Exception:
            continue  # 单平台失败不拖累整体
        if not d or not isinstance(d, dict):
            continue  # 上游结构异常（实测 None）防御
        for r in (d.get("Result") or {}).get("WebResults", [])[:n] or []: out.append({"title": r.get("Title", ""), "url": r.get("Url", ""), "snippet": r.get("Snippet", ""), "date": ""})
    return out
def _search_bocha(q: str, n: int) -> list:
    token = get_env(["ARGO_BOCHA_API_KEY", "BOCHA_API_KEY"])
    d = _post("https://api.bochaai.com/v1/web-search", {"query": q, "summary": True, "freshness": "oneYear", "count": min(n * 3, 50)}, {"Authorization": f"Bearer {token}"})
    pages = (d.get("data") or {}).get("webPages") or {}
    return [{"title": i.get("name", "") or i.get("title", ""), "url": i.get("url", ""), "snippet": (i.get("summary") or i.get("snippet") or "")[:200], "date": i.get("datePublished", "") or i.get("dateLastCrawled", "")} for i in (pages.get("value") or [])]
def _search_octen(q: str, n: int) -> list:
    d = _post("https://api.octen.ai/search", {"query": q, "count": min(n * 3, 10), "topic": "general", "safesearch": "off", "highlight": {"enable": True, "max_tokens": 512}, "full_content": {"enable": False}, "include_images": False}, {"X-Api-Key": get_env(["ARGO_OCTEN_API_KEY", "OCTEN_API_KEY"])})
    items = (d.get("data") or {}).get("results") or []
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("highlight") or "")[:200], "date": ""} for r in items]
GREENHOUSE_BOARDS = ["asana", "stripe", "airbnb", "reddit", "shopify", "duolingo", "figma", "cloudflare", "datadog", "mongodb", "notion", "instacart", "pinterest", "doordash", "pagerduty", "box", "adobe", "godaddy", "docusign", "dropbox"]
ASHBY_BOARDS = ["notion", "openai", "figma", "linear", "vercel", "airtable", "plaid", "ramp", "rippling", "paddle", "perplexity", "midjourney"]
def _search_remotive(q: str, n: int) -> list:
    d = _get(f"https://remotive.com/api/remote-jobs?limit={n * 3}&search={quote(q)}")
    return [{"title": j.get("title", ""), "url": j.get("url", ""), "snippet": (j.get("candidate_required_location", "") or "")[:200], "location": j.get("candidate_required_location", ""), "date": j.get("publication_date", "")} for j in d.get("jobs", [])]
def _search_himalayas(q: str, n: int) -> list:
    d = _get(f"https://himalayas.app/jobs/api?limit={n * 3}&query={quote(q)}")
    return [{"title": j.get("title", ""), "url": j.get("url", ""), "snippet": (j.get("excerpt") or "")[:200], "location": j.get("location", "") or j.get("country", ""), "date": ""} for j in d.get("jobs", [])]
def _search_jobicy(q: str, n: int) -> list:
    d = _get(f"https://jobicy.com/api/v2/remote-jobs?count={n * 3}&tag={quote(q)}")
    return [{"title": j.get("jobTitle", ""), "url": j.get("url", ""), "snippet": (j.get("jobGeo", "") or "")[:200], "location": j.get("jobGeo", ""), "date": ""} for j in d.get("jobs", [])]
def _search_arbeitnow(q: str, n: int) -> list:
    d = _get(f"https://www.arbeitnow.com/api/job-board-api?search={quote(q)}")
    return [{"title": j.get("title", ""), "url": j.get("url", ""), "snippet": (j.get("location", "") or "")[:200], "location": j.get("location", ""), "date": j.get("created_at", "")} for j in d.get("data", [])[:n * 3]]
def _search_greenhouse(q: str, n: int) -> list:
    out, lock = [], threading.Lock(); ql = q.lower(); qw = [w.lower() for w in ql.split()]
    def _one(board: str):
        try:
            d = _get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?per_page=30&content=true", timeout=8)
        except Exception:
            return
        for j in d.get("jobs", []):
            loc = ""; lo = j.get("location") or {}
            if isinstance(lo, dict): loc = lo.get("name", "")
            elif isinstance(lo, str): loc = lo
            hay = (j.get("title", "") + " " + loc).lower()
            if ql in hay or any(w in hay for w in qw):
                with lock: out.append({"title": j.get("title", ""), "url": j.get("absolute_url", ""), "snippet": loc[:200], "location": loc, "date": ""})
    threads = [threading.Thread(target=_one, args=(b,)) for b in GREENHOUSE_BOARDS]
    for t in threads: t.start()
    for t in threads: t.join(timeout=12)
    return out[: n * 3]
def _search_ashby(q: str, n: int) -> list:
    out, lock = [], threading.Lock(); ql = q.lower(); qw = [w.lower() for w in ql.split()]
    def _one(board: str):
        try:
            d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true", timeout=8)
        except Exception:
            return
        for j in d.get("jobs", []) or []:
            loc = j.get("location") or ""; hay = (j.get("title", "") + " " + str(loc)).lower()
            if ql in hay or any(w in hay for w in qw):
                with lock: out.append({"title": j.get("title", ""), "url": j.get("jobUrl", "") or j.get("applyUrl", ""), "snippet": f"{loc} | {'远程' if j.get('isRemote') else '坐班'} | {j.get('employmentType', '')}"[:200], "location": str(loc), "date": (j.get("publishedAt") or "")[:10]})
    threads = [threading.Thread(target=_one, args=(b,)) for b in ASHBY_BOARDS]
    for t in threads: t.start()
    for t in threads: t.join(timeout=12)
    return out[: n * 3]
LEVER_BOARDS = ["kraken", "outreach"]
def _ts2date(v) -> str:
    try:
        return datetime.fromtimestamp(int(v), timezone.utc).date().isoformat()
    except Exception:
        return str(v or "")[:10]
def _search_lever(q: str, n: int) -> list:
    out, lock = [], threading.Lock(); ql = q.lower(); qw = [w.lower() for w in ql.split()]
    def _one(board: str):
        try:
            d = _get(f"https://api.lever.co/v0/postings/{board}?mode=json", timeout=6)
        except Exception:
            return
        for j in d:
            cats = j.get("categories") or {}; loc = cats.get("location", "") if isinstance(cats, dict) else ""; hay = ((j.get("text") or "") + " " + str(loc)).lower()
            if ql in hay or any(w in hay for w in qw):
                with lock: out.append({"title": j.get("text", ""), "url": j.get("hostedUrl", ""), "snippet": str(loc)[:200], "location": str(loc), "date": _ts2date(j.get("createdAt"))})
    threads = [threading.Thread(target=_one, args=(b,)) for b in LEVER_BOARDS]
    for t in threads: t.start()
    for t in threads: t.join(timeout=12)
    return out[: n * 3]
def _search_remoteok(q: str, n: int) -> list:
    d = _get("https://remoteok.com/api", timeout=15)
    out = []; ql = q.lower(); qw = [w.lower() for w in ql.split()]
    for j in d[1:]:  # 首元素为公告信息
        loc = j.get("location") or ""; hay = ((j.get("position") or "") + " " + j.get("company", "") + " " + str(loc)).lower()
        if ql in hay or any(w in hay for w in qw): out.append({"title": f"{j.get('position', '')} @ {j.get('company', '')}"[:120], "url": j.get("url") or j.get("apply_url") or "", "snippet": f"{loc} | {j.get('tags', '')}"[:200], "location": str(loc), "date": (j.get("date") or "")[:10]})
        if len(out) >= n * 3: break
    return out
_SIMPLIFY_MONTH = re.compile(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2}),?\s*(\d{4})")
_SIMPLIFY_REL = re.compile(r"^(\d+)d$")
def _simplify_date(s: str) -> str:
    s = (s or "").strip(); m = _SIMPLIFY_MONTH.search(s)
    if m:
        months = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6, "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
        return f"{m.group(3)}-{months[m.group(1)[:3]]:02d}-{int(m.group(2)):02d}"
    m = _SIMPLIFY_REL.match(s)
    if m: return (date.today() - timedelta(days=int(m.group(1)))).isoformat()
    return ""
_SIMPLIFY_TR = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_SIMPLIFY_TD = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_SIMPLIFY_TAG = re.compile(r"<[^>]+>")
_SIMPLIFY_HREF = re.compile(r'<a[^>]+href="(https?://[^"]+)"')
def _simplify_row(tds: list) -> Optional[dict]:
    if len(tds) < 5: return None
    cells = []
    for td in tds:
        txt = _SIMPLIFY_TAG.sub(" ", td)
        import html as _html
        cells.append(_html.unescape(txt).strip())
    if not any(cells) or all(set(c) <= set("-: ") for c in cells): return None
    company, role, loc = cells[0], cells[1], cells[2]
    if not company or not role: return None
    a = _SIMPLIFY_HREF.search(tds[3]) or _SIMPLIFY_HREF.search(tds[1])
    return {"company": company, "role": role, "loc": loc, "url": a.group(1) if a else "", "date": _simplify_date(cells[4])}
def _search_simplify(q: str, n: int) -> list:
    req = urllib.request.Request("https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/README.md", headers={"User-Agent": "Mozilla/5.0"})
    with open_url(req, timeout=30) as r:
        chunks, total = [], 0
        while total < 4_000_000:  # 分块读，防服务器断流（IncompleteRead）
            try:
                b = r.read(262144)
            except Exception:
                break
            if not b: break
            chunks.append(b); total += len(b)
        text = b"".join(chunks).decode("utf-8", "ignore")
    out = []; ql = q.lower(); qw = [w.lower() for w in ql.split()]
    for tr in _SIMPLIFY_TR.findall(text):
        row = _simplify_row(_SIMPLIFY_TD.findall(tr))
        if not row: continue
        hay = (row["company"] + " " + row["role"] + " " + row["loc"]).lower()
        if ql not in hay and not any(w in hay for w in qw): continue
        out.append({"title": f"{row['role']} @ {row['company']}"[:120], "url": row["url"], "snippet": row["loc"][:200], "location": row["loc"], "date": row["date"], "trusted": True, "_platform": "SimplifyJobs"})
        if len(out) >= n * 3: break
    return out
def _search_jobspy(q: str, n: int) -> list:
    try:
        from jobspy import scrape_jobs
    except ImportError:
        raise RuntimeError("jobspy 未安装或不可用。真包需 Python 3.10+ 且从 GitHub 安装：\n" "  pip3 install --user 'git+https://github.com/speedyapply/JobSpy.git'\n" "警告：PyPI 的 jobspy（redis 工具）是假包，勿装。")
    out = []
    for site in ("linkedin", "indeed", "ziprecruiter"):
        try:
            kw = dict(search_term=q, results_wanted=max(n, 5), hours_old=168)
            try:
                df = scrape_jobs(site_name=[site], **kw)
            except TypeError:
                df = scrape_jobs(site=[site], **kw)
        except Exception:
            continue
        for _, r in df.iterrows(): out.append({"title": str(r.get("title") or "")[:120], "url": str(r.get("job_url") or ""), "snippet": str(r.get("description") or "")[:200], "location": str(r.get("location") or ""), "date": str(r.get("date_posted") or "")[:10], "trusted": True, "_platform": f"JobSpy-{site}"})
    if not out: raise RuntimeError("jobspy 抓取失败（反爬或网络），可重试或换 --engine free")
    return out
_MCPJ = {"proc": None, "id": 0}
from argo_paths import platform_cache_default  # noqa: E402
def _mcpjobs_dir() -> str:
    patched = globals().get("MCPJOBS_DIR")
    if patched is not None: return patched
    return os.environ.get("ARGO_MCPJOBS_DIR") or str(platform_cache_default() / "argo-mcpjobs")
def _mcpjobs_entry() -> str: return os.path.join(_mcpjobs_dir(), "node_modules", "mcp-jobs", "dist", "mcp.js")
def __getattr__(name: str):
    """`MCPJOBS_DIR`/`MCPJOBS_ENTRY` 按当前 ARGO_MCPJOBS_DIR 解析（PEP 562）。"""
    if name == "MCPJOBS_DIR": return _mcpjobs_dir()
    if name == "MCPJOBS_ENTRY": return _mcpjobs_entry()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
def _mcpjobs_send(method: str, params: dict, timeout: int = 60) -> dict:
    p = _MCPJ["proc"]; _MCPJ["id"] += 1; req_id = _MCPJ["id"]
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
    p.stdin.flush(); deadline = time.time() + timeout
    while time.time() < deadline:
        line = p.stdout.readline()
        if not line: raise RuntimeError("mcp-jobs 进程已退出")
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("id") == req_id: return d
    raise RuntimeError(f"mcp-jobs 响应超时（{method}）")
def _mcpjobs_ensure() -> bool:
    if _MCPJ["proc"] and _MCPJ["proc"].poll() is None: return True
    try:
        entry = _mcpjobs_entry()
        if not os.path.exists(entry):
            r = subprocess.run(
                ["npm", "install", "--prefix", _mcpjobs_dir(), "--no-audit", "--no-fund", "mcp-jobs"], capture_output=True, text=True, timeout=240,
                encoding="utf-8", errors="replace")  # Windows GBK 控制台读 stderr 需显式 UTF-8
            if r.returncode != 0: raise RuntimeError(f"npm install mcp-jobs 失败：{(r.stderr or r.stdout)[:120]}")
        p = subprocess.Popen(["node", entry],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, bufsize=1,
                             encoding="utf-8", errors="replace")  # node JSON-RPC 恒 UTF-8，Windows 默认 GBK 会对不上
        _MCPJ["proc"] = p
        _mcpjobs_send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "argo", "version": "2.7.3"}}, timeout=30)
        _mcpjobs_send("notifications/initialized", {}, timeout=10); return True
    except Exception as e:
        _MCPJ["proc"] = None; raise RuntimeError(f"mcp-jobs 启动失败（需 node/npm）：{e}")
def _search_mcpjobs(q: str, n: int) -> list:
    if not _mcpjobs_ensure(): raise RuntimeError("mcp-jobs 不可用")
    parts = q.split()
    if len(parts) > 1: city, q = parts[-1], " ".join(parts[:-1])
    d = _mcpjobs_send("tools/call", {"name": "mcp_search_job", "arguments": {"keyword": q, "city": city}}, timeout=60)
    texts = []
    for c in (d.get("result") or {}).get("content") or []:
        if c.get("type") == "text": texts.append(c.get("text", ""))
    out = []
    for t in texts:
        try:
            data = json.loads(t)
        except ValueError:
            continue
        if isinstance(data, dict):
            items = data.get("jobs") or data.get("results") or []
            if isinstance(items, dict): items = [items]
        elif isinstance(data, list): items = data
        else:
            continue
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict): continue
            url = (it.get("url") or it.get("link") or it.get("职位链接") or it.get("job_url") or "")
            title = (it.get("title") or it.get("职位名称") or it.get("name") or "")[:120]
            if not title: continue
            loc = (it.get("location") or it.get("工作地点") or it.get("city") or ""); sal = (it.get("salary") or it.get("薪资") or "")
            out.append({"title": title, "url": url, "snippet": f"{loc} {sal}".strip()[:200], "location": str(loc), "date": "", "trusted": True, "_platform": "mcp-jobs"})
    if not out: raise RuntimeError("mcp-jobs 无结果（爬虫源可能被反爬拦截）")
    return out
BACKENDS = {"exa": _search_exa, "tavily": _search_tavily, "byted": _search_byted, "bocha": _search_bocha, "octen": _search_octen}
FREE_BACKENDS = {"remotive": _search_remotive, "himalayas": _search_himalayas, "jobicy": _search_jobicy, "arbeitnow": _search_arbeitnow, "greenhouse": _search_greenhouse, "ashby": _search_ashby, "lever": _search_lever, "remoteok": _search_remoteok}
SLOW_BACKENDS = {"simplify": _search_simplify, "jobspy": _search_jobspy, "mcpjobs": _search_mcpjobs}
ALL_BACKENDS = dict(BACKENDS, **FREE_BACKENDS, **SLOW_BACKENDS)
DEFAULT_ENGINES = ["exa", "tavily", "byted", "bocha", "octen"]
def _backend_down(name: str) -> bool:
    try:
        from quota import get_quota_manager
        if get_quota_manager().is_hard_down(name): return True
    except Exception:
        pass
    try:
        from circuit_breaker import get_breaker
        st = get_breaker().status(name)
    except Exception:
        return False
    state = st.get("state")
    if state == engine_states.BREAKER_DISABLED: return True
    return (state == engine_states.BREAKER_OPEN and int(st.get("cooldown_remain") or 0) > 0)
def _is_quota_exhausted(exc: Exception) -> bool:
    try:
        from cache_guard import _QUOTA_ERROR_KEYWORDS
    except ImportError:
        return False
    text = str(exc).lower(); return any(k in text for k in _QUOTA_ERROR_KEYWORDS)
def _mark_source_down(name: str, detail: str) -> None:
    try:
        from quota import get_quota_manager
        get_quota_manager().mark_remote_exhausted(name, reason=detail[:160], category="quota_exhausted")
    except Exception:
        pass
def _fetch_detail(url: str, timeout: int = 10) -> Optional[dict]:
    try:
        from fetch_v3 import fetch_v3
        r = fetch_v3(url, max_chars=3000, timeout=timeout, use_browser_fallback=False)
        if not r or not r.get("success"): return None
        content = (r.get("content") or "")[:3000]
        fields = {}; m = _SALARY_RE.search(content)
        if m: fields["salary"] = m.group(0).strip()
        m = _EDU_RE.search(content)
        if m: fields["education"] = m.group(1)
        m = _EXP_RE.search(content)
        if m: fields["experience"] = m.group(1).strip()
        m = _COMPANY_RE.search((r.get("title") or "") + content[:500])
        if m: fields["company"] = m.group(1).strip()
        return fields if fields else None
    except Exception:
        return None
def sort_jobs(items: list[dict]) -> list[dict]:
    """岗位排序（唯一来源）：级别 L1 > L2 > L3 > 0 为主键（稳定排序先按"""
    out = list(items)
    out.sort(key=lambda r: r.get("date", ""), reverse=True)
    out.sort(key=lambda r: (r.get("hit_level", 0), r.get("stale", False)))
    return out
def search(query: str, city: str = "", num: int = 5, engine: str = "all", platforms: str = "", loose: bool = False, fetch_n: int = 0) -> dict:
    """聚合搜索主链（CLI 与 MCP 共用）。"""
    domains = _selected_domains(platforms)
    engines = []
    if engine == "all":
        engines = list(DEFAULT_ENGINES)
        if not domains and is_overseas(city):
            engines += list(FREE_BACKENDS)  # 海外自动启用免 key 源
    elif engine == "free": engines = list(FREE_BACKENDS)
    else:
        engines = [engine]
    full_query = f"{query} {city}".strip(); words = region_words(city) if city else []; results, errors = [], []
    skipped: list[str] = []
    def run(name: str):
        if _backend_down(name): skipped.append(name); return
        try:
            fn = ALL_BACKENDS[name]
            kwargs = {"domains": domains} if domains and name in ("exa", "tavily", "byted") else {}
            for r in fn(full_query, num, **kwargs): r["backend"] = name; results.append(r)
        except Exception as e:
            if _is_quota_exhausted(e): _mark_source_down(name, str(e)); return
            errors.append(f"{name}: {e}")
    threads = [threading.Thread(target=run, args=(e,)) for e in engines]
    for t in threads: t.start()
    for t in threads: t.join(timeout=12)
    kept, dropped_url, dropped_region = [], 0, 0
    for r in results:
        nr = _norm(r, domains)
        if nr is None:
            dropped_url += 1  # 非白名单 URL 剔除（修复 byted site: 混入）
            continue
        level, reason = judge(nr, words); nr["hit_level"] = level; nr["hit_reason"] = reason; nr["stale"] = is_stale(nr["date"])
        nr["fields"] = parse_fields(nr)  # snippet 级结构化（零成本）
        nr["fingerprint"] = fingerprint(nr)
        if level == 0: dropped_region += 1
        kept.append(nr)
    strict = bool(words) and not loose
    if strict: kept = [r for r in kept if r["hit_level"] in (1, 2)]; kept = [r for r in kept if not INFO_RE.search(r["title"])]; kept = [r for r in kept if not CLOSED_RE.search(r.get("snippet", ""))]
    if fetch_n > 0:
        fetched = 0
        for r in sorted(kept, key=lambda x: (x["hit_level"], x.get("date", "")), reverse=True):
            if fetched >= fetch_n: break
            if r["hit_level"] != 1: continue
            detail = _fetch_detail(r["url"])
            if detail: r["fields"].update(detail)
            fetched += 1
    seen_fp = {}
    for r in kept:
        fp = r.get("fingerprint") or r["url"]; prev = seen_fp.get(fp)
        if prev is None: seen_fp[fp] = r; continue
        if (r["hit_level"], r.get("date", "")) > (prev["hit_level"], prev.get("date", "")): seen_fp[fp] = r
    unique = list(seen_fp.values()); unique = sort_jobs(unique)
    return {"query": full_query, "backends": engines, "total": len(unique), "dropped_url": dropped_url, "dropped_region": dropped_region, "strict": strict, "errors": errors, "skipped": skipped, "results": unique}
def main():
    ap = argparse.ArgumentParser(description="求职岗位搜索：职位 + 地区 → 该地区在招岗位"); ap.add_argument("query", help="职位关键词，如：工艺工程师、会计、电工"); ap.add_argument("--city", default="", help="地区：任意省/市/县（四川、成都、昆山…）或海外国家/城市" "（新加坡、东京、Sydney…），多个用空格分隔")
    ap.add_argument("-n", "--num", type=int, default=5, help="每后端条数")
    ap.add_argument("--engine", default="all", choices=["all", "free"] + sorted(ALL_BACKENDS), help="搜索后端：all = exa+tavily+byted+bocha+octen" "（海外城市自动加 free 免 key 源）；free = 仅免 key 国际源")
    ap.add_argument("--platforms", default="", help="逗号分隔平台: zhipin,liepin,zhaopin,51job,597,jrzp")
    ap.add_argument("--loose", action="store_true", help="宽松：异地岗位也保留（命中置顶）；默认严格过滤"); ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--fetch", type=int, default=0, metavar="N", help="对前 N 条 L1 结果抓详情页补全结构化字段（默认 0 不抓，" "仅用 snippet 提取）"); ap.add_argument("--watch", action="store_true", help="增量监控：存快照至 data/jobs/，二次运行对比输出新上线/已下架"); args = ap.parse_args()
    try:
        out = search(args.query, city=args.city, num=args.num, engine=args.engine, platforms=args.platforms, loose=args.loose, fetch_n=args.fetch)
    except ValueError as e:
        sys.exit(str(e))
    query = out["query"]; engines = out["backends"]; unique = out["results"]; strict = out["strict"]; new_jobs, gone_jobs = [], []
    if args.watch:
        path = snapshot_path(args.query, args.city, args.platforms); old = load_snapshot(path)
        old_keys = {j["fingerprint"]: j for j in (old or {}).get("jobs", [])}
        new_keys = {j["fingerprint"]: j for j in unique}
        new_jobs = [j for fp, j in new_keys.items() if fp not in old_keys]; gone_jobs = [j for fp, j in old_keys.items() if fp not in new_keys]
        save_snapshot(path, {"query": args.query, "city": args.city, "saved_at": date.today().isoformat(), "jobs": [{"fingerprint": j["fingerprint"], "title": j["title"], "url": j["url"], "platform": j["platform"], "date": j.get("date", "")} for j in unique]})
        print(f"\n── 增量对比（{path}）──")
        if old is None: print(f"基线建立：{len(unique)} 条岗位已存快照，下次运行输出变化")
        else:
            print(f"新上线 {len(new_jobs)} 条 / 已下架 {len(gone_jobs)} 条（共 {len(unique)} 条在架）")
            for j in new_jobs[:10]: print(f"  ＋[{j['platform']}] {j['title'][:48]}")
            for j in gone_jobs[:10]: print(f"  －[{j['platform']}] {j['title'][:48]}")
            if len(new_jobs) > 10 or len(gone_jobs) > 10: print(f"  … 其余变化请查看快照 {path}")
    if args.json:
        if args.watch: out["watch"] = {"new": len(new_jobs), "gone": len(gone_jobs)}
        print(dumps(out))
    else:
        mode = "严格" if strict else "宽松" if args.loose else "全部"
        print(f"查询: {query} | 后端: {','.join(engines)} | {mode} | {len(unique)} 条")
        marks = {1: "●", 2: "◐", 3: "○"}
        for r in unique:
            stale = " [过期]" if r.get("stale") else ""; mark = marks.get(r.get("hit_level", 0), "○"); f = r.get("fields", {}); extra = " | ".join(x for x in (f.get("salary"), f.get("education"), f.get("experience")) if x)
            print(f"{mark}[{r['platform']}]{stale} {r['title'][:48]}" + (f" {extra}" if extra else ""))
            print(f"  {r['url'][:88]}")
if __name__ == "__main__": main()
