#!/usr/bin/env python3
"""engine_families.py — 搜索源能力族分类（第一性原理重构）"""
from __future__ import annotations
import re
from typing import Any
DEFAULT_FAMILY = "web_general"
_ENGINE_FAMILY_OVERRIDES: dict[str, str] = {
    "byted": "web_general",
    "bocha": "web_general",
    "tavily": "web_general",
    "anysearch": "web_general",
    "octen": "web_general",
    "exa": "web_general",
    "uapi": "web_general",
    "searxng": "web_general",
    "zhihu_global": "web_general",
    "wechat_sogou": "web_general",
    "local_bing": "web_general",
    "local_baidu": "web_general",
    "local_sogou": "web_general",
    "local_360": "web_general",
    "local_jisilu": "social",
    "ecosia": "web_general",
    "qwant": "web_general",
    "shenma": "web_general",
    "so": "web_general",
    "bing_rss": "web_general",
    "saucenao": "misc_vertical",
    "animetrace": "misc_vertical",
    "google_lens": "misc_vertical",
    "tracemoe": "misc_vertical",
    "arxiv": "academic",
    "openalex": "academic",
    "crossref": "academic",
    "semantic_scholar": "academic",
    "dblp": "academic",
    "europepmc": "academic",
    "google_scholar": "academic",
    "local_arxiv": "academic",
    "local_crossref": "academic",
    "local_semantic_scholar": "academic",
    "local_pubmed": "academic",
    "github": "code",
    "pypi": "code",
    "npm": "code",
    "crates": "code",
    "mdn": "code",
    "stackoverflow": "code",
    "gitlab": "code",
    "devto": "code",
    "docker_hub": "code",
    "huggingface": "code",
    "local_github": "code",
    "local_gitlab": "code",
    "local_npm": "code",
    "local_stackoverflow": "code",
    "sina_quote": "finance_market",
    "tencent_quote": "finance_market",
    "em_flow": "finance_market",
    "finviz": "finance_market",
    "eastmoney": "finance_market",
    "cninfo": "finance_market",
    "seeking_alpha": "finance_market",
    "hkex": "finance_market",       # 港交所披露易公告
    "shfe": "finance_market",       # 上期所商品日行情
    "defillama": "finance_market",  # 协议 TVL（链上资金规模）
    "fred": "finance_macro",
    "worldbank": "finance_macro",
    "nbs_stats": "finance_macro",
    "eurostat": "finance_macro",
    "fx_rate": "finance_macro",
    "cfets": "finance_macro",     # 人民币中间价（官方在岸口径）
    "cls_telegraph": "news_flash",
    "em_global_news": "news_flash",
    "jin10": "news_flash",
    "em_miaoxiang": "news_flash",
    "local_bing_news": "news_flash",
    "local_google_news": "news_flash",
    "zhihu": "social",
    "zhihu_questions": "social",
    "zhihu_kb": "personal_data",
    "v2ex": "social",
    "juejin": "social",
    "reddit": "social",
    "twitter": "social",
    "twitter_cli": "social",
    "fxtwitter": "social",
    "x_nitter": "social",
    "xiaohongshu": "social",
    "bilibili": "social",
    "weibo": "social",
    "hackernews": "social",
    "baidu_hot": "hot_trending",
    "toutiao_hot": "hot_trending",
    "bilibili_hot": "hot_trending",
    "zhihu_hot": "hot_trending",
    "ths_hot": "hot_trending",
    "wikipedia": "knowledge",
    "zh_wikipedia": "knowledge",
    "baidu_baike": "knowledge",
    "wikidata": "knowledge",
    "moegirl": "knowledge",
    "free_dictionary": "knowledge",
    "local_wikipedia": "knowledge",
    "local_wiktionary": "knowledge",
    "local_wikiquote": "knowledge",
    "pubchem": "science_chem",
    "openfda": "science_chem",
    "clinicaltrials": "science_chem",
    "uniprot": "science_bio",
    "rcsb_pdb": "science_bio",
    "gbif": "science_bio",
    "usgs": "science_geo",
    "nasa_cmr": "science_geo",
    "local_openstreetmap": "science_geo",
    "openstreetmap": "science_geo",
    "courtlistener": "legal",
    "wenshu": "legal",
    "itunes": "media_book",
    "open_library": "media_book",
    "weread": "media_book",
    "douban_book": "media_book",
    "gutenberg": "media_book",
    "musicbrainz": "media_book",
    "openverse": "media_book",
    "imdb": "media_book",
    "local_imdb": "media_book",
    "thesportsdb": "sports",
    "wayback_cdx": "archive",
    "archive_org": "archive",
    "steam": "misc_vertical",
    "polymarket": "misc_vertical",
    "qweather": "misc_vertical",
    "rfc_editor": "misc_vertical",
    "models_dev": "misc_vertical",
    "itotii": "misc_vertical",
    "urban_dictionary": "misc_vertical",
    "know_your_meme": "misc_vertical",
    "coingecko": "misc_vertical",
    "train": "misc_vertical",
    "bocha_ai": "structured_card",
    "local_search": "web_general",
    "tencent_kline": "finance_market",
    "qq_music": "media_book",
    "usda": "science_bio",
    "opensky": "structured_card",
    "electricity_maps": "misc_vertical",
    "tatoeba": "knowledge",
    "figshare": "academic",
    "searchmysite": "web_general",
    "lieu": "web_general",
    "cnii": "academic",
    "ndl": "knowledge",
    "kor_law": "legal",
    "hatena_bookmark": "social",
    "dnb": "knowledge",
    "doaj": "academic",
    "europeana": "knowledge",
    "hal": "academic",
    "eu_opendata": "misc_vertical",
    "open_meteo": "structured_card",
    "open_meteo_aq": "structured_card",
    "opencitations": "academic",
    "gov_policy": "legal",
    "qiita": "social",
    "fr_opendata": "misc_vertical",
    "biorxiv": "academic",
    "openreview": "academic",
    "datacite": "academic",
    "zenodo": "academic",
    "tinyfish_paper": "academic",
    "k10plus": "academic",     # 德国最大联合目录：书目/馆藏
    "core": "academic",
    "openaire": "academic",    # EU 资助科研与开放获取文献聚合
    "deps_dev": "code",
    "endoflife": "code",
    "local_seek": "code",
    "local_yandex": "web_general",
    "ror": "knowledge",        # 研究机构标识
    "opencorporates": "knowledge",
    "gleif": "knowledge",        # 全球法人 LEI 注册库
    "wikisource": "knowledge",
    "zdic": "knowledge",       # 汉典：字义/音韵/字源
    "bangumi": "media_book",
    "jikan": "media_book",
    "tvmaze": "media_book",
    "douban_movie": "media_book",
    "deezer": "media_book",
    "listenbrainz": "media_book",
    "netease_music": "media_book",
    "local_goodreads": "media_book",
    "artic": "media_book",     # 芝加哥艺术博物馆馆藏
    "cleveland": "media_book",
    "met_museum": "media_book",
    "nasa_images": "media_book",
    "obis": "science_bio",
    "worms": "science_bio",
    "iplant": "science_bio",   # 中文植物名 → 学名/分类（补 gbif 的中文盲区）
    "who_don": "science_bio",  # WHO 疫情暴发通报
    "who_gho": "science_bio",  # WHO 全球卫生指标
    "soilgrids": "science_geo",
    "noaa_swpc": "science_geo",
    "satnogs": "science_geo",
    "tle_mirror": "science_geo",
    "gdacs": "science_geo",    # 全球多灾种预警
    "carbon_intensity": "science_geo",
    "energy_charts": "science_geo",
    "egov_law": "legal",
    "flk_law": "legal",
    "gov_regulations": "legal",
    "openstd": "legal",        # 国标全文公开系统
    "std_samr": "legal",       # 全国标准信息公共服务平台
    "nhtsa_vpic": "legal",     # 车辆型式认证（法规型数据，非行情）
    "nvd": "security",
    "crt_sh": "security",      # 证书透明度日志：子域名/证书情报
    "un_comtrade": "finance_macro",
    "gdelt": "news_flash",     # 全球新闻事件数据库
    "people_daily": "news_flash",
    "sspai": "social",
    "redskill": "social",
    "zhihu_hot_app": "hot_trending",
    "marginalia": "web_general",   # 独立爬虫索引，确属全网搜索
    "wiby": "web_general",         # 老式手工网页索引，同上
    "brave": "web_general",
    "felo": "web_general",
    "firecrawl": "web_general",
    "keenable": "web_general",
    "metaso": "web_general",
    "parallel": "web_general",
    "parallel_free": "web_general",
    "seltz": "news_flash",
    "tinyfish": "web_general",
    "tinyfish_news": "news_flash",
    "you": "web_general",
    "google_news": "news_flash",
    "wolframalpha": "structured_card",
    "google_patents": "misc_vertical",
    "realtime_index": "misc_vertical",
    "gbfs_nyc": "misc_vertical",   # 共享单车站点
    "twitter_syndication": "social",
    "yna": "world_news", "tass": "world_news", "aljazeera": "world_news",
    "elpais": "world_news", "folha": "world_news", "lefigaro": "world_news",
    "faz": "world_news", "nhk": "world_news", "matichon": "world_news",
    "vnpress": "world_news", "antara": "world_news", "hurriyet": "world_news",
    "ynet": "world_news", "ct24": "world_news",
    "guardian_rss": "world_news", "france24": "world_news", "dw_news": "world_news",
}
FAMILY_LABELS: dict[str, str] = {
    "web_general": "全网搜索",
    "academic": "学术文献",
    "code": "代码/包/文档",
    "finance_market": "行情/资金",
    "finance_macro": "宏观数据",
    "news_flash": "快讯/电报",
    "social": "社区 UGC",
    "hot_trending": "热榜",
    "knowledge": "百科/实体",
    "science_chem": "化学/药学",
    "science_bio": "生物/蛋白",
    "science_geo": "地球/空间",
    "legal": "法律判例",
    "media_book": "媒体/图书",
    "sports": "体育",
    "archive": "归档/历史",
    "dataset": "科研/开放数据集",
    "structured_card": "垂直结构化模态卡",
    "personal_data": "个人数据（本人创作/收藏/关注）",
    "misc_vertical": "其他垂直",
    "security": "安全情报",
    "verification": "声明核验",
    "world_news": "本地新闻流",
    "shopping": "购物",
    "ai_labs": "AI 实验室一手",
}

