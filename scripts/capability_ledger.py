#!/usr/bin/env python3
"""capability_ledger — 能力台账：引擎五态生命周期与缺失条件。

状态（按可达性从强到弱，互斥穷尽）：
  auto       默认 balanced 预算内可达
  pattern    命中确定性通道时可达（模式种子、平台原生、语言补充）或仅 deep 全量组合可达
  explicit   仅 --engine 显式调用（且无任何确定性通道）
  quarantined 启用但未接入任何自动或确定性通道（待接线或退役）
  retired    声明停用（enabled=false / 运行期依赖缺失）

注意：`explicit_only` 是声明层的「默认不进候选池」标记，正交于生命周期状态。
显式专用源一旦接线到确定性通道（如命中模式种子），生命周期为 pattern——默认不进
自动路由候选池，但命中明确形态时会自动带入；只有无确定性通道的显式专用源才
归入 explicit。因此统计时以 `explicit_only` 总数分别对账 explicit + pattern。

本台账不新增持久化文件：状态全部由引擎声明、域组合、路由规则派生，
位置性休眠（原 dormant_ledger）与五态生命周期共用同一套路由事实；`dormant_ledger`
保留兼容再导出。使用日志驱动的升退建议仍由 `argo doctor`（source_audit.py）负责。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

LIFECYCLE_STATES = ("auto", "pattern", "explicit", "quarantined", "retired")
_STATE_LABELS = {
    "auto": "自动可达",
    "pattern": "确定性触发",
    "explicit": "仅显式调用",
    "quarantined": "待接线或退役",
    "retired": "已停用",
}
_CAPABILITIES_FILE = ROOT / "contracts" / "dsh-capabilities.json"
_DOMAIN_PROFILES_FILE = ROOT / "backends" / "domain_profiles.json"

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
    "sogou_weixin_browser": "wechat_search 位次 4：ego-browser 兜底通道（本机取不到结果页）；budget=3 窗外，deep/research 与恢复链可达",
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
    "tavily": "semantic_discovery 位次 11 / fact_check 位次 4（budget=3，位次 4+ 默认备选，deep/恢复链可达）",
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


def _load_specs() -> dict[str, dict[str, Any]]:
    from config import load_config
    engines = load_config(include_local=False).get("engines") or {}
    return {name: spec for name, spec in engines.items() if isinstance(spec, dict)}


def _domain_combos(cfg: dict[str, Any]) -> list[tuple[dict[str, Any], list[str]]]:
    out: list[tuple[dict[str, Any], list[str]]] = []
    for domain in cfg.get("domains") or []:
        if not isinstance(domain, dict):
            continue
        combo = list(domain.get("engines_combo") or [])
        if not combo:
            combo = [e for e in (domain.get("primary"), domain.get("fallback")) if e]
        if combo:
            out.append((domain, combo))
    return out


def _auto_reachable(engines: dict[str, dict[str, Any]]) -> set[str]:
    from config import load_config
    from engine_policy import GENERAL_FREE_FALLBACK, combo_budget, get_engine_tier
    from route_policy import _VERTICAL_KEEP, _new_source_budget_extra
    cfg = load_config(include_local=False)
    enabled = {name for name, spec in engines.items() if spec.get("enabled", True)}
    base = combo_budget(mode="auto", depth="balanced", context="search") or 3
    auto: set[str] = set()
    for domain, combo in _domain_combos(cfg):
        extra = _new_source_budget_extra(domain, combo, enabled, mode="auto", depth="balanced", context="search")
        eff_budget = base + extra
        for pos, engine in enumerate(combo, 1):
            if engine not in enabled:
                continue
            if get_engine_tier(engine, engines.get(engine)) == "research_only":
                continue
            if pos <= eff_budget or (domain.get("name") in _VERTICAL_KEEP and engine == domain.get("primary")):
                auto.add(engine)
    for engine in GENERAL_FREE_FALLBACK:
        if engine in enabled and get_engine_tier(engine, engines.get(engine)) != "research_only":
            auto.add(engine)
    return auto


def _combo_engines(engines: dict[str, dict[str, Any]]) -> set[str]:
    from config import load_config
    cfg = load_config(include_local=False)
    enabled = {name for name, spec in engines.items() if spec.get("enabled", True)}
    out: set[str] = set()
    for _domain, combo in _domain_combos(cfg):
        out.update(e for e in combo if e in enabled)
    return out


def _pattern_mechanisms() -> dict[str, list[str]]:
    from route_domains import _PLATFORM_NATIVE_ENGINES
    from route_lang import _LANG_AUX_ENGINES, _LANG_EXCLUSIVE_ENGINES, _LANG_PREFERRED_ENGINES
    from route_policy import _PATTERN_SEED_RULES
    out: dict[str, list[str]] = {}

    def add(engine: str, mechanism: str) -> None:
        if engine and mechanism not in out.setdefault(engine, []):
            out[engine].append(mechanism)

    for rule in _PATTERN_SEED_RULES:
        if isinstance(rule, dict) and rule.get("engine"):
            add(str(rule["engine"]), "pattern_seed")
    for engine, _pattern in _PLATFORM_NATIVE_ENGINES:
        add(engine, "platform_native")
    for engine in _LANG_EXCLUSIVE_ENGINES:
        add(engine, "lang_exclusive")
    for lang, engines in sorted(_LANG_AUX_ENGINES.items()):
        for engine in engines:
            add(engine, f"lang_aux:{lang}")
    for lang, engines in sorted(_LANG_PREFERRED_ENGINES.items()):
        for engine in engines:
            add(engine, f"lang_preferred:{lang}")
    return out


def dormant_engines() -> dict[str, list[tuple[str, int]]]:
    """位置性休眠盘点：引擎在它出现的**每一个**域里都落预算外，且没有确定性通道。"""
    from config import load_config
    from engine_policy import combo_budget, get_engine_tier
    from route_policy import _VERTICAL_NEW_SOURCE, _new_source_budget_extra
    base_budget = combo_budget(mode="auto", depth="balanced", context="search") or 3
    slot = _VERTICAL_NEW_SOURCE
    pattern_reachable = set(_pattern_mechanisms())
    appear: dict[str, list[tuple[str, int, bool, bool, bool]]] = {}
    for d, combo in _domain_combos(load_config(include_local=False)):
        if not (d.get("engines_combo") or []):
            continue
        name = d.get("name")
        # 与路由同源：新源槽位会按位次扩大有效预算（最高 +4），不能只用裸 budget=3。
        extra = _new_source_budget_extra(d, combo, set(combo), mode="auto", depth="balanced", context="search")
        eff_budget = base_budget + extra
        for pos, e in enumerate(combo, 1):
            appear.setdefault(e, []).append((name, pos, d.get("primary") == e, e in slot.get(name, ()), pos <= eff_budget))
    dormant: dict[str, list[tuple[str, int]]] = {}
    for e, infos in sorted(appear.items()):
        if get_engine_tier(e) == "research_only" or e in pattern_reachable:
            continue
        if any(in_budget or primary or in_slot for _, _pos, primary, in_slot, in_budget in infos):
            continue
        dormant[e] = [(dn, pos) for dn, pos, _, _, _ in infos]
    return dormant


def check_dormant_ledger() -> list[str]:
    """双向对账：新增休眠未登记、台账过期、条目缺原因。返回问题列表。"""
    issues: list[str] = []
    dormant = dormant_engines()
    unknown = sorted(set(dormant) - set(DORMANT_ALLOWLIST))
    stale = sorted(set(DORMANT_ALLOWLIST) - set(dormant))
    if unknown:
        issues.append("新增位置性休眠引擎未登记台账：" + ", ".join(unknown) + "；明细：" + "; ".join(f"{e}@{dormant[e]}" for e in unknown) + "。要么接进 route._VERTICAL_NEW_SOURCE，要么在 dormant_ledger.DORMANT_ALLOWLIST 写明原因")
    if stale:
        issues.append("台账过期（这些引擎已不休眠，请从 DORMANT_ALLOWLIST 撤账）：" + ", ".join(stale))
    for e, reason in DORMANT_ALLOWLIST.items():
        if not (reason and reason.strip()):
            issues.append(f"台账条目 {e} 缺原因说明")
    return issues


def _semantic_profile_engines() -> set[str]:
    """有非空语义画像的源：无域命中时仍可能经 TF-IDF 语义路由被选中。"""
    try:
        profile = json.loads(_DOMAIN_PROFILES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(profile, dict):
        return set()
    return {
        name for name, value in profile.items()
        if not name.startswith("_") and isinstance(value, dict) and value.get("documents")
    }


def _missing_requirements(name: str, spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    from engine_env import missing_env_for
    missing_env = list(missing_env_for(name, spec))
    missing_bins: list[str] = []
    for req in spec.get("requires") or []:
        if not isinstance(req, dict) or req.get("optional"):
            continue
        bin_name = req.get("bin")
        if isinstance(bin_name, str) and bin_name and shutil.which(bin_name) is None:
            missing_bins.append(bin_name)
    return missing_env, missing_bins


def classify_engines() -> list[dict[str, Any]]:
    """返回按引擎名排序的能力台账行。"""
    engines = _load_specs()
    auto = _auto_reachable(engines)
    in_combo = _combo_engines(engines)
    mechanisms = _pattern_mechanisms()
    semantic = _semantic_profile_engines()
    rows: list[dict[str, Any]] = []
    for name, spec in sorted(engines.items()):
        enabled = bool(spec.get("enabled", True))
        explicit_only = bool(spec.get("explicit_only"))
        pmechs = list(mechanisms.get(name, []))
        if name.startswith("local_") and name != "local_search":
            pmechs.append("local_search_expand")
        if name in semantic:
            pmechs.append("semantic_profile")
        if not enabled:
            lifecycle = "retired"
            reason = str(spec.get("disabled_reason") or "enabled=false")
            mechs: list[str] = []
        elif explicit_only and not pmechs:
            lifecycle = "explicit"
            reason = "explicit_only 且无确定性通道：仅 --engine 显式调用"
            mechs = []
        elif name in auto:
            lifecycle = "auto"
            reason = "默认 balanced 预算内可达"
            mechs = ["auto"] + (["deep"] if name in in_combo else []) + pmechs
        elif pmechs:
            lifecycle = "pattern"
            reason = "命中确定性通道时可达：" + "、".join(pmechs)
            mechs = pmechs + (["deep"] if name in in_combo else [])
        elif name in in_combo:
            lifecycle = "pattern"
            reason = "仅 deep/research 全量组合可达"
            mechs = ["deep"]
        else:
            lifecycle = "quarantined"
            reason = "已启用但未接入任何自动或确定性通道"
            mechs = []
        missing_env, missing_bins = _missing_requirements(name, spec) if enabled else ([], [])
        rows.append({
            "engine": name,
            "label": str(spec.get("label") or name),
            "lifecycle": lifecycle,
            "reason": reason,
            "mechanisms": sorted(dict.fromkeys(mechs)),
            "explicit_only": explicit_only,
            "dormant_allowlisted": name in DORMANT_ALLOWLIST,
            "missing_env": missing_env,
            "missing_bins": missing_bins,
            "ready": not missing_env and not missing_bins,
        })
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {state: 0 for state in LIFECYCLE_STATES}
    for row in rows:
        counts[row["lifecycle"]] += 1
    try:
        curated = json.loads(_CAPABILITIES_FILE.read_text(encoding="utf-8")).get("env_specs") or []
    except (OSError, ValueError):
        curated = []
    explicit_only_rows = [row for row in rows if row["explicit_only"]]
    explicit_only_split = {
        "total": len(explicit_only_rows),
        "explicit": sum(1 for row in explicit_only_rows if row["lifecycle"] == "explicit"),
        "pattern": sum(1 for row in explicit_only_rows if row["lifecycle"] == "pattern"),
        "retired": sum(1 for row in explicit_only_rows if row["lifecycle"] == "retired"),
    }
    return {
        "total": len(rows),
        "by_lifecycle": counts,
        "explicit_only": explicit_only_split,
        "ready": sum(1 for row in rows if row["lifecycle"] != "retired" and row["ready"]),
        "dsh_curated_env_specs": len(curated),
    }


def build_report(engine: str | None = None, state: str | None = None) -> dict[str, Any]:
    rows = classify_engines()
    summary = summarize(rows)
    if engine:
        rows = [row for row in rows if row["engine"] == engine]
        if not rows:
            raise SystemExit(f"未知引擎：{engine}")
    elif state:
        if state not in LIFECYCLE_STATES:
            raise SystemExit(f"未知生命周期状态：{state}（可选：{'、'.join(LIFECYCLE_STATES)}）")
        rows = [row for row in rows if row["lifecycle"] == state]
    return {"summary": summary, "engines": rows}


def _print_human(report: dict[str, Any], *, verbose: bool) -> None:
    summary = report["summary"]
    counts = summary["by_lifecycle"]
    print(f"能力台账：共 {summary['total']} 个引擎 | " + " | ".join(
        f"{_STATE_LABELS[state]} {counts[state]}" for state in LIFECYCLE_STATES))
    eo = summary["explicit_only"]
    print(f"就绪（已启用且密钥与依赖齐全）：{summary['ready']} 个；"
          f"DSH 面板开关真源：{summary['dsh_curated_env_specs']} 个；"
          f"显式声明（默认不进候选池）{eo['total']} 个（仅显式调用 {eo['explicit']} 个、命中确定性模式可自动带入 {eo['pattern']} 个、已停用 {eo['retired']} 个）")
    if verbose:
        for row in report["engines"]:
            missing = []
            if row["missing_env"]:
                missing.append("缺环境变量 " + "、".join(row["missing_env"]))
            if row["missing_bins"]:
                missing.append("缺命令 " + "、".join(row["missing_bins"]))
            suffix = f"；{'；'.join(missing)}" if missing else ""
            print(f"- {row['engine']} [{row['lifecycle']}] {row['reason']}{suffix}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="能力台账：引擎五态生命周期与可用条件")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--engine", help="查看单个引擎")
    parser.add_argument("--state", choices=LIFECYCLE_STATES, help="按生命周期过滤")
    parser.add_argument("--all", action="store_true", help="逐引擎列出（人读模式）")
    args = parser.parse_args(argv)
    report = build_report(engine=args.engine, state=args.state)
    if args.json:
        from cli_io import dumps
        print(dumps(report))
        return 0
    _print_human(report, verbose=bool(args.engine or args.state or args.all))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
