#!/usr/bin/env python3
"""route_domains.py — 域规则的唯一实现：声明、匹配、精度守卫。"""
from __future__ import annotations
import re
from typing import Any
from config import get_domains
_ZH_LANG_GATED_DOMAINS = frozenset({
    "chinese_general", "local_chinese", "chinese_tech_deep",
    "cn_tech_community", "zhihu_content", "zhihu_hot_list",
    "wechat_search", "cn_encyclopedia", "cn_ai_news",
    "moegirl", "juejin", "bilibili", "weibo",
    "gov_policy", "baidu_baike", "medical",
})
_compiled_domains: list[dict[str, Any]] | None = None
_compiled_domains_id: tuple | None = None  # (name, patterns/exclude_if 内容指纹)
_compiled_domains_ref: int | None = None
_anchor_matcher: Any = None
_anchor_to_domains: dict[str, list[int]] = {}
_anchor_first_char_lens: dict[str, list[int]] = {}
_unconstrained_domains: set[int] = set()
_ANCHOR_LOOKAROUND_RE = re.compile(r"\(\?[=!<][^()]*\)")
_ANCHOR_OPT_GROUP_RE = re.compile(r"\((?:\?:)?[^()]+\)(?:\?|\*|\{0,[^}]*\})")
_ANCHOR_CHARSET_RE = re.compile(r"\[(?:\\.|[^\]\\])*\]\??\*?\+?(?:\{\d+,?\d*\})?")
_ANCHOR_ESCAPE_RE = re.compile(r"\\[wWdDsSbB]|\\.")
_ANCHOR_OPT_CHAR_RE = re.compile(r"[^()|\\]\?|\.\*|\.\+|\.\?")
_ANCHOR_QUANT_RE = re.compile(r"\{\d+,?\d*\}")
_ANCHOR_INNER_GROUP_RE = re.compile(r"\((?:\?:)?([^()]+)\)")
_ANCHOR_RUN_RE = re.compile(
    r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]{1,}"
    r"|[a-zA-Z0-9_\-\.\u00c0-\u024f\u0400-\u04ff\u0600-\u06ff\u0590-\u05ff\u0e00-\u0e7f]{2,}"
)

def _split_top_level_pipe(s: str) -> list[str]:
    parts: list[str] = []
    depth = 0; in_br = False; escape = False
    cur: list[str] = []
    for ch in s:
        if escape:
            cur.append(ch); escape = False; continue
        if ch == "\\":
            cur.append(ch); escape = True; continue
        if ch == "[" and not in_br:
            in_br = True
        elif ch == "]" and in_br:
            in_br = False
        elif not in_br:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "|" and depth == 0:
                parts.append("".join(cur)); cur = []; continue
        cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts

def _extract_anchors(src: Any, _depth: int = 0) -> set[str] | None:
    """从正则源码中提取一组必须包含其一的字面锚点词集合（全小写）。"""
    if not isinstance(src, str) or not src or _depth > 3:
        return None
    s = re.sub(r"^\(\?[a-zA-Z]+\)", "", src.strip())
    while s.startswith("(") and s.endswith(")"):
        inner = s[1:-1]
        if len(_split_top_level_pipe(inner)) >= 1 and inner.count("(") == inner.count(")"):
            d = 0; ok = True
            for ch in inner:
                if ch == "(":
                    d += 1
                elif ch == ")":
                    d -= 1
                    if d < 0:
                        ok = False; break
            if ok and d == 0:
                s = inner; continue
        break
    if s.startswith("?:"):
        s = s[2:]
    parts = _split_top_level_pipe(s)
    if not parts:
        return None
    anchors: set[str] = set()
    for part in parts:
        p_no_la = _ANCHOR_LOOKAROUND_RE.sub(" ", part); p_no_opt_grp = _ANCHOR_OPT_GROUP_RE.sub(" ", p_no_la); p_outside = re.sub(r"\([^()]*\)", " ", p_no_opt_grp)
        while "(" in p_outside and ")" in p_outside:
            p_outside_next = re.sub(r"\([^()]*\)", " ", p_outside)
            if p_outside_next == p_outside:
                break
            p_outside = p_outside_next
        p_clean = _ANCHOR_CHARSET_RE.sub(" ", p_outside); p_clean = _ANCHOR_ESCAPE_RE.sub(" ", p_clean); p_clean = _ANCHOR_OPT_CHAR_RE.sub(" ", p_clean); p_clean = _ANCHOR_QUANT_RE.sub(" ", p_clean); runs = _ANCHOR_RUN_RE.findall(p_clean)
        valid = [v for v in (r.strip(".-_").lower() for r in runs) if len(v) >= 2]
        if valid:
            anchors.add(max(valid, key=len)); continue
        found_grp = False
        for m_grp in _ANCHOR_INNER_GROUP_RE.finditer(p_no_opt_grp):
            grp_anc = _extract_anchors(m_grp.group(1), _depth + 1)
            if grp_anc:
                anchors.update(grp_anc); found_grp = True; break
        if not found_grp:
            return None
    return anchors if anchors else None

