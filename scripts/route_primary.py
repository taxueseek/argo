#!/usr/bin/env python3
"""route_primary.py — primary 可执行性顺位与域否决查询。"""
from __future__ import annotations
from typing import Any
from config import get_engines
from route_combo import is_engine_routable
def promote_executable_primary(combo: list[str], specs: dict | None = None, enabled: set[str] | None = None) -> tuple[list[str], str | None]:
    """把 primary 顺位到第一个「路由与执行都判可用」的引擎。"""
    if not combo: return combo, None
    if specs is None:
        try:
            specs = get_engines()
        except Exception:
            specs = {}
    if is_engine_routable(combo[0], enabled=enabled, specs=specs): return combo, None
    for cand in combo[1:]:
        if is_engine_routable(cand, enabled=enabled, specs=specs): rest = [e for e in combo if e != cand]; return [cand] + rest, combo[0]
    return combo, None
def domain_vetoed_engines(query: str, domains: list[dict[str, Any]] | None = None) -> set[str]:
    """被域规则显式否决的引擎集合（供 TF-IDF 注入层不再复活）。"""
    if domains is None:
        from route_domains import get_domains as _gd, _get_compiled_domains, \
            _ensure_domain_compiled
        domains = _gd()
    else:
        from route_domains import _get_compiled_domains, _ensure_domain_compiled
    compiled = _get_compiled_domains(domains)
    vetoed: set[str] = set()
    for domain in compiled:
        for match_re, unless_re in _ensure_domain_compiled(domain):
            if unless_re is not None and unless_re.search(query):
                if match_re.search(query): vetoed.update(domain.get("engines_combo") or []); vetoed.update([domain["primary"]] if domain.get("primary") else [])
                break
    return vetoed
def vetoes_apply(query: str, domains: list[dict[str, Any]] | None = None, hard_domain: bool = False) -> bool:
    """本次路由是否处在「域规则已否决」状态。"""
    if hard_domain: return False
    return bool(domain_vetoed_engines(query, domains))
