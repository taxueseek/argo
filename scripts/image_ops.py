#!/usr/bin/env python3
"""image_ops.py — 图片结果的后处理：去重、可用性判据、拼图。"""
from __future__ import annotations
import re
from typing import Any
from urllib.parse import urlsplit
_IMG_TRANSFORM_PARAMS = re.compile(r"^(?:x-oss-process|imageview|image_view|resize|w|h|width|height|quality|q|" r"format|fit|crop|thumbnail|thumb|size|scale|dpr|auto|ixlib|s)$", re.I)
_IMG_SIZE_PATH_SEG = re.compile(r"^(?:\d{2,5}x\d{2,5}|w_\d+|h_\d+|_\d+x\d*|\d+x\d*_|thumb(?:s|nail)?|" r"preview|small|medium|large|orig(?:inal)?|full)$", re.I)
MIN_USABLE_EDGE = 300       # 最短边的绝对下限（再小基本是图标/表情）
MIN_USABLE_AREA = 800 * 600  # 面积下限
MAX_ASPECT_RATIO = 16.0      # 长宽比上限
def image_key(image_url: str) -> str:
    """图片直链 → 跨 CDN 可比的归一键。"""
    raw = str(image_url or "").strip()
    if not raw: return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw.lower()
    host = (parts.hostname or "").lower()
    for prefix in ("www.", "ssl.", "img.", "cdn.", "static.", "s."):
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    segs = []
    for seg in (parts.path or "").split("/"):
        if not seg or _IMG_SIZE_PATH_SEG.match(seg): continue
        segs.append(seg.lower())
    kept = []
    for pair in (parts.query or "").split("&"):
        if not pair: continue
        k = pair.split("=", 1)[0]
        if k and not _IMG_TRANSFORM_PARAMS.match(k): kept.append(pair.lower())
    key = f"{host}/{'/'.join(segs)}"; return f"{key}?{'&'.join(sorted(kept))}" if kept else key
