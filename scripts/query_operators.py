#!/usr/bin/env python3
"""query_operators.py — 查询级操作符契约层（2026-10-17，借鉴 DeepSeek Search）。"""
from __future__ import annotations
import re, time, urllib.parse
from typing import Any
_SITE_TARGET_CHARS = r"A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-"
# 操作符值尾部可能粘着的句读（site:a.com。 / filetype:pdf, / after:2026.），各家族共用一份
_OPERATOR_VALUE_TRIM_CHARS = ".,;:!?，。；：！？、"
# 操作符剥离后孤立的句读：前面不是词字符（已是空白或开头）。全角句读直接清；ASCII 句读
# 只在后面是空白或结尾时清，`.NET` / `.env` 这类以点开头的检索词不能被误删。
_ORPHAN_PUNCT_RE = re.compile(r"(?<![\w\u4e00-\u9fff])(?:[，。；：！？、]|[.,;:!?](?=\s|$))")
# 冒号后允许空白：用户照文档写 site:gov.cn，也常写成 site: gov.cn（Google 文档
# 明确说带空格不生效）。解析层入口统一归一，不让一个空格把整条约束退化成检索词。
_SITE_RE = re.compile(rf"(?<![\w-])(-?)site:\s*([{_SITE_TARGET_CHARS}]+)", re.I)


def site_parts(value: Any) -> tuple[str, str, str]:
    """把 site 目标拆成 ``(host, 可下推目标, 解码后的路径前缀)``。

    用户常粘贴完整 URL（``https://host:443/path?query``）。域名过滤只认 host，
    但 Keenable 的 ``site`` 参数和查询内 ``site:`` 还接受路径前缀，因此不能在
    解析时把路径丢掉。返回的目标保留原始百分号编码，路径匹配另用解码值。
    """
    raw = str(value or "").strip().strip("\"'").rstrip(_OPERATOR_VALUE_TRIM_CHARS)
    if not raw:
        return "", "", ""
    candidate = raw if "://" in raw else "//" + raw
    try:
        parsed = urllib.parse.urlsplit(candidate)
    except ValueError:
        return raw.lower(), raw.lower(), ""
    host = (parsed.hostname or "").lower()
    if not host:
        return raw.lower(), raw.lower(), ""
    path = (parsed.path or "").rstrip("/")
    target = host + path
    try:
        match_path = urllib.parse.unquote(path)
    except (UnicodeDecodeError, ValueError):
        match_path = path
    return host, target, match_path
# 语言标签允许 BCP-47 区域子标签（lang:zh-CN / lang:en_US）：区域部分在归一环节剥掉，
# 只把主语言标签交给引擎。旧正则 `[a-zA-Z,]+` 值只吃到 `zh`，剩下的 `-CN` 被
# `_EXCL_TERM_RE` 当成排除词，于是 `lang:zh-CN` 变成「排除 CN」并误杀全部 .cn 结果。
_LANG_TAG = r"[A-Za-z]{2,8}(?:[-_][A-Za-z0-9]{1,8})*"
# 末尾的逗号一并吃掉（`模型 lang:zh, 报告` 不得把逗号留在检索词里）
_LANG_RE = re.compile(rf"(?<![\w-])lang:({_LANG_TAG}(?:,*{_LANG_TAG})*),*", re.I)
def _primary_lang_tag(tag: str) -> str:
    """语言标签归一到主语言（``lang:zh-CN`` → ``zh``）。

    上游引擎的 language / search_lang / 查询内 ``lang:`` 只认主语言标签；保留区域
    子标签既会被部分引擎拒绝，也会让 lang_override 把 primary_lang 设成 ``zh-cn``
    而绕过语言门控（engine_langs 里只有 ``zh``）。
    """
    return re.split(r"[-_]", tag.strip(), maxsplit=1)[0].lower()
_FILETYPE_RE = re.compile(r"(?<![\w-])((?:filetype|ext):)\s*([^\s,，;；:：、\"'。！？]+(?:\s*,\s*(?!filetype:|ext:)[^\s,，;；:：、\"'。！？]+)*)", re.I)
# 合法后缀后的中文紧贴字符（如 filetype:pdf报告）拆回检索词，而非把整段判成非法后缀丢掉
_FILETYPE_PART_RE = re.compile(r"^([a-zA-Z0-9]{1,10})(.*)$")
def _is_filetype_ext(ext: str) -> bool:
    """后缀合法性：字母数字且至少含一个字母（pdf / docx / mp3 / 7z / 3gp）。

    判据不能写成 ``ext.isalpha()``：mp3 / mp4 / 7z / 3gp / h264 这些带数字的真实后缀
    会被判非法，连检索词一起删掉且无任何回显——约束静默消失比「当成合法后缀」更坏。
    纯数字（``filetype:2026`` 这类贴着中文的年份）仍不合法；or / and 是连词不是后缀。
    """
    return bool(ext) and ext.isalnum() and any(ch.isalpha() for ch in ext) and ext not in ("or", "and")
_INTITLE_RE = re.compile(r'(?<![\w-])intitle:\s*(?:"([^"]+)"|([^\s]+))', re.I)
_INURL_RE = re.compile(r'(?<![\w-])inurl:\s*(?:"([^"]+)"|([^\s]+))', re.I)
# 日期操作符的值整条捕获到词边界（数字/字母/连字符/斜杠/点/冒号/加号，外加中文年月日时分秒），
# 再由 _date_sub 按「承诺形态」判定。此前只捕获 `\d+(?:-\d+)*`，正则先于校验截断：
# `after:2026/08/01` 被截成 `after:2026` 静默放宽到整年、`/08/01` 落进检索词；
# `after:2026-08-01T00:00` 被截成 `after:2026-08-01`、`T00:00` 落进检索词；
# `after:2026年8月1日` 同样被截成 `after:2026`、`年8月1日` 落进检索词。
_DATE_RE = re.compile(r"(?<![\w-])(after|before):([0-9A-Za-z:/._+-年月日时分秒]+)")
# 操作符日期值的承诺形态（usage.md）：YYYY / YYYY-MM / YYYY-MM-DD / YYYYMMDD。
_OPERATOR_DATE_RE = re.compile(r"\d{4}(?:-\d{2}(?:-\d{2})?)?|\d{8}")
# 中文年月日是同义写法（2026年8月1日 / 2026年8月 / 2026年），先归一再按承诺形态校验
_CN_DATE_RE = re.compile(r"(\d{4})年(?:(\d{1,2})月(?:(\d{1,2})日)?)?")
def _parse_operator_date(val: str) -> str | None:
    """把 after:/before: 的值归一成承诺形态；形态或日历不合法返回 None。

    与 CLI ``--since/--until`` 的区别：操作符只承诺四种日历写法，不接受 epoch
    秒、一位月、带时刻或斜杠；形似紧凑日期但位数不对（6/7/9+ 位）一律不认，
    避免前 8 位恰好合法时被当成日期静默放宽窗口。日历合法性仍交给
    ``time_utils.is_valid_time_window`` 这一份判据。
    """
    val = val.strip()
    cn = _CN_DATE_RE.fullmatch(val)
    if cn:
        year, month, day = cn.groups()
        val = year if not month else f"{year}-{int(month):02d}" + (f"-{int(day):02d}" if day else "")
    if not val or not _OPERATOR_DATE_RE.fullmatch(val):
        return None
    from time_utils import is_valid_time_window
    return val if is_valid_time_window(val) else None
