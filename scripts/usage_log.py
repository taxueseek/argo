#!/usr/bin/env python3
"""usage_log.py — argo 本地使用日志（append-only JSONL，仅本机，不外发）"""
from __future__ import annotations
import hashlib, json, os
from datetime import datetime
from pathlib import Path
from typing import Any
import argo_paths as _paths
from engine_env import env_flag  # 布尔开关统一判断（见 env_flag 的说明）
_STREAM_VERSION = 2
_MAX_BYTES = 1024 * 1024
_TRIM_TO_BYTES = _MAX_BYTES // 2
def _trim_if_oversized(path: Path) -> None:
    try:
        if path.stat().st_size <= _MAX_BYTES: return
        data = path.read_bytes(); cut = max(0, len(data) - _TRIM_TO_BYTES); nl = data.find(b"\n", cut)
        if nl >= 0:
            start = nl + 1                      # 丢掉不完整的前缀行
        else:
            prev = data.rfind(b"\n", 0, cut); start = prev + 1
        kept = data[start:]
        if not kept or len(kept) >= len(data):
            return                              # 压不动就不动，避免无意义全量重写
        _paths.atomic_write_text(path, kept.decode("utf-8", errors="replace"))
    except Exception:
        return
def usage_log_dir() -> Path:
    override = os.environ.get("ARGO_USAGE_LOG_DIR", "").strip()
    if override: return Path(os.path.expanduser(override))
    return _paths.state_path("usage_log")
def stream_dir() -> Path:
    """使用日志目录（公开读出口：stats 等读者需要展示数据在哪）。"""
    return usage_log_dir()
def _enabled() -> bool:
    if _SUPPRESSED or _is_eval_entry(): return False
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ARGO_USAGE_LOG", "").strip().lower() not in ("1", "true", "yes", "on"):
        return False
    return env_flag("ARGO_USAGE_LOG")
_SUPPRESSED = False
_EVAL_ENTRY_TOKENS = ("eval", "bench", "regression", "replay", "benchmark", "calibrate", "probe")
_PRODUCT_ENTRIES = ("search.py", "search_cli.py", "research.py", "mcp_server.py", "mcp_handlers.py", "daemon.py", "watch.py", "job.py", "settings_page.py", "local_seek.py", "local_seek_adapter.py", "x_search.py", "social_research.py")
def suppress(flag: bool = True) -> None:
    """进程内关闭使用日志落盘（评测 / 回放脚本在入口处调用）。"""
    global _SUPPRESSED
    _SUPPRESSED = bool(flag)
def _is_eval_entry() -> bool:
    import sys
    name = os.path.basename(str(sys.argv[0] or "")).lower(); return any(tok in name for tok in _EVAL_ENTRY_TOKENS)
_RENAMED_ALIAS_KEEP = frozenset({"openlibrary", "bing"})
_FIXTURE_GUARDED_STREAMS = frozenset({"query", "cache_hit", "recovery"})
def _canonical_engines(stream: str = "query") -> frozenset[str]:
    import sys
    if stream == "cache_hit" and "engines" not in sys.modules: return frozenset()
    try:
        from engines import available_engines
        return frozenset(available_engines()) | _RENAMED_ALIAS_KEEP
    except Exception:
        return frozenset()
def _fixture_engines(record: dict[str, Any], stream: str = "query") -> list[str]:
    names: list[Any] = []
    for key in ("engines_used", "engines_tried", "engines"):
        val = record.get(key)
        if isinstance(val, list) and val: names.extend(val)
    if not names: return []
    canon = _canonical_engines(stream)
    if not canon: return []
    return [e for e in names if not isinstance(e, str) or e not in canon]
def _sanitize_record(record: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(record, dict): return {}
    clean = dict(record)
    from secret_guard import redact_data
    clean = redact_data(clean)
    from usage_privacy import scrub_data
    clean = scrub_data(clean); mask = env_flag("ARGO_USAGE_LOG_MASK", default=False)
    for field in ("query", "final_query"):
        val = clean.get(field)
        if not isinstance(val, str) or not val: continue
        if mask:
            digest = hashlib.sha256(val.encode("utf-8", errors="ignore")).hexdigest()[:12]
            val = f"[masked:{len(val)}:{digest}]"
        clean[field] = val
    return clean
def emit(stream: str, record: dict[str, Any]) -> bool:
    """追加一条日志记录到 <usage_log_dir>/<stream>.jsonl。"""
    if not _enabled(): return False
    if stream in _FIXTURE_GUARDED_STREAMS and _fixture_engines(record, stream): return False
    try:
        safe_record = _sanitize_record(record)
        line = json.dumps({"ts": datetime.now().astimezone().isoformat(timespec="microseconds"), "stream": stream, "version": _STREAM_VERSION, **safe_record}, ensure_ascii=False)
        d = usage_log_dir(); d.mkdir(parents=True, exist_ok=True); path = d / f"{stream}.jsonl"
        with _paths.file_lock(path):
            _trim_if_oversized(path)
            with open(path, "a", encoding="utf-8") as f: f.write(line + "\n")
        return True
    except Exception:
        return False
def tail(stream: str, n: int = 10) -> list[dict[str, Any]]:
    """读取最近 n 条记录（供分析与测试）。读失败返回空列表。"""
    try:
        d = usage_log_dir(); lines = (d / f"{stream}.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(x) for x in lines[-n:]]
    except Exception:
        return []
