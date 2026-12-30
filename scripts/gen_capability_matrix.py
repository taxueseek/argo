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

_EFFECT_MEANING = {
    "pure": "本地计算，无外部效果（可并行、可缓存）",
    "read-net": "免费只读网络观测（幂等、可缓存、可并行）",
    "paid": "消耗配额/预算的只读观测（幂等、可并行，但计费）",
    "write-local": "写本地状态（note / ledger / archive）",
    "world": "不透明外部效果（recompute 执行、浏览器/CUA、登录态操作）",
}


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
    from effect_stamp import EFFECTS, effect_of
    from effect_policy import PRESETS
    by_effect: dict[str, list[str]] = {e: [] for e in EFFECTS}
    for name, s in specs.items():
        by_effect[effect_of(s)].append(name)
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
    L.append("## 四、效果戳（`effect`）")
    L.append("")
    L.append("每个引擎声明一个效果层（由 `type` + `cost_tier` 派生，不手工维护）；策略默认 `staged`：")
    L.append("")
    L.append("| 效果层 | 含义 | 引擎数 |")
    L.append("|---|---|---|")
    for e in EFFECTS:
        L.append(f"| `:{e}` | {_EFFECT_MEANING[e]} | {len(by_effect[e])} |")
    L.append("")
    L.append("非默认（非 `:read-net`）引擎清单：")
    L.append("")
    L.append("| 引擎 | 效果 | 说明 |")
    L.append("|---|---|---|")
    for e in EFFECTS:
        if e == "read-net":
            continue
        for name in sorted(by_effect[e]):
            desc = str(specs[name].get("desc") or "").replace("|", "／").strip() or "—"
            L.append(f"| `{name}` | `:{e}` | {desc} |")
    L.append("")
    L.append("策略预设（`effect_policy.PRESETS`，default-deny / fail-closed；`ARGO_EFFECT_PRESET` 切换）：")
    L.append("")
    L.append("| 预设 | 允许的效果 |")
    L.append("|---|---|")
    for preset, allowed in PRESETS.items():
        L.append(f"| `{preset}` | {', '.join('`:' + e + '`' for e in EFFECTS if e in allowed)} |")
    L.append("")
    from query_operators import OPERATOR_KINDS, OPERATOR_PUSHDOWN
    L.append("## 五、查询操作符下推矩阵（派生自 `query_operators.OPERATOR_PUSHDOWN`）")
    L.append("")
    L.append("查询里的操作符（`site:` / `-site:` / `-词` / `lang:` / `after:` / `before:` / `country:`）由")
    L.append("`scripts/query_operators.py` 在入口解析并结构化，再按引擎编译成原生请求参数；下表由")
    L.append("`OPERATOR_PUSHDOWN` 派生，与 `compile_provider_params` 的实际产出双向对拍")
    L.append("（`tests/test_operator_contract.py`）。未列出的引擎一律只能全域召回 + 结果侧过滤；")
    L.append("结果里的 `operators.pushed_down` 记录本次真正原生收住约束的引擎。")
    L.append("")
    L.append("| 操作符种类 | 原生下推的引擎 |")
    L.append("|---|---|")
    for kind in OPERATOR_KINDS:
        names = sorted(n for n, kinds in OPERATOR_PUSHDOWN.items() if kind in kinds)
        L.append(f"| `{kind}` | {', '.join('`' + e + '`' for e in names) or '—'} |")
    L.append("")
    L.append(f"共 {len(OPERATOR_PUSHDOWN)} 个引擎声明了至少一类操作符原生下推。")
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
