#!/usr/bin/env python3
"""engines_parsers.py — 响应解析器注册表（L2 解耦基础）。"""
from __future__ import annotations
import html as _htmllib
import re
from pathlib import Path
from typing import Any, Callable
from engines_fields import (_coerce_field, _dig, _format_url_template, extract_items)
Parser = Callable[[Any, dict], list[dict]]
_PARSERS: dict[str, Parser] = {}
class UnknownParserError(ValueError):
    """引用未注册的解析器时抛出。"""
def register(name: str, parser: Parser) -> None:
    """注册一个解析器。重复注册同名视为错误（防止静默覆盖）。"""
    if name in _PARSERS: raise ValueError(f"解析器 '{name}' 已注册，重复注册请改名")
    _PARSERS[name] = parser
def get(name: str) -> Parser:
    """取解析器；未注册直接报错（fail-closed，不返回空函数）。"""
    if name not in _PARSERS: raise UnknownParserError(f"未知解析器 '{name}'，已注册: {sorted(_PARSERS)}")
    return _PARSERS[name]
def has(name: str) -> bool:
    """解析器是否已注册。"""
    return name in _PARSERS
def resolve(spec: dict) -> list[Parser]:
    """从 spec 的 response.parser 字段解析出解析器列表。"""
    response = spec.get("response") or {}
    if not isinstance(response, dict): return []
    raw = response.get("parser")
    if raw is None: return []
    names = [raw] if isinstance(raw, str) else list(raw); return [get(n) for n in names]
def _render_field_template(template: str, item: dict) -> str:
    def _repl(m: re.Match) -> str: return _coerce_field(_dig(item, m.group(1)))
    out = re.sub(r"\{([^}]+)\}", _repl, template)
    out = re.sub(r"(?:\s*[·⇄|]\s*)+", lambda m: " " + next((ch for ch in m.group(0) if ch in "·⇄|"), "·") + " ", out)
    out = out.strip()
    out = re.sub(r"(?:^\s*[·⇄|]\s*|\s*[·⇄|]\s*$)", "", out)
    return out.strip()
def make_field_parser(path: str, fields: dict[str, str], url_template: str | None = None, max_items: int = 10, templates: dict[str, str] | None = None, url_item_template: str | None = None) -> Callable:
    """构造声明式 parser。支持点分路径字段、url_template（含嵌套占位）与模板拼接。"""
    templates = templates or {}
    def parser(data: Any) -> list[dict[str, Any]]:
        if isinstance(data, list) and path in ("", ".", "$", "[]"): items = data
        elif isinstance(data, dict): items = extract_items(data, path)
        else:
            items = []
        results = []
        for item in items:
            if not isinstance(item, dict): continue
            r: dict[str, Any] = {}
            for ok, ik in fields.items():
                if not ik: continue
                raw = _dig(item, ik) if "." in str(ik) else item.get(ik, "")
                if raw in ("", None) and "." not in str(ik): raw = item.get(ik, "")
                coerced = _coerce_field(raw, max_len=300 if ok == "snippet" else 500)
                if coerced: r[ok] = coerced
            for ok, tmpl in templates.items():
                if not tmpl: continue
                std = {"item_title_template": "title", "item_summary_template": "snippet", "item_image_template": "image_url"}.get(ok, ok)
                rendered = (_format_url_template(tmpl, item) if std == "image_url" else _render_field_template(tmpl, item))
                if rendered: r[std] = rendered[:300 if std == "snippet" else 500]
            if isinstance(item.get("abstract_inverted_index"), dict) and item["abstract_inverted_index"]:
                pos_words = sorted((pos, str(word)) for word, positions in item["abstract_inverted_index"].items() if isinstance(positions, list) for pos in positions if isinstance(pos, int))
                if pos_words:
                    abstract = " ".join(w for _, w in pos_words[:80]).strip()
                    prefix = str(r.get("snippet") or "").strip()
                    r["snippet"] = (f"{prefix} — {abstract}" if prefix else abstract)[:300]
            if url_template and (not r.get("url") or not str(r["url"]).startswith(("http://", "https://"))):
                built = _format_url_template(url_template, item)
                if built.startswith(("http://", "https://")): r["url"] = built
                else:
                    r.pop("url", None)
            if url_item_template and (not r.get("url") or not str(r["url"]).startswith(("http://", "https://"))):
                built = _format_url_template(url_item_template, item)
                if built.startswith(("http://", "https://")): r["url"] = built
            if isinstance(r.get("url"), str) and r["url"].startswith("//"): r["url"] = "https:" + r["url"]
            if r.get("title") or r.get("url"): results.append(r)
        return results[:max_items]
    return parser
