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
from effect_policy import EffectDenied  # 策略拒绝不可吞（BaseException，须在调度层冒泡）
PLATFORMS = [("zhipin.com", "BOSS直聘"), ("liepin.com", "猎聘"), ("zhaopin.com", "智联招聘"), ("51job.com", "前程无忧"), ("597.com", "597直聘"), ("jrzp.com", "今日招聘")]
EXTRA = [("jobcn.com", "卓博人才网"), ("yupao.com", "鱼泡直聘"), ("chinahr.com", "中华英才网"), ("job5156.com", "智通人才网"), ("58.com", "58同城"), ("iguopin.com", "国聘"), ("ncss.cn", "新职业24365"), ("91job.org.cn", "校园就业联盟"), ("yingjiesheng.com", "应届生求职网"), ("bysjy.com.cn", "北京高校毕业生就业信息网"), ("jobsdb.com", "JobsDB"), ("jobstreet.com", "JobStreet"), ("hrss.suzhou.gov.cn", "苏州人社局"), ("81rc.81.cn", "军队人才网"), ("gaoxiaojob.com", "高校人才网"), ("jybzp.chsi.com.cn", "教育部直属单位公招"), ("mohrss.gov.cn", "人社部事业单位招聘")]
DOMAINS = [d for d, _ in PLATFORMS] + [d for d, _ in EXTRA]
ALL_LABELS = dict(PLATFORMS + EXTRA)
FREE_DOMAINS = [("remotive.com", "Remotive"), ("remote.co", "Remote.co"), ("himalayas.app", "Himalayas"), ("jobicy.com", "Jobicy"), ("arbeitnow.com", "Arbeitnow"), ("boards-api.greenhouse.io", "Greenhouse"), ("boards.greenhouse.io", "Greenhouse"), ("jobs.ashbyhq.com", "Ashby"), ("jobs.lever.co", "Lever"), ("api.lever.co", "Lever"), ("remoteok.com", "RemoteOK")]
GLOBAL_JOB_DOMAINS = [("indeed.", "Indeed"), ("seek.co.nz", "Seek NZ"), ("seek.com.au", "Seek AU"), ("linkedin.com/jobs", "LinkedIn"), ("glassdoor.", "Glassdoor"), ("talent.com", "Talent.com"), ("jooble.org", "Jooble"), ("adzuna.", "Adzuna"), ("monster.", "Monster"), ("ziprecruiter.com", "ZipRecruiter"), ("simplyhired.", "SimplyHired"), ("reed.co.uk", "Reed"), ("totaljobs.com", "Totaljobs"), ("stepstone.", "StepStone"), ("naukri.com", "Naukri"), ("jobbank.gc.ca", "JobBank CA"), ("usajobs.gov", "USAJOBS"), ("myworkdayjobs.com", "Workday"), ("smartrecruiters.com", "SmartRecruiters"), ("icims.com", "iCIMS"), ("workable.com", "Workable"), ("breezy.hr", "Breezy"), ("recruitee.com", "Recruitee"), ("zhaodagong.com", "招大工")]
GOV_RE = re.compile(r"(hrss|rsj|rlsbj|srs)\.[\w-]+\.gov\.cn")
GLOBAL_GOV_JOB_RE = re.compile(r"//(?:jobs|careers)\.[^/]+\.(?:govt?\.[a-z]{2}|gov|nhs\.uk)(?:/|$)")
GOV_LABEL = "人社局/政府"
_NON_TECH_RE = re.compile(r"电工|焊工|钳工|木工|瓦工|水电|厨师|保洁|保安|司机|快递|外卖|分拣|普工|操作工|装配工|叉车|车工|铣工|护士|护工|医生|医师|药师|幼师|教师|老师|会计|出纳|收银|导购|前台|文员|客服|服务员|理发|美容|维修|物业|仓管|nurse|electrician|plumber|welder|driver|chef|cook|teacher|accountant|cashier|cleaner|mechanic|carpenter|dentist|pharmacist", re.I)
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "data")
STALE_DAYS = 365  # 距今超过该天数的岗位标记过期
_INDEX = None
_COUNTRIES = None
_CITY_ALIASES_KEYS: frozenset[str] | None = None
_OVERSEAS_ISO2 = frozenset({"UK", "US", "SG", "DE", "FR", "NL", "SE", "NO", "CH", "JP", "KR", "AU", "NZ", "CA", "IE", "EU"})
_MULTIWORD_CITY_PREFIXES = ("new ", "san ", "los ", "las ", "the ", "rio ", "sao ", "são ", "hong ", "kuala ", "ho chi ", "mexico ", "tel ", "abu ", "salt ")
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
    # 中英别名：中文城市/国家 → 英文写法。海外中文城市名查询的英文结果必须靠它过 judge 地区过滤
    try:
        with open(os.path.join(DATA_DIR, "city_aliases.json"), encoding="utf-8") as f: aliases = json.load(f)
    except Exception:
        aliases = {}
    for zh, names in (aliases.get("cities") or {}).items(): idx.setdefault(zh, set()).update(names)
    for zh, names in (aliases.get("countries") or {}).items(): idx.setdefault(zh, set()).update(names)
    return idx
def _load_countries() -> dict:
    global _COUNTRIES
    if _COUNTRIES is None:
        with open(os.path.join(DATA_DIR, "countries.json"), encoding="utf-8") as f: _COUNTRIES = json.load(f)
    return _COUNTRIES
def _load_city_alias_keys() -> frozenset[str]:
    global _CITY_ALIASES_KEYS
    if _CITY_ALIASES_KEYS is None:
        try: aliases = json.loads(Path(DATA_DIR, "city_aliases.json").read_text(encoding="utf-8"))
        except Exception: aliases = {}
        _CITY_ALIASES_KEYS = frozenset((aliases.get("cities") or {}).keys()) | frozenset((aliases.get("countries") or {}).keys())
    return _CITY_ALIASES_KEYS
def region_words(city: str) -> list:
    global _INDEX
    if _INDEX is None: _INDEX = _build_index()
    s = (city or "").strip()
    if not s: return []
    if s in _INDEX: return [w for w in _INDEX[s] if len(w) >= 2]
    if s.isascii() and " " in s:
        low = s.lower()
        for k, v in _INDEX.items():
            if k.lower() == low: return [w for w in v if len(w) >= 2]
        if low.startswith(_MULTIWORD_CITY_PREFIXES) or low.endswith(" city"): return [s]
    words = set()
    for c in s.split(): words.update(_INDEX.get(c, {c}))
    return [w for w in words if len(w) >= 2]
def is_overseas(city: str) -> bool:
    """city 是否命中海外国家/城市词表（含 city_aliases、常见 2 字母国家码及任意纯英文海外小城镇）。"""
    s = (city or "").strip()
    if not s: return False
    cdata = _load_countries(); akeys = _load_city_alias_keys()
    if s in cdata or s in akeys or s.upper() in _OVERSEAS_ISO2: return True
    for c in s.split():
        if c in cdata or c in akeys or c.upper() in _OVERSEAS_ISO2 or any(c in info["cities"] for info in cdata.values()): return True
    return bool(re.search(r"[A-Za-z]{3,}", s)) and not re.search(r"[\u4e00-\u9fa5]", s)
