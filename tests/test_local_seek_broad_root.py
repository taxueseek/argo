#!/usr/bin/env python3
"""--include-local 宽泛根守卫回归测试（2026-09-27）。

守的缺陷：`argo search --include-local` 的本地检索范围完全由「用户在哪个
目录敲命令」决定——子进程继承 cwd，seek.py 默认 `--path .`。实测：

    cwd=/tmp/globtest   62 ms      cwd=/tmp        1170 ms
    cwd=~            >20000 ms     cwd=/           >20000 ms

在 home 或根目录执行时，搜索本体 72 ms，之后本地检索扫全盘跑满 20 s 子进程
超时，整条命令墙钟 **22.6 s**，且 20 s 里一个字的结果都没产出。

修法不是「显式传 --path」（子进程继承 cwd，显式传与默认等价，等于没改），
而是**在范围本身不合理时直接跳过**（`_local_seek_dir()` 返回 None），
并留一条 stderr 说明——「跳过」与「查了没有」含义不同，不能静默。

运行：
  cd ~/.agents/skills/argo
  python3 -m pytest tests/test_local_seek_broad_root.py -q
"""

from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import search  # noqa: E402
import local_seek as ls  # noqa: E402

# 守卫与执行器的实现家：2026-09-28（4e1d017）从 search.py 拆到
# scripts/local_seek.py。测试跟着实现走——「打桩点落在读取处」是本仓库
# 的既有纪律（见 search.py 对 search_rank 转出清单的说明）。


class TestLocalSeekDirGuard(unittest.TestCase):
    """_local_seek_dir 的判定：宽泛根 → None，具体目录 → 原样放行。"""

    def _at(self, cwd: str):
        """在指定 cwd 语义下求值（不真 chdir，避免影响其他用例）。"""
        with mock.patch.object(os, "getcwd", return_value=cwd):
            return ls._local_seek_dir()

    def test_home_is_skipped(self):
        home = os.path.realpath(os.path.expanduser("~"))
        self.assertIsNone(self._at(home),
                          "home 是宽泛根：本地检索会扫全盘，必须跳过")

    def test_filesystem_root_is_skipped(self):
        self.assertIsNone(self._at("/"), "根目录必须跳过")

    def test_tmp_is_skipped(self):
        self.assertIsNone(self._at("/tmp"), "/tmp 必须跳过")

    def test_tmp_realpath_is_skipped(self):
        """macOS 上 /tmp 是 /private/tmp 的软链，两种形态都要拦住。"""
        self.assertIsNone(self._at("/private/tmp"),
                          "realpath 形态漏判会导致 /tmp 下的搜索仍扫全盘")

    def test_system_roots_are_skipped(self):
        for d in ("/var", "/usr", "/System", "/Library", "/Applications"):
            self.assertIsNone(self._at(d), f"{d} 是系统根，应跳过")

    def test_project_dir_is_allowed(self):
        d = "/Users/example/projects/demo"
        self.assertEqual(self._at(d), d, "具体项目目录必须放行")

    def test_subdir_of_broad_root_is_allowed(self):
        """宽泛根的子目录是合法范围（如 /System/Library 之外的普通子目录）。"""
        d = "/Users/example/projects/deep/sub"
        self.assertEqual(self._at(d), d)

    def test_own_install_root_is_skipped(self):
        """argo 自身安装树必须跳过。

        常驻 MCP 进程的 cwd 就是安装根（宿主在技能目录里启动服务），
        不跳过则每次搜索都把本项目自己的源码/测试当本地命中拼进结果——
        实测一次查询 10 条里 5 条是 tests/*.py，score 0.9。
        """
        root = ls._OWN_INSTALL_ROOT
        self.assertIsNone(self._at(root), "安装根必须跳过")
        self.assertIsNone(self._at(os.path.join(root, "tests")),
                          "安装树内子目录同样只可能命中自身源码")

    def test_own_install_lookalike_is_allowed(self):
        """前缀同名但不是同一棵树（'.../argo-other'）不得误伤。"""
        d = ls._OWN_INSTALL_ROOT + "-other/proj"
        self.assertEqual(self._at(d), d)


