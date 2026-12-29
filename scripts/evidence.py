#!/usr/bin/env python3
"""evidence.py — 来源可信度评估（v2.2 两阶段：Selection × Absorption）"""
from __future__ import annotations
import argparse, functools, json, os, re, sys, time
from datetime import datetime
from typing import Any
from urllib.parse import urlparse
from cli_io import dumps, ensure_utf8_stdio
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
try:
    from content_signals import score_evidence_density
except ImportError:  # pragma: no cover
    def score_evidence_density(text: str, title: str = "") -> dict[str, Any]: return {"has_numbers": False, "has_definition": False, "has_comparison": False, "has_howto": False, "has_disclose": False, "is_qa_format": False, "absorption_score": 0.2}
AUTHORITY_TIERS = {
    "gov.cn": 1.0, "gov": 0.95, "edu.cn": 0.95, "edu": 0.9,
    "ac.cn": 0.95,
    "nature.com": 0.95, "science.org": 0.95, "ieee.org": 0.9,
    "acm.org": 0.9, "springer.com": 0.9, "elsevier.com": 0.9,
    "arxiv.org": 0.9, "pubmed.ncbi.nlm.nih.gov": 0.95,
    "scholar.google.com": 0.85, "ncbi.nlm.nih.gov": 0.95,
    "nvd.nist.gov": 0.95, "cve.mitre.org": 0.95,
    "xinhuanet.com": 0.95, "people.com.cn": 0.95,
    "zhihu.com": 0.85, "github.com": 0.85, "stackoverflow.com": 0.85,
    "medium.com": 0.75, "dev.to": 0.75,
    "reuters.com": 0.9, "bloomberg.com": 0.9, "wsj.com": 0.9,
    "caixin.com": 0.9, "yicai.com": 0.86, "wallstreetcn.com": 0.86,
    "cls.cn": 0.88, "api3.cls.cn": 0.85, "cs.com.cn": 0.92, "stcn.com": 0.88,
    "cnr.cn": 0.9, "thepaper.cn": 0.82, "jiemian.com": 0.8,
    "36kr.com": 0.8, "infoq.cn": 0.8, "juejin.cn": 0.75,
    "eastmoney.com": 0.85, "xueqiu.com": 0.8, "10jqka.com.cn": 0.78,
    "docs.python.org": 0.9, "react.dev": 0.9, "nextjs.org": 0.9,
    "wikipedia.org": 0.75, "baike.baidu.com": 0.7,
    "linkedin.com": 0.65, "twitter.com": 0.45, "x.com": 0.45,
    "reddit.com": 0.55,
    "163.com": 0.65, "sohu.com": 0.65, "sina.com.cn": 0.65,
    "k.sina.com.cn": 0.55, "baijiahao.baidu.com": 0.35,
    "zhuanlan.zhihu.com": 0.7, "toutiao.com": 0.4, "weixin.qq.com": 0.5,
    "guba.eastmoney.com": 0.35,
    "maigoo.com": 0.28, "chinapp.com": 0.28, "cnpp.cn": 0.28,
}
SOURCE_TYPE_MAP = {
    "eastmoney": ("金融数据", 0.9),
    "zhihu": ("社区观点", 0.8),
    "arxiv": ("学术预印本", 0.85),
    "semantic_scholar": ("学术索引", 0.9),
    "openalex": ("学术索引", 0.85),
    "crossref": ("学术元数据", 0.9),
    "europepmc": ("生物医学文献", 0.88),
    "dblp": ("CS 文献索引", 0.85),
    "github": ("代码仓库", 0.85),
    "byted": ("中文搜索", 0.7),
    "bocha": ("中文搜索", 0.7),
    "tavily": ("AI搜索", 0.75),
    "felo": ("AI搜索", 0.7),
    "wikipedia": ("百科", 0.75),
    "baidu_baike": ("中文百科", 0.72),
    "mdn": ("官方文档", 0.9),
    "pypi": ("包注册表", 0.88),
    "npm": ("包注册表", 0.88),
    "huggingface": ("模型仓库", 0.85),
    "docker_hub": ("容器镜像", 0.8),
    "juejin": ("中文技术社区", 0.65),
    "devto": ("技术社区", 0.65),
    "clinicaltrials": ("临床试验注册", 0.9),
    "openfda": ("药品标签", 0.88),
    "archive_org": ("数字档案馆", 0.75),
    "steam": ("游戏商店", 0.7),
    "polymarket": ("预测市场叙事", 0.35),
    "anysearch": ("垂直搜索", 0.75),
    "local_search": ("本地搜索", 0.7),
    "metaso": ("AI搜索", 0.75),
    "local_baidu": ("搜索结果页聚合", 0.35),
    "local_sogou": ("搜索结果页聚合", 0.35),
    "local_bing": ("搜索结果页聚合", 0.4),
    "finviz": ("美股快照", 0.75),
    "seeking_alpha": ("美股分析", 0.7),
    "jin10": ("财经快讯", 0.65),
    "models_dev": ("模型目录", 0.85),
    "octen": ("AI搜索", 0.7),
    "qweather": ("天气数据", 0.9),
    "wenshu": ("裁判文书", 0.75),
    "zhihu_global": ("社区观点", 0.8),
    "zhihu_hot": ("社区热榜", 0.55),
}
from serp_guard import (  # noqa: E402
    _load_cn_source_types,
    _normalize_domain,
    is_serp_or_jump_url,
)
@functools.lru_cache(maxsize=512)
def _score_authority_cached(url: str, source: str = "", query: str = "") -> tuple:
    if not url: return (0.3, "无 URL", "unknown", "", True)
    domain = _normalize_domain(url); is_serp = is_serp_or_jump_url(url)
    if is_serp: return (0.12, "搜索结果页/跳转链（不可作吸收源）", "very_low", domain, True)
    best_score = 0.5; best_reason = "通用域名"; best_len = -1
    for pattern, score in AUTHORITY_TIERS.items():
        if domain == pattern or domain.endswith("." + pattern):
            if len(pattern) > best_len: best_len = len(pattern); best_score = score; best_reason = f"域名匹配：{pattern}"
    for d, score in (_load_cn_source_types().get("authority_overrides") or {}).items():
        if domain == d or domain.endswith("." + d):
            if len(d) >= best_len: best_len = len(d); best_score = float(score); best_reason = f"中文信源表：{d}"
    demote = _load_cn_source_types().get("demote_domains") or {}
    for d, meta in demote.items():
        if domain == d or domain.endswith("." + d): best_score = float(meta.get("score", 0.3)); best_reason = f"降权：{meta.get('reason', d)}"; break
    social = _load_cn_source_types().get("social_narrative_only") or {}
    for d, score in social.items():
        if domain == d or domain.endswith("." + d): best_score = min(best_score, float(score)); best_reason = f"社交/叙事源（非事实真值）：{d}"; break
    try:
        path = urlparse(url).path.lower()
    except Exception:
        path = ""
    if "/docs/" in path or "/documentation/" in path: best_score = min(best_score + 0.05, 1.0); best_reason += "（文档路径）"
    if "/paper/" in path or "/arxiv/" in path or "/abs/" in path: best_score = min(best_score + 0.05, 1.0); best_reason += "（论文路径）"
    if source and source in SOURCE_TYPE_MAP:
        type_name, type_score = SOURCE_TYPE_MAP[source]
        if source.startswith("local_") and type_score < 0.5: best_score = min(best_score, type_score); best_reason += f"（引擎={source}/{type_name}）"
        else:
            if type_score > best_score:
                best_score = type_score
                best_reason = f"来源类型：{type_name}" if best_reason == "通用域名" \
                    else f"{best_reason}（引擎={source}↑）"
            else:
                best_reason += f"（引擎={source}）"
    if query:
        cond = _load_cn_source_types().get("demote_domains_unless") or {}
        for d, meta in cond.items():
            if d.startswith("_"): continue
            if domain == d or domain.endswith("." + d):
                unless = meta.get("unless") or ""
                if not (unless and re.search(unless, query, re.I)): best_score = float(meta.get("score", 0.3)); best_reason = f"降权：{meta.get('reason', d)}"
                break
    tier = ("high" if best_score >= 0.8 else "medium" if best_score >= 0.6 else "low" if best_score >= 0.35 else "very_low"); return (best_score, best_reason, tier, domain, bool(is_serp))
