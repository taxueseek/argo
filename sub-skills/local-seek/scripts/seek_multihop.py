#!/usr/bin/env python3
"""seek_multihop — 基于 SQLite FTS5 + 句级桥接激活的本地离线两跳检索（方案三）。"""
from __future__ import annotations
import hashlib
import math
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
import seek_fts
_MAX_PASSAGE_LINES = 18
_MAX_PASSAGE_CHARS = 1600
_MIN_PASSAGE_CHARS = 8
_EN_STOPWORDS = frozenset({
    "on", "in", "at", "to", "of", "by", "as", "is", "be", "or", "an", "it",
    "we", "he", "us", "up", "so", "no", "if", "do", "go",
    "the", "and", "for", "that", "this", "with", "from", "have", "has", "had",
    "are", "was", "were", "been", "being", "will", "would", "could", "should",
    "can", "may", "might", "not", "but", "into", "onto", "over", "under",
    "about", "after", "before", "between", "through", "during", "without",
    "within", "also", "more", "most", "other", "some", "such", "than", "then",
    "them", "they", "their", "there", "these", "those", "when", "where",
    "which", "while", "who", "whom", "what", "how", "why", "all", "any",
    "both", "each", "few", "many", "much", "only", "own", "same", "very",
    "just", "def", "class", "return", "import", "none", "true", "false",
    "uses", "using", "used", "relies", "rely", "based", "created", "create",
    "made", "make", "built", "build", "memory", "model", "system",
})
_ZH_FUNC_SPLIT = re.compile(
    r"(?:宣布|完成|正式|全资|收购|并购|任命|离职|加盟|加入|推出|发布|采用|独家|供应|供货|担任|位于|属于|成为|负责)"
    r"|[的了是在和与为对从被把由给让向于将及等或而也都就但这那个中上下内外之以所其并仍已曾又很更最可会要能想]"
)
_SENT_SPLIT_RE = re.compile(r"[。！？!?\n;；]+")
_EN_TERM_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]{1,}\b")
_ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_SENSITIVE_FILENAMES = frozenset({
    ".env", ".netrc", ".npmrc", ".pypirc", ".htpasswd", ".pgpass",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "credentials",
})
_SENSITIVE_EXTS = frozenset({
    ".pem", ".key", ".p12", ".pfx", ".jks", ".kdbx", ".env",
})

def _is_sensitive_file(fp: Path) -> bool:
    """硬拦截密钥/凭证文件，禁止写入本地明文 FTS5 缓存（即便 --dot 开启）。"""
    name = fp.name.lower()
    if name in _SENSITIVE_FILENAMES or name.startswith(".env."):
        return True
    if fp.suffix.lower() in _SENSITIVE_EXTS:
        return True
    return False

def _cache_subdir() -> Path:
    state = os.environ.get("ARGO_STATE_DIR", "").strip()
    if state:
        return Path(state).expanduser() / "local_seek_multihop"
    custom = os.environ.get("ARGO_CACHE_DIR", "").strip()
    if custom:
        return Path(custom).expanduser() / "local_seek_multihop"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "argo" / "local_seek_multihop"
    return Path.home() / ".cache" / "argo" / "local_seek_multihop"

_PRUNE_INTERVAL_S = 3600.0


def prune_dead_dbs(keep_db: Path | None = None, *, force: bool = False) -> int:
    """清理原根目录已不存在的多跳索引库（默认每小时最多清扫一次，避免热路径 O(N) 阻塞）。"""
    subdir = _cache_subdir()
    if not subdir.is_dir():
        return 0
    stamp_file = subdir / ".last_prune"
    now = time.time()
    if not force:
        try:
            if stamp_file.is_file() and (now - stamp_file.stat().st_mtime) < _PRUNE_INTERVAL_S:
                return 0
        except OSError:
            pass
    removed = 0
    keep_resolved = keep_db.resolve() if keep_db is not None else None
    for db_file in subdir.glob("mh-*.db"):
        if keep_resolved is not None and db_file.resolve() == keep_resolved:
            continue
        is_dead = False
        try:
            con = sqlite3.connect(str(db_file), timeout=0.05)
            try:
                row = None
                try:
                    row = con.execute("SELECT value FROM meta WHERE key = 'root_abs'").fetchone()
                except sqlite3.Error:
                    row = None
                if row and row[0]:
                    is_dead = not Path(row[0]).exists()
                else:
                    sample = con.execute("SELECT path FROM files LIMIT 3").fetchall()
                    if sample and all(not Path(r[0]).exists() for r in sample):
                        is_dead = True
            finally:
                con.close()
        except sqlite3.Error:
            continue
        if is_dead:
            for suffix in ("", "-wal", "-shm"):
                try:
                    Path(str(db_file) + suffix).unlink(missing_ok=True)
                except OSError:
                    pass
            removed += 1
    try:
        stamp_file.write_text(str(int(now)), encoding="utf-8")
    except OSError:
        pass
    return removed

