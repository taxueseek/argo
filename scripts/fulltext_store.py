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
# 存档代次（2026-12-19）：正文提取语义变更后，旧代次存档必须失联——否则
# --full 会把旧提取结果当全文回放，修复在用户侧永不生效（实测修复后 --full
# 仍返回旧档 8473 字、表格整段缺失，fetch_method=fulltext）。代次不一致时
# load 返回 None，调用方走重抓路径；新抓结果 save 时覆盖旧档。搜索缓存已有
# 同样的版本隔离（cache.py）。
# 单一真源：代次值直接引用 cache.FETCH_PIPELINE_VERSION，禁止手工双写——
# 注释式「同步递增」曾在两处各写一个 4，无机械对拍，漏改一处即静默回放旧档。
def _pipeline_generation() -> int:
    """当前管线代次（单一真源在 cache.FETCH_PIPELINE_VERSION；延迟导入避环）。"""
    try:
        from cache import FETCH_PIPELINE_VERSION
        return int(FETCH_PIPELINE_VERSION)
    except (ImportError, ValueError, TypeError):
        return -1  # 取不到真源时所有存档视为旧代次（失联重抓），不误放行旧档
ARCHIVE_GENERATION = _pipeline_generation()
_META_SUFFIX = ".meta.json"
def _meta_path(url: str, kind: str) -> Path:
    return Path(str(path_for(url, kind)) + _META_SUFFIX)
def _archive_fresh(url: str, kind: str) -> bool:
    """存档是否为当前代次产出；无边车文件视为旧代次（失联）。窄口径异常：
    边车读写只可能 OSError/JSON 错误，系统性故障按失联处理且不进宽捕获棘轮。"""
    try:
        meta = _meta_path(url, kind)
        if meta.is_file():
            data = json.loads(meta.read_text(encoding="utf-8", errors="replace"))
            return int(data.get("generation", -1)) == _pipeline_generation()
    except (OSError, ValueError, TypeError):
        pass
    return False
def _archive_present(url: str, kind: str) -> bool:
    """存档正文是否存在（不论代次），供安全审计路径登记旧档在场。"""
    try:
        return path_for(url, kind).is_file()
    except OSError:
        return False
def _stamp_meta(url: str, kind: str) -> None:
    try:
        import argo_paths
        argo_paths.atomic_write_text(_meta_path(url, kind),
            json.dumps({"generation": _pipeline_generation()}, ensure_ascii=False))
    except OSError:
        pass
def save(url: str, text: str, kind: str = "md", *, _pre_gated: bool = False) -> str | None:
    """存档完整正文，返回路径；不满足条件或失败时返回 None。

    取长保全（2026-12-18）：同一 URL 已存更长归档时，短结果不得覆盖。
    慢车道（contextdev）的长文会被快车道的截断交付悄悄盖掉——实测
    47,668 字原文存档只剩 3,039 字。短写入直接返回既有路径并续命 LRU；
    等长或更长才落盘（页面更新到同等长度仍可刷新）。
    """
    if not enabled() or not text: return None
    if kind != "html" and not _pre_gated:
        text = gate_delivery(text)
        if not text: return None
    size = len(text.encode("utf-8", errors="replace"))
    if size > MAX_FILE_BYTES: return None
    try:
        import argo_paths
        path = path_for(url, kind)
        # 取长保全只在同代次内成立：旧管线产出的「更长」是错误提取的长度，
        # 不能靠长度压过新管线结果（新结果可能更短也可能更长，一律以新代次为准）。
        if path.is_file() and _archive_fresh(url, kind) and path.stat().st_size > size:
            os.utime(path, None)
            return str(path)
        argo_paths.atomic_write_text(path, text); _stamp_meta(url, kind); _index(url, kind, path, size); _evict(); return str(path)
    except Exception:
        return None
def load(url: str, kind: str = "md") -> str | None:
    """按 URL 回读归档正文；没有则 None。旧代次存档同样返回 None（失联重抓）。"""
    try:
        path = path_for(url, kind)
        if path.is_file() and _archive_fresh(url, kind):
            os.utime(path, None)  # 回读即续命，参与 LRU
            return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return None
def load_path(path: str) -> str | None:
    """按显式路径回读（结果里给的 full_text_path 可能来自旧状态目录）。

    有意不查代次边车：本函数是审计与质量信号通道（见 fetch_v3._full_view
    旧档登记、fetch_quality 质量评估），旧档须可读才能登记风险与计算信号；
    面向用户的交付回放走 load()，其代次门禁不变。此处特意不断路。
    """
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
            # 边车文件（代次标记）不是归档本身：不计入条数与配额，
            # 其清理随正文一并发生（见 _evict._drop），否则台账对账误判死行。
            if p.suffix == ".jsonl" or p.name.endswith(_META_SUFFIX) or not p.is_file(): continue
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
            Path(seq["path"] + _META_SUFFIX).unlink(missing_ok=True)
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
    need_archive = not result.get("full_text_path") and (truncated or len(raw) > display_threshold)
    need_fit = dual_track_enabled() and "content_fit" not in result
    gated_raw: str | None = None
    if need_archive or need_fit:
        gated_raw = gate_delivery(raw)
    if need_archive and gated_raw:
        try:
            path = save(url, gated_raw, "text", _pre_gated=True)
            if path: result["full_text_path"] = path
        except Exception:
            pass
    if need_fit and gated_raw:
        try:
            from focus_extract import fit_content
            fit = fit_content(gated_raw) if isinstance(gated_raw, str) and gated_raw else ""
            if fit and fit != gated_raw:
                result["content_fit"] = fit
                result["fit_length"] = len(fit)
                if len(fit) > display_threshold:
                    try:
                        # 独立 kind "fit"：与正文存档各一份、互不覆盖（key 按 kind|url 哈希）
                        fpath = save(url, fit, "fit", _pre_gated=True)
                        if fpath: result["fit_full_text_path"] = fpath
                    except Exception:
                        pass
        except Exception:
            pass  # 净化失败不影响主轨交付（双轨是增益字段，不是合同前置）
    return result
