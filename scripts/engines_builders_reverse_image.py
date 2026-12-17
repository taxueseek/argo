#!/usr/bin/env python3
"""专用构建器：反向图片搜索（SauceNAO / AnimeTrace / Google Lens）"""
from __future__ import annotations
from search_outcome import make_error_outcome
import base64, io, json, os, re, stat, urllib.error, urllib.parse, urllib.request
from typing import Any
from engines_base import _http_get_raw, http_open, rank_score, safe_search
from engine_env import get_env
_IMAGE_URL_RE = re.compile(r"(?i)^https?://[^\s]+$")
_LOCAL_REF_RE = re.compile(r"(?i)^(file:|[a-z]:[\\/]|\\\\|/|~[\\/])")
_MAX_LOCAL_BYTES = 20 * 1024 * 1024
_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"GIF8", "image/gif"), (b"RIFF", "image/webp"), (b"BM", "image/bmp"))
def _clamp_for_budget(timeout: float, engine: str = "reverse_image") -> float:
    try:
        from engine_budget import clamp_timeout
    except ImportError:  # pragma: no cover - 模块缺失时不阻断取数
        return timeout
    return clamp_timeout(timeout, engine)
def _image_input_error(engine: str, query: str) -> list[dict[str, Any]]: return make_error_outcome(engine, "反搜图引擎要喂公网图片 URL 或本地图片路径作为查询，" f"收到的是「{(query or '')[:50]}」", source=engine)
def _local_image_path(query: str) -> str | None:
    q = (query or "").strip()
    if not _LOCAL_REF_RE.match(q): return None
    if q.lower().startswith("file:"):
        try:
            path = urllib.request.url2pathname(urllib.parse.urlparse(q).path)
        except ValueError:
            return None
        if re.match(r"^/[A-Za-z]:", path): path = path[1:]
        return path
    if q.startswith("~"):
        q = os.path.expanduser(q)
    return q
def _local_roots() -> list[str]: raw = os.environ.get("ARGO_IMAGE_LOCAL_ROOTS", ""); return [os.path.realpath(p) for p in raw.split(os.pathsep) if p.strip()]
def _sniff_mime(data: bytes) -> str:
    for magic, mime in _IMAGE_MAGIC:
        if data.startswith(magic):
            if magic == b"RIFF" and data[8:12] != b"WEBP": continue
            return mime
    return ""
def _load_local_image(query: str) -> tuple[bytes, str, str] | dict[str, Any]:
    path = _local_image_path(query)
    if not path: return {"error": "无法解析本地图片路径", "source": "reverse_image"}
    engine = "reverse_image"
    try:
        st = os.stat(path)
    except OSError as e:
        return {"error": f"读不到本地图片 {path}（{type(e).__name__}）", "source": engine}
    if not stat.S_ISREG(st.st_mode): return {"error": f"{path} 不是普通文件", "source": engine}
    if st.st_size > _MAX_LOCAL_BYTES: return {"error": f"本地图片 {st.st_size // (1024 * 1024)}MB 超过上限 " f"{_MAX_LOCAL_BYTES // (1024 * 1024)}MB", "source": engine}
    roots = _local_roots()
    if roots:
        real = os.path.realpath(path)
        if not any(real == r or real.startswith(r + os.sep) for r in roots): return {"error": "本地图片只允许读取已配置的收图目录" "（ARGO_IMAGE_LOCAL_ROOTS）", "source": engine}
    try:
        with open(path, "rb") as f: data = f.read()
    except OSError as e:
        return {"error": f"读本地图片失败（{type(e).__name__}）", "source": engine}
    mime = _sniff_mime(data)
    if not mime: return {"error": f"{os.path.basename(path)} 不是可识别的图片" "（只支持 JPEG/PNG/GIF/WebP/BMP）", "source": engine}
    return data, os.path.basename(path), mime