def family_of(engine: str, spec: dict[str, Any] | None = None) -> str:
    """返回引擎的能力族。"""
    if spec and isinstance(spec, dict):
        f = spec.get("family")
        if isinstance(f, str) and f: return f
    return _ENGINE_FAMILY_OVERRIDES.get(engine, DEFAULT_FAMILY)
_FINANCE_DOMAINS = frozenset({
    "stock_query", "us_stock", "us_fundamentals", "fund_query",
    "futures_market", "financial_news", "cls_telegraph_search",
    "em_news_search", "jin10_flash", "macro_data", "fx_query",
    "sec_filings", "ths_hot_search",
})

def _spec_family_lookup(engine: str) -> str | None:
    """惰性查外置 spec 的 family 声明，补齐未进 _ENGINE_FAMILY_OVERRIDES 的源。"""
    import os
    spec_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engines", "specs", f"{engine}.yaml")
    try:
        with open(spec_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("family:"):
                    val = line.split(":", 1)[1].strip().strip("\"'")
                    return val or None
    except OSError:
        return None
    return None

def is_finance_domain(domain: dict[str, Any] | None) -> bool:
    """域是否按财经口径交付。"""
    d = domain or {}
    if d.get("name") in _FINANCE_DOMAINS: return True
    prim = d.get("primary")
    if isinstance(prim, str) and prim:
        try:
            fam = family_of(prim)
            if fam == "web_general": fam = _spec_family_lookup(prim) or fam
            return fam in ("finance_market", "finance_macro")
        except Exception:  # 族表异常不应改变路由（保守按非财经处理）
            return False
    return False
ENGINE_LANGS: dict[str, list[str]] = {
    "hackernews": ["en"], "reddit": ["en"], "twitter": ["en"],
    "nitter": ["en"], "lobsters": ["en"],
    "openalex": ["en"], "europepmc": ["en"],
    "zhihu": ["zh"], "zhihu_global": ["zh"], "zhihu_hot": ["zh"],
    "zhihu_questions": ["zh"], "zhihu_kb": ["zh"],
    "zhihu_user": ["zh"], "zhihu_content": ["zh"],
    "bilibili": ["zh"], "v2ex": ["zh"], "xiaohongshu": ["zh"],
    "weibo": ["zh"], "baidu_baike": ["zh"], "moegirl": ["zh"],
    "cn_encyclopedia": ["zh"], "gov_policy": ["zh"], "cn_ai_news": ["zh"],
    "wechat_sogou": ["zh"], "baidu_hot": ["zh"], "toutiao_hot": ["zh"],
    "bilibili_hot": ["zh"], "juejin": ["zh"], "cnblogs": ["zh"],
    "wenshu": ["zh"], "kor_law": ["ko"],
    "bocha": ["zh", "en"], "bocha_ai": ["zh", "en"], "byted": ["zh", "en"],
    "octen": ["zh", "en"], "tencent_kline": ["zh", "en"],
    "eastmoney": ["zh", "en"], "sina_quote": ["zh", "en"],
    "tencent_quote": ["zh", "en"], "em_flow": ["zh", "en"],
    "em_global_news": ["zh", "en"], "em_miaoxiang": ["zh", "en"],
    "jin10": ["zh", "en"], "ths_hot": ["zh", "en"],
    "cls_telegraph": ["zh", "en"], "finviz": ["en"],
    "yna": ["ko"], "nhk": ["ja"], "tass": ["ru"], "aljazeera": ["ar"],
    "elpais": ["es"], "folha": ["pt"], "lefigaro": ["fr"], "faz": ["de"],
    "matichon": ["th"], "vnpress": ["vi"], "antara": ["id"],
    "hurriyet": ["tr"], "ynet": ["he"], "ct24": ["cs"],
    "cnii": ["ja"],
    "qiita": ["ja"], "hatena_bookmark": ["ja"],
}
ENGINE_LANGS_DEFAULT = ("*",)
_SCRIPT_FAMILY_LANGS: dict[str, tuple[str, ...]] = {
    "cyrillic": ("ru", "uk", "bg", "sr", "mk", "be"),
    "arabic": ("ar", "fa", "ur"),
    "hebrew": ("he",),
    "thai": ("th",),
    "devanagari": ("hi", "mr", "ne"),
    "greek": ("el",),
}
_LANG_HINT_WORDS: dict[str, tuple[str, ...]] = {
    "ko": ("뉴스",), "ru": ("новости",), "ar": ("أخبار",),
    "es": ("noticias", "últimas noticias", "español", "qué es"),
    "pt": ("notícias", "português", "o que é"),
    "fr": ("actualités", "nouvelles", "français", "qu'est-ce"),
    "de": ("nachrichten", "aktuell", "deutsch", "was ist", "warum"),
    "ja": ("ニュース",), "th": ("ข่าว",),
    "vi": ("tin tức", "tiếng việt", "là gì"),
    "id": ("berita", "terbaru", "bahasa indonesia", "apa itu"),
    "tr": ("haberler", "gündem", "türkçe", "nedir"),
    "it": ("notizie", "italiano", "cos'è", "che cos'è"),
    "he": ("חדשות",), "cs": ("zprávy",),
}
_LANG_HINT_MATCHERS: list[tuple[str, re.Pattern[str] | None, str]] = [
    (lang, re.compile(rf"\b{re.escape(w.lower())}\b") if w.isascii() else None, w.lower())
    for lang, words in _LANG_HINT_WORDS.items()
    for w in words
]

def lang_hint_from_query(query: str) -> str:
    """从查询文本里的实词推断语言；无命中返回 ""。"""
    low = (query or "").lower()
    if not low: return ""
    for lang, pattern, needle in _LANG_HINT_MATCHERS:
        if pattern is not None:
            if pattern.search(low): return lang
        elif needle in low: return lang
    return ""

def engine_langs(engine: str, spec: dict[str, Any] | None = None) -> set[str]:
    """引擎语言能力集合。优先级：spec.langs > ENGINE_LANGS > 默认 ["*"]。"""
    if spec and isinstance(spec.get("langs"), list) and spec["langs"]: return {str(x) for x in spec["langs"]}
    got = ENGINE_LANGS.get(engine)
    if got: return set(got)
    return set(ENGINE_LANGS_DEFAULT)

def lang_allows(engine: str, lang: str, spec: dict[str, Any] | None = None) -> bool:
    """该引擎对 lang 是否有召回价值（"*" = 语言中立）。"""
    langs = engine_langs(engine, spec)
    if "*" in langs or lang in langs: return True
    return any(code in langs for code in _SCRIPT_FAMILY_LANGS.get(lang, ()))

def engines_not_for_lang(engines: list[str], lang: str,
                         specs: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """对 lang 无召回价值的引擎名单（供 ja/ko 组合过滤——剔除中文绑定源）。"""
    out: list[str] = []
    for e in engines:
        spec = (specs or {}).get(e); langs = engine_langs(e, spec)
        if "*" in langs or lang in langs: continue
        if "zh" in langs:
            out.append(e)
    return out

def engines_demote_for_lang(engines: list[str], lang: str,
                            specs: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """语言重排降级名单：对该查询语言无召回价值的源，整体移尾。"""
    out: list[str] = []
    for e in engines:
        spec = (specs or {}).get(e); langs = engine_langs(e, spec)
        if "*" in langs or lang in langs: continue
        if _SCRIPT_FAMILY_LANGS.get(lang) and any(code in langs for code in _SCRIPT_FAMILY_LANGS[lang]): continue
        if lang == "zh":
            if family_of(e, spec) == "social":
                out.append(e)
        elif "en" not in langs:
            out.append(e)
    return out

def family_candidates(family: str, lang: str = "*",
                      *, enabled: set[str] | None = None,
                      specs: dict[str, dict[str, Any]] | None = None,
                      mode: str = "auto",
                      limit: int | None = None) -> list[str]:
    """能力族 × 语言 × 模式 → 可用源排序（分发层单一取源口）。"""
    if specs is None:
        try:
            from config import get_engines
            specs = get_engines(routable_only=(enabled is None))
        except Exception:
            specs = {}
    out: list[str] = []
    for name, spec in (specs or {}).items():
        if not isinstance(spec, dict): continue
        if spec.get("enabled") is False or spec.get("explicit_only"): continue
        if enabled is not None and name not in enabled: continue
        if family_of(name, spec) != family: continue
        if lang and lang != "*" and not lang_allows(name, lang, spec): continue
        if mode in ("fast", "budget") and \
                (spec.get("cost_tier") or "free") == "paid":
            continue
        out.append(name)
    def _prio(n: str) -> tuple:
        s = (specs or {}).get(n) or {}; p = s.get("priority"); return (p if isinstance(p, (int, float)) else 999, n)
    out.sort(key=_prio)
    if limit:
        out = out[:limit]
    return out

def family_label(family: str) -> str:
    return FAMILY_LABELS.get(family, family)

def dedupe_by_family(engine_list: list[str], max_per_family: int = 2,
                     spec_lookup: dict[str, dict[str, Any]] | None = None,
                     limit_families: frozenset[str] | None = None) -> list[str]:
    """按能力族去重：同族至多保留 max_per_family 个，避免同质源堆叠。"""
    spec_lookup = spec_lookup or {}
    counts: dict[str, int] = {}
    out: list[str] = []
    for e in engine_list:
        f = family_of(e, spec_lookup.get(e))
        if limit_families is not None and f not in limit_families:
            out.append(e); continue
        if counts.get(f, 0) >= max_per_family: continue
        counts[f] = counts.get(f, 0) + 1; out.append(e)
    return out
_REFILL_EXCLUDED_FAMILIES = frozenset({"misc_vertical", "hot_trending", "world_news", "media_book", "archive", "personal_data"})

def complement_refill(
    combo: list[str],
    *,
    enabled: set[str] | None = None,
    spec_lookup: dict[str, dict[str, Any]] | None = None,
    domain_primary: str | None = None,
    max_slots: int = 2,
) -> list[str]:
    """能力互补回填：为「全 web_general」的 combo 追加互补能力族的启用引擎。"""
    if not combo: return combo
    if enabled is None or not spec_lookup: return combo
    if any(family_of(e, spec_lookup.get(e)) != "web_general" for e in combo): return combo
    primary_cov = set((spec_lookup.get(domain_primary or "") or {}).get("coverage") or [])
    if not primary_cov: return combo
    represented = {family_of(e, spec_lookup.get(e)) for e in combo}
    candidates: list[tuple[tuple, str]] = []
    for name in enabled:
        if name in combo: continue
        spec = spec_lookup.get(name) or {}; fam = family_of(name, spec)
        if fam in represented or fam in _REFILL_EXCLUDED_FAMILIES: continue
        if set(spec.get("coverage") or []) & primary_cov:
            p = spec.get("priority"); prio = p if isinstance(p, (int, float)) else 999; candidates.append(((prio, name), name))
    candidates.sort(key=lambda x: x[0])
    return combo + [name for _, name in candidates[:max_slots]]

def describe_families() -> str:
    """调试/文档用：列出所有族及其成员。"""
    lines = []
    for f, label in FAMILY_LABELS.items():
        members = [e for e, ef in _ENGINE_FAMILY_OVERRIDES.items() if ef == f]
        if members:
            lines.append(f"  {f} ({label}): {', '.join(sorted(members))}")
    return "\n".join(lines)
if __name__ == "__main__":
    import sys
    sys.path.insert(0, __file__.rsplit("/", 1)[0]); print("能力族全景："); print(describe_families())
