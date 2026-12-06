#!/usr/bin/env python3
"""seek_fts — seek 内容搜索的 FTS5 持久倒排索引（opt-in，ARGO_LOCAL_FTS=1）。"""
from __future__ import annotations
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
_DB_NAME = "seek-fts.db"
_TTL_S = 300.0            # 索引新鲜度窗口（5 分钟）；过期才做增量刷新
_REFRESH_BUDGET_S = 1.0   # 查询路径上单次刷新的墙钟上界（清单 + 改动文件重读）
_REBUILD_BUDGET_S = 30.0  # 显式 rebuild 的墙钟上界（大树没建完就再跑一次续做）
_MAX_BODY_BYTES = 128 * 1024    # 单文件索引正文上限 128KB（瘦身治理：99.5% 源代码与文档均覆盖）
_MAX_FILE_BYTES = 256 * 1024    # 超过 256KB 坚决不入索引（防大 json、打包代码挤占）
_MAX_FILES_PER_QUERY = 160      # MATCH 按相关度取前 N 个文件再抽行
_MAX_LINES_PER_FILE = 200       # 单文件最多贡献的行（防单文件挤占）
_MAX_LINES_TOTAL = 4000         # 候选行总量上限（喂给池选择前的有界池）
_BUSY_TIMEOUT_MS = 8000
_INDEXABLE_EXTS = frozenset({
    ".py", ".ts", ".js", ".jsx", ".tsx", ".rs", ".go", ".c", ".cpp", ".h", ".hpp",
    ".java", ".kt", ".swift", ".md", ".markdown", ".mdx", ".yaml", ".yml", ".toml",
    ".sh", ".bash", ".zsh", ".sql", ".html", ".css", ".json", ".txt", ".rst"
})
_NON_INDEXABLE_EXTS = frozenset({
    ".jsonl", ".csv", ".tsv", ".npy", ".npz", ".pkl", ".png", ".jpg",
    ".jpeg", ".gif", ".webp", ".pdf", ".zip", ".tar", ".gz", ".db", ".sqlite",
    ".sqlite3", ".min.js", ".min.css", ".map", ".bundle.js"
})
_SKIP_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".tox",
    ".mypy_cache", ".ruff_cache", ".pytest_cache", ".trash", "dist",
    "build", "target", ".gradle", ".idea", ".vscode", ".mimosa",
    "rollout", "logs", "log", "backups", "tmp", "temp", ".cache",
    "transcript", "brain", "datasets", "site-packages",
})
_TEXT_SNIFF_BYTES = 8192
_CJK_CLASS = ("\u3040-\u30ff" "\u3400-\u4dbf" "\u4e00-\u9fff" "\uf900-\ufaff" "\uac00-\ud7af" "\U00020000-\U0002fa1f")
_CJK_RUN = re.compile(f"[{_CJK_CLASS}]+")
_TOKEN = re.compile(f"[{_CJK_CLASS}]+|[A-Za-z0-9_]+")
_SPLIT = re.compile(
    f"(?<=[{_CJK_CLASS}])(?=[{_CJK_CLASS}])"
    f"|(?<=[A-Za-z0-9])(?=[{_CJK_CLASS}])"
    f"|(?<=[{_CJK_CLASS}])(?=[A-Za-z0-9])"
    f"|(?<=[{_CJK_CLASS}A-Za-z0-9])(?=[^\\s{_CJK_CLASS}A-Za-z0-9])"
    f"|(?<=[^\\s{_CJK_CLASS}A-Za-z0-9])(?=[{_CJK_CLASS}A-Za-z0-9])"
)
_CAMEL_SPLIT = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\d|\b)|[0-9]+")
_IDENT_RUN = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")
_DEF_SYM_RE = re.compile(
    r"^\s*(?:(?:async|pub|export|public|private|protected|static|inline|const)\s+)*"
    r"(?:def|class|fn|func|struct|interface|enum|type|trait)\s+([A-Za-z_]\w*)",
    re.M,
)