class TestRunLocalSeekGuard(unittest.TestCase):
    """_run_local_seek 的端到端行为：跳过时不留噪音、要留说明。"""

    def test_broad_root_no_candidates_skips_without_spawning(self):
        """候选目录全不存在时不得启动子进程（原「宽根直接跳过」的残留场景）。"""
        home = os.path.realpath(os.path.expanduser("~"))
        with mock.patch.object(os, "getcwd", return_value=home), \
             mock.patch.object(ls, "_candidate_targeted_roots", return_value=[]), \
             mock.patch("subprocess.run") as m_run:
            buf = io.StringIO()
            with redirect_stderr(buf):
                hits = ls._run_local_seek("anything", 5)
            self.assertEqual(hits, [], "跳过时必须返回空列表")
            m_run.assert_not_called()
            self.assertTrue(ls.local_seek_last_skipped(),
                            "跳过必须留下结构化标记（不能看起来像「没匹配」）")

    def test_broad_root_never_scans_home_itself(self):
        """宽泛根下不得把 home 本身当检索范围——这是 22.6 s 事故的直接防线。

        2026-11-10（a3016e1）起宽根不再「整轨跳过」，改为**定向探测候选
        目录**（~/.agents/skills 等）。本用例守的因此不再是「不启动子进程」，
        而是「候选根里永远不含 home 本身」——探测候选目录是收窄后的范围，
        与扫全盘有本质区别；若 home 混进候选，22.6 s 事故原样复发。
        """
        home = os.path.realpath(os.path.expanduser("~"))
        notes = os.path.join(home, "notes")
        env = {key: "" for key in (
            "ARGO_LOCAL_SEEK_ROOTS", "WORKSPACE", "PROJECT_DIR", "CI_PROJECT_DIR")}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(ls, "_CACHED_TARGETED_ROOTS", None), \
             mock.patch("os.path.isdir", side_effect=lambda path: path in (home, notes)):
            roots = ls._candidate_targeted_roots()
        self.assertEqual(roots, [notes])
        self.assertNotIn(home, roots,
                         "home 本身不得出现在候选根（扫全盘 = 22.6s 事故）")
        for r in roots:
            self.assertTrue(r.startswith(home + os.sep),
                            f"候选根必须位于 home 下的具体子目录：{r}")
        self.assertTrue(all(not ls._is_broad_local_root(r) for r in roots),
                        "候选根不得再命中宽泛根判据")

    def test_explicit_search_dir_bypasses_guard(self):
        """显式给 search_dir 时不受宽泛根限制（调用方明确指定了范围）。"""
        import seek_locator
        home = os.path.realpath(os.path.expanduser("~"))
        target = "/Users/example/projects/demo"
        with mock.patch.object(os, "getcwd", return_value=home), \
             mock.patch.object(seek_locator, "resolve_seek_py",
                               return_value="/fake/seek.py"), \
             mock.patch.object(os.path, "isfile", return_value=True), \
             mock.patch("subprocess.run") as m_run:
            m_run.return_value = mock.Mock(returncode=1, stdout="")
            ls._run_local_seek("q", 5, search_dir=target)
            self.assertTrue(m_run.called, "显式 search_dir 时必须真的调用 seek.py")
            cmd = m_run.call_args[0][0]
            self.assertIn(target, cmd, "显式 search_dir 必须真的传给 seek.py")

    def test_timeout_does_not_propagate(self):
        """子进程超时必须吞掉——此前 TimeoutExpired 会冒泡到调用方。"""
        import subprocess as sp
        import seek_locator
        with mock.patch.object(os, "getcwd", return_value="/Users/example/proj"), \
             mock.patch.object(seek_locator, "resolve_seek_py",
                               return_value="/fake/seek.py"), \
             mock.patch.object(os.path, "isfile", return_value=True), \
             mock.patch.object(sp, "run",
                               side_effect=sp.TimeoutExpired("cmd", 3)):
            try:
                # 唯一 query（2026-09-29）：H2 进程内化后本函数前半段有
                # 进程内 + 落盘两级缓存，固定 query 会被同套件其他用例的
                # 落盘条目提前命中（返回非空），断言随之漂移
                hits = ls._run_local_seek(f"timeout-probe-{os.getpid()}-{id(self)}", 5)
            except sp.TimeoutExpired:
                self.fail("TimeoutExpired 冒泡了：本地命中不应让整次搜索承担异常")
            self.assertEqual(hits, [])

    def test_timeout_budget_is_small(self):
        """超时常量必须是「增强项」量级，不能接近搜索总预算。"""
        self.assertLessEqual(ls._LOCAL_SEEK_TIMEOUT_S, 5.0,
                             "本地命中是尾部增强项，超时不该到搜索引擎量级")
        self.assertGreaterEqual(ls._LOCAL_SEEK_TIMEOUT_S, 1.0,
                                "太小会让正常目录的正常查询被误杀")

    def test_missing_seek_py_warns_instead_of_silent_empty(self):
        """issue #34 第 4 条：seek.py 找不到时，显式 --include-local 不能再静默。"""
        import seek_locator
        ls.drain_search_warnings()  # 隔离：本用例只看自己产生的告警
        with mock.patch.object(os, "getcwd", return_value="/Users/example/proj"), \
             mock.patch.object(seek_locator, "resolve_seek_py", return_value=None):
            buf = io.StringIO()
            with redirect_stderr(buf):
                hits = ls._run_local_seek("q", 5)
        self.assertEqual(hits, [])
        self.assertIn("seek.py", buf.getvalue(), "缺失原因必须写出来")
        warns = ls.drain_search_warnings()
        self.assertTrue(any("seek.py" in w for w in warns),
                        "告警必须进结构化通道（--json 的 warnings[] 来源）")

    def test_echo_false_keeps_stdout_pipeline_clean(self):
        """issue #34 第 7 条：--json 模式（echo=False）下告警不进 stderr。"""
        import seek_locator
        ls.drain_search_warnings()
        with mock.patch.object(os, "getcwd", return_value="/Users/example/proj"), \
             mock.patch.object(seek_locator, "resolve_seek_py", return_value=None):
            buf = io.StringIO()
            with redirect_stderr(buf):
                ls._run_local_seek("q", 5, echo=False)
        self.assertEqual(buf.getvalue(), "",
                         "stderr 必须干净：调用方 2>&1 合并后要能直接 json.load")
        self.assertTrue(ls.drain_search_warnings(),
                        "静默仅指 stderr；结构化告警仍要保留")

    def test_drain_clears_after_read(self):
        """drain 语义：读一次即清空，避免同一告警重复拼进下一个响应。"""
        ls.drain_search_warnings()  # 隔离：前面用例的宽根告警可能还挂着
        ls._note_warning("probe", echo=False)
        self.assertEqual(ls.drain_search_warnings(), ["probe"])
        self.assertEqual(ls.drain_search_warnings(), [])


if __name__ == "__main__":
    unittest.main()
