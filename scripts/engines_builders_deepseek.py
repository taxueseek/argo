#!/usr/bin/env python3
"""engines_builders_deepseek.py — DeepSeek 官方 Search API 三模态统一构建器。

接口单一真源：POST https://api.deepseek.com/v1/tools/search
官方文档：https://api-docs.deepseek.com/zh-cn/guides/search/

按官方 type 契约正交拆分为三个互斥引擎（MECE，共享鉴权、传输、计费与错误归因）：
  1. deepseek_search（type=text）          ：网页文本搜索（原生操作符编译、长摘要 summary、
                                             ori_question 意图补全、localization、need_content 正文直达）
  2. deepseek_image（type=text_to_image）  ：以文搜图（7 天临时直链 + 缩略图 + 来源页 + 长摘要）
  3. deepseek_visual（type=image_to_image）：以图搜图（公网 URL / 本地纯 Base64 + region 裁剪 + 辅助文本 query）

计费与限速：三模态共用 DEEPSEEK_API_KEY 与账号级 100 QPS 额度；仅 HTTP 200 且 results 非空计费
（¥5 / 千次成功请求，与 Argo 的 quota_batch.add(eng, bool(goods)) 同口径）。
"""
from __future__ import annotations

import base64
import http.client
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from engine_env import get_env
from engines_base import _note_http_failure, http_open, rank_score, safe_search
from search_outcome import make_error_outcome

_ENDPOINT = "https://api.deepseek.com/v1/tools/search"
_MAX_COUNT = 50
_MAX_QUERY_CHARS = 10000
_MAX_IMAGE_URL_CHARS = 8192
_MAX_IMAGE_BYTES = 32 * 1024 * 1024
_MAX_SNIPPET_CHARS = 300
_MAX_SUMMARY_CHARS = 2400
_MAX_RAW_CONTENT_CHARS = 8000
_SUPPORTED_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
_TRUE_STRINGS = frozenset({"1", "true", "yes", "on"})
_FALSE_STRINGS = frozenset({"0", "false", "no", "off"})


def _clamp_count(n: Any, default: int = 10) -> int:
    try:
        value = int(n)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, _MAX_COUNT))


def _parse_bool_param(raw: Any, name: str) -> tuple[bool | None, str]:
    if raw is None:
        return None, ""
    if isinstance(raw, bool):
        return raw, ""
    text = str(raw).strip().lower()
    if not text:
        return None, ""
    if text in _TRUE_STRINGS:
        return True, ""
    if text in _FALSE_STRINGS:
        return False, ""
    return None, f"参数 {name} 须为布尔值（true/false），收到 {raw!r}"


def _extract_error_detail(status_code: int, raw_text: str) -> str:
    msg = ""
    code = ""
    if raw_text:
        try:
            payload = json.loads(raw_text)
        except (json.JSONDecodeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or "").strip()
                code = str(err.get("code") or err.get("type") or "").strip()
            elif isinstance(err, str):
                msg = err.strip()
    if status_code == 400 and "content exists risk" in msg.lower():
        return f"HTTP 400 · Content Exists Risk（输入或查询图片未通过 DeepSeek 内容审核，请调整后重试）"
    if status_code == 401:
        return f"HTTP 401 · {msg or 'DEEPSEEK_API_KEY 无效或缺失'}"
    if status_code == 402:
        return f"HTTP 402 · {msg or 'DeepSeek 账号余额不足（Insufficient Balance），请充值后重试'}"
    if status_code == 413:
        return f"HTTP 413 · {msg or '请求体超过 48 MiB 上限（payload too large）'}"
    if status_code == 429:
        return f"HTTP 429 · {msg or '超过 DeepSeek Search 账号级 QPS 限速（100 QPS）'}"
    if status_code == 503:
        return f"HTTP 503 · {msg or 'DeepSeek 图片预处理服务繁忙，请稍后重试'}"
    parts = [f"HTTP {status_code}" if status_code else "", code, msg]
    return " · ".join(p for p in parts if p) or "DeepSeek Search 请求失败"


