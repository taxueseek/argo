#!/usr/bin/env python3
"""dormant_ledger — 位置性休眠台账真源与对账（从 test_new_source_reachability 迁入）。"""
from __future__ import annotations
import sys
from pathlib import Path
from typing import Any
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path: sys.path.insert(0, str(ROOT / "scripts"))
from config import load_config  # noqa: E402
DORMANT_ALLOWLIST: dict[str, str] = {
    "aljazeera": "world_news 位次 4：语言绑定源，按查询语言选入预算窗口（静态检查不含语言维度）",
    "antara": "world_news 位次 12：语言绑定源，按查询语言选入预算窗口",
    "ct24": "world_news 位次 15：语言绑定源，按查询语言选入预算窗口",
    "elpais": "world_news 位次 5：语言绑定源，按查询语言选入预算窗口",
    "faz": "world_news 位次 8：语言绑定源，按查询语言选入预算窗口",
    "folha": "world_news 位次 6：语言绑定源，按查询语言选入预算窗口",
    "hurriyet": "world_news 位次 13：语言绑定源，按查询语言选入预算窗口",
    "lefigaro": "world_news 位次 7：语言绑定源，按查询语言选入预算窗口",
    "matichon": "world_news 位次 10：语言绑定源，按查询语言选入预算窗口",
    "nhk": "world_news 位次 9：语言绑定源，按查询语言选入预算窗口",
    "vnpress": "world_news 位次 11：语言绑定源，按查询语言选入预算窗口",
    "ynet": "world_news 位次 14：语言绑定源，按查询语言选入预算窗口",
    "cleveland": "art_museum 同质重复备份（与 artic 同能力，故意不加槽）",
    "tencent_quote": "stock_query 位次 4：港股/美股行情备份（与 sina_quote 同族）；fast/auto 预算被行情+资讯占满，sina 限流/失败时经 deep 与零结果恢复链接管",
    "frankfurter": "fx_query 位次 4：2026-10-21 接入 cfets 后顺延；ECB 参考价与 cfets 口径重叠，deep/恢复链可达",
    "eurostat": "macro_data 位次 4（nbs_stats 恢复后顺延）：fast/auto 预算 3 窗外，deep/research 可达",
    "weather": "weather_query 位次 4（快源前置让位 weather_cn）：海外城市仍主用，fast 档靠 fallback 链兜底",
    "dbpedia": "entity_search 位次 5：结构化知识图谱源，fast/auto 预算窗外，deep/research 可达",
    "core": "academic 位次 8：让位 cnii（加槽 cap 取舍），与 local_pubmed 能力重叠，deep/research 可达",
    "openaire": "academic 位次 16：加槽 cap 已满排尾部，deep/research 可达",
    "so": "chinese_general 位次 8：新增观察期（9044621），待可用性数据",
    "shenma": "chinese_general 位次 9：新增观察期（9044621），待可用性数据",
    "doaj": "academic 位次 12（combo 15 源，budget=2~3，位次 12+ 不参与自动路由）",
    "figshare": "academic 位次 13（combo 15 源，budget=2~3，位次 12+ 不参与自动路由）",
    "hal": "academic 位次 14（combo 15 源，budget=2~3，位次 12+ 不参与自动路由）",
    "lieu": "semantic_discovery 位次 5（budget=3，位次 4+ 不参与自动路由）",
    "marginalia": "semantic_discovery 位次 6（budget=3，位次 4+ 不参与自动路由）",
    "searchmysite": "semantic_discovery 位次 7（budget=3，位次 4+ 不参与自动路由）",
    "wiby": "semantic_discovery 位次 8（budget=3，位次 4+ 不参与自动路由）",
    "uapi": "semantic_discovery 位次 9（budget=3，位次 4+ 不参与自动路由）",
    "tavily": "semantic_discovery 位次 11（budget=3+加槽4=7，位次 8+ 不参与自动路由）",
    "firecrawl": "semantic_discovery 位次 12（budget=3+加槽4=7，位次 8+ 不参与自动路由）",
    "devto": "cn_tech_community 位次 5（budget=2~3，位次 4+ 不参与自动路由）",
    "dnb": "book_search 位次 7（budget=2~3，位次 4+ 不参与自动路由）",
    "ndl": "book_search 位次 8（budget=2~3，位次 4+ 不参与自动路由）",
    "electricity_maps": "energy_grid 位次 4（budget=2~3，位次 4+ 不参与自动路由）",
    "eu_opendata": "law_text 位次 5（budget=2~3，位次 4+ 不参与自动路由）",
    "fr_opendata": "law_text 位次 6（budget=2~3，位次 4+ 不参与自动路由）",
    "gov_policy": "law_text 位次 7（budget=2~3，位次 4+ 不参与自动路由）",
    "local_imdb": "film_search 位次 7（budget=2~3，位次 4+ 不参与自动路由）",
    "metaso": "chinese_general 位次 10（budget=2~3，位次 4+ 不参与自动路由）",
    "open_meteo": "weather_query 位次 5（budget=2~3，位次 4+ 不参与自动路由）",
    "opensky": "transport_rt 位次 4（budget=2~3，位次 4+ 不参与自动路由）",
    "qq_music": "media_search 位次 6（budget=2~3，位次 4+ 不参与自动路由）",
    "realtime_index": "news_realtime 位次 7（budget=2~3，位次 4+ 不参与自动路由）",
    "seltz": "world_news 位次 16（语言绑定源，按查询语言选入预算窗口）",
    "tatoeba": "dictionary_search 位次 4（budget=2~3，位次 4+ 不参与自动路由）",
    "tencent_kline": "us_stock 位次 6（budget=2~3，位次 4+ 不参与自动路由）",
}
def _pattern_reachable_engines() -> set[str]:
    """非预算窗口也能确定性到达的引擎（模式种子、平台原生、语言补充）。"""
    from route_policy import _PATTERN_SEED_RULES
    from route_domains import _PLATFORM_NATIVE_ENGINES
    from route_lang import _LANG_AUX_ENGINES, _LANG_EXCLUSIVE_ENGINES, _LANG_PREFERRED_ENGINES
    out = {str(rule.get("engine")) for rule in _PATTERN_SEED_RULES
           if isinstance(rule, dict) and rule.get("engine")}
    out.update(engine for engine, _ in _PLATFORM_NATIVE_ENGINES)
    out.update(_LANG_EXCLUSIVE_ENGINES)
    for engines in _LANG_AUX_ENGINES.values():
        out.update(engines)
    for engines in _LANG_PREFERRED_ENGINES.values():
        out.update(engines)
    return out