def score_authority(url: str, source: str = "", query: str = "") -> dict[str, Any]:
    """评估 URL 的权威性（Selection 门槛）。"""
    score, reason, tier, domain, is_serp = _score_authority_cached(url, source, query)
    return {"score": round(score, 2), "reason": reason, "tier": tier, "domain": domain, "is_serp": is_serp}
_HIST_SINCE_RE = re.compile(r"(?:自|从)?(19|20)\d{2}\s*年?\s*(?:以来|起|至今|至|到现在|之前|以前|以前水平)")
_FULL_DATE_RE = re.compile(r"(20\d{2})[年/-](\d{1,2})[月/-](\d{1,2})")
_PUBLISH_HINT_RE = re.compile(r"(?:发布|披露|刊登|更新|Published|发表)[^\n]{0,12}(20\d{2})" r"|(20\d{2})\s*年\s*(?:[0-1]?\d\s*月)?\s*(?:[0-3]?\d\s*日)?\s*(?:电|讯|报道)")
def _years_from_text(text: str) -> list[int]:
    if not text: return []
    cleaned = _HIST_SINCE_RE.sub(" ", text); years = [int(y) for y in re.findall(r"(?<![0-9])(20\d{2})(?![0-9])", cleaned)]
    for m in _FULL_DATE_RE.finditer(text): years.append(int(m.group(1)))
    for m in _PUBLISH_HINT_RE.finditer(text):
        for g in m.groups():
            if g and re.fullmatch(r"20\d{2}", g): years.append(int(g))
    now_y = datetime.now().year; return [y for y in years if 1990 <= y <= now_y + 1]
