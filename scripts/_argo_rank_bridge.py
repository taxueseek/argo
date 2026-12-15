#!/usr/bin/env python3
"""_argo_rank_bridge.py — 将仓内 packages/argo-rank/src 注入 sys.path（未 pip install -e 时亦可零配置导入）。"""
from __future__ import annotations

import sys
from pathlib import Path

_ARGO_RANK_SRC = Path(__file__).resolve().parent.parent / "packages" / "argo-rank" / "src"


def ensure_argo_rank_path() -> None:
    """Ensure local monorepo `packages/argo-rank/src` is importable."""
    src_str = str(_ARGO_RANK_SRC)
    if _ARGO_RANK_SRC.is_dir() and src_str not in sys.path:
        sys.path.insert(0, src_str)


ensure_argo_rank_path()
