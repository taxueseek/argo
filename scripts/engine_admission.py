#!/usr/bin/env python3
"""engine_admission.py — 引擎生产准入状态"""
from __future__ import annotations
import json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from cli_io import dumps_pretty
import engine_states
import argo_paths as _paths
def _default_admission_dir() -> Path:
    patched = globals().get("DEFAULT_ADMISSION_DIR")
    if patched is not None: return patched
    env_dir = os.environ.get("ARGO_ADMISSION_DIR", "").strip()
    if env_dir: return Path(os.path.expanduser(env_dir))
    return _paths.state_path("admission")
def __getattr__(name: str):
    """`DEFAULT_ADMISSION_DIR` 按当前 ARGO_ADMISSION_DIR 解析（PEP 562）。"""
    if name == "DEFAULT_ADMISSION_DIR": return _default_admission_dir()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
def admission_dir() -> Path: d = _default_admission_dir(); d.mkdir(parents=True, exist_ok=True); return d
def _admission_stem(engine_id: str) -> str: return engine_id.replace("/", "_").replace("..", "_")
def admission_path(engine_id: str) -> Path: return admission_dir() / f"{_admission_stem(engine_id)}.json"
def _read_path(engine_id: str) -> Path: return _default_admission_dir() / f"{_admission_stem(engine_id)}.json"
def _now_iso() -> str: return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
_admission_read_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_TTL_MEMO_S = 1.0
_ttl_envfile_memo: tuple[float, float] | None = None
def _parse_ttl(raw: str) -> float:
    try:
        return float(raw or 1.0)
    except ValueError:
        return 1.0
def _envfile_ttl() -> float:
    global _ttl_envfile_memo
    now = time.monotonic(); hit = _ttl_envfile_memo
    if hit is not None and now - hit[0] < _TTL_MEMO_S: return hit[1]
    try:
        from engine_env import get_env
        raw = get_env("ARGO_ADMISSION_TTL_S")
    except Exception:
        raw = ""
    value = _parse_ttl(raw); _ttl_envfile_memo = (now, value); return value
def _admission_ttl() -> float:
    raw = os.environ.get("ARGO_ADMISSION_TTL_S", "")
    if raw.strip(): return _parse_ttl(raw)
    return _envfile_ttl()
_admission_stat_cache: dict[str, tuple[int, int, int, int, dict[str, Any] | None]] = {}
def _read_admission_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8")); return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None
_REAL_READ_ADMISSION_FILE = _read_admission_file
def _read_admission_with_stat(path: Path, file_stat: tuple[int, int, int, int] | None) -> dict[str, Any] | None:
    if _read_admission_file is not _REAL_READ_ADMISSION_FILE or file_stat is None or sys.platform.startswith("win"):
        return _read_admission_file(path)
    key = str(path)
    cached = _admission_stat_cache.get(key)
    if (
        cached is not None
        and cached[0] == file_stat[0]
        and cached[1] == file_stat[1]
        and cached[2] == file_stat[2]
        and cached[3] == file_stat[3]
    ):
        return dict(cached[4]) if cached[4] is not None else None
    parsed = _REAL_READ_ADMISSION_FILE(path)
    _admission_stat_cache[key] = (file_stat[0], file_stat[1], file_stat[2], file_stat[3], parsed)
    return dict(parsed) if parsed is not None else None
_admission_dir_set_cache: dict[str, tuple[float, dict[str, tuple[int, int, int, int]]]] = {}
def _scan_dir_stats(d: Path) -> dict[str, tuple[int, int, int, int]]:
    out: dict[str, tuple[int, int, int, int]] = {}
    try:
        for entry in os.scandir(d):
            if not entry.name.endswith(".json"):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            out[entry.name[:-5]] = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    except OSError:
        return {}
    return out
def _admission_exists_set(adm_dir: Path | None = None) -> dict[str, tuple[int, int, int, int]]:
    d = adm_dir if adm_dir is not None else _default_admission_dir(); key = str(d); now = time.monotonic(); hit = _admission_dir_set_cache.get(key)
    if hit is not None and now - hit[0] < _admission_ttl(): return hit[1]
    stems = _scan_dir_stats(d)
    _admission_dir_set_cache[key] = (now, stems); return stems
def _admission_dir_set_add(dir_key: str, stem: str) -> None:
    hit = _admission_dir_set_cache.get(dir_key)
    if hit is not None:
        updated = dict(hit[1])
        try:
            st = os.stat(os.path.join(dir_key, f"{stem}.json"))
            updated[stem] = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
        except OSError:
            updated.pop(stem, None)
        _admission_dir_set_cache[dir_key] = (hit[0], updated)
def scan_admission_stems(adm_dir: Path | None = None) -> dict[str, tuple[int, int, int, int]]:
    """返回准入目录下已存在的 `.json` stem → (mtime_ns, ctime_ns, size, ino) 快照。"""
    d = adm_dir if adm_dir is not None else _default_admission_dir()
    if _admission_ttl() > 0:
        return _admission_exists_set(d)
    return _scan_dir_stats(d)
