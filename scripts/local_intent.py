#!/usr/bin/env python3
"""local_intent.py — 查询是否值得检索本机文件的多特征打分器、目标词提取与自明解释。"""
from __future__ import annotations
import re
from typing import Any

# ── 1. 硬确定性强信号（路径/扩展名/配置文件/私域符号/显式本机与仓库语境）────────
_STRONG_LOCAL_SIGNAL_RE = re.compile(
    r"(?i)(?:"
    r"(?:^|[\s\"'`(])(?:~/|/Users/|/home/|file://|C:\\\\|\./|\.\./)|"
    r"\.(?:py|js|ts|tsx|jsx|json|yaml|yml|toml|md|rs|go|c|cpp|h|hpp|sh|"
    r"sql|docx|pptx|xlsx|pdf|csv|log|cfg|ini|conf)\b|"
    r"(?:readme|package\.json|cargo\.toml|dockerfile|makefile|"
    r"\.gitignore|\.env|pyproject\.toml|tsconfig\.json|"
    r"go\.mod|requirements\.txt|Cargo\.lock)|"
    r"\b_[a-zA-Z0-9_]{2,}\b|"
    r"\b(?:in|across|under|from)\s+(?:this|my|our|the)\s+(?:local\s+)?(?:repo(?:sitory)?|codebase|project|workspace|directory|folder|service|backend|app)\b|"
    r"\b(?:this|my|our)\s+(?:repo(?:sitory)?|codebase|workspace)\b|"
    r"\b(?:current|working)\s+(?:directory|folder|workspace|project|repo(?:sitory)?)\b|"
    r"\blocal\s+(?:file|files|note|notes|doc|docs|document|documents|repo|codebase|code|script|scripts|markdown|config|log|logs)\b|"
    r"\bmy\s+(?:local\s+)?(?:file|files|note|notes|doc|docs|markdown|code|repo|scripts|workspace)\b|"
    r"\bgrep\s+(?:for\s+)?\S+|"
    r"\bfind\s+callers\s+of\b|"
    r"\bwhich\s+file\b.{1,55}\b(?:handles?|implements?|defines?|parses?|contains?|loads?|routes?)\b|"
    r"\b(?:where\s+is|find|locate)\b.{1,60}\b(?:defined|implemented|declared|enforced|configured)\b|"
    r"(?:\.agents/skills|\.obsidian|\.config/argo|"
    r"本机(?:里|上)?|(?:我|本机|自己)?电脑(?:里|上)|"
    r"本地(?:的)?\s*(?:文件|脚本|代码|笔记|文档|目录|仓库|项目|工程|资料|日志|配置|markdown|md)|"
    r"我的文件|我的笔记|我的电脑|我的代码|我代码(?:里|中)|代码库|本工程|本项目|本仓库|"
    r"(?:这个|当前)(?:仓库|工程|项目|代码库)|工作目录|"
    r"(?:桌面|下载目录|下载文件夹|文档目录)(?:里|上)?|"
    r"(?:源码|仓库|工程|项目|代码|文档|笔记|repo)\s*(?:里|中))"
    r")"
)

# ── 1b. 代码异常/函数调用信号（无阻尼词时按强信号处理；出现教程/概念/通用排查词时可被阻尼）──
_CODE_SYMBOL_SIGNAL_RE = re.compile(
    r"(?i)(?:"
    r"\b[A-Za-z0-9_]+(?:Error|Exception|Fault)\b|"
    r"\b(?:User|Deprecation|Runtime|Future|Syntax|Resource|Import)Warning\b|"
    r"\b[a-zA-Z_][a-zA-Z0-9_]*\((?!\s*(?:[0-9]+|[a-zA-Z])\s*\))[^\)]*\)"
    r")"
)

