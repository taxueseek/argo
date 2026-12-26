#!/usr/bin/env python3
"""local_doc_index.py — Markdown 真源 + 可重建 SQLite FTS5 本地文档索引。

设计原则（自明性）：
1. 磁盘上的 Markdown 与文本文件是唯一真源，索引器绝不修改源文件。
2. SQLite FTS5 数据库是纯派生缓存，损坏或版本变更时可随时整库重建。
3. 复用 local_image_fts 的 CJK 分词拆分与头尾 64KB 快速内容哈希，零新增依赖。

CLI 用法：
    python3 scripts/local_doc_index.py "查询词" --path <目录> [--max 5] [--rebuild]
    python3 scripts/local_doc_index.py --prune [--max-age-days 30]
    python3 scripts/local_doc_index.py --stats
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from local_image_fts import fts_split_cjk, quick_content_hash

SCHEMA_VERSION = "1"
MAX_FILE_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_ROOT_AGE_DAYS = 30
AUTO_PRUNE_INTERVAL_S = 86400.0
_VACUUM_MIN_FREELIST_PAGES = 64
_ROOT_ACCESS_PREFIX = "root_last_access:"
_LAST_PRUNE_KEY = "last_prune_ts"
SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv",
    "__pycache__", "dist", "build", ".trash", ".pytest_cache",
    ".ruff_cache", ".mypy_cache", ".next", "target",
})
MARKDOWN_EXTS = frozenset({".md", ".markdown", ".mdx", ".rst"})
INDEXED_EXTS = MARKDOWN_EXTS | frozenset({".txt"})
_ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z0-9_]+")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS docs (
    path TEXT PRIMARY KEY,
    root TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    indexed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    root TEXT NOT NULL,
    heading TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    snippet TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path);
CREATE INDEX IF NOT EXISTS idx_chunks_root ON chunks(root);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    root UNINDEXED,
    heading,
    body,
    tokenize='unicode61'
);
"""


def index_db_path() -> Path:
    """返回索引库路径（统一走 argo_paths，自动尊重 ARGO_STATE_DIR 隔离）。"""
    import argo_paths
    return Path(argo_paths.state_path("local_doc_index.db"))


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_SQL)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (SCHEMA_VERSION,),
    )
    conn.commit()