def deduplicate_images(results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """图片级去重：同一张图的多个 URL 只留首条。"""
    kept: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_name_dims: set[tuple[str, str]] = set()
    removed = 0
    for r in results:
        if not isinstance(r, dict): continue
        img = str(r.get("image_url") or "").strip()
        if not img: kept.append(r); continue
        key = image_key(img); name = key.rsplit("/", 1)[-1].split("?")[0]; dims = f"{r.get('image_width', '')}x{r.get('image_height', '')}"; nd = (name, dims) if name and "x" in dims and dims != "x" else None
        if key and key in seen_keys: removed += 1; r["_image_dup"] = True; continue
        if nd and len(name) >= 8 and nd in seen_name_dims: removed += 1; r["_image_dup"] = True; continue
        kept.append(r)
        if key: seen_keys.add(key)
        if nd and len(name) >= 8: seen_name_dims.add(nd)
    return kept, removed
def image_usability(r: dict[str, Any]) -> tuple[bool, str]:
    """单条结果的图片可用性判定 → (可用?, 原因码)。"""
    if not str(r.get("image_url") or "").strip(): return False, "no_image"
    w, h = r.get("image_width"), r.get("image_height")
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
        ratio = max(w / h, h / w)
        if ratio > MAX_ASPECT_RATIO: return False, "extreme_aspect"
        if min(w, h) < MIN_USABLE_EDGE: return False, "too_small"
        if w * h < MIN_USABLE_AREA: return False, "too_small"
    if r.get("image_commercial_ok") is False: return False, "not_commercial"
    return True, "ok"
def filter_usable_images(results: list[dict[str, Any]], *, require_commercial: bool = False) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """筛掉字段层面即可判定不可用的图片结果。"""
    kept: list[dict[str, Any]] = []
    dropped: dict[str, int] = {}
    for r in results:
        if not isinstance(r, dict): continue
        ok, reason = image_usability(r)
        if ok or (reason == "not_commercial" and not require_commercial): kept.append(r); continue
        dropped[reason] = dropped.get(reason, 0) + 1
    return kept, dropped
def image_output_map_fields(output_map: dict[str, Any]) -> dict[str, str]:
    """output_map → 解析器字段表（图片相关部分）。"""
    return {"image_url": output_map.get("item_image", ""), "image_license": output_map.get("item_image_license", ""), "image_license_url": output_map.get("item_image_license_url", ""), "_license_version": output_map.get("item_image_license_version", ""), "image_width": output_map.get("item_image_width", ""), "image_height": output_map.get("item_image_height", "")}
CLI_PASSTHROUGH_FIELDS = ("image", "thumbnail", "width", "height", "duration", "provider", "image_url", "image_license", "image_license_url", "image_width", "image_height", "image_commercial_ok", "social_meta")
def _cli_result_row(item: dict[str, Any], engine_name: str) -> dict[str, Any]:
    r: dict[str, Any] = {"title": item.get("title", ""), "url": item.get("url", ""), "snippet": str(item.get("snippet") or item.get("content") or "")[:300], "source": engine_name}
    if item.get("published_at"): r["published_at"] = str(item["published_at"])[:64]
    for k in CLI_PASSTHROUGH_FIELDS:
        v = item.get(k)
        if v not in (None, ""): r[k] = v
    if r.get("image") and not r.get("image_url"): r["image_url"] = r["image"]
    if r.get("width") and not r.get("image_width"): r["image_width"] = r["width"]
    if r.get("height") and not r.get("image_height"): r["image_height"] = r["height"]
    return r
_LICENSE_NC_RE = re.compile(
    r"(?:^|[^a-z])nc(?:[^a-z]|$)"          # 短码 by-nc-sa / cc-by-nc-nd
    r"|non[\s-]?commercial"
    r"|非商业|非商用",
    re.I,
)
_LICENSE_RESTRICTED_RE = re.compile(r"all\s+rights\s+reserved|copyright(?:ed)?(?!\s*(?:status\s+)?(?:see|见|unknown))" r"|保留所有权利|版权所有", re.I)
_LICENSE_FREE_RE = re.compile(r"cc0|cc[\s-]?0(?:\.\d+)?" r"|public[\s-]?domain" r"|公有领域|公共领域|无版权|不受版权保护" r"|no\s+rights\s+reserved" r"|(?:^|[^a-z])pd(?:[^a-z]|$)" r"|cc[\s-]?by(?:[\s-]?sa)?(?:[\s-]?\d(?:\.\d+)?)?" r"|(?:^|[^a-z])by(?:[\s-]?sa)?(?:[^a-z]|$)" r"|apache[\s-]?2|(?:^|[^a-z])mit(?:[^a-z]|$)|bsd", re.I)
def _license_allows_commercial(*candidates: str) -> bool | None:
    texts = [str(c).strip() for c in candidates if c and str(c).strip()]
    if not texts: return None
    joined = "\n".join(texts)
    if _LICENSE_NC_RE.search(joined): return False
    if _LICENSE_RESTRICTED_RE.search(joined): return False
    for t in texts:
        if _LICENSE_FREE_RE.search(t): return True
    return None
_CC_SHORTCODE_RE = re.compile(r"^(?:cc[\s-]?)?(by|by-sa|by-nc|by-nc-sa|by-nd|by-nc-nd|cc0|zero)$", re.I)
_CC_LABELS = {"cc0": "CC0", "zero": "CC0", "by": "CC BY", "by-sa": "CC BY-SA", "by-nd": "CC BY-ND", "by-nc": "CC BY-NC", "by-nc-sa": "CC BY-NC-SA", "by-nc-nd": "CC BY-NC-ND"}
def _normalize_license_label(*candidates: str) -> str:
    texts = [str(c).strip() for c in candidates if c and str(c).strip()]
    if not texts: return ""
    raw = texts[0]; m = _CC_SHORTCODE_RE.match(raw)
    if m:
        key = (m.group(1) or "").lower().replace(" ", "-"); label = _CC_LABELS.get(key)
        if label:
            ver = next((str(v).strip() for v in texts[1:] if re.match(r"^\d+(\.\d+)?$", str(v).strip())), "")
            return f"{label} {ver}".strip()
    return raw
def finalize_image_fields(results: list[dict[str, Any]], spec_license: str = "") -> list[dict[str, Any]]:
    """收尾图片元数据：尺寸转 int、许可标注归一、算商用判据。"""
    for r in results:
        if not isinstance(r, dict) or "error" in r: continue
        _ver = r.pop("_license_version", "")
        for k in ("image_width", "image_height"):
            if k in r and not isinstance(r[k], int):
                try:
                    r[k] = int(float(str(r[k]).strip()))
                except (TypeError, ValueError):
                    r.pop(k, None)
        if not r.get("image_url"): continue
        _label = _normalize_license_label(r.get("image_license", ""), spec_license, _ver)
        if _label: r["image_license"] = _label
        _ok = _license_allows_commercial(r.get("image_license", ""), r.get("image_license_url", ""), spec_license)
        if _ok is not None: r["image_commercial_ok"] = _ok
    return results
