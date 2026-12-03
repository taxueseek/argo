#!/usr/bin/env python3
"""方案 B 回归测试：ast-grep outline 接入、Markdown 围栏代码块修复、目录大纲与结构定义检索。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import seek  # noqa: E402
import seek_inspect  # noqa: E402
import seek_structural  # noqa: E402


class TestSeekInspectAstAndMarkdown(unittest.TestCase):
    def test_markdown_fenced_code_comments_not_treated_as_headings(self) -> None:
        md = "\n".join([
            "# 第一章 概述",
            "正文第一段。",
            "```bash",
            "# 这是一条 bash 注释，不是一级标题",
            "## 这也不是二级标题",
            "echo ok",
            "```",
            "~~~python",
            "# Python 注释也不是标题",
            "x = 1",
            "~~~",
            "## 1.1 小节",
            "小节内容。",
            "# 第二章 总结",
            "收尾。",
        ]) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "article.md"
            p.write_text(md, encoding="utf-8")
            out, rc = seek_inspect.outline_file(p, as_json=True)
            self.assertEqual(rc, 0)
            data = json.loads(out)
            sigs = [e["signature"] for e in data["entries"]]
            self.assertEqual(sigs, ["# 第一章 概述", "## 1.1 小节", "# 第二章 总结"])
            # 第一章应跨越代码块一直到第 13 行（第二章前一行）
            self.assertEqual(data["entries"][0]["start"], 1)
            self.assertEqual(data["entries"][0]["end"], 13)

    def test_ast_outline_symbol_body_and_block_for_c_and_go(self) -> None:
        if not seek_inspect._resolve_sg_outline():
            self.skipTest("ast-grep >= 0.51 not installed")
        c_code = "\n".join([
            "#include <stdio.h>",
            "static int helper_add(int a, int b) {",
            "    return a + b;",
            "}",
            "int main(void) {",
            "    return helper_add(1, 2);",
            "}",
        ]) + "\n"
        go_code = "\n".join([
            "package demo",
            "type Server struct { Port int }",
            "func (s *Server) Start() error {",
            "    return nil",
            "}",
        ]) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            cf = Path(tmp) / "sample.c"
            cf.write_text(c_code, encoding="utf-8")
            gf = Path(tmp) / "server.go"
            gf.write_text(go_code, encoding="utf-8")

            # C 文件 --outline / --symbol-body / --block
            out_c, rc_c = seek_inspect.outline_file(cf, as_json=True)
            self.assertEqual(rc_c, 0)
            data_c = json.loads(out_c)
            self.assertEqual(data_c["backend"], "ast-grep")
            self.assertTrue(any("helper_add" in e["signature"] for e in data_c["entries"]))

            body_c, rc_b = seek_inspect.read_symbol_body(cf, "helper_add", as_json=True)
            self.assertEqual(rc_b, 0)
            bdata = json.loads(body_c)
            self.assertEqual(bdata["start"], 2)
            self.assertEqual(bdata["end"], 4)
            self.assertIn("return a + b;", bdata["content"])

            blk_c = seek_inspect.resolve_enclosing_block(cf, 3)
            self.assertIsNotNone(blk_c)
            assert blk_c is not None
            self.assertIn("helper_add", blk_c["symbol"])

            # Go receiver 方法精确命中
            out_g, rc_g = seek_inspect.outline_file(gf, as_json=True)
            self.assertEqual(rc_g, 0)
            data_g = json.loads(out_g)
            self.assertTrue(any("Start" in e["signature"] for e in data_g["entries"]))

    def test_regex_fallback_when_ast_grep_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pyf = Path(tmp) / "m.py"
            pyf.write_text("def foo():\n    return 1\n", encoding="utf-8")
            cf = Path(tmp) / "x.c"
            cf.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            with mock.patch.object(seek_inspect, "_resolve_sg_outline", return_value=None):
                out_py, rc_py = seek_inspect.outline_file(pyf, as_json=True)
                self.assertEqual(rc_py, 0)
                self.assertEqual(json.loads(out_py)["backend"], "regex")

                out_c, rc_c = seek_inspect.outline_file(cf, as_json=True)
                self.assertEqual(rc_c, 0)
                self.assertEqual(json.loads(out_c)["entries"], [])

    def test_directory_outline_markdown_and_code_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 写作文档目录
            doc_dir = root / "docs"
            doc_dir.mkdir()
            (doc_dir / "a.md").write_text("# 标题A\n```sh\n# 假标题\n```\n## 小节A1\n内容\n", encoding="utf-8")
            (doc_dir / "b.md").write_text("# 标题B\n## 小节B1\n内容\n", encoding="utf-8")
            hidden = doc_dir / ".hidden"
            hidden.mkdir()
            (hidden / "secret.md").write_text("# 隐藏文档\n", encoding="utf-8")

            out_doc, rc_doc = seek.run_query(["--outline", str(doc_dir), "--scope", "doc", "--json"])
            self.assertEqual(rc_doc, 0)
            ddata = json.loads(out_doc)
            self.assertEqual(ddata["kind"], "directory")
            self.assertEqual(ddata["mode"], "markdown")
            self.assertEqual(ddata["count"], 2)
            a_sigs = [e["signature"] for e in ddata["files"][0]["entries"]]
            self.assertEqual(a_sigs, ["# 标题A", "## 小节A1"])

            # 代码目录（若装有 ast-grep >= 0.51）
            if seek_inspect._resolve_sg_outline():
                code_dir = root / "src"
                code_dir.mkdir()
                (code_dir / "mod.py").write_text(
                    "import os\n\ndef public_api(x: int) -> int:\n    return x + 1\n",
                    encoding="utf-8",
                )
                out_exp, rc_exp = seek.run_query(["--outline", str(code_dir), "--items", "exports", "--json"])
                self.assertEqual(rc_exp, 0)
                edata = json.loads(out_exp)
                self.assertEqual(edata["kind"], "directory")
                self.assertEqual(edata["backend"], "ast-grep")
                self.assertEqual(edata["count"], 1)

                out_imp, rc_imp = seek.run_query(["--outline", str(code_dir), "--items", "imports", "--json"])
                self.assertEqual(rc_imp, 0)
                idata = json.loads(out_imp)
                self.assertEqual(idata["mode"], "imports")
                self.assertTrue(any("os" in e["signature"] for e in idata["files"][0]["entries"]))

    def test_structural_function_def_uses_outline_for_c_and_go(self) -> None:
        if not seek_inspect._resolve_sg_outline():
            self.skipTest("ast-grep >= 0.51 not installed")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "a.c").write_text("static int calc(int x) { return x * 2; }\n", encoding="utf-8")
            (p / "b.go").write_text("package p\ntype S struct{}\nfunc (s *S) Run() {}\n", encoding="utf-8")
            hits, err = seek_structural.structural_search("function-def", p, [], max_results=20)
            self.assertIsNone(err)
            joined = "\n".join(f"{fp}:{ln}:{txt}" for fp, ln, txt in hits)
            self.assertIn("calc", joined)
            self.assertIn("Run", joined)


if __name__ == "__main__":
    unittest.main()