# 国名最多 3 个词，且不跨相邻指令（`country:jp` 的词头不得吞进上一个国名）。
# 与其余操作符同口径忽略大小写（Country:us / REGION:jp 也是指令，不得沦为检索词）。
_COUNTRY_RE = re.compile(r"(?<![\w-])(country|region)[:=]([A-Za-z][A-Za-z0-9\-]*(?<!:)(?:\s+(?!country[:=]|region[:=])[A-Za-z][A-Za-z0-9\-]*){0,2})", re.I)
_EXCL_PHRASE_RE = re.compile(r'-\s*"([^"]+)"')
_EXCL_TERM_RE = re.compile(r"(?<![\w\"])-(\S+)")
# 单横线短开关守卫：`-it` 是 CLI 开关而非「排除 it」；英文功能词进排除词会击穿几乎全部英文结果
_EXCL_FLAG_STOPWORDS = frozenset("a an as at be by do go he if in is it me my no of on or so to up us we".split())
_COUNTRY_ALIASES: dict[str, str] = {
    "us": "US", "usa": "US", "united states": "US", "america": "US",
    "cn": "CN", "china": "CN",
    "gb": "GB", "uk": "GB", "united kingdom": "GB", "britain": "GB",
    "de": "DE", "germany": "DE",
    "fr": "FR", "france": "FR",
    "jp": "JP", "japan": "JP",
    "kr": "KR", "south korea": "KR", "korea": "KR",
    "sg": "SG", "singapore": "SG",
    "ca": "CA", "canada": "CA",
    "au": "AU", "australia": "AU",
    "in": "IN", "india": "IN",
    "hk": "HK", "hong kong": "HK",
    "tw": "TW", "taiwan": "TW",
    "nl": "NL", "netherlands": "NL",
    "ch": "CH", "switzerland": "CH",
    "se": "SE", "sweden": "SE",
    "es": "ES", "spain": "ES",
    "it": "IT", "italy": "IT",
    "br": "BR", "brazil": "BR",
    "ru": "RU", "russia": "RU",
}
# 「操作符 OR 操作符」在解析前先折叠成「操作符 操作符」：OR 只是操作符之间的连接词，各家族
# 正则只管取值，不各自带一份「吃 OR 尾巴」的分支（曾 5 族各打一份、漏 3 族、跨族全漏）。
# OR 一侧不是操作符（apple OR site:x）时不折叠，那是检索词层面的 OR。
_OPERATOR_NAME = r"(?:-?site|filetype|ext|intitle|inurl|lang|after|before)"
_OPERATOR_VALUE = r'(?:"[^"]*"|[^,\s]+)'
_OPERATOR_OR_CHAIN_RE = re.compile(rf"(?<![\w-])((?:{_OPERATOR_NAME}:{_OPERATOR_VALUE}(?:\s*,\s*{_OPERATOR_VALUE})*|(?:country|region)[:=]{_OPERATOR_VALUE}(?:\s+[A-Za-z]+){{0,2}}))\s+OR(?=\s+(?:{_OPERATOR_NAME}:|(?:country|region)[:=]))", re.I)
_TAVILY_COUNTRY_NAME: dict[str, str] = {"US": "united states", "CN": "china", "GB": "united kingdom", "DE": "germany", "FR": "france", "JP": "japan", "KR": "south korea", "SG": "singapore", "CA": "canada", "AU": "australia", "IN": "india", "HK": "hong kong", "TW": "taiwan", "NL": "netherlands", "CH": "switzerland", "SE": "sweden", "ES": "spain", "IT": "italy", "BR": "brazil", "RU": "russia"}
_CODE_TOPIC_RE = re.compile(r"\b(github|gitlab|npm|pnpm|cargo|pip|pypi|stackoverflow|python|rust|" r"typescript|javascript|golang|react|vue|docker|kubernetes|k8s|linux|" r"api|sdk|graphql|grpc|bug|error|traceback|compiler)\b" r"|(?:代码|函数|接口|报错|崩溃|源码|组件|版本号|仓库|异常|编译)", re.I)
_RESEARCH_TOPIC_RE = re.compile(r"\b(arxiv|paper|research|benchmark|ablation|dataset|neurips|icml|iclr|cvpr|acl|ieee)\b" r"|(?:论文|学术|评测|基准|消融实验|数据集|研报|文献)", re.I)
_FINANCE_TOPIC_RE = re.compile(r"\b(stock|shares|nasdaq|nyse|sec|10-k|10-q|earnings|revenue|market cap|valuation|ipo|dividend|ebitda)\b" r"|(?:财报|股价|营收|市值|估值|财季|分红|股票|证券|上市|净利润)", re.I)
_NEWS_TOPIC_RE = re.compile(r"\b(news|breaking|announced|announcement|press release|headline|coverage)\b" r"|(?:新闻|快讯|发布会|报道|最新消息|突发|头条)", re.I)
def resolve_country_code(raw: str) -> str | None:
    """将 ISO-2 代码或常见英文国名归一化为大写 alpha-2，无法识别返回 None。"""
    key = re.sub(r"\s+", " ", (raw or "").strip().lower()); return _COUNTRY_ALIASES.get(key)
def _strip_country_directive(text: str, ops: dict[str, Any]) -> str:
    def _sub(m: re.Match) -> str:
        kind = m.group(1).lower()
        tokens = m.group(2).strip().split()[:3]
        matched_val = ""
        resolved: str | None = None
        for n in range(len(tokens), 0, -1):
            cand = " ".join(tokens[:n])
            code = resolve_country_code(cand)
            if code:
                matched_val, resolved = cand, code
                break
        if not resolved:
            # `region:us-east-1` 等云区域标识（首 token 含数字）保留原文不吞；
            # 显式 `country:<词>` 无数字时按非法国家指令剥离并记入 invalid。
            if kind != "country" or not tokens or any(ch.isdigit() for ch in tokens[0]):
                return m.group(0)
            matched_val = tokens[0]
        cut_end = m.start(2) + len(matched_val)
        raw_directive = text[m.start():cut_end].strip()
        ops["dropped"].append(raw_directive)
        if resolved:
            ops["country"] = resolved
        else:
            ops["invalid"].append(raw_directive)
        # 必须归还 m.group(0) 中未被 matched_val 消耗的尾部词，避免吞掉紧随其后的英文检索词
        return " " + text[cut_end:m.end()]
    # re.sub 一次扫描所有匹配，避免 while+return 只剥离第一条、把第二条留在检索词里
    return _COUNTRY_RE.sub(_sub, text)
PUSHED_OPERATOR_KEYS: tuple[str, ...] = ("sites", "exclude_sites", "filetypes", "intitles", "inurls", "country", "langs", "after", "before")


def _append_unique_ci(bucket: list[str], value: str) -> None:
    """保序、大小写不敏感去重追加，避免重复 site:/-site:/lang: 膨胀查询与分裂缓存键。"""
    norm = value.strip()
    if not norm:
        return
    key = norm.lower()
    if not any(str(existing).lower() == key for existing in bucket):
        bucket.append(norm)