def _post_deepseek(engine: str, body: dict[str, Any], timeout: float) -> tuple[dict[str, Any] | None, str]:
    key = get_env(["DEEPSEEK_API_KEY"])
    if not key:
        return None, "缺少 DEEPSEEK_API_KEY（DeepSeek Search API）"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(_ENDPOINT, data=encoded, headers=headers, method="POST")
    try:
        with http_open(req, timeout=timeout, engine=engine) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raw_err = ""
        try:
            raw_err = e.read().decode("utf-8", errors="replace")[:500]
        except (OSError, http.client.HTTPException):
            raw_err = ""
        detail = _extract_error_detail(e.code, raw_err)
        _note_http_failure(engine, e.code, detail)
        return None, detail
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        detail = f"请求失败（{type(e).__name__}）"
        _note_http_failure(engine, 0, detail)
        return None, detail
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None, "DeepSeek Search 返回非 JSON 响应"
    if not isinstance(payload, dict):
        return None, "DeepSeek Search 返回非对象响应"
    if isinstance(payload.get("error"), (dict, str)):
        return None, _extract_error_detail(0, raw)
    results = payload.get("results")
    if not isinstance(results, list):
        return None, "DeepSeek Search 响应缺少 results 数组"
    return payload, ""


def _resolve_need_content(engine_params: dict[str, Any], depth: str, *, default_on_deep: bool) -> tuple[bool, str]:
    raw = engine_params.get("need_content")
    if raw is not None:
        parsed, err = _parse_bool_param(raw, "need_content")
        if err:
            return False, err
        return bool(parsed), ""
    if default_on_deep and str(depth or "").strip().lower() == "deep":
        return True, ""
    return False, ""


def _resolve_ori_question(
    engine_params: dict[str, Any],
    kwargs_ori: Any,
    sent_query: str,
) -> str | None:
    explicit = engine_params.get("ori_question")
    if explicit is not None:
        text = str(explicit).strip()
        if not text or text.lower() == "null":
            return None
        return text[:_MAX_QUERY_CHARS]
    fallback = str(kwargs_ori or "").strip()
    if fallback and fallback != (sent_query or "").strip():
        return fallback[:_MAX_QUERY_CHARS]
    return None


def _resolve_localization(engine_params: dict[str, Any]) -> str:
    return str(engine_params.get("localization") or "").strip()


def _render_content(content: Any) -> str:
    """将文本搜索字符串正文或图片搜索图文交织数组规整为可读正文（≤8000 字符）。"""
    if isinstance(content, str):
        return content.strip()[:_MAX_RAW_CONTENT_CHARS]
    if not isinstance(content, list):
        return ""
    blocks: list[str] = []
    for seg in content:
        if not isinstance(seg, dict):
            continue
        seg_type = str(seg.get("type") or "").strip().lower()
        if seg_type == "text":
            text = str(seg.get("text") or "").strip()
            if text:
                blocks.append(text)
        elif seg_type == "image":
            img_url = str(seg.get("img_url") or "").strip()
            img_alt = str(seg.get("img_alt") or "").strip()
            if img_url:
                blocks.append(f"![{img_alt}]({img_url})")
            elif img_alt:
                blocks.append(img_alt)
    return "\n\n".join(blocks).strip()[:_MAX_RAW_CONTENT_CHARS]