def _expand_identifiers(text: str) -> str:
    """代码标识符展开：把 camelCase / snake_case 拆成子词附加，保留原词。"""
    extra: list[str] = []
    seen: set[str] = set()
    for ident in _IDENT_RUN.findall(text):
        if "_" in ident or any(c.isupper() for c in ident[1:]):
            parts: list[str] = []
            for seg in ident.split("_"):
                if seg:
                    parts.extend(m.group(0).lower() for m in _CAMEL_SPLIT.finditer(seg))
            for p in parts:
                if len(p) >= 2 and p not in seen:
                    seen.add(p); extra.append(p)
    if not extra: return text
    return text + "\n" + " ".join(extra)

def _extract_symbols(text: str) -> str:
    """抽取文件内的符号定义名并做标识符子词展开（供 BM25F symbols 域）。"""
    syms = _DEF_SYM_RE.findall(text)
    if not syms: return ""
    joined = " ".join(syms); return _expand_identifiers(joined)

def _path_terms(path: str) -> str:
    """抽取路径与文件名词元并展开驼峰/蛇形（供 BM25F path_terms 域）。"""
    parts = re.findall(r"[A-Za-z0-9_]+|[" + _CJK_CLASS + r"]+", path); raw = " ".join(parts)
    if raw.isascii(): return _expand_identifiers(raw)
    return _SPLIT.sub(" ", _expand_identifiers(raw))

def _index_body(raw: bytes) -> str:
    """字节 → 索引正文。支持标识符子词展开与 CJK 逐字切分。"""
    if raw.isascii(): return _expand_identifiers(raw.decode("ascii", "replace"))
    text = raw.decode("utf-8", "replace"); return _SPLIT.sub(" ", _expand_identifiers(text))

def _build_match_query(keyword: str, max_terms: int = 16):
    """查侧改写：CJK 逐字短语 + ASCII/驼峰蛇形拆分前缀星；无 token 可用时返回 None。"""
    if not keyword or not keyword.strip(): return None
    parts = _TOKEN.findall(keyword)
    if not parts or len(parts) > max_terms: return None
    out = []
    for part in parts:
        if _CJK_RUN.fullmatch(part):
            out.append('"' + " ".join(part) + '"')
        elif "_" in part or any(c.isupper() for c in part[1:]):
            sub: list[str] = []
            for seg in part.split("_"):
                if seg:
                    sub.extend(m.group(0).lower() for m in _CAMEL_SPLIT.finditer(seg))
            if len(sub) > 1:
                sub_expr = " AND ".join(f'"{s}"*' for s in sub if len(s) >= 2)
                if sub_expr:
                    out.append(f'("{part}"* OR ({sub_expr}))'); continue
            out.append(f'"{part}"*')
        else:
            out.append(f'"{part}"*')
    return " ".join(out)

def _truthy(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "on")

def enabled() -> bool:
    """总开关：ARGO_LOCAL_FTS=1 才启用（对齐 ARGO_LOCAL_IMAGE 的 opt-in 先例）。"""
    return _truthy(os.environ.get("ARGO_LOCAL_FTS", ""))

def index_db_path() -> Path:
    """索引库路径：ARGO_STATE_DIR 优先（与 argo 状态同域），否则历史默认目录。"""
    root = os.environ.get("ARGO_STATE_DIR", "").strip() or "~/.cache/unified-search"; return Path(os.path.expanduser(root)) / _DB_NAME

def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(str(index_db_path()), timeout=_BUSY_TIMEOUT_MS / 1000); con.execute("PRAGMA journal_mode=WAL"); con.execute("PRAGMA synchronous=NORMAL"); con.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}"); _ensure_schema(con)
    return con

