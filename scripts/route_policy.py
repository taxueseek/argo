#!/usr/bin/env python3
"""route_policy.py — 预算与保留策略（combo 定稿的最后一道）。"""
from __future__ import annotations
import os
import re
from typing import Any
GROK_ENGINES = frozenset({"grok_web", "grok_x"})
GROK_TIMEOUT_CAP = 120

def grok_route_error(engine: str, domain: str = "web") -> str | None:
    """付费单源不能混入组合，也不能静默走其他域的默认搜索。"""
    if not GROK_ENGINES.intersection(e.strip() for e in str(engine).split(",")):
        return None
    if engine not in GROK_ENGINES:
        return "grok_x / grok_web 必须单独指定"
    if domain != "web" and not (engine == "grok_x" and domain == "social"):
        return f"{engine} 不支持 domain={domain}"
    return None

_VERTICAL_NEW_SOURCE: dict[str, tuple[str, ...]] = {
    "species_search": ("worms",),               # 海洋分类学权威命名，无重叠
    "medical": ("who_don",),                    # 疫情通报，与 clinicaltrials/openfda 不同能力
    "book_search": ("k10plus",),                # 德语区最大联合目录，补区域空白
    "film_search": ("tvmaze",),                 # 电视剧元数据（imdb/douban 偏电影）
    "sports_search": ("openf1", "openligadb"),  # F1/德甲结构化赛程比分
    "org_entity": ("ror",),                     # 研究机构标识（含域名映射）
    "media_search": ("deezer", "listenbrainz"),  # 国际曲库 + 开源收听记录，能力互不重叠
    "hot_trending": ("weibo_hot", "douyin_hot"),  # 微博/抖音两条主榜单，该域原先一条都没有
    "cn_tech_community": ("csdn",),               # 中文技术社区最大一站，补掘金/少数派之外
    "financial_news": ("wallstreetcn",),          # 快讯流上游与财联社/金十不同源
    "weather_query": ("weather_cn",),             # 国内城市实况，补国际源的城市覆盖缺口
    "intl_news_flash": ("guardian_rss", "france24", "dw_news"),  # 一手外媒实时流，补英文主流媒体直采空白
    "claim_check": ("factcheck_org", "full_fact"),               # 美/英两法域核查口径
    "academic": ("local_pubmed", "cnii", "hf_papers"),  # 生物医学全文 + 日本学术 + HF 论文社交信号
    "soil_agri": ("openfoodfacts",),   # 食品成分库：补 usda（单一国别）之外的多国食品数据
    "skill_search": ("explainx", "skills_sh"),
    "semantic_discovery": ("mwmbl",),
    "dataset_search": ("kaggle", "hf_datasets"),
    "package_search": ("maven", "nuget"),
    "security_search": ("cisa_alerts",),
    "english_tech": ("eng_blogs",),
    "social": ("x_nitter",),  # Nitter 免登录搜索：fxtwitter 返回 503 或浏览器未登录时使用
}
_VERTICAL_KEEP: frozenset[str] = frozenset({"film_search", "sports_search", "geo_places", "org_entity", "media_search", "modal_card", "astro_space", "energy_grid", "transport_rt", "vehicle_data", "japan_law", "soil_agri", "species_search", "art_museum", "anime_encyclopedia", "book_search", "medical", "earth_science"})
def _new_source_budget_extra(domain: dict[str, Any] | None, engines_combo: list[str], enabled: set[str], *, mode: str, depth: str, context: str, live_combo: list[str] | None = None, excluded: set[str] | None = None) -> int:
    if not domain or not engines_combo: return 0
    _excl = excluded or set()
    pending = [e for e in _VERTICAL_NEW_SOURCE.get(domain.get("name"), ()) if e in engines_combo and e in enabled and e not in _excl]
    if not pending: return 0
    deepest = max(engines_combo.index(e) + 1 for e in pending)
    if live_combo: deepest = max([deepest] + [live_combo.index(e) + 1 for e in pending if e in live_combo])
    try:
        from engine_policy import combo_budget
        base = combo_budget(mode=mode, depth=depth, context=context)
    except Exception:
        return 0
    if base is None:  # 不截断的模式（deep/research）
        return 0
    cap = 2 if ((mode or "auto") in ("fast", "budget") or (depth or "fast") == "fast") else 4; return min(max(deepest - base, 0), cap)