def parse_query_operators(query: str) -> tuple[str, dict[str, Any]]:
    """抽取查询操作符 → (clean_query, operators)。"""
    if not query or not isinstance(query, str): return (query or ""), _empty_ops()
    ops = _empty_ops(); text = _OPERATOR_OR_CHAIN_RE.sub(r"\1", query)
    def _take(match: re.Match) -> str:
        ops["dropped"].append(match.group(0).strip())
        return " "
    def _site_sub(m: re.Match) -> str:
        bucket = ops["exclude_sites"] if m.group(1) else ops["sites"]
        # 官方支持 `site:a.com,b.com` 逗号多站点；不能整体当单个 host 塞进单值 site 参数
        #（上游实测 site="kubernetes.io,github.com" 返回 200 但 0 结果）。
        for part in m.group(2).split(","):
            if not part.strip():
                continue
            _host, target, _path = site_parts(part)
            _append_unique_ci(bucket, target or part.strip())
        return _take(m)
    text = _SITE_RE.sub(_site_sub, text)
    def _lang_sub(m: re.Match) -> str:
        for x in m.group(1).split(","):
            tag = _primary_lang_tag(x)
            if tag:
                _append_unique_ci(ops["langs"], tag)
        return _take(m)
    text = _LANG_RE.sub(_lang_sub, text)
    def _filetype_sub(m: re.Match) -> str:
        # 逗号多值按「合法项 / 非法项」拆开记入 dropped，保证同一条 dropped 里同质（不会把合法 pdf 和非法 bad$ext 混在一起）
        prefix, raw_list = m.group(1), m.group(2).rstrip(_OPERATOR_VALUE_TRIM_CHARS)
        good: list[str] = []; bad: list[str] = []; tails: list[str] = []
        for part in raw_list.split(","):
            item = part.strip().lstrip(".")
            pm = _FILETYPE_PART_RE.match(item)
            ext = pm.group(1).lower() if pm else ""
            if pm and _is_filetype_ext(ext) and all("\u4e00" <= ch <= "\u9fff" for ch in pm.group(2)):
                _append_unique_ci(ops["filetypes"], ext)
                good.append(ext)
                if pm.group(2): tails.append(pm.group(2))
            elif item:
                bad.append(item)
                ops["invalid"].append(f"{prefix}{item}")
        for group in (good, bad):
            if group:
                ops["dropped"].append(f"{prefix}{','.join(group)}")
        return (" " + " ".join(tails) + " ") if tails else " "
    text = _FILETYPE_RE.sub(_filetype_sub, text)
    def _intitle_sub(m: re.Match) -> str:
        val = (m.group(1) if m.group(1) is not None else (m.group(2) or "").rstrip(_OPERATOR_VALUE_TRIM_CHARS)).strip()
        if val:
            _append_unique_ci(ops["intitles"], val)
        return _take(m)
    text = _INTITLE_RE.sub(_intitle_sub, text)
    def _inurl_sub(m: re.Match) -> str:
        val = (m.group(1) if m.group(1) is not None else (m.group(2) or "").rstrip(_OPERATOR_VALUE_TRIM_CHARS)).strip()
        if val:
            _append_unique_ci(ops["inurls"], val)
        return _take(m)
    text = _INURL_RE.sub(_inurl_sub, text)
    def _date_sub(m: re.Match) -> str:
        # 日期操作符只承诺四种形态（YYYY / YYYY-MM / YYYY-MM-DD / YYYYMMDD，见 usage.md；
        # 中文年月日先归一）。两步判定：先按形态排除非承诺长度（6/7/9+ 位纯数字、一位月、
        # 带时刻、带斜杠等），再按日历合法性排除 2026-13 / 2026-02-30 / 20261332。任一步
        # 不过就整条记 dropped、不写 ops、不留残词进检索词——此前正则先截前缀，
        # `after:202612266` 会因前 8 位 `20261226` 合法而静默放宽窗口、`6` 落进检索词，
        # 正是这里要避免的静默错值。
        val = _parse_operator_date(m.group(2).rstrip(_OPERATOR_VALUE_TRIM_CHARS))
        if val is None:
            ops["dropped"].append(m.group(0).strip())
            ops["invalid"].append(m.group(0).strip())
            return " "
        ops[m.group(1)] = val
        return _take(m)
    text = _DATE_RE.sub(_date_sub, text); text = _strip_country_directive(text, ops)
    def _excl_phrase_sub(m: re.Match) -> str:
        val = m.group(1).strip()
        if val: _append_unique_ci(ops["exclude_terms"], val)
        return _take(m)
    text = _EXCL_PHRASE_RE.sub(_excl_phrase_sub, text)
    def _excl_term_sub(m: re.Match) -> str:
        term = m.group(1).strip().rstrip(_OPERATOR_VALUE_TRIM_CHARS)
        # 放行 CLI 开关（`--amend` / `-m` / `-s` / `-it`）与纯单 ASCII 字符：否则 `"python -m pytest"` 会击穿 `.com`。
        if not term or term.startswith("-") or (term.isascii() and (len(term) == 1 or term.lower() in _EXCL_FLAG_STOPWORDS)): return m.group(0)
        _append_unique_ci(ops["exclude_terms"], term); return _take(m)
    # 保护双引号短语内部（如 `"gpt-4o -mini"`）不被当作排除词挖空
    quoted_spans: list[str] = []
    def _mask_quote(m: re.Match) -> str:
        quoted_spans.append(m.group(0))
        return f"\x00Q{len(quoted_spans) - 1}\x00"
    masked = re.sub(r'"[^"]*"', _mask_quote, text)
    masked = _EXCL_TERM_RE.sub(_excl_term_sub, masked)
    for idx, orig in enumerate(quoted_spans):
        masked = masked.replace(f"\x00Q{idx}\x00", orig)
    # 操作符剥离后紧贴其后的句读是剥离痕迹，一并清掉（规则见 _ORPHAN_PUNCT_RE）
    if ops["dropped"]:
        masked = _ORPHAN_PUNCT_RE.sub(" ", masked)
    clean = re.sub(r"\s+", " ", masked).strip(); return clean, ops


def _path_matches(url_path: str, path_prefix: str) -> bool:
    prefix = (path_prefix or "").rstrip("/")
    if not prefix:
        return True
    try:
        actual = urllib.parse.unquote(url_path or "").rstrip("/")
    except (UnicodeDecodeError, ValueError):
        actual = (url_path or "").rstrip("/")
    return actual == prefix or actual.startswith(prefix + "/")


def operator_cache_suffix(operators: dict[str, Any] | None, *, include_exclude_terms: bool = True) -> str:
    """把影响结果集的操作符拼成缓存键后缀；无操作符返回空串。

    引擎原始结果缓存只应包含真正下推给引擎的维度。``exclude_terms`` 在结果
    返回后过滤，外层组合缓存需要它，但单引擎缓存不需要。
    """
    ops = operators or {}
    parts: list[str] = []
    fields = [("sites", "site"), ("exclude_sites", "xsite"), ("filetypes", "ft"), ("intitles", "title"), ("inurls", "url")]
    if include_exclude_terms:
        fields.append(("exclude_terms", "not"))
    fields.append(("langs", "lang"))
    for key, tag in fields:
        vals = [str(v).strip() for v in (ops.get(key) or []) if isinstance(v, (str, int, float)) and str(v).strip()]
        if vals: parts.append(f"{tag}={','.join(vals)}")
    cc = str(ops.get("country") or "").strip().upper()
    if cc: parts.append(f"cc={cc}")
    return "".join(f"|{p}" for p in parts)