def _ensure_schema(con: sqlite3.Connection) -> None:
    con.execute("CREATE TABLE IF NOT EXISTS files (" " path TEXT PRIMARY KEY, mtime REAL NOT NULL, size INTEGER NOT NULL," " root TEXT NOT NULL)"); con.execute("CREATE INDEX IF NOT EXISTS files_root ON files(root)")
    cols = {r[1] for r in con.execute("PRAGMA table_info(content)").fetchall()}
    if cols and cols != {"path", "path_terms", "symbols", "body"}:
        con.execute("DROP TABLE IF EXISTS content"); con.execute("DELETE FROM files"); con.execute("DELETE FROM meta")
    con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS content USING fts5(" " path UNINDEXED, path_terms, symbols, body, tokenize='unicode61')")
    con.execute("CREATE TABLE IF NOT EXISTS meta (" " root TEXT PRIMARY KEY, updated_ts REAL, complete INTEGER, files INTEGER)")

def _list_files(root: str, dots: bool) -> list[str] | None:
    """`rg --files` 生成文件清单（与 rg 搜索覆盖面 parity 的关键）。"""
    cmd = ["rg", "--files"]
    if dots: cmd += ["--hidden", "--follow"]
    for d in sorted(_SKIP_DIRS):
        cmd += ["-g", f"!{d}"]
    cmd.append(root)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=_REFRESH_BUDGET_S * 4)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode not in (0, 1, 2): return None
    lines = [ln for ln in proc.stdout.splitlines() if ln]; return lines if lines else None

def _is_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return b"\x00" in f.read(_TEXT_SNIFF_BYTES)
    except OSError:
        return True  # 读不了 = 当二进制跳过（软链断、权限洞都不放大成故障）
_PRUNE_VACUUM_MIN_ROWS = 100

def prune_dead_roots(vacuum: bool = False) -> dict:
    """清理已消失根的残留行：目录没了，该根的 files/content/meta 行永不回收"""
    out = {"pruned_roots": [], "pruned_rows": 0, "vacuumed": 0}
    try:
        con = _connect()
    except sqlite3.Error:
        return out
    try:
        dead = [r for (r,) in con.execute("SELECT root FROM meta").fetchall()
                if not os.path.isdir(r)]
        for r in dead:
            n = con.execute("SELECT COUNT(*) FROM files WHERE root = ?",
                            (r,)).fetchone()[0]
            con.execute("DELETE FROM files WHERE root = ?", (r,))
            con.execute("DELETE FROM content WHERE path LIKE ? ESCAPE '\\'",
                        (_like_prefix(r),))
            con.execute("DELETE FROM meta WHERE root = ?", (r,))
            out["pruned_roots"].append(r)
            out["pruned_rows"] += n
        if out["pruned_rows"]:
            con.commit()
        if vacuum or (out["pruned_rows"] >= _PRUNE_VACUUM_MIN_ROWS):
            con.execute("VACUUM"); out["vacuumed"] = 1
        con.commit()
    except sqlite3.Error:
        pass  # 维护失败不放大成搜索故障（与本文件其余容错同纪律）
    finally:
        con.close()
    return out

