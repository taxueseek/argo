#!/usr/bin/env python3
"""test_seek_trigram.py — 跨平台轻量 Trigram 候选索引单元测试。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

SEEK_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SEEK_DIR) not in sys.path:
    sys.path.insert(0, str(SEEK_DIR))

import seek_trigram  # noqa: E402


def test_trigram_build_and_exact_cold_query(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "alpha.py").write_text("def combo_policy_stamp():\n    return 'ok'\n", encoding="utf-8")
    (repo / "doc.md").write_text("# 架构说明\n本文介绍跨平台本地检索方案。\n", encoding="utf-8")
    (repo / "ignored.bin").write_bytes(b"\x00\x01\x02combo_policy_stamp")

    stats = seek_trigram.build_index(repo)
    assert stats["files"] == 2
    assert stats["size_kb"] > 0

    # 英文标识符冷查
    hits_en = seek_trigram.content_candidates("combo_policy_stamp", repo)
    assert hits_en is not None and len(hits_en) == 1
    assert hits_en[0][0].endswith("alpha.py")
    assert hits_en[0][1] == 1
    assert "combo_policy_stamp" in hits_en[0][2]

    # 中文文档冷查
    hits_zh = seek_trigram.content_candidates("本地检索", repo)
    assert hits_zh is not None and len(hits_zh) == 1
    assert hits_zh[0][0].endswith("doc.md")
    assert hits_zh[0][1] == 2

    # 必不命中：直接返回空列表 []（而非 None 回退 rg）
    hits_miss = seek_trigram.content_candidates("nonexistent_xyz_token_999", repo)
    assert hits_miss == []


def test_trigram_invalidates_when_root_mtime_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("hello_world_token = 1\n", encoding="utf-8")
    seek_trigram.build_index(repo)
    assert len(seek_trigram.content_candidates("hello_world_token", repo) or []) == 1

    # 强制让缓存检查窗口到期并修改目录 mtime
    real = os.path.realpath(repo)
    seek_trigram._MEM_CACHE[real][1].last_check = 0.0
    (repo / "b.py").write_text("hello_world_token = 2\n", encoding="utf-8")
    future = time.time() + 10
    os.utime(repo, (future, future))

    # 检测到目录变化时必须返回 None，由调用方回退 rg 保证零陈旧
    assert seek_trigram.content_candidates("hello_world_token", repo) is None