def _init_anchor_index(compiled: list[dict[str, Any]], dom_fp: tuple | None = None) -> None:
    """初始化全局锚点字典索引（带磁盘缓存）。"""
    global _anchor_matcher, _anchor_to_domains, _anchor_first_char_lens, _unconstrained_domains
    cache_path = None
    if dom_fp is not None:
        try:
            import os, pickle
            from pathlib import Path
            croot = os.environ.get("ARGO_STATE_DIR", "").strip() or os.path.join(
                os.environ.get("XDG_CACHE_HOME", "").strip() or os.path.expanduser("~/.cache"),
                "unified-search",
            )
            cache_path = Path(croot) / "domain_anchors.pkl"
            if cache_path.exists():
                blob = pickle.loads(cache_path.read_bytes())
                if isinstance(blob, tuple) and len(blob) == 5 and blob[0] == (1, dom_fp):
                    _, _anchor_matcher, _anchor_to_domains, _anchor_first_char_lens, _unconstrained_domains = blob; return
        except Exception:
            pass
    _anchor_to_domains, _anchor_first_char_lens, _unconstrained_domains = {}, {}, set()
    all_anchors: set[str] = set()
    for idx, domain in enumerate(compiled):
        entries = _pattern_entries(domain)
        if not entries:
            _unconstrained_domains.add(idx); continue
        dom_anchors: set[str] = set()
        unconstrained = False
        for p in entries:
            match_src, _ = _split_pattern_entry(p); anc = _extract_anchors(match_src)
            if anc is None:
                unconstrained = True; break
            dom_anchors.update(anc)
        if unconstrained or not dom_anchors:
            _unconstrained_domains.add(idx)
        else:
            for term in dom_anchors:
                _anchor_to_domains.setdefault(term, []).append(idx); all_anchors.add(term)
    if all_anchors:
        by_fc: dict[str, set[int]] = {}
        for t in all_anchors:
            by_fc.setdefault(t[0], set()).add(len(t))
        _anchor_first_char_lens = {k: sorted(v, reverse=True) for k, v in by_fc.items()}
        _anchor_matcher = True
    else:
        _anchor_matcher = None
    if cache_path is not None:
        try:
            import pickle
            cache_path.parent.mkdir(parents=True, exist_ok=True); tmp = cache_path.with_suffix(".pkl.tmp")
            tmp.write_bytes(pickle.dumps(
                ((1, dom_fp), _anchor_matcher, _anchor_to_domains, _anchor_first_char_lens, _unconstrained_domains),
                protocol=pickle.HIGHEST_PROTOCOL,
            ))
            tmp.replace(cache_path)
        except Exception:
            pass

def _get_candidate_domain_indices(query: str) -> set[int] | None:
    """通过锚点字典快速扫描返回候选域索引集合；无索引时返回 None。

    零漏检契约：每个位置枚举全部命中的锚点长度并逐字符前进（不做最长贪心截断），
    防止较长锚点（如 `大模型`/`datasets`/`市场快讯`）遮蔽其真子串锚点对应的其他域。
    """
    if not _anchor_matcher:
        return None
    candidates = set(_unconstrained_domains); q_low = query.lower(); qn = len(q_low); fc_map = _anchor_first_char_lens; a2d = _anchor_to_domains
    for i in range(qn):
        lens = fc_map.get(q_low[i])
        if not lens:
            continue
        rem = qn - i
        for ln in lens:
            if ln <= rem:
                doms = a2d.get(q_low[i:i + ln])
                if doms:
                    candidates.update(doms)
    return candidates

class _LazyRegex:
    """惰性正则包装：仅在 match 命中后首次 .search() 时编译并缓存，兼容 re.Pattern.search 契约。"""
    __slots__ = ("pattern", "_compiled", "_ready")

    def __init__(self, src: str) -> None:
        self.pattern = src
        self._compiled: Any = None
        self._ready = False

    def search(self, text: str) -> Any:
        if not self._ready:
            self._compiled = _try_compile(self.pattern)
            self._ready = True
        return self._compiled.search(text) if self._compiled is not None else None


def _ensure_domain_compiled(domain: dict[str, Any]) -> list[tuple[Any, Any]]:
    """按需编译单个域的触发词正则（unless 宏经 _LazyRegex 延后到 match 命中时编译）。"""
    rules = domain.get("_rules")
    if rules is not None:
        return rules
    rules = []
    for p in _pattern_entries(domain):
        match_src, unless_src = _split_pattern_entry(p); match_re = _try_compile(match_src)
        if match_re is None:
            continue  # 触发词写坏 → 丢这一条（与旧行为一致）
        unless_obj = _LazyRegex(unless_src) if isinstance(unless_src, str) and unless_src else None
        rules.append((match_re, unless_obj))
    intent_src = domain.get("intent_required")
    domain["_intent"] = (
        _LazyRegex(intent_src) if isinstance(intent_src, str) and intent_src else None
    )
    domain["_rules"] = rules; return rules