def _std_row(item: dict, source: str) -> dict: return {"title": str(item.get("title") or "").strip(), "url": str(item.get("url") or "").strip(), "snippet": str(item.get("snippet") or item.get("summary") or "").strip(), "source": source}
def parse_array_at(data: Any, spec: dict) -> list[dict]:
    """通用：数组在指定索引或路径下（worldbank 的数组在第二个元素）。"""
    path = (spec.get("response") or {}).get("items_path", "")
    if isinstance(data, list) and not path: rows = data
    else:
        rows = _dig(data, path)
    if not isinstance(rows, list): return []
    source = spec.get("engine_id", "?"); return [_std_row(r, source) for r in rows if isinstance(r, dict)]
def parse_object_root(data: Any, spec: dict) -> list[dict]:
    """通用：响应是单对象根（unpaywall / doi 类）。"""
    if not isinstance(data, dict): return []
    fields = (spec.get("response") or {}).get("fields") or {}; source = spec.get("engine_id", "?"); row = {}
    for std, path in fields.items(): row[std] = _dig(data, path)
    row["source"] = source; return [row]
def parse_strip_fields(data: Any, spec: dict) -> list[dict]:
    """组合用：剥 HTML 标签、截断 snippet。"""
    rows = data if isinstance(data, list) else []
    import html as _htmllib
    for r in rows:
        sn = r.get("snippet")
        if isinstance(sn, str):
            sn = _strip_tags(sn)
            if "&" in sn: sn = _htmllib.unescape(sn)
            if len(sn) > 300: sn = sn[:300]
            r["snippet"] = sn
    return rows
_TAG_RE = __import__("re").compile(r"<[^>]+>")
def _strip_tags(text: str) -> str: return _TAG_RE.sub("", text)
def _flatten_segments(val: Any) -> str:
    if isinstance(val, str): return val
    if isinstance(val, list): return "".join(str(seg.get("value", "")) if isinstance(seg, dict) else str(seg) for seg in val)
    if isinstance(val, dict): return str(val.get("value", ""))
    return ""
def parse_mwmbl(data: Any, spec: dict) -> list[dict]:
    """Mwmbl 响应解析（L2 试点：字段展平）。"""
    if not isinstance(data, list): return []
    source = spec.get("engine_id", "mwmbl"); results = []
    for _rk, r in enumerate(data):
        if not isinstance(r, dict): continue
        title = _flatten_segments(r.get("title")); extract = _flatten_segments(r.get("extract")); url_ = r.get("url") or ""
        if not title and not url_: continue
        results.append({"title": title[:200] or url_[:200], "url": url_, "snippet": extract[:300], "source": source, "score": max(0.0, 0.7 - _rk * 0.05)})
    return results
def parse_artic(data: Any, spec: dict) -> list[dict]:
    """Art Institute of Chicago 响应解析（L2：IIIF 图片需响应级 config 拼接）。"""
    if not isinstance(data, dict): return []
    source = spec.get("engine_id", "artic"); iiif = str(((data.get("config") or {}).get("iiif_url") or "")).rstrip("/"); rows = data.get("data") if isinstance(data.get("data"), list) else []; results = []
    for _rk, it in enumerate(rows):
        if not isinstance(it, dict): continue
        title = str(it.get("title") or "").strip(); art_id = it.get("id")
        url_ = f"https://www.artic.edu/artworks/{art_id}" if art_id else ""
        if not title and not url_: continue
        row = {"title": title[:200], "url": url_, "snippet": str(it.get("artist_display") or "")[:300], "source": source, "score": max(0.0, 0.7 - _rk * 0.05)}
        image_id = str(it.get("image_id") or "").strip()
        if iiif and image_id:
            row["image_url"] = f"{iiif}/{image_id}/full/843,/0/default.jpg"; lic = str(it.get("copyright_notice") or "").strip()
            if lic: row["image_license"] = lic
            else:
                row["image_license"] = "CC0（芝加哥艺术博物馆开放图像）"
        results.append(row)
    return results
