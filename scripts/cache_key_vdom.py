"""cache_key_vdom — 缓存键里的「引擎级垂直域」维度。"""
from __future__ import annotations
import os
import time
from typing import Any
_VDOM_TAGS: tuple[tuple[str, str], ...] = (("engine_domain", "ed"), ("engine_sub_domain", "esd"))
def cache_key_vdom(vdom: dict[str, Any] | None) -> list[tuple[str, str]]:
    """把垂直域 kwargs 摊成 `[(短名, 值)]`，供缓存键拼装使用。"""
    if not vdom: return []
    out: list[tuple[str, str]] = []
    for name, tag in _VDOM_TAGS:
        val = vdom.get(name)
        if isinstance(val, str) and val: out.append((tag, val))
    return out
POLICY_STAMP_FILES: tuple[str, ...] = ("config.yaml", "scripts/route.py", "scripts/route_combo.py", "scripts/route_policy.py", "scripts/engine_families.py")
_DEFAULT_POLICY_STAMP_FILES = POLICY_STAMP_FILES
_POLICY_STAMP_ENVS: tuple[str, ...] = ("ARGO_RELEVANCE_BM25", "ARGO_PAID_SEARCH", "ARGO_PAID_HEDGE_DEFER", "ARGO_GENERAL_FALLBACK_LEAD", "ARGO_GENERAL_FALLBACK_LEGACY", "ARGO_GENERAL_FALLBACK_STATIC")
_DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STAMP_TTL_S = 1.0
_stamp_memo: dict[tuple[str, tuple[str, ...]], tuple[float, str]] = {}

def clear_policy_stamp_cache() -> None:
    """清空策略指纹内存缓存（供测试或配置热更新调用）。"""
    _stamp_memo.clear()

def combo_policy_stamp(root: str | None = None) -> str:
    """策略内容指纹（12 位 sha256）；取不到任何文件时返回空串=不加该维度。"""
    base = root or _DEFAULT_ROOT
    env_sig = tuple(os.environ.get(k, "") for k in _POLICY_STAMP_ENVS)
    use_ttl = root is None and POLICY_STAMP_FILES is _DEFAULT_POLICY_STAMP_FILES
    if use_ttl:
        now = time.monotonic()
        cached = _stamp_memo.get((base, env_sig))
        if cached is not None and (now - cached[0]) < _STAMP_TTL_S:
            return cached[1]
    import hashlib
    h = hashlib.sha256(); hit = False
    for rel in POLICY_STAMP_FILES:
        p = os.path.join(base, rel)
        try:
            st = os.stat(p)
            with open(p, "rb") as f:
                h.update(f"{rel}:{st.st_mtime_ns}\0".encode("utf-8"))
                h.update(f.read()); h.update(b"\0")
            hit = True
        except OSError:
            continue
    specs_dir = os.path.join(base, "engines", "specs")
    try:
        for name in sorted(os.listdir(specs_dir)):
            if not name.endswith(".yaml"): continue
            p = os.path.join(specs_dir, name)
            try:
                st = os.stat(p)
                h.update(f"spec:{name}:{st.st_size}:{st.st_mtime_ns}\0".encode("utf-8"))
                hit = True
            except OSError:
                continue
    except OSError:
        pass
    digest = ""
    if hit:
        for k, v in zip(_POLICY_STAMP_ENVS, env_sig):
            if v: h.update(f"{k}={v}\0".encode("utf-8"))
        digest = h.hexdigest()[:12]
    if use_ttl:
        if len(_stamp_memo) > 64:
            _stamp_memo.clear()
        _stamp_memo[(base, env_sig)] = (time.monotonic(), digest)
    return digest
