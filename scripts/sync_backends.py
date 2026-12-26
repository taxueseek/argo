#!/usr/bin/env python3
"""sync_backends.py — 注册表派生与一致性校验（唯一来源：运行时合并后的引擎声明）"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from typing import Any
from cli_io import dumps, dumps_pretty
from argo_paths import atomic_write_text
SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = SKILL_DIR / "config.yaml"
BACKENDS_DIR = SKILL_DIR / "backends"
QUOTA_PROFILES_PATH = BACKENDS_DIR / "quota_profiles.json"
DOMAIN_PROFILES_PATH = BACKENDS_DIR / "domain_profiles.json"
REGISTRY_PATH = BACKENDS_DIR / "engine_registry.yaml"
PASSTHROUGH_PATH = BACKENDS_DIR / "env_passthrough.txt"
DSH_CLIENT_PATH = SKILL_DIR / "packages" / "dsh-plugin" / "dsh" / "client.js"
_KEYS_BEGIN = "    // <generated:keys> 由 scripts/sync_backends.py 从引擎声明生成，勿手改\n"
_KEYS_END = "    // </generated:keys>\n"
DSH_RUNNER_PATH = SKILL_DIR / "packages" / "dsh-plugin" / "dsh" / "runner.js"
_KEYREFS_BEGIN = "  // <generated:keyrefs> 由 scripts/sync_backends.py 从引擎声明生成，勿手改\n"
_KEYREFS_END = "  // </generated:keyrefs>\n"
DSH_SPECS_PATH = SKILL_DIR / "packages" / "dsh-plugin" / "dsh" / "specs.js"
CAPABILITIES_PATH = SKILL_DIR / "contracts" / "dsh-capabilities.json"
_ENV_SPECS_BEGIN = "// <generated:env-specs> 由 scripts/sync_backends.py 从 contracts/dsh-capabilities.json 生成，勿手改\n"
_ENV_SPECS_END = "// </generated:env-specs>\n"
_ENV_TOGGLES_BEGIN = "    // <generated:env-toggles> 由 scripts/sync_backends.py 从 contracts/dsh-capabilities.json 生成，勿手改\n"
_ENV_TOGGLES_END = "    // </generated:env-toggles>\n"
DSH_LEGACY_REFS = {"ARGO_BYTED_API_KEY": "WEB_SEARCH_API_KEY"}
DSH_KEEP_PREFIX_REFS = frozenset({"ARGO_GROK_API_KEY"})
GROK_LABELS = {"XAI_API_KEY": "Grok (api.x.ai)", "ARGO_GROK_API_KEY": "Grok (自定义地址)", "DEEPSEEK_API_KEY": "DeepSeek Search"}
DSH_SEMANTIC_KEYS = [
    {"ref": "GEMINI_API_KEY", "label": "语义证据·Gemini 决策", "en": "Semantic Evidence · Gemini Decision"},
    {"ref": "TYPESAFE_API_KEY", "label": "语义证据·JEV（TypeSafe）", "en": "Semantic Evidence · JEV (TypeSafe)"},
]
DSH_COMMON_KEYS = ("DEEPSEEK_API_KEY", "ARGO_YUANBAO_API_KEY", "ARGO_TAVILY_API_KEY",
                   "ARGO_EXA_API_KEY", "ARGO_BOCHA_API_KEY", "ARGO_BRAVE_API_KEY",
                   "ARGO_TINYFISH_API_KEY")
DSH_EN_LABELS: dict[str, str] = {
    "DEEPSEEK_API_KEY": "DeepSeek Search",
    "XAI_API_KEY": "Grok (api.x.ai)",
    "ARGO_GROK_API_KEY": "Grok (custom endpoint)",
    "ARGO_YUANBAO_API_KEY": "Tencent Yuanbao",
    "TAVILY_API_KEY": "Tavily",
    "EXA_API_KEY": "Exa Semantic Search",
    "BOCHA_API_KEY": "Bocha Search",
    "BRAVE_API_KEY": "Brave Search",
    "TINYFISH_API_KEY": "TinyFish Live Search",
    "ANYSEARCH_API_KEY": "AnySearch",
    "CONTEXT_DEV_API_KEY": "Context.dev Search",
    "ARGO_PIXIV_REFRESH_TOKEN": "Pixiv App OAuth",
    "EASTMONEY_APIKEY": "Eastmoney Miaoxiang",
    "FELO_API_KEY": "Felo AI Search",
    "FIRECRAWL_API_KEY": "Firecrawl",
    "FOURGET_URL": "4get",
    "GITHUB_TOKEN": "GitHub",
    "KEENABLE_API_KEY": "Keenable",
    "METASO_API_KEY": "Metaso",
    "OCTEN_API_KEY": "Octen",
    "OPENCORPORATES_API_TOKEN": "OpenCorporates",
    "PARALLEL_API_KEY": "Parallel Search",
    "QWEATHER_KEY": "QWeather",
    "SAUCENAO_API_KEY": "SauceNAO Reverse Image",
    "SCIVERSE_API_TOKEN": "Sciverse",
    "SEARXNG_URL": "SearXNG",
    "SELTZ_API_KEY": "Seltz Search",
    "SERPAPI_API_KEY": "Google Lens (SerpAPI)",
    "UNPAYWALL_EMAIL": "Unpaywall Open Access",
    "WEB_SEARCH_API_KEY": "ByteDance Search",
    "WEREAD_API_KEY": "WeRead",
    "WOLFRAM_APPID": "WolframAlpha",
    "YDC_API_KEY": "You.com Search",
    "ZHIHU_ACCESS_SECRET": "Zhihu",
}
EXTRA_PASSTHROUGH: tuple[str, ...] = (
    "ARGO_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "ARGO_JEV_API_KEY", "TYPESAFE_API_KEY",
    "SEMANTIC_SCHOLAR_API_KEY",
    "TWITTER_AUTH_TOKEN", "TWITTER_CT0",
    "ARGO_GROK_BASE_URL", "ARGO_GROK_KEY_BASE_URL", "ARGO_GROK_MODEL", "ARGO_GROK_MAX_TURNS",
    "ARGO_GROK_TIMEOUT", "ARGO_GROK_IMAGE_UNDERSTANDING", "ARGO_GROK_VIDEO_UNDERSTANDING",
    "ARGO_QUOTA_GROK_WEB_LIMIT", "ARGO_QUOTA_GROK_X_LIMIT",
)
DEFAULT_QUOTA: dict[str, Any] = {"qps": 2, "limit": None, "period": "second", "cost_per_call": 0.0, "cost_unit": "free", "cost_tier": "free", "priority": 50}
_COST_TIER_TO_REGISTRY_COST = {"free": "free", "low": "api", "api": "api", "paid": "api"}

def _load_yaml(path: Path) -> dict:
    from yaml_load import load as _yaml_parse
    data = _yaml_parse(path); return data if isinstance(data, dict) else {}

def load_engines() -> dict[str, dict[str, Any]]:
    """读取**公共**配置里的全部引擎声明（含禁用）。"""
    try:
        from config import load_config
        merged = load_config(include_local=False).get("engines", {})
        if merged: return {n: s for n, s in merged.items() if isinstance(s, dict)}
    except Exception as e:  # noqa: BLE001 — 退回单源并留痕，不吞错误
        print(f"⚠️  config 模块不可用（{type(e).__name__}: {e}），"
              f"退回只读 config.yaml——派生件将不含外置 spec 引擎",
              file=sys.stderr)
    cfg = _load_yaml(CONFIG_PATH); engines = cfg.get("engines", {})
    return {name: spec for name, spec in engines.items() if isinstance(spec, dict)}

def engine_meta(spec: dict[str, Any], name: str) -> dict[str, Any]:
    """提取引擎声明的运营元数据，缺失用默认值保底。"""
    meta: dict[str, Any] = {}
    for key, default in DEFAULT_QUOTA.items():
        meta[key] = spec.get(key, default)
    meta["label"] = spec.get("label", name); return meta

def derive_quota_profiles(engines: dict[str, dict[str, Any]]) -> dict[str, Any]:
    profiles: dict[str, Any] = {"_description": "各引擎的配额/成本/限频配置。由 scripts/sync_backends.py 从运行时引擎声明派生，勿手工修改。"}
    for name, spec in sorted(engines.items()):
        meta = engine_meta(spec, name)
        profiles[name] = {
            "label": meta["label"],
            "qps": meta["qps"],
            "limit": meta["limit"],
            "period": meta["period"],
            "cost_per_call": meta["cost_per_call"],
            "cost_unit": meta["cost_unit"],
            "cost_tier": meta["cost_tier"],
            "priority": meta["priority"],
        }
    return profiles

def derive_registry(engines: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """从引擎声明派生注册表文档。coverage/desc 从引擎声明读，缺省用通用标签。"""
    entries = []
    for name, spec in sorted(engines.items()):
        enabled = spec.get("enabled", True); etype = spec.get("type", "cli"); cost_tier = spec.get("cost_tier", "free"); tier = "T2" if name.startswith("local_") else "T1"; label = spec.get("label")
        desc = spec.get("desc") or (f"{label}（{etype}）".replace("（cli）", "") if label else "")
        entries.append({
            "name": name,
            "tier": tier,
            "type": etype,
            "coverage": spec.get("coverage", ["general"]),
            "latency_ms": spec.get("latency_ms", 2000),
            "cost": spec.get("cost", _COST_TIER_TO_REGISTRY_COST.get(cost_tier, "free")),
            "status": "ok" if enabled else "disabled",
            "recommended": spec.get("recommended", True),
            "explicit_only": bool(spec.get("explicit_only")),
            "desc": desc,
        })
    return {"_generated": "由 scripts/sync_backends.py 从运行时引擎声明派生，勿手工修改。", "version": 2, "engines": entries}

def derive_passthrough(engines: dict[str, dict[str, Any]]) -> list[str]:
    """引擎声明能读到的全部密钥名（含 ARGO_ 与裸名两套写法）+ EXTRA_PASSTHROUGH。"""
    import engine_env as E
    def chain(name: str) -> list[str]:
        return list(E.PLACEHOLDER_ALIASES.get(name) or E._name_variants(name))
    names: set[str] = set(EXTRA_PASSTHROUGH)
    for aliases in E.KNOWN_ENV_ALIASES.values():
        names.update(aliases)
    for aliases in E.PLACEHOLDER_ALIASES.values():
        names.update(aliases)
    for name, spec in engines.items():
        explicit = spec.get("required_env") or []
        for item in explicit:
            if isinstance(item, list):
                names.update(x for x in item if x)
            elif isinstance(item, str) and item:
                names.update(chain(item))
        for p in E._placeholders_in_spec(spec):
            names.update(chain(p))
    return sorted(n for n in names if n)

def render_passthrough(names: list[str]) -> str:
    return ("# 由 scripts/sync_backends.py 从引擎声明派生，勿手工修改。\n"
            "# scripts/mcp_launch.sh 读取本文件，把这些变量从 launchctl 透传给 MCP 子进程。\n"
            + "\n".join(names) + "\n")

def read_passthrough() -> list[str]:
    if not PASSTHROUGH_PATH.exists(): return []
    return [ln.strip() for ln in PASSTHROUGH_PATH.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]

def derive_dsh_keys(engines: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """每个引擎声明的主密钥名一行；面板 ref 用宿主凭证库里的名字。"""
    import engine_env as E
    groups: dict[str, dict[str, Any]] = {}
    for name, spec in sorted(engines.items()):
        reqs = list(E.required_env_for(name, spec) or [])
        if not reqs and name in E.OPTIONAL_ENV_ENGINES: reqs = [E.KNOWN_ENV_ALIASES[name][0]]
        for primary in reqs:
            g = groups.setdefault(primary, {"primary": primary, "engines": [], "label": "", "enabled": False})
            g["engines"].append(name)
            on = bool(spec.get("enabled", True))
            if not g["label"] or (on and not g["enabled"]):
                g["label"], g["enabled"] = spec.get("label") or name, on
    out = []
    for primary, g in sorted(groups.items()):
        chain = E.KNOWN_ENV_ALIASES.get(g["engines"][0]) or list(E.PLACEHOLDER_ALIASES.get(primary) or E._name_variants(primary)); ref = primary
        if primary.startswith("ARGO_") and primary not in DSH_KEEP_PREFIX_REFS and len(chain) > 1 and chain[1] == primary[5:]:
            ref = primary[5:]
        ref = DSH_LEGACY_REFS.get(primary, ref); en = DSH_EN_LABELS.get(ref) or g["engines"][0].replace("_", " ").title()
        out.append({"ref": ref, "common": primary in DSH_COMMON_KEYS,
                    "label": GROK_LABELS.get(ref, g["label"]), "en": en, "engines": g["engines"]})
    known = {r["ref"] for r in out}
    for row in DSH_SEMANTIC_KEYS:
        if row["ref"] not in known:
            out.append({"ref": row["ref"], "common": False, "label": row["label"],
                        "en": row["en"], "engines": []})
    out.sort(key=lambda r: (not r["common"],
                            DSH_COMMON_KEYS.index(next(p for p in DSH_COMMON_KEYS
                                                       if p in (r["ref"], "ARGO_" + r["ref"])))
                            if r["common"] else 0, r["ref"]))
    return out

def render_dsh_keys(rows: list[dict[str, Any]]) -> str:
    body = "".join(
        "      { ref: %s, common: %s, label: %s, en: %s, engines: %s },\n" % (
            json.dumps(r["ref"]), "true" if r["common"] else "false",
            json.dumps(r["label"], ensure_ascii=False),
            json.dumps(r["en"], ensure_ascii=False),
            json.dumps(r["engines"]))
        for r in rows)
    return _KEYS_BEGIN + "    const KEYS = [\n" + body + "    ];\n" + _KEYS_END

def read_dsh_keys_block() -> str:
    if not DSH_CLIENT_PATH.exists(): return ""
    s = DSH_CLIENT_PATH.read_text(encoding="utf-8"); i, j = s.find(_KEYS_BEGIN), s.find(_KEYS_END)
    return s[i:j + len(_KEYS_END)] if i >= 0 and j > i else ""

def write_dsh_keys_block(block: str) -> None:
    s = DSH_CLIENT_PATH.read_text(encoding="utf-8"); i, j = s.find(_KEYS_BEGIN), s.find(_KEYS_END)
    if i < 0 or j < i: raise SystemExit(f"{DSH_CLIENT_PATH} 缺 <generated:keys> 标记区")
    atomic_write_text(DSH_CLIENT_PATH, s[:i] + block + s[j + len(_KEYS_END):], mode=0o644)

def render_keyrefs(rows: list[dict[str, Any]]) -> str:
    body = "".join("    '%s',\n" % r["ref"] for r in rows)
    return _KEYREFS_BEGIN + "  keyRefs: [\n" + body + "  ],\n" + _KEYREFS_END

def read_keyrefs_block() -> str:
    if not DSH_RUNNER_PATH.exists(): return ""
    s = DSH_RUNNER_PATH.read_text(encoding="utf-8"); i, j = s.find(_KEYREFS_BEGIN), s.find(_KEYREFS_END)
    return s[i:j + len(_KEYREFS_END)] if i >= 0 and j > i else ""

def write_keyrefs_block(block: str) -> None:
    s = DSH_RUNNER_PATH.read_text(encoding="utf-8"); i, j = s.find(_KEYREFS_BEGIN), s.find(_KEYREFS_END)
    if i < 0 or j < i: raise SystemExit(f"{DSH_RUNNER_PATH} 缺 <generated:keyrefs> 标记区")
    atomic_write_text(DSH_RUNNER_PATH, s[:i] + block + s[j + len(_KEYREFS_END):], mode=0o644)


def load_dsh_env_specs() -> list[dict[str, Any]]:
    """读 DSH 设置面板可露出开关的唯一真源（contracts/dsh-capabilities.json）。"""
    if not CAPABILITIES_PATH.exists():
        raise SystemExit(f"缺能力清单真源：{CAPABILITIES_PATH}")
    data = json.loads(CAPABILITIES_PATH.read_text(encoding="utf-8"))
    rows = data.get("env_specs") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        raise SystemExit(f"{CAPABILITIES_PATH} 缺非空 env_specs 列表")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise SystemExit(f"{CAPABILITIES_PATH} 条目不是对象：{row!r}")
        name = row.get("name")
        if not isinstance(name, str) or not name.startswith("ARGO_") or name in seen:
            raise SystemExit(f"{CAPABILITIES_PATH} 开关名非法或重复：{name!r}")
        for required in ("kind", "group", "zh", "en"):
            if not isinstance(row.get(required), str) or not row[required]:
                raise SystemExit(f"{CAPABILITIES_PATH} {name} 缺字段 {required}")
        seen.add(name)
        out.append(row)
    return out


def _js_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    text = str(value).replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r")
    return "'" + text + "'"


_ENV_SPEC_FIELDS = ("name", "kind", "group", "def", "min", "max", "step", "zh", "en", "hintZh", "hintEn")


def _render_env_row(spec: dict[str, Any], indent: str) -> str:
    parts = [f"{key}: {_js_scalar(spec[key])}" for key in _ENV_SPEC_FIELDS if key in spec]
    return f"{indent}{{ {', '.join(parts)} }},\n"


def render_dsh_env_specs(specs: list[dict[str, Any]]) -> str:
    body = "".join(_render_env_row(s, "  ") for s in specs)
    return (_ENV_SPECS_BEGIN + "export const ARGO_ENV_SPECS = Object.freeze([\n"
            + body + "])\n" + _ENV_SPECS_END)


def render_dsh_env_toggles(specs: list[dict[str, Any]]) -> str:
    body = "".join(_render_env_row(s, "      ") for s in specs)
    return (_ENV_TOGGLES_BEGIN + "    const ENGINE_TOGGLES = [\n"
            + body + "    ];\n" + _ENV_TOGGLES_END)


def _read_marked_block(path: Path, begin: str, end: str) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    i, j = text.find(begin), text.find(end)
    return text[i:j + len(end)] if i >= 0 and j > i else ""


def _write_marked_block(path: Path, begin: str, end: str, block: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    i, j = text.find(begin), text.find(end)
    if i < 0 or j < i:
        raise SystemExit(f"{path} 缺 <generated:{label}> 标记区")
    atomic_write_text(path, text[:i] + block + text[j + len(end):], mode=0o644)


def read_dsh_env_specs_block() -> str:
    return _read_marked_block(DSH_SPECS_PATH, _ENV_SPECS_BEGIN, _ENV_SPECS_END)


def read_dsh_env_toggles_block() -> str:
    return _read_marked_block(DSH_CLIENT_PATH, _ENV_TOGGLES_BEGIN, _ENV_TOGGLES_END)


def check_capability_surfaces() -> list[str]:
    """DSH specs.js / client.js 两个 UI 消费方必须与能力清单逐字节一致。"""
    specs = load_dsh_env_specs()
    issues: list[str] = []
    if DSH_SPECS_PATH.exists() and read_dsh_env_specs_block() != render_dsh_env_specs(specs):
        issues.append("packages/dsh-plugin/dsh/specs.js 的 ARGO_ENV_SPECS 与 contracts/dsh-capabilities.json 不一致")
    if DSH_CLIENT_PATH.exists() and read_dsh_env_toggles_block() != render_dsh_env_toggles(specs):
        issues.append("packages/dsh-plugin/dsh/client.js 的 ENGINE_TOGGLES 与 contracts/dsh-capabilities.json 不一致")
    return issues


AUTO_EMPTY_PROFILE_BASELINE = 182

def _profile_docs(profiles: dict[str, Any], name: str) -> list[str]:
    v = profiles.get(name)
    if not isinstance(v, dict): return []
    return [d for d in (v.get("documents") or []) if d]

def check_domain_profiles(engines: dict[str, dict[str, Any]], profiles: dict[str, Any]) -> list[str]:
    """校验 domain_profiles 引擎名集合与 config 一致。返回问题列表。"""
    issues = []; config_names = set(engines.keys()); domain_names = set(k for k in profiles if not k.startswith("_")); missing = sorted(config_names - domain_names); stale = sorted(domain_names - config_names)
    if missing:
        issues.append(f"domain_profiles 缺失引擎: {missing}")
    if stale:
        issues.append(f"domain_profiles 含 config 已不存在的引擎: {stale}")
    return issues

def check_auto_profiles(engines: dict[str, dict[str, Any]], profiles: dict[str, Any]) -> list[str]:
    """enabled 且非 explicit_only 的源不得空画像（棘轮，只准减不准增）。"""
    empty = []
    for name, spec in engines.items():
        if spec.get("enabled") is False: continue
        if spec.get("explicit_only") or spec.get("tier") == "research_only": continue
        if not _profile_docs(profiles, name):
            empty.append(name)
    if len(empty) > AUTO_EMPTY_PROFILE_BASELINE:
        return [
            f"enabled-auto 空画像源 {len(empty)} 个，超基线 "
            f"{AUTO_EMPTY_PROFILE_BASELINE}（新增源必须补 documents，或显式声明 "
            f"explicit_only / research_only）；超基线名单: {empty[:20]}"
            + ("…" if len(empty) > 20 else "")
        ]
    return []

def patch_domain_profiles(engines: dict[str, dict[str, Any]], profiles: dict[str, Any]) -> dict[str, Any]:
    """为缺失引擎补空模板（documents 留空，TF-IDF 对无文档引擎返回零向量，不影响路由）。"""
    patched = dict(profiles)
    for name, spec in engines.items():
        if name in patched: continue
        patched[name] = {"label": spec.get("label", name), "documents": [], "boost_keywords": {}, "boost_combos": {}}
    for name in [k for k in patched if not k.startswith("_") and k not in engines]:
        del patched[name]
    return patched

def collect_issues(engines: dict[str, dict[str, Any]],
                   quota: dict[str, Any], registry: dict[str, Any],
                   domain: dict[str, Any],
                   passthrough: list[str] | None = None) -> list[str]:
    """汇总所有一致性检查问题（引擎名 + 字段值双层）。"""
    issues = []; config_names = set(engines.keys()); quota_names = set(k for k in quota if not k.startswith("_"))
    reg_entries = {e["name"]: e for e in registry.get("engines", [])}
    reg_names = set(reg_entries)
    if missing := sorted(config_names - quota_names):
        issues.append(f"quota_profiles 缺失引擎: {missing}")
    if stale := sorted(quota_names - config_names):
        issues.append(f"quota_profiles 含 config 已不存在的引擎: {stale}")
    if missing := sorted(config_names - reg_names):
        issues.append(f"engine_registry 缺失引擎: {missing}")
    if stale := sorted(reg_names - config_names):
        issues.append(f"engine_registry 含 config 已不存在的引擎: {stale}")
    expected_quota = derive_quota_profiles(engines)
    for name in sorted(config_names & quota_names):
        exp = expected_quota.get(name, {}); cur = quota.get(name, {})
        if not isinstance(cur, dict):
            issues.append(f"quota_profiles {name} 不是对象: {type(cur).__name__}")
            continue
        for key, want in exp.items():
            if cur.get(key) != want:
                issues.append(f"quota_profiles {name}.{key} 不一致: 真源={want!r} 派生件={cur.get(key)!r}")
    expected_reg = {e["name"]: e for e in derive_registry(engines)["engines"]}
    for name in sorted(config_names & reg_names):
        exp = expected_reg.get(name, {}); cur = reg_entries.get(name, {})
        for key in ("tier", "type", "coverage", "latency_ms", "cost",
                    "status", "recommended", "explicit_only", "desc"):
            if exp.get(key) != cur.get(key):
                issues.append(f"engine_registry {name}.{key} 不一致: 真源={exp.get(key)!r} " f"派生件={cur.get(key)!r}")
    issues.extend(check_domain_profiles(engines, domain)); issues.extend(check_auto_profiles(engines, domain)); cur_pt = read_passthrough() if passthrough is None else passthrough; want_pt = derive_passthrough(engines)
    if cur_pt != want_pt:
        miss = sorted(set(want_pt) - set(cur_pt)); extra = sorted(set(cur_pt) - set(want_pt))
        issues.append(f"env_passthrough.txt 与声明不一致: 缺 {miss} 多 {extra}")
    dsh_rows = derive_dsh_keys(engines)
    if DSH_CLIENT_PATH.exists() and read_dsh_keys_block() != render_dsh_keys(dsh_rows):
        issues.append("packages/dsh-plugin/dsh/client.js 的 KEYS 标记区与引擎声明不一致")
    if DSH_RUNNER_PATH.exists() and read_keyrefs_block() != render_keyrefs(dsh_rows):
        issues.append("packages/dsh-plugin/dsh/runner.js 的 keyRefs 标记区与引擎声明不一致")
    issues.extend(check_capability_surfaces())
    try:
        import capability_ledger
        issues.extend(capability_ledger.check_dormant_ledger())
    except Exception as exc:
        issues.append(f"dormant_ledger 对账异常: {exc}")
    try:
        import gen_capability_matrix
        cap_path = gen_capability_matrix.DOC_PATH
        if not cap_path.exists() or cap_path.read_text(encoding="utf-8") != gen_capability_matrix.render():
            issues.append("docs/ENGINE_CAPABILITIES.md 与引擎能力声明不一致")
    except Exception as exc:
        issues.append(f"能力支持矩阵校验异常: {exc}")
    return issues

def write_quota(quota: dict[str, Any]) -> None:
    atomic_write_text(QUOTA_PROFILES_PATH, dumps_pretty(quota) + "\n", mode=0o644)

def write_registry(registry: dict[str, Any]) -> None:
    import yaml
    atomic_write_text(REGISTRY_PATH, yaml.safe_dump(registry, allow_unicode=True, sort_keys=False, default_flow_style=False), mode=0o644)

def write_domain(domain: dict[str, Any]) -> None:
    atomic_write_text(DOMAIN_PROFILES_PATH, dumps_pretty(domain) + "\n", mode=0o644)

def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="注册表派生与一致性校验（真源：运行时合并后的引擎声明）"); parser.add_argument("--check", action="store_true", help="只校验不写，不一致退出码 1"); parser.add_argument("--list", action="store_true", help="输出引擎清单与统计")
    args = parser.parse_args(); engines = load_engines()
    if args.list:
        tiers: dict[str, list[str]] = {}
        for n, s in engines.items():
            tiers.setdefault(s.get("cost_tier", "free"), []).append(n)
        declared = len(engines)
        try:
            from config import get_engines
            ready_names = set(get_engines() or {})
        except Exception:
            ready_names = {n for n, s in engines.items() if s.get("enabled", True)}
        enabled_declared = {n for n, s in engines.items() if s.get("enabled", True)}
        print(dumps({
            "total": declared,
            "enabled": len(ready_names),
            "disabled": declared - len(ready_names),
            "enabled_declared": len(enabled_declared),
            "by_cost_tier": {k: len(v) for k, v in tiers.items()},
            "engines": sorted(engines),
        }))
        return 0
    quota_cur = {}; domain_cur = {}
    if QUOTA_PROFILES_PATH.exists():
        try:
            quota_cur = json.loads(QUOTA_PROFILES_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    if DOMAIN_PROFILES_PATH.exists():
        try:
            domain_cur = json.loads(DOMAIN_PROFILES_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    registry_cur: dict[str, Any] = {}
    if REGISTRY_PATH.exists(): registry_cur = _load_yaml(REGISTRY_PATH)
    quota_new = derive_quota_profiles(engines); registry_new = derive_registry(engines); domain_new = patch_domain_profiles(engines, domain_cur); issues = collect_issues(engines, quota_cur, registry_cur, domain_cur)
    if args.check:
        if issues:
            print("❌ 一致性校验失败：", file=sys.stderr)
            for issue in issues:
                print(f"  - {issue}", file=sys.stderr)
            print("  修复：python3 scripts/sync_backends.py", file=sys.stderr); return 1
        print(f"✅ 一致性校验通过：{len(engines)} 个引擎，"
              f"三份派生件与运行时声明一致。")
        return 0
    write_quota(quota_new); write_registry(registry_new); write_domain(domain_new); pt_new = derive_passthrough(engines); atomic_write_text(PASSTHROUGH_PATH, render_passthrough(pt_new), mode=0o644)
    print(f"已派生 {len(engines)} 个引擎的注册表："); print(f"  env_passthrough.txt   {len(pt_new)} 个变量名")
    if DSH_CLIENT_PATH.exists():
        keys_new = derive_dsh_keys(engines); write_dsh_keys_block(render_dsh_keys(keys_new))
        if DSH_RUNNER_PATH.exists():
            write_keyrefs_block(render_keyrefs(keys_new)); print(f"  dsh runner.js keyRefs {len(keys_new)} 个转发名")
        print(f"  dsh client.js KEYS    {len(keys_new)} 把 key")
    env_specs = load_dsh_env_specs()
    if DSH_SPECS_PATH.exists():
        _write_marked_block(DSH_SPECS_PATH, _ENV_SPECS_BEGIN, _ENV_SPECS_END,
                            render_dsh_env_specs(env_specs), "env-specs")
    if DSH_CLIENT_PATH.exists():
        _write_marked_block(DSH_CLIENT_PATH, _ENV_TOGGLES_BEGIN, _ENV_TOGGLES_END,
                            render_dsh_env_toggles(env_specs), "env-toggles")
    print(f"  dsh capability specs  {len(env_specs)} 个开关（specs.js + client.js 同源生成）")
    print(f"  quota_profiles.json   {len(quota_new) - 1} 条"); print(f"  engine_registry.yaml  {len(registry_new['engines'])} 条"); print(f"  domain_profiles.json  {len([k for k in domain_new if not k.startswith('_')])} 条（缺失已补空模板）")
    try:
        import gen_engine_catalog
        gen_engine_catalog.DOC_PATH.parent.mkdir(parents=True, exist_ok=True); atomic_write_text(gen_engine_catalog.DOC_PATH, gen_engine_catalog.render(), mode=0o644); gen_engine_catalog.sync_counts(write=True)
        print("  ENGINE_CATALOG.md / counts.json 已同步")
    except Exception as exc:
        print(f"  ⚠️  gen_engine_catalog 同步跳过: {exc}", file=sys.stderr)
    try:
        import gen_capability_matrix
        atomic_write_text(gen_capability_matrix.DOC_PATH, gen_capability_matrix.render(), mode=0o644)
        print("  ENGINE_CAPABILITIES.md 已同步")
    except Exception as exc:
        print(f"  ⚠️  gen_capability_matrix 同步跳过: {exc}", file=sys.stderr)
    if issues:
        print(f"  已修复 {len(issues)} 处此前与真源不一致的项：", file=sys.stderr)
        for issue in issues:
            print(f"  ⚠️  {issue}", file=sys.stderr)
    return 0
if __name__ == "__main__":
    sys.exit(main())