def serialize_query_operators(ops: dict[str, Any] | None) -> str:
    """把解析后的操作符还原成可再次解析的操作符串（parse_query_operators 的逆操作）。

    深度研究 / 广泛研究在入口解析一次（shift-left），扩词、桥接、跨语言溯源与
    工作包生成的子查询统一用本函数把作用域并回去；子查询再走 super_search 的
    正常解析路径下推给引擎——传播层与检索层共用同一份操作符契约，不另造参数面。
    """
    if not isinstance(ops, dict): return ""
    parts: list[str] = []
    for raw in ops.get("sites") or []:
        site = str(raw).strip()
        if site: parts.append(f"site:{site}")
    for raw in ops.get("exclude_sites") or []:
        site = str(raw).strip()
        if site: parts.append(f"-site:{site}")
    for raw in ops.get("exclude_terms") or []:
        term = str(raw).replace('"', "").strip()
        if not term: continue
        parts.append(f'-"{term}"' if (" " in term or "\t" in term) else f"-{term}")
    for raw in ops.get("filetypes") or []:
        ext = str(raw).strip().lstrip(".").lower()
        if ext: parts.append(f"filetype:{ext}")
    for raw in ops.get("intitles") or []:
        val = str(raw).replace('"', "").strip()
        if val: parts.append(f'intitle:"{val}"' if (" " in val or "\t" in val) else f"intitle:{val}")
    for raw in ops.get("inurls") or []:
        val = str(raw).replace('"', "").strip()
        if val: parts.append(f'inurl:"{val}"' if (" " in val or "\t" in val) else f"inurl:{val}")
    langs = [str(x).strip() for x in (ops.get("langs") or []) if str(x).strip()]
    if langs: parts.append(f"lang:{','.join(langs)}")
    for key in ("after", "before"):
        val = str(ops.get(key) or "").strip()
        if val: parts.append(f"{key}:{val}")
    country = str(ops.get("country") or "").strip()
    if country: parts.append(f"country:{country}")
    return " ".join(parts)
def attach_scope_to_query(query: str, scope_suffix: str) -> str:
    """把入口作用域后缀并到子查询文本尾部；同维冲突时入口作用域覆盖子查询。

    幂等按解析后的操作符集合逐项判定，不能拿后缀做裸子串匹配：``-site:a.com`` 与
    ``site:a.com.cn`` 都含子串 ``site:a.com``，却都没收住入口约束，整条跳过即静默丢约束。
    同维不同值时入口作用域是硬约束，必须覆盖子查询值——并集等于「哪个站点都行」，
    会把 industry 预设的 site:gov.cn 与用户的 site:example.com 稀释成站点并集（2027-01-02 实测）。
    """
    q = str(query or "").strip(); suffix = str(scope_suffix or "").strip()
    if not q or not suffix: return q
    clean, existing_ops = parse_query_operators(q)
    _missing_clean, missing_ops = parse_query_operators(suffix)
    override_keys = ("sites", "filetypes", "langs")
    union_keys = ("exclude_sites", "exclude_terms", "intitles", "inurls")
    scalar_keys = ("after", "before", "country")
    def _norm(ops: dict[str, Any], key: str) -> set[str]: return {str(v).lower() for v in (ops.get(key) or [])}
    has_conflict = any(_norm(existing_ops, k) and _norm(missing_ops, k) and _norm(existing_ops, k) != _norm(missing_ops, k) for k in override_keys) or any(missing_ops.get(k) and existing_ops.get(k) and missing_ops[k] != existing_ops[k] for k in scalar_keys)
    if has_conflict:
        merged_ops: dict[str, Any] = {k: list(missing_ops[k]) if missing_ops.get(k) else list(existing_ops[k]) for k in override_keys if missing_ops.get(k) or existing_ops.get(k)}
        for k in union_keys:
            combined: list[str] = []
            for v in (existing_ops.get(k) or []) + (missing_ops.get(k) or []): _append_unique_ci(combined, str(v))
            if combined: merged_ops[k] = combined
        merged_ops.update({k: (missing_ops.get(k) or existing_ops.get(k)) for k in scalar_keys if missing_ops.get(k) or existing_ops.get(k)})
        extra = serialize_query_operators(merged_ops)
        return f"{clean} {extra}".strip() if extra else clean
    delta: dict[str, Any] = {}
    for key in override_keys + union_keys:
        cur = _norm(existing_ops, key)
        vals = [v for v in (missing_ops.get(key) or []) if str(v).lower() not in cur]
        if vals: delta[key] = vals
    for key in scalar_keys:
        if missing_ops.get(key) and not existing_ops.get(key): delta[key] = missing_ops[key]
    extra = serialize_query_operators(delta)
    return f"{q} {extra}".strip() if extra else q
def fallback_query_from_operators(ops: dict[str, Any] | None) -> str:
    """纯操作符查询（clean_query 为空）时，从正向内容操作符提取兜底检索词。

    资深搜索用户常写 ``intitle:Transformer filetype:pdf`` 或 ``inurl:openapi.json``：
    ``intitles`` / ``inurls`` 的值本身就是核心主题词；提取它作检索词（同时保留完整
    operators 约束）可避免上游引擎因「无非操作符检索词」报 HTTP 400，也避免改写/
    恢复链把 ``intitle:`` 拆成字面词去搜。
    """
    if not isinstance(ops, dict):
        return ""
    terms: list[str] = []
    for key in ("intitles", "inurls"):
        for raw in ops.get(key) or []:
            val = str(raw).strip()
            if val and not any(t.lower() == val.lower() for t in terms):
                terms.append(val)
    return " ".join(terms)


def resolve_query_scope(query: str) -> tuple[str, str, dict[str, Any]]:
    """研究入口一次解析：返回 (干净主题, 可再解析的作用域后缀, 操作符字典)。

    shift-left：入口解析一次，扩词/桥接/跨语言溯源/工作包统一继承同一作用域，
    不再各自从原文里碰运气捡操作符——english anchor 会把 site: 当成唯一检索词
    发出空查询，对比拆分与问句拆分会把 site: 整条丢掉，子查询各自漂出域外。
    """
    clean, ops = parse_query_operators(query)
    topic = clean or fallback_query_from_operators(ops) or str(query or "").strip()
    return topic, serialize_query_operators(ops), ops
def attach_scope_to_items(items: list[dict[str, Any]], scope_suffix: str, key: str = "query") -> list[dict[str, Any]]:
    """把作用域后缀并到每个条目的 key 字段（子查询 query / 广泛研究轨道 question）。"""
    if not scope_suffix: return items
    out: list[dict[str, Any]] = []
    for item in items:
        raw = str(item.get(key) or "")
        scoped = attach_scope_to_query(raw, scope_suffix)
        out.append({**item, key: scoped} if scoped != raw else item)
    return out
def query_scope_report(scope_suffix: str, ops: dict[str, Any] | None) -> dict[str, Any]:
    """研究输出里的 query_scope 自明块：入口解析一次、所有子查询继承的凭据。"""
    o = ops or {}
    return {
        "applied": bool(scope_suffix), "suffix": scope_suffix,
        "sites": list(o.get("sites") or []), "exclude_sites": list(o.get("exclude_sites") or []),
        "exclude_terms": list(o.get("exclude_terms") or []),
        "filetypes": list(o.get("filetypes") or []),
        "intitles": list(o.get("intitles") or []),
        "inurls": list(o.get("inurls") or []),
        "langs": list(o.get("langs") or []),
        "after": o.get("after"), "before": o.get("before"), "country": o.get("country"),
        "dropped": list(o.get("dropped") or []),
        "note": "入口解析一次；扩词、桥接、跨语言溯源与工作包生成的每个子查询都继承同一作用域",
    }
