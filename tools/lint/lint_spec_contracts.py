#!/usr/bin/env python3
"""lint_spec_contracts.py — 引擎规格契约 lint（声明层复发护栏）。

背景：声明式引擎规格与消费层之间隔了四层契约（spec.search_args → CLI 实参
→ 解析格式 → output_map/envelope 键），历史上反复出的事故都卡在「层与层
之间没有机器校验」：
  - 2026-10-27 bilibili.search_args 少传 --json，social_meta 在 JSON 解析前
    就不存在，三层各错一点（video P0）
  - 2026-11-03 xhs CLI 未下发 --json，_parse_xhs_output 的 json.loads 失败
    静默返回空列表（issue #36）
本 lint 不做运行时校验（那是引擎与用例的职责），只在声明层钉不变式，让同
类规格在提交前被拦下。只读 YAML、零运行时导入，供门禁与
tests/test_spec_contracts.py 调用。

不变式：
  C1  type: cli 且声明了 output_map ⇒ search_args 必须显式请求机器可读输
      出（含 "json" 的旗标）或声明 output_format。output_map 是结构化输出
      的字段映射，人读文本流上它整体是死代码——spec 必须表态。
  C2  结构完整性：type: cli 必须带 cmd；engine_id 必填且不得为空。
  C3  验收探针棘轮：启用的规格必须有可用 canary_query（spec 自带或
      engine_validate.ENGINE_CANARY_QUERIES 兜底），否则必须登记在
      contracts/engine_canary_debt.json。债务表只减不增：新引擎无探针即红灯，
      已补探针的引擎仍留在表里也红灯。
  C4  canary_expect 形状：可选字段，声明「探针通过的客观特征」
      （min_results 最少条数、host_any 结果域名至少命中其一），须搭配
      canary_query；由 engine_validate.run_health 在线执行。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parents[2]
SPECS_DIR = SKILL_DIR / "engines" / "specs"
if str(SKILL_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(SKILL_DIR / "scripts"))

# C1 的显式豁免名单（engine_id）：规格声明的 CLI 默认输出就是机器可读、
# 且无 --json 类旗标可传时，在此登记并注明依据。当前为空——出现新豁免
# 必须在行内写清实测依据，否则优先改 spec。
JSON_FLAG_EXEMPT: set[str] = set()


DEBT_FILE = SKILL_DIR / "contracts" / "engine_canary_debt.json"
CANARY_EXPECT_KEYS = {"min_results", "host_any"}


def fallback_canary_ids() -> set[str]:
    """engine_validate.ENGINE_CANARY_QUERIES 的键集（AST 读取，不导入运行时）。"""
    import ast

    src = (SKILL_DIR / "scripts" / "engine_validate.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if (
            isinstance(node, ast.AnnAssign)
            and getattr(node.target, "id", "") == "ENGINE_CANARY_QUERIES"
            and isinstance(node.value, ast.Dict)
        ):
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    return set()


def load_debt() -> set[str]:
    import json

    if not DEBT_FILE.exists():
        return set()
    return set(json.loads(DEBT_FILE.read_text(encoding="utf-8")).get("engines") or [])


def canary_violations(
    specs: list[tuple[str, str, dict[str, Any]]], debt: set[str], fallback: set[str]
) -> list[str]:
    """C3 / C4。纯函数，便于单测注入。"""
    out: list[str] = []
    seen: set[str] = set()
    for origin, engine_id, spec in specs:
        if not origin.startswith("specs/") or spec.get("_load_error") or not engine_id:
            continue
        seen.add(engine_id)
        has = bool(spec.get("canary_query")) or engine_id in fallback
        expect = spec.get("canary_expect")
        if expect is not None:
            ok_shape = (
                isinstance(expect, dict)
                and expect
                and set(expect) <= CANARY_EXPECT_KEYS
                and type(expect.get("min_results", 1)) is int
                and expect.get("min_results", 1) >= 1
                and (
                    "host_any" not in expect
                    or (
                        isinstance(expect["host_any"], list)
                        and expect["host_any"]
                        and all(isinstance(h, str) and h for h in expect["host_any"])
                    )
                )
            )
            if not ok_shape:
                out.append(f"C4 {origin}:{engine_id}: canary_expect 形状非法（仅允许 {sorted(CANARY_EXPECT_KEYS)}）")
            if not has:
                out.append(f"C4 {origin}:{engine_id}: canary_expect 需搭配 canary_query")
        if spec.get("enabled", True) is False:
            continue
        if not has and engine_id not in debt:
            out.append(f"C3 {origin}:{engine_id}: 启用引擎缺 canary_query（补探针；禁止新增债务）")
        if has and engine_id in debt:
            out.append(f"C3 {origin}:{engine_id}: 已有探针，须从 contracts/engine_canary_debt.json 移除（债务只减不增）")
    for stale in sorted(debt - seen):
        out.append(f"C3 debt:{stale}: 债务表条目无对应规格，须移除")
    return out


def load_specs() -> list[tuple[str, str, dict[str, Any]]]:
    """收集声明式规格：(来源标签, engine_id, spec)。

    2026-11-09 迁移后：引擎声明唯一源是 engines/specs/*.yaml；config.yaml
    的 engines 段已清空（保留空键仅为兼容顶层键读取）。本函数不再读
    config.yaml engines 段——那会让「config.yaml 里有没有引擎」成为第二真源。
    读不了的文件计为一条结构违例。
    """
    out: list[tuple[str, str, dict[str, Any]]] = []
    for p in sorted(SPECS_DIR.glob("*.yaml")):
        try:
            from yaml_load import loads

            data = loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # 坏 YAML 本身就是结构违例
            out.append((f"specs/{p.name}", "", {"_load_error": str(e)}))
            continue
        if isinstance(data, dict):
            out.append((f"specs/{p.name}", str(data.get("engine_id", "")), data))
    return out


def lint_specs(specs: list[tuple[str, str, dict[str, Any]]]) -> list[str]:
    """返回违例列表（空 = 通过）。每条带不变式编号与文件出处。"""
    violations: list[str] = []
    for origin, engine_id, spec in specs:
        where = f"{origin}:{engine_id or '?'}"
        if spec.get("_load_error"):
            violations.append(f"C2 {where}: YAML 解析失败 {spec['_load_error']}")
            continue
        etype = spec.get("type")
        # C2 结构完整性
        if etype == "cli":
            cmd = spec.get("cmd")
            if not cmd or (isinstance(cmd, list) and not cmd):
                violations.append(f"C2 {where}: type: cli 缺 cmd，规格永远发不出请求")
        if not str(engine_id or "").strip() and origin.startswith("specs/"):
            violations.append(f"C2 {origin}: 缺 engine_id")
        # C1 机器可读输出契约
        if etype == "cli":
            omap = spec.get("output_map")
            if isinstance(omap, dict) and omap and engine_id not in JSON_FLAG_EXEMPT:
                args = [str(a) for a in (spec.get("search_args") or [])]
                fmt = str(spec.get("output_format", "")).strip().lower()
                asks_machine_readable = fmt in ("json", "yaml") or any(
                    "json" in a.lower() for a in args
                )
                if not asks_machine_readable:
                    violations.append(
                        f"C1 {where}: 声明了 output_map 但 search_args 未请求 "
                        f"JSON 且未声明 output_format——人读文本流上 output_map "
                        f"整体是死代码（bilibili/xhs 同类根因）"
                    )
    return violations


def lint_repo() -> list[str]:
    """全仓口径：C1/C2 + C3/C4（C3 依赖债务表与兜底表，故不并入纯函数 lint_specs）。"""
    specs = load_specs()
    return lint_specs(specs) + canary_violations(specs, load_debt(), fallback_canary_ids())


def main(argv: list[str] | None = None) -> int:
    violations = lint_repo()
    if violations:
        for v in violations:
            print(f"❌ {v}", file=sys.stderr)
        print(f"spec 契约 lint：{len(violations)} 条违例", file=sys.stderr)
        return 1
    print(f"✅ spec 契约一致（{len(load_specs())} 份规格）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
