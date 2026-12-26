#!/usr/bin/env python3
"""hot_state.py — argo 热生效基建（代码指纹自重启 + 文件热读监视器）。"""
from __future__ import annotations
import hashlib, os, sys, threading, time
from pathlib import Path
from typing import Any
_SKILL_DIR = Path(__file__).resolve().parent.parent
_CODE_DIRS = (
    ("scripts", ".py", True),
    ("backends", ".json", False),
    ("backends", ".yaml", False),
    ("engines/specs", ".yaml", False),
)
_CODE_FILES = ("scripts/mcp_launch.sh", "config.yaml", "sub-skills/local-search/parse_maps.yaml")
_DIR_MTIME_CACHE: dict[str, Any] = {"sig": None, "paths": None, "dirs": None}


def _scan_dir_fast(base: Path, suffix: str, recursive: bool, out: list[Path], visited_dirs: list[Path] | None = None) -> None:
    if visited_dirs is not None:
        visited_dirs.append(base)
    try:
        with os.scandir(base) as it:
            for entry in it:
                name = entry.name
                if name == "__pycache__" or name.startswith("."):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if recursive:
                        _scan_dir_fast(Path(entry.path), suffix, True, out, visited_dirs)
                elif name.endswith(suffix) and entry.is_file(follow_symlinks=True):
                    out.append(Path(entry.path))
    except OSError:
        pass


def fingerprint(paths: list[Path]) -> str:
    """路径集合的指纹：(文件名, mtime_ns, size) 排序后 sha1 前 16 位。"""
    items = []
    for p in sorted(set(paths)):
        try:
            st = os.stat(p)
        except OSError:
            continue
        items.append(f"{p.name}|{st.st_mtime_ns}|{st.st_size}")
    return hashlib.sha1("\n".join(items).encode()).hexdigest()[:16]


def _scan_all_code() -> tuple[list[Path], list[Path]]:
    out: list[Path] = []
    dirs: list[Path] = [_SKILL_DIR]
    for rel, suffix, rec in _CODE_DIRS:
        _scan_dir_fast(_SKILL_DIR / rel, suffix, rec, out, dirs)
    for rel in _CODE_FILES:
        p = _SKILL_DIR / rel
        if p.parent not in dirs:
            dirs.append(p.parent)
        if p.is_file():
            out.append(p)
    return out, dirs


_lock = threading.Lock()
_last_fingerprint: str | None = None
_last_check: float = 0.0


def code_paths() -> list[Path]:
    """用 os.scandir 枚举代码/配置监控集，并按监控目录 mtime 缓存路径列表（跳过 __pycache__）。"""
    with _lock:
        watch_dirs: list[Path] | None = _DIR_MTIME_CACHE["dirs"]
        if watch_dirs is not None:
            sig_parts = []
            for d in watch_dirs:
                try:
                    sig_parts.append(os.stat(d).st_mtime_ns)
                except OSError:
                    sig_parts.append(-1)
            dir_sig = tuple(sig_parts)
            if _DIR_MTIME_CACHE["sig"] == dir_sig and _DIR_MTIME_CACHE["paths"] is not None:
                return list(_DIR_MTIME_CACHE["paths"])
        paths, new_dirs = _scan_all_code()
        _DIR_MTIME_CACHE["paths"] = paths
        _DIR_MTIME_CACHE["dirs"] = new_dirs
        _DIR_MTIME_CACHE["sig"] = tuple(
            os.stat(d).st_mtime_ns if d.exists() else -1 for d in new_dirs
        )
        return list(paths)


def _fast_code_fingerprint() -> str:
    """计算当前监控代码/配置集的指纹（经由 code_paths 目录 mtime 缓存）。"""
    return fingerprint(code_paths())


def should_reload(min_interval: float = 1.0) -> bool:
    """距上次检查超过 min_interval 才真正 stat 一轮；指纹变化返回 True。"""
    global _last_fingerprint, _last_check
    from engine_env import env_flag
    if env_flag("ARGO_NO_AUTORELOAD", default=False): return False
    now = time.monotonic()
    if now - _last_check < min_interval: return False
    _last_check = now; fp = fingerprint(code_paths())
    with _lock:
        if _last_fingerprint is None:
            _last_fingerprint = fp  # 首次基线，不触发
            return False
        if fp != _last_fingerprint: _last_fingerprint = fp; return True
    return False
def self_exec() -> bool:
    """原地换映像重启：stdio fd 0/1/2 跨 exec 继承，客户端连接不断。"""
    if os.name == "nt": return False
    script = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else __file__
    try:
        os.execv(sys.executable, [sys.executable, "-u", script, *sys.argv[1:]])
    except Exception:
        return False
    return False  # pragma: no cover — execv 成功不会走到这里
class HotFile:
    """单文件 mtime+size 监视器：changed() 首次调用建立基线返回 False，"""
    def __init__(self, path: Path):
        self._path = Path(path); self._lock = threading.Lock()
        self._sig: tuple | None = None
    def _sig_now(self) -> tuple:
        try:
            st = self._path.stat(); return (st.st_mtime_ns, st.st_size)
        except OSError:
            return ()
    def changed(self) -> bool:
        with self._lock: sig = self._sig_now(); first = self._sig is None; changed = (not first) and sig != self._sig; self._sig = sig; return changed
    def reset(self) -> None:
        with self._lock: self._sig = None
