#!/usr/bin/env python3
"""批次十五构建器：腾讯元宝搜索（2026-10-21）。"""
from __future__ import annotations
import json, re, urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any
from engines_http import UA
from engines_base import http_open, note_failure, safe_search
_UA = UA
_YUANBAO_URL = "https://api.wsa.cloud.tencent.com/SearchPro"
_CST = timezone(timedelta(hours=8))
_KEY_ENV = ("ARGO_YUANBAO_API_KEY", "TENCENTCLOUD_WSA_APIKEY", "YUANBAO_API_KEY")
_CNT_ALLOWED = (10, 20, 30, 50)
_ERROR_MAP: dict[str, tuple[str, str]] = {"UnauthorizedOperation": ("auth", "key 无效或未授权"), "ResourceNotFound": ("auth", "服务未开通"), "ResourceUnavailable": ("quota_exhausted", "账号欠费或资源不可用"), "RequestLimitExceeded": ("rate_limited", "超出频率限制"), "InvalidParameter": ("upstream", "参数被拒（接口契约可能已变）"), "InternalError": ("unknown", "上游内部错误")}
_TAG_RE = re.compile(r"</?[a-zA-Z][^>]{0,40}>")
def yuanbao_api_key() -> str:
    """按候选链取 key（os.environ 优先，~/.config/argo/env 热读保底）。"""
    try:
        from engine_env import get_env
    except ImportError:
        import os
        for name in _KEY_ENV:
            v = (os.environ.get(name) or "").strip()
            if v: return v
        return ""
    return (get_env(["ARGO_YUANBAO_API_KEY", "TENCENTCLOUD_WSA_APIKEY", "YUANBAO_API_KEY"]) or "").strip()
def yuanbao_cnt(n: int) -> int:
    """把请求条数夹到上游允许的档位。"""
    try:
        want = int(n)
    except (TypeError, ValueError):
        want = 5
    if want <= 0: want = 5
    for v in _CNT_ALLOWED:
        if want <= v: return v
    return _CNT_ALLOWED[-1]
def _clean(text: Any, limit: int | None = None) -> str:
    out = _TAG_RE.sub("", str(text or "")).strip()
    if limit is not None and len(out) > limit: out = out[:limit].rstrip()
    return out
def _norm_date(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text: return ""
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=_CST).isoformat(timespec="seconds")
        except ValueError:
            continue
    return ""
def _load_page(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict): return raw
    if not isinstance(raw, str) or not raw.strip(): return None
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None
def parse_yuanbao_payload(data: Any, n: int, eng: str = "yuanbao") -> list[dict[str, Any]]:
    """响应体 → argo 结果条目（纯函数，门禁直接打到）。"""
    resp = data.get("Response") if isinstance(data, dict) else None
    if not isinstance(resp, dict):
        note_failure(eng, "upstream", "no-response", str(data)[:160])
        return []
    err = resp.get("Error")
    if isinstance(err, dict):
        code = str(err.get("Code") or "").strip(); category, reason = _ERROR_MAP.get(code, ("unknown", code or "unknown"))
        note_failure(eng, category, reason, f"{code}: {err.get('Message') or ''}")
        return []
    pages = resp.get("Pages")
    if not isinstance(pages, list): note_failure(eng, "upstream", "pages-not-list", f"Pages 类型 {type(pages).__name__}"); return []
    limit = max(1, int(n or 5))
    out: list[dict[str, Any]] = []
    for raw in pages:
        if len(out) >= limit: break
        item = _load_page(raw)
        if not item: continue
        url = str(item.get("url") or "").strip(); title = _clean(item.get("title"), 160)
        if not url or not title: continue
        snippet = _clean(item.get("passage")) or _clean(item.get("content"), 300)
        row: dict[str, Any] = {"title": title, "url": url, "snippet": snippet[:600], "source": eng}
        site = _clean(item.get("site"), 60)
        if site: row["site_name"] = site
        published = _norm_date(item.get("date"))
        if published: row["published_at"] = published
        score = item.get("score")
        if isinstance(score, (int, float)) and not isinstance(score, bool): row["upstream_score"] = float(score)
        out.append(row)
    return out
def _build_yuanbao_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12); eng = spec.get("_name", "yuanbao"); endpoint = spec.get("url") or _YUANBAO_URL
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, depth: str = "fast", **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        key = yuanbao_api_key()
        if not key: note_failure(eng, "auth", "missing-key", "未配置 " + " / ".join(_KEY_ENV)); return []
        body = json.dumps({"Query": q, "Cnt": yuanbao_cnt(n)}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(endpoint, data=body, method="POST", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json; charset=utf-8", "User-Agent": _UA, "Accept": "application/json"})
        try:
            with http_open(req, timeout=to, engine=eng) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            note_failure(eng, "network", "exception", str(e)[:160])
            return []
        return parse_yuanbao_payload(data, n, eng)
    return _engine
