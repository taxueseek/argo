#!/usr/bin/env python3
"""config_cache.py — 配置的跨进程磁盘缓存（性能层，可整体关闭）。"""
from __future__ import annotations
import hashlib, json, os, time
from pathlib import Path
from typing import Any
from except_sets import OPT_IMPORT, SHAPE_BENIGN
import argo_paths  # noqa: E402
def _config_path() -> Path:
    from config import CONFIG_PATH
    return CONFIG_PATH
def _local_config_path() -> Path:
    from config import LOCAL_CONFIG_PATH
    return LOCAL_CONFIG_PATH
def _local_cache_db_path() -> str | None:
    try:
        path = _local_config_path()
        if not path.is_file(): return None
        from yaml_load import loads
        data = loads(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return None
    if not isinstance(data, dict): return None
    cache_cfg = data.get("cache")
    if not isinstance(cache_cfg, dict): return None
    db_path = cache_cfg.get("db_path"); return os.path.expanduser(str(db_path)) if db_path else None
_CONFIG_DISK_CACHE_SCHEMA = 3
_loader_sig_cache: int | None = None
def _loader_sig() -> int:
    global _loader_sig_cache
    if _loader_sig_cache is None:
        sig = 0
        for mod in (Path(__file__), Path(__file__).parent / "config.py", Path(__file__).parent / "yaml_load.py"):
            try:
                sig = (sig * 1_000_003 + mod.stat().st_mtime_ns) % (2 ** 62)
            except OSError:
                continue
        _loader_sig_cache = sig
    return _loader_sig_cache
def _config_disk_cache_enabled() -> bool:
    try:
        from engine_env import env_flag
        return env_flag("ARGO_CONFIG_CACHE", default=True)
    except OPT_IMPORT + SHAPE_BENIGN:
        return True
def _config_disk_cache_path() -> Path:
    override = os.environ.get(argo_paths.ENV_STATE_DIR, "").strip(); root = (Path(os.path.expanduser(override)) if override else argo_paths.legacy_root())
    slot = hashlib.sha256(str(_config_path().resolve()).encode("utf-8")).hexdigest()[:16]
    return root / f"config-cache-{slot}.json"
def _json_round_trip_safe(obj: Any) -> bool:
    if isinstance(obj, dict): return all(isinstance(k, str) and _json_round_trip_safe(v) for k, v in obj.items())
    if isinstance(obj, list): return all(_json_round_trip_safe(v) for v in obj)
    return True
def _config_content_digest(st: os.stat_result) -> str | None:
    global _content_digest_memo
    key = _config_db_path_key(st)
    if _content_digest_memo is not None and _content_digest_memo[0] == key: return _content_digest_memo[1]
    try:
        digest: str | None = hashlib.blake2b(_config_path().read_bytes(), digest_size=16).hexdigest()
    except OSError:
        digest = None
    _content_digest_memo = (key, digest); return digest
def _config_disk_cache_key(st: os.stat_result, scan: tuple[float, int, int, str], digest: str | None) -> dict[str, Any]: return {"config_path": str(_config_path().resolve()), "config_digest": digest, "config_size": st.st_size, "ext_digest": scan[3], "ext_files": scan[1], "loader_sig": _loader_sig(), "home": os.path.expanduser("~")}
def _config_db_path_key(st: os.stat_result) -> tuple[str, int, int, int]: return (str(_config_path()), st.st_mtime_ns, st.st_size, st.st_ctime_ns)
def _looks_like_config(cfg: Any) -> bool:
    if not isinstance(cfg, dict): return False
    for key in ("engines", "domains", "cache", "execution", "network", "output"):
        if key in cfg and not isinstance(cfg[key], (dict, list)): return False
    return True
_disk_cache_memo: tuple[tuple[str, int, int, int], dict[str, Any] | None] | None = None
_content_digest_memo: tuple[tuple[str, int, int, int], str | None] | None = None
def _disk_cache_payload() -> dict[str, Any] | None:
    global _disk_cache_memo
    if not _config_disk_cache_enabled(): return None
    try:
        st = _config_path().stat()
    except OSError:
        return None
    key = _config_db_path_key(st)
    if _disk_cache_memo is not None and _disk_cache_memo[0] == key: return _disk_cache_memo[1]
    payload: dict[str, Any] | None = None
    try:
        raw = json.loads(_config_disk_cache_path().read_text(encoding="utf-8"))
        if (isinstance(raw, dict) and raw.get("schema") == _CONFIG_DISK_CACHE_SCHEMA and isinstance(raw.get("key"), dict) and isinstance(raw.get("config"), dict)): payload = raw
    except (OSError, ValueError):
        payload = None
    _disk_cache_memo = (key, payload); return payload
def _load_config_disk_cache(st: os.stat_result, scan: tuple[float, int, int, str], digest: str | None) -> dict[str, Any] | None:
    if digest is None:
        return None          # 摘要取不到 → 不信任任何已存载荷（保守优先）
    raw = _disk_cache_payload()
    if raw is None or raw.get("key") != _config_disk_cache_key(st, scan, digest): return None
    cfg = raw.get("config"); return cfg if _looks_like_config(cfg) else None
def _peek_disk_cache_db_path(st: os.stat_result, digest: str | None) -> tuple[bool, str | None]:
    local_db = _local_cache_db_path()
    if digest is None: return False, local_db
    raw = _disk_cache_payload()
    if raw is None: return False, local_db
    key = raw.get("key") or {}
    if (key.get("config_path"), key.get("config_digest")) != (str(_config_path().resolve()), digest): return False, local_db
    cfg = raw.get("config")
    if not _looks_like_config(cfg): return False, local_db
    cache_cfg = cfg.get("cache")
    if not isinstance(cache_cfg, dict): return True, local_db
    db_path = cache_cfg.get("db_path"); cached = os.path.expanduser(str(db_path)) if db_path else None; return True, (local_db or cached)
def _save_config_disk_cache(st: os.stat_result, scan: tuple[float, int, int, str], digest: str | None, config: dict[str, Any]) -> None:
    global _disk_cache_memo
    if digest is None or not _config_disk_cache_enabled() \
            or not _json_round_trip_safe(config):
        return
    payload = {"schema": _CONFIG_DISK_CACHE_SCHEMA, "key": _config_disk_cache_key(st, scan, digest), "config": config}
    path = _config_disk_cache_path()
    try:
        argo_paths.atomic_write_json(path, payload, indent=None)
    except (OSError, TypeError, ValueError):
        _disk_cache_memo = None; return
    _disk_cache_memo = (_config_db_path_key(st), payload); _sweep_orphan_cache_slots(path)
_SLOT_STALE_S = 3 * 86400
_TMP_SLOT_STALE_S = 86400
def _sweep_orphan_cache_slots(keep: Path) -> None:
    if not _config_disk_cache_enabled(): return
    try:
        siblings = list(keep.parent.glob("config-cache-*.json"))
    except OSError:
        return
    keep_cfg = ""
    try:
        keep_payload = json.loads(keep.read_text(encoding="utf-8")); keep_cfg = str(((keep_payload.get("key") or {}).get("config_path")) or "").strip()
    except Exception:
        pass
    def _norm_cfg(raw: str) -> str:
        if not raw: return ""
        try:
            return str(Path(raw).resolve())
        except OSError:
            return raw
    keep_cfg = _norm_cfg(keep_cfg)
    for path in siblings:
        if path == keep: continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8")); cfg_path = str(((payload.get("key") or {}).get("config_path")) or "").strip()
        except (OSError, ValueError, AttributeError):
            continue
        norm_cfg = _norm_cfg(cfg_path)
        if cfg_path and not Path(cfg_path).exists():
            try:
                path.unlink()
            except OSError:
                continue
        elif norm_cfg and keep_cfg and norm_cfg == keep_cfg:
            try:
                if (time.time() - path.stat().st_mtime) > 7200: path.unlink()
            except OSError:
                pass
        elif cfg_path:
            ttl = _TMP_SLOT_STALE_S if ("/tmp/" in cfg_path or "\\tmp\\" in cfg_path) else _SLOT_STALE_S
            try:
                if (time.time() - path.stat().st_mtime) > ttl: path.unlink()
            except OSError:
                pass
