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


# ── 2026-12-26 第二批加固回归 ────────────────────────────────────────────────

def test_same_mtime_size_middle_edit_detected_by_full_hash(tmp_path, monkeypatch):
    """同 mtime/size 改写中间区域：旧 quick_content_hash 只看头尾 64KB 会漏检。"""
    db = tmp_path / "idx.db"
    corpus = tmp_path / "vault"
    corpus.mkdir()
    doc = corpus / "big.md"
    pad = "x" * 70000
    old = f"# 大文档\n{pad}\nOLDTOKEN_MIDDLE\n{pad}\n"
    doc.write_text(old, encoding="utf-8")
    st0 = doc.stat()
    r1 = ldi.search_docs("OLDTOKEN_MIDDLE", corpus, db_path=db)
    assert r1["total"] == 1

    # 等长改写中间区域并把 mtime 拨回原值：头尾 64KB 未变，旧 quick_content_hash 会误判复用
    new = old.replace("OLDTOKEN_MIDDLE", "NEWTOKEN_MIDDLE")
    assert len(new) == len(old)
    doc.write_text(new, encoding="utf-8")
    os.utime(doc, ns=(st0.st_atime_ns, st0.st_mtime_ns))

    r2 = ldi.search_docs("NEWTOKEN_MIDDLE", corpus, db_path=db)
    assert r2["updated"] == 1, f"中间区域改写未被全文件哈希检出: {r2}"
    assert r2["total"] == 1
    r3 = ldi.search_docs("OLDTOKEN_MIDDLE", corpus, db_path=db)
    assert r3["total"] == 0


def test_incomplete_walk_does_not_prune_unseen_docs(tmp_path, monkeypatch):
    """目录不可读导致扫描不完整时，不得把没扫到的文件当已删除清理。"""
    db = tmp_path / "idx.db"
    corpus = tmp_path / "repo"
    (corpus / "sub").mkdir(parents=True)
    (corpus / "a.md").write_text("# A\nalpha_token\n", encoding="utf-8")
    (corpus / "sub" / "b.md").write_text("# B\nbeta_token\n", encoding="utf-8")
    ldi.search_docs("alpha_token", corpus, db_path=db)
    assert ldi.index_stats(db)["docs"] == 2

    real_walk = os.walk

    def flaky_walk(root, onerror=None, **kw):
        for dirpath, dirnames, filenames in real_walk(root, **kw):
            if os.path.basename(dirpath) == "sub":
                continue
            dirnames[:] = [d for d in dirnames if d != "sub"]
            if onerror is not None:
                onerror(OSError("simulated unreadable subdir"))
            yield dirpath, dirnames, filenames

    monkeypatch.setattr(ldi.os, "walk", flaky_walk)
    r = ldi.search_docs("alpha_token", corpus, db_path=db)
    assert r["pruned"] == 0, f"扫描不完整时误删了未扫到的文档: {r}"
    assert ldi.index_stats(db)["docs"] == 2


def test_single_file_read_error_does_not_abort_sync(tmp_path, monkeypatch):
    """单个文件读取 OSError 只跳过该文件，不得拖垮整次同步。"""
    db = tmp_path / "idx.db"
    corpus = tmp_path / "repo"
    corpus.mkdir()
    (corpus / "bad.md").write_text("# Bad\nbad_token\n", encoding="utf-8")
    (corpus / "good.md").write_text("# Good\ngood_token\n", encoding="utf-8")
    real_read_bytes = Path.read_bytes
    real_read_text = Path.read_text

    def flaky_read_bytes(self):
        if self.name == "bad.md":
            raise OSError("simulated read failure")
        return real_read_bytes(self)

    def flaky_read_text(self, *a, **kw):
        if self.name == "bad.md":
            raise OSError("simulated read failure")
        return real_read_text(self, *a, **kw)

    monkeypatch.setattr(Path, "read_bytes", flaky_read_bytes)
    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    r = ldi.search_docs("good_token", corpus, db_path=db)
    assert r["total"] == 1
    assert [Path(x["path"]).name for x in r["results"]] == ["good.md"]


def test_operational_error_does_not_delete_live_db(tmp_path, monkeypatch):
    """database is locked 属瞬时态，不得当损坏删库重建。"""
    import sqlite3

    db = tmp_path / "idx.db"
    corpus = tmp_path / "kb"
    corpus.mkdir()
    (corpus / "a.md").write_text("# A\nkeep_token\n", encoding="utf-8")
    ldi.search_docs("keep_token", corpus, db_path=db)
    before = db.stat().st_size

    real_connect = ldi._connect

    def locked_connect(path):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ldi, "_connect", locked_connect)
    with pytest.raises(sqlite3.OperationalError):
        ldi.open_index(db)
    assert db.exists() and db.stat().st_size == before, "OperationalError 后索引库被删除重建"
    monkeypatch.setattr(ldi, "_connect", real_connect)
    assert ldi.index_stats(db)["docs"] == 1


