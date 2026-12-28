#!/usr/bin/env python3
"""local_doc_index.py — Markdown 真源 + 可重建 SQLite FTS5 本地文档索引。

设计原则（自明性）：
1. 磁盘上的 Markdown 与文本文件是唯一真源，索引器绝不修改源文件。
2. SQLite FTS5 数据库是纯派生缓存，损坏或版本变更时可随时整库重建。
3. 复用 local_image_fts 的 CJK 分词拆分；文档变更用全文件 SHA-256 + ctime 校验，
   避免同 mtime/size 改写或中间区域修改被漏检，零新增依赖。

CLI 用法：
    python3 scripts/local_doc_index.py "查询词" --path <目录> [--max 5] [--rebuild]
    python3 scripts/local_doc_index.py --prune [--max-age-days 30]
    python3 scripts/local_doc_index.py --stats
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import time
from pathlib import Path
from typing import Any

from local_image_fts import fts_split_cjk

SCHEMA_VERSION = "3"
_FTS5_CONTENTLESS = sqlite3.sqlite_version_info >= (3, 43, 0)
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
_TOKEN_RE = re.compile(r"[\u3040-\u30ff\uac00-\ud7af\u4e00-\u9fff]+|[A-Za-z0-9_]+")
_REQUIRED_TABLES = ("meta", "docs", "chunks", "chunks_fts")

_FTS5_EXTRA = "    content='',\n    contentless_delete=1,\n" if _FTS5_CONTENTLESS else ""
_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS docs (
    path TEXT PRIMARY KEY,
    root TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    ctime_ns INTEGER NOT NULL DEFAULT 0,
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
{_FTS5_EXTRA}    tokenize='unicode61'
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
    if row is None or row[0] != SCHEMA_VERSION:
        return False
    names = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        )
    }
    return all(t in names for t in _REQUIRED_TABLES)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    except Exception:
        conn.close()
        raise
    return conn


def _remove_db_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{path}{suffix}")
        if p.exists():
            p.unlink()


def open_index(db_path: Path | None = None, *, rebuild: bool = False) -> sqlite3.Connection:
    """打开索引库；缺失、损坏或版本不匹配时自动重建（派生缓存，无状态丢失）。

    `OperationalError`（database is locked / busy）是并发瞬时态，不得当损坏删库重建。
    """
    path = Path(db_path) if db_path is not None else index_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if rebuild:
        _remove_db_files(path)
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        if not rebuild and _has_meta_table(conn) and _schema_matches(conn):
            return conn
    except sqlite3.OperationalError:
        if conn is not None:
            conn.close()
        raise
    except sqlite3.DatabaseError:
        if conn is not None:
            conn.close()
        conn = None
    if conn is not None:
        conn.close()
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


def _root_path_bounds(root_str: str) -> tuple[str, str]:
    """返回目录路径前缀的闭开区间 [lo, hi)，用于 B-tree 精确前缀匹配，避免兄弟目录误命中。"""
    clean = root_str.rstrip(os.sep)
    if not clean:
        return os.sep, chr(ord(os.sep) + 1)
    return clean + os.sep, clean + chr(ord(os.sep) + 1)


def _path_under_root(path_str: str, root_str: str) -> bool:
    lo, hi = _root_path_bounds(root_str)
    return lo <= path_str < hi


def _extract_snippet(lines: list[str], tokens: list[str], max_chars: int = 200) -> tuple[int, str]:
    """在块内定位首个命中行（0-based offset）并生成单行摘要。

    第一优先：包含任意完整 token 的行；
    第二优先：CJK 词袋命中时，按子项覆盖数最高的正文行定位（避免退回标题行）；
    兜底：首个非空行。
    """
    low_tokens = [t.lower() for t in tokens if t]
    if low_tokens:
        for idx, line in enumerate(lines):
            low_line = line.lower()
            if any(t in low_line for t in low_tokens):
                return idx, _clean_snippet(line, max_chars)
        sub_terms: list[str] = []
        seen_sub: set[str] = set()
        for tok in low_tokens:
            parts = fts_split_cjk(tok).split() or [tok]
            for part in parts:
                if part and part not in seen_sub:
                    seen_sub.add(part)
                    sub_terms.append(part)
        if len(sub_terms) > 1:
            best_idx = -1
            best_score = (0, 0)
            min_hits = 2 if len(sub_terms) >= 2 else 1
            for idx, line in enumerate(lines):
                stripped = line.strip()
                if not stripped:
                    continue
                low_line = stripped.lower()
                hits = sum(1 for s in sub_terms if s in low_line)
                if hits < min_hits:
                    continue
                is_body = 0 if _ATX_HEADING_RE.match(line) else 1
                score = (hits, is_body)
                if score > best_score:
                    best_score = score
                    best_idx = idx
            if best_idx >= 0:
                return best_idx, _clean_snippet(lines[best_idx], max_chars)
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

    in_fence = False
    for lineno, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            cur_lines.append(line)
            continue
        m = None if in_fence else _ATX_HEADING_RE.match(line)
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


def _iter_indexable_files(root: Path) -> tuple[list[tuple[Path, os.stat_result]], bool, set[str]]:
    """遍历可索引文件，返回 (文件列表, 扫描是否不完整, 无法 stat 的路径集合)。

    扫描不完整（目录不可读）时调用方必须跳过 prune，避免把暂时读不到的文件误判为已删除。
    """
    found: list[tuple[Path, os.stat_result]] = []
    unreadable: set[str] = set()
    scan_incomplete = False
    root_real = os.path.realpath(str(root))

    def _onerror(_err: OSError) -> None:
        nonlocal scan_incomplete
        scan_incomplete = True

    for dirpath, dirnames, filenames in os.walk(root, onerror=_onerror):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            ext = os.path.splitext(fname)[1].lower()
            if ext not in INDEXED_EXTS:
                continue
            p = Path(dirpath) / fname
            try:
                if p.is_symlink():
                    real = os.path.realpath(str(p))
                    if real != root_real and not real.startswith(root_real + os.sep):
                        continue
                st = p.stat()
            except OSError:
                unreadable.add(str(p))
                continue
            if not p.is_file() or st.st_size > MAX_FILE_BYTES:
                continue
            found.append((p, st))
    return found, scan_incomplete, unreadable


def _delete_doc_rows(conn: sqlite3.Connection, paths: list[str]) -> None:
    if not paths:
        return
    for p in paths:
        chunk_ids = [r[0] for r in conn.execute("SELECT id FROM chunks WHERE path = ?", (p,))]
        if chunk_ids:
            conn.executemany(
                "DELETE FROM chunks_fts WHERE rowid = ?",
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
    # 同一路径可能被另一个根目录索引过（重叠根）：先清掉旧归属的 docs/chunks/FTS，避免孤儿块。
    _delete_doc_rows(conn, [path_str])
    conn.execute(
        "INSERT OR REPLACE INTO docs(path, root, mtime_ns, ctime_ns, size, content_hash, indexed_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (path_str, root_str, st.st_mtime_ns, st.st_ctime_ns, st.st_size, content_hash, time.time()),
    )
    fts_rows: list[tuple[int, int, str, str, str]] = []
    for ch in chunks:
        cur = conn.execute(
            "INSERT INTO chunks(path, root, heading, line_start, snippet) VALUES (?,?,?,?,?)",
            (path_str, root_str, ch["heading"], ch["line_start"], ch["snippet"]),
        )
        cid = int(cur.lastrowid)
        fts_rows.append((cid, cid, root_str, fts_split_cjk(ch["heading"]), fts_split_cjk(ch["body"])))
    if fts_rows:
        conn.executemany(
            "INSERT INTO chunks_fts(rowid, chunk_id, root, heading, body) VALUES (?,?,?,?,?)",
            fts_rows,
        )


def sync_root(conn: sqlite3.Connection, root: str | Path) -> dict[str, int]:
    """增量同步单个根目录：未变跳过、mtime/ctime 变但全文件哈希相同仅刷元信息、删除文件自动清理。"""
    root_path = Path(os.path.realpath(os.path.expanduser(str(root))))
    if not root_path.is_dir():
        raise FileNotFoundError(f"索引根目录不存在或不是目录: {root}")
    root_str = str(root_path)

    lo, hi = _root_path_bounds(root_str)
    existing = {
        r["path"]: (r["mtime_ns"], r["ctime_ns"], r["size"], r["content_hash"])
        for r in conn.execute(
            "SELECT path, mtime_ns, ctime_ns, size, content_hash FROM docs WHERE path >= ? AND path < ?",
            (lo, hi),
        )
    }
    files, scan_incomplete, unreadable = _iter_indexable_files(root_path)
    seen: set[str] = set(unreadable)
    added = updated = reused = 0

    for p, st in files:
        sp = str(p)
        seen.add(sp)
        prev = existing.get(sp)
        if (
            prev is not None
            and prev[0] == st.st_mtime_ns
            and prev[1] == st.st_ctime_ns
            and prev[2] == st.st_size
        ):
            continue
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        content_hash = hashlib.sha256(raw).hexdigest()
        if prev is not None and prev[3] == content_hash:
            conn.execute(
                "UPDATE docs SET mtime_ns = ?, ctime_ns = ?, indexed_at = ? WHERE path = ?",
                (st.st_mtime_ns, st.st_ctime_ns, time.time(), sp),
            )
            reused += 1
            continue
        text = raw.decode("utf-8", errors="replace")
        chunks = _chunk_file(p, text)
        if prev is not None:
            updated += 1
        else:
            added += 1
        _insert_doc_chunks(conn, sp, root_str, st, content_hash, chunks)

    pruned_paths = [] if scan_incomplete else [p for p in existing if p not in seen]
    _delete_doc_rows(conn, pruned_paths)
    access_key = f"{_ROOT_ACCESS_PREFIX}{root_str}"
    now = time.time()
    if now - _meta_float(conn, access_key) >= 60.0:
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            (access_key, str(now)),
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


def _root_missing(root: str) -> bool:
    """根目录是否确实已删除或不再是目录；权限等瞬时 OSError 不算缺失，避免误清。"""
    try:
        st = os.stat(root)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return not stat.S_ISDIR(st.st_mode)


def prune_stale_roots(
    conn: sqlite3.Connection,
    *,
    max_age_days: float = DEFAULT_MAX_ROOT_AGE_DAYS,
    force_vacuum: bool = False,
) -> dict[str, Any]:
    """清理已删除或长期未访问的历史根目录，并在空闲页足够多时 VACUUM 回收磁盘。"""
    now = time.time()
    age_days = float(max_age_days)
    age_prune = age_days > 0
    cutoff = now - age_days * 86400.0 if age_prune else None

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
        if last_ts <= 0.0:
            row = conn.execute(
                "SELECT MAX(indexed_at) FROM docs WHERE root = ?", (r,)
            ).fetchone()
            last_ts = float(row[0] or 0.0) if row else 0.0
        if _root_missing(r) or (age_prune and last_ts > 0.0 and last_ts < cutoff):
            stale_roots.append(r)

    stale_set = set(stale_roots)
    active_roots = [r for r in all_roots if r not in stale_set]
    pruned_docs = 0
    for r in stale_roots:
        lo, hi = _root_path_bounds(r)
        raw_paths = [
            row[0]
            for row in conn.execute(
                "SELECT path FROM docs WHERE root = ? OR (path >= ? AND path < ?)",
                (r, lo, hi),
            )
        ]
        paths = [
            p for p in raw_paths
            if not any(_path_under_root(p, ar) for ar in active_roots)
        ]
        _delete_doc_rows(conn, paths)
        pruned_docs += len(paths)
        orphan_ids = [
            row[0]
            for row in conn.execute(
                "SELECT id, path FROM chunks WHERE root = ? OR (path >= ? AND path < ?)",
                (r, lo, hi),
            )
            if not any(_path_under_root(row[1], ar) for ar in active_roots)
        ]
        if orphan_ids:
            conn.executemany(
                "DELETE FROM chunks_fts WHERE rowid = ?",
                [(cid,) for cid in orphan_ids],
            )
            conn.executemany("DELETE FROM chunks WHERE id = ?", [(cid,) for cid in orphan_ids])
        conn.execute("DELETE FROM meta WHERE key = ?", (f"{_ROOT_ACCESS_PREFIX}{r}",))

    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        (_LAST_PRUNE_KEY, str(now)),
    )
    conn.commit()

    freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
    vacuumed = False
    if (force_vacuum and (freelist > 0 or pruned_docs > 0)) or freelist >= _VACUUM_MIN_FREELIST_PAGES:
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("VACUUM")
            vacuumed = True
        except sqlite3.OperationalError:
            vacuumed = False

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


def _build_fts_bag_match(tokens: list[str]) -> str:
    """将含多字 CJK 的查询展开为词袋 AND（不要求字符严格紧邻），用于精确短语不足时补齐召回。"""
    parts: list[str] = []
    seen: set[str] = set()
    expanded = False
    for tok in tokens:
        norm = fts_split_cjk(tok).strip()
        if not norm:
            continue
        sub = norm.split()
        if len(sub) > 1:
            expanded = True
            for piece in sub:
                if piece not in seen:
                    seen.add(piece)
                    escaped = piece.replace('"', '""')
                    parts.append(f'"{escaped}"')
        else:
            if norm not in seen:
                seen.add(norm)
                escaped = norm.replace('"', '""')
                parts.append(f'"{escaped}"')
    if not expanded or not parts:
        return ""
    return " AND ".join(parts)


def _locate_hit(path: str, line_start: int, tokens: list[str], fallback_snippet: str) -> tuple[int, str]:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return line_start, fallback_snippet
    lines = text.splitlines()
    if not lines:
        return 1, fallback_snippet
    start_idx = min(max(0, line_start - 1), len(lines) - 1)
    # Markdown 按章节边界截取（含首行即 ATX 标题的 line_start=1 块），避免跨章节错位定位；
    # 非 Markdown 纯文本文件为单块，搜索整文件。
    end_idx = len(lines)
    if Path(path).suffix.lower() in MARKDOWN_EXTS:
        in_fence = False
        for i in range(start_idx):
            s = lines[i].lstrip()
            if s.startswith("```") or s.startswith("~~~"):
                in_fence = not in_fence
        for i in range(start_idx + 1, len(lines)):
            s = lines[i].lstrip()
            if s.startswith("```") or s.startswith("~~~"):
                in_fence = not in_fence
                continue
            if not in_fence and _ATX_HEADING_RE.match(lines[i]):
                end_idx = i
                break
    section = lines[start_idx:end_idx] or [fallback_snippet]
    offset, snippet = _extract_snippet(section, tokens)
    return start_idx + offset + 1, snippet or fallback_snippet


def _fetch_rows(
    conn: sqlite3.Connection,
    sql: str,
    expr: str,
    path_lo: str,
    path_hi: str,
    limit: int,
    extra_params: tuple[Any, ...] = (),
) -> list[sqlite3.Row]:
    """按文件去重后仍不足 limit 时扩大 LIMIT 重查，避免多块同文件挤占结果。"""
    fetch_limit = max(limit * 3, limit)
    while True:
        rows = list(conn.execute(sql, (expr, path_lo, path_hi, *extra_params, fetch_limit)))
        if len({r["path"] for r in rows}) >= limit or len(rows) < fetch_limit or fetch_limit >= 1000:
            return rows
        fetch_limit = min(fetch_limit * 2, 1000)


def search_docs(
    query: str,
    root: str | Path,
    *,
    max_results: int = 5,
    db_path: Path | None = None,
    rebuild: bool = False,
    since_ts: float | None = None,
    until_ts: float | None = None,
) -> dict[str, Any]:
    """同步根目录后执行 BM25 排序的 FTS5 检索（标题权重 3 倍于正文）。

    可选 ``since_ts`` / ``until_ts`` 直接下推到 ``docs.mtime_ns`` 过滤，避免前
    ``max_results`` 条被旧文档占满导致窗口内新文档在后过滤阶段被截断。
    """
    t0 = time.perf_counter()
    clean_q = query.strip()
    if not clean_q:
        raise ValueError("query 不能为空")
    limit = max(1, int(max_results))
    root_path = Path(os.path.realpath(os.path.expanduser(str(root))))
    if not root_path.is_dir():
        raise FileNotFoundError(f"索引根目录不存在或不是目录: {root}")
    root_str = str(root_path)
    path_lo, path_hi = _root_path_bounds(root_str)

    conn = open_index(db_path, rebuild=rebuild)
    try:
        sync_stat = sync_root(conn, root_path)
        _maybe_auto_prune(conn)
        tokens = _query_tokens(clean_q)
        match_expr = _build_fts_match(tokens)
        rows: list[sqlite3.Row] = []
        if match_expr:
            mtime_clauses: list[str] = []
            mtime_params: list[int] = []
            if since_ts is not None:
                mtime_clauses.append("d.mtime_ns >= ?")
                mtime_params.append(int(since_ts * 1_000_000_000))
            if until_ts is not None:
                mtime_clauses.append("d.mtime_ns <= ?")
                mtime_params.append(int(until_ts * 1_000_000_000))
            join_docs = "JOIN docs d ON d.path = c.path " if mtime_clauses else ""
            extra_where = (" AND " + " AND ".join(mtime_clauses)) if mtime_clauses else ""
            extra_params = tuple(mtime_params)
            sql = (
                "SELECT c.path, c.heading, c.line_start, c.snippet, "
                "bm25(chunks_fts, 0.0, 0.0, 3.0, 1.0) AS rank "
                "FROM chunks_fts "
                "JOIN chunks c ON c.id = chunks_fts.rowid "
                f"{join_docs}"
                f"WHERE chunks_fts MATCH ? AND c.path >= ? AND c.path < ?{extra_where} "
                "ORDER BY rank ASC LIMIT ?"
            )
            rows = _fetch_rows(conn, sql, match_expr, path_lo, path_hi, limit, extra_params)
            if len({r["path"] for r in rows}) < limit:
                bag_expr = _build_fts_bag_match(tokens)
                if bag_expr and bag_expr != match_expr:
                    bag_rows = _fetch_rows(conn, sql, bag_expr, path_lo, path_hi, limit, extra_params)
                    seen_p = {r["path"] for r in rows}
                    rows.extend(r for r in bag_rows if r["path"] not in seen_p)
            if not rows and " AND " in match_expr:
                or_expr = match_expr.replace(" AND ", " OR ")
                rows = _fetch_rows(conn, sql, or_expr, path_lo, path_hi, limit, extra_params)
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
        "count": len(results),
        "mode": "fts5",
        "engine": "fts5",
        "query": clean_q,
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
    parser.add_argument("--allow-broad-root", action="store_true", help="允许索引 home 或系统根目录（默认拒绝）")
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
    if not args.allow_broad_root:
        try:
            from local_seek import _is_broad_local_root
            broad = _is_broad_local_root(args.root)
        except Exception:
            broad = False
        if broad:
            parser.error(f"拒绝索引宽泛根目录 {args.root}；请指定具体项目目录，或显式加 --allow-broad-root")
    payload = search_docs(args.query, args.root, max_results=args.max_results, rebuild=args.rebuild)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