OPERATOR_KINDS: tuple[str, ...] = ("site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl", "lang", "date", "country")
# 结果侧有后置兜底过滤的种类（唯一真源：pipeline_stages.apply_request_filters 的过滤项，
# 加 date 走 time_utils.apply_time_window）。只有这些种类才配用 post_filtered_only 声称
# 「没有引擎下推、结果靠结果侧过滤兜住」。
POST_FILTERED_OPERATOR_KINDS: frozenset[str] = frozenset(
    {"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl", "date"}
)
# 没有后置兜底的种类：lang 只进选源语言偏好（apply_lang_override），country 除原生下推外
# 无任何落点。二者无引擎支持时整条约束静默无效，必须由 not_enforced 点明，不能用
# post_filtered_only 冒充「全靠结果侧过滤」——那是把「没生效」说成「已兜底」。
PUSHDOWN_ONLY_OPERATOR_KINDS: frozenset[str] = frozenset(OPERATOR_KINDS) - POST_FILTERED_OPERATOR_KINDS
# 引擎 → 原生下推的操作符种类（唯一真源）。值来自 compile_provider_params 的实际
# 产出，由 tests/test_operator_contract.py 双向对拍（表里有而编译不产出、编译产出
# 而表里没有，都会红）。zhihu_global 在构建器内自带 Filter 表达式，compile 不经过它。
OPERATOR_PUSHDOWN: dict[str, frozenset[str]] = {
    "keenable": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl", "date"}),
    "keenable_free": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl", "date"}),
    "tavily": frozenset({"site", "exclude_site", "date", "lang", "country"}),
    "tavily_free": frozenset({"site", "exclude_site", "date", "lang", "country"}),
    "parallel": frozenset({"site", "exclude_site", "date"}),
    "exa": frozenset({"site", "exclude_site", "exclude_term", "date"}),
    "contextdev": frozenset({"site", "exclude_site", "date", "lang"}),
    "byted": frozenset({"site", "exclude_site", "date"}),
    "byted_global": frozenset({"site", "exclude_site", "filetype", "date"}),
    "firecrawl": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl", "date", "lang", "country"}),
    "you": frozenset({"date", "lang", "country"}),  # boost_domains 是加权不是硬过滤
    "deepseek_search": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl", "lang", "date"}),
    "brave": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl", "date", "lang", "country"}),
    "local_bing": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl"}),
    "so": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl"}),
    "shenma": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl"}),
    "mojeek": frozenset({"site", "exclude_site", "exclude_term", "intitle", "inurl"}),
    "fourget": frozenset({"site", "exclude_site", "exclude_term", "filetype", "intitle", "inurl"}),
    "bocha": frozenset({"date"}),
    "bocha_ai": frozenset({"date"}),
    "arxiv": frozenset({"date"}),
    "local_arxiv": frozenset({"date"}),
    "semantic_scholar": frozenset({"date"}),
    "openalex": frozenset({"date"}),
    "crossref": frozenset({"date"}),
    "hackernews": frozenset({"date"}),
    "zhihu_global": frozenset({"site"}),
}
# compile 不产出、但在构建器内自带原生下推的引擎（契约测试据此豁免反向对拍）。
BUILDER_SIDE_PUSHDOWN: frozenset[str] = frozenset({"zhihu_global"})


def engine_operator_support(engine: str) -> frozenset[str]:
    """引擎原生下推的操作符种类；未声明的引擎返回空集（只能全域召回 + 后置过滤）。"""
    return OPERATOR_PUSHDOWN.get(str(engine or "").strip().lower(), frozenset())


def describe_operators(ops: dict[str, Any] | None, engines: list[str] | None = None) -> dict[str, Any]:
    """查询操作符的对外回显（自明性）：生效的约束、剥离片段、没生效的指令、谁原生下推了它。

    pushed_down 列出原生收住至少一类约束的执行引擎；partial_pushdown 列出只覆盖部分约束种类、
    其余维度仍需后置过滤的引擎；post_filtered_only=true 表示没有任何引擎原生收住约束，
    且所有限制维度都有结果侧兜底过滤。lang / country 没有兜底过滤，无引擎下推时进
    not_enforced（这些维度实际未生效），此时 post_filtered_only 必须为 false。
    """
    o = ops if isinstance(ops, dict) else {}
    out: dict[str, Any] = {}
    for key in ("sites", "exclude_sites", "exclude_terms", "filetypes", "intitles", "inurls", "langs"):
        vals = [str(v) for v in (o.get(key) or []) if str(v).strip()]
        if vals: out[key] = vals
    for key in ("after", "before", "country"):
        if o.get(key): out[key] = str(o[key])
    if o.get("dropped"): out["stripped"] = [str(d) for d in o.get("dropped") or []]
    # 解析层在拒绝非法值时直接写 ops["invalid"]，不做事后从 dropped 反猜
    invalid = list(dict.fromkeys(str(t).strip() for t in (o.get("invalid") or []) if str(t).strip()))
    if invalid: out["invalid"] = invalid
    if not out:
        return {}
    kinds: set[str] = set()
    if o.get("sites"): kinds.add("site")
    if o.get("exclude_sites"): kinds.add("exclude_site")
    if o.get("exclude_terms"): kinds.add("exclude_term")
    if o.get("filetypes"): kinds.add("filetype")
    if o.get("intitles"): kinds.add("intitle")
    if o.get("inurls"): kinds.add("inurl")
    if o.get("langs"): kinds.add("lang")
    if o.get("after") or o.get("before"): kinds.add("date")
    if o.get("country"): kinds.add("country")
    if engines is not None:
        supported = [engine_operator_support(e) for e in engines]
        covered = set().union(*supported) if supported else set()
        pushed = [e for e, sup in zip(engines, supported) if sup & kinds]
        partial = [e for e in pushed if not kinds <= engine_operator_support(e)]
        out["pushed_down"] = pushed
        if partial:
            out["partial_pushdown"] = partial
        # 既无引擎原生支持、又无结果侧兜底的维度：约束实际未生效，必须点明。
        unenforced = sorted((kinds & PUSHDOWN_ONLY_OPERATOR_KINDS) - covered)
        if unenforced:
            out["not_enforced"] = unenforced
        # 只有「无引擎原生下推、且每个限制维度都有结果侧兜底」才配称 post_filtered_only；
        # 存在未生效维度（not_enforced）时不得同时声称「已全部兜底」（与 schema / usage 契约一致）。
        out["post_filtered_only"] = bool(kinds) and not pushed and not unenforced
    return out
