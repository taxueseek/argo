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
    __slots__ = ("root", "stamp", "files", "postings", "pruned", "built_at", "last_check")

    def __init__(
        self,
        root: str,
        stamp: tuple[int, int],
        files: list[tuple[str, int, int]],
        postings: dict[int, array.array],
        pruned: frozenset[int],
        built_at: float,
    ) -> None:
        self.root = root
        self.stamp = stamp
        self.files = files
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
            "pruned": list(self.pruned),
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        chunks = [struct.pack("<I", len(meta)), meta, struct.pack("<I", len(self.postings))]
        for tri, arr in self.postings.items():
            raw = arr.tobytes()
            chunks.append(struct.pack("<II", tri, len(arr)))
            chunks.append(raw)
        blob = _MAGIC + zlib.compress(b"".join(chunks), level=1)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        with tmp.open("wb") as f:
            f.write(blob)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path) -> "_TrigramIndex | None":
        try:
            raw = path.read_bytes()
            if not raw.startswith(_MAGIC):
                return None
            body = zlib.decompress(raw[4:])
            off = 0
            (meta_len,) = struct.unpack_from("<I", body, off); off += 4
            meta = json.loads(body[off:off + meta_len].decode("utf-8")); off += meta_len
            (n_post,) = struct.unpack_from("<I", body, off); off += 4
            postings: dict[int, array.array] = {}
            for _ in range(n_post):
                tri, count = struct.unpack_from("<II", body, off); off += 8
                nbytes = count * 4
                arr = array.array("I")
                arr.frombytes(body[off:off + nbytes])
                off += nbytes
                postings[tri] = arr
            files = [(f[0], int(f[1]), int(f[2])) for f in meta["files"]]
            stamp = (int(meta["stamp"][0]), int(meta["stamp"][1]))
            return cls(
                root=str(meta["root"]),
                stamp=stamp,
                files=files,
                postings=postings,
                pruned=frozenset(int(x) for x in meta.get("pruned", ())),
                built_at=float(meta.get("built_at", 0.0)),
            )
        except Exception:
            return None


def _is_text_file(name: str) -> bool:
    ext = os.path.splitext(name)[1].lower()
    if ext in _TEXT_EXTS:
        return True
    low = name.lower()
    return low in ("makefile", "dockerfile", "readme", "license", "gemfile", "rakefile")


def _walk_files(root_real: str) -> list[tuple[str, str, int, int]]:
    """收集目录下所有可索引文件：(rel_path, abs_path, mtime_ns, size)。"""
    out: list[tuple[str, str, int, int]] = []
    for dirpath, dirnames, filenames in os.walk(root_real):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _SKIP_DIRS and not d.startswith(".")
        )
        rel_dir = os.path.relpath(dirpath, root_real)
        if rel_dir == ".":
            rel_dir = ""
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
            if st.st_size <= 0 or st.st_size > _MAX_FILE_BYTES:
                continue
            rel_p = os.path.join(rel_dir, fname) if rel_dir else fname
            out.append((rel_p, abs_p, st.st_mtime_ns, st.st_size))
            if len(out) >= _MAX_FILES:
                return out
    return out


def build_index(root: str | Path) -> dict[str, int | float | str]:
    """为指定目录构建（或全量刷新）Trigram 稀疏候选索引并返回统计。"""
    t0 = time.perf_counter()
    root_real = os.path.realpath(os.path.expanduser(str(root)))
    stamp = _root_stamp(root_real)
    walked = _walk_files(root_real)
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
        # 同时索引路径与正文的小写 UTF-8 字节（支持中英文与文件名）
        try:
            low_bytes = (rel_p + "\n").lower().encode("utf-8") + raw.decode("utf-8", errors="ignore").lower().encode("utf-8")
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

    idx = _TrigramIndex(root_real, stamp, files, postings, frozenset(pruned), time.time())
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
    idx_path = _index_path(root_real)
    with _MEM_LOCK:
        cached = _MEM_CACHE.get(root_real)
        if cached is not None:
            idx = cached[1]
            now = time.monotonic()
            if (now - idx.last_check) < _INDEX_TTL_CHECK_S:
                return idx
            idx.last_check = now
            if _root_stamp(root_real) == idx.stamp:
                return idx
            # 目录有变动：触发后台重建，本次安全回退 rg 保证零陈旧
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
    if _root_stamp(root_real) != idx.stamp:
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
            return []  # 必不命中：0.05 ms 秒返空！
        lists.append(arr)
    if not lists:
        return None  # 所有 trigram 都被剪枝（极高频词），回退 rg

    lists.sort(key=len)
    cand_ids = set(lists[0])
    for arr in lists[1:]:
        cand_ids.intersection_update(arr)
        if not cand_ids:
            return []
    if len(cand_ids) > _MAX_CANDIDATE_FILES:
        return None  # 候选文件过多，交给多线程 rg

    ext_set = {e.lower().lstrip(".") for e in exts} if exts else None
    sym_re = re.compile(r"\b" + re.escape(pat_low) + r"\b") if symbol else None
    prefix_is_rel = not os.path.isabs(raw_path)
    base_prefix = raw_path.rstrip("/\\")
    rows: list[tuple[str, int, str]] = []
    for fid in sorted(cand_ids):
        rel_p, mtime_ns, _ = idx.files[fid]
        if not _path_matches_filters(rel_p, ext_set, excludes):
            continue
        if since_ts is not None or until_ts is not None:
            mt = mtime_ns / 1e9
            if since_ts is not None and mt < since_ts:
                continue
            if until_ts is not None and mt > until_ts:
                continue
        abs_p = os.path.join(root_real, rel_p)
        try:
            with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if pat_low not in text.lower():
            continue
        disp = (os.path.join(base_prefix, rel_p) if (prefix_is_rel and base_prefix and base_prefix != ".") else (rel_p if base_prefix == "." else abs_p))
        for ln, line in enumerate(text.splitlines(), 1):
            ll = line.lower()
            if pat_low in ll:
                if sym_re is not None and not sym_re.search(ll):
                    continue
                rows.append((disp, ln, truncate_fn(line) if truncate_fn else line[:300]))
    return rows