_SAUCENAO_ENDPOINT = "https://saucenao.com/search.php"
_SAUCENAO_STATUS_HINT = {-1: "匿名档已不允许 API 调用，请在 saucenao.com 注册免费账号并配 ARGO_SAUCENAO_API_KEY", -2: "API key 无效或已失效", -3: "API 用量超出限制（免费档 150 次/日）", -4: "单次请求参数超出限制", -5: "上游内部错误，稍后重试"}
def _saucenao_source_url(data: dict[str, Any]) -> str:
    if data.get("pixiv_id"): return f"https://www.pixiv.net/artworks/{data['pixiv_id']}"
    if data.get("pawoo_id"): return f"https://pawoo.net/@{data.get('pawoo_user_acct', '')}/{data['pawoo_id']}"
    if data.get("getchu_id"): return f"https://www.getchu.com/soft.phtml?id={data['getchu_id']}"
    ext = data.get("ext_urls") or []
    if isinstance(ext, list) and ext and isinstance(ext[0], str): return ext[0]
    return ""
def _saucenao_author(data: dict[str, Any]) -> str:
    for key in ("author", "member_name", "creator", "twitter_user_handle", "pawoo_user_display_name", "author_name", "user_name", "artist", "company"):
        val = data.get(key)
        if isinstance(val, list) and val: return ", ".join(str(v) for v in val)
        if isinstance(val, str) and val: return val
    return ""
def _saucenao_title(data: dict[str, Any], index_name: str) -> str:
    for key in ("title", "material", "jp_name", "eng_name", "source", "created_at"):
        val = data.get(key)
        if isinstance(val, str) and val: return val
    return index_name or "SauceNAO 匹配"
def _saucenao_post_file(params: list[tuple[str, str]], data: bytes, filename: str, mime: str, timeout: float, engine: str) -> tuple[str | None, str]:
    try:
        from curl_cffi import requests as cr
    except ImportError:
        return None, "本地图片需要 curl_cffi（SauceNAO 走 Cloudflare，需指纹伪造）"
    try:
        from curl_cffi import CurlMime
        mime_body = CurlMime(); mime_body.addpart("file", filename=filename, content_type=mime, data=data)
    except (ImportError, AttributeError):
        mime_body = None
    proxies = None
    try:
        from net_proxy import resolve_proxy
        p = resolve_proxy(_SAUCENAO_ENDPOINT)
        if p: proxies = {"https": p}
    except Exception:
        proxies = None
    last: Exception | None = None
    for fp in ("chrome", "safari"):
        try:
            to = _clamp_for_budget(timeout, engine)
        except Exception as e:
            last = e; break
        try:
            if mime_body is not None: resp = cr.post(_SAUCENAO_ENDPOINT, params=params, multipart=mime_body, headers={"Accept": "application/json", "Referer": "https://saucenao.com/"}, timeout=to, impersonate=fp, proxies=proxies)
            else:
                resp = cr.post(_SAUCENAO_ENDPOINT, params=params, files={"file": (filename, data, mime)}, headers={"Accept": "application/json", "Referer": "https://saucenao.com/"}, timeout=to, impersonate=fp, proxies=proxies)
        except Exception as e:
            last = e; continue
        if resp.status_code == 200: return resp.text, ""
        last = RuntimeError(f"HTTP {resp.status_code} · {resp.text[:120]}")
    return None, f"上传失败（{type(last).__name__}: {last}）"
