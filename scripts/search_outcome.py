#!/usr/bin/env python3
"""search_outcome.py — 引擎输出与搜索交付的边界契约。

引擎历史上把失败写成 ``[{"error": ...}]``，与真实结果共用同一个列表。
该约定迫使每个消费者再次过滤错误，漏一处就会把失败当成搜索结果交付。
本模块把边界收敛为 ``items / errors / warnings`` 三部分，并提供运行时校验。
"""
from __future__ import annotations

from typing import Any, TypedDict


class SearchOutcome(TypedDict):
    items: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    warnings: list[str]


def normalize_engine_rows(engine: str, rows: Any) -> SearchOutcome:
    """把引擎原始行归一为结果、错误与告警分离的契约。"""
    if not isinstance(rows, list):
        raise TypeError(f"engine {engine!r} output must be a list")
    items: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warnings: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError(f"engine {engine!r} output row must be a dict")
        if "error" in row:
            error = str(row.get("error") or "").strip()
            if not error:
                raise ValueError(f"engine {engine!r} returned an empty error row")
            item: dict[str, Any] = {"engine": engine, "error": error}
            if row.get("source"):
                item["source"] = str(row["source"])
            errors.append(item)
            continue
        item = dict(row)
        item.setdefault("_engine", engine)
        items.append(item)
    return {"items": items, "errors": errors, "warnings": warnings}


def validate_search_outcome(outcome: Any) -> None:
    """校验交付契约，发现错误混入结果时立即失败。"""
    if not isinstance(outcome, dict):
        raise TypeError("search outcome must be a dict")
    for key in ("items", "errors", "warnings"):
        if key not in outcome:
            raise ValueError(f"search outcome missing {key!r}")
        if not isinstance(outcome[key], list):
            raise TypeError(f"search outcome {key!r} must be a list")
    for index, item in enumerate(outcome["items"]):
        if not isinstance(item, dict):
            raise TypeError(f"items[{index}] must be a dict")
        if "error" in item:
            raise ValueError(f"items[{index}] contains error; errors must be separated")
    for index, error in enumerate(outcome["errors"]):
        if not isinstance(error, dict):
            raise TypeError(f"errors[{index}] must be a dict")
        if not error.get("engine") or not error.get("error"):
            raise ValueError(f"errors[{index}] requires engine and error")
