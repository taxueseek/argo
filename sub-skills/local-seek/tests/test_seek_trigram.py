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


def test_trigram_single_file_path_never_builds_empty_index(tmp_path, monkeypatch):
    """单文件 --path 查询必须直接返回 None 回退 rg，不得写出空索引导致后续永久返回 []。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    f = tmp_path / "single.py"
    f.write_text("unique_single_file_symbol = 42\n", encoding="utf-8")
    seek_trigram.build_index(f)
    assert seek_trigram.content_candidates("unique_single_file_symbol", f) is None


def test_trigram_detects_edit_to_existing_file_in_subdir(tmp_path, monkeypatch):
    """编辑子目录中已有文件（根目录 mtime 不变）必须失效回退 rg，不得返回假阴性 []。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    sub = repo / "pkg"
    sub.mkdir(parents=True)
    target = sub / "mod.py"
    target.write_text("initial_symbol = 1\n", encoding="utf-8")
    seek_trigram.build_index(repo)
    assert seek_trigram.content_candidates("brand_new_added_symbol", repo) == []

    # 编辑已有文件（不改根目录 mtime）并让检查窗口到期
    real = os.path.realpath(repo)
    seek_trigram._MEM_CACHE[real][1].last_check = 0.0
    target.write_text("initial_symbol = 1\nbrand_new_added_symbol = 2\n", encoding="utf-8")
    future = time.time() + 10
    os.utime(target, (future, future))

    # 必须检测到文件变化返回 None（交由 rg 查出新符号），不得假阴性返回 []
    assert seek_trigram.content_candidates("brand_new_added_symbol", repo) is None


def test_trigram_incomplete_index_falls_back_instead_of_false_negative(tmp_path, monkeypatch):
    """索引因大小或数量上限跳过文件时（incomplete），未命中必须返回 None 回退 rg 而非 []。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(seek_trigram, "_MAX_FILES", 1)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("alpha_token = 1\n", encoding="utf-8")
    (repo / "b.py").write_text("beta_only_token = 2\n", encoding="utf-8")
    seek_trigram.build_index(repo)
    # beta_only_token 在被截断跳过的 b.py 中：不得返回 []，必须返回 None 回退 rg
    assert seek_trigram.content_candidates("beta_only_token", repo) is None


def test_trigram_load_rejects_truncated_posting_payload(tmp_path):
    """截断的 .zidx 文件必须返回 None，不得静默加载不完整的 posting list。"""
    import array, json, struct, zlib
    meta = json.dumps({"root": str(tmp_path), "stamp": [1, 0], "built_at": 1.0, "files": [], "pruned": []}).encode("utf-8")
    # 声明 10 个 uint32 (40 字节)，实际只给 8 字节（4 的倍数）
    body = struct.pack("<I", len(meta)) + meta + struct.pack("<I", 1) + struct.pack("<II", 0x616263, 10) + b"\x00" * 8
    p = tmp_path / "corrupt.zidx"
    p.write_bytes(seek_trigram._MAGIC + zlib.compress(body, level=1))
    assert seek_trigram._TrigramIndex.load(p) is None