def _build_saucenao_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20); res_cap = int(spec.get("num_results", 5) or 5); min_sim = int(spec.get("min_similarity", 30) or 30)
    try:
        hide = min(max(int(spec.get("hide", 1)), 0), 3)
    except (TypeError, ValueError):
        hide = 1
    try:
        dedupe = min(max(int(spec.get("dedupe", 2)), 0), 2)
    except (TypeError, ValueError):
        dedupe = 2
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip(); is_local = _local_image_path(q) is not None
        if not is_local and not _IMAGE_URL_RE.match(q): return _image_input_error("saucenao", q)
        key = get_env(["ARGO_SAUCENAO_API_KEY", "SAUCENAO_API_KEY"])
        if not key: return make_error_outcome("saucenao", "缺 ARGO_SAUCENAO_API_KEY" "（匿名档已不允许 API 调用；saucenao.com 免费注册 150 次/日）", source="saucenao")
        params: list[tuple[str, str]] = [("testmode", "0"), ("numres", str(min(max(int(n), 1), res_cap))), ("output_type", "2"), ("hide", str(hide)), ("dedupe", str(dedupe)), ("minsim", str(min_sim)), ("api_key", key)]
        dbs = spec.get("dbs")
        if isinstance(dbs, (list, tuple)) and dbs: params.extend(("dbs[]", str(i)) for i in dbs)
        else:
            params.append(("db", str(spec.get("db", 999) or 999)))
        if is_local:
            loaded = _load_local_image(q)
            if isinstance(loaded, dict): return make_error_outcome(loaded.get("source") or "saucenao", loaded["error"], source=loaded.get("source") or "saucenao")
            data, filename, mime = loaded; shrunk = _shrink_image_bytes(data)
            if shrunk: data = shrunk; mime = "image/jpeg"; filename = f"{os.path.splitext(filename)[0]}.jpg"
            raw, post_err = _saucenao_post_file(params, data, filename, mime, float(_timeout or timeout), spec.get("_name", ""))
            if post_err: return make_error_outcome("saucenao", post_err, source="saucenao")
        else:
            params.append(("url", q)); url = f"{_SAUCENAO_ENDPOINT}?{urllib.parse.urlencode(params)}"
            raw = _http_get_raw(url, {"Accept": "application/json", "Referer": "https://saucenao.com/"}, _timeout or timeout, engine=spec.get("_name", ""), tls_profiles=["chrome", "safari"])
        if not raw: return []
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(payload, dict): return []
        header = payload.get("header"); status = 0
        if isinstance(header, dict):
            try:
                status = int(header.get("status") or 0)
            except (TypeError, ValueError):
                status = 0
        if status:
            msg = str(header.get("message") or "").strip(); hint = _SAUCENAO_STATUS_HINT.get(status, ""); detail = " · ".join(b for b in (f"status {status}", msg, hint) if b)
            return make_error_outcome("saucenao", detail, source="saucenao")
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in payload.get("results") or []:
            if len(results) >= max(1, int(n)): break
            if not isinstance(item, dict): continue
            item_header = item.get("header") if isinstance(item.get("header"), dict) else {}; item_data = item.get("data") if isinstance(item.get("data"), dict) else {}; page_url = _saucenao_source_url(item_data)
            if not page_url or page_url in seen: continue
            seen.add(page_url)
            try:
                sim = float(item_header.get("similarity"))
            except (TypeError, ValueError):
                sim = 0.0
            index_name = str(item_header.get("index_name") or "").strip(); author = _saucenao_author(item_data); thumb = str(item_header.get("thumbnail") or "").strip(); pixiv_id = item_data.get("pixiv_id")
            bits = [b for b in (f"相似度 {sim:g}%" if sim > 0 else "", f"作品 {pixiv_id}" if pixiv_id else "", f"库 {index_name}" if index_name else "", f"作者 {author}" if author else "", f"素材 {item_data.get('material')}" if item_data.get("material") else "") if b]
            results.append({"title": _saucenao_title(item_data, index_name)[:200], "url": page_url, "snippet": " · ".join(bits)[:300], "author": author, "similarity": sim, "source": spec.get("_name") or "saucenao", "score": rank_score(min(sim / 100.0, 1.0) if sim > 0 else 0.6, len(results)), "metadata": {"similarity": sim, "index_name": index_name, "author": author, "thumbnail": thumb, "pixiv_id": item_data.get("pixiv_id"), "ext_urls": item_data.get("ext_urls") or []}, **({"image_url": thumb} if thumb else {})})
        return results
    return _engine
