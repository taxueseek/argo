#!/usr/bin/env python3
"""批次十一构建器：图片检索能力的补强源（2026-09-26 起，2026-11-08 增补 vam）。"""
from __future__ import annotations
import json, sys, urllib.error, urllib.parse, urllib.request
from typing import Any
from engines_http import UA
from engines_base import (finalize_image_fields, rank_score, safe_search, http_open)
from engines_http import lazy_logger
logger = lazy_logger()
_UA = UA
_API = "https://commons.wikimedia.org/w/api.php"
_META_FIELDS = ("LicenseShortName", "License", "Artist", "ImageDescription", "LicenseUrl")
def _meta(ext: dict[str, Any], key: str) -> str:
    node = ext.get(key)
    if isinstance(node, dict): node = node.get("value")
    if node is None: return ""
    text = str(node)
    if "<" in text and ">" in text:
        import re
        text = re.sub(r"<[^>]+>", " ", text); text = re.sub(r"\s+", " ", text)
    return text.strip()
def _build_wikimedia_commons_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20); eng = spec.get("_name", "wikimedia_commons")
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {q}",
            "gsrnamespace": "6",          # namespace 6 = File
            "gsrlimit": str(max(1, min(int(n), 50))),
            "prop": "imageinfo",
            "iiprop": "url|size|extmetadata",
            "iiurlwidth": "480",          # 缩略图宽度，直接可嵌入
            "format": "json",
            "formatversion": "2",
        }
        url = f"{_API}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
        try:
            with http_open(req, timeout=to, engine=eng) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            logger.warning(f"Wikimedia Commons 失败: {e}")
            return []
        pages: Any = ((data or {}).get("query") or {}).get("pages")
        if isinstance(pages, dict): pages = list(pages.values())
        if not isinstance(pages, list): return []
        results: list[dict[str, Any]] = []
        for rk, page in enumerate(pages[: max(1, int(n))]):
            if not isinstance(page, dict): continue
            info = page.get("imageinfo")
            if isinstance(info, list): info = info[0] if info else None
            if not isinstance(info, dict): continue
            title = str(page.get("title") or "").strip()
            title = title[5:].strip() if title.startswith("File:") else title
            img = str(info.get("url") or "").strip()
            if not title or not img: continue
            ext = info.get("extmetadata"); ext = ext if isinstance(ext, dict) else {}; license_label = _meta(ext, "LicenseShortName")
            if not license_label or license_label.strip().lower() in ("attribution", "copyrighted", "unknown"): license_label = _meta(ext, "License") or license_label
            artist = _meta(ext, "Artist"); desc = _meta(ext, "ImageDescription"); page_url = str(page.get("descriptionurl") or "").strip()
            if not page_url: page_url = f"https://commons.wikimedia.org/wiki/File:{urllib.parse.quote(title.replace(' ', '_'))}"
            snippet_bits = [b for b in (artist and f"作者 {artist}", desc) if b]; snippet = " · ".join(snippet_bits) or "Wikimedia Commons 开放素材"
            row: dict[str, Any] = {"title": title[:200], "url": page_url, "snippet": snippet[:300], "source": eng, "score": rank_score(0.85, rk), "image_url": img, "image_license": license_label, "image_license_url": _meta(ext, "LicenseUrl"), "image_width": info.get("width"), "image_height": info.get("height")}
            results.append(row)
        return finalize_image_fields(results, spec.get("image_license") or "")
    return _engine
