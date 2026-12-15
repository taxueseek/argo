#!/usr/bin/env python3
"""source_independence.py — Wide Research 来源独立性审计（桥接自 argo_rank.verify）。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _argo_rank_bridge  # noqa: E402, F401
from argo_rank.verify.independence import (  # noqa: E402
    EXACT_MIN_LENGTH,
    MIN_TEXT_LENGTH,
    SIMILARITY_THRESHOLD,
    WIRE_THRESHOLD,
    _has_wire_signal,
    cluster_sources,
)
from cli_io import dumps  # noqa: E402


def _load_sources(raw: str) -> list[dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return []
    value = json.loads(text)
    if isinstance(value, dict):
        value = value.get("sources") or []
    if not isinstance(value, list):
        raise ValueError("sources 须为 JSON 数组")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sources", default="", help="来源 JSON 数组（含 key/url/claim/excerpt）")
    args = parser.parse_args(argv)
    try:
        sources = _load_sources(args.sources)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"source_independence: 输入不合法: {exc}", file=sys.stderr)
        return 2
    print(dumps(cluster_sources(sources)))
    return 0


__all__ = [
    "MIN_TEXT_LENGTH",
    "EXACT_MIN_LENGTH",
    "SIMILARITY_THRESHOLD",
    "WIRE_THRESHOLD",
    "cluster_sources",
    "main",
]

if __name__ == "__main__":
    raise SystemExit(main())