_SERPAPI_ENDPOINT = "https://serpapi.com/search.json"
_SERPAPI_IMAGE_ENDPOINT = "https://serpapi.com/image"
_SERPAPI_IMAGE_MAX_BYTES = 500 * 1024
_SERPAPI_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})
_GOOGLE_LENS_BUCKETS: tuple[tuple[str, str, float], ...] = (("exact_matches", "精确匹配", 0.95), ("visual_matches", "视觉相似", 0.78), ("organic_results", "相关网页", 0.6))
def _google_lens_error(status: int, payload_text: str) -> dict[str, Any]:
    msg = ""
    try:
        obj = json.loads(payload_text)
    except (json.JSONDecodeError, ValueError):
        obj = None
    if isinstance(obj, dict): msg = str(obj.get("error") or "").strip()
    if not msg: msg = (payload_text or "").strip()[:120]
    detail = " · ".join(b for b in (f"HTTP {status}" if status else "", msg) if b)
    return {"error": detail or "请求失败", "source": "google_lens"}
def _serpapi_upload_image(data: bytes, filename: str, mime: str, key: str, timeout: float, engine: str) -> tuple[str, dict[str, Any] | None]:
    safe_name = (os.path.basename(filename).replace('"', "") .replace("\r", "").replace("\n", "")); boundary = f"----argo{os.urandom(12).hex()}"
    head = [(f"--{boundary}\r\nContent-Disposition: form-data; " f"name=\"api_key\"\r\n\r\n{key}\r\n").encode("utf-8"), (f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; " f"filename=\"{safe_name}\"\r\nContent-Type: {mime}\r\n\r\n").encode("utf-8")]
    body = b"".join(head) + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(_SERPAPI_IMAGE_ENDPOINT, data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Accept": "application/json"})
    try:
        with http_open(req, timeout=timeout, engine=engine) as resp: raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        payload = ""
        try:
            payload = e.read().decode("utf-8", errors="replace")[:400]
        except OSError:
            payload = ""
        return "", _google_lens_error(e.code, payload)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return "", {"error": f"SerpAPI 图片上传失败（{type(e).__name__}）", "source": "google_lens"}
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return "", {"error": "SerpAPI 图片上传返回了非 JSON 响应", "source": "google_lens"}
    if not isinstance(payload, dict): return "", {"error": "SerpAPI 图片上传返回了非对象响应", "source": "google_lens"}
    if payload.get("error"): return "", {"error": str(payload["error"])[:200], "source": "google_lens"}
    image_id = str(payload.get("image_id") or "").strip()
    if not image_id: return "", {"error": "SerpAPI 图片上传成功但没有返回 image_id", "source": "google_lens"}
    return image_id, None
def _google_lens_item(item: dict[str, Any], match_label: str, base: float, index: int, engine_name: str) -> dict[str, Any] | None:
    link = str(item.get("link") or "").strip()
    if not link: return None
    title = str(item.get("title") or "").strip(); site = str(item.get("source") or "").strip()
    if not title: title = site or link
    thumb = str(item.get("thumbnail") or "").strip(); image = str(item.get("image") or "").strip(); price = item.get("price"); price_txt = ""
    if isinstance(price, dict): price_txt = str(price.get("value") or price.get("extracted_value") or "").strip()
    elif isinstance(price, str): price_txt = price.strip()
    bits = [b for b in (match_label, f"站点 {site}" if site else "", price_txt, str(item.get("snippet") or "").strip()[:160]) if b]
    result: dict[str, Any] = {"title": title[:200], "url": link, "snippet": " · ".join(bits)[:300], "source": engine_name or "google_lens", "score": rank_score(base, index), "metadata": {"match_type": match_label, "site": site, "thumbnail": thumb, "image": image, "position": item.get("position")}}
    if thumb: result["image_url"] = thumb
    return result
def _build_google_lens_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 30); search_type = str(spec.get("search_type") or "all").strip()
    if search_type not in {"all", "exact_matches", "visual_matches"}: search_type = "all"
    hl = str(spec.get("hl") or "").strip(); country = str(spec.get("country") or "").strip(); res_cap = int(spec.get("num_results", 8) or 8)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip(); is_local = _local_image_path(q) is not None
        if not is_local and not _IMAGE_URL_RE.match(q): return _image_input_error("google_lens", q)
        key = get_env(["ARGO_SERPAPI_API_KEY", "SERPAPI_API_KEY"])
        if not key: return make_error_outcome("google_lens", "缺 ARGO_SERPAPI_API_KEY" "（serpapi.com 注册后免费 250 次/月）", source="google_lens")
        params = {"engine": "google_lens", "type": search_type, "api_key": key}
        if hl: params["hl"] = hl
        if country: params["country"] = country
        if is_local:
            loaded = _load_local_image(q)
            if isinstance(loaded, dict): return make_error_outcome("google_lens", loaded["error"], source="google_lens")
            data, filename, mime = loaded
            if mime not in _SERPAPI_IMAGE_MIMES: return make_error_outcome("google_lens", "SerpAPI 图片上传只收 JPEG/PNG/WebP，" f"这张是 {mime}；请先另存为 JPEG", source="google_lens")
            stem = os.path.splitext(filename)[0]
            for side in (1024, 768, 512):
                if len(data) <= _SERPAPI_IMAGE_MAX_BYTES: break
                shrunk = _shrink_image_bytes(data, side)
                if shrunk: data, mime = shrunk, "image/jpeg"; filename = f"{stem}.jpg"
            if len(data) > _SERPAPI_IMAGE_MAX_BYTES: return make_error_outcome("google_lens", f"SerpAPI 图片上限 500KB，这张仍有 " f"{len(data) // 1024}KB；请先压缩后再搜", source="google_lens")
            image_id, up_err = _serpapi_upload_image(data, filename, mime, key, float(_timeout or timeout), spec.get("_name", ""))
            if up_err: return make_error_outcome(up_err.get("source") or "google_lens", up_err["error"], source=up_err.get("source") or "google_lens")
            params["image_id"] = image_id
        else:
            params["url"] = q
        url = f"{_SERPAPI_ENDPOINT}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with http_open(req, timeout=_timeout or timeout, engine=spec.get("_name", "")) as resp: raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            payload = ""
            try:
                payload = e.read().decode("utf-8", errors="replace")[:400]
            except OSError:
                payload = ""
            err = _google_lens_error(e.code, payload); return make_error_outcome(err["source"], err["error"], source=err["source"])
        except (urllib.error.URLError, TimeoutError, OSError):
            return []
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(payload, dict): return []
        if payload.get("error"): err = _google_lens_error(0, raw); return make_error_outcome(err["source"], err["error"], source=err["source"])
        cap = min(max(int(n), 1), res_cap)
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for bucket, label, base in _GOOGLE_LENS_BUCKETS:
            for item in payload.get(bucket) or []:
                if len(results) >= cap: return results
                if not isinstance(item, dict): continue
                link = str(item.get("link") or "").strip()
                if link in seen: continue
                parsed = _google_lens_item(item, label, base, len(results), spec.get("_name", ""))
                if parsed is None: continue
                seen.add(link); results.append(parsed)
        return results
    return _engine
