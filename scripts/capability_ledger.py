#!/usr/bin/env python3
"""capability_ledger — 能力台账：引擎五态生命周期与缺失条件。

状态（MECE，按可达性从强到弱）：
  auto       默认 balanced 预算内可达
  pattern    命中确定性通道时可达（模式种子、平台原生、语言补充）或仅 deep 全量组合可达
  explicit   仅 --engine 显式调用
  quarantined 启用但未接入任何自动或确定性通道（待接线或退役）
  retired    声明停用（enabled=false / 运行期依赖缺失）

本台账不新增持久化文件：状态全部由引擎声明、域组合、路由规则派生，
与 dormant_ledger 的「位置性休眠」按同一套路由事实计算。使用日志驱动的
升退建议仍由 `argo doctor`（source_audit.py）负责，避免两份口径。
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
    "explicit": "显式专用",
    "quarantined": "待接线或退役",
    "retired": "已停用",
}
_CAPABILITIES_FILE = ROOT / "contracts" / "dsh-capabilities.json"
_DOMAIN_PROFILES_FILE = ROOT / "backends" / "domain_profiles.json"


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
    from dormant_ledger import DORMANT_ALLOWLIST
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
            reason = "explicit_only：仅 --engine 显式调用"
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
    return {
        "total": len(rows),
        "by_lifecycle": counts,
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
    print(f"就绪（已启用且密钥与依赖齐全）：{summary['ready']} 个；"
          f"DSH 面板开关真源：{summary['dsh_curated_env_specs']} 个")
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