def _apply_engine_policy(engines_combo: list[str], *, mode: str = "auto", depth: str = "fast", context: str = "search", engines_boost: list[str] | None = None, enabled: set[str] | None = None, must_keep: list[str] | None = None, budget_extra: int = 0) -> list[str]:
    try:
        from engine_policy import boost_into_combo, combo_budget, filter_combo_by_policy
    except ImportError:
        return engines_combo
    out = list(engines_combo or [])
    if engines_boost: out = boost_into_combo(out, engines_boost, enabled=enabled)
    out = filter_combo_by_policy(out, mode=mode, depth=depth, context=context, budget_extra=budget_extra)
    if must_keep:
        budget = combo_budget(mode=mode, depth=depth, context=context, extra=budget_extra); keep_set = set(must_keep)
        for e in must_keep:
            if not e or e in out: continue
            if budget is not None and len(out) >= budget:
                replace_idx = next((i for i in range(len(out) - 1, -1, -1) if out[i] not in keep_set), None)
                if replace_idx is not None: out = out[:replace_idx] + out[replace_idx + 1:] + [e]
                else:
                    out.append(e)
            else:
                out.append(e)
        seen: set[str] = set()
        deduped: list[str] = []
        for e in out:
            if e not in seen: seen.add(e); deduped.append(e)
        out = deduped
    return out
def domain_lang_excluded(domain: dict[str, Any] | None, query: str, specs: dict[str, Any] | None, extra_engines: list[str] | None = None) -> set[str]:
    """域声明 zh_filter_en_only 且查询含中文时，返回被语言门禁排除的纯英文引擎集合。"""
    if not domain or not query or not any("\u4e00" <= ch <= "\u9fff" for ch in query):
        return set()
    zh_filter = bool(domain.get("zh_filter_en_only")) or (domain.get("name") in ("tech_deep", "academic"))
    if not zh_filter:
        return set()
    from engine_families import engine_langs
    spec_map = specs if specs else None
    if spec_map is None:
        from config import get_engines
        loaded = get_engines()
        spec_map = loaded if isinstance(loaded, dict) else {}
    candidates = set(domain.get("engines_combo") or ())
    if extra_engines:
        candidates.update(extra_engines)
    return {e for e in candidates if engine_langs(e, spec_map.get(e)) == {"en"}}
def _apply_policy_with_new_source_slots(domain: dict[str, Any] | None, engines_combo: list[str], *, mode: str, depth: str, context: str, enabled: set[str] | None = None, engines_boost: list[str] | None = None, must_keep: list[str] | None = None, excluded: set[str] | None = None) -> list[str]:
    _excl = excluded or set()
    declared = list((domain or {}).get("engines_combo") or [])
    live = [e for e in _VERTICAL_NEW_SOURCE.get((domain or {}).get("name"), ()) if e in declared and e not in _excl and (enabled is None or e in enabled)]
    keep = [e for e in (must_keep or []) if e not in _excl]
    if (mode or "auto") not in ("fast", "budget"):
        for e in live:
            if e not in keep: keep.append(e)
    return _apply_engine_policy(engines_combo, mode=mode, depth=depth, context=context, engines_boost=engines_boost, enabled=enabled, must_keep=keep or None, budget_extra=_new_source_budget_extra(domain, declared or engines_combo, enabled or set(), mode=mode, depth=depth, context=context, live_combo=engines_combo, excluded=_excl))
def is_pure_combo_domain(domain: dict[str, Any] | None) -> bool:
    """域是否声明 pure_combo（保持纯结构化路径，不混入通用/地理/次域源）。"""
    d = domain or {}; return bool(d.get("pure_combo")) or d.get("name") == "modal_card"