def load_admission(engine_id: str, *, _adm_dir: Path | None = None, _existing_stems: dict[str, tuple[int, int, int, int]] | frozenset[str] | None = None) -> dict[str, Any] | None:
    """读一份准入记录（带进程内 TTL 缓存，批量过滤支持 stat 快照复用）。"""
    adm_dir = _adm_dir if _adm_dir is not None else _default_admission_dir(); stem = _admission_stem(engine_id)
    file_stat: tuple[int, int, int, int] | None = None
    if _existing_stems is not None:
        if isinstance(_existing_stems, dict):
            file_stat = _existing_stems.get(stem)
            if file_stat is None:
                return None
        elif stem not in _existing_stems:
            return None
    path = adm_dir / f"{stem}.json"; ttl = _admission_ttl(); now = time.monotonic()
    if ttl > 0:
        hit = _admission_read_cache.get(str(path))
        if hit is not None and now - hit[0] < ttl: return hit[1]
        if _existing_stems is None:
            exists_map = _admission_exists_set(adm_dir)
            file_stat = exists_map.get(stem)
            if file_stat is None: _admission_read_cache[str(path)] = (now, None); return None
    data = _read_admission_with_stat(path, file_stat) if (ttl > 0 and file_stat is not None) else _read_admission_file(path)
    if ttl > 0: _admission_read_cache[str(path)] = (now, data)
    return data
def load_admission_fresh(engine_id: str) -> dict[str, Any] | None:
    """读一份准入记录并刷新缓存——读-改-写序列的读端专用。"""
    path = _read_path(engine_id); data = _read_admission_file(path)
    if _admission_ttl() > 0: _admission_read_cache[str(path)] = (time.monotonic(), data)
    return data
def save_admission(engine_id: str, record: dict[str, Any]) -> dict[str, Any]:
    path = admission_path(engine_id)
    out = {"engine_id": engine_id, "admitted_at": record.get("admitted_at"), "stages_passed": list(record.get("stages_passed") or []), "quality_score": record.get("quality_score"), "avg_latency_ms": record.get("avg_latency_ms"), "blocked": bool(record.get("blocked", False)), "reason": record.get("reason") or "", "updated_at": _now_iso(), "health": record.get("health"), "quality": record.get("quality")}
    path.write_text(dumps_pretty(out), encoding="utf-8"); _admission_read_cache.pop(str(path), None); _admission_stat_cache.pop(str(path), None); _admission_dir_set_add(str(path.parent), path.stem); return out
def set_blocked(engine_id: str, blocked: bool, reason: str = "") -> dict[str, Any]:
    current = load_admission_fresh(engine_id) or {"engine_id": engine_id, "stages_passed": []}
    current["blocked"] = blocked; current["reason"] = reason
    if not blocked and not current.get("admitted_at"): current["admitted_at"] = _now_iso()
    return save_admission(engine_id, current)
def record_validation(engine_id: str, *, stages_passed: list[str], quality_score: float | None = None, avg_latency_ms: float | None = None, blocked: bool | None = None, reason: str = "", health: dict[str, Any] | None = None, quality: dict[str, Any] | None = None, admit: bool = False) -> dict[str, Any]:
    """写入验证结果；admit=True 且未 blocked 时标记准入时间。"""
    current = load_admission_fresh(engine_id) or {}; merged_stages = list(dict.fromkeys(list(current.get("stages_passed") or []) + list(stages_passed or [])))
    if blocked is None:
        blocked = (engine_states.VALIDATION_STAGE_HEALTH not in stages_passed and bool(stages_passed))
        if engine_states.VALIDATION_STAGE_HEALTH in (stages_passed or []): blocked = False
        if (health is not None and not health.get("ok", False) and health.get("status") != engine_states.VALIDATION_STATUS_SKIPPED): blocked = True
    admitted_at = current.get("admitted_at")
    if admit and not blocked: admitted_at = _now_iso()
    elif blocked: pass
    if reason: eff_reason = reason
    elif blocked: eff_reason = engine_states.ADMISSION_REASON_VALIDATION_FAILED
    else:
        eff_reason = engine_states.ADMISSION_REASON_NONE
    record = {"admitted_at": admitted_at, "stages_passed": merged_stages, "quality_score": quality_score if quality_score is not None else current.get("quality_score"), "avg_latency_ms": avg_latency_ms if avg_latency_ms is not None else current.get("avg_latency_ms"), "blocked": blocked, "reason": eff_reason, "health": health if health is not None else current.get("health"), "quality": quality if quality is not None else current.get("quality")}
    return save_admission(engine_id, record)
def is_blocked(engine_id: str, default: bool = False, *, _adm_dir: Path | None = None, _existing_stems: frozenset[str] | None = None) -> bool:
    """是否被准入系统拉黑。无记录时 default=False（兼容存量）。"""
    rec = load_admission(engine_id, _adm_dir=_adm_dir, _existing_stems=_existing_stems)
    if rec is None: return default
    return bool(rec.get("blocked", False))
is_blocked._accepts_stems = True  # type: ignore[attr-defined]
def is_admitted(engine_id: str) -> bool:
    rec = load_admission(engine_id)
    if rec is None: return False
    return bool(rec.get("admitted_at")) and not bool(rec.get("blocked"))