@functools.lru_cache(maxsize=512)
def _score_freshness_cached(url: str, title: str, snippet: str) -> tuple[float, str]:
    combined = f"{title} {snippet}"; now_y = datetime.now().year; full = list(_FULL_DATE_RE.finditer(combined))
    if full:
        best = max(full, key=lambda m: (int(m.group(1)), int(m.group(2)), int(m.group(3))))
        year = int(best.group(1)); age_years = now_y - year; score, reason = _age_to_score(age_years, year, precise=True)
    else:
        years = _years_from_text(combined); url_year = None
        m = re.search(r"/(20\d{2})(?:/|-)", url)
        if m: url_year = int(m.group(1)); years.append(url_year)
        if years:
            recent = [y for y in years if y >= now_y - 1]; year = max(recent) if recent else max(years); age_years = now_y - year; score, reason = _age_to_score(age_years, year, precise=False)
            if url_year and year == url_year: reason += "（URL年）"
        else:
            score = 0.5; reason = "无明确时间标记"
    if re.search(r"(最新|latest|recent|breaking|just|刚刚|今日|today|本周|本月)", combined, re.I): score = min(score + 0.1, 1.0); reason += "（含时效关键词）"
    return score, reason
def score_freshness(result: dict[str, Any], query_time: float = None) -> dict[str, Any]:
    """评估结果的时效性（优先完整日期 / URL 年 / 最新合理年）。"""
    score, reason = _score_freshness_cached(result.get("url", "") or "", result.get("title", "") or "", result.get("snippet", "") or "")
    return {"score": round(score, 2), "reason": reason}