def filter_results_by_sites(results: list[dict[str, Any]], sites: list[str] | None, exclude_sites: list[str] | None = None) -> tuple[list[dict[str, Any]], int]:
    """按 site:/-site: 后置过滤结果，返回 (保留项, 剔除数)。"""
    include = [s for s in (sites or []) if isinstance(s, str) and s.strip()]; exclude = [s for s in (exclude_sites or []) if isinstance(s, str) and s.strip()]
    if not include and not exclude: return results, 0
    # 预解析站点规则，避免在结果内层循环重复调用 site_parts
    inc_rules = [((site_parts(s)[0] or s.lower()).strip("."), site_parts(s)[2]) for s in include]
    exc_rules = [((site_parts(s)[0] or s.lower()).strip("."), site_parts(s)[2]) for s in exclude]
    kept: list[dict[str, Any]] = []
    dropped = 0
    for r in results:
        if not isinstance(r, dict): kept.append(r); continue
        url = str(r.get("url") or "")
        if not url: kept.append(r); continue
        try:
            parsed_url = urllib.parse.urlsplit(url)
            host = (parsed_url.hostname or "").lower().strip(".")
            url_path = parsed_url.path or ""
        except ValueError:
            host = ""
            url_path = ""
        if inc_rules and not any(
            sh and (host == sh or host.endswith("." + sh)) and _path_matches(url_path, sp)
            for sh, sp in inc_rules
        ):
            dropped += 1; continue
        if exc_rules and any(
            sh and (host == sh or host.endswith("." + sh)) and _path_matches(url_path, sp)
            for sh, sp in exc_rules
        ):
            dropped += 1; continue
        kept.append(r)
    return kept, dropped
def filter_results_by_filetypes(results: list[dict[str, Any]], filetypes: list[str] | None) -> tuple[list[dict[str, Any]], int]:
    """按 filetype:/ext: 后置过滤结果（URL 路径后缀或学术 PDF 路径），返回 (保留项, 剔除数)。"""
    exts = [str(e).strip().lstrip(".").lower() for e in (filetypes or []) if str(e).strip()]
    if not exts:
        return results, 0
    kept: list[dict[str, Any]] = []
    dropped = 0
    for r in results:
        if not isinstance(r, dict):
            kept.append(r); continue
        url = str(r.get("url") or "")
        if not url:
            kept.append(r); continue
        try:
            parsed = urllib.parse.urlsplit(url)
            path = urllib.parse.unquote(parsed.path or "").lower()
            qs = (parsed.query or "").lower()
        except (ValueError, UnicodeDecodeError):
            path = url.lower(); qs = ""
        matched = False
        for ext in exts:
            if path.endswith(f".{ext}"):
                matched = True; break
            if ext == "pdf" and ("/pdf/" in path or path.endswith("/pdf") or "format=pdf" in qs or "type=pdf" in qs):
                matched = True; break
        if not matched:
            dropped += 1; continue
        kept.append(r)
    return kept, dropped


def filter_results_by_intitles(results: list[dict[str, Any]], intitles: list[str] | None) -> tuple[list[dict[str, Any]], int]:
    """按 intitle: 后置过滤结果（标题须包含全部约束词），返回 (保留项, 剔除数)。"""
    terms = [str(t).strip().lower() for t in (intitles or []) if str(t).strip()]
    if not terms:
        return results, 0
    kept: list[dict[str, Any]] = []
    dropped = 0
    for r in results:
        if not isinstance(r, dict):
            kept.append(r); continue
        title = str(r.get("title") or "").lower()
        if not all(t in title for t in terms):
            dropped += 1; continue
        kept.append(r)
    return kept, dropped


def filter_results_by_inurls(results: list[dict[str, Any]], inurls: list[str] | None) -> tuple[list[dict[str, Any]], int]:
    """按 inurl: 后置过滤结果（URL 须包含全部约束片段），返回 (保留项, 剔除数)。"""
    terms = [str(t).strip().lower() for t in (inurls or []) if str(t).strip()]
    if not terms:
        return results, 0
    kept: list[dict[str, Any]] = []
    dropped = 0
    for r in results:
        if not isinstance(r, dict):
            kept.append(r); continue
        url = str(r.get("url") or "")
        if not url:
            kept.append(r); continue
        try:
            decoded = urllib.parse.unquote(url).lower()
        except (ValueError, UnicodeDecodeError):
            decoded = url.lower()
        if not all(t in decoded for t in terms):
            dropped += 1; continue
        kept.append(r)
    return kept, dropped


def _empty_ops() -> dict[str, Any]: return {"sites": [], "exclude_sites": [], "exclude_terms": [], "filetypes": [], "intitles": [], "inurls": [], "langs": [], "country": None, "after": None, "before": None, "dropped": [], "invalid": []}
def classify_hint_topic(query: str, sites: list[str] | None = None) -> str:
    """零 LLM 轻量主题判定：code / research / finance / news / general。"""
    site_set = [str(s).lower() for s in (sites or [])]
    if any(any(d in s for d in ("github.com", "gitlab.com", "stackoverflow.com")) for s in site_set): return "code"
    if _CODE_TOPIC_RE.search(query or ""): return "code"
    if any("arxiv.org" in s for s in site_set) or _RESEARCH_TOPIC_RE.search(query or ""): return "research"
    if _FINANCE_TOPIC_RE.search(query or ""): return "finance"
    if _NEWS_TOPIC_RE.search(query or ""): return "news"
    return "general"
def is_evergreen_tech_query(query: str, sites: list[str] | None = None) -> bool:
    """常青技术/学术查询保护：非新闻场景不因 latest/recent 等词被误加短时效截断。"""
    topic = classify_hint_topic(query, sites); return topic in ("code", "research")
def _norm_ymd(raw: Any, *, is_upper: bool = False) -> str | None:
    """把年份、月份、ISO 时刻或 epoch 统一成上游日期参数需要的 YYYY-MM-DD。

    ``is_upper=True``（before / until 上界）复用 ``normalize_time_window``，
    将粗粒度 YYYY / YYYY-MM 锚定到年末/月末（2025 → 2025-12-31，2026-02 → 2026-02-28），
    与本地时间窗后过滤口径完全一致，避免上游引擎直接丢弃整年/整月结果。
    """
    if raw in (None, ""):
        return None
    from time_utils import normalize_time_window, parse_time_value

    if is_upper:
        _s_iso, iso, _s_ts, ts = normalize_time_window(None, str(raw))
    else:
        iso, ts = parse_time_value(raw)
    if ts is None or not iso:
        return None
    match = re.match(r"^\d{4}-\d{2}-\d{2}", iso)
    return match.group(0) if match else None
