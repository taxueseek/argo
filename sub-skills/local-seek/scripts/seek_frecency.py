#!/usr/bin/env python3
"""seek_frecency.py — local-seek 的访问频次信号（zoxide 式 frecency，opt-in）。"""
from __future__ import annotations
import json, os, tempfile, time
from pathlib import Path
_MAX_ENTRIES = 1000
_RECORD_TOP = 10          # 每次搜索只记录前 N 条命中路径
_TRUTHY = ("1", "on", "yes", "true", "enable", "enabled")
def enabled() -> bool: return (os.environ.get("ARGO_SEEK_FRECENCY", "").strip().lower() in _TRUTHY)
def _state_path() -> Path:
    custom = os.environ.get("ARGO_SEEK_FRECENCY_DB", "").strip()
    if custom: return Path(custom)
    cache_root = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache"); return Path(cache_root) / "local-seek" / "frecency.json"
_MEMO: tuple[str, int, int, dict[str, list[float]]] | None = None
def _load() -> dict[str, list[float]]:
    global _MEMO
    try:
        path = _state_path(); p_str = str(path)
        try:
            st = path.stat()
        except OSError:
            _MEMO = (p_str, -1, -1, {}); return {}
        if (_MEMO is not None and _MEMO[0] == p_str and _MEMO[1] == st.st_mtime_ns and _MEMO[2] == st.st_size): return _MEMO[3]
        raw = json.loads(path.read_text(encoding="utf-8")); data = raw if isinstance(raw, dict) else {}; _MEMO = (p_str, st.st_mtime_ns, st.st_size, data); return data
    except Exception:
        return {}
def _save(data: dict[str, list[float]]) -> None:
    global _MEMO
    try:
        path = _state_path(); path.parent.mkdir(parents=True, exist_ok=True); fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
        try:
            st = path.stat(); _MEMO = (str(path), st.st_mtime_ns, st.st_size, data)
        except OSError:
            _MEMO = None
    except Exception:
        pass  # frecency 是增益信号，写失败静默
def record(paths: list[str], now: float | None = None) -> None:
    """记录一次搜索命中的 top 路径（频次 +1、时间刷新）。"""
    if not paths: return
    now = now if now is not None else time.time(); data = _load()
    for fp in paths[:_RECORD_TOP]:
        entry = data.get(fp)
        if entry and isinstance(entry, list) and len(entry) == 2: entry[0] = float(entry[0]) + 1.0; entry[1] = now
        else:
            data[fp] = [1.0, now]
    if len(data) > _MAX_ENTRIES:
        keep = sorted(data.items(), key=lambda kv: -kv[1][1])[:_MAX_ENTRIES]
        data = dict(keep)
    _save(data)
def boost(fp: str, now: float | None = None) -> float:
    """该路径的 frecency 加成（0 = 无记录/未启用）。"""
    entry = _load().get(fp)
    if not entry or not isinstance(entry, list) or len(entry) != 2: return 0.0
    now = now if now is not None else time.time(); count = max(0.0, float(entry[0])); age = now - float(entry[1])
    if age <= 3600: mult = 2.0
    elif age <= 86400: mult = 1.5
    elif age <= 7 * 86400: mult = 1.0
    else:
        mult = 0.5
    return round(min(count ** 0.5, 3.0) * mult, 3)