def _age_to_score(age_years: int, year: int, precise: bool) -> tuple[float, str]:
    if age_years < 0: return 0.4, f"{year}年（未来年份）"
    if age_years == 0: return (0.9 if precise else 0.85), f"{year}年（今年）"
    if age_years == 1: return 0.8, f"{year}年（去年）"
    if age_years <= 2: return 0.65, f"{year}年（{age_years}年前）"
    if age_years <= 5: return 0.45, f"{year}年（{age_years}年前）"
    return 0.25, f"{year}年（{age_years}年前，较旧）"
_RELEVANCE_MIN_COVERAGE = 0.2
# 跨语言相关性：中文问句里的英文专名（项目名/产品名）是最强锚点。只按全部
# unit 的覆盖率算会被中文二元组稀释到阈值以下（实测「Verovo 项目星标数与版本号」
# 对 GitHub/PyPI 结果判 0/2 相关）。拉丁专名命中即视为相关。
_LATIN_ANCHOR_MIN_LEN = 4
_LATIN_ANCHOR_STOPWORDS = frozenset({
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
    "this", "that", "these", "those", "with", "from", "into", "about", "over",
    "under", "between", "through", "during", "before", "after", "above", "below",
    "have", "has", "had", "been", "being", "were", "will", "would", "could",
    "should", "might", "must", "shall", "does", "did", "done", "than", "then",
    "there", "their", "they", "them", "your", "yours", "ours", "also", "just",
    "more", "most", "some", "such", "only", "very", "much", "many", "each",
    "every", "both", "either", "neither", "other", "another", "same", "different",
    "best", "good", "great", "latest", "news", "update", "updates", "review",
    "guide", "tutorial", "compare", "comparison", "difference", "versus",
})
def _latin_anchors(units: set[str]) -> set[str]:
    """查询里的拉丁专名锚点：长度 ≥4 的纯字母词，排除常见英文停用词。"""
    return {u for u in units if u.isascii() and u.isalpha()
            and len(u) >= _LATIN_ANCHOR_MIN_LEN and u not in _LATIN_ANCHOR_STOPWORDS}
def _result_relevant(q_units: set[str], text_units: set[str]) -> bool:
    """跨语言相关性：中文二元组与拉丁词分开计覆盖，拉丁专名命中即相关。"""
    if not q_units:
        return False
    hit = q_units & text_units
    if len(hit) / len(q_units) >= _RELEVANCE_MIN_COVERAGE:
        return True
    return bool(_latin_anchors(q_units) & text_units)
def _relevance_units(text: str) -> set[str]:
    try:
        from rank_signals import relevance_units
        return set(relevance_units(text or ""))
    except ImportError:
        return {(text or "").lower()}
def cross_validate(results: list[dict[str, Any]], query: str) -> dict[str, Any]:
    """多来源交叉验证。"""
    if len(results) < 2: return {"corroboration_level": "insufficient", "score": 0.3, "detail": f"仅 {len(results)} 个结果，无法交叉验证", "agreement_count": 0, "total_sources": len(results), "unique_domains": 0, "url_overlap": 0.0, "content_domains": 0}
    urls = [r.get("url", "") for r in results if r.get("url")]; unique_urls = set(urls); url_overlap = 1 - (len(unique_urls) / max(len(urls), 1)); domains = set(); content_domains = set()
    for r in results:
        url = r.get("url", "")
        if not url: continue
        domain = _normalize_domain(url); domains.add(domain)
        if not is_serp_or_jump_url(url): content_domains.add(domain)
    q_units = _relevance_units(query); content_matches = 0
    for r in results:
        text = f"{r.get('title', '')} {r.get('snippet', '')}"
        if not q_units: continue
        if _result_relevant(q_units, _relevance_units(text)): content_matches += 1
    match_ratio = content_matches / max(len(results), 1); n_content = len(content_domains)
    if match_ratio >= 0.8 and n_content >= 3: level, score = "strong", 0.9
    elif match_ratio >= 0.6 and n_content >= 2: level, score = "moderate", 0.7
    elif match_ratio >= 0.4: level, score = "weak", 0.5
    else:
        level, score = "minimal", 0.3
    return {"corroboration_level": level, "score": round(score, 2), "detail": (f"{content_matches}/{len(results)} 与查询相关，" f"{n_content} 个可吸收域名（总域名 {len(domains)}）"), "agreement_count": content_matches, "total_sources": len(results), "unique_domains": len(domains), "content_domains": n_content, "url_overlap": round(url_overlap, 2)}