def apply_domain_combo_rules(domain: dict[str, Any], engines_combo: list[str], query: str, enabled: set[str], specs: dict[str, Any]) -> list[str]:
    """应用声明式域策略（zh_filter_en_only / 宏观区域前置），减轻 route.py 负担。"""
    excluded = domain_lang_excluded(domain, query, specs, extra_engines=engines_combo)
    if excluded:
        engines_combo = [e for e in engines_combo if e not in excluded]
        if not engines_combo:
            if domain.get("name") == "academic":
                engines_combo = [e for e in ["arxiv", "openalex", "crossref", "semantic_scholar"] if e in enabled]
            else:
                engines_combo = [e for e in ["arxiv", "anysearch", "local_search"] if e in enabled]
    if domain.get("name") == "macro_data":
        from macro_countries import is_foreign_macro_query
        _explicit_fred = bool(re.search(r"(?i)\bfred\b", query))
        if _explicit_fred and "fred" in engines_combo:
            engines_combo = ["fred"] + [e for e in engines_combo if e != "fred"]
        elif is_foreign_macro_query(query) and "worldbank" in engines_combo:
            engines_combo = ["worldbank"] + [e for e in engines_combo if e != "worldbank"]
        if "nbs_stats" in engines_combo and ("中国" in query or "china" in query.lower()): engines_combo = ["nbs_stats"] + [e for e in engines_combo if e != "nbs_stats"]
    if domain.get("name") == "weather_query":
        # 天气域语言领队（2026-12-22 实测后收口）：非中文查询不得由中文源 byted/qweather
        # 领队——实测泰语「อากาศ กรุงเทพ」组合 [byted, weather, weather_cn] 无全球源
        # open_meteo，交付层只能回落网页噪声；英文「weather in bangkok」同病。
        # 反之中文查询保持既有顺序（open_meteo 已在中文路由前置，本规则不动中文）。
        # 判据用查询脚本而非 primary_lang：泰语共享天气触发词的 unless 曾让
        # 「อากาศ กรุงเทพ」primary_lang=thai 却仍走中文组合，故以脚本存在性为准。
        # 判据改为「是不是中文」而非「有没有 CJK 字符」：上一版只把 Hangul 与假名
        # 移出 CJK，但日语天气（「東京の天気は？」「天気 大阪」）几乎都含汉字，
        # 仍被 _has_cjk 挡住、领队还是中文源 byted/weather_cn，与韩语被挡同根。
        # 2026-12-24 二次收口：以 lang_detect 的 primary_lang 为准（zh 才算中文），
        # 探测不到时退回「有汉字且无假名」的保守判据，中文天气查询不受影响。
        try:
            from lang_detect import detect_language as _detect_lang
            _q_lang = _detect_lang(query)
        except Exception:
            _q_lang = None
        if _q_lang is None:
            _has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in query) and not any("぀" <= ch <= "ヿ" for ch in query)
        else:
            _has_cjk = _q_lang == "zh"
        _has_thai = any("\u0e00" <= ch <= "\u0e7f" for ch in query)
        # 外语天气触发词与 weather_query 域声明（config.yaml）同源，避免名单再次漂移：
        # 含俄语 погода/прогноз、阿拉伯语 الطقس/توقعات、韩语 날씨/예보 等域已认的说法。
        _is_foreign_weather = _has_thai or (not _has_cjk and re.search(r"(?i)\b(weather|forecast|temperature|degrees?|cuaca|prakiraan|météo|prévision|tiempo|pronóstico|Wetter|Vorhersage|thời\s*tiết|dự\s*báo)\b|อากาศ|พยากรณ์|อุณหภูมิ|погод\w*|прогноз|الطقس|توقعات|درجات|מזג|תחזית|날씨|예보|기온|몇\s*도|天気|予報|気温|hava\s*(?:durumu|tahmini)|počasí|předpověď", query))
        if _is_foreign_weather:
            # open_meteo 可能已在 _get_engines_combo 的自适应准入被挤出（泰语分 0.236
            # < 0.3 阈值，实测组合只剩 [qweather, byted, weather]）：外语天气必须保住
            # 全球源，否则领队规则无源可提。仅当声明组合含 open_meteo 且已启用时补回前置。
            if "open_meteo" in (domain.get("engines_combo") or []) and "open_meteo" in enabled:
                engines_combo = ["open_meteo"] + [e for e in engines_combo if e != "open_meteo"]
    return engines_combo
def resolve_pure_combo_fallback(domain: dict[str, Any]) -> list[str]:
    """pure_combo 域（如 modal_card）缺可用引擎时保留声明组合，避免误入通用兜底。"""
    declared = list(domain.get("engines_combo") or [])
    if not declared and domain.get("primary"): declared = [domain["primary"]]
    try:
        from engine_env import is_engine_allowed_by_env
        return [e for e in declared if is_engine_allowed_by_env(e)] or declared
    except ImportError:
        return declared
def build_domain_must_keep(domain: dict[str, Any], features: dict[str, Any] | None, enabled: set[str], pure_combo: bool, is_dead_fn) -> list[str]:
    """组装域级保底列表（地理特征 + 垂直域主源 + modal_card/geo_places 专属项）。"""
    must_keep: list[str] = []
    if (features or {}).get("has_geo") and "local_openstreetmap" in enabled and not pure_combo:
        try:
            from engine_families import is_finance_domain
            _finance = is_finance_domain(domain)
        except ImportError:  # pragma: no cover
            _finance = False
        if not _finance: must_keep.append("local_openstreetmap")
    if domain.get("name") in _VERTICAL_KEEP:
        p = domain.get("primary")
        if p and p not in must_keep and (p in enabled or pure_combo) and not is_dead_fn(p): must_keep.append(p)
        if domain.get("name") == "modal_card":
            for e in domain.get("engines_combo") or []:
                if e not in must_keep and (e in enabled or pure_combo): must_keep.append(e)
        if domain.get("name") == "geo_places" and "local_openstreetmap" in enabled:
            if "local_openstreetmap" not in must_keep: must_keep.append("local_openstreetmap")
    return must_keep


