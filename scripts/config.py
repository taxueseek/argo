#!/usr/bin/env python3
"""config.py — Unified Search v2 配置加载器"""
from __future__ import annotations
import hashlib, json, os, sys, time
from pathlib import Path
from typing import Any, Callable
CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"
LOCAL_CONFIG_PATH = Path(__file__).parent.parent / "config.local.yaml"
ENGINES_DIR = Path(__file__).parent.parent / "engines"
import argo_paths  # noqa: E402
from config_cache import (  # noqa: E402
    _CONFIG_DISK_CACHE_SCHEMA,
    _config_disk_cache_enabled,
    _config_disk_cache_path,
    _config_disk_cache_key,
    _config_db_path_key,
    _config_content_digest,
    _disk_cache_payload,
    _json_round_trip_safe,
    _load_config_disk_cache,
    _looks_like_config,
    _loader_sig,
    _peek_disk_cache_db_path,
    _save_config_disk_cache,
    _sweep_orphan_cache_slots,
)
from cli_io import dumps
DEFAULT_CONFIG: dict[str, Any] = {
    "version": 2,
    "engines": {"anysearch": {"enabled": True, "type": "anysearch", "label": "AnySearch", "cost_tier": "free", "search_args": ["search", "{query}", "--max_results", "{n}"], "env": {}}},
    "domains": [{"name": "general_search", "desc": "通用搜索（兜底）", "patterns": [], "primary": "anysearch", "fallback": "anysearch", "parallel": True}],
    "cache": {"enabled": True, "db_path": str(argo_paths.db_path()), "ttl": 3600, "max_size_mb": 200},
    "execution": {"default_timeout": 8, "max_parallel_engines": 6, "retry_count": 0},
}
def _require_yaml():
    try:
        import yaml  # type: ignore
        return yaml
    except ImportError as e:
        raise ImportError("缺少 PyYAML，请安装：pip install pyyaml") from e
def _load_yaml(text: str) -> dict[str, Any]:
    from yaml_load import loads
    parsed = loads(text); return parsed if isinstance(parsed, dict) else {}
_config_cache: dict[str, Any] | None = None
_config_mtime: float = 0.0
_config_load_error: str | None = None
_warned_missing_yaml: bool = False
def _expand_value(value: Any) -> Any:
    if isinstance(value, str):
        return os.path.expanduser(value) if value.startswith("~") else value
    if isinstance(value, list): return [_expand_value(v) for v in value]
    if isinstance(value, dict): return {k: _expand_value(v) for k, v in value.items()}
    return value
def _resolve_relative_paths(config: dict[str, Any]) -> dict[str, Any]:
    base = CONFIG_PATH.parent
    for name, spec in config.get("engines", {}).items():
        if not isinstance(spec, dict) or spec.get("type") != "cli": continue
        for key in ("cmd", "domain_search"):
            if key not in spec: continue
            items = spec[key]
            if not isinstance(items, list): continue
            resolved: list[Any] = []
            for item in items:
                if isinstance(item, str) and item and not item.startswith(("/", "~", "http://", "https://")) and not item.startswith("{"):
                    candidate = base / item
                    if candidate.exists() or ("/" in item or "\\" in item): resolved.append(str(candidate.resolve()))
                    else:
                        resolved.append(item)
                else:
                    resolved.append(item)
            spec[key] = resolved
    return config
_which_cache: tuple[str, object, float, dict[str, bool]] | None = None
_validated_cfg_memo: dict[bool, tuple[tuple, float, dict[str, Any], dict[str, dict[str, Any]]]] = {}
def _cached_which(name: str, which_fn: Any) -> bool:
    global _which_cache
    path_env = os.environ.get("PATH", ""); now = time.monotonic()
    if _which_cache is None or _which_cache[0] != path_env or _which_cache[1] is not which_fn or now - _which_cache[2] >= 1.0: _which_cache = (path_env, which_fn, now, {})
    hit = _which_cache[3].get(name)
    if hit is None: hit = bool(which_fn(name)); _which_cache[3][name] = hit
    return hit
