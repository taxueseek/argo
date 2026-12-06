#!/usr/bin/env python3
"""search_types.py — 统一类型系统（轻量记录 + 零依赖 dataclass 替代）。"""
from __future__ import annotations
import sys
from enum import Enum
from typing import Any
class _FieldMeta:
    """`__dataclass_fields__` 的兼容描述子。"""
    __slots__ = ("name", "init")
    def __init__(self, name: str) -> None: self.name = name; self.init = True
    @property
    def _field_type(self) -> Any: dc = sys.modules.get("dataclasses"); return getattr(dc, "_FIELD", None) if dc is not None else None
class _SlotField:
    __slots__ = ("factory",)
    def __init__(self, default_factory: Any) -> None: self.factory = default_factory
def slot_field(*, default_factory: Any) -> Any:
    """零依赖 field(default_factory=...) 替代。"""
    return _SlotField(default_factory)
def _class_annotations(cls: Any) -> dict: return getattr(cls, "__annotations__", None) or {}
def slot_record(_cls: Any = None, *, frozen: bool = False) -> Any:
    """零依赖 @dataclass 替代（省去 import dataclasses→inspect→tokenize→dis ~8ms）。"""
    def _wrap(cls: Any) -> Any:
        ann = list(_class_annotations(cls).keys())
        defaults = {k: cls.__dict__[k] for k in ann if k in cls.__dict__}
        def __init__(self: Any, *args: Any, **kwargs: Any) -> None:
            if len(args) > len(ann): raise TypeError(f"{cls.__name__}.__init__() takes {len(ann)} positional arguments but {len(args)} were given")
            for i, val in enumerate(args): object.__setattr__(self, ann[i], val)
            for k in ann[len(args):]:
                if k in kwargs: val = kwargs.pop(k)
                elif k in defaults: d = defaults[k]; val = d.factory() if isinstance(d, _SlotField) else d
                else:
                    raise TypeError(f"{cls.__name__}.__init__() missing required argument: {k!r}")
                object.__setattr__(self, k, val)
            if kwargs: bad = next(iter(kwargs)); raise TypeError(f"{cls.__name__}.__init__() got an unexpected keyword argument {bad!r}")
        cls._slot_fields = tuple(ann)
        cls.__dataclass_fields__ = {k: _FieldMeta(k) for k in ann}
        cls.__init__ = __init__
        if frozen:
            def __setattr__(self: Any, name: str, value: Any) -> None: raise AttributeError(f"cannot assign to field {name!r}")
            cls.__setattr__ = __setattr__
        return cls
    return _wrap if _cls is None else _wrap(_cls)
def slot_replace(obj: Any, **changes: Any) -> Any:
    """零依赖 replace(obj, **changes) 替代。"""
    kw = {k: getattr(obj, k) for k in obj._slot_fields}
    kw.update(changes); return type(obj)(**kw)
class Stage(str, Enum):
    """进度回调的阶段名（on_progress 契约）。"""
    START = "start"; CACHE_HIT = "cache_hit"; ROUTING = "routing"; SEARCHING = "searching"; MERGING = "merging"; DONE = "done"; ERROR = "error"