def dormant_engines() -> dict[str, list[tuple[str, int]]]:
    """位置性休眠盘点：引擎在它出现的**每一个**域里都落预算外，且没有确定性通道。"""
    from engine_policy import combo_budget, get_engine_tier
    from route_policy import _VERTICAL_NEW_SOURCE, _new_source_budget_extra
    base_budget = combo_budget(mode="auto", depth="balanced", context="search") or 3
    slot = _VERTICAL_NEW_SOURCE
    pattern_reachable = _pattern_reachable_engines()
    appear: dict[str, list[tuple[str, int, bool, bool, bool]]] = {}
    for d in (load_config(include_local=False).get("domains") or []):
        if not isinstance(d, dict): continue
        combo = list(d.get("engines_combo") or [])
        if not combo: continue
        name = d.get("name")
        # 与路由同源：新源槽位会按位次扩大有效预算（最高 +4），不能只用裸 budget=3。
        extra = _new_source_budget_extra(d, combo, set(combo), mode="auto", depth="balanced", context="search")
        eff_budget = base_budget + extra
        for pos, e in enumerate(combo, 1):
            appear.setdefault(e, []).append((name, pos, d.get("primary") == e, e in slot.get(name, ()), pos <= eff_budget))
    dormant: dict[str, list[tuple[str, int]]] = {}
    for e, infos in sorted(appear.items()):
        if get_engine_tier(e) == "research_only" or e in pattern_reachable: continue
        if any(in_budget or primary or in_slot for _, pos, primary, in_slot, in_budget in infos): continue
        dormant[e] = [(dn, pos) for dn, pos, _, _, _ in infos]
    return dormant
def check_dormant_ledger() -> list[str]:
    """双向对账：新增休眠未登记、台账过期、条目缺原因。返回问题列表。"""
    issues: list[str] = []
    dormant = dormant_engines(); unknown = sorted(set(dormant) - set(DORMANT_ALLOWLIST)); stale = sorted(set(DORMANT_ALLOWLIST) - set(dormant))
    if unknown: issues.append("新增位置性休眠引擎未登记台账：" + ", ".join(unknown) + "；明细：" + "; ".join(f"{e}@{dormant[e]}" for e in unknown) + "。要么接进 route._VERTICAL_NEW_SOURCE，" "要么在 dormant_ledger.DORMANT_ALLOWLIST 写明原因")
    if stale: issues.append("台账过期（这些引擎已不休眠，请从 DORMANT_ALLOWLIST 撤账）：" + ", ".join(stale))
    for e, reason in DORMANT_ALLOWLIST.items():
        if not (reason and reason.strip()): issues.append(f"台账条目 {e} 缺原因说明")
    return issues
