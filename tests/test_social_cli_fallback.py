#!/usr/bin/env python3
"""社交引擎 CLI 静默失效回归（2026-11-03 issue #36 / PR #37）。

非交互搜索不得继承宿主的标准输入。`xiaohongshu` 的 `search()` 必须给 `xhs` 传 `--json`。不传时
xhs-cli 只打印人类可读文本，`_parse_xhs_output` 的 json.loads 失败 → 静默
返回空列表，与「查了没有」同形，是最难查的一类故障。

原第 2 组（twitter 兜底链：错误占位不阻断后续通道、`_parse_tw_json` 三形态）
随 `social_engines/twitter_engine.py` 一并删除（2026-11-15）：该文件零生产
调用者，`twitter` 引擎自 2026-10-21 改走 `scripts/x_search.py`，兜底链与
CLI 解析器已无宿主。twitter 声明式引擎的注册与 live 连通改由
tests/test_fxtwitter.py 守。

运行：
  python3 -m pytest tests/test_social_cli_fallback.py -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPT_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR / "social_engines"))

from social_engines import xiaohongshu_engine as xhs  # noqa: E402


class _FakeProc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class TestCliStdin(unittest.TestCase):
    def test_cli_leaves_next_request_for_host(self):
        # 预放下一条请求，跨平台验证 CLI 看到 EOF，宿主仍能读到完整请求。
        host = """
import sys
sys.path.insert(0, sys.argv[1])
from engines_base import _run
child = 'import sys; print(repr(sys.stdin.read()))'
print(_run([sys.executable, '-c', child]).strip())
print(sys.stdin.read())
"""
        result = subprocess.run(
            [sys.executable, '-I', '-X', 'utf8', '-c', host, str(SCRIPT_DIR)],
            input='next-request', capture_output=True, encoding='utf-8', check=True, timeout=15,
        )
        self.assertEqual(result.stdout.splitlines(), ["''", 'next-request'])

    def test_xhs_script_resolves_engine_env_without_pythonpath(self):
        # 直接运行声明式引擎的脚本入口。仅替换外部命令，不依赖 xhs 或账户。
        launch = """
import runpy, sys
from unittest.mock import patch
sys.argv = [sys.argv[1], 'search', 'test', '--json']
with patch('subprocess.run') as run:
    run.return_value.returncode = 0
    run.return_value.stdout = '{"items":[{"id":"fixture"}]}'
    runpy.run_path(sys.argv[0], run_name='__main__')
"""
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                [sys.executable, '-I', '-X', 'utf8', '-c', launch, xhs.__file__], cwd=cwd,
                stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', timeout=15,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)[0]['social_meta']['note_id'], 'fixture')

    def test_all_social_engine_scripts_importable_without_pythonpath(self):
        # 锁死全部社交引擎脚本的顶层导入顺序：无 PYTHONPATH 隔离模式下均须可加载。
        # v2ex_engine.py 已删除（v2ex 走 engines_builders_tech 声明式 builder），现存 5 个脚本。
        scripts = sorted((SCRIPT_DIR / "social_engines").glob("*_engine.py"))
        self.assertGreaterEqual(len(scripts), 5)
        probe = (
            "import runpy, sys\n"
            "for p in sys.argv[1:]:\n"
            "    runpy.run_path(p, run_name='_probe')\n"
        )
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", "-c", probe, *(str(s) for s in scripts)],
                cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_runtime_subprocess_calls_isolate_stdin(self):
        # AST 门禁：MCP 运行态热路径的所有非交互 subprocess.run 必须显式隔离 stdin/input。
        import ast
        guarded = (
            "engines_base.py",
            "engines_twitter_cli.py",
            "http_curl.py",
            "local_seek_adapter.py",
            "local_image.py",
            "wechat_article.py",
            "video_fetch.py",
            "x_search.py",
            "x_trending.py",
            "sogou_weixin_browser.py",
            "digup_bridge.py",
            "engine_requires.py",
            "social_engines/xiaohongshu_engine.py",
            "social_engines/reddit_engine.py",
        )
        offenders: list[str] = []
        for rel in guarded:
            path = SCRIPT_DIR / rel
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "run"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "subprocess"
                ):
                    kws = {k.arg for k in node.keywords}
                    if "stdin" not in kws and "input" not in kws:
                        offenders.append(f"{rel}:{node.lineno}")
        self.assertEqual(offenders, [], f"运行态非交互子进程未隔离 stdin: {offenders}")


class TestXhsJsonFlag(unittest.TestCase):
    """xhs-cli 的 --json 必须出现在实际下发的命令行里。"""

    def test_search_passes_json_flag(self):
        with patch.object(xhs.subprocess, "run",
                          return_value=_FakeProc(0, '{"results": []}')) as m:
            xhs.search("测试", n=3)
        argv = m.call_args[0][0]
        self.assertIn("--json", argv)

    def test_xhs_does_not_inherit_mcp_stdin(self):
        with patch.object(xhs.subprocess, 'run', return_value=_FakeProc(0, '{}')) as run:
            xhs.search('test')
        self.assertEqual(run.call_args.kwargs.get('stdin'), subprocess.DEVNULL)

    def test_not_authenticated_surfaces_error(self):
        with patch.object(xhs.subprocess, "run",
                          return_value=_FakeProc(1, "", "未登录")):
            res = xhs.search("测试", n=3)
        self.assertEqual(res, [])

    def test_plain_text_output_yields_no_results(self):
        """CLI 未接 --json 时输出人类可读文本：必须解析失败返回空，不崩。"""
        with patch.object(xhs.subprocess, "run",
                          return_value=_FakeProc(0, "搜索到的笔记：\n1. xxx")):
            self.assertEqual(xhs.search("测试"), [])


if __name__ == "__main__":
    unittest.main()