INFO_RE = re.compile(r"工资待遇|就业前景|如何入行|怎么样|薪资待遇|工资多少|工资高吗|" r"(多少钱|什么水平|行情|趋势|新闻|资讯|百科|怎么样\?|盘点|一览|指南)")
CLOSED_RE = re.compile(r"职位已关闭|已下线|已停招|招聘已结束|暂停招聘|已下架|停止招聘")
# 招聘平台 SEO 聚合页 / 公司页 / 城市站首页 / 公告页：不是具体岗位详情，通用搜索源召回后剔除
_JOB_NOISE_URL_RE = re.compile(
    r"wenku\.51job\.com|kaifa\.51job\.com|campus\.51job\.com"
    r"|liepin\.com/city-|liepin\.com/career/|liepin\.com/zp"
    r"|m\.zhaopin\.com/position/|m\.zhipin\.com/(?:zhaopin|companys)/"
    r"|jrzp\.com/?$|jrzp\.com/(?:gaoxiaozhaopin|nView_)"
    r"|jobs\.workable\.com/search|jobs\.apple\.com/[^/]+/search|\.teamtailor\.com/jobs/?$",
    re.I)
def _hit_word(hay: str, w: str) -> bool:
    """地区词命中：ASCII 词按词边界匹配（避免 usa 命中 usage），中文按子串。"""
    if w.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", hay) is not None
    return w in hay
def judge(item: dict, words: list) -> tuple:
    """返回 (level, reason)。words 为空时全部 L1（无地区约束）。"""
    if not words: return 1, "无地区约束"
    url = item.get("url", ""); title = (item.get("title", "") or "").lower(); snippet = (item.get("snippet", "") or "").lower(); words = [w.lower() for w in words]; is_gov = bool(GOV_RE.search(url)); tl = any(_hit_word(title, w) for w in words)
    sh = any(_hit_word(snippet[:120], w) for w in words)
    st = any(_hit_word(snippet[120:], w) for w in words)
    if tl: return 1, "标题命中"
    if item.get("official") and any(_hit_word((item.get("location") or "").lower(), w) for w in words): return 1, "官方地点命中"
    if sh: return 2, "摘要头部命中"
    if st and not is_gov: return 3, "摘要尾部命中"
    if is_gov: return 2, "政府源"
    if item.get("region_scoped"): return 2, "上游地区约束"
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
_EDU_RE = re.compile(r"(硕士|博士|本科|大专|专科|中专|高中|初中|学历不限)")
_EDU_RANK = {"初中": 1, "中专": 2, "高中": 2, "大专": 3, "专科": 3, "本科": 4, "硕士": 5, "博士": 6}
_EXP_RE = re.compile(r"(经验不限|应届生|\d+\s*[-~至到]\s*\d+\s*年|\d+\s*年(?:以上|及)?经验|\d+\s*年经验)")
_COMPANY_RE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9（）()]+?(?:股份有限公司|有限责任公司|有限公司|集团|股份|科技|电子|" r"精密|机械|实业|咨询|事务所|工作室|医院|学校|大学|研究院|中心|厂|科技股份|半导体))")
def edu_compatible(item: dict, edu: str) -> bool:
    """学历硬门槛校验：若岗位最低要求高于求职者学历（且非学历不限）返回 False。"""
    target = _EDU_RANK.get((edu or "").strip())
    if not target: return True
    hay = " ".join(str(x or "") for x in (item.get("title"), item.get("snippet"), (item.get("fields") or {}).get("education")))
    if "学历不限" in hay: return True
    reqs = [_EDU_RANK[m] for m in _EDU_RE.findall(hay) if m in _EDU_RANK]
    return not reqs or min(reqs) <= target
_BROAD_FREE_BACKENDS = frozenset({"remotive", "jobicy", "arbeitnow", "himalayas", "nhs_uk", "sweden_jobtech"})
_OVERSEAS_REMOTE_TECH_BACKENDS = frozenset({"greenhouse", "ashby", "lever", "hn_yc", "remoteok", "remotive", "jobicy", "himalayas", "weworkremotely", "workingnomads", "jobspresso", "wellfound"})
_QUERY_STOPWORDS = frozenset({"engineer", "developer", "manager", "specialist", "senior", "junior", "lead", "staff", "remote", "job", "jobs", "工程师", "招聘", "岗位"})
def _bilingual_query(query: str) -> str:
    """含中文职位词时追加英文译词（如 护士 → 护士 nurse），修复海外中文查询的过滤与排序断层。"""
    q = (query or "").strip()
    if not q or not re.search(r"[\u4e00-\u9fa5]", q): return q
    en = job_general._role_keyword(q)
    return f"{q} {en}".strip() if en and en.lower() not in q.lower() else q
def _query_relevant(item: dict, query: str) -> bool:
    """过滤宽泛国际免费源返回的高噪音无关岗位（短英文词强制词边界匹配，支持中英双语职位词）。"""
    q = _bilingual_query(query)
    tokens = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*|[\u4e00-\u9fa5]{2,}", q)]
    core = [t for t in tokens if t not in _QUERY_STOPWORDS] or tokens
    if not core: return True
    hay = f"{item.get('title') or ''} {item.get('snippet') or ''}".lower()
    for t in core:
        if t.isascii() and len(t) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", hay): return True
        elif t in hay:
            return True
    return False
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
def snapshot_path(query: str, city: str) -> str:
    import hashlib
    h = hashlib.md5(f"{query}|{city}".encode()).hexdigest()[:12]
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
_JSONLD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)
def parse_jsonld_job(html: str) -> dict:
    """通用提取 Schema.org JobPosting（JSON-LD），覆盖全球任意医院/学校/工厂官网招聘页。"""
    if not html: return {}
    def _walk(obj):
        if isinstance(obj, list):
            for x in obj:
                yield from _walk(x)
        elif isinstance(obj, dict):
            t = obj.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(str(x).endswith("JobPosting") for x in types if x):
                yield obj
            if "@graph" in obj:
                yield from _walk(obj["@graph"])
    for raw in _JSONLD_RE.findall(html):
        try:
            data = json.loads(raw.strip())
        except Exception:
            continue
        for jp in _walk(data):
            out = {}
            org = jp.get("hiringOrganization")
            if isinstance(org, dict) and org.get("name"): out["company"] = str(org["name"]).strip()
            elif isinstance(org, str) and org.strip(): out["company"] = org.strip()
            bs = jp.get("baseSalary")
            if isinstance(bs, dict):
                cur = bs.get("currency") or ""
                val = bs.get("value")
                if isinstance(val, dict):
                    lo, hi, v = val.get("minValue"), val.get("maxValue"), val.get("value")
                    unit = val.get("unitText") or ""
                    if lo is not None and hi is not None: out["salary"] = f"{cur}{lo}-{hi}/{unit}".strip("/")
                    elif v is not None: out["salary"] = f"{cur}{v}/{unit}".strip("/")
                elif val is not None: out["salary"] = f"{cur}{val}".strip()
            loc = jp.get("jobLocation")
            if isinstance(loc, list) and loc: loc = loc[0]
            if isinstance(loc, dict):
                addr = loc.get("address")
                if isinstance(addr, dict):
                    parts = [str(addr.get(k)).strip() for k in ("addressLocality", "addressRegion", "addressCountry") if addr.get(k)]
                    if parts: out["location"] = ", ".join(parts)
            if jp.get("validThrough"): out["valid_through"] = str(jp["validThrough"])[:10]
            if jp.get("datePosted"): out["date_posted"] = str(jp["datePosted"])[:10]
            if jp.get("employmentType"):
                et = jp["employmentType"]
                out["employment_type"] = ", ".join(et) if isinstance(et, list) else str(et)
            if out: return out
    return {}