def _schema_matches(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()
    return row is not None and row[0] == SCHEMA_VERSION


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _remove_db_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{path}{suffix}")
        if p.exists():
            p.unlink()


def open_index(db_path: Path | None = None, *, rebuild: bool = False) -> sqlite3.Connection:
    """打开索引库；缺失、损坏或版本不匹配时自动重建（派生缓存，无状态丢失）。"""
    path = Path(db_path) if db_path is not None else index_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if rebuild:
        _remove_db_files(path)
    try:
        conn = _connect(path)
        if not rebuild and _has_meta_table(conn) and _schema_matches(conn):
            return conn
        conn.close()
    except sqlite3.DatabaseError:
        pass
    _remove_db_files(path)
    conn = _connect(path)
    _init_schema(conn)
    return conn


def _has_meta_table(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    return row is not None


def _clean_snippet(text: str, max_chars: int = 200) -> str:
    collapsed = " ".join(text.split())
    return collapsed[:max_chars]


def _extract_snippet(lines: list[str], tokens: list[str], max_chars: int = 200) -> tuple[int, str]:
    """在块内定位首个命中行（0-based offset）并生成单行摘要。"""
    low_tokens = [t.lower() for t in tokens if t]
    if low_tokens:
        for idx, line in enumerate(lines):
            low_line = line.lower()
            if any(t in low_line for t in low_tokens):
                return idx, _clean_snippet(line, max_chars)
    for idx, line in enumerate(lines):
        if line.strip():
            return idx, _clean_snippet(line, max_chars)
    return 0, ""


def chunk_markdown(text: str, fallback_heading: str) -> list[dict[str, Any]]:
    """按 Markdown ATX 标题切块，保留标题路径与 1-based 起始行号。"""
    lines = text.splitlines()
    if not lines:
        return []
    chunks: list[dict[str, Any]] = []
    heading_stack: list[tuple[int, str]] = []
    cur_heading = fallback_heading
    cur_start = 1
    cur_lines: list[str] = []

    def _flush() -> None:
        body = "\n".join(cur_lines).strip()
        if not body and cur_heading == fallback_heading:
            return
        chunks.append({
            "heading": cur_heading,
            "line_start": cur_start,
            "body": body if body else cur_heading,
            "snippet": _clean_snippet(body if body else cur_heading),
        })

    for lineno, line in enumerate(lines, start=1):
        m = _ATX_HEADING_RE.match(line)
        if m:
            _flush()
            level = len(m.group(1))
            title = m.group(2).strip() or fallback_heading
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            cur_heading = " > ".join(t for _, t in heading_stack)
            cur_start = lineno
            cur_lines = [line]
        else:
            cur_lines.append(line)
    _flush()
    return chunks


def _chunk_file(path: Path, text: str) -> list[dict[str, Any]]:
    if path.suffix.lower() in MARKDOWN_EXTS:
        return chunk_markdown(text, path.name)
    if not text.strip():
        return []
    return [{
        "heading": path.name,
        "line_start": 1,
        "body": text,
        "snippet": _clean_snippet(text),
    }]


def _iter_indexable_files(root: Path) -> list[tuple[Path, os.stat_result]]:
    found: list[tuple[Path, os.stat_result]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".git")]
        for fname in filenames:
            ext = os.path.splitext(fname)[1].lower()
            if ext not in INDEXED_EXTS:
                continue
            p = Path(dirpath) / fname
            try:
                st = p.stat()
            except OSError:
                continue
            if not p.is_file() or st.st_size > MAX_FILE_BYTES:
                continue
            found.append((p, st))
    return found


def _delete_doc_rows(conn: sqlite3.Connection, paths: list[str]) -> None:
    if not paths:
        return
    for p in paths:
        chunk_ids = [r[0] for r in conn.execute("SELECT id FROM chunks WHERE path = ?", (p,))]
        if chunk_ids:
            conn.executemany(
                "DELETE FROM chunks_fts WHERE chunk_id = ?",
                [(cid,) for cid in chunk_ids],
            )
        conn.execute("DELETE FROM chunks WHERE path = ?", (p,))
        conn.execute("DELETE FROM docs WHERE path = ?", (p,))


def _insert_doc_chunks(
    conn: sqlite3.Connection,
    path_str: str,
    root_str: str,
    st: os.stat_result,
    content_hash: str,
    chunks: list[dict[str, Any]],
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO docs(path, root, mtime_ns, size, content_hash, indexed_at) "
        "VALUES (?,?,?,?,?,?)",
        (path_str, root_str, st.st_mtime_ns, st.st_size, content_hash, time.time()),
    )
    fts_rows: list[tuple[int, str, str, str]] = []
    for ch in chunks:
        cur = conn.execute(
            "INSERT INTO chunks(path, root, heading, line_start, snippet) VALUES (?,?,?,?,?)",
            (path_str, root_str, ch["heading"], ch["line_start"], ch["snippet"]),
        )
        cid = int(cur.lastrowid)
        fts_rows.append((cid, root_str, fts_split_cjk(ch["heading"]), fts_split_cjk(ch["body"])))
    if fts_rows:
        conn.executemany(
            "INSERT INTO chunks_fts(chunk_id, root, heading, body) VALUES (?,?,?,?)",
            fts_rows,
        )


def sync_root(conn: sqlite3.Connection, root: str | Path) -> dict[str, int]:
    """增量同步单个根目录：未变跳过、mtime 变但哈希相同仅刷元信息、删除文件自动清理。"""
    root_path = Path(os.path.realpath(os.path.expanduser(str(root))))
    if not root_path.is_dir():
        raise FileNotFoundError(f"索引根目录不存在或不是目录: {root}")
    root_str = str(root_path)

    existing = {
        r["path"]: (r["mtime_ns"], r["size"], r["content_hash"])
        for r in conn.execute(
            "SELECT path, mtime_ns, size, content_hash FROM docs WHERE root = ?",
            (root_str,),
        )
    }
    files = _iter_indexable_files(root_path)
    seen: set[str] = set()
    added = updated = reused = 0

    for p, st in files:
        sp = str(p)
        seen.add(sp)
        prev = existing.get(sp)
        if prev is not None and prev[0] == st.st_mtime_ns and prev[1] == st.st_size:
            continue
        content_hash = quick_content_hash(p, st.st_size)
        if prev is not None and prev[2] == content_hash:
            conn.execute(
                "UPDATE docs SET mtime_ns = ?, indexed_at = ? WHERE path = ?",
                (st.st_mtime_ns, time.time(), sp),
            )
            reused += 1
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        chunks = _chunk_file(p, text)
        if prev is not None:
            _delete_doc_rows(conn, [sp])
            updated += 1
        else:
            added += 1
        _insert_doc_chunks(conn, sp, root_str, st, content_hash, chunks)

    pruned_paths = [p for p in existing if p not in seen]
    _delete_doc_rows(conn, pruned_paths)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        (f"{_ROOT_ACCESS_PREFIX}{root_str}", str(time.time())),
    )
    conn.commit()
    return {
        "scanned": len(files),
        "added": added,
        "updated": updated,
        "reused": reused,
        "pruned": len(pruned_paths),
    }