def _compile_search_dork_query(
    query: str,
    *,
    sites: list[str] = (),
    excl_sites: list[str] = (),
    exclude_terms: list[str] = (),
    filetypes: list[str] = (),
    intitles: list[str] = (),
    inurls: list[str] = (),
) -> str | None:
    """将标准检索操作符编译回原生查询串（供支持 Google/Bing 语法的免费与付费引擎复用）。

    空检索词不拼纯操作符串，避免上游 400 或退化成搜站点名。
    """
    base_q = str(query or "").strip()
    if not base_q:
        return None
    lowered_q = base_q.lower()
    terms: list[str] = []
    if sites:
        missing_sites = [s for s in sites if f"site:{s.lower()}" not in lowered_q]
        if missing_sites:
            joined = " OR ".join(f"site:{s}" for s in missing_sites)
            terms.append(f"({joined})" if len(missing_sites) > 1 else joined)
    for s in excl_sites:
        tok = f"-site:{s}"
        if tok.lower() not in lowered_q:
            terms.append(tok)
    for raw_term in exclude_terms:
        term = str(raw_term or "").strip()
        if not term:
            continue
        tok = f'-"{term.replace(chr(34), "")}"' if (" " in term or "\t" in term) else f"-{term}"
        if tok.lower() not in lowered_q:
            terms.append(tok)
    if filetypes:
        missing_ft = [ft for ft in filetypes if f"filetype:{ft.lower()}" not in lowered_q]
        if missing_ft:
            joined = " OR ".join(f"filetype:{ft}" for ft in missing_ft)
            terms.append(f"({joined})" if len(missing_ft) > 1 else joined)
    for raw_t in intitles:
        val = str(raw_t or "").replace('"', "").strip()
        if not val:
            continue
        tok = f'intitle:"{val}"' if (" " in val or "\t" in val) else f"intitle:{val}"
        if tok.lower() not in lowered_q:
            terms.append(tok)
    for raw_u in inurls:
        val = str(raw_u or "").replace('"', "").strip()
        if not val:
            continue
        tok = f'inurl:"{val}"' if (" " in val or "\t" in val) else f"inurl:{val}"
        if tok.lower() not in lowered_q:
            terms.append(tok)
    if not terms:
        return None
    return f"{base_q} " + " ".join(terms)