def test_overlapping_roots_leave_no_orphan_chunks(tmp_path):
    """重叠根目录索引同一文件时共用记录零重写，修改重建时旧块清理干净、不留孤儿块。"""
    db = tmp_path / "idx.db"
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    doc = inner / "note.md"
    doc.write_text("# 标题\n重叠根测试 token_dup\n", encoding="utf-8")

    ldi.search_docs("token_dup", outer, db_path=db)
    r_inner = ldi.search_docs("token_dup", inner, db_path=db)
    assert r_inner["added"] == 0 and r_inner["updated"] == 0 and r_inner["total"] == 1

    # 修改文件内容后由子目录触发重建，旧归属的 chunks/FTS 必须清掉
    doc.write_text("# 标题\n重叠根测试 token_dup_v2\n", encoding="utf-8")
    future = time.time() + 10
    os.utime(doc, (future, future))
    r_upd = ldi.search_docs("token_dup_v2", inner, db_path=db)
    assert r_upd["updated"] == 1 and r_upd["total"] == 1

    conn = ldi.open_index(db)
    try:
        chunk_cnt = conn.execute("SELECT COUNT(*) FROM chunks WHERE path = ?", (str(doc),)).fetchone()[0]
        fts_cnt = conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunk_id IN (SELECT id FROM chunks WHERE path = ?)", (str(doc),)).fetchone()[0]
        orphan_cnt = conn.execute("SELECT COUNT(*) FROM chunks WHERE path = ? AND root = ?", (str(doc), str(outer))).fetchone()[0]
    finally:
        conn.close()
    assert chunk_cnt == 1, f"重叠根留下重复块: {chunk_cnt}"
    assert fts_cnt == 1, f"FTS 行与 chunks 不一致: {fts_cnt}"
    assert orphan_cnt == 0, "旧根归属的孤儿块未清理"


def test_vacuum_failure_is_swallowed(tmp_path):
    """VACUUM 遇锁等 OperationalError 时返回 vacuumed=False，不得抛给调用方。"""
    import sqlite3

    db = tmp_path / "idx.db"
    corpus = tmp_path / "kb"
    corpus.mkdir()
    for i in range(120):
        (corpus / f"f{i:03d}.md").write_text(
            f"# 文档{i}\nvacuum_token " + ("填充内容 " * 300) + "\n", encoding="utf-8"
        )
    ldi.search_docs("vacuum_token", corpus, db_path=db)

    class _VacuumFails:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, sql, *a, **kw):
            if sql.strip().upper().startswith("VACUUM"):
                raise sqlite3.OperationalError("database is locked")
            return self._inner.execute(sql, *a, **kw)

        def executemany(self, sql, *a, **kw):
            return self._inner.executemany(sql, *a, **kw)

        def commit(self):
            return self._inner.commit()

        def close(self):
            return self._inner.close()

    conn = ldi.open_index(db)
    conn.execute("DELETE FROM chunks_fts")
    conn.execute("DELETE FROM chunks")
    conn.execute("DELETE FROM docs")
    conn.commit()
    freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
    assert freelist > 0, "测试前提：删除后应有空闲页触发 VACUUM"
    res = ldi.prune_stale_roots(_VacuumFails(conn), max_age_days=30, force_vacuum=True)
    conn.close()
    assert res["vacuumed"] is False


def test_prune_non_positive_max_age_never_prunes_fresh_root(tmp_path):
    """max_age_days<=0 表示关闭按时间清理，不得把刚访问过的根目录当过期删掉。"""
    db = tmp_path / "idx.db"
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    (fresh / "a.md").write_text("# A\nfresh_token\n", encoding="utf-8")
    ldi.search_docs("fresh_token", fresh, db_path=db)

    conn = ldi.open_index(db)
    res = ldi.prune_stale_roots(conn, max_age_days=0)
    conn.close()
    assert res["pruned_roots"] == []
    assert ldi.index_stats(db)["docs"] == 1


def test_limit_dedup_expands_to_fill_distinct_files(tmp_path):
    """同一文件多块命中挤占 LIMIT 时，应扩大查询补足其他文件的结果。"""
    db = tmp_path / "idx.db"
    corpus = tmp_path / "kb"
    corpus.mkdir()
    dense = corpus / "dense.md"
    dense.write_text(
        "".join(f"# 段{i}\nalpha alpha alpha alpha\n" for i in range(12)),
        encoding="utf-8",
    )
    sparse = corpus / "sparse.md"
    sparse.write_text(
        "# 稀疏\n" + ("无关填充内容 " * 200) + "\nalpha\n",
        encoding="utf-8",
    )
    res = ldi.search_docs("alpha", corpus, max_results=2, db_path=db)
    names = {Path(r["path"]).name for r in res["results"]}
    assert len(res["results"]) == 2, f"LIMIT 去重后未补足: {res['results']}"
    assert names == {"dense.md", "sparse.md"}