# ── 2. 个人产物指代信号（第一人称近期动作 + 私人文档/脚本/表格/PDF）──────────
_PERSONAL_ARTIFACT_RE = re.compile(
    r"(?:"
    r"(?:我|自己)(?:刚才|刚刚|刚|昨天|前天|上周|之前|上次|最近)?(?:改|修改|写|存|保存|建|创建|下载|编辑|整理|记|记录|做)(?:过)?的"
    r".{0,12}(?:脚本|文件|笔记|文档|周报|日报|复盘|总结|代码|配置|报告|表格|合同|报价单|PDF|清单|草稿|面试题)|"
    r"(?:翻一下|翻翻|找一下|看看|盘一下|查下|查一下|打开).{0,10}(?:桌面|下载|文件夹|周报|复盘|报价单|合同|笔记|脚本|PDF)|"
    r"\b(?:our|my)\s+(?:service|backend|app|project)\b"
    r")",
    re.I,
)

# ── 3. 弱工程信号（仅在无教程/概念阻尼词且非公域时生效）────────────────────────
_WEAK_LOCAL_SIGNAL_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:def|class|function|fn|struct|enum)\s+[A-Za-z_][A-Za-z0-9_]*\b|"
    r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b|"
    r"(?:脚本文件|架构实现|接口定义|函数|源码|config)"
    r")"
)

# ── 4. 公域概念/教程阻尼词（抑制弱信号、泛系统词与无路径报错/函数问答的误触发）──
_CONCEPT_DAMPENER_RE = re.compile(
    r"(?i)(?:"
    r"机制|底层|原理|内存布局|装饰器|怎么写|怎么实现|为什么可以|是什么|区别|对比|"
    r"怎么解决|如何解决|怎么修|如何修复|报错原因|常见原因|"
    r"教程|入门|讲解|如何设置|怎么设置|怎么查看|怎么清理|清理系统|释放磁盘|"
    r"一共多少集|连不上|本地人|本地生活|苍蝇馆子|老字号|趋势分析|"
    r"\b(?:tutorial|explained|what\s+is|how\s+does|how\s+to\s+fix|difference\s+between|best\s+practices|localStorage|sessionStorage)\b"
    r")"
)

# 兼容既有外部引用的正则名（去掉内联 (?i) 后拼接，统一用 re.I）
def _strip_inline_i(pat: str) -> str:
    return pat[4:] if pat.startswith("(?i)") else pat


_LOCAL_SIGNAL_RE = re.compile(
    "|".join(
        f"(?:{_strip_inline_i(p.pattern)})"
        for p in (_STRONG_LOCAL_SIGNAL_RE, _CODE_SYMBOL_SIGNAL_RE, _PERSONAL_ARTIFACT_RE, _WEAK_LOCAL_SIGNAL_RE)
    ),
    re.I,
)

_PUBLIC_ONLY_DOMAINS = frozenset({
    "weather_query", "aviation_weather",
    "stock_query", "us_stock", "hk_filings", "sec_filings",
    "fund_query", "us_fundamentals", "futures_market",
    "fx_query", "macro_data", "crypto_search",
    "financial_news", "cls_telegraph_search", "em_news_search",
    "jin10_flash", "zhihu_hot_list", "hot_trending",
    "ths_hot_search", "news_realtime", "ai_model",
    "law_text", "legal", "us_legal", "japan_law", "kor_law", "gov_policy",
    "wenshu_query", "patent_search",
    "scholar_search", "academic", "medical", "outbreak_health",
    "book_search", "film_search", "sports_search",
    "astro_space", "earth_science", "energy_grid", "transport_rt",
    "trade_stats", "vehicle_data", "soil_agri", "standards",
    "dataset_search", "chem_search", "species_search", "protein_search",
    "rfc_search", "package_intel", "package_search",
})

_LOCAL_SCORE_THRESHOLD = 2.5


def _has_cjk(query: str) -> bool:
    return any('\u4e00' <= ch <= '\u9fff' for ch in query)


def _unique_matches(pattern: re.Pattern[str], text: str, limit: int = 4) -> list[str]:
    out: list[str] = []
    for m in pattern.finditer(text):
        tok = m.group(0).strip()
        if tok and tok not in out:
            out.append(tok)
            if len(out) >= limit:
                break
    return out