def _validate_engine_paths(config: dict[str, Any], *, check_optional_bins: bool = True) -> dict[str, Any]:
    base = CONFIG_PATH.parent
    for name, spec in config.get("engines", {}).items():
        if not isinstance(spec, dict) or spec.get("type") != "cli": continue
        cmd = spec.get("cmd", [])
        if not cmd or cmd[0] in ("npx", "node"): continue
        cmd_path_str = cmd[-1]
        if cmd_path_str.startswith("--"): continue
        if not check_optional_bins and "/" not in cmd_path_str and "\\" not in cmd_path_str:
            reqs = spec.get("requires") or []
            if any(isinstance(r, dict) and r.get("bin") == cmd_path_str and r.get("optional") for r in reqs): continue
        cmd_path = Path(cmd_path_str).expanduser()
        if not cmd_path.is_absolute(): cmd_path = base / cmd_path
        if cmd_path.exists(): continue
        import shutil  # 惰性导入：见顶部注释；__getattr__ 保持 config_mod.shutil 可打桩
        if not (_cached_which(cmd_path_str, shutil.which) or _cached_which(cmd_path.name, shutil.which)): spec["enabled"] = False
    return config
def _load_external_engine_specs() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    from engine_env import user_engines_dir
    user_dir = user_engines_dir()
    if not ENGINES_DIR.is_dir() and not user_dir.is_dir(): return result
    try:
        yaml = _require_yaml()
    except ImportError:
        return result
    from yaml_load import loads as _yaml_loads
    def _load_dir(directory: Path, *, user_custom: bool = False) -> None:
        if not directory.is_dir(): return
        try:
            entries = sorted(
                (e for e in os.scandir(directory) if e.name.endswith(".yaml") and not e.name.startswith("_")),
                key=lambda e: e.name,
            )
        except OSError:
            return
        for entry in entries:
            try:
                with open(entry.path, encoding="utf-8") as fp:
                    text = fp.read()
                data = _yaml_loads(text) or {}
            except Exception:
                continue
            if not isinstance(data, dict): continue
            engine_id = data.get("engine_id") or data.get("name") or entry.name[:-5]
            if not isinstance(engine_id, str) or not engine_id: continue
            spec = dict(data); spec.pop("engine_id", None)
            if "type" not in spec and "url" in spec: spec["type"] = "http"
            if "enabled" not in spec: spec["enabled"] = True
            spec["_external_spec"] = entry.path
            if user_custom: spec["_user_custom"] = True
            result[engine_id] = spec
    _load_dir(ENGINES_DIR / "specs"); _load_dir(user_dir, user_custom=True); return result
def _merge_external_engines(config: dict[str, Any]) -> dict[str, Any]:
    external = _load_external_engine_specs()
    if not external: return config
    engines = config.setdefault("engines", {})
    if not isinstance(engines, dict): engines = {}; config["engines"] = engines
    for eid, spec in external.items(): engines[eid] = spec
    return config
def _load_local_config() -> dict[str, Any]:
    if not LOCAL_CONFIG_PATH.is_file(): return {}
    try:
        text = LOCAL_CONFIG_PATH.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        data = _load_yaml(text)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}
KEYED_LIST_KEYS = ("domains",)
def _merge_by_name(base: list[Any], override: list[Any]) -> list[Any]:
    out = list(base)
    pos_by_name = {item.get("name"): i for i, item in enumerate(out) if isinstance(item, dict)}
    for item in override:
        if not isinstance(item, dict): continue
        name = item.get("name"); idx = pos_by_name.get(name) if name is not None else None
        if idx is None:
            if name is not None: pos_by_name[name] = len(out)
            out.append(item)
        else:
            out[idx] = _deep_merge(out[idx], item)
    return out
def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if value is None and isinstance(out.get(key), (dict, list)): continue
        if isinstance(value, dict) and isinstance(out.get(key), dict): out[key] = _deep_merge(out[key], value)
        elif key in KEYED_LIST_KEYS and isinstance(value, list) and isinstance(out.get(key), list): out[key] = _merge_by_name(out[key], value)
        else:
            out[key] = value
    return out
