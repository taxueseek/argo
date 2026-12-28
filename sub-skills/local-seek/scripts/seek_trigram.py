#!/usr/bin/env python3
"""seek_trigram.py — 跨平台轻量 Trigram 稀疏候选索引（不存正文，零外部依赖）。

原理（Zoekt / Google Code Search 轻量版）：
  1. 只存「3-byte trigram -> file_id 列表」与文件元数据（路径/mtime/size），不存原文，
     体积仅为 FTS5 全文索引的 1/20–1/30（典型仓库 300 KB–3 MB）。
  2. 冷查全新关键词时，先用 Trigram 交集在 <1 ms 内将数万文件缩减到 1–20 个候选文件，
     再实时读取候选文件做精确逐行验证；候选过多（如常见关键字）自动回退多线程 rg。
  3. 全平台（Windows / macOS / Linux）纯 Python stdlib 实现，增量按 mtime 刷新。
"""
from __future__ import annotations

import array
import fnmatch
import hashlib
import json
import os
import re
import struct
import threading
import time
import zlib
from pathlib import Path
from typing import Iterable

_MAGIC = b"ATG1"
_MAX_FILES = 15000
_MAX_FILE_BYTES = 512 * 1024
_MAX_CANDIDATE_FILES = 160
_PRUNE_RATIO = 0.60
_INDEX_TTL_CHECK_S = 2.0
_FRESH_STAT_FILE_CAP = 2500
_LARGE_REPO_MAX_AGE_S = 30.0

_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build", "target",
    ".trash", ".Trash", ".cache", ".next", ".nuxt", "coverage", ".tox",
    "site-packages", "eggs", ".eggs",
})

_TEXT_EXTS = frozenset({
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".hpp", ".java", ".kt",
    ".swift", ".rb", ".php", ".cs", ".sh", ".zsh", ".bash", ".sql",
    ".css", ".scss", ".less", ".html", ".htm", ".vue", ".svelte",
    ".md", ".markdown", ".txt", ".rst", ".org", ".tex",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".xml", ".csv", ".tsv", ".graphql", ".proto", ".dockerfile",
})

_MEM_LOCK = threading.RLock()
_MEM_CACHE: dict[str, tuple[int, "_TrigramIndex"]] = {}
_BUILD_INFLIGHT: set[str] = set()
_BUILD_LOCK = threading.Lock()


def _cache_dir() -> Path:
    env_dir = os.environ.get("ARGO_STATE_DIR", "").strip()
    if env_dir:
        return Path(os.path.expanduser(env_dir)) / "trigram"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return Path(base) / "unified-search" / "trigram"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        return Path(xdg) / "unified-search" / "trigram"
    return Path(os.path.expanduser("~/.cache/unified-search/trigram"))


_TRIGRAM_PRUNE_INTERVAL_S = 6 * 3600.0
_TRIGRAM_MAX_AGE_S = 30 * 86400.0
_TRIGRAM_MAX_FILES = 24
_TRIGRAM_MAX_BYTES = 128 * 1024 * 1024
_last_trigram_prune_mono = 0.0


def _prune_stale_trigrams(cache_dir: Path, *, keep: Path | None = None, force: bool = False) -> int:
    """有界清理 trigram 缓存：淘汰过期、超量或超容量上限的最老 .zidx，永不删刚写入的 keep。"""
    global _last_trigram_prune_mono
    now_mono = time.monotonic()
    if not force and (now_mono - _last_trigram_prune_mono) < _TRIGRAM_PRUNE_INTERVAL_S:
        return 0
    _last_trigram_prune_mono = now_mono
    try:
        entries: list[tuple[float, int, Path]] = []
        for p in cache_dir.glob("tg-*.zidx"):
            try:
                st = p.stat()
                entries.append((st.st_mtime, st.st_size, p))
            except OSError:
                continue
    except OSError:
        return 0
    entries.sort(key=lambda x: x[0], reverse=True)
    cutoff = time.time() - _TRIGRAM_MAX_AGE_S
    removed = 0
    kept_count = 0
    kept_bytes = 0
    rest: list[tuple[float, int, Path]] = []
    for mtime, size, p in entries:
        if keep is not None and p == keep:
            kept_count += 1
            kept_bytes += size
        else:
            rest.append((mtime, size, p))
    for mtime, size, p in rest:
        if mtime >= cutoff and kept_count < _TRIGRAM_MAX_FILES and (kept_bytes + size) <= _TRIGRAM_MAX_BYTES:
            kept_count += 1
            kept_bytes += size
            continue
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _index_path(root_real: str) -> Path:
    tag = hashlib.sha1(root_real.encode("utf-8")).hexdigest()[:16]
    return _cache_dir() / f"tg-{tag}.zidx"