def score_local_intent(query: str, domain: str | None = None) -> dict[str, Any]:
    """多特征加权本机意图评分器：区分强确定信号、个人产物指代、弱工程信号与概念阻尼。"""
    q = (query or "").strip()
    if not q:
        return {
            "run_local": False,
            "decision": "no_signal",
            "score": 0.0,
            "matched_signals": [],
            "dampeners": [],
            "cleaned_query": "",
        }
    strong = _unique_matches(_STRONG_LOCAL_SIGNAL_RE, q)
    code_sym = _unique_matches(_CODE_SYMBOL_SIGNAL_RE, q)
    personal = _unique_matches(_PERSONAL_ARTIFACT_RE, q)
    weak = _unique_matches(_WEAK_LOCAL_SIGNAL_RE, q)
    dampeners = _unique_matches(_CONCEPT_DAMPENER_RE, q)

    score = 0.0
    signals: list[str] = []
    if strong:
        score += 4.0
        signals.extend(strong)
    if code_sym:
        score += 3.5 if not strong else 0.5
        for s in code_sym:
            if s not in signals:
                signals.append(s)
    if personal:
        score += 3.0
        for s in personal:
            if s not in signals:
                signals.append(s)
    if weak and not strong and not code_sym:
        # 弱工程信号仅在中文工程语境或叠加个人/服务语境时加权
        if _has_cjk(q) or personal:
            score += 2.5
            for s in weak:
                if s not in signals:
                    signals.append(s)
    if dampeners:
        # 概念/教程阻尼可以压制弱信号、无路径代码异常/函数符号问答与泛「当前目录」系统教学，
        # 但不覆盖明确的文件路径/代码库文件/个人近期产物定位。
        if not strong and not personal:
            score -= 3.0
        elif strong and not personal and all(
            re.fullmatch(r"(?i)(?:当前目录|工作目录|本地目录)", s) for s in strong
        ):
            score -= 3.0

    is_public = bool(domain and domain in _PUBLIC_ONLY_DOMAINS)
    if is_public and not strong and not personal and not (code_sym and not dampeners):
        return {
            "run_local": False,
            "decision": "public_domain_skipped",
            "score": round(score, 2),
            "matched_signals": signals[:4],
            "dampeners": dampeners[:4],
            "cleaned_query": q,
        }

    run_local = score >= _LOCAL_SCORE_THRESHOLD
    if (strong or code_sym) and run_local:
        decision = "strong_signal"
    elif personal and run_local:
        decision = "personal_artifact"
    elif run_local:
        decision = "cjk_signal"
    elif dampeners and (weak or strong or code_sym):
        decision = "dampened_concept"
    else:
        decision = "no_signal"

    return {
        "run_local": run_local,
        "decision": decision,
        "score": round(score, 2),
        "matched_signals": signals[:4],
        "dampeners": dampeners[:4],
        "cleaned_query": extract_local_search_query(q) if run_local else q,
    }


def has_local_signal(query: str) -> bool:
    """查询是否带有有效本地工程/文件意图信号（被阻尼压制时返回 False）。"""
    if not query:
        return False
    res = score_local_intent(query, domain=None)
    return bool(res["run_local"])


def should_skip_local(domain: str | None, query: str) -> bool:
    """是否跳过本机检索。"""
    if not domain or domain not in _PUBLIC_ONLY_DOMAINS:
        return False
    return not has_local_signal(query)


def has_strong_local_signal(query: str) -> bool:
    """查询是否带**强**本地意图信号（命中即跑，优先于公域守卫）。"""
    if not query:
        return False
    if _STRONG_LOCAL_SIGNAL_RE.search(query) or _PERSONAL_ARTIFACT_RE.search(query):
        return True
    return bool(_CODE_SYMBOL_SIGNAL_RE.search(query) and not _CONCEPT_DAMPENER_RE.search(query))


def should_run_local_by_signal(query: str, domain: str | None = None) -> bool:
    """信号驱动：多特征打分达阈值时才跑本机轨。"""
    return bool(score_local_intent(query, domain=domain)["run_local"])