def _merge_local_config(config: dict[str, Any]) -> dict[str, Any]: local = _load_local_config(); return _deep_merge(config, local) if local else config
_ext_scan_cache: tuple[float, tuple[float, int, int, str]] | None = None  # (monotonic 时刻, 指纹)
def _external_engines_scan_uncached() -> tuple[float, int, int, str]:
    latest = 0.0; count = 0; total = 0; digest = hashlib.blake2b(digest_size=16)
    from engine_env import user_engines_dir
    scan_roots: list[tuple[str, Path]] = [("repo", ENGINES_DIR / "specs"), ("user", user_engines_dir())]
    for tag, root_dir in scan_roots:
        if not root_dir.is_dir(): continue
        try:
            entries = sorted(
                (e for e in os.scandir(root_dir) if e.name.endswith(".yaml") and not e.name.startswith("_")),
                key=lambda e: e.name,
            )
        except OSError:
            continue
        for entry in entries:
            try:
                st = entry.stat()
            except OSError:
                continue
            count += 1; total += st.st_size; latest = max(latest, st.st_mtime)
            digest.update(f"{tag}:{entry.name}\0{st.st_size}\0{st.st_mtime_ns}\0{st.st_ctime_ns}\n".encode())
    return latest, count, total, digest.hexdigest()
def _ttl_memo(cache: tuple[float, float] | None, ttl: float, compute: Callable[[], float]) -> tuple[tuple[float, float] | None, float]:
    now = time.monotonic()
    if ttl > 0 and cache is not None and now - cache[0] < ttl: return cache, cache[1]
    value = compute()
    if ttl > 0: return (now, value), value
    return cache, value
def _remember_ext_scan(scan: tuple[float, int, int, str]) -> None:
    global _ext_scan_cache
    if _stamp_ttl() > 0: _ext_scan_cache = (time.monotonic(), scan)
def _external_engines_scan() -> tuple[float, int, int, str]:
    global _ext_scan_cache
    _ext_scan_cache, value = _ttl_memo(_ext_scan_cache, _stamp_ttl(), _external_engines_scan_uncached); return value
def _external_engines_mtime() -> float: return _external_engines_scan()[0]
_stamp_cache: tuple[float, float] | None = None  # (monotonic 时刻, stamp)
_stamp_ttl_file_cache: tuple[float, str] | None = None  # envfile fallback 的短 TTL 解析缓存
def _stamp_ttl() -> float:
    global _stamp_ttl_file_cache
    name = "ARGO_CONFIG_STAMP_TTL_S"; raw = os.environ.get(name, "")
    if not raw.strip():
        now = time.monotonic()
        cached = _stamp_ttl_file_cache
        if cached is not None and now - cached[0] < 1.0:
            raw = cached[1]
        else:
            try:
                from engine_env import get_env
                raw = get_env(name)
            except Exception:
                raw = ""
            _stamp_ttl_file_cache = (now, raw)
    try:
        return float(raw or 1.0)
    except ValueError:
        return 1.0
def config_stamp() -> float:
    """config.yaml + 外置引擎声明的综合 mtime（供 registry 等热加载判断）。"""
    global _stamp_cache
    _stamp_cache, value = _ttl_memo(_stamp_cache, _stamp_ttl(), _stamp_uncached); return value
def _local_config_mtime() -> float:
    try:
        return LOCAL_CONFIG_PATH.stat().st_mtime
    except OSError:
        return 0.0
def _stamp_uncached() -> float:
    try:
        combined = CONFIG_PATH.stat().st_mtime
    except OSError:
        combined = 0.0
    return max(combined, _external_engines_mtime(), _local_config_mtime())
def _active_route_session():
    rs = sys.modules.get("router_select")
    return rs.current_session() if rs is not None and hasattr(rs, "current_session") else None
