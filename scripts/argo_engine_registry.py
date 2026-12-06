#!/usr/bin/env python3
"""engine_registry.py — Argo 统一引擎注册中心"""
from __future__ import annotations
import json, os, time
from pathlib import Path
from typing import Any
import argo_paths as _paths
ARGO_DIR = Path(__file__).resolve().parent.parent
LOCAL_SEARCH_DIR = ARGO_DIR / "sub-skills" / "local-search"
LOCAL_SEARCH_CONFIG = LOCAL_SEARCH_DIR / "config.yaml"
def __getattr__(name: str):
    """`HEALTH_STATE_PATH` 每次访问按当前 ARGO_STATE_DIR 解析（PEP 562）。"""
    if name == "HEALTH_STATE_PATH": return _paths.state_path("argo_engine_health.json")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
_yaml_cache: dict[str, Any] | None = None
_yaml_mtime: float = -1.0
_yaml_path_key: str = ""
def _load_yaml(path: Path) -> dict:
    global _yaml_cache, _yaml_mtime, _yaml_path_key
    path_key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if (_yaml_cache is not None and _yaml_path_key == path_key and mtime == _yaml_mtime): return _yaml_cache
    try:
        from yaml_load import load as _yaml_parse
        data = _yaml_parse(path) or {}
    except Exception:
        data = {}
    if not isinstance(data, dict): data = {}
    _yaml_cache = data; _yaml_mtime = mtime; _yaml_path_key = path_key; return data
class EngineRegistry:
    """统一引擎注册表：主引擎 + local-search 子引擎。"""
    def __init__(self):
        self._health: dict = {}
        self._health_path = globals().get("HEALTH_STATE_PATH") or _paths.state_path("argo_engine_health.json")
        self._local_names_cache: list[str] | None = None
        self._local_names_mtime: float = -1.0
        self._load_health()
    def _health_state_path(self) -> Path: return (getattr(self, "_health_path", None) or globals().get("HEALTH_STATE_PATH") or _paths.state_path("argo_engine_health.json"))
    def _load_health(self):
        path = self._health_state_path()
        if path.exists():
            try:
                self._health = json.loads(path.read_bytes())
            except Exception:
                self._health = {}
    def _save_health(self):
        try:
            _paths.atomic_write_json(self._health_state_path(), self._health, indent=None)
        except Exception:
            pass
    def get_local_search_engines(self) -> dict[str, dict]:
        """获取 local-search 子引擎配置（带 local_ 前缀）。"""
        cfg = _load_yaml(LOCAL_SEARCH_CONFIG); engines = cfg.get("engines", {}); result = {}
        for name, spec in engines.items():
            if not isinstance(spec, dict): continue
            merged = dict(spec); merged["name"] = name; merged["_source"] = "local-search"; health = self._health.get(name, {})
            merged["available"] = self._is_available(spec, health); merged["consecutive_failures"] = health.get("consecutive_failures", 0); result[name] = merged
        return result
    def _is_available(self, spec: dict, health: dict) -> bool:
        if not spec.get("enabled", True): return False
        if not health: return True
        return bool(health.get("available", True))
    def list_local_engines(self, available_only: bool = False) -> list[str]:
        """列出 local-search 子引擎名（mtime 缓存全量列表）。"""
        if not available_only:
            try:
                mtime = LOCAL_SEARCH_CONFIG.stat().st_mtime
            except OSError:
                mtime = -1.0
            if (self._local_names_cache is not None and mtime == self._local_names_mtime): return list(self._local_names_cache)
        engines = self.get_local_search_engines(); names = []
        for name, spec in engines.items():
            if available_only and not spec.get("available", True): continue
            names.append(name)
        if not available_only:
            try:
                self._local_names_mtime = LOCAL_SEARCH_CONFIG.stat().st_mtime
            except OSError:
                self._local_names_mtime = -1.0
            self._local_names_cache = list(names)
        return names
    def update_health(self, name: str, available: bool, **extra):
        """更新引擎健康状态并持久化。"""
        record = self._health.setdefault(name, {}); record["last_checked"] = time.time(); record["available"] = available
        if available: record["consecutive_failures"] = 0; record["last_ok"] = time.time()
        else:
            record["consecutive_failures"] = record.get("consecutive_failures", 0) + 1
        for k, v in extra.items(): record[k] = v
        self._save_health()
    def is_available(self, name: str) -> bool: health = self._health.get(name, {}); return bool(health.get("available", True))
_registry: EngineRegistry | None = None
def get_registry() -> EngineRegistry:
    global _registry
    if _registry is None: _registry = EngineRegistry()
    return _registry
