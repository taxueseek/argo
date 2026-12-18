#!/usr/bin/env python3
"""fulltext_store.py — 抓取正文的全文存档。"""
from __future__ import annotations
import hashlib, json, os, time
from pathlib import Path
from engine_env import env_flag
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_FILES = 300
MAX_TOTAL_BYTES = 256 * 1024 * 1024
_EXT = {"md": "md", "text": "txt", "html": "html", "fit": "txt"}
def enabled() -> bool:
    """全文存档开关：ARGO_FULLTEXT=0 关闭，默认开启。"""
    return env_flag("ARGO_FULLTEXT")
def store_dir() -> Path:
    override = (os.environ.get("ARGO_FULLTEXT_DIR") or "").strip()
    if override: return Path(override).expanduser()
    try:
        import argo_paths
        return argo_paths.ensure_state_dir("fulltext")
    except Exception:
        return Path.home() / ".cache" / "unified-search" / "fulltext"
def key_for(url: str, kind: str = "md") -> str:
    """归档文件名主体。kind 参与哈希：同一 URL 的正文与 HTML 是两份东西。"""
    raw = f"{kind}|{url}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]
def path_for(url: str, kind: str = "md") -> Path: return store_dir() / f"{key_for(url, kind)}.{_EXT.get(kind, 'txt')}"
GATE_UNAVAILABLE_TEXT = "[内容风险检测不可用，已隔离]"
def gate_delivery(text: str) -> str:
    """交给 Agent 的正文。干净文本返回原对象；命中隔离返回清洗稿；检测失败返回占位。"""
    if not text: return text
    try:
        from content_security import scrub_to_dict
        sec = scrub_to_dict(text)
    except Exception:
        return GATE_UNAVAILABLE_TEXT
    if not sec.get("quarantined"): return text
    cleaned = sec.get("cleaned_content")
    if isinstance(cleaned, str) and cleaned: return cleaned
    return GATE_UNAVAILABLE_TEXT
def save(url: str, text: str, kind: str = "md") -> str | None:
    """存档完整正文，返回路径；不满足条件或失败时返回 None。

    取长保全（2026-12-18）：同一 URL 已存更长归档时，短结果不得覆盖。
    慢车道（contextdev）的长文会被快车道的截断交付悄悄盖掉——实测
    47,668 字原文存档只剩 3,039 字。短写入直接返回既有路径并续命 LRU；
    等长或更长才落盘（页面更新到同等长度仍可刷新）。
    """
    if not enabled() or not text: return None
    if kind != "html":
        text = gate_delivery(text)
        if not text: return None
    size = len(text.encode("utf-8", errors="replace"))
    if size > MAX_FILE_BYTES: return None
    try:
        import argo_paths
        path = path_for(url, kind)
        if path.is_file() and path.stat().st_size > size:
            os.utime(path, None)
            return str(path)
        argo_paths.atomic_write_text(path, text); _index(url, kind, path, size); _evict(); return str(path)
    except Exception:
        return None
def load(url: str, kind: str = "md") -> str | None:
    """按 URL 回读归档正文；没有则 None。"""
    try:
        path = path_for(url, kind)
        if path.is_file():
            os.utime(path, None)  # 回读即续命，参与 LRU
            return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return None
def load_path(path: str) -> str | None:
    """按显式路径回读（结果里给的 full_text_path 可能来自旧状态目录）。"""
    try:
        p = Path(path).expanduser()
        if p.is_file(): return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return None
def entries() -> list[dict]:
    """列举归档（按 mtime 新→旧）。用于自省与排障。"""
    out: list[dict] = []
    try:
        d = store_dir()
        for p in d.iterdir():
            if p.suffix == ".jsonl" or not p.is_file(): continue
            st = p.stat()
            out.append({"path": str(p), "bytes": st.st_size, "mtime": st.st_mtime})
    except Exception:
        return []
    out.sort(key=lambda e: e["mtime"], reverse=True)
    return out