def _load_config_public(force: bool = False) -> dict[str, Any]:
    global _config_cache, _config_mtime, _config_load_error, _stamp_cache
    if not force and _config_cache is not None:
        _sess = _active_route_session()
        if _sess is not None and _sess.config_public is not None: return _sess.config_public
    try:
        st = CONFIG_PATH.stat(); mtime = st.st_mtime
    except OSError:
        if _config_cache is None: base = _expand_value(json.loads(json.dumps(DEFAULT_CONFIG))); _config_cache = _merge_external_engines(base)
        return _config_cache
    scan = (_external_engines_scan_uncached() if force else _external_engines_scan()); ext_mtime = scan[0]; combined_mtime = max(mtime, ext_mtime, _local_config_mtime())
    if force:
        global _peek_db_memo, _which_cache
        _peek_db_memo = None; _which_cache = None; _validated_cfg_memo.clear(); _remember_ext_scan(scan)
        if _stamp_ttl() > 0: _stamp_cache = (time.monotonic(), combined_mtime)
    if not force and _config_cache is not None and combined_mtime == _config_mtime:
        _sess = _active_route_session()
        if _sess is not None: _sess.config_public = _config_cache
        return _config_cache
    if not force:
        try:
            disk = _load_config_disk_cache(st, scan, _config_content_digest(st))
            if disk is not None: _config_cache = disk; _config_mtime = combined_mtime; _config_load_error = None; return _config_cache
        except Exception:
            pass
    try:
        _ok, parsed, err = _read_config_yaml()
        if err: _config_load_error = err
        if parsed:
            expanded = _expand_value(parsed); resolved = _resolve_relative_paths(_merge_external_engines(expanded))
            _save_config_disk_cache(st, scan, _config_content_digest(st), resolved); _config_cache = resolved; _config_mtime = combined_mtime; _config_load_error = err
        elif _config_cache is None: base = _resolve_relative_paths(_expand_value(json.loads(json.dumps(DEFAULT_CONFIG)))); _config_cache = _merge_external_engines(base)
    except ImportError as e:
        global _warned_missing_yaml
        _config_load_error = str(e)
        if not _warned_missing_yaml:
            _warned_missing_yaml = True
            import sys as _sys
            print(f"[unified-search] PyYAML 未安装，使用内置默认配置。安装：pip install pyyaml。原因：{e}", file=_sys.stderr)
        if _config_cache is None: base = _resolve_relative_paths(_expand_value(json.loads(json.dumps(DEFAULT_CONFIG)))); _config_cache = _merge_external_engines(base)
        _config_mtime = combined_mtime; return _config_cache
    except Exception as e:
        _config_load_error = str(e)
        if _config_cache is None: base = _resolve_relative_paths(_expand_value(json.loads(json.dumps(DEFAULT_CONFIG)))); _config_cache = _merge_external_engines(base)
    return _config_cache
def _load_validated_cached(force: bool = False, *, include_local: bool = True) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    if not force:
        _sess = _active_route_session()
        if _sess is not None and include_local in _sess.config_validated: return _sess.config_validated[include_local]
    cfg = _load_config_public(force)
    import shutil
    now = time.monotonic(); mkey = (id(cfg), _config_mtime, _local_config_mtime(), str(CONFIG_PATH), str(LOCAL_CONFIG_PATH), os.environ.get("PATH", ""), shutil.which); cached = None if force else _validated_cfg_memo.get(include_local)
    if cached is not None and cached[0] == mkey and now - cached[1] < 1.0:
        _sess = _active_route_session()
        if _sess is not None: _sess.config_validated[include_local] = (cached[2], cached[3])
        return cached[2], cached[3]
    copied = {**cfg, "engines": {k: (dict(v) if isinstance(v, dict) else v) for k, v in (cfg.get("engines") or {}).items()}}
    validated = _validate_engine_paths(copied, check_optional_bins=False) if not include_local else _validate_engine_paths(_merge_local_config(copied), check_optional_bins=True)
    enabled = {name: spec for name, spec in (validated.get("engines") or {}).items() if spec.get("enabled", True)}
    _validated_cfg_memo[include_local] = (mkey, now, validated, enabled)
    _sess = _active_route_session()
    if _sess is not None: _sess.config_validated[include_local] = (validated, enabled)
    return validated, enabled
def load_config(force: bool = False, *, include_local: bool = True) -> dict[str, Any]:
    """加载配置；默认并入 config.local.yaml 本机覆盖层。"""
    validated, _ = _load_validated_cached(force, include_local=include_local)
    return {**validated, "engines": {k: (dict(v) if isinstance(v, dict) else v) for k, v in (validated.get("engines") or {}).items()}}
def last_load_error() -> str | None: return _config_load_error
_routable_memo: tuple[tuple, float, dict[str, dict[str, Any]]] | None = None
def _routable_memo_key(envfile_sig: tuple, stamp: float) -> tuple:
    from source_lifecycle import state_stamp
    return (stamp, envfile_sig, os.environ.get("ARGO_ENABLE_ENGINES", ""), os.environ.get("ARGO_DISABLE_ENGINES", ""), os.environ.get("PATH", ""), state_stamp())
