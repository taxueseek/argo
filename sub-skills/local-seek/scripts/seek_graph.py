#!/usr/bin/env python3
"""seek_graph.py — 委托 packages/argo-rank 纯算子真源的局部符号引用图 PageRank 排序。"""
from __future__ import annotations

import sys
from pathlib import Path

_ARGO_RANK_SRC = Path(__file__).resolve().parents[3] / "packages" / "argo-rank" / "src"
if _ARGO_RANK_SRC.is_dir() and str(_ARGO_RANK_SRC) not in sys.path:
    sys.path.insert(0, str(_ARGO_RANK_SRC))

from argo_rank.local.graph import (  # noqa: E402, F401
    extract_symbols_from_text,
    rank_files_by_pagerank,
)

__all__ = ["extract_symbols_from_text", "rank_files_by_pagerank"]
