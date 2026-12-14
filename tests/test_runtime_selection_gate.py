#!/usr/bin/env python3
"""test_runtime_selection_gate.py — 解释器择优的「缓存仍最优」与 `argo runtime` 契约。

## 为什么这道门存在（2026-12-13 本机实测）

缓存只校验「还能不能用」，不校验「还是不是最好」。本机 `~/.cache/unified-search/.argo_python`
指向 `~/.local/bin/python3.12`（无 numpy / rapidfuzz / curl_cffi），而仓库 `.venv`
是 3.14.8 且三件套齐全——12-12 才给完整档补上 numpy 与 rapidfuzz，缓存写于补包
之前。结果是三项能力静默关闭且永远不会自愈：

- 本地图片检索（`argo local-image` 报「默认关闭」，与 2.24.0 宣称的自动启用矛盾）
- 模糊去重（rapidfuzz 缺失时静默退回纯 minhash）
- TLS 指纹仿冒车道（curl_cffi）

旧实现下这三条测试都会挂：`_cache_still_best` / `_better_candidate_hint` /
`_resolve_python` 不存在，`_pick_python` 拿到缓存就直接返回，`argo runtime`
落进 Unknown subcommand。

## 回退验证

把 `bin/argo` 的 `_pick_python` 改回「有缓存就用」，`test_pick_python_ignores_
stale_cache_when_managed_venv_exists` 立刻红；删掉 `runtime` 分支，
`test_runtime_subcommand_reports_selected_interpreter` 立刻红。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_ARGO = ROOT / "bin" / "argo"


def _load_entry() -> dict:
    """把 bin/argo 当模块执行一遍（__name__ 非 __main__，不触发主流程）。"""
    ns = {"__file__": str(BIN_ARGO), "__name__": "argo_entry_runtime_gate"}
    exec(compile(BIN_ARGO.read_text(encoding="utf-8"), str(BIN_ARGO), "exec"), ns)  # noqa: S102
    return ns


class TestCacheStillBest(unittest.TestCase):
    """缓存命中不等于缓存最优：托管 venv 与有效期两道判据。"""

    def _ns(self):
        ns = _load_entry()
        ns["_read_shared_exe"] = lambda: ""
        ns["_text_cache_fresh"] = lambda: True
        return ns

    def test_managed_venv_not_in_cache_forces_reprobe(self):
        ns = self._ns()
        ns["_venv_python"] = lambda: "/venv/bin/python"
        ns["_managed_uv_venv_python"] = lambda: ""
        self.assertFalse(ns["_cache_still_best"]("/usr/bin/python3.12"),
                         "托管 venv 存在而缓存不是它时必须重探——这正是本机三项能力被关掉的根因")
        self.assertTrue(ns["_cache_still_best"]("/venv/bin/python"))

    def test_expired_text_cache_forces_reprobe(self):
        ns = self._ns()
        ns["_venv_python"] = lambda: ""
        ns["_managed_uv_venv_python"] = lambda: ""
        ns["_text_cache_fresh"] = lambda: False
        self.assertFalse(ns["_cache_still_best"]("/usr/bin/python3.12"),
                         "旧文本缓存原本没有有效期，慢解释器会被永久钉死")

    def test_fresh_cache_without_venv_is_kept(self):
        ns = self._ns()
        ns["_venv_python"] = lambda: ""
        ns["_managed_uv_venv_python"] = lambda: ""
        self.assertTrue(ns["_cache_still_best"]("/usr/bin/python3.12"),
                        "没有托管 venv 且缓存未过期时不得白付一次全量探测")


class TestPickPythonIgnoresStaleCache(unittest.TestCase):
    def test_pick_python_ignores_stale_cache_when_managed_venv_exists(self):
        ns = _load_entry()
        # Windows 上不带盘符的 /venv/... 会被当作命令名，进而查找宿主 PATH。
        managed = str(ROOT / "test-venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        ns["_cached_python"] = lambda: sys.executable  # 旧缓存：能用但不是最优
        ns["_venv_python"] = lambda: managed
        ns["_which_python"] = lambda name: ""
        ns["_managed_uv_venv_python"] = lambda: ""
        ns["_read_shared_exe"] = lambda: ""
        ns["_text_cache_fresh"] = lambda: True
        ns["_probe_python"] = lambda py, strict: True
        ns["_probe_python_profile"] = lambda py: (True, (3, 14), ["curl_cffi", "rapidfuzz"])
        ns["_remember_python"] = lambda p, ver=None, fast=None, score=None: None
        old = os.environ.pop("ARGO_PYTHON", None)
        try:
            picked = ns["_pick_python"]()
        finally:
            if old is not None:
                os.environ["ARGO_PYTHON"] = old
        self.assertEqual(picked, managed,
                         "缓存命中就直接返回 = 补了加速包也永远用不上")


class TestBetterCandidateHint(unittest.TestCase):
    def test_hint_is_true_before_any_record_exists(self):
        ns = _load_entry()
        ns["_venv_python"] = lambda: ""
        ns["_managed_uv_venv_python"] = lambda: ""
        ns["_read_shared_exe"] = lambda: ""
        ns["_text_cache_exe"] = lambda: ""
        self.assertTrue(ns["_better_candidate_hint"](),
                        "从没择优过时必须探一次，否则老解释器会被原地执行一辈子")

    def test_hint_is_false_when_records_name_self_and_no_venv(self):
        ns = _load_entry()
        me = os.path.realpath(sys.executable)
        ns["_venv_python"] = lambda: ""
        ns["_managed_uv_venv_python"] = lambda: ""
        ns["_read_shared_exe"] = lambda: me
        ns["_text_cache_exe"] = lambda: me
        self.assertFalse(ns["_better_candidate_hint"](),
                         "已择优且记录指向自己时不得每次白起探测子进程")


class TestArgoPythonIsAuthoritative(unittest.TestCase):
    def test_resolve_python_honors_argo_python_when_self_is_capable(self):
        """文档承诺 ARGO_PYTHON 是权威覆盖；旧实现在当前解释器达标时直接吃掉它。"""
        ns = _load_entry()
        ns["_self_capable"] = lambda: True
        ns["_self_profile_score"] = lambda: 75
        ns["_better_candidate_hint"] = lambda: False
        ns["_probe_python"] = lambda py, strict: True
        ns["_which_python"] = lambda name: "/opt/other/python3.13"
        old = os.environ.get("ARGO_PYTHON")
        os.environ["ARGO_PYTHON"] = "python3.13"
        try:
            py, source = ns["_resolve_python"]()
        finally:
            if old is None:
                os.environ.pop("ARGO_PYTHON", None)
            else:
                os.environ["ARGO_PYTHON"] = old
        self.assertEqual(py, "/opt/other/python3.13")
        self.assertEqual(source, "ARGO_PYTHON")


class TestRuntimeSubcommand(unittest.TestCase):
    def test_runtime_subcommand_reports_selected_interpreter(self):
        r = subprocess.run([sys.executable, str(BIN_ARGO), "runtime", "--json"],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, f"argo runtime 不可用：{r.stderr[:300]}")
        rep = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(os.path.isabs(rep["exe"]), f"exe 不是绝对路径：{rep['exe']!r}")
        for key in ("source", "version", "fast_packages", "numpy", "score",
                    "optimal", "managed_venv", "cache_still_best"):
            self.assertIn(key, rep, f"runtime 报告缺字段 {key}")


if __name__ == "__main__":
    unittest.main()