def get_engines(config: dict[str, Any] | None = None, *, routable_only: bool = False) -> dict[str, dict[str, Any]]:
    """返回启用的引擎配置字典。"""
    global _routable_memo
    if config is None and routable_only:
        _sess = _active_route_session()
        if _sess is not None and _sess.routable_engines is not None:
            return dict(_sess.routable_engines)
        try:
            from engine_env import _envfile_sig
            ttl = _admission_ttl_mirror()
            if ttl > 0 and _routable_memo is not None:
                now = time.monotonic(); key = _routable_memo_key(_envfile_sig, config_stamp()); m_key, m_at, m_val = _routable_memo
                if m_key == key and now - m_at < 1.0:
                    if _sess is not None: _sess.routable_engines = m_val
                    return dict(m_val)
        except ImportError:
            pass
    if config is None and not routable_only: _, enabled = _load_validated_cached(); return dict(enabled)
    cfg = config if config is not None else _load_validated_cached()[0]; engines = cfg.get("engines", {})
    result = {name: spec for name, spec in engines.items() if spec.get("enabled", True)}
    if not routable_only: return result
    try:
        from engine_env import is_engine_allowed_by_env, env_ready, _envfile_sig  # noqa: F401
        from engine_admission import is_blocked  # noqa: F401
        ttl = _admission_ttl_mirror()
    except ImportError as e:
        import logging
        logging.getLogger("unified_search.config").warning("routable_only 过滤不可用（%s），本次返回未过滤引擎集", e); return result
    if config is not None: return _routable_filter(result)
    _sess = _active_route_session()
    if ttl <= 0:
        filtered = _routable_filter(result)  # 同一旋钮关进程级 memo：回滚无侵入
        if _sess is not None: _sess.routable_engines = filtered
        return filtered
    now = time.monotonic(); key = _routable_memo_key(_envfile_sig, config_stamp()); filtered = _routable_filter(result); _routable_memo = (key, now, filtered)
    if _sess is not None: _sess.routable_engines = filtered
    return dict(filtered)