_ANIMETRACE_ENDPOINT = "https://api.animetrace.com/v1/search"
_ANIMETRACE_CODE_HINT = {17728: "用量上限（配额已用尽，次日或换 key 再试）", 17737: "触发频率限制（稍后重试）"}
def _animetrace_error(status: int, payload: str) -> dict[str, Any]:
    code: Any = None
    msg = ""
    try:
        obj = json.loads(payload)
    except (json.JSONDecodeError, ValueError):
        obj = None
    if isinstance(obj, dict): code = obj.get("code"); msg = str(obj.get("zh_message") or obj.get("message") or obj.get("msg") or "").strip()
    elif payload: msg = payload.strip()[:120]
    hint = _ANIMETRACE_CODE_HINT.get(code) if isinstance(code, int) else None; detail = " · ".join(b for b in (f"HTTP {status}" if status else "", f"code {code}" if code is not None else "", msg, hint or "") if b)
    return {"error": detail or "请求失败", "source": "animetrace"}
def _bgm_search_url(work: str) -> str: return f"https://bgm.tv/subject_search/{urllib.parse.quote(work)}"
def _shrink_image_bytes(data: bytes, max_side: int = 1024) -> bytes | None:
    try:
        from PIL import Image as _PILImage
    except ImportError:
        return None
    try:
        img = _PILImage.open(io.BytesIO(data)); img.load()
    except Exception:
        return None
    if max(img.size) > max_side: img.thumbnail((max_side, max_side))
    buf = io.BytesIO(); img.convert("RGB").save(buf, "JPEG", quality=88); return buf.getvalue()