_PRIMARY_PLATFORM_PATTERNS = {
    "weibo.com": 0.95,       # 微博原帖
    "zhihu.com": 0.90,       # 知乎回答/文章
    "github.com": 0.90,      # GitHub issue/PR/commit
    "stackoverflow.com": 0.90,
    "xiaohongshu.com": 0.85, # 小红书笔记
    "bilibili.com": 0.85,    # B站视频/动态
    "twitter.com": 0.85,     # X/Twitter 原帖
    "x.com": 0.85,
    "youtube.com": 0.85,    # YouTube 视频
    "reddit.com": 0.80,      # Reddit 原帖
    "medium.com": 0.80,      # Medium 原文
    "dev.to": 0.80,
    "juejin.cn": 0.75,       # 掘金原文
    "cnblogs.com": 0.75,     # 博客园原文
}
_ORIGINAL_MEDIA_PATTERNS = {
    "xinhuanet.com": 0.95,   # 新华社
    "people.com.cn": 0.95,   # 人民网
    "reuters.com": 0.95,     # 路透社
    "bloomberg.com": 0.95,   # 彭博社
    "wsj.com": 0.95,         # 华尔街日报
    "caixin.com": 0.90,      # 财新
    "yicai.com": 0.88,       # 第一财经
    "wallstreetcn.com": 0.88,# 华尔街见闻
    "cls.cn": 0.88,          # 财联社
    "cs.com.cn": 0.90,       # 中证网
    "stcn.com": 0.85,        # 证券时报
    "cnr.cn": 0.88,          # 央广网
    "thepaper.cn": 0.82,     # 澎湃新闻
    "jiemian.com": 0.80,     # 界面新闻
    "36kr.com": 0.75,        # 36氪
    "eastmoney.com": 0.80,   # 东方财富
    "163.com": 0.70,         # 网易新闻
    "sohu.com": 0.70,        # 搜狐新闻
    "sina.com.cn": 0.70,     # 新浪新闻
}
_SECONDARY_PLATFORM_PATTERNS = {
    "baijiahao.baidu.com": 0.35,  # 百家号（自媒体洗稿重灾区）
    "toutiao.com": 0.35,          # 头条号（聚合+洗稿）
    "weixin.qq.com": 0.40,        # 微信公众号（质量参差不齐）
    "guba.eastmoney.com": 0.30,    # 股吧（UGC 讨论）
    "zhuanlan.zhihu.com": 0.55,   # 知乎专栏（部分原创部分转载）
    "k.sina.com.cn": 0.40,        # 新浪博客/聚合
}
_REPOST_MARKERS = ["转载", "转自", "摘自", "编译自", "译自", "综合自", "来源：", "来源:", "原文：", "原文:", "援引", "据援引", "reposted", "via@", "via @", "credit:", "courtesy"]
def score_traceability(result: dict[str, Any]) -> dict[str, Any]:
    """评估搜索结果的可溯源性（Traceability）。"""
    url = result.get("url", "") or ""; title = result.get("title", "") or ""; snippet = result.get("snippet", "") or ""; source = result.get("source", "") or ""
    content_type = result.get("content_type", "") or ""; social_meta = result.get("social_meta"); text = f"{title} {snippet}"
    if not url: return {"score": 0.5, "reason": "无 URL，无法判断可溯源性", "is_primary": False, "platform_type": "unknown"}
    domain = _normalize_domain(url)
    if is_serp_or_jump_url(url): return {"score": 0.10, "reason": "搜索结果页/跳转链，非原始内容", "is_primary": False, "platform_type": "serp"}
    best_primary_score = 0.0; best_primary_domain = ""
    for pattern, score in _PRIMARY_PLATFORM_PATTERNS.items():
        if domain == pattern or domain.endswith("." + pattern):
            if score > best_primary_score: best_primary_score = score; best_primary_domain = pattern
    if best_primary_score > 0:
        has_repost = any(marker in text for marker in _REPOST_MARKERS)
        if has_repost: return {"score": 0.45, "reason": f"原帖平台（{best_primary_domain}）但含转载标记", "is_primary": False, "platform_type": "repost_on_primary"}
        return {"score": best_primary_score, "reason": f"一手信源（{best_primary_domain}）", "is_primary": True, "platform_type": "primary"}
    best_media_score = 0.0; best_media_domain = ""
    for pattern, score in _ORIGINAL_MEDIA_PATTERNS.items():
        if domain == pattern or domain.endswith("." + pattern):
            if score > best_media_score: best_media_score = score; best_media_domain = pattern
    if best_media_score > 0:
        has_repost = any(marker in text for marker in _REPOST_MARKERS)
        if has_repost: return {"score": 0.55, "reason": f"媒体平台（{best_media_domain}）但含转载标记", "is_primary": False, "platform_type": "media_repost"}
        return {"score": best_media_score, "reason": f"原始媒体报道（{best_media_domain}）", "is_primary": True, "platform_type": "official_media"}
    for pattern, score in _SECONDARY_PLATFORM_PATTERNS.items():
        if domain == pattern or domain.endswith("." + pattern): return {"score": score, "reason": f"二手/聚合平台（{pattern}）", "is_primary": False, "platform_type": "aggregator"}
    if content_type == "social_post" or social_meta: return {"score": 0.75, "reason": "社交帖子（content_type=social_post）", "is_primary": True, "platform_type": "social_post"}
    has_repost = any(marker in text for marker in _REPOST_MARKERS)
    if has_repost: return {"score": 0.40, "reason": "含转载/引用标记", "is_primary": False, "platform_type": "repost"}
    return {"score": 0.50, "reason": "无法判断可溯源性（默认中性）", "is_primary": False, "platform_type": "unknown"}