def _norm(item: dict) -> dict:
    url = item.get("url", "")
    if item.get("trusted"): item["platform"] = item.get("_platform") or "直连源"; item["date"] = extract_date(item); return item
    platform = ""
    url_l = url.lower()  # 域名大小写不敏感（remoteOK.com 实测）
    for d, label in ALL_LABELS.items():
        if d in url_l: platform = label; break
    if not platform:
        for d, label in FREE_DOMAINS:
            if d in url_l: platform = label; break
    if not platform:
        for d, label in GLOBAL_JOB_DOMAINS:
            if d in url_l: platform = label; break
    if not platform and (GOV_RE.search(url_l) or GLOBAL_GOV_JOB_RE.search(url_l)):
        platform = GOV_LABEL
    if not platform:
        return None  # 非白名单且非全球主流/政府招聘域：剔除
    item["platform"] = platform; item["date"] = extract_date(item); return item
# 海外查询的宽松白名单：域名/路径含招聘语义且非社交/UGC/博客，即视为岗位页。
# 白名单只覆盖主流全球板，海外本地招聘站（randstad / roberthalf / michaelpage / careercross…）全被误杀。
_OVERSEAS_JOB_URL_RE = re.compile(r"(?:^|[./_-])(?:jobs?|careers?|recruit\w*|hiring|talent|vacanc\w*|employ\w*|positions?|staffing)(?:[./_-]|$)", re.I)
_OVERSEAS_NOISE_HOSTS = ("threads.com", "instagram.com", "facebook.com", "twitter.com", "x.com", "tiktok.com", "reddit.com", "youtube.com", "weibo.com", "xiaohongshu.com", "zhihu.com", "douyin.com", "163.com", "sohu.com", "qq.com", "sina.com")
_OVERSEAS_NOISE_PATH_RE = re.compile(r"(?:^|[./_-])(?:blog|news|article|wiki|baike|datatables)(?:[./_-]|$)|pinterest\.", re.I)
def _is_overseas_noise_url(url: str) -> bool:
    parts = urlsplit(url); host = (parts.hostname or "").lower()
    if any(host == d or host.endswith("." + d) for d in _OVERSEAS_NOISE_HOSTS): return True
    return bool(_OVERSEAS_NOISE_PATH_RE.search(host) or _OVERSEAS_NOISE_PATH_RE.search(parts.path or ""))
def _norm_overseas(item: dict) -> Optional[dict]:
    """海外查询兜底归一：白名单未命中时，按「招聘语义 URL 且非社交/UGC/博客」放行。"""
    url = item.get("url") or ""
    if not url or _is_overseas_noise_url(url):
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not (_OVERSEAS_JOB_URL_RE.search(host) or _OVERSEAS_JOB_URL_RE.search(parts.path or "")):
        return None
    item["platform"] = host or "海外招聘站"; item["date"] = extract_date(item); return item
def _search_exa(q: str, n: int, *, overseas: bool = False) -> list:
    body = {"query": f"{q} jobs" if overseas else q, "numResults": n * 3, "type": "auto", "includeDomains": job_overseas.EMPLOYER_DOMAINS if overseas else DOMAINS}
    if overseas: body["contents"] = {"text": {"maxCharacters": 400}}  # 不取正文则 snippet 为空，地点/薪资无从判断
    d = _post("https://api.exa.ai/search", body, {"x-api-key": get_env(["ARGO_EXA_API_KEY", "EXA_API_KEY"])})
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("text") or "")[:200], "date": r.get("publishedDate", "")} for r in d.get("results", [])]
def _search_tavily(q: str, n: int, *, overseas: bool = False) -> list:
    body = {"api_key": get_env(["ARGO_TAVILY_API_KEY", "TAVILY_API_KEY"]), "query": f"{q} jobs" if overseas else q, "max_results": n * 3, "search_depth": "basic", "days": 90, "include_domains": job_overseas.EMPLOYER_DOMAINS if overseas else DOMAINS}
    d = _post("https://api.tavily.com/search", body)
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("content") or "")[:200], "date": ""} for r in d.get("results", [])]
def _search_byted(q: str, n: int) -> list:
    out = []; token = get_env(["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"])
    for domain, label in PLATFORMS:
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
def _join_threads(threads: list[threading.Thread], budget_s: float = 12.0) -> None:
    """共享总超时预算等待线程，避免多后端超时串行倍增。"""
    deadline = time.monotonic() + budget_s
    for t in threads:
        rem = deadline - time.monotonic()
        if rem > 0: t.join(timeout=rem)
def _run_parallel_collect(items, worker, budget_s: float = 12.0) -> list:
    """并发执行子任务并聚合结果；EffectDenied 必冒泡，普通异常隔离。"""
    out, lock, denied = [], threading.Lock(), []
    def _wrap(item):
        try:
            rows = worker(item) or []
        except EffectDenied as exc:
            with lock: denied.append(exc)
            return
        except Exception:
            return
        if rows:
            with lock: out.extend(rows)
    threads = [threading.Thread(target=_wrap, args=(x,)) for x in items]
    for t in threads: t.start()
    _join_threads(threads, budget_s)
    if denied: raise denied[0]
    return out
def _search_general_free(engine: str, q: str, n: int) -> list:
    """免 key 通用搜索源：按平台白名单逐个 site: 查询（站点约束下推 + 后置过滤）。"""
    from engines import search as engine_search
    from query_operators import filter_results_by_sites
    def _one(domain: str):
        rows = engine_search(q, engine, max(n * 2, 10), 15, operators={"sites": [domain]})
        rows, _ = filter_results_by_sites(rows, [domain])
        return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("snippet") or "")[:200], "date": r.get("published_at") or r.get("date") or ""} for r in rows[: n * 2] if isinstance(r, dict)]
    return _run_parallel_collect([d for d, _ in PLATFORMS], _one)[: n * 6]
def _search_keenable_free(q: str, n: int) -> list: return _search_general_free("keenable_free", q, n)
def _search_firecrawl(q: str, n: int) -> list: return _search_general_free("firecrawl", q, n)
def _search_workable(q: str, n: int) -> list:
    """地区下推给 Workable：角色词与地名拆开，地名转英文别名送 location 参数。"""
    role, cwords = _split_query_city(q)
    place = job_overseas.english_place(q.strip()[len(role):].strip()) if cwords else ""
    return job_general.search_workable(role if place else q, n, location=place)
def _search_jobspresso(q: str, n: int) -> list: return job_general.search_jobspresso(q, n)
def _search_wellfound(q: str, n: int) -> list: return job_general.search_wellfound(q, n)
def _search_chinajob(q: str, n: int) -> list: return job_general.search_chinajob(q, n)
GREENHOUSE_BOARDS = ["asana", "stripe", "airbnb", "reddit", "shopify", "duolingo", "figma", "cloudflare", "datadog", "mongodb", "notion", "instacart", "pinterest", "doordash", "pagerduty", "box", "adobe", "godaddy", "docusign", "dropbox", "anthropic", "databricks", "scaleai", "discord"]
ASHBY_BOARDS = ["notion", "openai", "figma", "linear", "vercel", "airtable", "plaid", "ramp", "rippling", "paddle", "perplexity", "midjourney", "cohere", "elevenlabs"]
def _search_remotive(q: str, n: int) -> list:
    d = _get(f"https://remotive.com/api/remote-jobs?limit={n * 3}&search={quote(q)}")
    return [{"title": j.get("title", ""), "url": j.get("url", ""), "snippet": (j.get("candidate_required_location", "") or "")[:200], "location": j.get("candidate_required_location", ""), "date": j.get("publication_date", "")} for j in d.get("jobs", [])]