def _meta_float(conn: sqlite3.Connection, key: str) -> float:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if row is None:
        return 0.0
    try:
        return float(row[0])
    except (TypeError, ValueError):
        return 0.0


def prune_stale_roots(
    conn: sqlite3.Connection,
    *,
    max_age_days: float = DEFAULT_MAX_ROOT_AGE_DAYS,
    force_vacuum: bool = False,
) -> dict[str, Any]:
    """清理已删除或长期未访问的历史根目录，并在空闲页足够多时 VACUUM 回收磁盘。"""
    now = time.time()
    cutoff = now - max(0.0, float(max_age_days)) * 86400.0

    doc_roots = {r[0] for r in conn.execute("SELECT DISTINCT root FROM docs")}
    meta_rows = conn.execute(
        "SELECT key, value FROM meta WHERE key LIKE ?",
        (f"{_ROOT_ACCESS_PREFIX}%",),
    ).fetchall()
    access_map: dict[str, float] = {}
    for key, val in meta_rows:
        root_key = key[len(_ROOT_ACCESS_PREFIX):]
        try:
            access_map[root_key] = float(val)
        except (TypeError, ValueError):
            access_map[root_key] = 0.0

    all_roots = doc_roots | set(access_map)
    stale_roots: list[str] = []
    for r in sorted(all_roots):
        last_ts = access_map.get(r, 0.0)
        if not os.path.isdir(r) or (last_ts and last_ts < cutoff):
            stale_roots.append(r)

    pruned_docs = 0
    for r in stale_roots:
        paths = [row[0] for row in conn.execute("SELECT path FROM docs WHERE root = ?", (r,))]
        _delete_doc_rows(conn, paths)
        pruned_docs += len(paths)
        conn.execute("DELETE FROM meta WHERE key = ?", (f"{_ROOT_ACCESS_PREFIX}{r}",))

    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        (_LAST_PRUNE_KEY, str(now)),
    )
    conn.commit()

    freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
    vacuumed = False
    if freelist > 0 and (force_vacuum or freelist >= _VACUUM_MIN_FREELIST_PAGES):
        conn.execute("VACUUM")
        vacuumed = True

    return {
        "pruned_roots": stale_roots,
        "pruned_docs": pruned_docs,
        "freelist_before": int(freelist),
        "vacuumed": vacuumed,
    }


def _maybe_auto_prune(conn: sqlite3.Connection) -> None:
    if time.time() - _meta_float(conn, _LAST_PRUNE_KEY) >= AUTO_PRUNE_INTERVAL_S:
        prune_stale_roots(conn)


def _query_tokens(query: str) -> list[str]:
    return _TOKEN_RE.findall(query.strip())


def _build_fts_match(tokens: list[str]) -> str:
    terms: list[str] = []
    for tok in tokens:
        norm = fts_split_cjk(tok).strip()
        if norm:
            escaped = norm.replace('"', '""')
            terms.append(f'"{escaped}"')
    if not terms:
        return ""
    return " AND ".join(terms) if len(terms) <= 4 else " OR ".join(terms)


def _locate_hit(path: str, line_start: int, tokens: list[str], fallback_snippet: str) -> tuple[int, str]:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return line_start, fallback_snippet
    lines = text.splitlines()
    start_idx = max(0, line_start - 1)
    # 若该文件为单块，搜索整文件；Markdown 分块则从起始行向后扫到下一个标题前。
    if start_idx == 0:
        end_idx = len(lines)
    else:
        end_idx = len(lines)
        for i in range(start_idx + 1, len(lines)):
            if _ATX_HEADING_RE.match(lines[i]):
                end_idx = i
                break
    section = lines[start_idx:end_idx] or [fallback_snippet]
    offset, snippet = _extract_snippet(section, tokens)
    return start_idx + offset + 1, snippet or fallback_snippet


