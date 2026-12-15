# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Zero-dependency symbol reference graph and PageRank core-definition ranking."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Sequence

__all__ = [
    "extract_symbols_from_text",
    "rank_files_by_pagerank",
]

_CACHE: dict[str, tuple[int, int, frozenset[str], frozenset[str]]] = {}
_CACHE_MAX = 512
_MAX_FILES = 60
_MAX_FILE_BYTES = 128 * 1024
_GENERIC_SYMS = frozenset({
    "main", "run", "get", "set", "init", "test", "setup", "teardown",
    "load", "save", "read", "write", "parse", "format", "check", "build",
    "create", "update", "delete", "list", "str", "int", "dict", "len",
})
_JS_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function|class|interface|type|enum|const)\s+([A-Za-z_]\w{2,})",
    re.M,
)
_GO_DEF_RE = re.compile(r"^\s*(?:func|type)\s+([A-Za-z_]\w{2,})", re.M)
_RS_DEF_RE = re.compile(
    r"^\s*(?:pub\s+)?(?:fn|struct|enum|trait|type)\s+([A-Za-z_]\w{2,})",
    re.M,
)
_PY_DEF_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w{2,})", re.M)
_IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")


def extract_symbols_from_text(text: str, ext: str) -> tuple[frozenset[str], frozenset[str]]:
    """Extract (defined_symbols, referenced_symbols) for Python/JS/TS/Go/Rust source text."""
    ext = ext.lower()
    if ext in (".py", ".pyi"):
        defs = {m.group(1).lower() for m in _PY_DEF_RE.finditer(text)}
    elif ext in (".js", ".jsx", ".ts", ".tsx"):
        defs = {m.group(1).lower() for m in _JS_DEF_RE.finditer(text)}
    elif ext == ".go":
        defs = {m.group(1).lower() for m in _GO_DEF_RE.finditer(text)}
    elif ext == ".rs":
        defs = {m.group(1).lower() for m in _RS_DEF_RE.finditer(text)}
    else:
        return frozenset(), frozenset()
    defs -= _GENERIC_SYMS
    refs = {m.group(0).lower() for m in _IDENT_RE.finditer(text)} - _GENERIC_SYMS
    return frozenset(defs), frozenset(refs - defs)


def _extract_file_symbols(fp: str) -> tuple[frozenset[str], frozenset[str]]:
    try:
        st = os.stat(fp)
    except OSError:
        return frozenset(), frozenset()
    if st.st_size == 0 or st.st_size > _MAX_FILE_BYTES:
        return frozenset(), frozenset()
    cached = _CACHE.get(fp)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2], cached[3]
    ext = os.path.splitext(fp)[1].lower()
    if ext not in (".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs"):
        return frozenset(), frozenset()
    try:
        text = Path(fp).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return frozenset(), frozenset()
    defs, refs = extract_symbols_from_text(text, ext)
    stem = Path(fp).stem.lower()
    if len(stem) >= 3 and stem not in _GENERIC_SYMS and not stem.startswith("test_"):
        defs = defs | {stem}
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[fp] = (st.st_mtime_ns, st.st_size, defs, refs)
    return defs, refs


def rank_files_by_pagerank(
    file_paths: Sequence[str],
    *,
    damping: float = 0.85,
    iterations: int = 15,
    max_files: int = _MAX_FILES,
) -> dict[str, float]:
    """Build a local symbol-reference graph over candidate files and compute normalized PageRank in [0, 1]."""
    unique: list[str] = []
    seen: set[str] = set()
    for fp in file_paths:
        if fp not in seen:
            seen.add(fp)
            unique.append(fp)
            if len(unique) >= max_files:
                break
    n = len(unique)
    if n < 2:
        return {fp: 0.0 for fp in unique}
    defs_map: dict[str, frozenset[str]] = {}
    refs_map: dict[str, frozenset[str]] = {}
    sym_owners: dict[str, list[str]] = {}
    for fp in unique:
        d, r = _extract_file_symbols(fp)
        defs_map[fp] = d
        refs_map[fp] = r
        for sym in d:
            sym_owners.setdefault(sym, []).append(fp)
    out_edges: dict[str, list[str]] = {fp: [] for fp in unique}
    has_any_edge = False
    for fp in unique:
        targets: set[str] = set()
        for sym in refs_map[fp]:
            owners = sym_owners.get(sym)
            if not owners or len(owners) > 4:
                continue
            for owner in owners:
                if owner != fp:
                    targets.add(owner)
        if targets:
            out_edges[fp] = sorted(targets)
            has_any_edge = True
    if not has_any_edge:
        return {fp: 0.0 for fp in unique}
    pr = {fp: 1.0 / n for fp in unique}
    base = (1.0 - damping) / n
    for _ in range(iterations):
        nxt = {fp: base for fp in unique}
        dangling_sum = sum(pr[fp] for fp in unique if not out_edges[fp])
        dangling_share = damping * dangling_sum / n
        for fp in unique:
            nxt[fp] += dangling_share
        for src in unique:
            outs = out_edges[src]
            if outs:
                share = damping * pr[src] / len(outs)
                for dst in outs:
                    nxt[dst] += share
        pr = nxt
    mx = max(pr.values()) or 1.0
    mn = min(pr.values())
    span = mx - mn
    if span <= 1e-12:
        return {fp: 0.0 for fp in unique}
    return {fp: (v - mn) / span for fp, v in pr.items()}
