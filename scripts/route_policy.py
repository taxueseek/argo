#!/usr/bin/env python3
"""route_policy.py — 预算与保留策略（combo 定稿的最后一道）。"""
from __future__ import annotations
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
def _new_source_budget_extra(domain: dict[str, Any] | None, engines_combo: list[str], enabled: set[str], *, mode: str, depth: str, context: str, live_combo: list[str] | None = None) -> int:
    if not domain or not engines_combo: return 0
    pending = [e for e in _VERTICAL_NEW_SOURCE.get(domain.get("name"), ()) if e in engines_combo and e in enabled]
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
def _apply_policy_with_new_source_slots(domain: dict[str, Any] | None, engines_combo: list[str], *, mode: str, depth: str, context: str, enabled: set[str] | None = None, engines_boost: list[str] | None = None, must_keep: list[str] | None = None) -> list[str]:
    declared = list((domain or {}).get("engines_combo") or []); live = [e for e in _VERTICAL_NEW_SOURCE.get((domain or {}).get("name"), ()) if e in declared and (enabled is None or e in enabled)]; keep = list(must_keep or [])
    if (mode or "auto") not in ("fast", "budget"):
        for e in live:
            if e not in keep: keep.append(e)
    return _apply_engine_policy(engines_combo, mode=mode, depth=depth, context=context, engines_boost=engines_boost, enabled=enabled, must_keep=keep or None, budget_extra=_new_source_budget_extra(domain, declared or engines_combo, enabled or set(), mode=mode, depth=depth, context=context, live_combo=engines_combo))
def is_pure_combo_domain(domain: dict[str, Any] | None) -> bool:
    """域是否声明 pure_combo（保持纯结构化路径，不混入通用/地理/次域源）。"""
    d = domain or {}; return bool(d.get("pure_combo")) or d.get("name") == "modal_card"
def apply_domain_combo_rules(domain: dict[str, Any], engines_combo: list[str], query: str, enabled: set[str], specs: dict[str, Any]) -> list[str]:
    """应用声明式域策略（zh_filter_en_only / 宏观区域前置），减轻 route.py 负担。"""
    zh_filter = bool(domain.get("zh_filter_en_only")) or (domain.get("name") in ("tech_deep", "academic"))
    if zh_filter and any("\u4e00" <= ch <= "\u9fff" for ch in query):
        from engine_families import engine_langs
        engines_combo = [e for e in engines_combo if engine_langs(e, specs.get(e)) != {"en"}]
        if not engines_combo: engines_combo = [e for e in ["arxiv", "anysearch", "local_search"] if e in enabled]
    if domain.get("name") == "macro_data":
        from macro_countries import is_foreign_macro_query
        if is_foreign_macro_query(query) and "worldbank" in engines_combo: engines_combo = ["worldbank"] + [e for e in engines_combo if e != "worldbank"]
        if "nbs_stats" in engines_combo and ("中国" in query or "china" in query.lower()): engines_combo = ["nbs_stats"] + [e for e in engines_combo if e != "nbs_stats"]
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
        elif p and p in enabled and p not in must_keep and not is_dead_fn(p): must_keep.append(p)
        if domain.get("name") == "geo_places" and "local_openstreetmap" in enabled:
            if "local_openstreetmap" not in must_keep: must_keep.append("local_openstreetmap")
    return must_keep