def _default_db_path(root_abs: str) -> Path:
    digest = hashlib.sha256(root_abs.encode("utf-8")).hexdigest()[:16]
    return _cache_subdir() / f"mh-{digest}.db"

def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(db_path.parent, 0o700)
        except OSError:
            pass
    con = sqlite3.connect(str(db_path), timeout=8.0)
    if os.name == "posix" and db_path.exists():
        try:
            os.chmod(db_path, 0o600)
        except OSError:
            pass
    con.execute("PRAGMA journal_mode=WAL"); con.execute("PRAGMA synchronous=NORMAL"); con.execute("PRAGMA busy_timeout=8000")
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS passages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL,
            start_line INTEGER NOT NULL,
            text TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_passages_path ON passages(path);
        CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
            body,
            content='',
            tokenize='unicode61'
        );
        """
    )
    return con

def _split_passages(text: str) -> list[tuple[int, str]]:
    """按空行切段并限制单段最大行数/字符数，保留每段起始行号（1-based）。"""
    lines = text.splitlines()
    passages: list[tuple[int, str]] = []
    buf: list[str] = []
    start_line = 1; buf_chars = 0
    def _flush() -> None:
        nonlocal buf, buf_chars
        if not buf:
            return
        chunk = "\n".join(buf).strip()
        if len(chunk) >= _MIN_PASSAGE_CHARS:
            passages.append((start_line, chunk[:_MAX_PASSAGE_CHARS]))
        buf = []; buf_chars = 0
    for idx, line in enumerate(lines, start=1):
        if not line.strip():
            _flush(); continue
        if not buf:
            start_line = idx
        buf.append(line); buf_chars += len(line) + 1
        if len(buf) >= _MAX_PASSAGE_LINES or buf_chars >= _MAX_PASSAGE_CHARS:
            _flush()
    _flush(); return passages

def _walk_files(root: Path, exts: set[str] | None, dots: bool) -> list[Path]:
    """轻量目录扫描，复用 seek_fts 白名单与排除目录。"""
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if (dots or not d.startswith(".")) and d not in seek_fts._SKIP_DIRS
        ]
        for fn in filenames:
            if not dots and fn.startswith("."):
                continue
            fp = Path(dirpath) / fn
            if _is_sensitive_file(fp):
                continue
            ext = fp.suffix.lower()
            if exts:
                if ext.lstrip(".") not in exts and ext not in exts:
                    continue
            else:
                if ext in seek_fts._NON_INDEXABLE_EXTS:
                    continue
                if ext and ext not in seek_fts._INDEXABLE_EXTS:
                    continue
            files.append(fp)
    return files

def sync_index(
    root: str | Path,
    db_path: Path | None = None,
    exts: list[str] | None = None,
    dots: bool = False,
) -> dict[str, Any]:
    """按 mtime/size 增量同步本地目录的段落级 SQLite FTS5 索引。"""
    t0 = time.perf_counter(); root_path = Path(root).expanduser().resolve(); root_abs = str(root_path); target_db = db_path or _default_db_path(root_abs); ext_set = {e.strip().lstrip(".").lower() for e in (exts or []) if e.strip()} or None
    con = _connect(target_db)
    try:
        existing = {
            row[0]: (row[1], row[2])
            for row in con.execute("SELECT path, mtime_ns, size FROM files")
        }
        disk_files = _walk_files(root_path, ext_set, dots)
        seen_paths: set[str] = set()
        updated = 0
        for fp in disk_files:
            try:
                st = fp.stat()
            except OSError:
                continue
            if st.st_size <= 0 or st.st_size > seek_fts._MAX_FILE_BYTES:
                continue
            fp_str = str(fp); seen_paths.add(fp_str); prev = existing.get(fp_str)
            if prev == (st.st_mtime_ns, st.st_size):
                continue
            if seek_fts._is_binary(fp):
                continue
            try:
                raw = fp.read_bytes()[:seek_fts._MAX_BODY_BYTES]
            except OSError:
                continue
            text = raw.decode("utf-8", "replace"); passages = _split_passages(text)
            old_rows = con.execute(
                "SELECT id, text FROM passages WHERE path = ?", (fp_str,)
            ).fetchall()
            for pid, old_text in old_rows:
                old_body = seek_fts._index_body(old_text.encode("utf-8", "replace"))
                con.execute(
                    "INSERT INTO passages_fts(passages_fts, rowid, body) VALUES('delete', ?, ?)",
                    (pid, old_body),
                )
            con.execute("DELETE FROM passages WHERE path = ?", (fp_str,))
            for line_no, chunk in passages:
                cur = con.execute(
                    "INSERT INTO passages(path, start_line, text) VALUES(?, ?, ?)",
                    (fp_str, line_no, chunk),
                )
                pid = cur.lastrowid; body = seek_fts._index_body(chunk.encode("utf-8", "replace"))
                con.execute(
                    "INSERT INTO passages_fts(rowid, body) VALUES(?, ?)",
                    (pid, body),
                )
            con.execute(
                "INSERT OR REPLACE INTO files(path, mtime_ns, size) VALUES(?, ?, ?)",
                (fp_str, st.st_mtime_ns, st.st_size),
            )
            updated += 1
        removed = 0
        for stale_path in set(existing.keys()) - seen_paths:
            old_rows = con.execute(
                "SELECT id, text FROM passages WHERE path = ?", (stale_path,)
            ).fetchall()
            for pid, old_text in old_rows:
                old_body = seek_fts._index_body(old_text.encode("utf-8", "replace"))
                con.execute(
                    "INSERT INTO passages_fts(passages_fts, rowid, body) VALUES('delete', ?, ?)",
                    (pid, old_body),
                )
            con.execute("DELETE FROM passages WHERE path = ?", (stale_path,)); con.execute("DELETE FROM files WHERE path = ?", (stale_path,)); removed += 1
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('root_abs', ?)", (root_abs,))
        con.commit(); total_files = con.execute("SELECT COUNT(*) FROM files").fetchone()[0]; total_passages = con.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
    finally:
        con.close()
    prune_dead_dbs(keep_db=target_db)
    return {
        "db_path": str(target_db),
        "indexed_files": total_files,
        "indexed_passages": total_passages,
        "updated_files": updated,
        "removed_files": removed,
        "index_ms": int((time.perf_counter() - t0) * 1000),
    }

def _extract_terms(text: str) -> list[str]:
    terms: list[str] = []
    for m in _EN_TERM_RE.finditer(text or ""):
        tok = m.group(0).strip(".-_"); low = tok.lower()
        if len(low) >= 2 and not low.isdigit() and low not in _EN_STOPWORDS:
            terms.append(tok)
    for run in _ZH_RUN_RE.findall(text or ""):
        for seg in _ZH_FUNC_SPLIT.split(run):
            seg = seg.strip()
            if 2 <= len(seg) <= 8:
                terms.append(seg)
            elif len(seg) > 8:
                terms.append(seg[:4])
                terms.append(seg[-4:])
    return terms

def _query_units(text: str) -> set[str]:
    units: set[str] = set()
    for t in _extract_terms(text):
        low = t.lower(); units.add(low)
        if any("\u4e00" <= c <= "\u9fff" for c in low) and len(low) >= 2:
            for i in range(len(low) - 1):
                units.add(low[i:i + 2])
    return units

def _fts_or_query(text: str) -> str:
    """将多词/中文长串问句转为 FTS5 OR 短语表达式，避免整句 AND 或隔字导致 0 命中。"""
    raw_terms = _extract_terms(text)
    expanded: list[str] = list(raw_terms)
    for run in _ZH_RUN_RE.findall(text or ""):
        if len(run) >= 3:
            for i in range(len(run) - 1):
                expanded.append(run[i:i + 2])
    clauses: list[str] = []
    seen: set[str] = set()
    for t in expanded:
        k = t.lower()
        if k in seen:
            continue
        seen.add(k); q = seek_fts._build_match_query(t)
        if q:
            clauses.append(f"({q})")
        if len(clauses) >= 16:
            break
    return " OR ".join(clauses)

def _fts_query(con: sqlite3.Connection, match_expr: str, limit: int) -> list[dict[str, Any]]:
    if not match_expr:
        return []
    try:
        rows = con.execute(
            """
            SELECT p.id, p.path, p.start_line, p.text, bm25(passages_fts) AS bm
            FROM passages_fts
            JOIN passages p ON p.id = passages_fts.rowid
            WHERE passages_fts MATCH ?
            ORDER BY bm ASC
            LIMIT ?
            """,
            (match_expr, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    out: list[dict[str, Any]] = []
    for pid, path, line_no, text, bm in rows:
        score = max(0.01, -float(bm)) if bm is not None else 0.01
        out.append({
            "id": pid,
            "path": path,
            "line": line_no,
            "text": text,
            "score": score,
        })
    return out

def _activate_local_bridges(
    query: str,
    seeds: list[dict[str, Any]],
    max_terms: int = 3,
) -> list[dict[str, Any]]:
    """按 SAG2 §3.1 句级共现 + 稀缺度公式从本地种子段落激活桥接词。"""
    if not seeds or max_terms <= 0:
        return []
    q_units = _query_units(query); q_low = query.lower(); n_docs = len(seeds); max_s = max((s["score"] for s in seeds), default=1.0) or 1.0
    doc_tf: list[dict[str, int]] = []
    doc_sents: list[list[tuple[set[str], set[str]]]] = []
    display: dict[str, str] = {}
    df: dict[str, int] = {}
    q_df: dict[str, int] = {}
    for s in seeds:
        tf: dict[str, int] = {}
        for t in _extract_terms(s["text"]):
            k = t.lower(); tf[k] = tf.get(k, 0) + 1
            if k not in display or (any(c.isupper() for c in t) and not any(c.isupper() for c in display[k])):
                display[k] = t
        doc_tf.append(tf)
        for k in tf:
            df[k] = df.get(k, 0) + 1
        pairs: list[tuple[set[str], set[str]]] = []
        seen_q: set[str] = set()
        for sent in _SENT_SPLIT_RE.split(s["text"]):
            sent = sent.strip()
            if not sent:
                continue
            st = {t.lower() for t in _extract_terms(sent)}; su = _query_units(sent)
            seen_q |= (su & q_units)
            pairs.append((st, su))
        doc_sents.append(pairs)
        for u in seen_q:
            q_df[u] = q_df.get(u, 0) + 1
    def _idf(c: int) -> float:
        return math.log((n_docs - c + 0.5) / (c + 0.5) + 1.0)
    best: dict[str, dict[str, Any]] = {}
    for idx, s in enumerate(seeds):
        w_d = 0.5 + 0.5 * (s["score"] / max_s)
        for k, freq in doc_tf[idx].items():
            if k in q_units or k in q_low:
                continue
            idf_t = _idf(df.get(k, 1)); g_q = 0.0
            for st, su in doc_sents[idx]:
                if k in st:
                    ov = su & q_units
                    if ov:
                        g_q = max(g_q, sum(_idf(q_df.get(u, 1)) for u in ov))
            prio = w_d * (1.0 + math.log(freq)) * idf_t * (1.0 + g_q); disp = display.get(k, k)
            if disp.isascii() and (any(c.isupper() for c in disp) or any(c.isdigit() for c in disp)):
                prio *= 1.25
            prev = best.get(k)
            if prev is None or prio > prev["priority"]:
                best[k] = {
                    "term": disp,
                    "priority": round(prio, 4),
                    "cooccur": round(g_q, 4),
                    "seed_path": s["path"],
                }
    ranked = sorted(best.values(), key=lambda x: (x["priority"], x["cooccur"]), reverse=True)
    return ranked[:max_terms]

def multihop_search(
    query: str,
    root: str | Path,
    max_results: int = 15,
    hops: int = 2,
    max_seeds: int = 5,
    max_bridge_terms: int = 4,
    exts: list[str] | None = None,
    db_path: Path | None = None,
    dots: bool = False,
) -> dict[str, Any]:
    """执行本地 FTS5 增量索引 + 两跳桥接多跳检索。"""
    idx_meta = sync_index(root, db_path=db_path, exts=exts, dots=dots); t0 = time.perf_counter(); target_db = Path(idx_meta["db_path"]); con = _connect(target_db)
    try:
        exact_q = seek_fts._build_match_query(query); hop1 = _fts_query(con, exact_q, limit=max(max_results, max_seeds * 2)) if exact_q else []
        if len(hop1) < max_seeds:
            or_q = _fts_or_query(query); extra = _fts_query(con, or_q, limit=max(max_results, max_seeds * 2)); seen_ids = {r["id"] for r in hop1}
            for r in extra:
                if r["id"] not in seen_ids:
                    hop1.append(r); seen_ids.add(r["id"])
        visited = {r["id"] for r in hop1}
        results: list[dict[str, Any]] = []
        for r in hop1:
            results.append({
                "path": r["path"],
                "line": r["line"],
                "snippet": " ".join(r["text"].split())[:220],
                "score": round(r["score"], 4),
                "hop": 1,
                "via_term": "",
            })
        bridge_terms: list[dict[str, Any]] = []
        if hops >= 2 and hop1:
            seeds = hop1[:max_seeds]
            bridge_terms = _activate_local_bridges(query, seeds, max_terms=max_bridge_terms); max_h1 = max((r["score"] for r in hop1), default=1.0) or 1.0
            hop2_pool: dict[int, dict[str, Any]] = {}
            for bt in bridge_terms:
                term = bt["term"]; mq = seek_fts._build_match_query(term)
                if not mq:
                    continue
                hits = _fts_query(con, mq, limit=max_results)
                for h in hits:
                    if h["id"] in visited:
                        continue
                    sc = round(0.75 * max_h1 * (h["score"] / (h["score"] + 1.0)) * min(1.5, bt["priority"] / 2.0 + 0.5), 4); prev = hop2_pool.get(h["id"])
                    if prev is None or sc > prev["score"]:
                        hop2_pool[h["id"]] = {
                            "path": h["path"],
                            "line": h["line"],
                            "snippet": " ".join(h["text"].split())[:220],
                            "score": sc,
                            "hop": 2,
                            "via_term": term,
                        }
            hop2_ranked = sorted(hop2_pool.values(), key=lambda x: x["score"], reverse=True)
            h1_keep = results[: max(1, max_results // 2)]
            h2_keep = hop2_ranked[: max(1, max_results - len(h1_keep))]
            rem = results[len(h1_keep):] + hop2_ranked[len(h2_keep):]
            merged = h1_keep + h2_keep + rem
            results = merged[:max_results]
        else:
            results = results[:max_results]
    finally:
        con.close()
    return {
        "query": query,
        "root": str(Path(root).expanduser().resolve()),
        "engine": "fts5+multihop",
        "indexed_files": idx_meta["indexed_files"],
        "indexed_passages": idx_meta["indexed_passages"],
        "index_ms": idx_meta["index_ms"],
        "search_ms": int((time.perf_counter() - t0) * 1000),
        "bridge_terms": bridge_terms,
        "count": len(results),
        "results": results,
    }

def run_cli(args: Any, ap: Any) -> tuple[str, int]:
    """seek.py --multihop 的 CLI 适配入口（保持 seek.py 零行数膨胀）。"""
    import json
    if not args.query:
        return ap.format_help(), 0
    mh_path = Path(args.path).expanduser()
    if not mh_path.exists():
        return f"local-seek: 目录不存在 {mh_path}", 1
    mh_exts = [e.strip().lstrip(".") for e in args.type.split(",") if e.strip()] or None
    mh_res = multihop_search(
        args.query, mh_path, max_results=args.max or 15,
        exts=mh_exts, dots=args.dot,
    )
    if args.json:
        sep = (",", ":") if args.agent else None
        ind = None if args.agent else 2; return json.dumps(mh_res, ensure_ascii=False, indent=ind, separators=sep), (0 if mh_res["count"] else 1)
    if not mh_res["results"]:
        return f"local-seek: 未找到匹配（fts5+multihop · {mh_path} · {mh_res['search_ms']}ms）", 1
    bt_str = ", ".join(b["term"] for b in mh_res["bridge_terms"]) or "无"
    lines = [
        f"local-seek multihop · {mh_res['count']} 条 · 桥接词: {bt_str} "
        f"· 索引 {mh_res['index_ms']}ms / 检索 {mh_res['search_ms']}ms"
    ]
    for item in mh_res["results"]:
        via = f" via:{item['via_term']}" if item.get("via_term") else ""
        lines.append(f"[H{item['hop']}{via}] {item['path']}:{item['line']} | {item['snippet']}")
    return "\n".join(lines), 0
