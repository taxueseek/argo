#!/usr/bin/env python3
"""gate_tests.py — 快门禁测试集合的单一真源解析器。

合并两类来源，输出去重排序后的 pytest 文件清单：
  1. 显式登记：tests/gate_manifest.txt（存量与非门禁命名的快测试）
  2. 命名自动发现：tests/test_*.py 中 stem 命中 GATE_NAME_RE 的文件
     （gate / consistency / drift / snapshot / registry / contract / sync / lint）

为什么要加第 2 类自动发现：
  多 Agent 并行新增门禁测试时，如果每个人都必须手工往 tests/gate_manifest.txt
  追加一行并同步改 AGENTS.md 里的条数，就会把原本互不重叠的新测试强行变成
  单文件并发冲突点。命名自动发现让新增门禁类测试做到「只新增 1 个独立文件、
  零修改共享清单」，同时本地 pre-commit 与 CI 仍消费同一份确定性清单。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

GATE_NAME_RE = re.compile(
    r"(gate|consistency|drift|snapshot|registry|contract|sync|lint)"
)
_TEST_FILE_RE = re.compile(r"^tests/test_[a-z0-9_]+\.py$")


def is_auto_discovered_gate_test(rel_path: str) -> bool:
    """判断相对路径是否命中门禁命名自动发现规则。"""
    if not _TEST_FILE_RE.match(rel_path):
        return False
    stem = Path(rel_path).stem
    return bool(GATE_NAME_RE.search(stem))


def parse_manifest(manifest_text: str) -> list[str]:
    """解析 gate_manifest.txt 的有效条目（保留原顺序，跳过空行与注释）。"""
    entries: list[str] = []
    for raw in manifest_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.append(line)
    return entries


def discover_gate_named_tests(root: Path) -> list[str]:
    """扫描 tests/test_*.py 中命中 GATE_NAME_RE 的门禁类测试。"""
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return []
    found: list[str] = []
    for path in sorted(tests_dir.glob("test_*.py")):
        rel = f"tests/{path.name}"
        if is_auto_discovered_gate_test(rel):
            found.append(rel)
    return found


def resolve_gate_tests(root: Path) -> list[str]:
    """返回去重排序后的有效快门禁测试列表；manifest 缺失或为空时直接抛错（fail-closed）。"""
    manifest = root / "tests" / "gate_manifest.txt"
    if not manifest.is_file():
        raise FileNotFoundError(f"缺快门禁清单真源: {manifest}")
    explicit = parse_manifest(manifest.read_text(encoding="utf-8"))
    if not explicit:
        raise ValueError(f"快门禁清单为空: {manifest}")
    merged = set(explicit) | set(discover_gate_named_tests(root))
    return sorted(merged)


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    try:
        tests = resolve_gate_tests(root)
    except (FileNotFoundError, ValueError) as exc:
        print(f"[gate-tests] {exc}", file=sys.stderr)
        return 1
    for rel in tests:
        print(rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
