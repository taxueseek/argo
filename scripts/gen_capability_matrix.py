#!/usr/bin/env python3
"""gen_capability_matrix.py — 从引擎声明生成跨层能力支持矩阵（docs/ENGINE_CAPABILITIES.md）。

自明性要求：支持什么、输入什么、哪些引擎接受 --as-of、哪些停用及原因，
全部由 engines/specs 派生，不靠维护者记忆；过期会被测试拦下。
"""
from __future__ import annotations
import argparse
import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
DOC_PATH = SKILL_DIR / "docs" / "ENGINE_CAPABILITIES.md"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from argo_paths import atomic_write_text  # noqa: E402
from engine_capabilities import input_kinds, supports_as_of, requires_as_of  # noqa: E402


def _specs() -> dict[str, dict[str, Any]]:
    from config import load_config
    raw = load_config(include_local=False).get("engines") or {}
    return {k: v for k, v in raw.items() if isinstance(v, dict)}


def _env_label(spec: dict[str, Any]) -> str:
    req = spec.get("required_env") or []
    parts: list[str] = []
    for item in req:
        if isinstance(item, list):
            parts.append(" / ".join(str(x) for x in item if x))
        elif item:
            parts.append(str(item))
    return "；".join(parts) or "—"


def _status(spec: dict[str, Any]) -> str:
    if not spec.get("enabled", True):
        return "已停用"
    bits: list[str] = []
    if spec.get("required_env"):
        bits.append("需密钥")
    if spec.get("explicit_only"):
        bits.append("显式专用")
    return " + ".join(bits) if bits else "可直接用"


def render() -> str:
    specs = _specs()
    as_of_engines = sorted(n for n, s in specs.items() if supports_as_of(s))
    image_engines = sorted(n for n, s in specs.items() if any(k != "text" for k in input_kinds(s)))
    disabled = sorted(n for n, s in specs.items() if not s.get("enabled", True))
    L: list[str] = []
    L.append("# Argo 引擎能力支持矩阵（自动生成）")
    L.append("")
    L.append("> 本文件由 `scripts/gen_capability_matrix.py` 从 `engines/specs/*.yaml` 生成，**勿手改**。")
    L.append("> 改声明后重新生成：`python3 scripts/gen_capability_matrix.py`；过期会被 `tests/test_capability_matrix.py` 拦下。")
    L.append("")
    L.append("## 一、时间点检索（`--as-of`）")
    L.append("")
    L.append("默认所有引擎只接受文本查询、不支持 `--as-of`；传入 `--as-of` 时必须显式指定下表中的引擎，")
    L.append("其它引擎会直接报错（不会静默忽略时间点）。")
    L.append("")
    L.append("| 引擎 | 支持 as_of | 必须带 as_of | 状态 | 需自备密钥 | 说明 |")
    L.append("|---|---|---|---|---|---|")
    for name in as_of_engines:
        s = specs[name]
        desc = str(s.get("desc") or "").replace("|", "／").strip() or "—"
        L.append(f"| `{name}` | 是 | {'是' if requires_as_of(s) else '否'} | {_status(s)} | {_env_label(s)} | {desc} |")
    if not as_of_engines:
        L.append("| — | — | — | — | — | 当前声明中没有支持 as_of 的引擎 |")
    L.append("")
    L.append(f"共 {len(as_of_engines)} 个引擎声明支持 `--as-of`。")
    L.append("")
    L.append("## 二、非纯文本输入（图片输入）")
    L.append("")
    L.append("未列出的引擎默认 `input_kinds = [text]`（query 为关键词）。")
    L.append("")
    L.append("| 引擎 | 输入类型 | 状态 | 需自备密钥 | 说明 |")
    L.append("|---|---|---|---|---|")
    for name in image_engines:
        s = specs[name]
        desc = str(s.get("desc") or "").replace("|", "／").strip() or "—"
        L.append(f"| `{name}` | {', '.join(input_kinds(s))} | {_status(s)} | {_env_label(s)} | {desc} |")
    if not image_engines:
        L.append("| — | — | — | — | 当前声明中没有非文本输入引擎 |")
    L.append("")
    L.append("## 三、停用引擎与原因")
    L.append("")
    L.append("| 引擎 | 原因 |")
    L.append("|---|---|")
    for name in disabled:
        reason = str(specs[name].get("disabled_reason") or "（未声明原因，门禁会拦）").replace("|", "／")
        L.append(f"| `{name}` | {reason} |")
    if not disabled:
        L.append("| — | 无 |")
    L.append("")
    L.append(f"统计：共 {len(specs)} 个引擎声明；支持 as_of {len(as_of_engines)} 个；非纯文本输入 {len(image_engines)} 个；停用 {len(disabled)} 个。")
    L.append("")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成引擎能力支持矩阵")
    ap.add_argument("--check", action="store_true", help="只校验文档是否过期")
    args = ap.parse_args()
    text = render()
    if args.check:
        if not DOC_PATH.exists():
            print(f"❌ 文档不存在：{DOC_PATH}", file=sys.stderr)
            return 1
        if DOC_PATH.read_text(encoding="utf-8") != text:
            print("❌ 能力支持矩阵已过期，重新生成：python3 scripts/gen_capability_matrix.py", file=sys.stderr)
            return 1
        print(f"✅ 能力支持矩阵与当前引擎声明一致（{len(_specs())} 个引擎）")
        return 0
    DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(DOC_PATH, text, mode=0o644)
    print(f"已生成 {DOC_PATH.relative_to(SKILL_DIR)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