def _root_stamp(root_real: str) -> tuple[int, int]:
    """廉价目录变化戳：根目录 mtime_ns + .git/index 或 .git/HEAD mtime_ns。"""
    m1 = 0
    m2 = 0
    try:
        m1 = os.stat(root_real).st_mtime_ns
    except OSError:
        pass
    for rel in (".git/index", ".git/HEAD"):
        try:
            m2 = max(m2, os.stat(os.path.join(root_real, rel)).st_mtime_ns)
        except OSError:
            continue
    return m1, m2


def _extract_trigrams(data: bytes) -> set[int]:
    """从 UTF-8 小写字节流提取唯一 uint24 trigram 集合。"""
    n = len(data)
    if n < 3:
        return set()
    # 使用 memoryview 切片 + set 去重，纯 C 层循环
    out: set[int] = set()
    # 针对大文本采样限流，防止单文件产生过多噪声 trigram
    if n > _MAX_FILE_BYTES:
        data = data[:_MAX_FILE_BYTES]
        n = _MAX_FILE_BYTES
    b0 = data[0]
    b1 = data[1]
    for i in range(2, n):
        b2 = data[i]
        out.add((b0 << 16) | (b1 << 8) | b2)
        b0 = b1
        b1 = b2
    return out


class _TrigramIndex:
    __slots__ = ("root", "stamp", "files", "dirs", "complete", "postings", "pruned", "built_at", "last_check")

    def __init__(
        self,
        root: str,
        stamp: tuple[int, int],
        files: list[tuple[str, int, int]],
        postings: dict[int, array.array],
        pruned: frozenset[int],
        built_at: float,
        dirs: list[tuple[str, int]] | None = None,
        complete: bool = True,
    ) -> None:
        self.root = root
        self.stamp = stamp
        self.files = files
        self.dirs = dirs or []
        self.complete = complete
        self.postings = postings
        self.pruned = pruned
        self.built_at = built_at
        self.last_check = time.monotonic()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = json.dumps({
            "root": self.root,
            "stamp": list(self.stamp),
            "built_at": self.built_at,
            "files": self.files,
            "dirs": self.dirs,
            "complete": self.complete,
            "pruned": list(self.pruned),
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        chunks = [struct.pack("<I", len(meta)), meta, struct.pack("<I", len(self.postings))]
        for tri, arr in self.postings.items():
            raw = arr.tobytes()
            chunks.append(struct.pack("<II", tri, len(arr)))
            chunks.append(raw)
        blob = _MAGIC + zlib.compress(b"".join(chunks), level=1)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with tmp.open("wb") as f:
                f.write(blob)
            for _attempt in range(3):
                try:
                    os.replace(tmp, path); break
                except PermissionError:
                    if _attempt == 2: raise
                    time.sleep(0.05 * (_attempt + 1))
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        _prune_stale_trigrams(path.parent, keep=path)

    @classmethod
    def load(cls, path: Path) -> "_TrigramIndex | None":
        try:
            raw = path.read_bytes()
            if not raw.startswith(_MAGIC):
                return None
            body = zlib.decompress(raw[4:])
            mv = memoryview(body)
            total_len = len(body)
            off = 0
            if off + 4 > total_len:
                return None
            (meta_len,) = struct.unpack_from("<I", mv, off); off += 4
            if off + meta_len + 4 > total_len:
                return None
            meta = json.loads(bytes(mv[off:off + meta_len]).decode("utf-8")); off += meta_len
            (n_post,) = struct.unpack_from("<I", mv, off); off += 4
            postings: dict[int, array.array] = {}
            for _ in range(n_post):
                if off + 8 > total_len:
                    return None
                tri, count = struct.unpack_from("<II", mv, off); off += 8
                nbytes = count * 4
                if off + nbytes > total_len:
                    return None
                arr = array.array("I")
                arr.frombytes(mv[off:off + nbytes])
                off += nbytes
                postings[tri] = arr
            files = [(f[0], int(f[1]), int(f[2])) for f in meta["files"]]
            dirs = [(d[0], int(d[1])) for d in meta.get("dirs", ())]
            stamp = (int(meta["stamp"][0]), int(meta["stamp"][1]))
            return cls(
                root=str(meta["root"]),
                stamp=stamp,
                files=files,
                postings=postings,
                pruned=frozenset(int(x) for x in meta.get("pruned", ())),
                built_at=float(meta.get("built_at", 0.0)),
                dirs=dirs,
                complete=bool(meta.get("complete", False)),
            )
        except Exception:
            return None


def _is_text_file(name: str) -> bool:
    ext = os.path.splitext(name)[1].lower()
    if ext in _TEXT_EXTS:
        return True
    low = name.lower()
    return low in ("makefile", "dockerfile", "readme", "license", "gemfile", "rakefile")


def _walk_files(root_real: str) -> tuple[list[tuple[str, str, int, int]], list[tuple[str, int]], bool]:
    """收集目录下所有可索引文件、子目录 mtime 与完整性标记。"""
    out: list[tuple[str, str, int, int]] = []
    dirs: list[tuple[str, int]] = []
    complete = True
    for dirpath, dirnames, filenames in os.walk(root_real):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _SKIP_DIRS and not d.startswith(".")
        )
        rel_dir = os.path.relpath(dirpath, root_real)
        if rel_dir == ".":
            rel_dir = ""
        try:
            dirs.append((rel_dir, os.stat(dirpath).st_mtime_ns))
        except OSError:
            pass
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            if not _is_text_file(fname):
                continue
            abs_p = os.path.join(dirpath, fname)
            try:
                st = os.stat(abs_p)
            except OSError:
                continue
            if st.st_size <= 0:
                continue
            if st.st_size > _MAX_FILE_BYTES:
                complete = False
                continue
            if len(out) >= _MAX_FILES:
                complete = False
                return out, dirs, complete
            rel_p = os.path.join(rel_dir, fname) if rel_dir else fname
            out.append((rel_p, abs_p, st.st_mtime_ns, st.st_size))
    return out, dirs, complete


def _index_is_fresh(idx: _TrigramIndex, root_real: str) -> bool:
    if _root_stamp(root_real) != idx.stamp:
        return False
    for rel_dir, dir_mt in idx.dirs:
        dp = os.path.join(root_real, rel_dir) if rel_dir else root_real
        try:
            if os.stat(dp).st_mtime_ns != dir_mt:
                return False
        except OSError:
            return False
    if len(idx.files) <= _FRESH_STAT_FILE_CAP:
        for rel_p, f_mt, f_sz in idx.files:
            try:
                st = os.stat(os.path.join(root_real, rel_p))
            except OSError:
                return False
            if st.st_mtime_ns != f_mt or st.st_size != f_sz:
                return False
    elif (time.time() - idx.built_at) > _LARGE_REPO_MAX_AGE_S:
        return False
    return True


def build_index(root: str | Path) -> dict[str, int | float | str]:
    """为指定目录构建（或全量刷新）Trigram 稀疏候选索引并返回统计。"""
    t0 = time.perf_counter()
    root_real = os.path.realpath(os.path.expanduser(str(root)))
    if not os.path.isdir(root_real):
        return {"root": root_real, "files": 0, "trigrams": 0, "pruned": 0, "size_kb": 0.0, "elapsed_ms": 0.0, "index_path": ""}
    stamp = _root_stamp(root_real)
    walked, dirs, complete = _walk_files(root_real)
    files: list[tuple[str, int, int]] = []
    postings_lists: dict[int, list[int]] = {}
    for rel_p, abs_p, mtime_ns, size in walked:
        try:
            with open(abs_p, "rb") as f:
                raw = f.read(_MAX_FILE_BYTES)
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue  # 跳过二进制文件
        fid = len(files)
        files.append((rel_p, mtime_ns, size))
        try:
            low_bytes = raw.decode("utf-8", errors="replace").lower().encode("utf-8")
        except Exception:
            low_bytes = raw.lower()
        for tri in _extract_trigrams(low_bytes):
            postings_lists.setdefault(tri, []).append(fid)

    n_files = len(files)
    prune_cut = max(32, int(n_files * _PRUNE_RATIO))
    pruned: set[int] = set()
    postings: dict[int, array.array] = {}
    for tri, fids in postings_lists.items():
        if n_files >= 50 and len(fids) > prune_cut:
            pruned.add(tri)
        else:
            postings[tri] = array.array("I", fids)

    idx = _TrigramIndex(root_real, stamp, files, postings, frozenset(pruned), time.time(), dirs=dirs, complete=complete)
    idx_path = _index_path(root_real)
    idx.save(idx_path)
    st_mtime = idx_path.stat().st_mtime_ns if idx_path.is_file() else 0
    with _MEM_LOCK:
        if len(_MEM_CACHE) > 16:
            _MEM_CACHE.clear()
        _MEM_CACHE[root_real] = (st_mtime, idx)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    size_kb = round(idx_path.stat().st_size / 1024, 1) if idx_path.is_file() else 0.0
    return {
        "root": root_real,
        "files": n_files,
        "trigrams": len(postings),
        "pruned": len(pruned),
        "size_kb": size_kb,
        "elapsed_ms": elapsed_ms,
        "index_path": str(idx_path),
    }


def _get_index(root_real: str) -> _TrigramIndex | None:
    if not os.path.isdir(root_real):
        return None
    idx_path = _index_path(root_real)
    with _MEM_LOCK:
        cached = _MEM_CACHE.get(root_real)
        if cached is not None:
            idx = cached[1]
            now = time.monotonic()
            if (now - idx.last_check) < _INDEX_TTL_CHECK_S:
                return idx
            idx.last_check = now
            if _index_is_fresh(idx, root_real):
                return idx
            # 目录或文件有变动：触发后台重建，本次安全回退 rg 保证零陈旧
            ensure_index_async(root_real)
            return None
    if not idx_path.is_file():
        return None
    try:
        st_mtime = idx_path.stat().st_mtime_ns
    except OSError:
        return None
    idx = _TrigramIndex.load(idx_path)
    if idx is None:
        return None
    if not _index_is_fresh(idx, root_real):
        ensure_index_async(root_real)
        return None
    with _MEM_LOCK:
        if len(_MEM_CACHE) > 16:
            _MEM_CACHE.clear()
        _MEM_CACHE[root_real] = (st_mtime, idx)
    return idx


def ensure_index_async(root: str | Path) -> None:
    """在后台守护线程静默构建/刷新索引（pytest/临时目录下不自动触发）。"""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    root_real = os.path.realpath(os.path.expanduser(str(root)))
    if root_real.startswith(("/tmp/", "/private/tmp/", "/private/var/folders/")):
        return
    with _BUILD_LOCK:
        if root_real in _BUILD_INFLIGHT:
            return
        _BUILD_INFLIGHT.add(root_real)

    def _worker() -> None:
        try:
            build_index(root_real)
        except Exception:
            pass
        finally:
            with _BUILD_LOCK:
                _BUILD_INFLIGHT.discard(root_real)

    t = threading.Thread(target=_worker, name="seek-trigram-build", daemon=True)
    t.start()


def query_suitable(pattern: str, *, fixed: bool = True, dots: bool = False) -> bool:
    if dots or not fixed or not pattern:
        return False
    return len(pattern.lower().encode("utf-8")) >= 3


def _path_matches_filters(rel_p: str, exts: Iterable[str] | None, excludes: Iterable[str] | None) -> bool:
    if exts:
        ext = os.path.splitext(rel_p)[1].lower().lstrip(".")
        if ext not in exts:
            return False
    if excludes:
        for ex in excludes:
            if not ex:
                continue
            if fnmatch.fnmatch(rel_p, ex) or fnmatch.fnmatch(os.path.basename(rel_p), ex) or (ex.rstrip("/") in rel_p.split(os.sep)):
                return False
    return True


def content_candidates(
    pattern: str,
    path: str | Path,
    *,
    exts: Iterable[str] | None = None,
    excludes: Iterable[str] | None = None,
    dots: bool = False,
    fixed: bool = True,
    symbol: bool = False,
    since_ts: float | None = None,
    until_ts: float | None = None,
    truncate_fn=None,
) -> list[tuple[str, int, str]] | None:
    """使用 Trigram 索引秒级定位候选文件并实时逐行校验；无索引或候选过多返回 None 回退 rg。"""
    if not query_suitable(pattern, fixed=fixed, dots=dots):
        return None
    raw_path = str(path)
    root_real = os.path.realpath(os.path.expanduser(raw_path))
    if not os.path.isdir(root_real):
        return None
    idx = _get_index(root_real)
    if idx is None:
        ensure_index_async(root_real)
        return None

    pat_low = pattern.lower()
    tris = _extract_trigrams(pat_low.encode("utf-8"))
    if not tris:
        return None

    lists: list[array.array] = []
    for tri in tris:
        if tri in idx.pruned:
            continue
        arr = idx.postings.get(tri)
        if arr is None:
            return [] if idx.complete else None  # 完整索引下必不命中秒返空；不完整则回退 rg
        lists.append(arr)
    if not lists:
        return None  # 所有 trigram 都被剪枝（极高频词），回退 rg

    lists.sort(key=len)
    cand_ids = set(lists[0])
    for arr in lists[1:]:
        cand_ids.intersection_update(arr)
        if not cand_ids:
            return [] if idx.complete else None
    if len(cand_ids) > _MAX_CANDIDATE_FILES:
        return None  # 候选文件过多，交给多线程 rg

    ext_set = {e.lower().lstrip(".") for e in exts} if exts else None
    sym_re = re.compile(r"\b" + re.escape(pat_low) + r"\b") if symbol else None
    exp_raw = os.path.expanduser(raw_path)
    prefix_is_rel = not os.path.isabs(exp_raw)
    base_prefix = exp_raw.rstrip("/\\")
    rows: list[tuple[str, int, str]] = []
    for fid in sorted(cand_ids):
        rel_p, _, _ = idx.files[fid]
        if not _path_matches_filters(rel_p, ext_set, excludes):
            continue
        abs_p = os.path.join(root_real, rel_p)
        if since_ts is not None or until_ts is not None:
            try:
                mt = os.stat(abs_p).st_mtime
            except OSError:
                continue
            if since_ts is not None and mt < since_ts:
                continue
            if until_ts is not None and mt > until_ts:
                continue
        try:
            with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        text_low = text.lower()
        if pat_low not in text_low:
            continue
        disp = (os.path.join(base_prefix, rel_p) if (prefix_is_rel and base_prefix and base_prefix != ".") else (rel_p if base_prefix == "." else abs_p))
        for ln, (line, ll) in enumerate(zip(text.splitlines(), text_low.splitlines()), 1):
            if pat_low in ll:
                if sym_re is not None and not sym_re.search(ll):
                    continue
                rows.append((disp, ln, truncate_fn(line) if truncate_fn else line[:300]))
    return rows
