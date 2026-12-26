#!/usr/bin/env python3
"""x_article_fetch.py — X Article 正文提取（Draft.js 重建）。"""
from __future__ import annotations
import engine_states, json, os, re, sys
_X_ARTICLE_URL_RE = re.compile(r"x\.com/i/article/(\d+)", re.I)
def _normalize_entity_map(entity_map: dict | list | None) -> dict[str, dict]:
    """兼容 dict 与 list（[{"key": ..., "value": ...}]）两种 Draft.js entityMap 形态。"""
    if isinstance(entity_map, dict):
        return {str(k): v for k, v in entity_map.items() if isinstance(v, dict)}
    if isinstance(entity_map, list):
        out: dict[str, dict] = {}
        for item in entity_map:
            if not isinstance(item, dict) or item.get("key") is None:
                continue
            val = item.get("value")
            if isinstance(val, dict):
                out[str(item["key"])] = val
        return out
    return {}
def reconstruct_draftjs(blocks: list[dict], entity_map: dict | list | None) -> str:
    """把 Draft.js blocks 重建为 Markdown 文本（兼容 FxTwitter 与 X GraphQL 载荷）。"""
    if not blocks: return ""
    entities = _normalize_entity_map(entity_map)
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict): continue
        text = block.get("text", "") or ""; block_type = block.get("type", "unstyled")
        entity_ranges = block.get("entityRanges") or block.get("entity_ranges") or []
        if block_type == "atomic":
            for er in entity_ranges:
                if not isinstance(er, dict): continue
                key = str(er.get("key", "")); entity = entities.get(key, {}); etype = entity.get("type", ""); data = entity.get("data") or {}
                if not isinstance(data, dict): continue
                md = data.get("markdown")
                if isinstance(md, str) and md.strip(): parts.append(md.strip())
                elif etype == "IMAGE" and data.get("url"): parts.append(f"![]({data['url']})")
                elif etype == "VIDEO" and data.get("url"): parts.append(f"[视频]({data['url']})")
            continue
        if block_type in ("unordered-list-item", "ordered-list-item"): parts.append(f"- {text}"); continue
        if block_type == "header-one":
            parts.append(f"# {text}")
            continue
        if block_type == "header-two":
            parts.append(f"## {text}")
            continue
        if block_type == "header-three":
            parts.append(f"### {text}")
            continue
        if block_type.startswith("header"):
            parts.append(f"## {text}")
            continue
        if block_type == "blockquote": parts.append(f"> {text}"); continue
        if block_type == "code-block": parts.append(f"```\n{text}\n```"); continue
        if entity_ranges:
            sorted_ranges = sorted((r for r in entity_ranges if isinstance(r, dict)), key=lambda r: r.get("offset", 0))
            segs: list[str] = []; last_end = 0
            for er in sorted_ranges:
                offset = int(er.get("offset", 0)); length = int(er.get("length", 0))
                if offset < last_end or length <= 0: continue
                key = str(er.get("key", "")); entity = entities.get(key, {}); etype = entity.get("type", ""); data = entity.get("data") or {}
                if offset > last_end: segs.append(text[last_end:offset])
                span = text[offset:offset + length]
                if etype == "LINK" and isinstance(data, dict) and data.get("url"): segs.append(f"[{span}]({data['url']})")
                else: segs.append(span)
                last_end = offset + length
            if last_end < len(text): segs.append(text[last_end:])
            rendered = "".join(segs).strip()
            if rendered: parts.append(rendered)
        elif text.strip():
            parts.append(text)
    return "\n\n".join(parts)
def extract_article_markdown(article: dict | None) -> str:
    """从 FxTwitter status.article 或 GraphQL article_results.result 重建完整 Markdown。"""
    if not isinstance(article, dict): return ""
    content = article.get("content") if isinstance(article.get("content"), dict) else article.get("content_state")
    body = ""
    if isinstance(content, dict):
        blocks = content.get("blocks") or []
        emap = content.get("entityMap") if content.get("entityMap") is not None else content.get("entity_map")
        if isinstance(blocks, list) and blocks: body = reconstruct_draftjs(blocks, emap)
    if not body:
        plain = article.get("plain_text") or article.get("text") or ""
        body = plain.strip() if isinstance(plain, str) else ""
    title = (article.get("title") or "").strip() if isinstance(article.get("title"), str) else ""
    if not body: return f"# {title}" if title else ""
    if title and not body.lstrip().startswith(f"# {title}") and title not in body.splitlines()[0]:
        return f"# {title}\n\n{body}"
    return body
def fetch_x_article(url: str, max_chars: int = 8000, timeout: float = 15.0) -> dict | None:
    """通过 FxTwitter API 获取 X Article 的 Draft.js blocks 并重建为 Markdown。"""
    m = _X_ARTICLE_URL_RE.search(url or "")
    if not m: return None
    article_id = m.group(1)
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from fxtwitter_api import http_get
        api_url = f"https://api.fxtwitter.com/i/article/{article_id}"
        body, _ = http_get(api_url, timeout=timeout); data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict): return None
        blocks = data.get("blocks") or []; entity_map = data.get("entityMap") or {}
        if not blocks: return None
        content = reconstruct_draftjs(blocks, entity_map)
        if not content.strip(): return None
        from fulltext_store import finalize_delivery
        return finalize_delivery(url, {"url": url, "content": content, "title": _extract_title(content), "length": len(content), "success": True, "error": None, "fetch_method": engine_states.FETCH_X_ARTICLE}, max_chars)
    except Exception:
        return None
def _extract_title(content: str) -> str:
    for line in content.split("\n"):
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()[:200]
        if line and not line.startswith("![]"): return line[:100]
    return ""