def _search_himalayas(q: str, n: int) -> list:
    d = _get(f"https://himalayas.app/jobs/api?limit={n * 3}&query={quote(q)}")
    out = []
    for j in d.get("jobs", []):
        locs = j.get("locationRestrictions") or []
        loc = ", ".join(str(x) for x in locs) if isinstance(locs, list) else str(locs or "")
        out.append({"title": j.get("title", ""), "url": j.get("guid") or j.get("applicationLink") or j.get("url", ""), "snippet": (j.get("excerpt") or "")[:200], "location": loc, "date": _ts2date(j.get("pubDate")) if j.get("pubDate") else "", "trusted": True, "_platform": "Himalayas", "_preset_fields": {**({"company": j.get("companyName")} if j.get("companyName") else {})}})
    return out
def _search_jobicy(q: str, n: int) -> list:
    d = _get(f"https://jobicy.com/api/v2/remote-jobs?count={n * 3}&tag={quote(q)}")
    return [{"title": j.get("jobTitle", ""), "url": j.get("url", ""), "snippet": (j.get("jobGeo", "") or "")[:200], "location": j.get("jobGeo", ""), "date": ""} for j in d.get("jobs", [])]
def _search_arbeitnow(q: str, n: int) -> list:
    d = _get(f"https://www.arbeitnow.com/api/job-board-api?search={quote(q)}")
    return [{"title": j.get("title", ""), "url": j.get("url", ""), "snippet": (j.get("location", "") or "")[:200], "location": j.get("location", ""), "date": j.get("created_at", "")} for j in d.get("data", [])[:n * 3]]
def _search_greenhouse(q: str, n: int) -> list:
    ql = q.lower(); qw = [w.lower() for w in ql.split()]
    def _one(board: str):
        d = _get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?per_page=30&content=true", timeout=8)
        rows = []
        for j in d.get("jobs", []):
            lo = j.get("location") or {}; loc = lo.get("name", "") if isinstance(lo, dict) else (lo if isinstance(lo, str) else "")
            hay = (j.get("title", "") + " " + loc).lower()
            if ql in hay or any(w in hay for w in qw):
                rows.append({"title": j.get("title", ""), "url": j.get("absolute_url", ""), "snippet": loc[:200], "location": loc, "date": "", "trusted": True, "_platform": "Greenhouse"})
        return rows
    return _run_parallel_collect(GREENHOUSE_BOARDS, _one)[: n * 3]
def _search_ashby(q: str, n: int) -> list:
    ql = q.lower(); qw = [w.lower() for w in ql.split()]
    def _one(board: str):
        d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true", timeout=8)
        rows = []
        for j in d.get("jobs", []) or []:
            loc = j.get("location") or ""; hay = (j.get("title", "") + " " + str(loc)).lower()
            if ql in hay or any(w in hay for w in qw):
                rows.append({"title": j.get("title", ""), "url": j.get("jobUrl", "") or j.get("applyUrl", ""), "snippet": f"{loc} | {'远程' if j.get('isRemote') else '坐班'} | {j.get('employmentType', '')}"[:200], "location": str(loc), "date": (j.get("publishedAt") or "")[:10]})
        return rows
    return _run_parallel_collect(ASHBY_BOARDS, _one)[: n * 3]
LEVER_BOARDS = ["kraken", "outreach", "palantir"]
def _ts2date(v) -> str:
    try:
        ts = int(v)
        if ts > 10**11: ts //= 1000  # 兼容 13 位毫秒级时间戳（网易/美团/字节）
        return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
    except Exception:
        return str(v or "")[:10]
def _search_lever(q: str, n: int) -> list:
    ql = q.lower(); qw = [w.lower() for w in ql.split()]
    def _one(board: str):
        d = _get(f"https://api.lever.co/v0/postings/{board}?mode=json", timeout=6)
        rows = []
        for j in d:
            cats = j.get("categories") or {}; loc = cats.get("location", "") if isinstance(cats, dict) else ""; hay = ((j.get("text") or "") + " " + str(loc)).lower()
            if ql in hay or any(w in hay for w in qw):
                rows.append({"title": j.get("text", ""), "url": j.get("hostedUrl", ""), "snippet": str(loc)[:200], "location": str(loc), "date": _ts2date(j.get("createdAt"))})
        return rows
    return _run_parallel_collect(LEVER_BOARDS, _one)[: n * 3]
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
    city = ""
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
_SYNONYMS = {"ai": "大模型", "llm": "大模型", "前端": "web前端", "后端": "服务端"}
def _split_query_city(q: str) -> tuple[str, list[str]]:
    """从 full_query 拆出核心职位词与可能的地区词（用于官方源下推重排）。"""
    s = (q or "").strip()
    parts = s.split()
    if not parts: return "", []
    if len(parts) >= 2:
        cwords = region_words(parts[-1])
        if (cwords and len(cwords) > 1) or parts[-1] in _load_countries() or parts[-1] in _load_city_alias_keys():
            return " ".join(parts[:-1]), cwords
    return s, []
def _core_keywords(q: str) -> list[str]:
    """统一核心词提取：原词 → 剥离职位后缀核心词 → 轻量同义词（零多余请求，查空才退化）。"""
    role, _ = _split_query_city(q)
    raw_kw = role.strip()[:30]
    stripped = re.sub(r"(?:高级|资深|初级|实习)?(?:工程师|开发|研发|专员|经理|实习生|岗位?)$", "", raw_kw).strip()
    syn = _SYNONYMS.get(stripped.lower() or raw_kw.lower(), "")
    return [k for k in dict.fromkeys((raw_kw, stripped, syn)) if k] or [""]
def _prioritize_city(rows: list[dict], cwords: list[str], limit: int) -> list[dict]:
    """官方源大页拉取后按目标城市优先前置再截断，提升单城市有效召回。"""
    if not cwords: return rows[:limit]
    wl = [w.lower() for w in cwords]
    rows.sort(key=lambda r: any(w in (str(r.get("location") or "") + " " + str(r.get("title") or "")).lower() for w in wl), reverse=True)
    return rows[:limit]
def _search_tencent(q: str, n: int) -> list:
    """腾讯校招官网免鉴权一手官方 API（join.qq.com/api/v1，纯标准库零密钥）。"""
    _, cwords = _split_query_city(q); ps = max(25, min(n * 5, 50)); rows = []
    for kw in _core_keywords(q):
        ts = int(time.time() * 1000)
        body = {"projectIdList": [1, 2, 3, 4, 5, 14], "projectMappingIdList": [], "keyword": kw, "bgList": [], "workCountryType": 0, "workCityList": [], "recruitCityList": [], "positionFidList": [], "pageIndex": 1, "pageSize": ps}
        d = _post(f"https://join.qq.com/api/v1/position/searchPosition?timestamp={ts}", body, {"Referer": "https://join.qq.com/post.html", "User-Agent": "Mozilla/5.0"}, timeout=10)
        if d.get("status") != 0: raise RuntimeError(d.get("message") or "腾讯校招接口返回异常")
        rows = (d.get("data") or {}).get("positionList") or []
        if rows: break
    out = []
    for x in rows:
        pid = str(x.get("postId") or "")
        if not pid: continue
        cities = (x.get("workCities") or "").strip(); bgs = (x.get("bgs") or "").strip(); proj = (x.get("projectName") or "").strip()
        out.append({"title": x.get("positionTitle") or "", "url": f"https://join.qq.com/post_detail.html?postid={quote(pid)}", "snippet": f"{cities} | {proj} | {bgs}".strip(" |")[:200], "location": cities, "date": "", "trusted": True, "official": True, "_platform": "腾讯校招(官方)", "_preset_fields": {"company": "腾讯", **({"department": bgs} if bgs else {}), **({"project": proj} if proj else {})}})
    return _prioritize_city(out, cwords, n * 3)