# ─── 显式专用源的确定性模式种子 ──────────────────────────────────────────────
# explicit_only 的免费源不进口碑候选池（防误触发），但「命中明确形态」时
# 应被自动带入：DOI、应用商店评分、数学文献、AI 实验室公告、中文社科。
# 只在匹配对应模式且环境就绪时启用；ARGO_PATTERN_SEEDS=0 可整体关闭。
_PATTERN_SEED_RULES: tuple[dict[str, Any], ...] = (
    {
        "engine": "doi",
        "match": re.compile(r"(?<![\w/])10\.\d{4,9}/[^\s]+", re.I),
        "unless": re.compile(r"(被引|施引|谁引用|引用了|参考文献|cited\s+by|citing|references)", re.I),
    },
    {
        "engine": "unpaywall",
        "match": re.compile(r"(?<![\w/])10\.\d{4,9}/[^\s]+", re.I),
        "requires": re.compile(r"(免费全文|开放获取|open\s*access|full\s*text|免费下载|\boa\b)", re.I),
        "unless": re.compile(r"(被引|施引|谁引用|引用了|参考文献|cited\s+by|citing|references)", re.I),
    },
    {
        "engine": "appstore",
        "match": re.compile(
            r"(?i)(?:app\s*store|应用商店|苹果商店)|(?:(?:ios|iphone|ipad|mac\s*app).{0,24}(?:评分|评论|版本|排行|应用))"
        ),
    },
    {
        "engine": "zbmath",
        "match": re.compile(r"(?i)(?:数学|mathematics?|math|algebra|topology|number\s+theory|geometry|数论|几何|代数|拓扑)"),
        "requires": re.compile(r"(?i)(?:论文|文献|定理|期刊|paper|journal|theorem|survey)"),
    },
    {
        "engine": "ai_labs",
        "match": re.compile(r"(?i)(?<![a-z0-9])(?:openai|deepmind|anthropic|huggingface|meta\s+ai|apple\s+ml|google\s+ai|ai\s+labs?)(?![a-z0-9])"),
        "requires": re.compile(r"(?i)(?:博客|blog|公告|发布|研究|论文|模型|release|announcement|research)"),
    },
    {
        "engine": "ncpssd",
        "match": re.compile(r"(?i)(?:哲学社会科学|社科文献|cssci|中文核心期刊|国家哲学社会科学)"),
    },
    {
        "engine": "zhihu_questions",
        "match": re.compile(r"(?i)(?:知乎).{0,30}(?:问题|讨论|怎么看|如何评价|推荐问题)|(?:如何评价).{0,30}知乎"),
        "domains": frozenset({"zhihu_content"}),
    },
    {
        "engine": "zhihu_kb",
        "match": re.compile(r"(?i)(?:知乎).{0,20}(?:知识库|专栏|收藏|我的)"),
        "domains": frozenset({"zhihu_content"}),
    },
    # 零基接线：此前落预算窗外的 13 个源，改为命中明确形态时作为模式种子进入。
    # 不匹配窄形态时不打扰默认预算；requires 依赖（如 xhs CLI）缺失时不注入。
    {
        "engine": "crossref",
        "match": re.compile(r"(?i)crossref|(?:10\.\d{4,9}/\S+.{0,40}(?:元数据|metadata|文献信息|引用信息|citation))"),
    },
    {
        "engine": "dblp",
        "match": re.compile(r"(?i)\bdblp\b"),
        "requires": re.compile(r"(?i)(?:论文|文献|paper|bibliography|conference|会议|期刊)"),
    },
    {
        "engine": "europepmc",
        "match": re.compile(r"(?i)(?:europe\s*pmc|\bpubmed\b|\bpmc\b|生物医学|临床(?:试验|研究)|clinical\s+trial|medrxiv|biorxiv)"),
    },
    {
        "engine": "cn_ai_news",
        "match": re.compile(r"(?i)(?:(?:人工智能|大模型|AI).{0,24}(?:新闻|快讯|动态|资讯|融资)|(?:新闻|快讯|动态|资讯).{0,12}(?:人工智能|大模型|AI))"),
    },
    {
        "engine": "docker_hub",
        "match": re.compile(r"(?i)(?:docker\s*hub|docker\s*镜像|docker\s*image|docker\s*pull|容器镜像)"),
    },
    {
        "engine": "zhihu_hot_app",
        "match": re.compile(r"(?i)(?:知乎热榜|知乎热搜)"),
    },
    {
        "engine": "parallel",
        "match": re.compile(r"(?i)(?:parallel\.ai|parallel\s*(?:搜索|搜索api|search|api))"),
    },
    {
        "engine": "you",
        "match": re.compile(r"(?i)(?:you\.com|you\s*搜索|you\s*search|\bydc\b)"),
    },
    {
        "engine": "weibo",
        "match": re.compile(r"(?i)(?:微博|weibo)"),
        "domains": frozenset({"social"}),
    },
    {
        "engine": "xiaohongshu",
        "match": re.compile(r"(?i)(?:小红书|xiaohongshu|\bxhs\b)"),
        "domains": frozenset({"social"}),
    },
    {
        "engine": "nasa_images",
        "match": re.compile(r"(?i)(?:nasa.{0,20}(?:图片|图像|照片|image|photo)|nasa_images)"),
    },
    {
        "engine": "vam",
        "match": re.compile(r"(?i)(?:v\s*&\s*a\b|维多利亚(?:与)?阿尔伯特|vam\s*(?:藏品|博物馆))"),
    },
    {
        "engine": "wallhaven",
        "match": re.compile(r"(?i)(?:wallhaven|壁纸|wallpaper)"),
    },
)


