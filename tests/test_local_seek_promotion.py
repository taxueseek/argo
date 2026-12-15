#!/usr/bin/env python3
"""tests/test_local_seek_promotion.py — 本地文件搜索扶正（2026-09-29 方案E）。

守五个修复，对应「本地内容搜索被忽略」审查结论：
  1. include-local 三态智能默认：None=自动（fast/budget 开，auto/deep 关），
     显式 True/False 恒尊重
  2. 评分统一：CLI include-local 路径此前恒 score=0.0，与 MCP
     argo_local_search 的 0.9/0.7 双轨——现同口径
  3. 宽根判据跨平台：/mnt（WSL）、/cygdrive、Windows 盘符根
  4. 提示不再指向不存在的 `argo local-search` 子命令
  5. MCP include_local 缺省 True（源码钉住，schema 与行为成对）
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "scripts",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import local_seek  # noqa: E402
from search import _resolve_include_local  # noqa: E402


# ── 1. 三态智能默认 ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode,expected", [
    ("fast", False), ("budget", False),
    ("auto", False), ("deep", False),
])
def test_auto_default_by_mode(mode, expected):
    """默认路径（None）改为信号驱动：无本地信号时跳过本机轨。

    2026-11-10 P0-1：原行为是「任意搜索默认双轨」，但实测本机轨对纯公网
    查询也返回 3 条噪声结果（总条数 8 条里 3 条是本地文件），还白付
    100-160ms。翻转后默认不跑，查询带本地信号才跑。
    """
    assert _resolve_include_local(None, mode) is expected


@pytest.mark.parametrize("mode", ["fast", "budget", "auto", "deep"])
def test_auto_default_runs_with_local_signal(mode):
    """带本地信号的查询在任意模式下都跑本机轨。"""
    assert _resolve_include_local(None, mode, "config.yaml 里的字段",
                                  "general") is True
    assert _resolve_include_local(None, mode, "本地文件里有没有笔记",
                                  None) is True


def test_explicit_overrides_auto():
    assert _resolve_include_local(True, "deep") is True
    assert _resolve_include_local(False, "fast") is False
    assert _resolve_include_local(False, "auto") is False
    assert _resolve_include_local(True, "auto") is True


# ── 2. 评分统一（CLI 路径 0.0 → 0.9/0.7）─────────────────────────────────────

def _fake_seek_run(mode: str):
    """伪造 seek.py 子进程输出（JSON、带 mode）。"""
    payload = json.dumps({
        "query": "q", "engine": "rg", "mode": mode, "count": 1,
        "results": [{"path": "/tmp/proj/a.py", "line": 3,
                     "snippet": "def main():", "mtime": "2026-09-29 10:00:00"}],
    }, ensure_ascii=False)

    class P:
        returncode = 0
        stdout = payload
        stderr = ""

    def _run(*a, **k):
        return P()
    return _run


@pytest.fixture(autouse=True)
def _clean_cache(tmp_path, monkeypatch):
    # 隔离进程内与落盘两层缓存：测试写入真实落盘缓存会污染生产文件
    #（与 test_unit 污染健康文件同类事故），且跨用例互相串结果。
    monkeypatch.setattr(local_seek, "_seek_disk_cache_path",
                        lambda: tmp_path / "local_seek_cache.json")
    local_seek._LOCAL_SEEK_CACHE.clear()
    yield
    local_seek._LOCAL_SEEK_CACHE.clear()


@pytest.fixture()
def _fake_seeker(monkeypatch):
    """H2 后的桩缝隙：进程内调用直接走 seek 模块的 run_query。

    （此前 mock 子进程 run——H2 进程内化后该路径只在失败回退时才走，
    继续 mock 它会被真实进程内搜索短路。）
    """
    def _install(mode: str):
        payload = json.dumps({
            "query": "q", "engine": "rg", "mode": mode, "count": 1,
            "results": [{"path": "/tmp/proj/a.py", "line": 3,
                         "snippet": "def main():", "mtime": "2026-09-29 10:00:00"}],
        }, ensure_ascii=False)
        mod = local_seek._load_seek_module(str(
            ROOT / "sub-skills" / "local-seek" / "scripts" / "seek.py"))
        monkeypatch.setattr(mod, "run_query", lambda *a, **k: (payload, 0))
    return _install


def test_exact_mode_scores_09(monkeypatch, _fake_seeker):
    _fake_seeker("fast")
    hits = local_seek._run_local_seek("q", 5, search_dir=str(ROOT / "scripts"))
    assert hits and hits[0]["score"] == 0.9
    assert hits[0]["source"] == "local_files"


def test_expanded_mode_scores_07(monkeypatch, _fake_seeker):
    _fake_seeker("fast+扩展")
    hits = local_seek._run_local_seek("q", 5, search_dir=str(ROOT / "scripts"))
    assert hits and hits[0]["score"] == 0.7


# ── 3. 宽根判据跨平台 ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/", "/mnt", "/cygdrive", "C:\\", "C:", "C:/"])
def test_broad_roots_rejected(path):
    assert local_seek._is_broad_local_root(path) is True, path


@pytest.mark.parametrize("path", ["/tmp/proj", "/home/u/notes", "C:\\Users\\me\\docs"])
def test_specific_paths_allowed(path):
    assert local_seek._is_broad_local_root(path) is False, path


# ── 4. 提示不再指向幻觉子命令 ─────────────────────────────────────────────────

def test_hint_references_real_paths_only():
    src = (ROOT / "scripts" / "local_seek.py").read_text(encoding="utf-8")
    assert "argo local-search" not in src  # 该子命令不存在（bin/argo 只有 local-image）
    assert "seek.py --path" in src


# ── 5. MCP 缺省 True（源码钉住）───────────────────────────────────────────────

def test_mcp_include_local_defaults_true():
    src = (ROOT / "scripts" / "mcp_handlers.py").read_text(encoding="utf-8")
    assert 'arguments.get("include_local", True)' in src


def test_cli_has_no_local_flag():
    src = (ROOT / "scripts" / "search_cli.py").read_text(encoding="utf-8")
    assert '"--no-local"' in src


# ── 6. 缓存命中路径等待预算（H1）──────────────────────────────────────────────

def test_cache_hit_wait_budget_wiring():
    """H1 源码钉住：cached 结果的本地等待收窄到宽限窗；预等待只做一次，
    合并阶段直接复用结果，不再二次阻塞等待。"""
    src = (ROOT / "scripts" / "search.py").read_text(encoding="utf-8")
    # 宽限值改为调用期解析（导入期读 env 已进 env_binding 门禁红灯），
    # 因此钉住的是调用点，模块级常量必须已经不存在。
    import search as search_mod
    assert "_local_seek_grace_s()" in src
    assert not hasattr(search_mod, "_LOCAL_SEEK_GRACE_S")
    assert 'result.get("cached")' in src
    # 只允许一个预等待点走 deadline；合并阶段必须复用 _local_seek_results，不得再等一次
    assert src.count("_local_deadline - time.monotonic()") == 1
    assert "_local_seek_results is not None" in src
    # 宽限窗必须显著小于常规超时（快路径保护语义）
    assert search_mod._local_seek_grace_s() < search_mod._LOCAL_SEEK_TIMEOUT_S / 4
