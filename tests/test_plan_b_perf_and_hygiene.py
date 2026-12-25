#!/usr/bin/env python3
"""test_plan_b_perf_and_hygiene.py — 方案 B 热路径性能与资源止血回归测试。"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
LOCAL_SEEK_SCRIPTS = ROOT / "sub-skills" / "local-seek" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_seek_multihop_respects_argo_state_dir(tmp_path, monkeypatch):
    """seek_multihop 必须优先遵循 ARGO_STATE_DIR，防止测试/隔离态泄漏到 ~/.cache/argo。"""
    if str(LOCAL_SEEK_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(LOCAL_SEEK_SCRIPTS))
    import seek_multihop

    state_dir = tmp_path / "isolated-state"
    monkeypatch.setenv("ARGO_STATE_DIR", str(state_dir))
    monkeypatch.delenv("ARGO_CACHE_DIR", raising=False)
    sub = seek_multihop._cache_subdir()
    assert str(sub).startswith(str(state_dir)), f"未隔离到 ARGO_STATE_DIR: {sub}"


def test_seek_multihop_prunes_dead_root_dbs(tmp_path, monkeypatch):
    """sync_index 时应顺手回收原根目录已不存在的死库，避免无界堆积。"""
    if str(LOCAL_SEEK_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(LOCAL_SEEK_SCRIPTS))
    import seek_multihop

    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("ARGO_CACHE_DIR", raising=False)

    dead_root = tmp_path / "dead_repo"
    dead_root.mkdir()
    (dead_root / "note.md").write_text("alpha beta gamma delta epsilon zeta eta theta", encoding="utf-8")
    dead_info = seek_multihop.sync_index(str(dead_root))
    dead_db = Path(dead_info["db_path"])
    assert dead_db.exists()

    # 删除 dead_root 后再同步另一个有效目录，应自动清理 dead_db
    (dead_root / "note.md").unlink()
    dead_root.rmdir()

    live_root = tmp_path / "live_repo"
    live_root.mkdir()
    (live_root / "doc.md").write_text("live repository content with enough words for passage", encoding="utf-8")
    # 清除节流标记以模拟超过 1 小时清扫窗口，再同步新目录应回收死库
    stamp = dead_db.parent / ".last_prune"
    if stamp.exists():
        stamp.unlink()
    seek_multihop.sync_index(str(live_root))
    assert not dead_db.exists(), f"死根数据库未被回收: {dead_db}"


def test_mcp_launch_no_getenv_fallback_when_print_succeeds(tmp_path):
    """launchctl print 退出码为 0 但输出为空时，不应回退逐键 spawn launchctl getenv。"""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    log_file = tmp_path / "launchctl.log"

    fake_lc = fake_bin / "launchctl"
    fake_lc.write_text(
        f"#!/bin/sh\n"
        f"echo \"$@\" >> \"{log_file}\"\n"
        f"if [ \"$1\" = \"print\" ]; then\n"
        f"  echo \"gui/501 = {{\"\n"
        f"  echo \"  environment = {{\"\n"
        f"  echo \"  }}\"\n"
        f"  echo \"}}\"\n"
        f"  exit 0\n"
        f"fi\n"
        f"exit 0\n",
        encoding="utf-8",
    )
    fake_lc.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    subprocess.run(
        ["bash", str(SCRIPTS / "mcp_launch.sh")],
        input="",
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    calls = log_file.read_text(encoding="utf-8").splitlines() if log_file.exists() else []
    getenv_calls = [c for c in calls if c.startswith("getenv ")]
    assert len(getenv_calls) == 0, f"launchctl print 成功后仍触发了 {len(getenv_calls)} 次 getenv"


def test_daemon_concurrent_allows_matching_process_env(monkeypatch):
    """req['env'] 仅包含与 daemon 当前 os.environ 一致的键时，应命中 DAEMON_CONCURRENT 并发路径。"""
    import daemon

    monkeypatch.setenv("ARGO_TEST_SAME_KEY", "same_val")
    req_same = {"script": "clarify", "args": [], "env": {"ARGO_TEST_SAME_KEY": "same_val"}}
    mod = daemon._resolve_concurrent_module("clarify", req_same)
    assert mod is not None, "与进程环境一致的 req['env'] 不应阻止并发快路径"

    req_diff = {"script": "clarify", "args": [], "env": {"ARGO_TEST_SAME_KEY": "other_val"}}
    mod_diff = daemon._resolve_concurrent_module("clarify", req_diff)
    assert mod_diff is None, "与进程环境存在差异的 req['env'] 必须退回串行锁隔离"


def test_fulltext_finalize_gates_once_not_thrice(tmp_path, monkeypatch):
    """finalize_delivery 对同一正文只应做 1 次 gate_delivery 安全门扫描，而非 2-3 次。"""
    import fulltext_store

    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    calls = [0]
    orig = fulltext_store.gate_delivery

    def spy(text):
        calls[0] += 1
        return orig(text)

    monkeypatch.setattr(fulltext_store, "gate_delivery", spy)
    raw = (
        "# Table of Contents\n- [A](#a)\n- [B](#b)\n- [C](#c)\n\n"
        + ("Python asyncio event loop documentation and examples. " * 200)
    )
    res = {"url": "https://example.com/doc", "title": "Doc", "content": raw, "success": True}
    out = fulltext_store.finalize_delivery("https://example.com/doc", res, max_chars=2000)
    assert out.get("full_text_path")
    assert calls[0] == 1, f"期望 1 次 gate_delivery，实际 {calls[0]} 次"


def test_fetch_v3_md_variant_host_negative_cache(tmp_path, monkeypatch):
    """同域名首次 .md 变体未命中后应写入负缓存，后续同域名不同路径不再发无效探测 RTT。"""
    import fetch_lane_planner as flp
    import fetch_v3
    import robots_guard

    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    flp.reset_lane_memory()
    monkeypatch.delenv("ARGO_FETCH_MD_VARIANT", raising=False)
    monkeypatch.setattr(robots_guard, "robots_blocked", lambda url, timeout=5.0: False)

    probe_calls = []

    def fake_http(url, max_chars=8000, timeout=8.0, allow_markdown=True):
        return {
            "url": url,
            "content": "Clean HTML article body. " * 40,
            "html": "<html><body><p>Clean HTML article body.</p></body></html>",
            "title": "Test",
            "length": 1000,
            "success": True,
            "error": "",
            "fetch_method": "http",
        }

    def fake_md_probe(url, max_chars=8000, timeout=8.0):
        probe_calls.append(url)
        return None

    monkeypatch.setattr(fetch_v3, "_http_fetch", fake_http)
    monkeypatch.setattr(fetch_v3, "_md_variant_fetch", fake_md_probe)

    fetch_v3.fetch_v3("https://news.example.org/post-1", skip_cache=False)
    fetch_v3.fetch_v3("https://news.example.org/post-2", skip_cache=False)
    assert len(probe_calls) == 1, f"同域名二次抓取仍重复发了 .md 探测: {probe_calls}"


def test_sqlite_cache_reuses_thread_local_connection(tmp_path):
    """SQLiteCache 同线程多次 get 应复用连接而非每次重建。"""
    from cache import SQLiteCache

    c = SQLiteCache(db_path=str(tmp_path / "cache.db"))
    c.set("k1", "q1", "eng1", 5, {"ok": True}, ttl=60, mode="auto")
    conn_ids = set()
    with c._conn() as conn1:
        conn_ids.add(id(conn1))
    with c._conn() as conn2:
        conn_ids.add(id(conn2))
    assert len(conn_ids) == 1, f"同线程两次借用未复用连接: {conn_ids}"
    c.close()


def test_tail_completion_merge_updates_count_truncates_and_filters(tmp_path):
    """_merge_into_cache 应过滤排除词、更新 count、按 max_results 截断并用真实延迟记账。"""
    import tail_completion as tc

    saved = {}

    class DummyCache:
        def get(self, *a, **kw):
            return {
                "results": [
                    {"title": "Keep 1", "url": "https://a.com/1", "score": 0.9},
                    {"title": "Keep 2", "url": "https://a.com/2", "score": 0.8},
                ],
                "count": 2,
                "engines_used": ["fast_eng"],
            }

        def set(self, query, eng, max_results, payload, **kw):
            saved["payload"] = payload

    job = {
        "query": "python",
        "cache_engine_key": "fast_eng,slow_eng",
        "max_results": 3,
        "domain": "general",
        "mode": "auto",
        "depth": "fast",
        "decision": {"operators": {"exclude_terms": ["spam"]}},
        "cache": DummyCache(),
    }
    goods = [
        {"title": "spam junk", "url": "https://b.com/spam", "snippet": "spam here", "score": 0.95},
        {"title": "Good 3", "url": "https://b.com/3", "snippet": "clean", "score": 0.7},
        {"title": "Good 4", "url": "https://b.com/4", "snippet": "clean", "score": 0.6},
    ]
    tc._merge_into_cache("slow_eng", goods, job)
    p = saved.get("payload")
    assert p is not None
    urls = [r["url"] for r in p["results"]]
    assert "https://b.com/spam" not in urls, "未过滤 exclude_terms"
    assert len(p["results"]) == 3, f"超过 max_results=3: {len(p['results'])}"
    assert p["count"] == len(p["results"]), f"count={p['count']} 与结果数不一致"


def test_tail_completion_cold_cli_skips_blocking_atexit(monkeypatch):
    """非 daemon 冷 CLI 退出不应阻塞 wait_for_completion 吃掉早停收益。"""
    import tail_completion as tc

    monkeypatch.setattr(tc, "_DAEMON_MODE", False)
    assert not tc._should_wait_on_exit(), "冷 CLI 退出不应阻塞等待被早停放弃的慢源"
    tc.set_daemon_mode(True)
    assert tc._should_wait_on_exit(), "Daemon 进程内应保留后台收割等待"
    tc.set_daemon_mode(False)
