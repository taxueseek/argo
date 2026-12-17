#!/usr/bin/env python3
"""engines_builders_byted_global.py — 豆包搜索 Global 图片档专用 builder。

文搜文由声明式 spec（byted_global.yaml）处理；这里处理声明式表达不了的两档：
- image（文搜图）：结果图混在 Snippet 数组中，需要按 Type=image 过滤；
- visual（图搜图）：需要 ImageQuery.Url / ImageQuery.ImageBase64 图片输入。
"""
from __future__ import annotations
import json
import urllib.error
import urllib.request
from typing import Any

from engines_base import http_open, rank_score, safe_search
from engine_env import get_env
from search_outcome import make_error_outcome

_ENDPOINT = "https://open.feedcoopapi.com/search_api/global_search"


def _clamp_results(n: Any, default: int = 5) -> int:
    try:
        value = int(n)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, 20))


def _extract_api_error(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    meta = payload.get("ResponseMetadata") if isinstance(payload.get("ResponseMetadata"), dict) else {}
    err = meta.get("Error") if isinstance(meta.get("Error"), dict) else None
    if err:
        msg = str(err.get("Message") or err.get("message") or "").strip()
        code = err.get("Code") or err.get("CodeN") or err.get("code")
        return " · ".join(part for part in (f"code {code}" if code else "", msg) if part) or "上游返回错误"
    result = payload.get("Result") if isinstance(payload.get("Result"), dict) else {}
    code = result.get("ErrorCode")
    try:
        code_nonzero = code not in (None, 0, "0", "")
    except TypeError:
        code_nonzero = bool(code)
    if code_nonzero:
        msg = str(result.get("ErrorMsg") or "").strip()
        return " · ".join(part for part in (f"code {code}", msg) if part) or "上游返回错误"
    return ""


def _post_global(engine: str, body: dict[str, Any], timeout: float) -> tuple[dict[str, Any] | None, str]:
    key = get_env(["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"])
    if not key:
        return None, "缺 ARGO_BYTED_API_KEY / ARGO_WEB_SEARCH_API_KEY / WEB_SEARCH_API_KEY（豆包搜索 Global）"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"}
    req = urllib.request.Request(_ENDPOINT, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    try:
        with http_open(req, timeout=timeout, engine=engine) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        import http.client
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:300]
        except (OSError, http.client.HTTPException):
            detail = ""
        msg = ""
        if detail:
            try:
                msg = _extract_api_error(json.loads(detail))
            except (json.JSONDecodeError, ValueError):
                msg = ""
        return None, msg or f"HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, f"请求失败（{type(e).__name__}）"
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None, "上游返回非 JSON 响应"
    if not isinstance(payload, dict):
        return None, "上游返回非对象响应"
    api_err = _extract_api_error(payload)
    if api_err:
        return None, api_err
    result = payload.get("Result")
    if not isinstance(result, dict):
        return None, "上游响应缺少 Result"
    return result, ""


def _iter_docs(result: dict[str, Any]):
    docs = result.get("Documents")
    if isinstance(docs, list):
        for doc in docs:
            if isinstance(doc, dict):
                yield doc


def _split_snippets(doc: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """从混排 Snippet 数组取出文本摘要与图片项（按 Type=image）。"""
    texts: list[str] = []
    images: list[dict[str, Any]] = []
    snippets = doc.get("Snippet")
    if not isinstance(snippets, list):
        return "", images
    for item in snippets:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("Type") or "").strip().lower()
        if kind == "text":
            text = str(item.get("Text") or "").strip()
            if text:
                texts.append(text)
        elif kind == "image":
            image = item.get("Image")
            if not isinstance(image, dict):
                continue
            image_url = str(image.get("ImageUrl") or "").strip()
            if not image_url.startswith(("http://", "https://")):
                continue
            images.append({
                "image_url": image_url,
                "width": image.get("Width"),
                "height": image.get("Height"),
                "alt": str(image.get("Alt") or "").strip(),
                "thumbnail_url": image.get("ThumbnailUrl") if isinstance(image.get("ThumbnailUrl"), dict) else None,
            })
    return " ".join(texts).strip(), images


def _int_or_none(value: Any) -> int | None:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _doc_published(doc: dict[str, Any]) -> str:
    info = doc.get("DocumentInfo") if isinstance(doc.get("DocumentInfo"), dict) else {}
    return str(info.get("PublishTime") or "").strip()


def _base_row(doc: dict[str, Any], source: str, index: int, *, base_score: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    text, images = _split_snippets(doc)
    doc_title = str(doc.get("Title") or "").strip()
    doc_url = str(doc.get("Url") or "").strip()
    first_alt = images[0]["alt"] if images else ""
    title = doc_title or first_alt or "豆包搜索图片"
    row: dict[str, Any] = {
        "title": title[:200],
        "url": doc_url or (images[0]["image_url"] if images else ""),
        "snippet": (text or first_alt or doc_title)[:300],
        "source": source,
        "score": rank_score(base_score, index),
    }
    published = _doc_published(doc)
    if published:
        row["published_at"] = published[:64]
    return row, images


def _image_row(doc: dict[str, Any], image: dict[str, Any], source: str, index: int) -> dict[str, Any]:
    text, _images = _split_snippets(doc)
    doc_title = str(doc.get("Title") or "").strip()
    alt = str(image.get("alt") or "").strip()
    title = " · ".join(part for part in (doc_title, alt) if part) or "豆包搜索图片"
    snippet = (text or alt or doc_title)[:300]
    row: dict[str, Any] = {
        "title": title[:200],
        "url": image["image_url"],
        "snippet": snippet,
        "source": source,
        "score": rank_score(0.8, index),
        "image_url": image["image_url"],
    }
    width = _int_or_none(image.get("width"))
    height = _int_or_none(image.get("height"))
    if width: row["image_width"] = width
    if height: row["image_height"] = height
    published = _doc_published(doc)
    if published:
        row["published_at"] = published[:64]
    metadata: dict[str, Any] = {}
    if doc.get("Url"):
        metadata["page_url"] = str(doc["Url"])
    if alt:
        metadata["alt"] = alt
    if image.get("thumbnail_url"):
        metadata["thumbnail_url"] = image["thumbnail_url"]
    if metadata:
        row["metadata"] = metadata
    return row


def _build_byted_global_image_engine(spec: dict[str, Any]) -> Any:
    engine = spec.get("_name") or "byted_global_image"
    timeout = float(spec.get("timeout", 10) or 10)
    max_images = max(1, min(int(spec.get("max_image_count_per_doc", 3) or 3), 10))

    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        count = _clamp_results(n)
        body: dict[str, Any] = {
            "Query": str(query or "")[:100],
            "SearchType": "image",
            "DocCount": count,
            "MaxImageCountPerDoc": max_images,
        }
        result, error = _post_global(engine, body, float(_timeout or timeout))
        if error:
            return make_error_outcome(engine, error, source=engine)
        rows: list[dict[str, Any]] = []
        for doc in _iter_docs(result or {}):
            _text, images = _split_snippets(doc)
            for image in images:
                if len(rows) >= count:
                    break
                rows.append(_image_row(doc, image, engine, len(rows)))
            if len(rows) >= count:
                break
        return rows

    return _engine


def _build_byted_global_visual_engine(spec: dict[str, Any]) -> Any:
    engine = spec.get("_name") or "byted_global_visual"
    timeout = float(spec.get("timeout", 10) or 10)
    # 复用反搜图引擎的本地图片安全读取 / URL 校验（同一输入契约：URL 或本地路径）。
    from engines_builders_reverse_image import (
        _IMAGE_URL_RE, _image_input_error, _image_to_base64, _load_local_image, _local_image_path,
    )

    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip()
        is_local = _local_image_path(q) is not None
        if not is_local and not _IMAGE_URL_RE.match(q):
            return _image_input_error(engine, q)
        count = _clamp_results(n)
        image_query: dict[str, Any]
        if is_local:
            loaded = _load_local_image(q)
            if isinstance(loaded, dict):
                return make_error_outcome(engine, str(loaded.get("error") or "读取本地图片失败"), source=engine)
            image_query = {"ImageBase64": _image_to_base64(loaded[0])}
        else:
            image_query = {"Url": q}
        body: dict[str, Any] = {
            "Query": "",
            "SearchType": "visual",
            "ImageQuery": image_query,
            "DocCount": count,
            "MaxSnippetLength": 300,
        }
        result, error = _post_global(engine, body, float(_timeout or timeout))
        if error:
            return make_error_outcome(engine, error, source=engine)
        rows: list[dict[str, Any]] = []
        for doc in _iter_docs(result or {}):
            if len(rows) >= count:
                break
            payload, images = _base_row(doc, engine, len(rows), base_score=0.75)
            if not payload.get("url"):
                continue
            if images:
                image = images[0]
                payload["image_url"] = image["image_url"]
                width = _int_or_none(image.get("width"))
                height = _int_or_none(image.get("height"))
                if width: payload["image_width"] = width
                if height: payload["image_height"] = height
                metadata = dict(payload.get("metadata") or {}) if isinstance(payload.get("metadata"), dict) else {}
                if image.get("alt"):
                    metadata["alt"] = image["alt"]
                if image.get("thumbnail_url"):
                    metadata["thumbnail_url"] = image["thumbnail_url"]
                if metadata:
                    payload["metadata"] = metadata
                if not payload.get("snippet"):
                    payload["snippet"] = str(image.get("alt") or "")[:300]
            rows.append(payload)
        return rows

    return _engine