def test_code_fence_hash_is_not_heading_and_locate_hit_skips_it(tmp_path):
    """代码围栏内的 # 注释不得被当成 Markdown 标题。"""
    md = (
        "# 总纲\n"
        "引言。\n"
        "## 代码示例\n"
        "```python\n"
        "# 这不是标题\n"
        "x = 1\n"
        "```\n"
        "needle_after_fence 在这里。\n"
        "## 结尾\n"
        "结束。\n"
    )
    chunks = ldi.chunk_markdown(md, "code.md")
    assert [c["heading"] for c in chunks] == ["总纲", "总纲 > 代码示例", "总纲 > 结尾"], chunks

    db = tmp_path / "idx.db"
    corpus = tmp_path / "kb"
    corpus.mkdir()
    doc = corpus / "code.md"
    doc.write_text(md, encoding="utf-8")
    res = ldi.search_docs("needle_after_fence", corpus, db_path=db)
    assert res["total"] == 1
    assert res["results"][0]["line"] == 8, f"定位被围栏内 # 注释截断: {res['results'][0]}"


def test_dot_github_dir_is_indexed(tmp_path):
    """.github 等以 .git 开头的正常目录不得被当成 .git 跳过。"""
    db = tmp_path / "idx.db"
    corpus = tmp_path / "repo"
    (corpus / ".github").mkdir(parents=True)
    (corpus / ".github" / "guide.md").write_text("# 指南\nworkflow_guide_token\n", encoding="utf-8")
    res = ldi.search_docs("workflow_guide_token", corpus, db_path=db)
    assert res["total"] == 1
    assert Path(res["results"][0]["path"]).name == "guide.md"


def test_symlink_outside_root_not_indexed_inside_indexed(tmp_path):
    """指向根目录外的符号链接不索引，根内符号链接正常索引。"""
    db = tmp_path / "idx.db"
    corpus = tmp_path / "repo"
    corpus.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("# 外部\noutside_secret_token\n", encoding="utf-8")
    inside = corpus / "real.md"
    inside.write_text("# 内部\ninside_token\n", encoding="utf-8")
    (corpus / "link_out.md").symlink_to(outside)
    (corpus / "link_in.md").symlink_to(inside)

    res = ldi.search_docs("outside_secret_token", corpus, db_path=db)
    assert res["total"] == 0, "根目录外的符号链接被索引了"
    res2 = ldi.search_docs("inside_token", corpus, db_path=db)
    assert res2["total"] >= 1


def test_locate_hit_clamps_out_of_range_line_start(tmp_path):
    doc = tmp_path / "a.md"
    doc.write_text("# 标题\n第一行\n第二行\n", encoding="utf-8")
    line_no, _ = ldi._locate_hit(str(doc), 999, ["第二行"], "fallback")
    assert 1 <= line_no <= 3, f"越界 line_start 未钳制: {line_no}"


def test_search_docs_payload_shape(tmp_path):
    db = tmp_path / "idx.db"
    corpus = tmp_path / "kb"
    corpus.mkdir()
    (corpus / "a.md").write_text("# A\nshape_token\n", encoding="utf-8")
    res = ldi.search_docs("shape_token", corpus, db_path=db)
    assert res["count"] == res["total"] == len(res["results"]) == 1
    assert res["engine"] == "fts5"
    assert res["query"] == "shape_token"


def test_cli_rejects_broad_root(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))

    def _boom(*_a, **_kw):
        raise AssertionError("宽泛根目录不应进入索引流程")

    monkeypatch.setattr(ldi, "sync_root", _boom)
    home = str(Path.home())
    with pytest.raises(SystemExit) as exc:
        ldi.main(["query", "--path", home])
    assert exc.value.code == 2


def test_run_local_seek_uses_fts_when_seek_py_missing(tmp_path, monkeypatch):
    """seek.py 缺失时 FTS5 文档索引仍应可用，不得在调用前就 continue。"""
    import seek_locator

    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARGO_LOCAL_DOC_INDEX", "1")
    corpus = tmp_path / "proj"
    corpus.mkdir()
    (corpus / "arch.md").write_text("# 架构\nfts_only_token_98765\n", encoding="utf-8")
    monkeypatch.setattr(seek_locator, "resolve_seek_py", lambda: None)
    hits = local_seek._run_local_seek("fts_only_token_98765", 5, search_dir=str(corpus), warn=False, echo=False)
    assert len(hits) == 1, f"seek.py 缺失时 FTS 命中丢失: {hits}"
    assert hits[0]["score"] == 0.9


