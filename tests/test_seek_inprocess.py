#!/usr/bin/env python3
"""tests/test_seek_inprocess.py — seek 进程内化（2026-09-29 H2）。

守四件事：
  1. seek.run_query 进程内核心与 CLI 行为等价（JSON/outline/lines/无匹配
     四种模式的输出与退出码；CLI 真子进程行为由 test_seek_dot_mode 等
     既有用例覆盖，此处锁 run_query ↔ main 的一致性）
  2. time_budget 下传：进程内调用的超时约束真实生效（防挂死占死单线程
     executor——子进程可硬杀，线程不可杀）
  3. _run_local_seek 进程内优先、子进程回退（能力不回退，只是慢）
  4. seek_query_payload 公共入口（include-local 与 MCP argo_local_search
     共用同一实现，单一来源）
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SEEK = ROOT / "sub-skills" / "local-seek" / "scripts" / "seek.py"
for p in (ROOT / "scripts",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import local_seek  # noqa: E402
from seek_locator import resolve_seek_py  # noqa: E402

SCRIPTS = ROOT / "scripts"


@pytest.fixture(autouse=True)
def _clean_caches(tmp_path, monkeypatch):
    # 隔离进程内与落盘两层缓存（测试不得写生产缓存文件）
    monkeypatch.setattr(local_seek, "_seek_disk_cache_path",
                        lambda: tmp_path / "local_seek_cache.json")
    local_seek._LOCAL_SEEK_CACHE.clear()
    yield
    local_seek._LOCAL_SEEK_CACHE.clear()


def _seek_module():
    mod = local_seek._load_seek_module(str(SEEK))
    assert mod is not None
    return mod


# ── 1. run_query 与 CLI 等价 ──────────────────────────────────────────────────

def test_run_query_json_mode_parity():
    text, rc = _seek_module().run_query(
        ["cache_key", "--json", "--max", "3", "--path", str(SCRIPTS)])
    assert rc == 0
    payload = json.loads(text)
    assert payload["count"] >= 1
    assert payload["engine"] == "rg"


def test_run_query_no_match_rc1():
    text, rc = _seek_module().run_query(
        ["zzz_nonexistent_xyz_98765", "--path", str(SCRIPTS)])
    assert rc == 1
    assert text.startswith("local-seek: 未找到匹配")


def test_run_query_outline_and_lines_modes():
    text, rc = _seek_module().run_query(["--outline", str(SEEK)])
    assert rc == 0 and "结构" in text
    text, rc = _seek_module().run_query(["--lines", "1-3", str(SEEK)])
    assert rc == 0 and "第 1-3 行" in text


def test_run_query_no_args_returns_help():
    text, rc = _seek_module().run_query([])
    assert rc == 0
    assert "usage" in text.lower()


def test_main_prints_run_query_text(capsys):
    """main = print(run_query) + rc：CLI 壳与进程内核心语义一致。

    不做逐字节对照，且查询必须选**命中数低于收集上限**的——cap 截断下
    「哪些命中进池」是遍历序依赖的（既有设计），两次独立运行本就不保证
    同一集合。`_SEEK_MODULE_CACHE` 全仓仅 local_seek.py 数处命中，确定。
    """
    argv = ["_SEEK_MODULE_CACHE", "--json", "--max", "3", "--path", str(SCRIPTS)]
    direct_text, direct_rc = _seek_module().run_query(argv)
    main_rc = _seek_module().main(argv)
    captured = capsys.readouterr()
    assert main_rc == direct_rc == 0
    a, b = json.loads(direct_text), json.loads(captured.out)
    assert a["query"] == b["query"] and a["count"] == b["count"] >= 1
    _sig = lambda rs: sorted((r["path"], r["line"]) for r in rs)  # noqa: E731
    assert _sig(a["results"]) == _sig(b["results"])


# ── 2. time_budget 下传 ──────────────────────────────────────────────────────

def test_time_budget_actually_bounds_search():
    """预算 0.1ms 必然掐死 rg → 报错路径返回 rc1（证明下传真实生效）。"""
    text, rc = _seek_module().run_query(
        ["cache_key", "--json", "--max", "3", "--path", str(SCRIPTS)],
        time_budget=0.0001)
    assert rc == 1
    assert "rg" in text


# ── 3. _run_local_seek 进程内优先 + 子进程回退 ────────────────────────────────

def test_run_local_seek_inprocess_returns_scored_hits():
    hits = local_seek._run_local_seek("cache_key", 3, search_dir=str(SCRIPTS))
    assert len(hits) == 3
    assert hits[0]["score"] == 0.9
    assert hits[0]["source"] == "local_files"
    assert hits[0]["url"].startswith("file://")


def test_run_local_seek_falls_back_to_subprocess(monkeypatch):
    """进程内执行炸掉时回退子进程，命中不丢（能力不回退）。"""
    seek_py = resolve_seek_py()
    mod = local_seek._load_seek_module(seek_py)

    def _boom(*a, **k):
        raise RuntimeError("simulated in-process failure")

    monkeypatch.setattr(mod, "run_query", _boom)
    hits = local_seek._run_local_seek("cache_key", 3, search_dir=str(SCRIPTS))
    assert len(hits) == 3
    assert hits[0]["score"] == 0.9


# ── 4. 公共入口 ──────────────────────────────────────────────────────────────

def test_seek_query_payload_shared_entry():
    payload = local_seek.seek_query_payload("cache_key", str(SCRIPTS), 2)
    assert payload is not None
    assert payload["count"] == 2
    assert payload["mode"] == "fast"


def test_seek_query_payload_exact_flag_passthrough():
    payload = local_seek.seek_query_payload("cache_key", str(SCRIPTS), 2,
                                            exact=True)
    assert payload is not None  # --exact 透传不炸


def test_run_local_seek_no_match_does_not_rerun_subprocess(monkeypatch):
    """0 命中时 seek.run_query 返回 ('local-seek: 未找到匹配...', 1)，
    必须直接产出空结果并写缓存，不得回退子进程二次重跑（消除双跑税）。"""
    called = []
    monkeypatch.setattr(local_seek, "_seek_query_subprocess",
                        lambda *a, **k: called.append(a) or None)
    hits = local_seek._run_local_seek("zzz_nonexistent_xyz_98765", 3,
                                      search_dir=str(SCRIPTS), echo=False)
    assert hits == []
    assert called == []


def test_run_local_seek_surfaces_missing_rg_grep_warning(monkeypatch):
    """Windows 等无 rg/grep 环境下，seek.run_query 返回工具缺失说明，
    _run_local_seek 必须把原因写入结构化告警且不无意义重跑子进程。"""
    seek_py = resolve_seek_py()
    mod = local_seek._load_seek_module(seek_py)
    monkeypatch.setattr(
        mod, "run_query",
        lambda *a, **k: ("local-seek: 本机无 rg 与 grep 可用，请安装 ripgrep", 1),
    )
    called = []
    monkeypatch.setattr(local_seek, "_seek_query_subprocess",
                        lambda *a, **k: called.append(a) or None)
    local_seek.drain_search_warnings()
    hits = local_seek._run_local_seek("any_query", 3,
                                      search_dir=str(SCRIPTS), warn=True, echo=False)
    assert hits == []
    assert called == []
    warns = local_seek.drain_search_warnings()
    assert any("ripgrep" in w for w in warns)


def test_local_seek_adapter_prefers_inprocess_unless_env_set(monkeypatch):
    """local_seek_adapter._run_seek 默认先走进程内，设 ARGO_SEEK_SUBPROCESS=1 才改回子进程，且失败均回退。"""
    import local_seek_adapter

    monkeypatch.delenv("ARGO_SEEK_SUBPROCESS", raising=False)
    calls = []

    def fake_inprocess(seek_py, argv, budget_s=8.0):
        calls.append(("inprocess", list(argv)))
        return {"ok": True, "hits": ["inproc"]}

    def fake_subprocess(seek_py, argv, timeout_s=15.0):
        calls.append(("subprocess", list(argv)))
        return {"ok": True, "hits": ["sub"]}

    monkeypatch.setattr(local_seek_adapter, "_run_seek_inprocess", fake_inprocess)
    monkeypatch.setattr(local_seek_adapter, "_run_seek_subprocess", fake_subprocess)

    res = local_seek_adapter._run_seek(["foo"])
    assert res == {"ok": True, "hits": ["inproc"]}
    assert calls == [("inprocess", ["foo"])]

    calls.clear()
    monkeypatch.setenv("ARGO_SEEK_SUBPROCESS", "1")
    res_sub = local_seek_adapter._run_seek(["bar"])
    assert res_sub == {"ok": True, "hits": ["sub"]}
    assert calls == [("subprocess", ["bar"])]

    calls.clear()
    monkeypatch.delenv("ARGO_SEEK_SUBPROCESS", raising=False)
    monkeypatch.setattr(local_seek_adapter, "_run_seek_inprocess",
                        lambda *a, **k: calls.append(("inprocess",)) or None)
    res_fallback = local_seek_adapter._run_seek(["baz"])
    assert res_fallback == {"ok": True, "hits": ["sub"]}
    assert calls == [("inprocess",), ("subprocess", ["baz"])]


def test_local_seek_adapter_inprocess_end_to_end_without_mocks(monkeypatch):
    """不打桩 _resolve_seek 与 _run_seek_inprocess，验证 resolve_seek_py() 返回 str 时真跑通。"""
    import local_seek_adapter

    monkeypatch.delenv("ARGO_SEEK_SUBPROCESS", raising=False)
    monkeypatch.setattr(
        local_seek_adapter,
        "_run_seek_subprocess",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应回退子进程")),
    )
    data = local_seek_adapter._run_seek(
        ["RATE_LIMIT_COOLDOWNS", "--path", str(SCRIPTS), "--max", "3"]
    )
    assert isinstance(data, dict)
    assert data.get("results"), "真实进程内 local_seek_adapter 应命中结果"


def test_local_seek_adapter_inprocess_does_not_pollute_sys_modules(monkeypatch):
    """进程内加载必须走 local_seek._load_seek_module（模块名 argo_seek_impl），
    不得裸 `import seek` 占住通用模块名——常驻 MCP 进程里后续任何 import seek
    都会命中残留模块（2026-11-15 收口）。"""
    import local_seek_adapter

    monkeypatch.delenv("ARGO_SEEK_SUBPROCESS", raising=False)
    monkeypatch.delitem(sys.modules, "seek", raising=False)
    monkeypatch.setattr(
        local_seek_adapter,
        "_run_seek_subprocess",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应回退子进程")),
    )
    local_seek_adapter._run_seek(
        ["RATE_LIMIT_COOLDOWNS", "--path", str(SCRIPTS), "--max", "1"]
    )
    assert "seek" not in sys.modules, "裸 import seek 污染了 sys.modules"


def test_local_seek_adapter_swallows_narrow_whitelist_miss(monkeypatch):
    """进程内执行抛白名单外异常（seek.py 的 outline/lines/git 分支无顶层 try）
    必须吞掉返回 None 交回退链，不得穿透到 CLI 引擎调用方。"""
    import local_seek
    import local_seek_adapter

    def _boom(argv, time_budget=None):
        raise KeyError("simulated non-whitelisted failure")

    fake = types.ModuleType("argo_seek_impl")
    fake.run_query = _boom
    monkeypatch.setattr(local_seek, "_load_seek_module", lambda p: fake)

    assert local_seek_adapter._run_seek_inprocess(
        str(SEEK), ["whatever"]) is None


def test_grep_fallback_reranks_definition_rows(tmp_path):
    """grep 保底路径必须与 rg 路径同款收尾：定义行不能被字典序靠前的调用行挤掉。"""
    seek = _seek_module()
    (tmp_path / "aaa_caller.py").write_text(
        "from route import target_fn\nx = target_fn()\ny = target_fn()\n", encoding="utf-8")
    (tmp_path / "zzz_def.py").write_text(
        "def target_fn():\n    return 1\n", encoding="utf-8")
    args = types.SimpleNamespace(
        exact=True, context=0, count=False, dot=False, symbol=False,
        query="target_fn")
    results, err, _mode = seek._run_grep_fallback(
        args, ["target_fn"], True, tmp_path, [], [], 1, timeout=10.0)
    assert not err
    assert results, "grep 保底路径没有返回命中"
    assert "zzz_def.py" in str(results[0][0])


