#!/usr/bin/env python3
"""Plan B 2026-12-28 止血、观测隔离、载荷裁剪与本地缓存收口回归测试。"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def test_usage_log_blocks_recovery_fixture_and_unexplicit_pytest(tmp_path, monkeypatch):
    import usage_log

    log_dir = tmp_path / "usage_log"
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(log_dir))
    monkeypatch.delenv("ARGO_USAGE_LOG", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_dummy")
    # 未显式设 ARGO_USAGE_LOG=1 时，pytest 下默认禁写
    assert usage_log.emit("query", {"query": "q", "engines_used": ["arxiv"]}) is False

    # 显式开启后，recovery 流仍须拦截 follower0/leader 等夹具引擎名
    monkeypatch.setenv("ARGO_USAGE_LOG", "1")
    assert usage_log.emit("recovery", {
        "query": "q",
        "engines_tried": ["follower0", "follower1", "leader"],
        "recovered": False,
    }) is False
    assert usage_log.emit("recovery", {
        "query": "q",
        "engines_tried": ["arxiv"],
        "recovered": False,
    }) is True


def test_badcase_ledger_skips_all_skipped_empty_and_clean_half_open(tmp_path, monkeypatch):
    import badcase_ledger

    state_dir = tmp_path / "state"
    log_dir = state_dir / "usage_log"
    log_dir.mkdir(parents=True)
    monkeypatch.setenv("ARGO_STATE_DIR", str(state_dir))
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(log_dir))

    (log_dir / "query.jsonl").write_text(
        json.dumps({
            "ts": "2026-12-28T15:33:22+08:00",
            "query": "HyDE",
            "count": 0,
            "mode": "auto",
            "engines_used": ["arxiv", "openalex"],
            "engine_skips": {
                "arxiv": "skipped-circuit-open: rate_limit_cooldown",
                "openalex": "skipped-circuit-open: rate_limit_cooldown",
            },
        }) + "\n",
        encoding="utf-8",
    )
    (state_dir / "circuit_breaker.json").write_text(
        json.dumps({
            "engines": {
                "contextdev": {"state": "half_open", "failures": 0, "opens": 0},
                "doaj": {"state": "open", "failures": 5, "opens": 3, "opened_at": time.time()},
            }
        }),
        encoding="utf-8",
    )

    badcase_ledger.ingest()
    stats = badcase_ledger.stats()
    # 跳过导致的零结果保留 empty_result 以便观测自明，但根因须归为 rate_limited 而非 parse_empty
    assert stats["by_kind"].get("empty_result", 0) == 1
    assert stats["by_kind"].get("breaker", 0) == 1
    causes = {c["root_cause"] for c in stats["by_root_cause"]}
    assert "parse_empty" not in causes
    assert "rate_limited" in causes


def test_safe_search_records_failure_note_while_returning_empty_list():
    import engines_base

    @engines_base.safe_search
    def demo_fail_engine(query: str):
        raise ValueError("bad json payload")

    engines_base.pop_failure_note("demo_fail")
    res = demo_fail_engine("hello")
    assert res == []
    note = engines_base.pop_failure_note("demo_fail")
    assert note is not None
    assert note["reason"] == "parse-error"
    assert "bad json payload" in note["detail"]


def test_robots_guard_rejects_html_and_caps_500kib(tmp_path, monkeypatch):
    import robots_guard

    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ARGO_RESPECT_ROBOTS", "1")
    # 用例只测 robots.txt 的 HTML 拒绝与 500 KiB 截断，不该依赖 example.com 子域能否解析：
    # 解析失败时 url_safety.host_is_private 走 fail-closed，check_url 不通过会把
    # _fetch_robots_txt 变成 None 而放行（本机 TUN fake-ip 下恰好不触发，CI 必红）。
    monkeypatch.setattr(robots_guard, "check_url", lambda *a, **k: (True, ""))
    robots_guard.clear_cache()

    fake_html = {
        "status": 200,
        "headers": {"Content-Type": "text/html; charset=utf-8"},
        "text": "<!DOCTYPE html><html><head><title>SPA</title></head></html>",
    }
    with mock.patch("http_client.HttpClient.get", return_value=fake_html):
        assert robots_guard.robots_blocked("https://spa.example.com/page") is False
    # HTML 不得落盘到 robots 目录
    assert not (tmp_path / "robots" / "spa.example.com.txt").exists()

    # 超 500 KiB 的合法 robots.txt 被截断在上限内
    robots_guard.clear_cache()
    big_robots = "User-agent: *\nDisallow: /secret\n" + ("# pad\n" * 120000)
    fake_big = {"status": 200, "headers": {"Content-Type": "text/plain"}, "text": big_robots}
    with mock.patch("http_client.HttpClient.get", return_value=fake_big):
        assert robots_guard.robots_blocked("https://big.example.com/secret") is True
    saved = (tmp_path / "robots" / "big.example.com.txt").read_bytes()
    assert len(saved) <= robots_guard._MAX_ROBOTS_BYTES


def test_local_doc_index_contentless_fts5_and_query(tmp_path):
    import local_doc_index as ldi

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "guide.md").write_text("# 架构说明\n无内容表 FTS5 检索测试内容\n", encoding="utf-8")
    db = tmp_path / "idx.db"

    res = ldi.search_docs("无内容表", docs_dir, db_path=db)
    assert res["results"], "contentless FTS5 应能正常命中并回查 chunks 表"
    assert "guide.md" in res["results"][0]["path"]

    if sqlite3.sqlite_version_info >= (3, 43, 0):
        conn = ldi.open_index(db)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            assert "chunks_fts_content" not in tables
        finally:
            conn.close()


def test_trigram_prune_evicts_excess_and_preserves_keep(tmp_path):
    sys.path.insert(0, str(ROOT / "sub-skills" / "local-seek" / "scripts"))
    import seek_trigram

    cache_dir = tmp_path / "trigram"
    cache_dir.mkdir()
    now = time.time()
    files = []
    for i in range(28):
        p = cache_dir / f"tg-{i:016x}.zidx"
        p.write_bytes(b"TG01" + b"x" * 1024)
        os.utime(p, (now - i * 60, now - i * 60))
        files.append(p)

    # 最老的作为 keep，必须保留；其余超限 24 个的被清理
    keep = files[-1]
    removed = seek_trigram._prune_stale_trigrams(cache_dir, keep=keep, force=True)
    assert removed == 4
    assert keep.exists()
    assert len(list(cache_dir.glob("tg-*.zidx"))) == 24


def test_academic_specs_have_select_and_tight_timeouts():
    import yaml

    cr = yaml.safe_load((ROOT / "engines/specs/crossref.yaml").read_text(encoding="utf-8"))
    oa = yaml.safe_load((ROOT / "engines/specs/openalex.yaml").read_text(encoding="utf-8"))
    aire = yaml.safe_load((ROOT / "engines/specs/openaire.yaml").read_text(encoding="utf-8"))
    assert "select" in cr["extra_params"] and "DOI" in cr["extra_params"]["select"]
    assert "select" in oa["extra_params"] and "doi" in oa["extra_params"]["select"]
    assert aire.get("tier") == "research_only"
    assert aire.get("timeout", 99) <= 8


def test_source_audit_hints_missing_contact_email(monkeypatch):
    import source_audit

    monkeypatch.delenv("ARGO_CONTACT_EMAIL", raising=False)
    rep = source_audit.audit(days=7)
    assert any("ARGO_CONTACT_EMAIL" in str(item.get("reason", "")) for item in rep["info"])
