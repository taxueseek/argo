#!/usr/bin/env python3
"""route_cache.py — 路由决策的跨进程缓存（存储层）。"""
from __future__ import annotations
import os, time
from typing import Any
_ROUTE_CACHE_SCHEMA = 1
_ROUTE_CACHE_TTL_S = 3600.0
_ROUTE_CACHE_MAX_ENTRIES = 200
_ROUTE_CACHE_MAX_BYTES = 409_600
_READ_MEMO: tuple[tuple[int, int], dict[str, Any]] | None = None
_CODE_STAMP_MEMO: tuple[float, str] | None = None
_CODE_STAMP_TTL_S = 5.0
_ROUTE_CODE_FILES: tuple[str, ...] = (
    "route.py", "route_cache.py", "route_combo.py", "route_domains.py",
    "route_features.py", "route_lang.py", "route_policy.py", "route_primary.py",
    "router_select.py", "paid_policy.py", "tfidf_router.py", "engine_policy.py",
    "semantic_classifier.py", "local_intent.py", "query_understanding.py",
    "macro_countries.py", "academic_pipeline.py",
    "config.py", "quota.py", "budget.py", "circuit_breaker.py", "source_lifecycle.py",
)
def _code_stamp() -> str:
    """源码指纹。路由决策的输入除了配置和查询，还有代码本身；缺了它，改完路由后
    旧决策最长还会被取用一小时（2026-12-12「上海 美食」实测）。"""
    global _CODE_STAMP_MEMO
    now = time.monotonic()
    if _CODE_STAMP_MEMO is not None and now - _CODE_STAMP_MEMO[0] < _CODE_STAMP_TTL_S: return _CODE_STAMP_MEMO[1]
    import hashlib
    base_dir = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha1()
    for name in _ROUTE_CODE_FILES:
        try:
            st = os.stat(os.path.join(base_dir, name))
        except OSError:
            continue
        h.update(f"{name}:{st.st_mtime_ns}:{st.st_size}\n".encode("utf-8"))
    _CODE_STAMP_MEMO = (now, h.hexdigest()[:12]); return _CODE_STAMP_MEMO[1]
def _route_cache_enabled() -> bool:
    try:
        from engine_env import env_flag
        return env_flag("ARGO_ROUTE_CACHE", default=True)
    except Exception:
        return True
def _route_cache_file():
    import argo_paths
    return argo_paths.state_path("route-cache.json")
def _route_state_fingerprint() -> str:
    try:
        from config import config_stamp
        parts = [f"cfg={config_stamp():.0f}"]
        try:
            from config import CONFIG_PATH
            from config_cache import _config_content_digest
            _dg = _config_content_digest(CONFIG_PATH.stat())
            if _dg: parts.append("cfgd=" + _dg)
        except Exception:
            pass
    except Exception:
        return ""
    try:
        from circuit_breaker import get_breaker
        parts.append("cb=" + ",".join(sorted(get_breaker().auto_disabled())))
    except Exception:
        return ""
    try:
        from source_lifecycle import quarantined_engines
        parts.append("q=" + ",".join(sorted(quarantined_engines())))
    except Exception:
        return ""
    try:
        from engine_env import get_env as _get_env
    except Exception:
        _get_env = lambda k, d="": os.environ.get(k, d)  # noqa: E731
    parts.append("lead=" + (_get_env("ARGO_GENERAL_FALLBACK_LEAD") or "")); parts.append("hedge_defer=" + (_get_env("ARGO_PAID_HEDGE_DEFER") or "")); parts.append("paid=" + (_get_env("ARGO_PAID_SEARCH") or ""))
    parts.append("router_v2=" + (_get_env("ARGO_ROUTER_V2") or "")); parts.append("select_ucb=" + (_get_env("ARGO_SELECT_UCB") or ""))
    parts.append("pattern_seeds=" + (_get_env("ARGO_PATTERN_SEEDS") or "")); parts.append("enable=" + (_get_env("ARGO_ENABLE_ENGINES") or "")); parts.append("disable=" + (_get_env("ARGO_DISABLE_ENGINES") or ""))
    try:
        from budget import budget_signature
        parts.append(f"bgt={budget_signature()!r}")
    except Exception:
        pass
    parts.append("code=" + _code_stamp())
    return "|".join(parts)