def compute_credibility(results: list[dict[str, Any]], query: str, *, high_stakes: bool = False) -> dict[str, Any]:
    """两阶段综合可信度：Selection × Absorption + Freshness。"""
    query_time = time.time()
    scored_results: list[dict[str, Any]] = []
    for r in results:
        url = r.get("url", ""); source = r.get("source", ""); title = r.get("title", "") or ""; snippet = r.get("snippet", "") or ""; auth = score_authority(url, source, query); _upstream = r.get("upstream_authority")
        if _upstream is None or _upstream == "": _upstream = r.get("authority_level")
        if _upstream is not None and _upstream != "":
            try:
                _lv = int(float(str(_upstream).strip()))
                if 0 <= _lv <= 4: auth = dict(auth); auth["upstream_level"] = _lv
            except (TypeError, ValueError):
                pass
        fresh = score_freshness(r, query_time); density = score_evidence_density(snippet, title); selection = auth["score"]
        if auth.get("is_serp"): selection = min(selection, 0.15)
        absorption = density["absorption_score"]; original_score = r.get("score")
        if original_score is None: original_score = 0.5
        else:
            try:
                original_score = float(original_score)
            except (TypeError, ValueError):
                original_score = 0.5
        trace = score_traceability(r); credibility = (selection * 0.35 + absorption * 0.30 + fresh["score"] * 0.15 + float(original_score) * 0.10 + trace["score"] * 0.10)
        scored_results.append({"title": title, "url": url, "source": source, "snippet": snippet[:180], "credibility": {"final": round(credibility, 3), "selection": round(selection, 3), "absorption": round(absorption, 3), "authority": auth, "freshness": fresh, "evidence_density": density, "original_score": original_score, "traceability": trace}})
    cross = cross_validate(results, query)
    if high_stakes and scored_results:
        boost = 0.0
        if cross["corroboration_level"] == "strong": boost = 0.05
        elif cross["corroboration_level"] == "moderate": boost = 0.02
        for item in scored_results:
            if not item["credibility"]["authority"].get("is_serp"): item["credibility"]["final"] = round(min(item["credibility"]["final"] + boost, 1.0), 3)
            item["credibility"]["consensus_boost"] = boost
    scored_results.sort(key=lambda x: x["credibility"]["final"], reverse=True)
    return {
        "query": query,
        "framework": "selection_x_absorption_v2.3_traceability",
        "results": scored_results,
        "cross_validation": cross,
        "summary": {"total": len(scored_results), "high_credibility": sum(1 for r in scored_results if r["credibility"]["final"] >= 0.7), "medium_credibility": sum(1 for r in scored_results if 0.5 <= r["credibility"]["final"] < 0.7), "low_credibility": sum(1 for r in scored_results if r["credibility"]["final"] < 0.5), "serp_filtered": sum(1 for r in scored_results if r["credibility"]["authority"].get("is_serp")), "best_source": scored_results[0] if scored_results else None},
    }
