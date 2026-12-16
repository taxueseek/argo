#!/usr/bin/env python3
"""dormant_ledger — 兼容再导出；位置性休眠台账真源已并入 capability_ledger。"""
from __future__ import annotations
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
from capability_ledger import (  # noqa: E402,F401
    DORMANT_ALLOWLIST,
    check_dormant_ledger,
    dormant_engines,
)
__all__ = ["DORMANT_ALLOWLIST", "dormant_engines", "check_dormant_ledger"]
