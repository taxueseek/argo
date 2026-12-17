# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""argo_rank — Zero-dependency multi-source IR, ranking, selection, and verification algorithms."""
from __future__ import annotations

import importlib
from typing import Any

__version__ = "0.2.0"

_SUBMODULES = frozenset({"primitives", "select", "rank", "verify", "local"})

__all__ = [
    "__version__",
    "primitives",
    "select",
    "rank",
    "verify",
    "local",
]


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