def test_seek_query_payload_merges_fts_and_code_hits(tmp_path, monkeypatch):
    """FTS5 命中文档时仍须保留 seek.py 的代码命中，按路径去重。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARGO_LOCAL_DOC_INDEX", "1")
    corpus = tmp_path / "proj"
    corpus.mkdir()
    (corpus / "doc.md").write_text("# 文档\nmerge_token_54321 说明\n", encoding="utf-8")
    (corpus / "code.py").write_text("value = 'merge_token_54321'\n", encoding="utf-8")
    payload = local_seek.seek_query_payload("merge_token_54321", str(corpus), max_n=5)
    assert payload is not None
    assert payload["mode"] == "fts5"
    paths = {Path(r["path"]).name for r in payload["results"]}
    assert "doc.md" in paths, f"FTS 文档命中丢失: {paths}"
    assert "code.py" in paths, f"代码命中被 FTS 结果静默丢弃: {paths}"
    assert payload["count"] == payload["total"] == len(payload["results"])


def test_overlapping_roots_zero_rewrite_on_switch(tmp_path):
    """父目录与子目录交替检索时，不得互相抢占 root 导致全量重读与重建。"""
    db = tmp_path / "idx.db"
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    (outer / "top.md").write_text("# 顶层\noverlap_shared_tok 顶层文档\n", encoding="utf-8")
    (inner / "sub.md").write_text("# 子层\noverlap_shared_tok 子层文档\n", encoding="utf-8")

    r1 = ldi.search_docs("overlap_shared_tok", outer, max_results=5, db_path=db)
    assert r1["added"] == 2 and r1["total"] == 2

    # 切到子目录：已索引文档零重写，只返回子目录内命中
    r2 = ldi.search_docs("overlap_shared_tok", inner, max_results=5, db_path=db)
    assert r2["added"] == 0 and r2["updated"] == 0 and r2["pruned"] == 0, r2
    assert [Path(r["path"]).name for r in r2["results"]] == ["sub.md"]

    # 切回父目录：同样零重写，仍能命中顶层与子层
    r3 = ldi.search_docs("overlap_shared_tok", outer, max_results=5, db_path=db)
    assert r3["added"] == 0 and r3["updated"] == 0 and r3["pruned"] == 0, r3
    assert {Path(r["path"]).name for r in r3["results"]} == {"top.md", "sub.md"}


def test_cjk_non_contiguous_query_recall_and_snippet(tmp_path):
    """中文非严格连续词在精确短语不足时应回退到 CJK 词袋 AND，且精确命中优先、行号对准正文行。"""
    db = tmp_path / "idx.db"
    corpus = tmp_path / "kb"
    corpus.mkdir()
    non_contig = corpus / "non_contig.md"
    non_contig.write_text(
        "# 架构说明\n"
        "第一行背景。\n"
        "本模块负责时间窗的严格校验与过滤。\n",
        encoding="utf-8",
    )
    res = ldi.search_docs("时间窗校验", corpus, max_results=5, db_path=db)
    assert res["total"] == 1, f"非连续中文查询应召回: {res}"
    assert Path(res["results"][0]["path"]).name == "non_contig.md"
    assert res["results"][0]["line"] == 3, f"命中行应指向正文第 3 行而非标题: {res['results'][0]}"

    # 再加入一篇严格连续短语文档：精确短语必须排在非连续词袋之前
    exact_doc = corpus / "exact.md"
    exact_doc.write_text("# 说明\n这里直接写了时间窗校验规则。\n", encoding="utf-8")
    res2 = ldi.search_docs("时间窗校验", corpus, max_results=5, db_path=db)
    assert [Path(r["path"]).name for r in res2["results"]] == ["exact.md", "non_contig.md"]


def test_seek_query_payload_calls_search_docs_once(tmp_path, monkeypatch):
    """local_seek.seek_query_payload 不得让 seek.run_query 重复执行第二次 search_docs。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARGO_LOCAL_DOC_INDEX", "1")
    corpus = tmp_path / "proj"
    corpus.mkdir()
    (corpus / "doc.md").write_text("# 路由\n选源代数说明\n", encoding="utf-8")
    (corpus / "code.py").write_text("# 路由 选源\n", encoding="utf-8")

    calls: list[str] = []
    orig = ldi.search_docs

    def _spy(query, root, *args, **kwargs):
        calls.append(query)
        return orig(query, root, *args, **kwargs)

    monkeypatch.setattr(ldi, "search_docs", _spy)
    payload = local_seek.seek_query_payload("路由 选源", str(corpus), max_n=5)
    assert payload is not None and payload["results"]
    assert len(calls) == 1, f"search_docs 被重复调用了 {len(calls)} 次"
