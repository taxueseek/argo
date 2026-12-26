#!/usr/bin/env python3
"""test_local_doc_index.py — Markdown 真源 + 可重建 SQLite FTS5 本地文档索引单测。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import local_doc_index as ldi  # noqa: E402
import local_seek  # noqa: E402


def test_chunk_markdown_preserves_hierarchy_and_lines():
    md = (
        "# 总纲\n"
        "引言内容。\n"
        "## 检索层\n"
        "这里使用 FTS5 索引。\n"
        "### 中文分词\n"
        "逐字拆分适配 unicode61。\n"
        "## 排序层\n"
        "使用 BM25 与 RRF。\n"
    )
    chunks = ldi.chunk_markdown(md, "guide.md")
    assert [(c["heading"], c["line_start"]) for c in chunks] == [
        ("总纲", 1),
        ("总纲 > 检索层", 3),
        ("总纲 > 检索层 > 中文分词", 5),
        ("总纲 > 排序层", 7),
    ]


def test_cjk_english_search_and_heading_boost(tmp_path):
    db = tmp_path / "idx.db"
    corpus = tmp_path / "notes"
    corpus.mkdir()
    body_only = corpus / "body_only.md"
    body_only.write_text("# 常规说明\n正文里顺便提到了 熔断器 一次。\n", encoding="utf-8")
    heading_hit = corpus / "heading_hit.md"
    heading_hit.write_text(
        "# 架构\n背景说明。\n\n## 熔断器设计\n详细描述状态转换。\n",
        encoding="utf-8",
    )

    res = ldi.search_docs("熔断器", corpus, max_results=5, db_path=db)
    assert res["mode"] == "fts5"
    assert res["added"] == 2
    assert len(res["results"]) == 2
    assert res["results"][0]["path"] == str(heading_hit.resolve())
    assert res["results"][0]["heading"] == "架构 > 熔断器设计"
    assert res["results"][0]["line"] == 4


def test_exact_matching_line_inside_section(tmp_path):
    db = tmp_path / "idx.db"
    corpus = tmp_path / "docs"
    corpus.mkdir()
    doc = corpus / "spec.md"
    doc.write_text(
        "# 规范\n"
        "第一行背景。\n"
        "第二行背景。\n"
        "关键条款：quota exhausted 触发降级。\n"
        "第五行结语。\n",
        encoding="utf-8",
    )
    res = ldi.search_docs("quota exhausted", corpus, db_path=db)
    assert res["total"] == 1
    hit = res["results"][0]
    assert hit["line"] == 4
    assert "quota exhausted" in hit["snippet"]


def test_incremental_sync_reuse_update_and_prune(tmp_path):
    db = tmp_path / "idx.db"
    corpus = tmp_path / "vault"
    corpus.mkdir()
    note = corpus / "a.md"
    note.write_text("# 笔记\n初始内容：量子计算。\n", encoding="utf-8")
    old_raw = note.read_bytes()

    r1 = ldi.search_docs("量子计算", corpus, db_path=db)
    assert r1["added"] == 1 and r1["total"] == 1
    # 源文件真源不被改动
    assert note.read_bytes() == old_raw

    # 未变化再次查询：零增量
    r2 = ldi.search_docs("量子计算", corpus, db_path=db)
    assert r2["added"] == 0 and r2["updated"] == 0 and r2["reused"] == 0 and r2["pruned"] == 0

    # 仅 touch mtime、内容不变：命中 content_hash 复用，不重建块
    future = time.time() + 10
    os.utime(note, (future, future))
    r3 = ldi.search_docs("量子计算", corpus, db_path=db)
    assert r3["reused"] == 1 and r3["updated"] == 0 and r3["total"] == 1

    # 内容真正修改：旧词消失、新词可查
    note.write_text("# 笔记\n更新内容：星际航行。\n", encoding="utf-8")
    future2 = future + 10
    os.utime(note, (future2, future2))
    r4 = ldi.search_docs("星际航行", corpus, db_path=db)
    assert r4["updated"] == 1 and r4["total"] == 1
    r5 = ldi.search_docs("量子计算", corpus, db_path=db)
    assert r5["total"] == 0

    # 删除文件：无幽灵命中
    note.unlink()
    r6 = ldi.search_docs("星际航行", corpus, db_path=db)
    assert r6["pruned"] == 1 and r6["total"] == 0


def test_corrupt_db_rebuilds_cleanly(tmp_path):
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"this is definitely not a valid sqlite database")
    corpus = tmp_path / "kb"
    corpus.mkdir()
    (corpus / "recover.md").write_text("# 灾备\n损坏后可自动重建索引。\n", encoding="utf-8")

    res = ldi.search_docs("自动重建", corpus, db_path=db)
    assert res["total"] == 1
    assert res["added"] == 1


def test_skips_ignored_dirs_and_oversized_files(tmp_path):
    db = tmp_path / "idx.db"
    corpus = tmp_path / "repo"
    (corpus / ".git").mkdir(parents=True)
    (corpus / ".git" / "ignored.md").write_text("# git\nsecret_token_xyz\n", encoding="utf-8")
    (corpus / "node_modules").mkdir()
    (corpus / "node_modules" / "pkg.md").write_text("# nm\nsecret_token_xyz\n", encoding="utf-8")
    (corpus / "big.txt").write_text("secret_token_xyz\n" + ("a" * (ldi.MAX_FILE_BYTES + 10)), encoding="utf-8")
    (corpus / "ok.md").write_text("# ok\nsecret_token_xyz\n", encoding="utf-8")

    res = ldi.search_docs("secret_token_xyz", corpus, db_path=db)
    assert res["scanned"] == 1
    assert [Path(r["path"]).name for r in res["results"]] == ["ok.md"]


def test_adversarial_queries_and_errors(tmp_path):
    db = tmp_path / "idx.db"
    corpus = tmp_path / "adv"
    corpus.mkdir()
    (corpus / "q.md").write_text('# 测试\n包含 "foo" AND (bar) 特殊符号。\n', encoding="utf-8")

    res = ldi.search_docs('"foo" AND (bar OR *baz)', corpus, db_path=db)
    assert res["total"] == 1

    with pytest.raises(ValueError):
        ldi.search_docs("   ", corpus, db_path=db)
    with pytest.raises(FileNotFoundError):
        ldi.search_docs("foo", tmp_path / "does_not_exist", db_path=db)


def test_local_seek_uses_fts5_and_honors_disable_flag(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("ARGO_STATE_DIR", str(state_dir))
    corpus = tmp_path / "proj"
    corpus.mkdir()
    (corpus / "arch.md").write_text("# 架构说明\n本机 SQLite FTS5 加速检索。\n", encoding="utf-8")

    monkeypatch.setenv("ARGO_LOCAL_DOC_INDEX", "1")
    payload = local_seek.seek_query_payload("FTS5", str(corpus), max_n=5, exact=False, mode="text")
    assert payload is not None
    assert payload["mode"] == "fts5"
    assert len(payload["results"]) == 1
    hits = local_seek._payload_to_hits(payload, 5, "k")
    assert hits[0]["score"] == 0.9

    monkeypatch.setenv("ARGO_LOCAL_DOC_INDEX", "0")
    off_payload = local_seek.seek_query_payload("FTS5", str(corpus), max_n=5, exact=False, mode="text")
    assert off_payload is None or off_payload.get("mode") != "fts5"


def test_prune_stale_and_deleted_roots_and_vacuum(tmp_path):
    db = tmp_path / "idx.db"
    gone = tmp_path / "gone"
    stale = tmp_path / "stale"
    fresh = tmp_path / "fresh"
    for d in (gone, stale, fresh):
        d.mkdir()
        (d / "doc.md").write_text("# 主题\n可回收测试文本 " + ("x" * 2048), encoding="utf-8")

    for d in (gone, stale, fresh):
        ldi.search_docs("可回收测试文本", d, db_path=db)

    # 删除 gone 目录，并把 stale 目录访问时间拨到 40 天前
    import shutil
    shutil.rmtree(gone)
    old_ts = time.time() - 40 * 86400
    conn = ldi.open_index(db)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        (f"{ldi._ROOT_ACCESS_PREFIX}{stale.resolve()}", str(old_ts)),
    )
    conn.commit()
    res = ldi.prune_stale_roots(conn, max_age_days=30, force_vacuum=True)
    conn.close()

    assert str(gone.resolve()) in res["pruned_roots"]
    assert str(stale.resolve()) in res["pruned_roots"]
    assert str(fresh.resolve()) not in res["pruned_roots"]
    assert res["pruned_docs"] == 2
    assert res["vacuumed"] is True

    st = ldi.index_stats(db)
    assert st["docs"] == 1
    assert st["roots"] == [str(fresh.resolve())]


def test_auto_prune_runs_only_when_interval_elapsed(tmp_path):
    db = tmp_path / "idx.db"
    gone = tmp_path / "gone"
    fresh = tmp_path / "fresh"
    gone.mkdir()
    fresh.mkdir()
    (gone / "a.md").write_text("# 旧\nalpha\n", encoding="utf-8")
    (fresh / "b.md").write_text("# 新\nbeta\n", encoding="utf-8")

    ldi.search_docs("alpha", gone, db_path=db)
    import shutil
    shutil.rmtree(gone)

    # 刚刚执行过自动清理：24 小时内不重复扫描历史根目录
    ldi.search_docs("beta", fresh, db_path=db)
    assert ldi.index_stats(db)["docs"] == 2

    # 拨回 last_prune_ts 超过 24 小时：下次 search_docs 自动清理已删根目录
    conn = ldi.open_index(db)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        (ldi._LAST_PRUNE_KEY, str(time.time() - ldi.AUTO_PRUNE_INTERVAL_S - 60)),
    )
    conn.commit()
    conn.close()

    ldi.search_docs("beta", fresh, db_path=db)
    st = ldi.index_stats(db)
    assert st["docs"] == 1
    assert st["roots"] == [str(fresh.resolve())]
