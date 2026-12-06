#!/usr/bin/env python3
"""DSH 插件目录构建器 —— DeepSeek Harness 插件生态检索。"""
from __future__ import annotations
import json, math, re, time, urllib.request
from pathlib import Path
from typing import Any
from engines_http import UA
from engines_base import safe_search, http_open, rank_score
_DSHOPEN_INDEX_URL = "https://dshopen.org/index.json"
_CACHE_TTL = 12 * 3600
_CACHE_FILE = "dshopen_index.json"
_META_FILE = "dshopen_index.meta.json"
_FIELD_WEIGHTS: dict[str, float] = {"name": 3.0, "title_zh": 2.0, "title_en": 1.5, "desc_zh": 1.5, "desc_en": 1.0, "keywords": 1.2, "category": 0.8}
_BASE_SCORE = 0.75
_STAR_PREFIX_RE = re.compile(r"^[★*]\s*\d[\d,\.]*\s*│\s*")
_CATEGORY_ZH: dict[str, str] = {"interface": "界面", "tools": "工具", "skills": "技能", "memory": "记忆", "providers": "模型供应商", "usage": "用量与费用", "integrations": "集成", "appearance": "外观", "workflow": "工作流与协作", "development": "开发与运维", "knowledge": "知识"}
def _cache_dir() -> Path:
    try:
        from argo_paths import ensure_state_dir
        return ensure_state_dir("engines")
    except Exception:
        return Path.home() / ".cache" / "unified-search" / "engines"
def _load_plugins(timeout: float) -> list[dict[str, Any]]:
    cdir = _cache_dir(); cache_file = cdir / _CACHE_FILE; meta_file = cdir / _META_FILE
    stale: list[dict[str, Any]] | None = None
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8")); data = json.loads(cache_file.read_text(encoding="utf-8")); plugins = data.get("plugins")
        if isinstance(plugins, list):
            stale = plugins
            if time.time() - float(meta.get("ts") or 0) < _CACHE_TTL: return plugins
    except Exception:
        stale = None
    try:
        req = urllib.request.Request(_DSHOPEN_INDEX_URL, headers={"User-Agent": UA, "Accept": "application/json"})
        with http_open(req, timeout=timeout, engine="dshopen") as resp: payload = json.loads(resp.read())
        plugins = payload.get("plugins") if isinstance(payload, dict) else None
        if not isinstance(plugins, list): return stale or []
        try:
            cdir.mkdir(parents=True, exist_ok=True); cache_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            meta_file.write_text(json.dumps({"ts": time.time()}), encoding="utf-8")
        except OSError:
            pass  # 只读挂载 / 权限受限：内存里这份仍然可用
        return plugins
    except Exception:
        return stale or []
def _entry_fields(entry: dict[str, Any]) -> dict[str, str]:
    meta = entry.get("metadata") or {}; title = entry.get("title") or {}; desc = entry.get("description") or {}
    return {"name": entry.get("name") or "", "title_zh": title.get("zh") or "", "title_en": title.get("en") or "", "desc_zh": desc.get("zh") or "", "desc_en": desc.get("en") or "", "keywords": " ".join(meta.get("keywords") or []), "category": meta.get("category") or ""}
def _tokens(query: str) -> list[str]:
    q = (query or "").lower().strip()
    if not q: return []
    toks: list[str] = []
    for w in re.findall(r"[a-z0-9]+", q):
        if len(w) >= 2: toks.append(w)
    for seg in re.findall(r"[一-鿿]{2,}", q): toks.append(seg)
    if not toks: toks = re.findall(r"[一-鿿]", q)
    seen: set[str] = set()
    out: list[str] = []
    for t in toks:
        if t and t not in seen: seen.add(t); out.append(t)
    return out
def _build_idf(plugins: list[dict[str, Any]], tokens: list[str]) -> dict[str, float]:
    n = len(plugins) or 1
    idf: dict[str, float] = {}
    for tok in tokens:
        hits = 0
        for entry in plugins:
            fields = _entry_fields(entry)
            if any(tok in (v or "").lower() for v in fields.values()):
                hits += 1
                if hits >= n:  # 满语料：不必再数
                    break
        idf[tok] = math.log((n + 1) / (hits + 1)) + 1.0
    return idf
def _score(fields: dict[str, str], tokens: list[str], idf: dict[str, float]) -> float:
    lowered = {k: v.lower() for k, v in fields.items()}
    total = 0.0
    for tok in tokens:
        w_tok = idf.get(tok, 1.0)
        for field, weight in _FIELD_WEIGHTS.items():
            if tok in lowered.get(field, ""): total += weight * w_tok
    return total
def _star_boost(entry: dict[str, Any]) -> float:
    meta = entry.get("metadata") or {}; stars = (meta.get("sortKeys") or {}).get("github-stars") or 0
    try:
        stars = float(stars)
    except (TypeError, ValueError):
        return 1.0
    if stars <= 0: return 1.0
    return 1.0 + math.log1p(stars) / 10.0
def _iso(epoch: Any) -> str:
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(epoch)))
    except (TypeError, ValueError, OSError):
        return ""
def _build_dshopen_engine(spec: dict[str, Any]) -> Any:
    timeout = float(spec.get("timeout", 15))
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs: Any) -> list[dict[str, Any]]:
        to = _timeout or timeout; tokens = _tokens(query)
        if not tokens: return []
        plugins = _load_plugins(to); idf = _build_idf(plugins, tokens)
        scored: list[tuple[float, dict[str, Any]]] = []
        for entry in plugins:
            if not isinstance(entry, dict): continue
            s = _score(_entry_fields(entry), tokens, idf)
            if s <= 0: continue
            scored.append((s * _star_boost(entry), entry))
        scored.sort(key=lambda x: (-x[0], (x[1].get("name") or "")))
        results: list[dict[str, Any]] = []
        for rank, (_, entry) in enumerate(scored[: max(1, n)]):
            repo = (entry.get("repository") or {}).get("url") or ""; url = repo or entry.get("homepage") or ""
            if not url: continue
            meta = entry.get("metadata") or {}; desc = (entry.get("description") or {}).get("zh") or ""; desc = _STAR_PREFIX_RE.sub("", desc).strip(); cat = _CATEGORY_ZH.get(meta.get("category") or "", "")
            if cat: desc = f"DSH 插件（{cat}）：{desc}" if desc else f"DSH 插件（{cat}）"
            versions = entry.get("versions") or []; published = versions[0].get("publishTimestamp") if versions else None; title_obj = entry.get("title") or {}; title = (title_obj.get("zh") or title_obj.get("en") or entry.get("name") or "")
            results.append({"title": title, "url": url, "snippet": desc[:300], "source": "dshopen", "score": rank_score(_BASE_SCORE, rank), "published_at": _iso(published), "upstream": entry.get("name") or "", "metadata": {"category": meta.get("category") or "", "labels": meta.get("labels") or [], "stars": (meta.get("sortKeys") or {}).get("github-stars") or 0, "engines_dsh": ((versions[0].get("engines") or {}).get("dsh") if versions else "") or ""}})
        return results
    return _engine