def _compile_domain_patterns(domains: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把域声明编译成可执行形态（`_rules` = (触发词, 该词的否决词|None) 列表）。"""
    compiled = []
    for idx, domain in enumerate(domains):
        entry = {**domain, "_idx": idx, "_rules": None, "_intent": None}
        _ensure_domain_compiled(entry); compiled.append(entry)
    return compiled
_PATTERN_CACHE: dict[str, Any] = {}

def _try_compile(src: Any) -> Any:
    """编译域规则并跨域复用编译结果（避免共享 @宏 与重复正则反复编译）。"""
    if not isinstance(src, str) or not src:
        return None
    cached = _PATTERN_CACHE.get(src)
    if cached is not None:
        return None if cached is False else cached
    try:
        compiled = re.compile(src)
    except re.error:
        _PATTERN_CACHE[src] = False
        return None
    _PATTERN_CACHE[src] = compiled
    return compiled

def _pattern_entries(domain: dict[str, Any]) -> list[Any]:
    patterns = domain.get("patterns", [])
    if isinstance(patterns, str):
        return []
    return list(patterns) if isinstance(patterns, list) else []
_UNLESS_MACROS: dict[str, str] = {
    "@commercial_market": (
        r"(?i)(市场规模|市场份额|销售额|营收|市值|融资|财报|竞争格局|集采|医保|报销|"
        r"价格|多少钱|商业化|市场预测|行情|股价|龙头股|概念股|"
        r"market\s+size|market\s+share|sales|revenue|valuation|market\s+forecast|pricing)"
    ),
    "@compare_or_award": (
        r"(?i)(区别|比较|对比|怎么选|哪个好|优劣|利弊|差异|权衡|\bvs\b|得主|获奖)"
    ),
    # 多词拉丁专名（项目名/英文短语）：中文问句里夹着「Verovo roy-tong」「Proof Bundle」
    # 这类英文专名时，问的是项目/产品而非百科词条。cn_encyclopedia 的「是什么」尾巴
    # 会把整句吃进百度百科（实测「Verovo roy-tong ... 是什么项目，可信度如何」返回
    # UTMB 跑者与讣告）。单个拉丁词（「BERT 是什么」）仍保留百科点查。
    "@latin_multiword": (
        r"(?i)[a-z]{2,}[\s\-]+[a-z]{2,}"
    ),
    "@social_context": (
        r"(?i)(?:推特|twitter|小红书|reddit|微博|知乎|\bX\s+上\b|\bX\s+平台\b|网友|热议|"
        r"评价|测评|讨论|评论|帖子|点评|口碑)"
        r"(?![\s\S]*(?:论文|paper|综述|文献|期刊|arXiv|DOI|研究|实验|数据集|dataset|"
        r"survey|preprint|引用|学报|学术))"
    ),
    "@local_channel": (
        r"(?i)(本地搜索|local search|零成本|free search|本地新闻|本地中文|"
        r"本地代码|本地学术|本地参考|本地通用|"
        r"arxiv api|semantic scholar|crossref|pubmed|site:arxiv\.org|"
        r"wikipedia api|wiktionary|wikiquote|nominatim|openstreetmap|"
        r"site:baidu|site:sogou|"
        r"(?:github|gitlab|stackoverflow|npm|pip|cargo)\s+(?:repo|package)(?:\s+(?:本地|镜像|免\s?key|local|mirror))|"
        r"(?:本地|镜像)\s+(?:github|gitlab|stackoverflow|npm|pip|cargo))"
    ),
    # 「温度 / temperature / forecast」的量词义项（2026-12-22）。
    #
    # 这三个裸词除气象义项外还有两个高频义项，命中即锁死 weather_query 的
    # 纯天气引擎组合（无通用源，early_stop_min_results: 1 会在首条命中后早停）。
    # 此前四轮修天气误判都是往一条 unless 里加语境词，覆盖不了「量词义项」
    # 这个开放类；这里收敛成两个语义宏，与气象义项构成 MECE 三分：
    #
    #   气象义项（保留）  → 实况/预报/降水/气温
    #   量测义项（让位）  → 温度系数、临界温度、室温、熔点沸点、电导率、softmax 温度
    #   预测义项（让位）  → 营收/销量/利润 forecast（财经预测，非天气）
    #
    # 宏只判「另一个义项是否成立」，不判「是不是天气」——因此不会误伤
    # 「北京 温度」「tokyo weather forecast」这类真天气查询。
    "@technical_measure": (
        r"(?i)(?:"
        r"temperature\s+coefficient|coef(?:ficient)?\s+(?:of|for)\s+temperature|"
        r"thermal\s+(?:expansion|conductivity|diffusivity)|"
        r"room\s+temperature|critical\s+temperature|"
        r"melting\s+point|boiling\s+point|glass\s+transition|curie\s+temperature|"
        r"superconduct\w*|semiconductor\w*|ionic\s+conductivity|"
        r"pyrometer\w*|thermometer\w*|thermocouple\w*|"
        r"softmax|logits?|pytorch|tensorflow|"
        r"温度系数|临界温度|室温|熔点|沸点|软化点|玻璃化温度|居里温度|相变温度|"
        r"超导(?:体|材料|现象)?|半导体|离子电导率|热膨胀|导热系数|迁移率"
        r"|系数)"  # 「硫化物 温度 系数」这类词序打散的量测问法
    ),
    "@business_forecast": (
        r"(?i)(?:"
        r"earnings\s+forecast|sales\s+forecast|revenue\s+forecast|profit\s+forecast|"
        r"(?:revenue|sales|earnings|profit)\s+outlook|"
        r"forecast\s+(?:q[1-4]|quarter|revenue|sales|earnings)|"
        r"营收\s*预测|收入\s*预测|利润\s*预测|业绩\s*预测|销量\s*预测|"
        r"出货\s*预测|需求\s*预测|市场\s*预测"
        r")"
    ),
    "@academic_degree": (
        r"(?i)(?:"
        r"\b(?:bachelor'?s?|master'?s?|doctoral|doctorate|phd|ph\.?d\.?|m\.?d\.?|j\.?d\.?|"
        r"m\.?b\.?a\.?|b\.?a\.?|b\.?s\.?|m\.?a\.?|m\.?s\.?|ll\.?b\.?|ll\.?m\.?|"
        r"law|medical|honorary|college|university|undergraduate|graduate|academic|associate'?s?)\b"
        r"|\b(?:earn(?:ed|ing)?|receiv(?:ed?|ing)|complet(?:ed?|ing)|defend(?:ed|ing)?|"
        r"award(?:ed|ing)|confer(?:red|ring)?|obtain(?:ed|ing)?|pursu(?:ed?|ing)|study(?:ing)?)\b.{0,28}\bdegrees?\b"
        r"|\bdegrees?\s+of\s+(?:freedom|separation|polynomial|curvature|kinship|murder|burns?|accuracy|precision|difficulty|confidence)\b"
        r"|\b(?:right|acute|obtuse|reflex|straight|interior|exterior|azimuth|latitude|longitude|angle|polygon|triangle|circle|arc)\b"
        r")"
    ),
    "@question_direction": (
        r"(?i)(?:"
        r"哪些\s*(?:方面|方向|环节|阶段|层面|角度|维度|范畴|情况|情形|领域|侧面|部分|问题|类型|种类)"
        r"|哪\s*(?:个|种|类)(?!\s*(?:省|市|县|区|国|州|洲|村|镇|乡|岛|岛屿|国家|城市|地区|地方|省份|自治区|街道|半岛|山脉|河流|湖泊|海洋|海湾|海峡|高原|盆地|沙漠|峡谷|瀑布|火山|冰川|经纬度|海拔))"
        r"|哪\s*(?:方面|方向|环节|阶段|层面|角度|维度|范畴|情况|情形|领域|侧面|立场|切入点|突破口|着力点|着眼点|落脚点)"
        r"|在哪\s*一?\s*(?:年|月|日|天|季|周|世纪|年代|时期|时代|阶段|次|届|期|集|部|本|篇|首|章|回|卷|场|轮|战|局|赛)"
        r"|在哪\s*(?:里|儿)?\s*(?:买|卖|修|换|看|查|找|问|订|约|申请|办理|"
        r"下载|安装|设置|修改|改|加|删|调|更新|升级|充值|退款|投诉|联系|报名|预约|搜索|打开|关闭|切换|恢复|重置|备份|导入|导出|同步|分享|发布|"
        r"上传|保存|退出|登录|注册)"
        r")"
    ),
}
_PLATFORM_NATIVE_ENGINES: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("fxtwitter", re.compile(r"(?i)(推特|twitter|\bX\s*(?:上|平台|热帖|帖子))")),
    ("reddit", re.compile(r"(?i)reddit")),
)

def platform_native_engine(query: str) -> str | None:
    """社交平台语境查询的平台原生源引擎名（无平台语境返回 None）。"""
    for eng, pat in _PLATFORM_NATIVE_ENGINES:
        if pat.search(query or ""):
            return eng
    return None

def _load_operator_scope_env(enabled: set[str] | list[str] | None) -> tuple[dict[str, Any], set[str] | None, Any]:
    """加载可路由引擎规格与熔断器，供结构化操作符选源与备选链共享。"""
    try:
        from config import get_engines
        specs = get_engines(routable_only=True) or {}
    except Exception:
        return {}, None, None
    enabled_set = set(enabled) if enabled is not None else None
    breaker = None
    try:
        from circuit_breaker import get_breaker
        breaker = get_breaker()
    except (ImportError, OSError, RuntimeError):
        breaker = None
    return specs, enabled_set, breaker


def _is_breaker_dispatchable(breaker: Any, eng_name: str) -> bool:
    if breaker is None:
        return True
    if hasattr(breaker, "is_dispatchable"):
        return bool(breaker.is_dispatchable(eng_name))
    return bool(breaker.allow(eng_name)[0])


def _engine_supports_scope_kind(spec: dict[str, Any], name: str, kind: str) -> bool:
    from query_operators import engine_operator_support
    if kind == "site":
        return bool(spec.get("site_filter")) or ("site" in engine_operator_support(name))
    return kind in engine_operator_support(name)


def operator_scoped_engine(
    required_kinds: set[str] | tuple[str, ...] | list[str],
    enabled: set[str] | list[str] | None = None,
) -> str | None:
    """结构化召回操作符（site/filetype/intitle/inurl）的统一 shift-left 选源。

    排序契约（确定性、无 dict 迭代序依赖）：
    1. 命中全部必需约束（如 site+filetype）的引擎优先于只命中子集的引擎；
    2. 同覆盖度下，声明 ``site_filter`` 的专用站点源优先于通用 HTML/dork 源；
    3. 按声明 ``priority`` 升序、再按引擎名升序。
    跳过 ``explicit_only`` 与熔断中的引擎。
    """
    kinds = {str(k).strip() for k in (required_kinds or ()) if str(k).strip()}
    if not kinds:
        return None
    specs, enabled_set, breaker = _load_operator_scope_env(enabled)
    if not specs:
        return None
    candidates: list[tuple[int, int, int, str]] = []
    for name, spec in specs.items():
        if not isinstance(spec, dict) or spec.get("explicit_only"):
            continue
        if enabled_set is not None and name not in enabled_set:
            continue
        if not _is_breaker_dispatchable(breaker, name):
            continue
        matched = sum(1 for k in kinds if _engine_supports_scope_kind(spec, name, k))
        if matched == 0:
            continue
        # site: 存在时必须原生支持 site（否则域名约束失守）
        if "site" in kinds and not _engine_supports_scope_kind(spec, name, "site"):
            continue
        candidates.append((
            -matched,
            0 if spec.get("site_filter") else 1,
            int(spec.get("priority") or 999),
            name,
        ))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][3]


def operator_scoped_fallbacks(
    primary: str,
    required_kinds: set[str] | tuple[str, ...] | list[str],
    enabled: set[str] | list[str] | None,
) -> list[str]:
    """结构化召回操作符主源失败时的原生备选链（剔除 primary、explicit_only 与熔断源）。"""
    kinds = {str(k).strip() for k in (required_kinds or ()) if str(k).strip()}
    if not kinds:
        return []
    specs, enabled_set, breaker = _load_operator_scope_env(enabled)
    if not specs or not enabled_set:
        return []
    candidates: list[tuple[int, int, str]] = []
    for name, spec in specs.items():
        if name == primary or name not in enabled_set:
            continue
        if not isinstance(spec, dict) or spec.get("explicit_only"):
            continue
        if not _is_breaker_dispatchable(breaker, name):
            continue
        matched = sum(1 for k in kinds if _engine_supports_scope_kind(spec, name, k))
        if matched == 0:
            continue
        if "site" in kinds and not _engine_supports_scope_kind(spec, name, "site"):
            continue
        candidates.append((
            -matched if len(kinds) > 1 else 0,
            int(spec.get("priority") or 999),
            name,
        ))
    candidates.sort()
    return [name for _m, _p, name in candidates]


def site_scoped_engine(
    query: str,
    sites: list[str] | None = None,
    enabled: set[str] | list[str] | None = None,
) -> str | None:
    """`site:` 限定查询的原生站点下推主源（优先 `site_filter: true`，不可用时降级到能力表站点源）。"""
    if sites is None:
        if not re.search(r"(?<![\w-])site:\s*[a-zA-Z0-9.\-]+", query or "", re.I):
            return None
    elif not [s for s in sites if str(s).strip()]:
        return None
    return operator_scoped_engine(("site",), enabled=enabled)


def site_scoped_fallbacks(primary: str, enabled: set[str] | list[str] | None) -> list[str]:
    """`site:` 主源失败时的原生站点备选链。"""
    return operator_scoped_fallbacks(primary, ("site",), enabled=enabled)


def filetype_scoped_engine(
    filetypes: list[str] | None = None,
    enabled: set[str] | list[str] | None = None,
) -> str | None:
    """`filetype:` / `ext:` 约束（无 site: 时）选定原生支持文件类型下推的主源。"""
    if not filetypes or not [f for f in filetypes if str(f).strip()]:
        return None
    return operator_scoped_engine(("filetype",), enabled=enabled)


def filetype_scoped_fallbacks(primary: str, enabled: set[str] | list[str] | None) -> list[str]:
    """`filetype:` 主源失败时的原生文件类型备选链。"""
    return operator_scoped_fallbacks(primary, ("filetype",), enabled=enabled)

def _expand_unless_macros(raw: str) -> str:
    """把 unless 字符串中裸写或内联的 `@macro` 占位符展开成实际正则。

    宏体一律带 `(?i)` 前缀：`replace` 后残留的 `(?i)` 只有位于**组首**才是
    合法的行内标志，拼进 `A|B|(?i)C` 会在 `C` 处报错，而 `_try_compile` 对
    编译失败是静默丢规则（该域永久失能）。故此处统一把宏体的 `(?i)` 剥掉，
    由调用方负责给整串加标志。
    """
    if "@" not in raw:
        return raw
    if raw in _UNLESS_MACROS:
        return _UNLESS_MACROS[raw]
    out = raw
    for name, body in _UNLESS_MACROS.items():
        if name in out:
            inner = body[4:] if body.startswith("(?i)") else body
            # 宏体自身可能是 `(?:...)` 或裸组，统一包一层，避免拼接后
            # 运算符优先级把相邻分支吃掉（如 `X@macro|Y` → `X(?:...)|Y`）。
            out = out.replace(name, f"(?:{inner})")
    return out


def _split_pattern_entry(entry: Any) -> tuple[Any, Any]:
    """触发词条目的两种形态：字符串，或 `{match, unless}`（unless 支持 @宏名 展开）。

    `unless` 可为字符串或字符串数组（数组按「或」合并）。合并时所有分段先
    剥掉各自的 `(?i)`，再由整串统一加一次标志——分段内的 `(?i)` 会破坏
    `A|B` 的组首规则（见 `_expand_unless_macros` 的说明）。
    """
    if isinstance(entry, dict):
        unless = entry.get("unless")
        if isinstance(unless, list):
            parts: list[str] = []
            for item in unless:
                if isinstance(item, str) and item:
                    parts.append(_expand_unless_macros(item))
            if parts:
                bodies: list[str] = []
                for p in parts:
                    if p.startswith("(?i)"):
                        p = p[4:]
                    bodies.append(f"(?:{p})")
                merged = "(?i)(?:" + "|".join(bodies) + ")"
                unless = merged
            else:
                unless = None
        elif isinstance(unless, str) and unless:
            unless = _expand_unless_macros(unless)
        return entry.get("match"), unless
    return entry, None

def _domain_fires_with_span(
    domain: dict[str, Any], query: str, q_lower: str | None = None
) -> tuple[bool, int, int]:
    """一个域是否成立，并返回命中的 (是否成立, match_span_start, match_span_len)。"""
    for match_re, unless_re in _ensure_domain_compiled(domain):
        m = match_re.search(query)
        if m is None:
            continue
        if unless_re is not None and unless_re.search(query):
            continue
        start, end = m.span(); return True, start, end - start
    return False, 0, 0

def _domain_fires(domain: dict[str, Any], query: str) -> bool:
    """一个域是否成立：任一触发词命中，且它自己的否决词没命中。"""
    fires, _, _ = _domain_fires_with_span(domain, query); return fires

def _get_compiled_domains(domains: list[dict[str, Any]]) -> list[dict[str, Any]]:
    global _compiled_domains, _compiled_domains_id, _compiled_domains_ref
    dom_ref = id(domains)
    if _compiled_domains is not None and _compiled_domains_ref == dom_ref:
        return _compiled_domains
    import hashlib
    dom_fp = tuple(
        (d.get("name", ""),
         hashlib.sha1(
             "\x00".join(
                 p if isinstance(p, str) else str(p)
                 for p in _rule_sources(d)
             ).encode("utf-8", "replace")).hexdigest()[:12])
        for d in domains
    )
    if _compiled_domains is not None and _compiled_domains_id == dom_fp:
        return _compiled_domains
    _compiled_domains = [
        {**domain, "_idx": idx, "_rules": None, "_intent": None}
        for idx, domain in enumerate(domains)
    ]
    _compiled_domains_id = dom_fp; _compiled_domains_ref = dom_ref; _init_anchor_index(_compiled_domains, dom_fp); return _compiled_domains

def warm_compiled_domains() -> None:
    """全量预编译域正则（长驻进程的后台预热入口，如 MCP initialize 后）。"""
    try:
        for d in _get_compiled_domains(get_domains()):
            _ensure_domain_compiled(d)
    except Exception:
        pass

def _rule_sources(domain: dict[str, Any]) -> list[str]:
    """参与指纹的全部规则源（新增字段必须加进来，否则编辑它不会让缓存失效）。"""
    out: list[str] = []
    for entry in _pattern_entries(domain):
        match_src, unless_src = _split_pattern_entry(entry); out.append(str(match_src))
        if unless_src:
            out.append(str(unless_src))
    intent = domain.get("intent_required")
    if isinstance(intent, str):
        out.append(intent)
    return out

def _social_domain_first(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """命中列表里有 social 域 → 提到首位（无则原样）。"""
    social = [h for h in hits if h.get("name") == "social"]
    if not social:
        return hits
    idx_first_social = hits.index(social[0])
    _SPECIFIC_BEFORE_SOCIAL = (
        "redskill_search", "zhihu_user_data", "zhihu_content",
        "zhihu_hot_list", "hackernews_search", "v2ex_search",
        "hot_trending", "video",
    )
    idx_specific = next(
        (i for i, h in enumerate(hits)
         if h.get("name") in _SPECIFIC_BEFORE_SOCIAL), None
    )
    if idx_specific is not None and idx_specific < idx_first_social:
        return hits
    return social + [h for h in hits if h.get("name") != "social"]
_DIFFUSE_SIGNAL_RE = re.compile(
    r"(?i)\b(issue|bug|regression|reinstall|stale|not.?work|broken|crash"
    r"|how (to|does|do)|why (is|does|do)|difference|vs\.?)\b"
    r"|报错|失效|不生效|不更新|出错|排查|区别|对比"
    r"|\b(tutorial|guide|documentation|docs|getting started|how to use)\b"
    r"|教程|文档|指南|怎么用|如何用|入门|上手|使用说明|用法"
)
_INTENT_MIN_TOKENS = 4

def _intent_gate(hits: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """点查域在「主题句式查询」下让位。"""
    if not hits:
        return hits
    if not any(d.get("_intent") is not None for d in hits):
        return hits  # 没有点查域参与：连分词都不必算（本函数最常见的路径）
    try:
        from tfidf_router import tokenize
        n_tokens = len(set(tokenize(query)))
    except Exception:
        return hits  # 分词不可用不设卡（fail-open，同覆盖守卫口径）
    if n_tokens < _INTENT_MIN_TOKENS:
        return hits
    diffuse_hit = re.search(_DIFFUSE_SIGNAL_RE, query) is not None
    kept: list[dict[str, Any]] = []
    for d in hits:
        intent_re = d.get("_intent")
        if intent_re is None:
            kept.append(d); continue
        if diffuse_hit:
            continue  # 面查信号压过意图豁免：报错/排查/对比类走通用
        if intent_re.search(query):
            kept.append(d); continue
        continue  # 长主题句 + 无意图词：实体词只是上下文，让位
    return kept
_CHANNEL_INTENT_RE: re.Pattern | None = None

def _channel_intent_re() -> re.Pattern | None:
    """惰性编译通道意图正则（复用 @local_channel 宏，避免词表两处维护）。"""
    global _CHANNEL_INTENT_RE
    if _CHANNEL_INTENT_RE is None:
        src = _UNLESS_MACROS.get("@local_channel")
        if not src:
            return None
        try:
            _CHANNEL_INTENT_RE = re.compile(src, re.I)
        except re.error:
            return None
    return _CHANNEL_INTENT_RE

def _channel_intent_gate(hits: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """显式通道意图存在时，把 local_* 域提到首位（泛化域降为次域）。"""
    if not hits:
        return hits
    re_ = _channel_intent_re()
    if re_ is None or re_.search(query) is None:
        return hits
    local_hits = [h for h in hits if str(h.get("name", "")).startswith("local_")]
    if not local_hits:
        return hits  # 没有 local 域命中：不调整（说明 local 域规则没覆盖）
    others = [h for h in hits if not str(h.get("name", "")).startswith("local_")]; return local_hits + others
_DOMAIN_INTENTS: dict[str, tuple[str, ...]] = {
    "social": ("social",),
    "zhihu_content": ("social",),
    "zhihu_hot_list": ("social",),
    "hot_trending": ("social", "news"),
    "news_realtime": ("news",),
    "financial_news": ("news",),
    "wechat_search": ("news",),
    "chinese_tech_deep": ("compare",),
}
_INTENT_BONUS = 1.5

def _is_zh_lang_gated(domain: dict[str, Any]) -> bool:
    """判定域是否受非中文屏蔽门约束（优先读 config 声明 zh_lang_gated）。"""
    flag = domain.get("zh_lang_gated")
    if flag is not None:
        return bool(flag)
    return domain.get("name") in _ZH_LANG_GATED_DOMAINS

def _intent_bonus(domain: dict[str, Any], intents: list[str] | None) -> float:
    """查询 intent 命中该域声明 intent 时的加分；无交集返回 0。"""
    want = domain.get("intents") or _DOMAIN_INTENTS.get(domain.get("name") or "")
    if not want or not intents:
        return 0.0
    return _INTENT_BONUS if any(i in want for i in intents) else 0.0

def _domain_priority(domain: dict[str, Any], idx: int, total: int) -> float:
    """返回域优先级分：显式声明 priority 优先，缺省按配置顺序派生。"""
    raw = domain.get("priority")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return float((total - idx) * 10)

def score_domain(
    domain: dict[str, Any],
    idx: int,
    total: int,
    query: str,
    q_lower: str,
    q_len: int,
    intents: list[str] | None = None,
) -> tuple[float, float, int, int] | None:
    """统一零基域打分：未命中返回 None，命中返回 (priority, sec_score, span_start, span_len)。"""
    fires, span_start, span_len = _domain_fires_with_span(domain, query, q_lower)
    if not fires:
        return None
    prio = _domain_priority(domain, idx, total); pos_ratio = span_start / max(q_len, 1)
    sec_score = (
        (span_len * 2.0)
        + (prio * 0.01)
        + (pos_ratio * 0.01)
        + _intent_bonus(domain, intents)
    )
    return prio, sec_score, span_start, span_len

# 长多条件自然语言查询保留的通用兜底域：不维护易漂移的手写垂直域黑名单，
# 凡带 patterns 且非通用兜底的专题/垂直域一律让位给通用检索池。
_LONG_QUERY_GENERAL_DOMAINS = frozenset({
    "general_search", "chinese_general", "local_general", "local_chinese",
})
_NUMBERED_COND_RE = re.compile(r"(?:^|\n)\s*(?:\d+[\.\)、]|[（(]\d+[）)])\s*")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
# 单段多条件标记词：无编号、无句末标点堆叠时靠显式条件信号判定（2026-12-24 收口）。
# 此前守卫只认编号列表与 ≥3 句末标点，单段多条件长句仍被窄域劫持
# （实测英文 222 字 album 题落 media_search、中文 58 字公司题落 stock_query）。
_MULTI_COND_MARKER_RE = re.compile(
    r"(?i)\b(satisf(?:y|ies|ying)|fulfill(?:s|ed)?|all of the following|meeting all (?:of )?(?:the )?following)\b"
    r"|同时满足|满足以下|满足下列|满足如下|以下(?:三个|三项|数个|几个)?条件|下列条件")
def _is_long_multi_condition_query(query: str) -> bool:
    """判定是否为长篇多条件/多句自然语言查询（窄结构化垂直 API 无法处理）。"""
    q = (query or "").strip()
    min_len = 100 if len(_CJK_CHAR_RE.findall(q)) >= 40 else 240
    if len(_NUMBERED_COND_RE.findall(q)) >= 2 and len(q) >= 40:
        return True
    if len(_MULTI_COND_MARKER_RE.findall(q)) >= 1 and len(q) >= 40:
        return True
    if len(q) < min_len:
        return False
    sentence_marks = len(re.findall(r"[\.?!。？！]", q))
    return sentence_marks >= 3

def _skip_domain_for_long_query(domain: dict[str, Any]) -> bool:
    """长多条件查询是否跳过该域：仅保留无 patterns 的 catch-all 与通用兜底域。"""
    name = str(domain.get("name") or "")
    return bool(domain.get("patterns")) and name not in _LONG_QUERY_GENERAL_DOMAINS

def match_domains(query: str, domains: list[dict[str, Any]] | None = None,
                  max_n: int = 3,
                  primary_lang: str | None = None,
                  intents: list[str] | None = None) -> list[dict[str, Any]]:
    """按域声明 priority 与统一零基评分返回命中域（主域 1 + 次域 max_n-1）。"""
    if domains is None:
        domains = get_domains()
    compiled = _get_compiled_domains(domains)
    hits: list[dict[str, Any]] = []
    fired: list[tuple[float, int, dict[str, Any], float]] = []
    catch_all: dict[str, Any] | None = None
    non_zh = bool(primary_lang and primary_lang not in ("zh", "mixed", "other")); candidates = _get_candidate_domain_indices(query); q_len = max(len(query), 1); q_lower = query.lower(); total = len(compiled)
    skip_narrow = _is_long_multi_condition_query(query)
    # 早判（shift-left）：查询理解层已给出 wechat_article 意图时，直接进公众号域，
    # 不再依赖域 patterns 的「公众号」字面词（推文/微信搜一搜 等说法同样覆盖）。
    # 裸「搜一搜」不算意图（通用动词，见 query_understanding._INTENT_PATTERNS）。
    if intents and "wechat_article" in intents and not skip_narrow:
        _wx = next((d for d in compiled if d.get("name") == "wechat_search"), None)
        if _wx is not None and not (non_zh and _is_zh_lang_gated(_wx)):
            return [_wx]
    for idx, domain in enumerate(compiled):
        if not domain.get("patterns", []):
            catch_all = domain; continue
        if skip_narrow and _skip_domain_for_long_query(domain):
            continue
        if non_zh and _is_zh_lang_gated(domain):
            continue
        if candidates is not None and idx not in candidates:
            continue
        scored = score_domain(domain, idx, total, query, q_lower, q_len, intents)
        if scored is not None:
            prio, sec_score, _, _ = scored; fired.append((prio, -idx, domain, sec_score))
    if fired:
        fired.sort(key=lambda x: (x[0], x[1]), reverse=True)
        # 1. 先跑点查意图门（_intent_gate）：点查域让位后，替补主域按 priority 顺位产生，
        #    不再因 secondary_hits 先按 sec_score 排好序而让低优长匹配域抢主位。
        surviving_doms = _intent_gate([item[2] for item in fired], query)
        surviving_ids = {id(d) for d in surviving_doms}
        fired = [item for item in fired if id(item[2]) in surviving_ids]
    if fired:
        # 2. 严格去重：secondary_hits 只取 fired[1:]，避免主域占掉次域槽位；
        # 3. 意图提权守卫：次域只有同时满足「自身带 intent_bonus、主域无 intent_bonus、
        #    次域综合分高于主域、且主域不是高优垂直域（priority 差 < 100）」时才提权，
        #    防止通用 news/compare 域凭「最新/对比」劫持 fund_query/macro_data/jin10_flash。
        primary_prio, _, primary_dom, primary_sec_score = fired[0]
        secondary_hits = [(item[2], item[3], item[0]) for item in fired[1:]]
        secondary_hits.sort(key=lambda x: x[1], reverse=True)
        hits.append(primary_dom)
        if secondary_hits:
            best_dom, best_sec_score, best_prio = secondary_hits[0]
            primary_bonus = _intent_bonus(primary_dom, intents)
            best_bonus = _intent_bonus(best_dom, intents)
            _specific = {"redskill_search", "zhihu_user_data",
                         "hot_trending", "video"}
            primary_specific = primary_dom.get("name") in _specific
            if (primary_bonus == 0.0 and best_bonus > 0.0
                    and best_sec_score > primary_sec_score
                    and (primary_prio - best_prio) < 100.0
                    and not primary_specific):
                promoted = secondary_hits.pop(0)[0]
                hits.insert(0, promoted)
        hits.extend(h[0] for h in secondary_hits)
    hits = _social_domain_first(hits); hits = _channel_intent_gate(hits, query)
    deduped: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for h in hits:
        nm = str(h.get("name") or "")
        if nm and nm in seen_names:
            continue
        if nm:
            seen_names.add(nm)
        deduped.append(h)
        if len(deduped) >= max_n:
            break
    return deduped if deduped else ([catch_all] if catch_all else [])

def match_domain(query: str, domains: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """兼容旧接口：返回首个命中域（或 catch-all）。"""
    hits = match_domains(query, domains, max_n=1); return hits[0] if hits else None

def intent_gated_domains(domains: list[dict[str, Any]] | None = None) -> set[str]:
    """声明了 `intent_required` 的域名集合（回归门用：这份名单必须保持最小）。"""
    if domains is None:
        domains = get_domains()
    return {d.get("name", "") for d in domains if d.get("intent_required")}


def vetoed_domain_names(query: str, domains: list[dict[str, Any]] | None = None) -> set[str]:
    """返回本次查询被域规则 unless 或 intent_required 显式否决/让位的域名集合。

    供语义兜底层读取：被规则显式否决的域不得被语义兜底复活。
    """
    if domains is None:
        domains = get_domains()
    compiled = _get_compiled_domains(domains)
    candidates = _get_candidate_domain_indices(query)
    vetoed: set[str] = set()
    fired_intent_domains: list[dict[str, Any]] = []
    for idx, d in enumerate(compiled):
        if not d.get("patterns"):
            continue
        if candidates is not None and idx not in candidates:
            continue
        name = str(d.get("name") or "")
        if not name:
            continue
        matched_any = False
        survived_any = False
        for match_re, unless_re in _ensure_domain_compiled(d):
            if match_re.search(query):
                matched_any = True
                if unless_re is None or not unless_re.search(query):
                    survived_any = True
                    break
        if matched_any and not survived_any:
            vetoed.add(name)
        elif survived_any and d.get("_intent") is not None:
            fired_intent_domains.append(d)
    if fired_intent_domains:
        kept_names = {str(d.get("name") or "") for d in _intent_gate(fired_intent_domains, query)}
        for d in fired_intent_domains:
            nm = str(d.get("name") or "")
            if nm and nm not in kept_names:
                vetoed.add(nm)
    return vetoed
