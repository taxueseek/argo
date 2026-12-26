#!/usr/bin/env python3
"""engines_http.py — builder 共用的 URL 编码与 JSON 取数（不含业务逻辑）。"""
from __future__ import annotations
import gzip, json, sys, urllib.parse, urllib.request
from typing import Any, Callable
def _pkg_version() -> str:
    try:
        from argo_search import __version__ as _v
        return _v
    except Exception:
        try:
            from importlib.metadata import version as _meta_version
            return _meta_version("argo-search")
        except Exception:
            return "unknown"
UA = f"argo-search/{_pkg_version()} (+https://github.com/taxueseek/argo)"
UA_EDGAR = f"argo-search/{_pkg_version()} (contact@example.com)"
def contact_email() -> str:
    """礼貌池联系方式（ARGO_CONTACT_EMAIL），未配置返回空串。"""
    from engine_env import get_env
    return get_env("ARGO_CONTACT_EMAIL").strip()
def normalize_ua_headers(headers: dict) -> dict:
    """把 spec 声明的历史手抄 UA 字面量统一指向单源。"""
    out: dict = {}
    for k, v in headers.items():
        if str(k).lower() == "user-agent" and str(v).strip().startswith("argo-search"): out[k] = UA
        else:
            out[k] = v
    return out
URL_SAFE = "/:?&=%,._~#+-"
_LOGGERS: dict[str, "LazyLogger"] = {}
class LazyLogger:
    """延迟创建 logger，避免 import logging 的重量级 import 链（traceback→dataclasses→inspect）。"""
    def __init__(self, name: str = "unified_search.engines") -> None: self._name = name; self._logger = None
    def __getattr__(self, attr: str) -> Any:
        if self._logger is None:
            import logging
            lg = logging.getLogger(self._name)
            if not lg.handlers: lg.setLevel(logging.WARNING); lg.addHandler(logging.StreamHandler(sys.stderr))
            self._logger = lg
        return getattr(self._logger, attr)
def lazy_logger(name: str = "unified_search.engines") -> LazyLogger:
    """按名称返回共享的延迟 logger 实例。"""
    lg = _LOGGERS.get(name)
    if lg is None: lg = LazyLogger(name); _LOGGERS[name] = lg
    return lg
def encode_url(url: str) -> str:
    """URL 非 ASCII 安全编码：中文地名直接拼接会让 urllib 报 ascii 编码错误。"""
    return urllib.parse.quote(url, safe=URL_SAFE)
_MAX_DECOMPRESSED_BYTES = 20 * 1024 * 1024
def _fetch_bytes(url: str, timeout: float, engine: str = "", *, headers: dict[str, str] | None = None, ua: str = UA, accept_partial: bool = False, opener: Callable[..., Any] | None = None) -> bytes:
    if opener is None: from engines_base import http_open as opener
    hdrs = {"User-Agent": ua, "Accept-Encoding": "gzip"}
    if headers: hdrs.update(headers)
    req = urllib.request.Request(encode_url(url), headers=hdrs)
    with opener(req, timeout=timeout, engine=engine) as resp:
        try:
            raw = resp.read()
        except Exception as e:
            partial = getattr(e, "partial", None) if accept_partial else None
            if partial: lazy_logger().warning(f"{engine} 响应不完整，使用已读部分 {len(partial)}B"); return partial
            raise
        enc = (resp.headers.get("Content-Encoding") or "") if getattr(resp, "headers", None) else ""
        if enc.strip().lower() in ("gzip", "x-gzip", "deflate"):
            # 解压上限收口到 decompress_guard：连接池已解压并剥离编码头时这里不再二次解压；
            # 未走连接池的路径同样受 20 MB 上限约束，超限抛 DecompressLimitError 而非返回炸弹。
            from decompress_guard import decompress_limited
            out = decompress_limited(raw, enc, _MAX_DECOMPRESSED_BYTES)
            if out is not None: return out
        return raw
def http_text(url: str, timeout: float, engine: str = "", *, headers: dict[str, str] | None = None, ua: str = UA, accept_partial: bool = False, opener: Callable[..., Any] | None = None) -> str:
    """GET 一个文本端点，透明处理 gzip 与可选的不完整响应容忍。"""
    return _fetch_bytes(url, timeout, engine=engine, headers=headers, ua=ua, accept_partial=accept_partial, opener=opener).decode("utf-8", "replace")
def http_json(url: str, timeout: float, engine: str = "", *, headers: dict[str, str] | None = None, ua: str = UA, accept_partial: bool = False, opener: Callable[..., Any] | None = None) -> Any:
    """GET 一个 JSON 端点，透明处理 gzip。异常照常抛给调用方。"""
    return json.loads(http_text(url, timeout, engine=engine, headers=headers, ua=ua, accept_partial=accept_partial, opener=opener))