def compile_provider_params(engine: str, query: str, *, operators: dict[str, Any] | None = None, since: str | None = None, until: str | None = None, depth: str = "fast") -> dict[str, Any]:
    """将统一操作符与意图提示编译为目标引擎的原生请求参数（零 LLM、纯函数）。"""
    ops = operators if isinstance(operators, dict) else {}
    sites: list[str] = []
    site_domains: list[str] = []
    for raw in ops.get("sites") or []:
        if not str(raw).strip():
            continue
        host, target, _path = site_parts(raw)
        norm_site = target or str(raw).strip()
        if any(s.lower() == norm_site.lower() for s in sites):
            continue
        sites.append(norm_site)
        norm_dom = host or target or str(raw).strip().lower()
        if norm_dom not in site_domains:
            site_domains.append(norm_dom)
    excl_sites: list[str] = []
    excl_domains: list[str] = []
    for raw in ops.get("exclude_sites") or []:
        if not str(raw).strip():
            continue
        host, target, _path = site_parts(raw)
        norm_excl = target or str(raw).strip()
        if any(s.lower() == norm_excl.lower() for s in excl_sites):
            continue
        excl_sites.append(norm_excl)
        norm_dom = host or target or str(raw).strip().lower()
        if norm_dom not in excl_domains:
            excl_domains.append(norm_dom)
    langs = [str(x).strip().lower() for x in (ops.get("langs") or []) if str(x).strip()]
    exclude_terms = [str(x).strip() for x in (ops.get("exclude_terms") or []) if str(x).strip()]
    filetypes = [str(x).strip().lstrip(".").lower() for x in (ops.get("filetypes") or []) if str(x).strip()]
    intitles = [str(x).strip() for x in (ops.get("intitles") or []) if str(x).strip()]
    inurls = [str(x).strip() for x in (ops.get("inurls") or []) if str(x).strip()]
    country = str(ops.get("country") or "").strip().upper() or None; after = _norm_ymd(since or ops.get("after")); before = _norm_ymd(until or ops.get("before"), is_upper=True)
    topic = classify_hint_topic(query, site_domains); eng = (engine or "").strip().lower()
    out: dict[str, Any] = {}
    if eng == "exa":
        cat_map = {"research": "publication", "news": "news", "finance": "financial report"}
        if topic in cat_map: out["category"] = cat_map[topic]
        if site_domains: out["includeDomains"] = site_domains
        if excl_domains: out["excludeDomains"] = excl_domains
        # Exa includeText / excludeText 是全文匹配而非标题匹配：includeText 不能替代 intitle
        #（会误杀标题命中但正文未出现该词的页面），intitle 交由后置标题过滤兜底。
        if exclude_terms:
            exc = " ".join(exclude_terms[0].split()[:5]).strip()
            if exc: out["excludeText"] = [exc]
        if after: out["startPublishedDate"] = f"{after}T00:00:00.000Z"
        if before: out["endPublishedDate"] = f"{before}T23:59:59.999Z"
        # userLocation 是用户地理位置（本地化偏置）而非国家硬过滤，不在此下推 country
        return out
    if eng in ("tavily", "tavily_free"):
        if topic in ("news", "finance"): out["topic"] = topic
        if site_domains: out["include_domains"] = site_domains
        if excl_domains: out["exclude_domains"] = excl_domains
        if after: out["start_date"] = after
        if before: out["end_date"] = before
        if country and country in _TAVILY_COUNTRY_NAME: out["country"] = _TAVILY_COUNTRY_NAME[country]
        if langs: out["language"] = langs[0]
        return out
    if eng == "parallel":
        policy: dict[str, Any] = {}
        if site_domains: policy["include_domains"] = site_domains
        if excl_domains: policy["exclude_domains"] = excl_domains
        if after: policy["after_date"] = after
        if before: policy["before_date"] = before
        if policy: out["source_policy"] = policy
        return out
    if eng == "you":
        if site_domains: out["boost_domains"] = site_domains
        if country: out["country"] = country
        if langs: out["language"] = langs[0]
        if after or before:
            lo = after or "1970-01-01"
            hi = before or time.strftime("%Y-%m-%d")
            out["freshness"] = f"{lo}to{hi}"
        return out
    if eng == "contextdev":
        if site_domains: out["includeDomains"] = site_domains
        if excl_domains: out["excludeDomains"] = excl_domains
        if langs: out["languages"] = langs
        date = {k: v for k, v in (("from", after), ("to", before)) if v}
        if date: out["date"] = date
        return out
    if eng in ("keenable", "keenable_free"):
        # Keenable 的 site 参数是单值，但接受 host/path；多站点要写进 query 的
        # `(site:a OR site:b)`。exclude_domains 只接受 host，路径排除必须保留为
        # 查询内 `-site:host/path`，不能把整条路径误当成域名参数。
        query_terms: list[str] = []
        host_exclusions: list[str] = []
        path_exclusions: list[str] = []
        for target in excl_sites:
            host, normalized, path_prefix = site_parts(target)
            if path_prefix:
                path_exclusions.append(f"-site:{normalized}")
            else:
                host_exclusions.append(host or normalized)

        use_query_sites = len(sites) > 1 or bool(path_exclusions)
        if len(sites) > 1:
            joined = " OR ".join(f"site:{target}" for target in sites)
            query_terms.append(f"({joined})")
        elif sites and path_exclusions:
            query_terms.append(f"site:{sites[0]}")
        query_terms.extend(path_exclusions)

        if sites and not use_query_sites:
            out["site"] = sites[0]
        # 其余查询内操作符（filetype / intitle / inurl / -term）与多站点/路径排除一并下推。
        extra_dork = _compile_search_dork_query(
            query,
            exclude_terms=exclude_terms,
            filetypes=filetypes,
            intitles=intitles,
            inurls=inurls,
        )
        # 空检索词不能拼出纯 `-site:` / 多站点操作符查询：Keenable 对纯排除词直接
        # 返回 400，纯 site: 会退化成搜站点名。无检索词时只下推参数类约束，其余留后置过滤。
        if (query_terms or extra_dork) and str(query or "").strip():
            base_with_dork = extra_dork or str(query).strip()
            out["query"] = (f"{base_with_dork} " + " ".join(query_terms)).strip() if query_terms else base_with_dork
        if host_exclusions:
            out["exclude_domains"] = host_exclusions
        if after: out["published_after"] = after
        if before: out["published_before"] = before
        return out
    if eng in ("bocha", "bocha_ai"):
        if after or before:
            lo = after or "1970-01-01"
            hi = before or time.strftime("%Y-%m-%d")
            out["freshness"] = f"{lo}..{hi}"
        return out
    if eng == "brave":
        if after or before:
            lo = after or "1970-01-01"
            hi = before or time.strftime("%Y-%m-%d")
            out["freshness"] = f"{lo}to{hi}"
        if country: out["country"] = country
        if langs: out["search_lang"] = langs[0]
        dork = _compile_search_dork_query(
            query, sites=sites, excl_sites=excl_sites, exclude_terms=exclude_terms,
            filetypes=filetypes, intitles=intitles, inurls=inurls,
        )
        if dork: out["q"] = dork
        return out
    if eng in ("local_bing", "so", "shenma"):
        dork = _compile_search_dork_query(
            query, sites=sites, excl_sites=excl_sites, exclude_terms=exclude_terms,
            filetypes=filetypes, intitles=intitles, inurls=inurls,
        )
        if dork: out["q"] = dork
        return out
    if eng == "mojeek":
        dork = _compile_search_dork_query(
            query, sites=sites, excl_sites=excl_sites, exclude_terms=exclude_terms,
            intitles=intitles, inurls=inurls,
        )
        if dork: out["q"] = dork
        return out
    if eng == "fourget":
        dork = _compile_search_dork_query(
            query, sites=sites, excl_sites=excl_sites, exclude_terms=exclude_terms,
            filetypes=filetypes, intitles=intitles, inurls=inurls,
        )
        if dork: out["s"] = dork
        return out
    if eng == "openalex":
        clauses = []
        if after: clauses.append(f"from_publication_date:{after}")
        if before: clauses.append(f"to_publication_date:{before}")
        if clauses: out["filter"] = ",".join(clauses)
        return out
    if eng == "crossref":
        clauses = []
        if after: clauses.append(f"from-pub-date:{after}")
        if before: clauses.append(f"until-pub-date:{before}")
        if clauses: out["filter"] = ",".join(clauses)
        return out
    if eng in ("byted", "byted_global"):
        # 火山引擎 web_search / global_search 原生支持 TimeRange（YYYY-MM-DD..YYYY-MM-DD）与 Filter.Sites / BlockHosts；
        # global_search 另支持 Query 内 filetype: 语法。
        if after or before:
            lo = after or "1970-01-01"
            hi = before or time.strftime("%Y-%m-%d")
            out["TimeRange"] = f"{lo}..{hi}"
        flt: dict[str, str] = {}
        if site_domains: flt["Sites"] = "|".join(site_domains)
        if excl_domains: flt["BlockHosts"] = "|".join(excl_domains)
        if flt: out["Filter"] = flt
        if eng == "byted_global" and filetypes:
            dork = _compile_search_dork_query(query, filetypes=filetypes)
            if dork: out["Query"] = dork
        return out
    if eng == "firecrawl":
        # Firecrawl v2 /search 原生支持 tbs（Google cdr 格式时间窗）、country、lang 与查询内标准检索操作符。
        if after or before:
            tbs_parts = ["cdr:1"]
            if after:
                y, m, d = after.split("-")
                tbs_parts.append(f"cd_min:{m}/{d}/{y}")
            if before:
                y, m, d = before.split("-")
                tbs_parts.append(f"cd_max:{m}/{d}/{y}")
            out["tbs"] = ",".join(tbs_parts)
        if country: out["country"] = country
        if langs: out["lang"] = langs[0]
        dork = _compile_search_dork_query(
            query, sites=sites, excl_sites=excl_sites, exclude_terms=exclude_terms,
            filetypes=filetypes, intitles=intitles, inurls=inurls,
        )
        if dork: out["query"] = dork
        return out
    if eng == "hackernews":
        # Algolia HN Search API 原生支持 numericFilters=created_at_i>=<ts>,created_at_i<=<ts>。
        if after or before:
            from time_utils import normalize_time_window
            _s_iso, _u_iso, s_ts, u_ts = normalize_time_window(after, before)
            nf: list[str] = []
            if s_ts is not None: nf.append(f"created_at_i>={int(s_ts)}")
            if u_ts is not None: nf.append(f"created_at_i<={int(u_ts)}")
            if nf: out["numericFilters"] = ",".join(nf)
        return out
    if eng in ("arxiv", "local_arxiv"):
        # arXiv Atom API 原生支持 search_query 内的 submittedDate:[YYYYMMDD0000 TO YYYYMMDD2359]。
        if after or before:
            lo = (after.replace("-", "") + "0000") if after else "199108010000"
            hi = (before.replace("-", "") + "2359") if before else (time.strftime("%Y%m%d") + "2359")
            out["submittedDate"] = f"[{lo} TO {hi}]"
        return out
    if eng == "semantic_scholar":
        # Semantic Scholar Graph API v1 原生支持 year=YYYY-YYYY / YYYY- / -YYYY / YYYY。
        if after or before:
            y_lo = after[:4] if after else ""
            y_hi = before[:4] if before else ""
            if y_lo and y_hi:
                out["year"] = y_lo if y_lo == y_hi else f"{y_lo}-{y_hi}"
            elif y_lo:
                out["year"] = f"{y_lo}-"
            elif y_hi:
                out["year"] = f"-{y_hi}"
        return out
    if eng == "deepseek_search":
        # DeepSeek Search 原生支持查询内操作符：
        # site:a OR site:b / -site:a / -词 / -"短语" / "短语" / filetype: / intitle: / inurl: / lang:zh,en / after:YYYY-MM-DD / before:YYYY-MM-DD。
        base_q = str(query or "").strip()
        lowered_q = base_q.lower()
        dork = _compile_search_dork_query(
            base_q, sites=sites, excl_sites=excl_sites, exclude_terms=exclude_terms,
            filetypes=filetypes, intitles=intitles, inurls=inurls,
        )
        extra_terms: list[str] = []
        if langs and "lang:" not in lowered_q:
            extra_terms.append(f"lang:{','.join(langs)}")
        if after and "after:" not in lowered_q:
            extra_terms.append(f"after:{after}")
        if before and "before:" not in lowered_q:
            extra_terms.append(f"before:{before}")
        if (dork or extra_terms) and base_q:
            compiled_q = dork or base_q
            out["query"] = (f"{compiled_q} " + " ".join(extra_terms)).strip() if extra_terms else compiled_q
        return out
    return out
def format_exa_notices(notices: Any) -> str | None:
    """将 Exa 3.0 响应中的 notices 扁平化为单行模型可读提示（去重、容错）。"""
    if not isinstance(notices, list) or not notices: return None
    lines: list[str] = []
    for n in notices:
        line = ""
        if isinstance(n, str): line = n.strip()
        elif isinstance(n, dict):
            for key in ("message", "description", "text", "notice"):
                val = n.get(key)
                if isinstance(val, str) and val.strip(): line = val.strip(); break
        if line and line not in lines: lines.append(line)
    return f"Exa: {' | '.join(lines)}" if lines else None
