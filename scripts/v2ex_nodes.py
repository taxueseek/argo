#!/usr/bin/env python3
"""v2ex_nodes.py — V2EX 节点路由：把「全站热帖过滤」升级为「相关节点内检索」。"""
from __future__ import annotations
import json, re, threading, time
from pathlib import Path
from typing import Any
from cjk_tokens import cjk_term_grams
_CACHE_TTL = 24 * 3600          # 24h：节点表变化极慢
_CACHE_FILE = "v2ex_nodes_cache.json"
MIN_NODE_NAME_LEN = 3
DEFAULT_TOP_K = 3
MIN_NODE_TABLE_SIZE = 100
_lock = threading.Lock()
_mem_cache: dict[str, Any] = {}
def _cache_path() -> Path:
    try:
        import argo_paths
        return argo_paths.state_path(_CACHE_FILE)
    except Exception:
        return Path.home() / ".cache" / "unified-search" / _CACHE_FILE
def _load_cached_nodes() -> list[dict] | None:
    p = _cache_path()
    try:
        st = p.stat()
    except OSError:
        return None
    if time.time() - st.st_mtime > _CACHE_TTL: return None
    try:
        data = json.loads(p.read_text(encoding="utf-8")); nodes = data.get("nodes") if isinstance(data, dict) else None
        if isinstance(nodes, list) and nodes: return nodes
    except Exception:
        pass
    return None
def _save_nodes(nodes: list[dict]) -> None:
    if len(nodes) < MIN_NODE_TABLE_SIZE: return
    p = _cache_path()
    try:
        import argo_paths as _paths
        _paths.atomic_write_json(p, {"nodes": nodes}, indent=None)
    except Exception:
        pass  # 缓存是加速层，写失败不影响功能
def fetch_all_nodes(fetcher=None, engine: str = "v2ex", *, skip_cache: bool = False) -> list[dict]:
    """取全节点表（带 24h 本地缓存 + 进程内缓存；ARGO_NO_CACHE=1 / skip_cache=True 时跳过）。"""
    global _mem_cache
    from cache_guard import no_cache_enabled
    bypass = no_cache_enabled(skip_cache)
    if not bypass:
        with _lock:
            cached = _load_cached_nodes()
            if cached: return cached
            if _mem_cache.get("nodes"): return _mem_cache["nodes"]
    if fetcher is None:
        def fetcher(url):  # type: ignore
            from engines_base import _http_get_raw
            return _http_get_raw(url, {"Accept": "application/json"}, 10, engine=engine)
    try:
        raw = fetcher("https://www.v2ex.com/api/nodes/all.json")
        if not raw: return []
        data = json.loads(raw)
    except Exception:
        return []
    if not isinstance(data, list): return []
    nodes = [n for n in data if isinstance(n, dict) and n.get("name") and int(n.get("topics") or 0) > 0]
    if nodes and not bypass:
        _save_nodes(nodes)
        with _lock: _mem_cache["nodes"] = nodes
    return nodes
def _eligible(n: dict) -> bool: return len((n.get("name") or "")) >= MIN_NODE_NAME_LEN
def _tokenize(query: str) -> set[str]: toks = set(re.findall(r"[a-z0-9]+", (query or "").lower())); return {t for t in toks if len(t) >= MIN_NODE_NAME_LEN}
def _expand_synonyms(query: str) -> set[str]:
    out: set[str] = set()
    q = (query or "").lower()
    if not q: return out
    try:
        p = Path(__file__).resolve().parent.parent / "backends" / "query_synonyms_cn.json"
    except Exception:
        return out
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return out
    syn = data.get("synonyms") or {}
    for cn, eqs in syn.items():
        if cn and cn in q and isinstance(eqs, list):
            for e in eqs: out.update(re.findall(r"[a-z0-9]+", str(e).lower()))
    return {t for t in out if len(t) >= MIN_NODE_NAME_LEN}
def pick_nodes(query: str, *, top_k: int = DEFAULT_TOP_K, nodes: list[dict] | None = None, fetcher=None) -> dict[str, Any]:
    """查询 → 节点列表（三层递进）。"""
    nodes = nodes if nodes is not None else fetch_all_nodes(fetcher=fetcher)
    if not nodes: return {"nodes": [], "confidence": 0.0, "layer": "none", "scores": {}}
    q = (query or "").lower(); terms = _tokenize(q)
    hits: dict[str, float] = {}
    for n in nodes:
        if not _eligible(n): continue
        name = (n.get("name") or "").lower()
        if name in terms: hits[name] = 10.0 + min(int(n.get("topics") or 0) / 100000, 1.0)
    if hits:
        ranked = sorted(hits.items(), key=lambda x: -x[1])
        return {"nodes": [n for n, _ in ranked[:top_k]], "confidence": 1.0, "layer": "exact", "scores": dict(ranked[:top_k])}
    expanded = terms | _expand_synonyms(q)
    if expanded != terms:
        for n in nodes:
            if not _eligible(n): continue
            name = (n.get("name") or "").lower()
            if name in expanded: hits[name] = 8.0 + min(int(n.get("topics") or 0) / 100000, 1.0)
        if hits:
            ranked = sorted(hits.items(), key=lambda x: -x[1])
            return {"nodes": [n for n, _ in ranked[:top_k]], "confidence": 0.8, "layer": "synonym", "scores": dict(ranked[:top_k])}
    cjk_terms = set(cjk_term_grams(q))
    if cjk_terms:
        for n in nodes:
            if not _eligible(n): continue
            name = (n.get("name") or "").lower(); blob = f"{n.get('title') or ''} {n.get('header') or ''}"; hit = sum(1 for t in cjk_terms if t in blob)
            if hit: hits[name] = float(hit) * 2.0 + min(int(n.get("topics") or 0) / 100000, 1.0)
        if hits:
            ranked = sorted(hits.items(), key=lambda x: -x[1])
            return {"nodes": [n for n, _ in ranked[:top_k]], "confidence": 0.7, "layer": "cn_title", "scores": dict(ranked[:top_k])}
    probe = {t for t in (terms | _expand_synonyms(q)) if len(t) >= 4}
    if probe:
        for n in nodes:
            if not _eligible(n): continue
            header = (n.get("header") or "").lower(); title = (n.get("title") or "").lower(); blob = f"{header} {title}"; hit = sum(1 for t in probe if t in blob)
            if hit: name = (n.get("name") or "").lower(); hits[name] = float(hit) + min(int(n.get("topics") or 0) / 100000, 1.0)
        if hits:
            ranked = sorted(hits.items(), key=lambda x: -x[1])
            return {"nodes": [n for n, _ in ranked[:top_k]], "confidence": 0.5, "layer": "header", "scores": dict(ranked[:top_k])}
    return {"nodes": [], "confidence": 0.0, "layer": "none", "scores": {}}
def clear_cache() -> None:
    """清空内存与磁盘节点缓存（测试与强制刷新用）。"""
    with _lock: _mem_cache.clear()
    try:
        _cache_path().unlink(missing_ok=True)
    except Exception:
        pass