def search_docs(
    query: str,
    root: str | Path,
    *,
    max_results: int = 5,
    db_path: Path | None = None,
    rebuild: bool = False,
) -> dict[str, Any]:
    """同步根目录后执行 BM25 排序的 FTS5 检索（标题权重 3 倍于正文）。"""
    t0 = time.perf_counter()
    clean_q = query.strip()
    if not clean_q:
        raise ValueError("query 不能为空")
    limit = max(1, int(max_results))
    root_path = Path(os.path.realpath(os.path.expanduser(str(root))))
    root_str = str(root_path)

    conn = open_index(db_path, rebuild=rebuild)
    try:
        sync_stat = sync_root(conn, root_path)
        _maybe_auto_prune(conn)
        tokens = _query_tokens(clean_q)
        match_expr = _build_fts_match(tokens)
        rows: list[sqlite3.Row] = []
        if match_expr:
            sql = (
                "SELECT c.path, c.heading, c.line_start, c.snippet, "
                "bm25(chunks_fts, 0.0, 0.0, 3.0, 1.0) AS rank "
                "FROM chunks_fts "
                "JOIN chunks c ON c.id = chunks_fts.chunk_id "
                "WHERE chunks_fts MATCH ? AND chunks_fts.root = ? "
                "ORDER BY rank ASC LIMIT ?"
            )
            rows = list(conn.execute(sql, (match_expr, root_str, limit * 3)))
            if not rows and " AND " in match_expr:
                or_expr = match_expr.replace(" AND ", " OR ")
                rows = list(conn.execute(sql, (or_expr, root_str, limit * 3)))
    finally:
        conn.close()

    results: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for r in rows:
        p = r["path"]
        if p in seen_files:
            continue
        seen_files.add(p)
        line_no, snippet = _locate_hit(p, int(r["line_start"]), tokens, r["snippet"])
        results.append({
            "path": p,
            "line": line_no,
            "heading": r["heading"],
            "snippet": snippet,
            "rank": round(float(r["rank"]), 4),
        })
        if len(results) >= limit:
            break

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "results": results,
        "total": len(results),
        "mode": "fts5",
        "elapsed_ms": elapsed_ms,
        **sync_stat,
    }


def index_stats(db_path: Path | None = None) -> dict[str, Any]:
    """返回索引库当前规模与根目录列表。"""
    path = Path(db_path) if db_path is not None else index_db_path()
    if not path.is_file():
        return {"db_path": str(path), "exists": False, "docs": 0, "chunks": 0, "roots": []}
    conn = open_index(path)
    try:
        doc_cnt = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        chunk_cnt = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        roots = [r[0] for r in conn.execute("SELECT DISTINCT root FROM docs ORDER BY root")]
    finally:
        conn.close()
    return {
        "db_path": str(path),
        "exists": True,
        "docs": doc_cnt,
        "chunks": chunk_cnt,
        "roots": roots,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Argo 本地文档 SQLite FTS5 索引与检索")
    parser.add_argument("query", nargs="?", help="检索词")
    parser.add_argument("--path", dest="root", help="要索引并检索的目录")
    parser.add_argument("--max", dest="max_results", type=int, default=5, help="最大返回条数")
    parser.add_argument("--rebuild", action="store_true", help="强制删除并重建索引库")
    parser.add_argument("--prune", action="store_true", help="清理已删除或长期未访问的历史根目录并回收空间")
    parser.add_argument("--max-age-days", type=float, default=DEFAULT_MAX_ROOT_AGE_DAYS, help="根目录过期天数（默认 30）")
    parser.add_argument("--stats", action="store_true", help="查看索引概况")
    args = parser.parse_args(argv)

    if args.stats:
        print(json.dumps(index_stats(), ensure_ascii=False))
        return 0
    if args.prune:
        conn = open_index()
        try:
            res = prune_stale_roots(conn, max_age_days=args.max_age_days, force_vacuum=True)
        finally:
            conn.close()
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if not args.query or not args.root:
        parser.error("检索模式需要同时提供 query 和 --path")
    payload = search_docs(args.query, args.root, max_results=args.max_results, rebuild=args.rebuild)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