def _index(url: str, kind: str, path: Path, size: int) -> None:
    try:
        line = json.dumps({"url": url, "kind": kind, "path": str(path), "bytes": size, "ts": int(time.time())}, ensure_ascii=False) + "\n"
        with open(store_dir() / "index.jsonl", "a", encoding="utf-8") as f: f.write(line)
    except Exception:
        pass
def _evict() -> None:
    items = entries(); total = sum(e["bytes"] for e in items); dropped = 0
    def _drop(seq: list) -> int:
        nonlocal dropped
        try:
            os.unlink(seq["path"])
        except Exception:
            return 0
        dropped += 1; return seq["bytes"]
    while len(items) > MAX_FILES: total -= _drop(items.pop())
    while items and total > MAX_TOTAL_BYTES: total -= _drop(items.pop())
    if dropped: _reconcile_index()
def _reconcile_index() -> None:
    try:
        d = store_dir(); idx = d / "index.jsonl"
        if not idx.is_file(): return
        alive = {e["path"] for e in entries()}
        last: dict[str, str] = {}
        with idx.open(encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line: continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue  # 坏行丢弃，不让一行脏数据卡住整个台账
                p = rec.get("path")
                if isinstance(p, str): last[p] = line
        kept = [last[p] for p in last if p in alive]
        import argo_paths
        argo_paths.atomic_write_text(idx, "".join(l + "\n" for l in kept))
    except Exception:
        pass
def slice_text(text: str, max_chars: int | None) -> str:
    """按 max_chars 裁剪文本；None 或 <= 0 表示不裁剪（--full / --offset 全文语义）。"""
    if not text: return ""
    if max_chars is None or max_chars <= 0: return text
    return text[:max_chars]
def dual_track_enabled() -> bool:
    """正文双轨开关：ARGO_FETCH_DUAL_TRACK=0 关闭，默认开启（同 jina/tinyfish 口径）。"""
    return env_flag("ARGO_FETCH_DUAL_TRACK")


def finalize_delivery(url: str, result: dict, max_chars: int | None, *, display_threshold: int = 2000) -> dict:
    """单一交付与存档收口点：统一安全裁剪、长度契约与 >2000 字/截断自动存档（幂等）。

    双轨合同（2026-12-12）：content 是交付轨（原文裁剪版）；content_fit 是
    净化轨（去掉目录/样板块后的结构净化版，全文不裁剪、单独存档）。两轨
    派生关系：先过 gate_delivery 安全门得到交付文本，fit 从交付文本派生；
    fit 与 content 相同（无可去块）时省略 content_fit/fit_length 等字段。
    """
    if not isinstance(result, dict) or not result.get("success"): return result
    raw = result.get("content")
    if not isinstance(raw, str) or not raw: return result
    full_len = max(int(result.get("full_length") or 0), len(raw)); delivered = slice_text(raw, max_chars); truncated = bool(result.get("truncated")) or (full_len > len(delivered))
    result["content"] = delivered; result["length"] = len(delivered); result["full_length"] = full_len; result["truncated"] = truncated
    if not result.get("full_text_path") and (truncated or len(raw) > display_threshold):
        try:
            path = save(url, raw, "text")
            if path: result["full_text_path"] = path
        except Exception:
            pass
    if dual_track_enabled() and "content_fit" not in result:
        try:
            from focus_extract import fit_content
            gated = gate_delivery(raw)
            fit = fit_content(gated) if isinstance(gated, str) and gated else ""
            if fit and fit != gated:
                result["content_fit"] = fit
                result["fit_length"] = len(fit)
                if len(fit) > display_threshold:
                    try:
                        # 独立 kind "fit"：与正文存档各一份、互不覆盖（key 按 kind|url 哈希）
                        fpath = save(url, fit, "fit")
                        if fpath: result["fit_full_text_path"] = fpath
                    except Exception:
                        pass
        except Exception:
            pass  # 净化失败不影响主轨交付（双轨是增益字段，不是合同前置）
    return result