def _image_to_base64(data: bytes, max_side: int = 1024) -> str: shrunk = _shrink_image_bytes(data, max_side); return base64.b64encode(shrunk or data).decode("ascii")
def _build_animetrace_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20); model = str(spec.get("model") or "").strip(); is_multi = 1 if spec.get("is_multi") else 0
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip(); is_local = _local_image_path(q) is not None
        if not is_local and not _IMAGE_URL_RE.match(q): return _image_input_error("animetrace", q)
        body: dict[str, Any] = {}
        if is_local:
            loaded = _load_local_image(q)
            if isinstance(loaded, dict): return make_error_outcome(loaded.get("source") or "saucenao", loaded["error"], source=loaded.get("source") or "saucenao")
            body["base64"] = _image_to_base64(loaded[0])
        else:
            body["url"] = q
        if is_multi: body["is_multi"] = 1
        if model: body["model"] = model
        req = urllib.request.Request(_ANIMETRACE_ENDPOINT, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json", "Accept": "application/json", "Referer": "https://www.animetrace.com/", "Origin": "https://www.animetrace.com"})
        try:
            with http_open(req, timeout=_timeout or timeout, engine=spec.get("_name", "")) as resp: raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            payload = ""
            try:
                payload = e.read().decode("utf-8", errors="replace")[:400]
            except OSError:
                payload = ""
            err = _animetrace_error(e.code, payload); return make_error_outcome(err["source"], err["error"], source=err["source"])
        except (urllib.error.URLError, TimeoutError, OSError):
            return []
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(payload, dict): return []
        code = payload.get("code")
        if code not in (0, None): err = _animetrace_error(0, raw); return make_error_outcome(err["source"], err["error"], source=err["source"])
        trace_id = str(payload.get("trace_id") or "")
        results: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for box in payload.get("data") or []:
            if len(results) >= max(1, int(n)): break
            if not isinstance(box, dict): continue
            not_confident = bool(box.get("not_confident"))
            for char in box.get("character") or []:
                if not isinstance(char, dict): continue
                work = str(char.get("work") or "").strip(); name = str(char.get("character") or "").strip()
                if not work and not name: continue
                key = (work, name)
                if key in seen: continue
                seen.add(key); title = " · ".join(b for b in (work, name) if b) or "AnimeTrace 角色识别"; bits = [b for b in (f"角色 {name}" if name else "", f"作品 {work}" if work else "", "低置信（建议人工复核）" if not_confident else "") if b]
                results.append({"title": title[:200], "url": _bgm_search_url(work or name), "snippet": " · ".join(bits)[:300], "source": spec.get("_name") or "animetrace", "score": rank_score(0.55 if not_confident else 0.8, len(results)), "metadata": {"work": work, "character": name, "not_confident": not_confident, "box": box.get("box"), "trace_id": trace_id}})
                if len(results) >= max(1, int(n)): break
        return results
    return _engine
_TRACEMOE_ENDPOINT = "https://api.trace.moe/search"
def _tracemoe_error(payload: str) -> dict[str, Any]:
    msg = ""
    try:
        obj = json.loads(payload)
    except (json.JSONDecodeError, ValueError):
        obj = None
    if isinstance(obj, dict): msg = str(obj.get("error") or "").strip()
    elif payload: msg = payload.strip()[:160]
    return {"error": msg or "请求失败", "source": "tracemoe"}
def _tracemoe_get(image_url: str, timeout: float, engine: str) -> str | None:
    try:
        from curl_cffi import requests as cr
    except ImportError:
        return None
    proxies = None
    try:
        from net_proxy import resolve_proxy
        p = resolve_proxy(_TRACEMOE_ENDPOINT, override=get_env("ARGO_TRACEMOE_PROXY"))
        if p: proxies = {"https": p}
    except Exception:
        proxies = None
    last: Exception | None = None
    for fp in ("chrome", "safari"):
        try:
            to = _clamp_for_budget(timeout, engine)
        except Exception as e:
            last = e; break
        try:
            resp = cr.get(_TRACEMOE_ENDPOINT, params={"url": image_url}, headers={"Accept": "application/json"}, timeout=to, impersonate=fp, proxies=proxies)
        except Exception as e:
            last = e; continue
        if resp.status_code == 200: return resp.text
        last = RuntimeError(f"HTTP {resp.status_code} · {resp.text[:120]}")
    return None
def _tracemoe_episode(item: dict[str, Any]) -> str:
    ep = item.get("episode")
    if ep is None: return ""
    if isinstance(ep, str) and "|" in ep: return f"第 {ep} 话"
    try:
        return f"第 {int(ep)} 话"
    except (TypeError, ValueError):
        return f"第 {ep} 话"
def _tracemoe_timestamp(seconds: float) -> str:
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    return f"{total // 60:02d}:{total % 60:02d}"
def _build_tracemoe_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20); min_sim = float(spec.get("min_similarity", 0.7) or 0.7)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip(); is_local = _local_image_path(q) is not None
        if not is_local and not _IMAGE_URL_RE.match(q): return _image_input_error("tracemoe", q)
        if is_local: return make_error_outcome("tracemoe", "trace.moe 只收公网图片 URL，不支持本地图片上传；" f"收到本地路径「{q}」", source="tracemoe")
        raw = _tracemoe_get(q, float(_timeout or timeout), spec.get("_name", ""))
        if raw is None: return []
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return []
        if not isinstance(payload, dict): return []
        if payload.get("error"): err = _tracemoe_error(raw); return make_error_outcome(err["source"], err["error"], source=err["source"])
        results: list[dict[str, Any]] = []
        seen: set[int] = set()
        for item in payload.get("result") or []:
            if len(results) >= max(1, int(n)): break
            if not isinstance(item, dict): continue
            anilist_id = item.get("anilist")
            if isinstance(anilist_id, int) and anilist_id in seen: continue
            if isinstance(anilist_id, int): seen.add(anilist_id)
            try:
                sim = float(item.get("similarity") or 0)
            except (TypeError, ValueError):
                sim = 0.0
            if sim < min_sim: continue
            filename = str(item.get("filename") or "").strip(); episode = _tracemoe_episode(item); at = _tracemoe_timestamp(item.get("at")); thumb = str(item.get("image") or "").strip(); video = str(item.get("video") or "").strip()
            bits = [b for b in (f"相似度 {sim * 100:.1f}%" if sim > 0 else "", f"作品 {anilist_id}" if anilist_id else "", episode, f"时间点 {at}" if at else "", f"文件 {filename[:80]}" if filename else "") if b]
            title = filename[:200] or f"trace.moe 匹配 {anilist_id}"
            url = f"https://anilist.co/anime/{anilist_id}" if anilist_id else video or thumb
            if not url: continue
            results.append({"title": title, "url": url, "snippet": " · ".join(bits)[:300], "source": spec.get("_name") or "tracemoe", "score": rank_score(min(sim, 1.0) if sim > 0 else 0.6, len(results)), "metadata": {"similarity": sim, "anilist_id": anilist_id, "filename": filename, "episode": item.get("episode"), "at": item.get("at"), "video": video, "image": thumb, "quota": payload.get("quota"), "quota_used": payload.get("quotaUsed")}, **({"image_url": thumb} if thumb else {})})
        return results
    return _engine