def refresh(root: str, dots: bool = False, budget_s: float | None = None,
            force: bool = False) -> dict:
    """增量刷新一个根的索引：清单 diff → 重读改动文件 → 删除消失文件。"""
    t0 = time.monotonic(); budget = budget_s if budget_s is not None else _REFRESH_BUDGET_S; root_abs = os.path.abspath(os.path.expanduser(root))
    prune_dead_roots(vacuum=False)  # 顺手清消失根（成本=每根一次 isdir）
    out = {"root": root_abs, "indexed": 0, "changed": 0, "deleted": 0,
           "complete": 0, "elapsed_ms": 0}
    listing = _list_files(root_abs, dots)
    if listing is None: return out
    con = _connect()
    try:
        old = dict(con.execute("SELECT path, mtime FROM files WHERE root = ?",
                               (root_abs,)).fetchall())
        want = set(listing); deadline = time.monotonic() + budget; rows = []
        for p in listing:
            try:
                st = os.stat(p)  # stat 而非 lstat：--follow 语义下链目标为准
            except OSError:
                continue
            mtime, size = st.st_mtime, st.st_size
            if not force and p in old and abs(old[p] - mtime) < 1e-6: continue
            if size == 0 or size > _MAX_FILE_BYTES: continue
            ext = os.path.splitext(p)[1].lower()
            if ext not in _INDEXABLE_EXTS: continue
            if ext in _NON_INDEXABLE_EXTS: continue
            path_obj = Path(p)
            if _is_binary(path_obj): continue
            try:
                with open(path_obj, "rb") as f:
                    raw = f.read(_MAX_BODY_BYTES)
            except OSError:
                continue
            rows.append((p, mtime, size, raw)); out["changed"] += 1
            if time.monotonic() >= deadline: break
        complete = time.monotonic() < deadline
        if rows:
            con.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?)",
                            [(p, m, s, root_abs) for p, m, s, _ in rows])
            for p, _m, _s, raw in rows:
                if p in old:  # 只在确实有旧行时才删——首建时逐条 DELETE 是 O(n²)
                    con.execute("DELETE FROM content WHERE path = ?", (p,))
                text_decoded = raw.decode("utf-8", "replace"); con.execute("INSERT INTO content(path, path_terms, symbols, body) VALUES (?, ?, ?, ?)", (p, _path_terms(p), _extract_symbols(text_decoded), _index_body(raw)))
            out["indexed"] = len(rows)
        gone = [p for p in old if p not in want]
        if gone:
            con.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in gone]); con.executemany("DELETE FROM content WHERE path = ?", [(p,) for p in gone]); out["deleted"] = len(gone)
        total = con.execute("SELECT COUNT(*) FROM files WHERE root = ?",
                            (root_abs,)).fetchone()[0]
        con.execute("INSERT OR REPLACE INTO meta VALUES (?,?,?,?)",
                    (root_abs, time.time(), 1 if complete else 0, total))
        con.commit(); out["complete"] = 1 if complete else 0
    except sqlite3.Error:
        out["complete"] = 0  # 写失败按索引不可用降级，不放大成搜索故障
    finally:
        con.close()
    out["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 1); return out
_REGEX_META = set("\\^$.[]|()*+?{}")

def query_suitable(query: str) -> bool:
    """FTS 快路径的查询门：无正则元字符、有可检索 token。不满足则走 rg。"""
    if not enabled() or not query or any(c in _REGEX_META for c in query): return False
    return _build_match_query(query) is not None

def content_candidates(query: str, root: str, dots: bool = False,
                       since_ts: float | None = None,
                       until_ts: float | None = None) -> list | None:
    """FTS 候选行：(路径, 行号, 片段) 列表；None = 索引不可用，回退 rg。"""
    root_abs = os.path.abspath(os.path.expanduser(root)); match = _build_match_query(query)
    if match is None or not enabled(): return None
    try:
        con = _connect()
    except sqlite3.Error:
        return None
    try:
        row = _covering_meta(con, root_abs)
        if row is None or (time.time() - row[1]) >= _TTL_S:
            refresh(root_abs, dots=dots); row = _covering_meta(con, root_abs)
        if row is None or not row[2]:
            return None  # 建不起来或未建成 → rg 主路（宁可慢不可漏）
        where = ["f.path LIKE ? ESCAPE '\\'"]
        params: list = [_like_prefix(root_abs)]
        if since_ts is not None:
            where.append("f.mtime >= ?"); params.append(since_ts)
        if until_ts is not None:
            where.append("f.mtime <= ?"); params.append(until_ts)
        sql = (
            "SELECT f.path FROM content JOIN files f ON f.path = content.path "
            "WHERE content MATCH ? AND " + " AND ".join(where) +
            " ORDER BY bm25(content, 5.0, 3.0, 1.0) LIMIT ?")
        hits = [r[0] for r in
                con.execute(sql, [match] + params + [_MAX_FILES_PER_QUERY])]
        if not hits:
            return []  # 索引完整且新鲜 → 这是真没有
        q_low = query.lower(); q_sub_terms = [t.lower() for t in _TOKEN.findall(query) if len(t) >= 2]
        out: list = []
        total = 0
        for path in hits:
            per_file = 0
            try:
                with open(path, "rb") as f:
                    data = f.read(_MAX_BODY_BYTES)
            except OSError:
                continue
            for ln, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                line_low = line.lower()
                if q_low in line_low or (len(q_sub_terms) >= 2 and all(t in line_low for t in q_sub_terms)):
                    t = line.strip()  # 截断口径与 seek.truncate 逐位一致
                    out.append((path, ln,
                                t if len(t) <= 120 else t[:119] + "…"))
                    per_file += 1; total += 1
                    if (per_file >= _MAX_LINES_PER_FILE
                            or total >= _MAX_LINES_TOTAL):
                        break
            if total >= _MAX_LINES_TOTAL: break
        return out
    except sqlite3.Error:
        return None
    finally:
        con.close()

def _covering_meta(con: sqlite3.Connection, root_abs: str):
    """找已覆盖查询根的索引 meta：root 等于查询根，或查询根在其子树下。"""
    best = None
    for r, ts, comp in con.execute("SELECT root, updated_ts, complete FROM meta").fetchall():
        if root_abs == r or root_abs.startswith(r.rstrip(os.sep) + os.sep):
            if best is None or len(r) < len(best[0]): best = (r, ts, comp)
    return best

def _like_prefix(root_abs: str) -> str:
    """路径前缀的 LIKE 模式；把 LIKE 通配与转义符按 SQLite 语义转义。"""
    esc = root_abs.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    try:
        is_dir = os.path.isdir(root_abs)
    except OSError:
        is_dir = True  # 判不了按目录处理：宁多不少，零命中仍可回退 rg
    if not is_dir: return esc
    if esc.endswith(os.sep):
        return esc + "%"  # 文件系统根（或调用方传入的尾随分隔符）：直接挂 %
    return esc + os.sep + "%"

def _cli() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="seek FTS 索引管理"); ap.add_argument("action", choices=["rebuild", "status", "prune"]); ap.add_argument("path", nargs="?", default=".", help="索引根目录")
    ap.add_argument("--dots", action="store_true", help="含隐藏目录与软链")
    ap.add_argument("--vacuum", action="store_true",
                    help="prune 时无视死行阈值强制 VACUUM 回收磁盘")
    args = ap.parse_args(); root = os.path.abspath(os.path.expanduser(args.path))
    if args.action == "prune":
        info = prune_dead_roots(vacuum=args.vacuum); db_size = index_db_path().stat().st_size if index_db_path().is_file() else 0; info["db_bytes"] = db_size; print(json.dumps(info, ensure_ascii=False)); return 0
    if args.action == "rebuild":
        info = refresh(root, dots=args.dots, budget_s=_REBUILD_BUDGET_S, force=True); print(json.dumps(info, ensure_ascii=False)); return 0 if info["complete"] else 1
    try:
        con = _connect()
    except sqlite3.Error as e:
        print(json.dumps({"root": root, "error": str(e)[:120]}, ensure_ascii=False))
        return 1
    row = con.execute("SELECT updated_ts, complete FROM meta WHERE root = ?",
                      (root,)).fetchone()
    n = con.execute("SELECT COUNT(*) FROM files WHERE root = ?",
                    (root,)).fetchone()[0]
    if row is None:
        print(json.dumps({"root": root, "indexed": n, "status": "empty"},
                         ensure_ascii=False))
        return 1
    print(json.dumps({"root": root, "indexed": n,
                      "age_s": round(time.time() - row[0], 1),
                      "complete": row[1]}, ensure_ascii=False))
    return 0
if __name__ == "__main__":
    sys.exit(_cli())