def _required_bins_ready(spec: dict[str, Any]) -> bool:
    """模式种子也要过「必需二进制就绪」：缺 xhs 等 CLI 时不得把死源塞进组合。"""
    reqs = spec.get("requires")
    if not isinstance(reqs, list) or not reqs:
        return True
    import shutil
    for req in reqs:
        if not isinstance(req, dict) or req.get("optional"):
            continue
        bin_name = req.get("bin")
        if isinstance(bin_name, str) and bin_name and shutil.which(bin_name) is None:
            return False
    return True


def pattern_seeds_enabled() -> bool:
    try:
        from engine_env import env_flag
        return bool(env_flag("ARGO_PATTERN_SEEDS", default=True))
    except Exception:
        raw = str(os.environ.get("ARGO_PATTERN_SEEDS", "")).strip().lower() if "os" in globals() else ""
        return raw not in ("0", "false", "no", "off", "disable", "disabled")


def pattern_seed_engines(
    query: str,
    domain_name: str = "",
    enabled: set[str] | None = None,
    specs: dict[str, dict[str, Any]] | None = None,
    mode: str = "auto",
) -> list[str]:
    """按确定性模式把显式专用源作为种子带入（只返回环境就绪且未隔离的源）。"""
    if not query or not pattern_seeds_enabled():
        return []
    try:
        from config import get_engines
        specs_map = specs if isinstance(specs, dict) and specs else (get_engines() or {})
    except Exception:
        specs_map = specs if isinstance(specs, dict) else {}
    if not specs_map:
        return []
    try:
        from engine_env import missing_env_for
        from source_lifecycle import is_quarantined
    except Exception:
        missing_env_for = None  # type: ignore
        is_quarantined = None  # type: ignore
    seeds: list[str] = []
    for rule in _PATTERN_SEED_RULES:
        engine = str(rule["engine"])
        if engine in seeds or engine in (enabled or set()):
            continue
        allowed_domains = rule.get("domains")
        if allowed_domains and domain_name not in allowed_domains:
            continue
        spec = specs_map.get(engine)
        if not isinstance(spec, dict) or not spec.get("enabled", True):
            continue
        if not _required_bins_ready(spec):
            continue
        if not rule["match"].search(query):
            continue
        requires = rule.get("requires")
        if requires is not None and not requires.search(query):
            continue
        unless = rule.get("unless")
        if unless is not None and unless.search(query):
            continue
        if missing_env_for is not None:
            try:
                if missing_env_for(engine, spec):
                    continue
            except Exception:
                continue
        if is_quarantined is not None:
            try:
                if is_quarantined(engine):
                    continue
            except Exception:
                pass
        seeds.append(engine)
    return seeds


def insert_pattern_seeds(combo: list[str], seeds: list[str]) -> list[str]:
    """把模式种子插在主源之后（不改变原主源与成员相对顺序）。"""
    out = list(combo or [])
    for seed in reversed(list(seeds or [])):
        if seed in out or not seed:
            continue
        pos = 1 if out else 0
        out.insert(min(pos, len(out)), seed)
    return out