DAEMON_CONCURRENT = True

def main(ctx=None):
    if ctx is None:
        ensure_utf8_stdio()  # 入口第一件事：钉住 stdout/stderr 编码（见 cli_io）
    out = ctx.stdout if ctx is not None else None
    _p = (lambda *a, **kw: print(*a, file=out, **kw)) if out is not None else print
    _in = ctx.stdin if ctx is not None else sys.stdin
    parser = argparse.ArgumentParser(description="来源可信度评估工具（Selection×Absorption）"); parser.add_argument("query", nargs="?", default="", help="搜索查询词"); parser.add_argument("--stdin", action="store_true", help="从 stdin 读取 JSON 搜索结果")
    parser.add_argument("--json", action="store_true", help="JSON 输出"); parser.add_argument("--high-stakes", action="store_true", help="高后果模式：启用共识微调"); args = parser.parse_args(ctx.args if ctx is not None else None)
    if args.stdin: data = json.load(_in); results = data.get("results", [])
    else:
        results = []
    if not results and args.query:
        _p("需要提供搜索结果进行评估。用法：")
        _p('  echo \'{"results": [...]}\' | python3 evidence.py --stdin --query "查询词"')
        return 1 if ctx is not None else sys.exit(1)
    report = compute_credibility(results, args.query, high_stakes=args.high_stakes)
    if args.json: _p(dumps(report))
    else:
        _p(f"\n来源可信度评估：{report['query']}  [{report['framework']}]"); _p(f"{'='*50}")
        for r in report["results"]:
            c = r["credibility"]; level = "🟢" if c["final"] >= 0.7 else "🟡" if c["final"] >= 0.5 else "🔴"; ed = c.get("evidence_density") or {}; flags = []
            if ed.get("has_numbers"): flags.append("数")
            if ed.get("has_comparison"): flags.append("比")
            if ed.get("has_definition"): flags.append("义")
            if c["authority"].get("is_serp"): flags.append("SERP")
            flag_s = ",".join(flags) if flags else "-"
            _p(f"{level} [{c['final']:.2f}] sel={c['selection']:.2f} abs={c['absorption']:.2f} [{flag_s}] {r['title'][:48]}")
            _p(f"   权威：{c['authority']['score']:.2f} ({c['authority']['reason']})")
            if c["authority"].get("upstream_level") is not None: _p(f"   上游档：{c['authority']['upstream_level']}（upstream_authority 只透传）")
            _p(f"   时效：{c['freshness']['score']:.2f} ({c['freshness']['reason']})")
            _p()
        cv = report["cross_validation"]
        _p(f"交叉验证：{cv['corroboration_level']} (score={cv['score']:.2f})")
        _p(f"  {cv['detail']}"); s = report["summary"]; _p(f"\n总结：🟢高={s['high_credibility']} 🟡中={s['medium_credibility']} " f"🔴低={s['low_credibility']} SERP={s.get('serp_filtered', 0)}")
    return 0
if __name__ == "__main__": main()
