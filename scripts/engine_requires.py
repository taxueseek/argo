#!/usr/bin/env python3
"""engine_requires.py — 引擎后端依赖声明的解析、检查与修复指引。"""
from __future__ import annotations
import shutil, subprocess, threading
from typing import Any
_cache: dict[tuple[str, str | None], tuple[bool, str | None, str | None]] = {}
_cache_lock = threading.Lock()
_VERSION_ARGS = ("--version", "-version", "-V", "version")
def _probe_version(bin_path: str, timeout: float = 3.0) -> str | None:
    for arg in _VERSION_ARGS:
        try:
            r = subprocess.run(
                [bin_path, arg],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", errors="replace",  # Windows GBK 下防乱码/崩溃
                timeout=timeout,
            )
            out = (r.stdout or "") + (r.stderr or ""); out = out.strip()
            if out: return out.splitlines()[0][:120]
        except Exception:
            continue
    return None
def _parse_version_numbers(text: str | None) -> tuple[int, ...]:
    if not text: return ()
    nums: list[int] = []
    cur = ""
    for ch in text:
        if ch.isdigit(): cur += ch
        else:
            if cur: nums.append(int(cur)); cur = ""
    if cur: nums.append(int(cur))
    return tuple(nums[:4])
def _version_ok(actual: str | None, minimum: str | None) -> bool:
    if not minimum: return True
    a, b = _parse_version_numbers(actual), _parse_version_numbers(minimum)
    if not a or not b: return True
    n = max(len(a), len(b)); a = a + (0,) * (n - len(a)); b = b + (0,) * (n - len(b)); return a >= b
def check_requirement(req: dict[str, Any]) -> dict[str, Any]:
    """检查单条依赖声明，返回结构化结果。"""
    bin_name = str(req.get("bin") or "").strip(); minimum = req.get("min_version"); optional = bool(req.get("optional", False)); fix = str(req.get("fix") or "").strip()
    out = {"bin": bin_name, "ok": False, "actual_version": None, "required_version": minimum, "reason": None, "fix": fix, "optional": optional}
    if not bin_name: out["reason"] = "invalid-requirement"; return out
    key = (bin_name, minimum)
    with _cache_lock: cached = _cache.get(key)
    if cached is not None:
        ok, actual, reason = cached
        out.update({"ok": ok, "actual_version": actual, "reason": reason})
        return out
    path = shutil.which(bin_name)
    if not path: ok, actual, reason = False, None, "bin-not-found"
    else:
        actual = _probe_version(path)
        if _version_ok(actual, minimum): ok, reason = True, None
        else:
            ok, reason = False, "version-too-old"
    with _cache_lock: _cache[key] = (ok, actual, reason)
    out.update({"ok": ok, "actual_version": actual, "reason": reason})
    return out
def requirements_of(spec: dict[str, Any] | None) -> list[dict[str, Any]]:
    """从 engine spec 取出 requires 声明（规范化成 list[dict]）。"""
    spec = spec or {}; raw = spec.get("requires")
    if not raw: return []
    if isinstance(raw, str): raw = [raw]
    if not isinstance(raw, list): return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str) and item.strip(): out.append({"bin": item.strip()})
        elif isinstance(item, dict) and item.get("bin"): out.append(dict(item))
    return out
def requires_status(spec: dict[str, Any] | None) -> dict[str, Any]:
    """引擎依赖总览：缺失的必需项 + 全部检查明细。

    同一 spec 的多条 requires 并行探测：每条探测要起子进程等外部命令返回，
    318 引擎全量清单下串行等待随声明数线性叠加。结果顺序与原实现一致
    （按声明序回填），缓存语义不变。单条声明不走线程池，零额外开销。
    """
    reqs = requirements_of(spec)
    if not reqs: return {"requires": [], "missing_deps": [], "dep_ready": True, "dep_fixes": []}
    if len(reqs) == 1:
        checked = [check_requirement(reqs[0])]
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(len(reqs), 8)) as ex:
            checked = list(ex.map(check_requirement, reqs))
    missing = [c for c in checked if not c["ok"] and not c["optional"]]
    return {"requires": checked, "missing_deps": [{"bin": c["bin"], "reason": c["reason"], "fix": c["fix"]} for c in missing], "dep_ready": not missing, "dep_fixes": [c["fix"] or f"安装 {c['bin']} 并确保其在 PATH 上" for c in missing]}
def clear_cache() -> None:
    """清空探测缓存（测试与配置热更新用）。"""
    with _cache_lock: _cache.clear()
