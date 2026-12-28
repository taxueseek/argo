#!/usr/bin/env python3
"""engine_capabilities.py — 引擎跨层能力声明（输入类型 / 时间点检索）与显式校验。

能力只认引擎声明，不靠调用方猜：
- ``input_kinds``：引擎接受什么查询输入；缺省 ``["text"]``。
- ``supports_as_of`` / ``requires_as_of``：是否接受、是否必须携带 ``--as-of``。

CLI 与 MCP 共用 ``validate_request``：不支持的能力直接报错，不静默忽略。
"""
from __future__ import annotations
from typing import Any

from effect_stamp import effect_of

DEFAULT_INPUT_KINDS: tuple[str, ...] = ("text",)
VALID_INPUT_KINDS: frozenset[str] = frozenset({"text", "image_url", "image_local"})
REVERSE_IMAGE_ENGINES: frozenset[str] = frozenset({
    "saucenao", "animetrace", "google_lens", "tracemoe",
    "byted_global_visual", "deepseek_visual",
})


def input_kinds(spec: dict[str, Any] | None) -> list[str]:
    """引擎声明的输入类型；未声明按纯文本查询处理。"""
    raw = (spec or {}).get("input_kinds")
    if isinstance(raw, str) and raw.strip():
        raw = [p.strip() for p in raw.split(",") if p.strip()]
    if isinstance(raw, (list, tuple)):
        out = [str(x).strip() for x in raw if str(x).strip()]
        if out:
            return out
    return list(DEFAULT_INPUT_KINDS)


def supports_as_of(spec: dict[str, Any] | None) -> bool:
    return bool((spec or {}).get("supports_as_of"))


def requires_as_of(spec: dict[str, Any] | None) -> bool:
    return bool((spec or {}).get("requires_as_of"))


def capability_fields(spec: dict[str, Any] | None) -> dict[str, Any]:
    """对外自描述的跨层能力字段（list-engines --detail / 能力矩阵共用）。"""
    return {
        "input_kinds": input_kinds(spec),
        "supports_as_of": supports_as_of(spec),
        "requires_as_of": requires_as_of(spec),
        "effect": effect_of(spec),
    }


def _engine_names(engine_arg: str | None) -> list[str]:
    if not engine_arg:
        return []
    names = [p.strip() for p in str(engine_arg).split(",") if p.strip()]
    if len(names) == 1 and names[0] in ("auto", "none"):
        return []
    return names


def _load_specs() -> dict[str, dict[str, Any]]:
    from config import get_engines, load_config
    return {k: v for k, v in (get_engines(load_config(), routable_only=False) or {}).items()
            if isinstance(v, dict)}


def validate_request(engine_arg: str | None, as_of: str | None, *,
                     specs: dict[str, dict[str, Any]] | None = None,
                     local_first: bool = False, video_only: bool = False) -> str | None:
    """校验 as_of 与显式引擎能力是否匹配；返回错误文本，合法返回 None。"""
    names = _engine_names(engine_arg)
    if as_of:
        if local_first or video_only:
            return "--as-of 不支持与 --local-first / --video 同时使用"
        if not names:
            supported = []
            for n, s in (specs if specs is not None else _load_specs()).items():
                if supports_as_of(s):
                    supported.append(n)
            hint = "、".join(sorted(supported)) or "（当前离线配置没有声明该能力的引擎）"
            return f"--as-of 需要显式指定支持时间点检索的引擎（如 --engine {sorted(supported)[0] if supported else 'epochal_time_portal'}）；" \
                   f"不会自动混入实时引擎。支持 as_of 的引擎：{hint}"
        cfg = specs if specs is not None else _load_specs()
        unsupported = [n for n in names if not supports_as_of(cfg.get(n) or {})]
        if unsupported:
            supported = sorted(n for n, s in cfg.items() if supports_as_of(s))
            hint = "、".join(supported) or "无"
            return f"引擎 {', '.join(unsupported)} 不支持 --as-of；支持 as_of 的引擎：{hint}（请显式 --engine <名>）"
    else:
        if names:
            cfg = specs if specs is not None else _load_specs()
            missing = [n for n in names if requires_as_of(cfg.get(n) or {})]
            if missing:
                return (f"引擎 {', '.join(missing)} 需要 --as-of（过去时间点的 RFC 3339 / ISO 8601，"
                        f"如 2026-03-01T00:00:00Z）")
    return None