def _numeric_score(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if math.isfinite(val) and val >= 0:
            return val
    return None


def _valid_authority(raw: Any) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= 4:
        return raw
    return None


def _base_row(
    item: dict[str, Any],
    source: str,
    index: int,
    *,
    need_content: bool,
) -> dict[str, Any]:
    title = str(item.get("title") or "").strip()
    url = str(item.get("url") or "").strip()
    snippet_raw = str(item.get("snippet") or "").strip()
    summary_raw = str(item.get("summary") or "").strip()
    snippet = (snippet_raw or summary_raw)[:_MAX_SNIPPET_CHARS]
    rerank_score = _numeric_score(item.get("rerank_score"))
    score = round(min(max(rerank_score / 3.0, 0.05), 1.0), 4) if (rerank_score is not None and rerank_score > 0) else rank_score(0.8, index)

    row: dict[str, Any] = {
        "title": title[:500],
        "url": url,
        "snippet": snippet,
        "source": source,
        "score": score,
    }
    if summary_raw:
        row["summary"] = summary_raw[:_MAX_SUMMARY_CHARS]
    published = str(item.get("date") or "").strip()
    if published:
        row["published_at"] = published[:64]
    auth = _valid_authority(item.get("authority"))
    if auth is not None:
        row["upstream_authority"] = auth
    if rerank_score is not None:
        row["upstream_score"] = rerank_score
    if need_content:
        rendered = _render_content(item.get("content"))
        if rendered:
            row["raw_content"] = rendered
            row["raw_content_status"] = "ok"

    metadata: dict[str, Any] = {}
    site_name = str(item.get("site_name") or "").strip()
    site_icon = str(item.get("site_icon") or "").strip()
    if site_name:
        metadata["site_name"] = site_name
    if site_icon:
        metadata["site_icon"] = site_icon
    if rerank_score is not None:
        metadata["rerank_score"] = rerank_score
    if metadata:
        row["metadata"] = metadata
    return row


def _attach_image_fields(row: dict[str, Any], item: dict[str, Any]) -> bool:
    """将图片搜索响应中的 image 对象映射到 Argo 标准图片字段；无可用图片链接返回 False。"""
    img = item.get("image")
    if not isinstance(img, dict):
        return False
    temp_url = str(img.get("url") or "").strip()
    origin_url = str(img.get("originurl") or "").strip()
    thumb_url = str(img.get("thumbnail_url") or "").strip()
    image_alt = str(img.get("image_alt") or "").strip()

    primary_image = temp_url or origin_url or thumb_url
    if not primary_image:
        return False
    row["image_url"] = primary_image
    if thumb_url:
        row["image_url_preview"] = thumb_url
    if not row.get("url"):
        row["url"] = primary_image
    if not row.get("title") and image_alt:
        row["title"] = image_alt[:500]
    if not row.get("snippet") and image_alt:
        row["snippet"] = image_alt[:_MAX_SNIPPET_CHARS]

    metadata = dict(row.get("metadata") or {})
    if origin_url:
        metadata["origin_url"] = origin_url
    if image_alt:
        metadata["image_alt"] = image_alt
    if temp_url or thumb_url:
        metadata["image_url_ttl_days"] = 7
    if metadata:
        row["metadata"] = metadata
    return True


def _parse_region(raw: Any) -> tuple[dict[str, float] | None, str]:
    """解析并严格校验 image.region（相对坐标 [0, 1]，x_max > x_min 且 y_max > y_min）。"""
    if raw is None or raw == "":
        return None, ""
    parsed: Any = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None, ""
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                return None, f"image.region JSON 格式无效：{text[:80]}"
        else:
            parts = [p.strip() for p in text.split(",")]
            if len(parts) != 4:
                return None, "image.region 须为 x_min,y_min,x_max,y_max 四个 [0,1] 数值或 JSON 对象"
            try:
                parsed = {
                    "x_min": float(parts[0]),
                    "y_min": float(parts[1]),
                    "x_max": float(parts[2]),
                    "y_max": float(parts[3]),
                }
            except ValueError:
                return None, f"image.region 包含非数值坐标：{text[:80]}"
    if not isinstance(parsed, dict):
        return None, "image.region 须为坐标对象或四元组字符串"
    allowed = {"x_min", "y_min", "x_max", "y_max"}
    unknown = set(parsed.keys()) - allowed
    if unknown:
        return None, f"image.region 含未知字段：{', '.join(sorted(unknown))}"
    defaults = {"x_min": 0.0, "y_min": 0.0, "x_max": 1.0, "y_max": 1.0}
    coords: dict[str, float] = {}
    for k, default in defaults.items():
        val = parsed.get(k, default)
        if isinstance(val, bool):
            return None, f"image.region.{k} 不能为布尔值"
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None, f"image.region.{k} 须为数值，收到 {val!r}"
        if not math.isfinite(num) or not (0.0 <= num <= 1.0):
            return None, f"image.region.{k} 超出 [0, 1] 范围：{num}"
        coords[k] = num
    if coords["x_max"] <= coords["x_min"] or coords["y_max"] <= coords["y_min"]:
        return None, f"image.region 须满足 x_max > x_min 且 y_max > y_min（收到 {coords}）"
    return coords, ""


def _validate_image_url(url: str) -> str:
    if len(url) > _MAX_IMAGE_URL_CHARS:
        return f"image.url 长度 {len(url)} 超过 {_MAX_IMAGE_URL_CHARS} 字符上限"
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return f"image.url 格式无效：{url[:80]}"
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return f"image.url 须为含 host 的 HTTP/HTTPS URL：{url[:80]}"
    if parts.username is not None or parts.password is not None:
        return "image.url 不允许携带用户名或密码（DeepSeek API 禁止 URL userinfo）"
    return ""


def _split_visual_input(raw_query: str, engine_params: dict[str, Any]) -> tuple[str, str]:
    """拆分图搜图输入为 (image_ref, aux_query)。

    支持三种调用形态：
      1. 纯图片 URL 或本地路径（含带空格的已存在本地路径）
      2. 「<图片 URL 或本地路径> <辅助检索文本>」
      3. 显式 --engine-param query=... / aux_query=...（优先级最高）
    """
    from engines_builders_reverse_image import _IMAGE_URL_RE, _local_image_path

    q = (raw_query or "").strip()
    explicit_aux = str(engine_params.get("query") or engine_params.get("aux_query") or "").strip()

    local_full = _local_image_path(q)
    if local_full is not None and os.path.exists(local_full):
        return q, explicit_aux

    if q.lower().startswith(("http://", "https://")):
        parts = q.split(None, 1)
        image_ref = parts[0]
        inline_aux = parts[1].strip() if len(parts) == 2 else ""
        if _IMAGE_URL_RE.match(image_ref):
            return image_ref, explicit_aux or inline_aux

    if local_full is not None:
        parts = q.split(None, 1)
        if len(parts) == 2:
            head_path = _local_image_path(parts[0])
            if head_path is not None and os.path.exists(head_path):
                return parts[0], explicit_aux or parts[1].strip()
        return q, explicit_aux

    return q, explicit_aux


def _build_image_payload(engine: str, image_ref: str, region_raw: Any) -> tuple[dict[str, Any] | None, str]:
    from engines_builders_reverse_image import _IMAGE_URL_RE, _load_local_image, _local_image_path

    region, region_err = _parse_region(region_raw)
    if region_err:
        return None, region_err

    is_local = _local_image_path(image_ref) is not None
    if is_local:
        loaded = _load_local_image(image_ref)
        if isinstance(loaded, dict):
            return None, str(loaded.get("error") or "读取本地图片失败")
        data, filename, mime = loaded
        if mime not in _SUPPORTED_IMAGE_MIMES:
            return None, f"{filename} 格式为 {mime}，DeepSeek 图搜图仅支持 JPEG/PNG/GIF/WebP"
        if len(data) > _MAX_IMAGE_BYTES:
            return None, f"本地图片超过 32 MiB 上限（{len(data)} 字节）"
        image_obj: dict[str, Any] = {"base64": base64.b64encode(data).decode("ascii")}
    elif _IMAGE_URL_RE.match(image_ref):
        url_err = _validate_image_url(image_ref)
        if url_err:
            return None, url_err
        image_obj = {"url": image_ref}
    else:
        return None, f"DeepSeek 图搜图需要公网图片 HTTP(S) URL 或本地图片路径，收到「{image_ref[:60]}」"

    if region is not None:
        image_obj["region"] = region
    return image_obj, ""


def _build_deepseek_search_engine(spec: dict[str, Any]) -> Any:
    """构建 DeepSeek 文本搜索（type=text）。"""
    engine = spec.get("_name") or "deepseek_search"
    timeout = float(spec.get("timeout", 12) or 12)

    @safe_search
    def _engine(
        query: str,
        n: int = 10,
        _timeout: float | None = None,
        depth: str = "fast",
        **kwargs,
    ) -> list[dict[str, Any]]:
        raw_q = str(query or "").strip()
        engine_params = kwargs.get("engine_params") if isinstance(kwargs.get("engine_params"), dict) else {}
        from query_operators import compile_provider_params

        compiled = compile_provider_params(
            "deepseek_search",
            raw_q,
            operators=kwargs.get("operators"),
            since=kwargs.get("since"),
            until=kwargs.get("until"),
            depth=depth,
        )
        final_query = str(compiled.get("query") or raw_q).strip()
        if not final_query:
            return make_error_outcome(engine, "查询词不能为空", source=engine)
        if len(final_query) > _MAX_QUERY_CHARS:
            return make_error_outcome(engine, f"查询词长度 {len(final_query)} 超过 {_MAX_QUERY_CHARS} 字符上限（query is too long）", source=engine)

        need_content, nc_err = _resolve_need_content(engine_params, depth, default_on_deep=True)
        if nc_err:
            return make_error_outcome(engine, nc_err, source=engine)

        count = _clamp_count(n)
        body: dict[str, Any] = {
            "type": "text",
            "query": final_query,
            "count": count,
            "need_content": need_content,
        }
        ori_q = _resolve_ori_question(engine_params, kwargs.get("ori_question"), final_query)
        if ori_q:
            body["ori_question"] = ori_q
        localization = _resolve_localization(engine_params)
        if not localization and isinstance(kwargs.get("operators"), dict):
            _cc = str(kwargs["operators"].get("country") or "").strip().upper()
            if _cc:
                localization = _cc
        if localization:
            body["localization"] = localization

        payload, error = _post_deepseek(engine, body, float(_timeout or timeout))
        if error:
            return make_error_outcome(engine, error, source=engine)

        rows: list[dict[str, Any]] = []
        for item in (payload or {}).get("results") or []:
            if len(rows) >= count:
                break
            if not isinstance(item, dict):
                continue
            row = _base_row(item, engine, len(rows), need_content=need_content)
            if not (row.get("title") or row.get("url")):
                continue
            rows.append(row)
        # need_content=true 随搜索已取回正文时，静默回灌本地 fetch 缓存，避免后续 argo fetch / --verify 二次联网。
        if need_content and rows:
            try:
                from cache_guard import no_cache_enabled
                if not no_cache_enabled():
                    from cache import get_shared_cache, FETCH_DEFAULT_TTL
                    _sc = get_shared_cache()
                    for _row in rows:
                        _rc = str(_row.get("raw_content") or "").strip()
                        _u = str(_row.get("url") or "").strip()
                        if _u and len(_rc) >= 200:
                            _sc.set_fetch(_u, {
                                "url": _u,
                                "title": str(_row.get("title") or "")[:200],
                                "content": _rc,
                                "length": len(_rc),
                                "success": True,
                                "fetch_method": "deepseek_raw_content",
                                "_max_chars": len(_rc),
                            }, ttl=FETCH_DEFAULT_TTL)
            except Exception:
                pass
        return rows

    return _engine


def _build_deepseek_image_engine(spec: dict[str, Any]) -> Any:
    """构建 DeepSeek 以文搜图（type=text_to_image）。"""
    engine = spec.get("_name") or "deepseek_image"
    timeout = float(spec.get("timeout", 15) or 15)

    @safe_search
    def _engine(
        query: str,
        n: int = 10,
        _timeout: float | None = None,
        depth: str = "fast",
        **kwargs,
    ) -> list[dict[str, Any]]:
        final_query = str(query or "").strip()
        if not final_query:
            return make_error_outcome(engine, "以文搜图查询词不能为空", source=engine)
        if len(final_query) > _MAX_QUERY_CHARS:
            return make_error_outcome(engine, f"查询词长度 {len(final_query)} 超过 {_MAX_QUERY_CHARS} 字符上限（query is too long）", source=engine)

        engine_params = kwargs.get("engine_params") if isinstance(kwargs.get("engine_params"), dict) else {}
        need_content, nc_err = _resolve_need_content(engine_params, depth, default_on_deep=False)
        if nc_err:
            return make_error_outcome(engine, nc_err, source=engine)

        count = _clamp_count(n)
        # 官方契约：text_to_image 禁止传 image 字段，传入会返回 HTTP 400。
        body: dict[str, Any] = {
            "type": "text_to_image",
            "query": final_query,
            "count": count,
            "need_content": need_content,
        }
        ori_q = _resolve_ori_question(engine_params, kwargs.get("ori_question"), final_query)
        if ori_q:
            body["ori_question"] = ori_q
        localization = _resolve_localization(engine_params)
        if localization:
            body["localization"] = localization

        payload, error = _post_deepseek(engine, body, float(_timeout or timeout))
        if error:
            return make_error_outcome(engine, error, source=engine)

        rows: list[dict[str, Any]] = []
        for item in (payload or {}).get("results") or []:
            if len(rows) >= count:
                break
            if not isinstance(item, dict):
                continue
            row = _base_row(item, engine, len(rows), need_content=need_content)
            if not _attach_image_fields(row, item):
                continue
            rows.append(row)
        return rows

    return _engine


def _build_deepseek_visual_engine(spec: dict[str, Any]) -> Any:
    """构建 DeepSeek 以图搜图（type=image_to_image）。"""
    engine = spec.get("_name") or "deepseek_visual"
    timeout = float(spec.get("timeout", 20) or 20)

    @safe_search
    def _engine(
        query: str,
        n: int = 10,
        _timeout: float | None = None,
        depth: str = "fast",
        **kwargs,
    ) -> list[dict[str, Any]]:
        engine_params = kwargs.get("engine_params") if isinstance(kwargs.get("engine_params"), dict) else {}
        image_ref, aux_query = _split_visual_input(query, engine_params)
        image_obj, img_err = _build_image_payload(engine, image_ref, engine_params.get("region"))
        if img_err or image_obj is None:
            return make_error_outcome(engine, img_err or "无效图片输入", source=engine)

        if aux_query and len(aux_query) > _MAX_QUERY_CHARS:
            return make_error_outcome(engine, f"辅助查询词长度 {len(aux_query)} 超过 {_MAX_QUERY_CHARS} 字符上限（query is too long）", source=engine)

        need_content, nc_err = _resolve_need_content(engine_params, depth, default_on_deep=False)
        if nc_err:
            return make_error_outcome(engine, nc_err, source=engine)

        count = _clamp_count(n)
        body: dict[str, Any] = {
            "type": "image_to_image",
            "image": image_obj,
            "count": count,
            "need_content": need_content,
        }
        if aux_query:
            body["query"] = aux_query
        ori_q = _resolve_ori_question(engine_params, kwargs.get("ori_question"), aux_query or image_ref)
        if ori_q:
            body["ori_question"] = ori_q
        localization = _resolve_localization(engine_params)
        if localization:
            body["localization"] = localization

        payload, error = _post_deepseek(engine, body, float(_timeout or timeout))
        if error:
            return make_error_outcome(engine, error, source=engine)

        rows: list[dict[str, Any]] = []
        for item in (payload or {}).get("results") or []:
            if len(rows) >= count:
                break
            if not isinstance(item, dict):
                continue
            row = _base_row(item, engine, len(rows), need_content=need_content)
            _attach_image_fields(row, item)
            if not (row.get("title") or row.get("url")):
                continue
            rows.append(row)
        return rows

    return _engine