def _search_tencent_social(q: str, n: int) -> list:
    """腾讯社招官网免鉴权一手官方 API（careers.tencent.com，纯标准库零密钥）。"""
    _, cwords = _split_query_city(q); ps = max(25, min(n * 5, 50)); rows = []
    for kw in _core_keywords(q):
        ts = int(time.time() * 1000)
        d = _get(f"https://careers.tencent.com/tencentcareer/api/post/Query?timestamp={ts}&keyword={quote(kw)}&pageIndex=1&pageSize={ps}&language=zh-cn&area=cn", timeout=10)
        rows = (d.get("Data") or {}).get("Posts") or []
        if rows: break
    out = []
    for x in rows:
        url = (x.get("PostURL") or "").replace("http://", "https://")
        if not url: continue
        loc = (x.get("LocationName") or "").strip(); bg = (x.get("BGName") or "").strip(); exp = (x.get("RequireWorkYearsName") or "").strip()
        resp = (x.get("Responsibility") or "").replace("\n", " ").strip()
        out.append({"title": x.get("RecruitPostName") or "", "url": url, "snippet": f"{loc} | {exp} | {resp}"[:200], "location": loc, "date": x.get("LastUpdateTime") or "", "trusted": True, "official": True, "_platform": "腾讯社招(官方)", "_preset_fields": {"company": "腾讯", **({"department": bg} if bg else {}), **({"experience": exp} if exp else {})}})
    return _prioritize_city(out, cwords, n * 3)
def _search_netease(q: str, n: int) -> list:
    """网易官网免鉴权一手官方 API（hr.163.com，含学历/经验/要求原文字段）。"""
    _, cwords = _split_query_city(q); ps = max(25, min(n * 5, 50)); rows = []
    for kw in _core_keywords(q):
        d = _post("https://hr.163.com/api/hr163/position/queryPage", {"currentPage": 1, "pageSize": ps, "keyword": kw}, {"Referer": "https://hr.163.com/", "User-Agent": "Mozilla/5.0"}, timeout=10)
        rows = (d.get("data") or {}).get("list") or []
        if rows: break
    out = []
    for x in rows:
        pid = x.get("id")
        if not pid: continue
        loc = " ".join(x.get("workPlaceNameList") or []); edu = (x.get("reqEducationName") or "").strip(); exp = (x.get("reqWorkYearsName") or "").strip()
        dept = " ".join(p for p in (x.get("productName"), x.get("firstDepName")) if p); req_txt = (x.get("requirement") or "").replace("\n", " ").strip()
        preset = {"company": "网易", **({"department": dept} if dept else {}), **({"education": "学历不限" if edu == "不限" else edu} if edu else {}), **({"experience": "经验不限" if exp == "不限" else exp} if exp else {})}
        out.append({"title": x.get("name") or "", "url": f"https://hr.163.com/job-detail.html?id={pid}", "snippet": f"{loc} | {preset.get('education', '')} {preset.get('experience', '')} | {req_txt}"[:200], "location": loc, "date": _ts2date(x.get("updateTime")), "trusted": True, "official": True, "_platform": "网易(官方)", "_preset_fields": preset})
    return _prioritize_city(out, cwords, n * 3)
def _search_xiaohongshu(q: str, n: int) -> list:
    """小红书官网免鉴权一手官方 API（job.xiaohongshu.com，含发布日与任职资格）。"""
    _, cwords = _split_query_city(q); ps = max(25, min(n * 5, 50)); rows = []
    for kw in _core_keywords(q):
        d = _post("https://job.xiaohongshu.com/websiterecruit/position/pageQueryPosition", {"pageNum": 1, "pageSize": ps, "positionName": kw, "recruitType": "social"}, {"Referer": "https://job.xiaohongshu.com/", "User-Agent": "Mozilla/5.0"}, timeout=10)
        rows = (d.get("data") or {}).get("list") or []
        if rows: break
    out = []
    for x in rows:
        pid = x.get("positionId")
        if not pid: continue
        loc = (x.get("workplace") or "").strip(); qual = (x.get("qualification") or "").replace("\n", " ").strip(); jt = (x.get("jobType") or "").strip()
        out.append({"title": x.get("positionName") or "", "url": f"https://job.xiaohongshu.com/social/position/{pid}", "snippet": f"{loc} | {qual}"[:200], "location": loc, "date": (x.get("publishTime") or "")[:10], "trusted": True, "official": True, "_platform": "小红书(官方)", "_preset_fields": {"company": "小红书", **({"department": jt} if jt else {})}})
    return _prioritize_city(out, cwords, n * 3)
def _search_meituan(q: str, n: int) -> list:
    """美团官网免鉴权一手官方 API（zhaopin.meituan.com，含刷新时间与任职要求）。"""
    _, cwords = _split_query_city(q); ps = max(25, min(n * 5, 50)); rows = []
    for kw in _core_keywords(q):
        d = _post("https://zhaopin.meituan.com/api/official/job/getJobList", {"page": {"pageNo": 1, "pageSize": ps}, "jobShareType": "1", "keywords": kw, "cityList": [], "department": [], "jfJgList": [], "jobType": []}, {"Referer": "https://zhaopin.meituan.com/", "User-Agent": "Mozilla/5.0"}, timeout=10)
        rows = (d.get("data") or {}).get("list") or []
        if rows: break
    out = []
    for x in rows:
        jid = x.get("jobUnionId")
        if not jid: continue
        loc = " ".join(c.get("name", "") for c in (x.get("cityList") or []) if isinstance(c, dict)).strip()
        req_txt = (x.get("jobRequirement") or x.get("jobDuty") or "").replace("\n", " ").strip(); fam = (x.get("jobFamily") or "").strip()
        out.append({"title": x.get("name") or "", "url": f"https://zhaopin.meituan.com/web/position/detail?jobUnionId={jid}&highlightType=social", "snippet": f"{loc} | {req_txt}"[:200], "location": loc, "date": _ts2date(x.get("refreshTime")), "trusted": True, "official": True, "_platform": "美团(官方)", "_preset_fields": {"company": "美团", **({"department": fam} if fam else {})}})
    return _prioritize_city(out, cwords, n * 3)
