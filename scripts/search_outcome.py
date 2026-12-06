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


def make_error_outcome(
    engine: str,
    error: str,
    *,
    source: str | None = None,
    warnings: list[str] | None = None,
) -> SearchOutcome:
    """构造结构化错误结果，替代历史 ``[{"error": ...}]`` 反模式。"""
    msg = str(error or "").strip()
    if not msg:
        raise ValueError(f"engine {engine!r} error message must be non-empty")
    entry: dict[str, Any] = {"engine": engine, "error": msg}
    if source:
        entry["source"] = str(source)
    return {"items": [], "errors": [entry], "warnings": list(warnings or [])}


def is_search_outcome(obj: Any) -> bool:
    """判断对象是否已符合 SearchOutcome 结构。"""
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("items"), list)
        and isinstance(obj.get("errors"), list)
        and isinstance(obj.get("warnings"), list)
    )


def normalize_engine_rows(engine: str, rows: Any) -> SearchOutcome:
    """把引擎原始行（或已是 SearchOutcome 的结构化返回值）归一为结果、错误与告警分离的契约。"""
    if is_search_outcome(rows):
        items: list[dict[str, Any]] = []
        for row in rows["items"]:
            if not isinstance(row, dict):
                raise TypeError(f"engine {engine!r} outcome item must be a dict")
            item = dict(row)
            item.setdefault("_engine", engine)
            items.append(item)
        errors: list[dict[str, Any]] = []
        for err in rows["errors"]:
            if not isinstance(err, dict):
                raise TypeError(f"engine {engine!r} outcome error must be a dict")
            msg = str(err.get("error") or "").strip()
            if not msg:
                raise ValueError(f"engine {engine!r} returned an empty error entry")
            entry: dict[str, Any] = {"engine": str(err.get("engine") or engine), "error": msg}
            if err.get("source"):
                entry["source"] = str(err["source"])
            errors.append(entry)
        return {
            "items": items,
            "errors": errors,
            "warnings": [str(w) for w in rows["warnings"]],
        }
    if not isinstance(rows, list):
        raise TypeError(f"engine {engine!r} output must be a list or SearchOutcome")
    items = []
    errors = []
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
