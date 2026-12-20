#!/usr/bin/env python3
"""engine_fingerprint.py — 引擎环境指纹（驱动熔断自愈与回归差分）。"""
from __future__ import annotations
import hashlib, json, os, shutil, sys, time
from pathlib import Path
from typing import Any
_SPECS_DIR = Path(__file__).resolve().parent.parent / "engines" / "specs"
_PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")
_DEP_HASH_CACHE: dict[tuple[str, int, tuple[str, ...]], tuple[float, str]] = {}
_DEP_HASH_TTL_S = 1.0
_SPEC_HASH_CACHE: dict[str, tuple[int, int, int, int, str]] = {}
def _spec_hash(engine_id: str, spec: dict[str, Any] | None = None) -> str:
    yaml_path = _SPECS_DIR / f"{engine_id}.yaml"
    try:
        key = str(yaml_path)
        if not sys.platform.startswith("win"):
            st = os.stat(yaml_path)
            sig = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
            cached = _SPEC_HASH_CACHE.get(key)
            if cached is not None and cached[:4] == sig:
                return cached[4]
            raw = yaml_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()[:12]
            _SPEC_HASH_CACHE[key] = (*sig, digest)
            return digest
        raw = yaml_path.read_bytes()
        return hashlib.sha256(raw).hexdigest()[:12]
    except OSError:
        pass
    if isinstance(spec, dict) and spec:
        blob = json.dumps(spec, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()[:12]
    return ""
def _proxy_hash() -> str:
    parts = [f"{k}={os.environ.get(k, '')}" for k in _PROXY_ENV_KEYS if os.environ.get(k)]
    if not parts: return ""
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:12]
def _key_fp(engine_id: str) -> str:
    try:
        from quota import get_quota_manager
        return str(get_quota_manager()._engine_key_fp(engine_id) or "")
    except (ImportError, OSError, RuntimeError, ValueError):
        return ""
def _dep_hash(spec: dict[str, Any] | None) -> str:
    if not isinstance(spec, dict): return ""
    requires = spec.get("requires")
    if not requires: return ""
    if isinstance(requires, str): items = [requires]
    elif isinstance(requires, list): items = [x for x in requires if isinstance(x, str)]
    else:
        return ""
    norm = tuple(sorted(set(items)))
    path_env = os.environ.get("PATH", "")
    cache_key = (path_env, id(shutil.which), norm)
    now = time.monotonic()
    hit = _DEP_HASH_CACHE.get(cache_key)
    if hit is not None and (now - hit[0]) < _DEP_HASH_TTL_S:
        return hit[1]
    sigs: list[str] = []
    for req in norm:
        if req.startswith("py:") or req.startswith("python:"): continue
        cmd = req.split(":", 1)[1] if req.startswith("bin:") else req
        path = shutil.which(cmd)
        if not path: sigs.append(f"{cmd}=missing"); continue
        try:
            st = os.stat(path)
            sigs.append(f"{cmd}={path}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            sigs.append(f"{cmd}={path}")
    digest = hashlib.sha256("\n".join(sigs).encode("utf-8")).hexdigest()[:12] if sigs else ""
    _DEP_HASH_CACHE[cache_key] = (now, digest)
    return digest
def _load_spec_safe(engine_id: str) -> dict[str, Any] | None:
    try:
        from config import _load_validated_cached
        engines = (_load_validated_cached()[0] or {}).get("engines") or {}; sp = engines.get(engine_id); return sp if isinstance(sp, dict) else None
    except (ImportError, OSError, RuntimeError, ValueError):
        return None
def compute_engine_fingerprint(engine_id: str, spec: dict[str, Any] | None = None) -> str:
    """计算引擎当前环境指纹（16 位 sha256）。"""
    sp = spec if spec is not None else _load_spec_safe(engine_id)
    payload = {"engine": engine_id, "spec": _spec_hash(engine_id, sp), "key": _key_fp(engine_id), "proxy": _proxy_hash(), "dep": _dep_hash(sp)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]