def _search_bytedance(q: str, n: int) -> list:
    """字节跳动官网免鉴权一手官方 API（jobs.bytedance.com，含完整职位要求与发布时间）。"""
    _, cwords = _split_query_city(q); ps = max(10, min(n * 4, 20)); rows = []
    hdrs = {"Referer": "https://jobs.bytedance.com/", "Accept": "application/json", "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}
    for kw in _core_keywords(q):
        d = _post("https://jobs.bytedance.com/api/v1/search/job/posts", {"keyword": kw, "limit": ps, "offset": 0, "job_category_id_list": [], "location_code_list": [], "subject_id_list": [], "recruitment_id_list": [], "portal_type": 2, "portal_entrance": 1}, hdrs, timeout=10)
        rows = (d.get("data") or {}).get("job_post_list") or []
        if rows: break
    out = []
    for x in rows:
        pid = x.get("id")
        if not pid: continue
        ci = x.get("city_info") or {}; loc = (ci.get("name") if isinstance(ci, dict) else "") or " ".join(c.get("name", "") for c in (x.get("city_list") or []) if isinstance(c, dict))
        cat = (x.get("job_category") or {}).get("name", "") if isinstance(x.get("job_category"), dict) else ""
        req_txt = (x.get("requirement") or x.get("description") or "").replace("\n", " ").strip()
        out.append({"title": x.get("title") or "", "url": f"https://jobs.bytedance.com/experienced/position/{pid}/detail", "snippet": f"{loc} | {req_txt}"[:200], "location": str(loc).strip(), "date": _ts2date(x.get("publish_time")), "trusted": True, "official": True, "_platform": "字节跳动(官方)", "_preset_fields": {"company": "字节跳动", **({"department": cat} if cat else {})}})
    return _prioritize_city(out, cwords, n * 3)
def _search_monid(q: str, n: int) -> list:
    """Monid 显式按需付费补位（serpapi /google/jobs，仅 --engine monid 触发，默认零扣费）。"""
    payload = json.dumps({"q": q, "num": max(1, min(n * 2, 20))}, ensure_ascii=False)
    try:
        r = subprocess.run(["monid", "run", "serpapi", "/google/jobs", "--wait", "-j", "-i", payload], capture_output=True, text=True, timeout=45, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise RuntimeError("monid CLI 未安装（需 npm install -g @monid-ai/cli）")
    if r.returncode != 0: raise RuntimeError(f"monid 调用失败：{(r.stderr or r.stdout).strip()[:160]}")
    data = json.loads(r.stdout)
    jobs = data.get("jobs_results") or (data.get("data") or {}).get("jobs_results") or (data.get("result") or {}).get("jobs_results") or []
    out = []
    for j in jobs[: n * 2]:
        if not isinstance(j, dict): continue
        url = j.get("share_link") or ((j.get("apply_options") or [{}])[0].get("link") if isinstance(j.get("apply_options"), list) and j.get("apply_options") else "") or ""
        comp = j.get("company_name") or ""; loc = j.get("location") or ""
        out.append({"title": f"{j.get('title') or ''} @ {comp}".strip(" @")[:120], "url": url, "snippet": f"{loc} | {(j.get('description') or '')[:150]}"[:200], "location": str(loc), "date": "", "trusted": True, "_platform": "Monid-GoogleJobs", "_preset_fields": {**({"company": comp} if comp else {})}})
    return out
import job_general, job_overseas
def _search_ncss_24365(q: str, n: int) -> list:
    return job_general.search_ncss_24365(q, n, core_kws=_core_keywords, split_city=_split_query_city, prioritize_city=_prioritize_city, ts2date=_ts2date)
def _search_iguopin(q: str, n: int) -> list:
    return job_general.search_iguopin(q, n, core_kws=_core_keywords, split_city=_split_query_city, prioritize_city=_prioritize_city)
def _search_eleduck(q: str, n: int) -> list:
    return job_general.search_eleduck(q, n, split_city=_split_query_city)
BACKENDS = {"exa": _search_exa, "tavily": _search_tavily, "byted": _search_byted, "bocha": _search_bocha, "octen": _search_octen}
OFFICIAL_BACKENDS = {"tencent": _search_tencent, "tencent_social": _search_tencent_social, "netease": _search_netease, "xiaohongshu": _search_xiaohongshu, "meituan": _search_meituan, "bytedance": _search_bytedance}
GENERAL_CN_BACKENDS = {"ncss_24365": _search_ncss_24365, "iguopin": _search_iguopin, "eleduck": _search_eleduck, "chinajob": _search_chinajob}
GENERAL_FREE_BACKENDS = {"keenable_free": _search_keenable_free, "firecrawl": _search_firecrawl}
FREE_BACKENDS = {"remotive": _search_remotive, "himalayas": _search_himalayas, "jobicy": _search_jobicy, "arbeitnow": _search_arbeitnow, "greenhouse": _search_greenhouse, "ashby": _search_ashby, "lever": _search_lever, "remoteok": _search_remoteok, "hn_yc": job_general.search_hn_yc, "workingnomads": job_general.search_workingnomads, "weworkremotely": job_general.search_weworkremotely, "workable": _search_workable, "jobspresso": _search_jobspresso, "wellfound": _search_wellfound}
REGIONAL_PUBLIC_BACKENDS = {"nhs_uk": job_general.search_nhs_uk, "sweden_jobtech": job_general.search_sweden_jobtech, "nav_no": job_general.search_nav_no, "jobroom_ch": job_general.search_jobroom_ch, "mcf_sg": job_general.search_mcf_sg, "eures": job_general.search_eures}
SLOW_BACKENDS = {"simplify": _search_simplify, "jobspy": _search_jobspy, "mcpjobs": _search_mcpjobs, "monid": _search_monid}
ALL_BACKENDS = dict(BACKENDS, **OFFICIAL_BACKENDS, **GENERAL_CN_BACKENDS, **GENERAL_FREE_BACKENDS, **FREE_BACKENDS, **REGIONAL_PUBLIC_BACKENDS, **SLOW_BACKENDS)
DEFAULT_ENGINES = ["exa", "tavily", "byted", "bocha", "octen", "keenable_free", "firecrawl", "ncss_24365", "iguopin", "eleduck", "chinajob", "tencent", "tencent_social", "netease", "xiaohongshu", "meituan", "bytedance"]
_BACKEND_COST_TIER = {**{k: "api" for k in BACKENDS}, **{k: "free" for k in OFFICIAL_BACKENDS}, **{k: "free" for k in GENERAL_CN_BACKENDS}, **{k: "free" for k in GENERAL_FREE_BACKENDS}, **{k: "free" for k in FREE_BACKENDS}, **{k: "free" for k in REGIONAL_PUBLIC_BACKENDS}, "simplify": "free", "jobspy": "free", "mcpjobs": "free", "monid": "paid"}
_UK_CITY_RE = re.compile(r"英国|uk|united kingdom|london|manchester|birmingham|edinburgh|glasgow|bristol|leeds|liverpool|oxford|cambridge|伦敦|曼彻斯特|伯明翰|爱丁堡|格拉斯哥", re.I)
_SE_CITY_RE = re.compile(r"瑞典|sweden|stockholm|gothenburg|malm[oö]|uppsala|斯德哥尔摩|哥德堡", re.I)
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
def _fetch_detail(url: str, timeout: int = 10, local_only: bool = False) -> Optional[dict]:
    try:
        from fetch_v3 import fetch_v3
        r = fetch_v3(url, max_chars=3000, timeout=timeout, use_browser_fallback=False, need_html=True, local_only=local_only)
        if not r or not r.get("success"): return None
        fields = parse_jsonld_job(r.get("html") or "")
        content = (r.get("content") or "")[:3000]
        if "salary" not in fields:
            m = _SALARY_RE.search(content)
            if m: fields["salary"] = m.group(0).strip()
        m = _EDU_RE.search(content)
        if m: fields["education"] = m.group(1)
        m = _EXP_RE.search(content)
        if m: fields["experience"] = m.group(1).strip()
        if "company" not in fields:
            m = _COMPANY_RE.search((r.get("title") or "") + content[:500])
            if m: fields["company"] = m.group(1).strip()
        return fields if fields else None
    except Exception:
        return None
def _freshness_bucket(dstr: str, stale: bool = False) -> int:
    """时效分档：30天内=3，90天内=2，365天内=1，无日期=0，已过期=-1。"""
    if stale: return -1
    if not dstr: return 0
    try:
        days = (date.today() - date.fromisoformat(dstr)).days
    except ValueError:
        return 0
    if days <= 30: return 3
    if days <= 90: return 2
    return 1 if days <= STALE_DAYS else -1
def _record_auth_failure(name: str, exc: Exception) -> None:
    """401/403 鉴权失败写入熔断器，连续失败自动冷却跳过，避免每次查询白撞 403。"""
    s = str(exc).lower()
    if not any(k in s for k in ("http error 401", "http error 403", "unauthorized", "invalid api key")):
        return
    try:
        from circuit_breaker import get_breaker
        get_breaker().record_failure(name, kind=engine_states.BREAKER_KIND_ERROR)
    except (ImportError, OSError):
        return
def _record_backend_success(name: str) -> None:
    """后端恢复成功后复位熔断计数，避免历史 401/403 故障态永久残留。"""
    try:
        from circuit_breaker import get_breaker
        fn = getattr(get_breaker(), "record_success", None)
        if fn: fn(name)
    except (ImportError, OSError):
        return
def _title_match_score(item: dict, query: str) -> int:
    """标题相关度分：精确含完整查询词=2，含核心词或非泛词双语译词=1，其余=0。"""
    if not query: return 0
    tl = (item.get("title") or "").lower()
    kws = _core_keywords(query)
    if kws and kws[0].lower() in tl: return 2
    en = job_general._role_keyword(query).lower() if re.search(r"[\u4e00-\u9fa5]", query) else ""
    en_tokens = [t for t in en.split() if t not in _QUERY_STOPWORDS]
    if any(k.lower() in tl for k in kws[1:]) or (en_tokens and all(_hit_word(tl, t) for t in en_tokens)): return 1
    return 0
def sort_jobs(items: list[dict], query: str = "") -> list[dict]:
    """岗位排序（唯一来源）：级别 L1 > L2 > L3 > 0 为主键，同级按官方一手/标题相关度/时效分档/多源印证排序。"""
    out = list(items)
    out.sort(key=lambda r: (bool(r.get("official_confirmed")), _title_match_score(r, query), _freshness_bucket(r.get("date", ""), bool(r.get("stale"))), int(r.get("source_count", 1)), r.get("date", "")), reverse=True)
    out.sort(key=lambda r: (r.get("hit_level", 0) or 99, r.get("stale", False)))
    return out
def search(query: str, city: str = "", num: int = 5, engine: str = "all", platforms: str = "", loose: bool = False, fetch_n: int = 0, edu: str = "", local_only: bool = False) -> dict:
    """聚合搜索主链（CLI 与 MCP 共用）。"""
    plat_list = PLATFORMS
    if platforms: wanted = {p.strip() for p in platforms.split(",")}; plat_list = [(d, l) for d, l in PLATFORMS if d.split(".")[0] in wanted]
    if not plat_list: raise ValueError("未识别的平台，可用: zhipin,liepin,zhaopin,51job,597,jrzp")
    overseas = is_overseas(city) if city else False
    non_tech = bool(_NON_TECH_RE.search(query or ""))
    engines = []
    if engine == "all":
        engines = list(DEFAULT_ENGINES)
        if overseas:
            engines += list(FREE_BACKENDS)  # 海外自动启用免 key 源
        if city and _UK_CITY_RE.search(city):
            engines.append("nhs_uk")
        if city and _SE_CITY_RE.search(city):
            engines.append("sweden_jobtech")
        if city and job_general.place_applies("nav_no", city):
            engines.append("nav_no")
        if city and job_general.place_applies("jobroom_ch", city):
            engines.append("jobroom_ch")
        if city and job_general.place_applies("mcf_sg", city):
            engines.append("mcf_sg")
        if city and job_general.place_applies("eures", city):
            engines.append("eures")
    elif engine == "free": engines = list(FREE_BACKENDS)
    else:
        engines = [engine]
    engines = list(dict.fromkeys(engines))
    full_query = f"{query} {city}".strip(); words = region_words(city) if city else []; results, errors = [], []
    skipped: list[str] = []; backend_stats: dict[str, dict] = {}; stats_lock = threading.Lock(); denied: list[EffectDenied] = []
    def run(name: str):
        tier = _BACKEND_COST_TIER.get(name, "api"); t0 = time.monotonic()
        if engine == "all" and overseas and (name in OFFICIAL_BACKENDS or name in GENERAL_CN_BACKENDS or name in GENERAL_FREE_BACKENDS or name == "byted"):
            with stats_lock: backend_stats[name] = {"status": "skipped", "elapsed_ms": 0, "raw_count": 0, "cost_tier": tier, "reason": "overseas_city"}
            return
        if engine == "all" and non_tech and (name in OFFICIAL_BACKENDS or name == "eleduck" or name in _OVERSEAS_REMOTE_TECH_BACKENDS):
            with stats_lock: backend_stats[name] = {"status": "skipped", "elapsed_ms": 0, "raw_count": 0, "cost_tier": tier, "reason": "non_tech_role"}
            return
        if _backend_down(name):
            with stats_lock:
                skipped.append(name)
                backend_stats[name] = {"status": "skipped", "elapsed_ms": 0, "raw_count": 0, "cost_tier": tier, "reason": "breaker_or_quota_down"}
            return
        try:
            fn = ALL_BACKENDS[name]
            rows = fn(full_query, num, overseas=overseas) if (overseas and name in ("exa", "tavily")) else fn(full_query, num)
            if rows: _record_backend_success(name)
            with stats_lock:
                for r in rows: r["backend"] = name; results.append(r)
                backend_stats[name] = {"status": "ok" if rows else "empty", "elapsed_ms": int((time.monotonic() - t0) * 1000), "raw_count": len(rows), "cost_tier": tier, "reason": ""}
        except EffectDenied as exc:
            with stats_lock: denied.append(exc)
        except Exception as e:
            ms = int((time.monotonic() - t0) * 1000)
            if _is_quota_exhausted(e):
                _mark_source_down(name, str(e))
                with stats_lock: backend_stats[name] = {"status": "skipped", "elapsed_ms": ms, "raw_count": 0, "cost_tier": tier, "reason": engine_states.FAILURE_QUOTA_EXHAUSTED}
                return
            _record_auth_failure(name, e)
            with stats_lock:
                errors.append(f"{name}: {e}")
                backend_stats[name] = {"status": "error", "elapsed_ms": ms, "raw_count": 0, "cost_tier": tier, "reason": str(e)[:120]}
    threads = [threading.Thread(target=run, args=(e,)) for e in engines]
    for t in threads: t.start()
    _join_threads(threads, 12.0)
    with stats_lock:
        if denied: raise denied[0]
        for e in engines:
            if e not in backend_stats:
                backend_stats[e] = {"status": "error", "elapsed_ms": 12000, "raw_count": 0, "cost_tier": _BACKEND_COST_TIER.get(e, "api"), "reason": engine_states.OUTCOME_TIMEOUT}
        results_snapshot = list(results)
        backend_stats_snapshot = dict(backend_stats)
        errors_snapshot = list(errors)
        skipped_snapshot = list(skipped)
    kept, dropped_url, dropped_region, dropped_edu, dropped_irrelevant, dropped_noise = [], 0, 0, 0, 0, 0
    for r in results_snapshot:
        nr = _norm(r)
        if nr is None and overseas:
            nr = _norm_overseas(r)
        if nr is not None and overseas and r.get("backend") in ("exa", "tavily"): nr["region_scoped"] = True  # 城市已下推给上游，下游不再按地名二次判死
        if nr is not None and platforms and nr.get("platform") not in {l for _, l in plat_list}: nr = None  # 指定平台时只留所选平台
        if nr is None:
            dropped_url += 1  # 非白名单 URL 剔除（修复 byted site: 混入）
            continue
        if _JOB_NOISE_URL_RE.search(nr.get("url") or ""):
            dropped_noise += 1
            continue
        if nr.get("backend") in _BROAD_FREE_BACKENDS and not _query_relevant(nr, query):
            dropped_irrelevant += 1
            continue
        level, reason = judge(nr, words); nr["hit_level"] = level; nr["hit_reason"] = reason; nr["stale"] = is_stale(nr["date"])
        preset = nr.pop("_preset_fields", None) or {}
        nr["fields"] = {**parse_fields(nr), **preset}  # 预设官方字段优先覆盖正则抽取
        nr["fingerprint"] = fingerprint(nr)
        if edu and not edu_compatible(nr, edu):
            dropped_edu += 1
            continue
        if level == 0: dropped_region += 1
        kept.append(nr)
    strict = bool(words) and not loose
    if strict: kept = [r for r in kept if r["hit_level"] in (1, 2)]; kept = [r for r in kept if not INFO_RE.search(r["title"])]; kept = [r for r in kept if not CLOSED_RE.search(r.get("snippet", ""))]
    fetch_stats = {"attempted": 0, "enriched": 0, "local_only": bool(local_only)}
    if fetch_n > 0:
        for r in sorted((x for x in kept if x["hit_level"] == 1), key=lambda x: x.get("date", ""), reverse=True):
            if fetch_stats["attempted"] >= fetch_n: break
            detail = _fetch_detail(r["url"], local_only=local_only)
            fetch_stats["attempted"] += 1
            if detail:
                r["fields"].update(detail)
                fetch_stats["enriched"] += 1
    seen_fp = {}
    for r in kept:
        fp = r.get("fingerprint") or r["url"]; src = r.get("platform") or r.get("backend") or "unknown"
        is_off = bool(r.get("official"))
        prev = seen_fp.get(fp)
        if prev is None:
            r["sources"] = [src]; r["source_count"] = 1; r["official_confirmed"] = is_off
            seen_fp[fp] = r; continue
        merged_sources = list(dict.fromkeys(prev["sources"] + [src]))
        merged_off = bool(prev.get("official_confirmed")) or is_off
        if (is_off, -(r["hit_level"] or 99), r.get("date", "")) > (bool(prev.get("official_confirmed")), -(prev["hit_level"] or 99), prev.get("date", "")):
            winner, loser = r, prev
        else:
            winner, loser = prev, r
        merged_fields = {**(loser.get("fields") or {}), **(winner.get("fields") or {})}
        winner["sources"] = merged_sources; winner["source_count"] = len(merged_sources)
        winner["official_confirmed"] = merged_off; winner["fields"] = merged_fields
        seen_fp[fp] = winner
    unique = list(seen_fp.values()); unique = sort_jobs(unique, query=query)
    return {"query": full_query, "backends": engines, "backend_stats": backend_stats_snapshot, "route_context": {"overseas": overseas, "non_tech": non_tech}, "total": len(unique), "dropped_url": dropped_url, "dropped_region": dropped_region, "dropped_edu": dropped_edu, "dropped_irrelevant": dropped_irrelevant, "dropped_noise": dropped_noise, "strict": strict, "fetch_stats": fetch_stats, "errors": errors_snapshot, "skipped": skipped_snapshot, "results": unique}
def main():
    ap = argparse.ArgumentParser(description="求职岗位搜索：职位 + 地区 → 该地区在招岗位"); ap.add_argument("query", help="职位关键词，如：工艺工程师、会计、电工"); ap.add_argument("--city", default="", help="地区：任意省/市/县（四川、成都、昆山…）或海外国家/城市" "（新加坡、东京、Sydney…），多个用空格分隔")
    ap.add_argument("-n", "--num", type=int, default=5, help="每后端条数")
    ap.add_argument("--engine", default="all", choices=["all", "free"] + sorted(ALL_BACKENDS), help="搜索后端：all = exa+tavily+byted+bocha+octen+tencent" "（海外城市自动加 free 免 key 源）；free = 仅免 key 国际源；monid = 显式付费补位")
    ap.add_argument("--platforms", default="", help="逗号分隔平台: zhipin,liepin,zhaopin,51job,597,jrzp")
    ap.add_argument("--edu", default="", help="学历硬门槛过滤：初中/中专/高中/大专/专科/本科/硕士/博士（剔除明确高于该学历的岗位）")
    ap.add_argument("--loose", action="store_true", help="宽松：异地岗位也保留（命中置顶）；默认严格过滤"); ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--fetch", type=int, default=0, metavar="N", help="对前 N 条 L1 结果抓详情页补全结构化字段（默认 0 不抓，" "仅用 snippet 提取）")
    ap.add_argument("--local-only", "--no-proxy", dest="local_only", action="store_true", help="配合 --fetch 启用隐私本地直连模式，阻断第三方云端代理")
    ap.add_argument("--watch", action="store_true", help="增量监控：存快照至 data/jobs/，二次运行对比输出新上线/已下架"); args = ap.parse_args()
    try:
        out = search(args.query, city=args.city, num=args.num, engine=args.engine, platforms=args.platforms, loose=args.loose, fetch_n=args.fetch, edu=args.edu, local_only=args.local_only)
    except ValueError as e:
        sys.exit(str(e))
    query = out["query"]; engines = out["backends"]; unique = out["results"]; strict = out["strict"]; new_jobs, gone_jobs = [], []
    if args.watch:
        path = snapshot_path(args.query, args.city); old = load_snapshot(path)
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
        b_sum = " ".join(f"{k}:{v['status']}({v['raw_count']},{v['elapsed_ms']}ms,{v['cost_tier']})" for k, v in (out.get("backend_stats") or {}).items())
        print(f"查询: {query} | {mode} | {len(unique)} 条 | 过滤(url={out['dropped_url']},noise={out['dropped_noise']},region={out['dropped_region']},edu={out['dropped_edu']},irrelevant={out['dropped_irrelevant']})")
        if b_sum: print(f"后端账本: {b_sum}")
        marks = {1: "●", 2: "◐", 3: "○"}
        for r in unique:
            stale = " [过期]" if r.get("stale") else ""; off = " [官方]" if r.get("official_confirmed") else ""; sc = f" [×{r['source_count']}]" if r.get("source_count", 1) > 1 else ""
            mark = marks.get(r.get("hit_level", 0), "○"); f = r.get("fields", {}); extra = " | ".join(x for x in (f.get("company"), f.get("salary"), f.get("education"), f.get("experience")) if x)
            print(f"{mark}[{r['platform']}]{off}{sc}{stale} {r['title'][:48]}" + (f" {extra}" if extra else ""))
            print(f"  {r['url'][:88]}")
if __name__ == "__main__": main()