def _routable_filter(result: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    from engine_env import is_engine_allowed_by_env, env_ready
    from engine_admission import is_blocked, _default_admission_dir, scan_admission_stems
    from source_lifecycle import filter_quarantined
    adm_dir = _default_admission_dir()
    existing_stems = scan_admission_stems(adm_dir)
    accepts_stems = bool(getattr(is_blocked, "_accepts_stems", False))
    quarantined = set(result) - set(filter_quarantined(result))
    filtered: dict[str, dict[str, Any]] = {}
    for name, spec in result.items():
        if spec.get("explicit_only") or name in quarantined:
            continue
        if not is_engine_allowed_by_env(name) or not env_ready(name, spec):
            continue
        if accepts_stems:
            blocked = is_blocked(name, _adm_dir=adm_dir, _existing_stems=existing_stems)
        else:
            try:
                blocked = is_blocked(name, _adm_dir=adm_dir)
            except TypeError:
                blocked = is_blocked(name)
        if blocked:
            continue
        filtered[name] = spec
    return filtered
def _admission_ttl_mirror() -> float:
    try:
        from engine_admission import _admission_ttl
        return _admission_ttl()
    except Exception:
        return 1.0
def get_domains(config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """返回按优先级排序的域规则列表。"""
    cfg = config if config is not None else _load_validated_cached()[0]; return cfg.get("domains", [])
_parsed_yaml_cache: tuple[tuple[int, int], dict[str, Any] | None] | None = None
def _read_config_yaml() -> tuple[bool, dict[str, Any] | None, str | None]:
    global _parsed_yaml_cache
    try:
        st = CONFIG_PATH.stat()
    except OSError as e:
        return False, None, f"config.yaml 不可读：{e}"
    key = (st.st_mtime_ns, st.st_size)
    if _parsed_yaml_cache is not None and _parsed_yaml_cache[0] == key: return True, _parsed_yaml_cache[1], None
    try:
        text = CONFIG_PATH.read_text(encoding="utf-8")
    except OSError as e:
        return False, None, f"config.yaml 读取失败：{e}"
    try:
        parsed = _load_yaml(text)
    except ImportError:
        raise
    except Exception as e:
        return False, None, f"config.yaml 解析失败：{type(e).__name__}: {e}"
    if not isinstance(parsed, dict): parsed = None
    _parsed_yaml_cache = (key, parsed); return True, parsed, None
_peek_db_memo: tuple[tuple[int, int, int, float], str | None] | None = None
def peek_cache_db_path() -> str | None:
    """轻量读取 config.yaml 的 cache.db_path，**不合并外置引擎 spec**。"""
    global _peek_db_memo
    try:
        st = CONFIG_PATH.stat()
    except OSError:
        return None
    memo_key = (st.st_mtime_ns, st.st_size, getattr(st, "st_ctime_ns", 0), _local_config_mtime())
    if _peek_db_memo is not None and _peek_db_memo[0] == memo_key: return _peek_db_memo[1]
    hit, db_path = _peek_disk_cache_db_path(st, _config_content_digest(st))
    if hit: _peek_db_memo = (memo_key, db_path); return db_path
    try:
        ok, parsed, _err = _read_config_yaml()
    except ImportError:
        return None
    if not ok or not isinstance(parsed, dict): return None
    cache_cfg = parsed.get("cache")
    if not isinstance(cache_cfg, dict): _peek_db_memo = (memo_key, None); return None
    db_path = cache_cfg.get("db_path"); res = os.path.expanduser(str(db_path)) if db_path else None; _peek_db_memo = (memo_key, res); return res
def get_cache_config(config: dict[str, Any] | None = None) -> dict[str, Any]: cfg = config if config is not None else _load_validated_cached()[0]; return cfg.get("cache", DEFAULT_CONFIG["cache"])
def get_execution_config(config: dict[str, Any] | None = None) -> dict[str, Any]: cfg = config if config is not None else _load_validated_cached()[0]; return cfg.get("execution", DEFAULT_CONFIG["execution"])
def get_cost_tiers(config: dict[str, Any] | None = None) -> dict[str, list[str]]:
    """返回成本分级：从引擎声明的 cost_tier 字段聚合（唯一来源 config.yaml engines 段）。"""
    cfg = config if config is not None else _load_validated_cached()[0]
    tiers: dict[str, list[str]] = {}
    for name, spec in cfg.get("engines", {}).items():
        if not isinstance(spec, dict): continue
        tier = spec.get("cost_tier", "free"); tiers.setdefault(tier, []).append(name)
    return tiers
def cost_tier_of(engine: str) -> str:
    """引擎的成本档位：free / low / api / paid（未声明按 free 保底）。"""
    spec = _load_validated_cached()[0].get("engines", {}).get(engine)
    if isinstance(spec, dict):
        tier = spec.get("cost_tier", "free")
        if tier in ("free", "low", "api", "paid"):
            return tier
    return "free"
_COST_FACTOR_BY_TIER = {"free": 1.0, "low": 0.85, "api": 1.0, "paid": 0.6}
def get_cost_factor(engine: str) -> float:
    """获取引擎的 cost_factor（按 cost_tier 查表，见上）。"""
    return _COST_FACTOR_BY_TIER.get(cost_tier_of(engine), 1.0)
def _cli():
    import argparse
    parser = argparse.ArgumentParser(description="Unified Search v2 配置查看器"); parser.add_argument("--engines", action="store_true", help="显示引擎配置"); parser.add_argument("--domains", action="store_true", help="显示域规则")
    parser.add_argument("--cost-tiers", action="store_true", help="显示成本分级"); parser.add_argument("--check", action="store_true", help="检查配置"); args = parser.parse_args(); cfg = load_config(force=True)
    if args.engines: print(dumps(get_engines(cfg)))
    elif args.domains: print(dumps(get_domains(cfg)))
    elif args.cost_tiers: print(dumps(get_cost_tiers(cfg)))
    elif args.check:
        err = last_load_error()
        print(dumps({"path": str(CONFIG_PATH), "ok": err is None, "error": err, "engines": list(get_engines(cfg).keys()), "domains": [d.get("name") for d in get_domains(cfg)]}))
    else:
        print(dumps(cfg))
if __name__ == "__main__": _cli()
def __getattr__(name: str) -> Any:
    """惰性属性：`config.shutil` 不再常驻，但保持可被 patch.object 打桩。"""
    if name == "shutil":
        import shutil
        return shutil
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