register("array_at", parse_array_at)
register("object_root", parse_object_root)
register("strip_fields", parse_strip_fields)
register("mwmbl", parse_mwmbl)
register("artic", parse_artic)
def parse_smart_generic(data: Any, engine_name: str = "?", limit: int = 10, spec: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """通用智能自省推断解析器：自适应探测常见列表路径、单层嵌套展平与字段候选降级。"""
    if spec is None and isinstance(engine_name, dict): spec = engine_name; engine_name = spec.get("engine_id", "?")
    spec = spec or {}; list_keys = ("results", "items", "value", "works", "search", "data", "organic", "webPages", "hits", "documents", "entries", "papers")
    def _find_items(obj: Any, depth: int = 0) -> list | None:
        if depth > 3 or obj is None: return None
        if isinstance(obj, list):
            if not obj or isinstance(obj[0], dict): return obj
            return None
        if not isinstance(obj, dict): return None
        for key in list_keys:
            if key not in obj: continue
            found = _find_items(obj[key], depth + 1)
            if found is not None: return found
        if depth < 2:
            for v in obj.values():
                if isinstance(v, dict):
                    found = _find_items(v, depth + 1)
                    if found is not None: return found
        return None
    items = _find_items(data) if isinstance(data, (dict, list)) else None
    if not items or not isinstance(items, list): return []
    url_template = spec.get("url_template") or (spec.get("output_map") or {}).get("url_template")
    results: list[dict[str, Any]] = []
    for idx, i in enumerate(items):
        if not isinstance(i, dict): continue
        flat = dict(i)
        for nested_k in ("paper", "item", "data", "node", "article", "entry", "show", "bibjson"):
            if isinstance(i.get(nested_k), dict):
                for k, v in i[nested_k].items(): flat.setdefault(k, v)
        title = (flat.get("title") or flat.get("name") or flat.get("heading") or flat.get("Title") or flat.get("titleNullable") or flat.get("title_s") or flat.get("headline") or flat.get("subject") or flat.get("topic") or flat.get("text") or flat.get("cycle") or "")
        if isinstance(title, dict):
            for lang in ("en", "zh", "fr", "de"):
                if title.get(lang): title = title[lang]; break
            if isinstance(title, dict) and title: title = next(iter(title.values()))
        elif isinstance(title, list): title = title[0] if title else ""
        raw_id = flat.get("id") or flat.get("objectID") or flat.get("ID") or ""
        url = (flat.get("url") or flat.get("URL") or flat.get("html_url") or flat.get("link") or flat.get("href") or flat.get("urlNullable") or flat.get("web_url") or flat.get("canonical_url") or flat.get("guid") or flat.get("uri_s") or flat.get("url_public_html") or flat.get("resource") or flat.get("landing_page") or "")
        if isinstance(url, list) and url:
            if isinstance(url[0], dict): url = url[0].get("url") or url[0].get("href") or url[0].get("resource") or ""
            else:
                url = str(url[0])
        if not url and url_template:
            url = url_template.replace("{id}", str(raw_id))
            for _k, _v in flat.items():
                if f"{{{_k}}}" in url: url = url.replace(f"{{{_k}}}", str(_v))
        snippet = (flat.get("snippet") or flat.get("summary") or flat.get("content") or flat.get("description") or flat.get("abstract") or flat.get("abstract_s") or flat.get("subtitleNullable") or flat.get("subtitle") or flat.get("extract") or flat.get("details") or flat.get("text") or "")
        if not snippet and (flat.get("eol") or flat.get("latest")):
            _sp = [f"最新 {flat['latest']}" if flat.get("latest") else "", f"发布 {flat['releaseDate']}" if flat.get("releaseDate") else "", f"支持至 {flat['support']}" if flat.get("support") else "", f"EOL {flat['eol']}" if flat.get("eol") else ""]
            snippet = " · ".join(x for x in _sp if x)
        if isinstance(snippet, dict):
            for lang in ("en", "zh", "fr", "de"):
                if snippet.get(lang): snippet = snippet[lang]; break
            if isinstance(snippet, dict) and snippet: snippet = next(iter(snippet.values()))
        elif isinstance(snippet, list): snippet = snippet[0] if snippet else ""
        if isinstance(title, str) and ("<" in title or "&" in title):
            title = _strip_tags(title)
            if "&" in title: title = _htmllib.unescape(title)
        if isinstance(snippet, str) and ("<" in snippet or "&" in snippet):
            snippet = _strip_tags(snippet)
            if "&" in snippet: snippet = _htmllib.unescape(snippet)
        published_at = (flat.get("published_at") or flat.get("publishedAt") or flat.get("published_date") or flat.get("page_age") or flat.get("created_at") or flat.get("pubdate") or flat.get("date") or flat.get("premiered") or flat.get("first_air_date") or "")
        if published_at:
            try:
                from engines_base import _normalize_epoch
                published_at = _normalize_epoch(published_at)
            except Exception:
                published_at = str(published_at)
        raw_score = next((v for v in (flat.get("score"), flat.get("relevance_score")) if v not in (None, "")), 0.5)
        try:
            from engines_base import rank_score
            score = rank_score(raw_score, idx)
        except Exception:
            score = max(0.0, 0.7 - idx * 0.05)
        row: dict[str, Any] = {"title": str(title)[:200], "url": str(url), "snippet": str(snippet)[:300], "score": score, "source": engine_name}
        if published_at: row["published_at"] = str(published_at)
        results.append(row)
    return results[:limit]
register("smart_generic", parse_smart_generic)
def _migrate_builtin() -> None:
    try:
        import engines_base
    except ImportError:
        return
    mapping = {"uapi": engines_base._parse_uapi, "semantic_scholar": engines_base._parse_semantic_scholar, "doi": engines_base._parse_doi, "unpaywall": engines_base._parse_unpaywall}
    for name, fn in mapping.items():
        if not has(name): register(name, fn)
_migrate_builtin()
