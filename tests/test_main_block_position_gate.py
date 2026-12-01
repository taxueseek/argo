#!/usr/bin/env python3
"""`if __name__ == "__main__"` 位置门禁。

2026-12-01 复审实锤：test_wide_research.py 与 test_intl_engines.py 把
`if __name__ == "__main__": unittest.main()` 写在了测试类前面，后面追加的
20 条测试（含 2 条停滞传感器回归、TestNewEnginesRegistered 注册门禁）
在 pytest 下永远不会被收集，`python file.py` 直跑也在 unittest.main() 处
退出——门禁「全绿」里有一段是假绿。

规则：tests/test_*.py 的 __main__ 块里不得再定义测试函数或测试类。
用 ast 判定而不是看缩进，docstring 里的示例不会被误伤。
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    if not isinstance(test, ast.Compare) or not isinstance(test.left, ast.Name):
        return False
    return test.left.id == "__name__" and any(
        isinstance(cmp, ast.Constant) and cmp.value == "__main__" for cmp in test.comparators
    )


def _looks_like_test(node: ast.stmt) -> bool:
    if isinstance(node, ast.ClassDef):
        return node.name.startswith("Test")
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return node.name.startswith("test_")
    return False


def dead_tests_in_main_guard(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    dead: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.If) and _is_main_guard(node):
            for child in ast.walk(node):
                if _looks_like_test(child):
                    dead.append(f"{path.name}:{child.lineno} {child.name}")
    return dead


class TestMainBlockPosition(unittest.TestCase):
    def test_no_tests_hidden_inside_main_guard(self):
        offenders: list[str] = []
        for path in sorted(TESTS_DIR.glob("test_*.py")):
            offenders.extend(dead_tests_in_main_guard(path))
        self.assertEqual(offenders, [], "以下测试写在 __main__ 块里，pytest 永远收集不到：\n" + "\n".join(offenders))

    def test_old_layout_is_detected(self):
        """回退验证：把 2026-12-01 之前的布局放回来，门禁必须红。"""
        old_layout = (
            "import unittest\n"
            "class TestA(unittest.TestCase):\n"
            "    def test_ok(self):\n        pass\n"
            "if __name__ == \"__main__\":\n"
            "    unittest.main()\n"
            "    class TestHidden(unittest.TestCase):\n"
            "        def test_hidden(self):\n            pass\n"
        )
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test_old.py"
            path.write_text(old_layout, encoding="utf-8")
            self.assertEqual(len(dead_tests_in_main_guard(path)), 2)

    def test_docstring_mention_is_not_flagged(self):
        source = (
            "import unittest\n"
            "# 示例：if __name__ == \"__main__\": unittest.main()\n"
            "class TestB(unittest.TestCase):\n"
            "    def test_ok(self):\n        pass\n"
            "if __name__ == \"__main__\":\n    unittest.main()\n"
        )
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test_doc.py"
            path.write_text(source, encoding="utf-8")
            self.assertEqual(dead_tests_in_main_guard(path), [])


if __name__ == "__main__":
    unittest.main()