def _route_cache_key(query: str, engine_override: str, mode: str, depth: str, context: str, engines_boost: list[str] | None, fingerprint: str) -> str | None:
    """路由缓存键；指纹为空（状态读取失败）时返回 None，调用方必须跳过缓存。

    自明性：_route_state_fingerprint 三处失败均返回空串。空指纹若进入键，
    不同熔断/隔离状态会在失败窗口塌缩为同一缓存桶，决策最长被陈旧复用一小时
    （TTL 见 _ROUTE_CACHE_TTL_S）。主调用方 route_query_cached 在查键前已旁路，
    本函数再设防线，使任何新调用方漏判空指纹也不会静默写坏键。
    """
    if not fingerprint: return None
    import hashlib, json
    raw = json.dumps({"v": _ROUTE_CACHE_SCHEMA, "q": " ".join(str(query or "").split()), "eo": engine_override or "auto", "mode": mode, "depth": depth, "context": context, "boost": [str(b) for b in (engines_boost or [])], "fp": fingerprint}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
def _extract_entries(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("schema") != _ROUTE_CACHE_SCHEMA: return {}
    entries = payload.get("entries"); return entries if isinstance(entries, dict) else {}
def _route_cache_read() -> dict[str, Any]:
    import json
    global _READ_MEMO
    f = _route_cache_file()
    try:
        st = f.stat()
    except OSError:
        _READ_MEMO = None; return {}
    stamp = (st.st_mtime_ns, st.st_size)
    if _READ_MEMO is not None and _READ_MEMO[0] == stamp: return _READ_MEMO[1]
    try:
        entries = _extract_entries(json.loads(f.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}
    _READ_MEMO = (stamp, entries); return entries
def _route_cache_prune(entries: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    fresh = {k: v for k, v in entries.items() if isinstance(v, dict) and now - float(v.get("ts") or 0) <= _ROUTE_CACHE_TTL_S}
    if len(fresh) > _ROUTE_CACHE_MAX_ENTRIES:
        newest = sorted(fresh.items(), key=lambda kv: float(kv[1].get("ts") or 0), reverse=True)
        fresh = dict(newest[:_ROUTE_CACHE_MAX_ENTRIES])
    if not fresh:
        return fresh
    try:
        import json
        blob = json.dumps({"entries": fresh}, ensure_ascii=False).encode("utf-8")
        ordered_oldest = sorted(fresh, key=lambda k: float(fresh[k].get("ts") or 0))
        while blob and len(blob) > _ROUTE_CACHE_MAX_BYTES:
            excess = len(blob) - _ROUTE_CACHE_MAX_BYTES
            avg = len(blob) / max(len(fresh), 1)
            # 按平均条目体积一次裁掉足够多的最旧条目，避免每条序列化一次全表
            drop_n = max(1, min(len(fresh), int(excess // max(avg, 1.0)) + 1))
            for k in ordered_oldest[:drop_n]:
                fresh.pop(k, None)
            ordered_oldest = ordered_oldest[drop_n:]
            if not fresh:
                break
            blob = json.dumps({"entries": fresh}, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError):
        pass
    return fresh
def _route_cache_write(entries: dict[str, Any]) -> None:
    import argo_paths
    global _READ_MEMO
    try:
        argo_paths.atomic_write_json(_route_cache_file(), {"schema": _ROUTE_CACHE_SCHEMA, "entries": entries}, indent=None)
        _READ_MEMO = None
    except Exception:
        return
def _current_exhausted_set() -> set[str]:
    try:
        import quota
        return set(quota.get_quota_manager().remote_exhausted_marks())
    except Exception:
        return set()
def _route_cache_entry_valid(hit: Any, ttl_s: float = _ROUTE_CACHE_TTL_S) -> bool:
    if not (isinstance(hit, dict) and isinstance(hit.get("decision"), dict)): return False
    if time.time() - float(hit.get("ts") or 0) > ttl_s: return False
    cur_rex = _current_exhausted_set(); combo = set(hit["decision"].get("engines_combo") or ()); old_rex = set(hit.get("rex") or ()); return not (combo & cur_rex) and not (old_rex - cur_rex)
def _route_cache_pack_entry(decision: dict[str, Any]) -> dict[str, Any]: return {"ts": time.time(), "decision": decision, "rex": sorted(_current_exhausted_set())}
def invalidate_route_cache() -> bool:
    """删除磁盘上的路由决策缓存（测试隔离与显式失效用）。"""
    global _READ_MEMO
    _READ_MEMO = None
    try:
        _route_cache_file().unlink(); return True
    except OSError:
        return False