_EN_LOCAL_WRAPPER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)^\s*(?:please\s+)?where\s+(?:is|are)\s+"),
    re.compile(r"(?i)\s+(?:defined|implemented|declared|located|enforced|configured)\b(?:\s+(?:in|across)\s+(?:this|my|our|the)\s+(?:local\s+)?(?:repo(?:sitory)?|codebase|project|workspace|directory|folder|service|backend|app))?\s*[?.!]*$"),
    re.compile(r"(?i)^\s*(?:please\s+)?(?:search|find|locate|check|look\s+up|grep)\s+(?:for\s+)?(?:all\s+)?(?:callers\s+of\s+)?"),
    re.compile(r"(?i)^\s*which\s+file\s+(?:in\s+(?:this|my|our|the)\s+(?:repo(?:sitory)?|codebase|project)\s+)?(?:handles?|implements?|defines?|parses?|contains?)\s+"),
    re.compile(r"(?i)\b(?:in|from|inside|under|across)\s+(?:this|my|our|the|current|working)\s+(?:local\s+)?(?:repo(?:sitory)?|codebase|project|workspace|directory|folder|service|backend|app)\b"),
    re.compile(r"(?i)\b(?:my\s+)?(?:local\s+)?(?:files?|notes?|docs?|documents?|codebase|repo(?:sitory)?|workspace|scripts?|markdown)\s+(?:for|about|containing|with|on)\b"),
    re.compile(r"(?i)\b(?:my\s+)?(?:local\s+)?(?:files?|notes?|docs?|documents?|workspace|repo(?:sitory)?)\b\s+(?:for|about)\s+"),
    re.compile(r"(?i)\b(?:def|class|function|fn|struct|enum)\s+(?=[A-Za-z_][A-Za-z0-9_]*\b)"),
    re.compile(r"(?i)\s+here\s*[?.!]*$"),
)

_ZH_LOCAL_WRAPPER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*(?:请)?(?:帮我)?(?:查一下|查找|查下|搜一下|搜索|检索|看看|查看|翻一下|翻翻|盘一下|打开|找一下|找找|查查|查|搜|找)\s*"),
    re.compile(
        r"(?:我(?:的)?|本机|自己)?(?:刚才|刚刚|刚|昨天|前天|上周|之前|上次|最近)?(?:改|修改|写|存|保存|建|下载|编辑|整理|记)?(?:过)?(?:的)?"
        r"(?:"
        r"(?:本地|本机|电脑|当前|这个|桌面|下载)(?:文件夹|目录)?(?:的|里|上)?(?:文件|文档|笔记|代码|脚本|目录|仓库|项目|工程|资料|markdown|md)?"
        r"|本(?:仓库|工程|项目|目录|代码库)"
        r")"
        r"(?:里的|中的|里有没有|上有没有|里|中|上|的)?"
    ),
    re.compile(r"^\s*(?:请)?(?:帮我)?(?:查一下|查找|查下|搜一下|搜索|检索|看看|查看|翻一下|翻翻|盘一下|打开|找一下|找找|查查)\s*"),
    re.compile(r"(?:怎么写的|怎么实现的|放哪了|在哪里|在哪儿|在哪|有哪些|有什么|吗|呢|[?？])+\s*$"),
)


def extract_local_search_query(query: str) -> str:
    """剥离自然语言中的「本地/仓库/查找」意图壳词，保留真实目标检索词。"""
    raw = (query or "").strip()
    if not raw:
        return ""
    if len(raw.split()) == 1 and not _has_cjk(raw):
        return raw
    if re.search(r"(?:^|[\s\"'`(])(?:~/|/Users/|/home/|file://|C:\\\\|\./|\.\./)", raw):
        return raw
    cleaned = raw
    for pat in _EN_LOCAL_WRAPPER_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    if _has_cjk(cleaned):
        for pat in _ZH_LOCAL_WRAPPER_PATTERNS:
            cleaned = pat.sub(" ", cleaned)
    cleaned = re.sub(r"[\s,，。:：;；]+", " ", cleaned).strip(" '\"`?？!！")
    cleaned = re.sub(r"^(?:的|了|里|中|上|那个|那份|for|about|in|on)\s*", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(r"^的+", "", cleaned).strip()
    compact_len = len(re.sub(r"\s+", "", cleaned))
    if compact_len < 2:
        return raw
    return cleaned


def explain_local_intent(query: str, domain: str | None = None) -> dict[str, Any]:
    """返回自明的本机检索判定理由（含分数、命中信号与阻尼词，供 --explain 与 route_trace 消费）。"""
    return score_local_intent(query, domain=domain)
