#!/usr/bin/env python3
"""yaml_load.py — YAML 解析的唯一入口（决定用哪个 loader）。"""
from __future__ import annotations
from pathlib import Path
from typing import Any
__all__ = ["loads", "load", "safe_loader"]
def _yaml():
    import yaml  # type: ignore
    return yaml
def safe_loader() -> Any:
    """返回可用的安全 loader 类：优先 libyaml C 版，不可用回落纯 Python。"""
    yaml = _yaml(); return getattr(yaml, "CSafeLoader", None) or yaml.SafeLoader
def loads(text: str) -> Any:
    """解析 YAML 文本（安全 loader）。非 dict/list 的顶层结构按原样返回。"""
    yaml = _yaml(); return yaml.load(text, Loader=safe_loader())
def load(path: str | Path) -> Any:
    """读取并解析 YAML 文件（UTF-8）。"""
    text = Path(path).read_text(encoding="utf-8")
    try:
        return loads(text)
    except Exception:
        raise
