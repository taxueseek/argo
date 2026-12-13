#!/usr/bin/env python3
"""fetch_v3.py — 抓取降级链（零外部依赖，纯 stdlib + 系统 Chrome）"""
from __future__ import annotations
import atexit
import json
import os
import re
import signal
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import fetch_render_tinyfish as _render_tinyfish
import fetch_crawl4ai as _fetch_crawl4ai
import fetch_jina as _fetch_jina
import fetch_lane_planner as _lane_planner
import engine_states
from except_sets import IO_BENIGN, OPT_IMPORT, SHAPE_BENIGN  # 收窄词汇表（2026-11-13 裸吞收口）
try:
    from charset_decode import decode_response_body as _decode_charset
except ImportError:
    def _decode_charset(raw: bytes, _ct: str) -> str:
        return raw.decode("utf-8", errors="replace")
from clock_bridge import clock  # 统一时钟（测试=虚拟；生产=monotonic）
import fetch_quality as _quality
import argo_paths as _paths
from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
from engine_env import env_flag, get_env  # env_flag 判开关；get_env 读密钥（os.environ 优先，env 文件热读保底）
from fetch_cli_output import print_result
from fetch_jsrun import _jsrun_challenge_fetch, _jsrun_enabled  # js-run 轻量车道（拆出独立模块）
_SKIP_TAGS = {"script", "style", "nav", "header", "footer", "aside", "noscript", "iframe"}

class ContentExtractor(HTMLParser):
    """从 HTML 提取正文文本（基于文本密度排序）。"""
    def __init__(self):
        super().__init__(); self._in_skip = 0
        self._blocks: list[tuple[float, str]] = []
        self._current: list[str] = []
        self.title = ""; self._in_title = False
    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._in_skip += 1
        if tag == "title":
            self._in_title = True
    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self._in_skip = max(0, self._in_skip - 1)
        if tag == "title":
            self._in_title = False
        if tag in ("p", "div", "article", "section", "li", "h1", "h2", "h3", "h4", "td", "blockquote"):
            text = "".join(self._current).strip()
            if len(text) > 20:
                density = len(text.replace(" ", "")) / max(len(text), 1); self._blocks.append((density, text))
            self._current = []
    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._in_skip == 0:
            self._current.append(data)

def _cut(text: str, limit: int) -> str:
    """按上限裁剪；limit <= 0 表示不限量（取全文）。"""
    if not text:
        return text
    return text[:limit] if limit and limit > 0 else text

def extract_content(html: str, max_chars: int = 8000) -> tuple[str, str]:
    """从 HTML 提取正文和标题。"""
    try:
        from readability_extract import extract_readability
        content, title = extract_readability(html, max_chars=max_chars)
        if content.strip():
            return _cut(content, max_chars), title.strip()
    except OPT_IMPORT + SHAPE_BENIGN:
        pass
    ext = ContentExtractor()
    try:
        ext.feed(html)
    except SHAPE_BENIGN:
        pass
    ext._blocks.sort(key=lambda x: x[0], reverse=True)
    content = "\n\n".join(text for _, text in ext._blocks[:10])
    return _cut(content, max_chars), ext.title.strip()
_CF_STRONG = re.compile(
    r"checking your browser|cf-browser-verification|cf_chl_opt|ray id|"
    r"challenge-platform|please verify you are a human",
    re.IGNORECASE,
)
_CF_WEAK = re.compile(r"cloudflare", re.IGNORECASE)
_CF_SCAN_CHARS = 32_768
_CF_MARKERS = re.compile(
    r"checking your browser|cf-browser-verification|cf_chl_opt|ray id|"
    r"challenge-platform|please verify you are a human|cloudflare",
    re.IGNORECASE,
)
_JS_MARKERS = re.compile(
    r"enable javascript|javascript is required|javascript to run this app|"
    r"you need to enable javascript|requires javascript",
    re.IGNORECASE,
)
_EMPTY_SHELL = re.compile(
    r"^[\s\n]*<html[^>]*>[\s\n]*<head>.*?</head>[\s\n]*<body>[\s\n]*</body>[\s\n]*</html>[\s\n]*$",
    re.IGNORECASE | re.DOTALL,
)
_MARKDOWN_METHODS = engine_states.MARKDOWN_FETCH_METHODS  # 词表真源见 engine_states

def _needs_browser(result: dict) -> bool:
    """判断是否需要升级到浏览器抓取。"""
    if not result.get("success"):
        return True
    content = result.get("content", "")
    import re as _re
    if not content or len(_re.sub(r'\s+', '', content)) < 100:
        return True
    if result.get("fetch_method") in _MARKDOWN_METHODS:
        return bool(_CF_STRONG.search(content))
    html = result.get("html", "")
    if html and _EMPTY_SHELL.search(html):
        return True
    window = (html or content)[:_CF_SCAN_CHARS]
    if _CF_MARKERS.search(window) or _CF_STRONG.search(content):
        return True
    if len(content) < 300 and _JS_MARKERS.search(html):
        return True
    return False

def _impersonate_enabled() -> bool:
    """TLS 指纹伪造层开关：ARGO_FETCH_IMPERSONATE=0 关闭，默认开启。"""
    return env_flag("ARGO_FETCH_IMPERSONATE")
_MD_SKIP_EXTS = {".html", ".htm", ".php", ".jsp", ".asp", ".aspx", ".shtml",
                 ".pdf", ".xml", ".json", ".png", ".jpg", ".jpeg", ".gif",
                 ".webp", ".svg", ".css", ".js", ".zip", ".gz", ".mp4", ".mp3"}
_MD_MIN_CHARS = 200  # 长度地板：低于此视为占位页/跳转页
_ACCEPT_NEGOTIATE = "text/markdown, text/html;q=0.8, */*;q=0.5"
_MD_DOC_MARKERS = re.compile(r"<\s*(!doctype|html[\s>]|head[\s>]|body[\s>])",
                             re.IGNORECASE)
_MD_ERROR_PAGE = re.compile(
    r"^\s*(?:#+\s*)?(?:404|403|500|502|not\s+found|redirecting|access\s+denied|"
    r"just\s+a\s+moment|please\s+verify\s+you\s+are\s+a\s+human)\b",
    re.IGNORECASE)

def _md_variant_enabled() -> bool:
    """.md 变体探测开关：ARGO_FETCH_MD_VARIANT=0 关闭，默认开启。"""
    return env_flag("ARGO_FETCH_MD_VARIANT")

def _negotiate_enabled() -> bool:
    """内容协商开关：ARGO_FETCH_MD_NEGOTIATE=0 关闭，默认开启。"""
    return env_flag("ARGO_FETCH_MD_NEGOTIATE")

def _is_markdown_ctype(ctype: str) -> bool:
    """Content-Type 是否可能承载 Markdown。"""
    ctype = (ctype or "").lower(); return "markdown" in ctype or ctype.startswith("text/plain")

def _looks_like_html_document(text: str) -> bool:
    """判断正文是否是一份 HTML 文档（而非内嵌片段的正经 Markdown）。"""
    return bool(_MD_DOC_MARKERS.search(text[:4096]))

def _looks_like_markdown(text: str) -> bool:
    """嗅探响应体是否为可用 Markdown 正文（排除伪装成 .md 的 HTML 壳）。"""
    if not text or len(text.strip()) < 120:
        return False
    if _looks_like_html_document(text):
        return False
    return True

def _tinyfish_enabled() -> bool:
    """tinyfish 免费渲染层开关（直连 api.fetch.tinyfish.ai，需 TINYFISH_API_KEY）："""
    return _render_tinyfish.enabled()

def _crawl4ai_enabled() -> bool:
    """Crawl4AI 云渲染层开关（api.crawl4ai.com，需 CRAWL4AI_API_KEY）："""
    return _fetch_crawl4ai.enabled()

def _md_variant_url(url: str) -> str | None:
    """返回可探测的 .md 变体 URL；不适合探测时返回 None。"""
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    path = parsed.path or "/"; ext = os.path.splitext(path)[1].lower()
    if ext or parsed.query or path in ("", "/"):
        return None
    return url.rstrip("/") + ".md"

def _llms_txt_url(url: str) -> str | None:
    """返回站点根 /llms.txt 候选；仅对站点根路径（文档站门户形态）探测。"""
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.path not in ("", "/") or parsed.query:
        return None
    return f"{parsed.scheme}://{parsed.netloc}/llms.txt"
_BANNED_AI_VARIANTS = frozenset({"llms-full.txt"})

def _is_banned_ai_variant(url: str) -> bool:
    """候选 URL 是否指向禁用的 AI 变体（按路径末段判，防查询串伪装）。"""
    try:
        path = urlparse(url).path
    except Exception:
        return False
    return path.rstrip("/").rsplit("/", 1)[-1] in _BANNED_AI_VARIANTS

def _ai_variant_candidates(url: str) -> list[tuple[str, str]]:
    """第零级探测候选清单（按优先序）：页面 .md 直出 → 站点根 llms.txt。"""
    out: list[tuple[str, str]] = []
    md = _md_variant_url(url)
    if md:
        out.append((md, engine_states.FETCH_MD_VARIANT))
    llms = _llms_txt_url(url)
    if llms:
        out.append((llms, engine_states.FETCH_LLMS_TXT))
    return [(u, k) for u, k in out if not _is_banned_ai_variant(u)]

def _negotiated_markdown(resp: dict) -> str | None:
    """从一次普通 GET 的响应里取出经校验的 Markdown 正文；不适用返回 None。"""
    if resp.get("status") != 200 or not resp.get("text"):
        return None
    ctype = ""
    for k, v in (resp.get("headers") or {}).items():
        if str(k).lower() == "content-type":
            ctype = str(v); break
    if not _is_markdown_ctype(ctype):
        return None
    text = resp["text"]
    if len(text.strip()) < _MD_MIN_CHARS:
        return None
    if _looks_like_html_document(text):
        return None
    if _MD_ERROR_PAGE.match(text.lstrip()):
        return None
    return text

def _markdown_title(content: str) -> str:
    """从 Markdown 正文取标题：先认 frontmatter 的 title，再认首行 H1。"""
    m = re.search(r"^title:\s*(.+)$", content[:2000], re.MULTILINE)
    if m:
        return m.group(1).strip().strip("\"'")[:200]
    body = re.sub(r"\A---\n.*?\n---\n", "", content, count=1, flags=re.DOTALL)
    m = re.match(r"\s*#\s+(.+?)\s*$", body, re.MULTILINE)
    return m.group(1)[:200] if m else ""

def _markdown_result(url: str, text: str, max_chars: int, method: str,
                     final_url: str = "") -> dict:
    """用已就绪的 Markdown 直接构建结果。"""
    content = _cut(text, max_chars); title = _markdown_title(text)
    result = {
        "url": url,
        "content": content,
        "html": "",
        "title": title,
        "length": len(content),
        "success": True,
        "error": None,
        "fetch_method": method,
    }
    _archive_truncated(url, text, content, "text", result, primary=True)
    if final_url and final_url.rstrip("/") != url.rstrip("/"):
        result["final_url"] = final_url
    return result

def _md_variant_wanted(result: dict) -> bool:
    """主请求结果是否还值得回探 AI 友好变体。"""
    if not result.get("success"):
        return True
    return result.get("fetch_method") not in _MARKDOWN_METHODS

def _md_variant_fetch(url: str, max_chars: int = 8000,
                      timeout: float = 8.0) -> dict | None:
    """探测 AI 友好变体（{url}.md 直出 / 站点根 llms.txt）。命中返回结果，未命中 None。"""
    candidates = _ai_variant_candidates(url)
    if not candidates:
        return None
    for probe_url, kind in candidates:
        try:
            from http_client import HttpClient
            client = HttpClient(timeout=min(timeout, 5.0), max_retries=0,
                                jitter=False)
            resp = client.get(probe_url, extra_headers={
                "User-Agent": "argo-fetch-v3/1.0 (+local-research; md-variant)",
                "Accept": "text/markdown, text/plain;q=0.9, */*;q=0.8",
            })
        except OPT_IMPORT + IO_BENIGN:
            continue
        if resp.get("status", 0) != 200 or not resp.get("text"):
            continue
        headers = resp.get("headers") or {}; ctype = ""
        for k, v in headers.items():
            if str(k).lower() == "content-type":
                ctype = str(v).lower(); break
        if "html" in ctype:
            continue
        text = resp["text"]
        if not _looks_like_markdown(text):
            continue
        return _markdown_result(url, text, max_chars, kind)
    return None
_MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
              "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
              "Mobile/15E148 Safari/604.1")

def _mobile_branch_enabled() -> bool:
    """移动端 UA 分支开关：ARGO_FETCH_MOBILE=0 关闭，默认开启。"""
    return env_flag("ARGO_FETCH_MOBILE")
_MOBILE_FIRST_HOSTS = ("douyin.com", "iesdouyin.com")

def _mobile_first_host(url: str) -> bool:
    """URL 是否命中「移动优先」主机清单。"""
    extra = [h.strip().lower() for h in os.environ.get(
        "ARGO_MOBILE_FIRST_HOSTS", "").split(",") if h.strip()]
    host = (urlparse(url).hostname or "").lower()
    for marker in list(_MOBILE_FIRST_HOSTS) + extra:
        if host == marker or host.endswith("." + marker):
            return True
    return False
_IDENTITY_TTL = 86400
_identity_lock = threading.Lock()

def _identity_path() -> str:
    """身份记忆文件路径：模块属性（测试 monkeypatch 的真名）优先，否则按当前 env 解析。"""
    patched = globals().get("_IDENTITY_PATH")
    if patched is not None:
        return patched
    return os.environ.get("ARGO_IDENTITY_MEMORY", str(_paths.state_path("fetch-identity.json")))

def __getattr__(name: str):
    """`_IDENTITY_PATH` 每次访问按当前 ARGO_IDENTITY_MEMORY 解析（PEP 562）。"""
    if name == "_IDENTITY_PATH":
        return _identity_path()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
_identity_mem: dict[str, float] = {}
_identity_loaded = False
_identity_dirty = False
_identity_last_flush = 0.0
_IDENTITY_FLUSH_INTERVAL = 30.0
_identity_atexit_registered = False

def _identity_load_locked() -> None:
    global _identity_loaded, _identity_mem
    if _identity_loaded:
        return
    _identity_loaded = True
    try:
        raw = json.loads(Path(_identity_path()).read_text(encoding="utf-8")); now = time.time()
        _identity_mem = {str(h): float(t) for h, t in raw.items() if isinstance(t, (int, float)) and float(t) > now}
    except Exception:
        _identity_mem = {}

def _identity_flush() -> None:
    global _identity_dirty, _identity_last_flush
    with _identity_lock:
        if not _identity_dirty:
            return
        snap, p = dict(_identity_mem), Path(_identity_path()); _identity_dirty, _identity_last_flush = False, time.monotonic()
    try:
        now = time.time()
        with _paths.file_lock(p):
            raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            merged = {str(h): float(t) for h, t in raw.items() if isinstance(t, (int, float)) and float(t) > now} if isinstance(raw, dict) else {}
            merged.update({h: exp for h, exp in snap.items() if exp > max(now, merged.get(h, 0.0))})
            _paths.atomic_write_json(p, merged, indent=None)
    except (*IO_BENIGN, ValueError):
        pass

def _identity_remember_mobile(host: str) -> None:
    """记录「该 host 移动端身份成功过」；生产统一落盘到 fetch_lane_planner，测试 patch 路径时保持兼容。"""
    global _identity_dirty, _identity_atexit_registered
    if not host:
        return
    _lane_planner.remember_lane(host, "mobile")
    with _identity_lock:
        _identity_load_locked()
        if len(_identity_mem) >= 512:
            _identity_mem.pop(next(iter(_identity_mem)), None)
        _identity_mem[host] = time.time() + _IDENTITY_TTL; _identity_dirty = True
        if not _identity_atexit_registered:
            atexit.register(_identity_flush); _identity_atexit_registered = True
        need_flush = (
            (globals().get("_IDENTITY_PATH") is not None or bool(os.environ.get("ARGO_IDENTITY_MEMORY")))
            and (_identity_last_flush == 0.0 or (time.monotonic() - _identity_last_flush) >= _IDENTITY_FLUSH_INTERVAL)
        )
    if need_flush:
        _identity_flush()

def _identity_is_mobile(host: str) -> bool:
    """该 host 近 24h/7d 内移动身份是否成功过（兼容 _identity_mem 与统一车道记忆）。"""
    if not host:
        return False
    with _identity_lock:
        _identity_load_locked()
        if _identity_mem.get(host, 0) > time.time():
            return True
    return _lane_planner.best_lane(host) == "mobile"

def _mobile_http_fetch(url: str, max_chars: int = 8000,
                       timeout: float = 8.0) -> dict:
    """移动端 UA 抓取：客户端形态分流型站点对真机 UA 返回 SSR 数据。"""
    try:
        from url_safety import check_url
        ok, reason = check_url(url)
        if not ok:
            return _make_result(url, "", 0, engine_states.FETCH_HTTP_MOBILE, ok=False,
                                error=f"URL 被 SSRF 防护拦截: {reason}")
    except ImportError:
        pass
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=min(timeout, 5.0), max_retries=1,
                            jitter=False)
        resp = client.get(url, extra_headers={"User-Agent": _MOBILE_UA})
    except ImportError:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": _MOBILE_UA})
        try:
            with open_url(req, timeout=timeout) as r:
                return _make_result(url, _decode_charset(r.read(), r.headers.get("Content-Type", "")),
                                    max_chars, "http_mobile")
        except Exception as e:
            return _make_result(url, "", 0, engine_states.FETCH_HTTP_MOBILE, ok=False,
                                error=str(e)[:100])
    if resp.get("status", 0) >= 400:
        result = _make_result(url, "", 0, engine_states.FETCH_HTTP_MOBILE, ok=False,
                              error=f"HTTP {resp.get('status')}")
        _mark_stop_signal(result, resp); return result
    if not resp.get("text"):
        return _make_result(url, "", 0, engine_states.FETCH_HTTP_MOBILE, ok=False,
                            error="empty response")
    result = _make_result(url, resp["text"], max_chars, engine_states.FETCH_HTTP_MOBILE); _mark_stop_signal(result, resp); return result

def _mark_stop_signal(result: dict, resp: dict) -> dict:
    """把 429/503 明确停止信号记录到结果，供主链检查使用。"""
    status = resp.get("status", 0); result["status"] = status
    if status in (429, 503):
        result["stop_signal"] = True
    return result

def _http_fetch(url: str, max_chars: int = 8000, timeout: float = 8.0,
                allow_markdown: bool = True) -> dict:
    """使用 http_client（UA 轮换 + Cookie 积累）抓取。"""
    try:
        from url_safety import check_url
        ok, reason = check_url(url)
        if not ok:
            return _make_result(url, "", 0, engine_states.FETCH_HTTP, ok=False,
                                error=f"URL 被 SSRF 防护拦截: {reason}")
    except ImportError:
        pass
    negotiate = allow_markdown and _negotiate_enabled()
    extra = {"Accept": _ACCEPT_NEGOTIATE} if negotiate else None
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=timeout, max_retries=1, jitter=False); resp = client.get(url, extra_headers=extra)
    except ImportError:
        import urllib.request
        req = urllib.request.Request(url, headers={
            "User-Agent": "argo-fetch-v3/1.0 (+local-research)",
        })
        try:
            with open_url(req, timeout=timeout) as r:
                return _make_result(url, _decode_charset(r.read(), r.headers.get("Content-Type", "")),
                                    max_chars, engine_states.FETCH_HTTP)
        except Exception as e:
            return _make_result(url, "", 0, engine_states.FETCH_HTTP, ok=False, error=str(e)[:100])
    if resp.get("status", 0) >= 400:
        result = _make_result(url, "", 0, engine_states.FETCH_HTTP, ok=False,
                              error=f"HTTP {resp.get('status')}")
        _mark_stop_signal(result, resp); return result
    if not resp.get("text"):
        return _make_result(url, "", 0, engine_states.FETCH_HTTP, ok=False, error="empty response")
    if negotiate:
        text = _negotiated_markdown(resp)
        if text is not None:
            return _markdown_result(url, text, max_chars, "http_md",
                                    final_url=resp.get("url", ""))
    return _make_result(url, resp["text"], max_chars, engine_states.FETCH_HTTP)

def _tls_spoof_fetch(url: str, max_chars: int = 8000, timeout: float = 8.0) -> dict:
    """TLS 指纹伪造层：curl_cffi impersonate 多指纹轮换抓取。"""
    try:
        from url_safety import check_url
        ok, reason = check_url(url)
        if not ok:
            return _make_result(url, "", 0, engine_states.FETCH_TLS_SPOOF, ok=False,
                                error=f"URL 被 SSRF 防护拦截: {reason}")
    except ImportError:
        pass
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=timeout, max_retries=1, jitter=False); resp = client.get_impersonated(url, timeout=timeout)
    except ImportError:
        return _make_result(url, "", 0, engine_states.FETCH_TLS_SPOOF, ok=False,
                            error="http_client not available")
    if resp.get("status", 0) >= 400:
        result = _make_result(url, "", 0, engine_states.FETCH_TLS_SPOOF, ok=False,
                              error=f"HTTP {resp.get('status')}")
        _mark_stop_signal(result, resp); return result
    if not resp.get("text"):
        return _make_result(url, "", 0, engine_states.FETCH_TLS_SPOOF, ok=False,
                            error=resp.get("error", "empty response"))
    result = _make_result(url, resp["text"], max_chars, engine_states.FETCH_TLS_SPOOF); result["impersonate"] = resp.get("impersonate", ""); return result

def _wayback_fetch(url: str, max_chars: int = 8000, timeout: float = 12.0) -> dict:
    """Wayback Machine 快照回退：CDX API 查最新快照 → 抓取。"""
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=timeout, max_retries=1, jitter=False)
        cdx_url = (
            "https://web.archive.org/cdx/search/cdx"
            f"?url={urllib.parse.quote(url, safe='')}"
            "&output=json&limit=1&sort=reverse"
        )
        resp = client.get(cdx_url)
        if not resp.get("text"):
            return _make_result(url, "", 0, "wayback", ok=False,
                                error="wayback cdx empty")
        data = json.loads(resp["text"])
        if not data or len(data) < 2:
            return _make_result(url, "", 0, "wayback", ok=False,
                                error="wayback no snapshot")
        timestamp = data[1][1]
        snapshot_url = f"https://web.archive.org/web/{timestamp}/{url}"
        snap = client.get(snapshot_url)
        if not snap.get("text"):
            return _make_result(url, "", 0, "wayback", ok=False,
                                error="wayback snapshot empty")
        result = _make_result(url, snap["text"], max_chars, "wayback"); result["snapshot_url"] = snapshot_url; result["snapshot_ts"] = timestamp; return result
    except Exception as e:
        return _make_result(url, "", 0, "wayback", ok=False,
                            error=f"wayback error: {str(e)[:100]}")

def _archive_truncated(url: str, text: str, delivered: str, kind: str,
                       extra: dict, primary: bool = False) -> None:
    """内容被裁时把完整版存进全文存档，并就地补上可回读的字段。"""
    cut = bool(text) and len(text) > len(delivered)
    if primary:
        extra["full_length"] = len(text); extra["truncated"] = cut
    else:
        extra[f"{kind}_truncated"] = cut
    if not (cut or (primary and kind == "text" and text and len(text) > 2000)):
        return
    try:
        from fulltext_store import save as _save_fulltext
        path = _save_fulltext(url, text, kind)
        if path:
            extra[f"full_{kind}_path"] = path
            if primary:
                extra["full_text_path"] = path
    except OPT_IMPORT + IO_BENIGN:
        pass

def _make_result(url: str, html: str, max_chars: int,
                 method: str, ok: bool = True, error: str | None = None,
                 title: str = "") -> dict:
    """构建统一输出格式。"""
    full_content, extracted_title = (
        extract_content(html, 0) if ok and html else ("", ""))
    if not title:
        title = extracted_title
    content = _cut(full_content, max_chars)
    extra: dict = {}
    _archive_truncated(url, full_content, content, "text", extra, primary=True); full_html = html or ""; delivered_html = _cut(full_html, max_chars * 2)
    if full_html:
        _archive_truncated(url, full_html, delivered_html, "html", extra)
    result = {
        "url": url,
        "content": content,
        "html": delivered_html,
        "title": title,
        "length": len(content),
        "success": ok,
        "error": error,
        "fetch_method": method,
    }
    if ok and html:
        try:
            from article_meta import extract_article_meta
            result.update(extract_article_meta(html, url))
        except OPT_IMPORT + SHAPE_BENIGN:
            pass
    result.update(extra); return result
_JINA_PRIVATE_HOST = re.compile(
    r"^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|0\.)")

def _is_public_host(host: str) -> bool:
    """第三方代理（r.jina.ai / Parallel）只接公网 URL。"""
    if not host:
        return False
    if host == "localhost" or host.endswith((".local", ".internal", ".lan")):
        return False
    if _JINA_PRIVATE_HOST.match(host):
        return False
    if host.replace(".", "").isdigit() or ":" in host:
        return False
    return "." in host
_PARALLEL_MCP_URL = "https://search.parallel.ai/mcp"

def _parallel_mcp_enabled() -> bool:
    return env_flag("ARGO_FETCH_PARALLEL")

def _parallel_session_id() -> str:
    """免费层限流按 session_id 关联：一次生成、持久复用（官方建议）。"""
    try:
        from argo_paths import state_path
        p = state_path("parallel_session_id.txt")
        if p.exists() and p.read_text(encoding="utf-8").strip():
            return p.read_text(encoding="utf-8").strip()
        sid = uuid.uuid4().hex; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(sid, encoding="utf-8"); return sid
    except Exception:
        return uuid.uuid4().hex

def _parallel_mcp_fetch(url: str, max_chars: int = 8000,
                        timeout: float = 25.0) -> dict:
    """Parallel 免费 MCP web_fetch（keyless，full_content markdown）。"""
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "web_fetch", "arguments": {
                "urls": [url],
                "objective": "Extract the main page content",
                "full_content": True,
                "session_id": _parallel_session_id(),
            }}}
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=min(timeout, 25.0), max_retries=0,
                            jitter=False)
        resp = client.post(_PARALLEL_MCP_URL, body=body, extra_headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        })
    except Exception as e:
        return {"url": url, "title": "", "content": "", "html": "", "length": 0,
                "success": False, "error": f"parallel_mcp: {e}",
                "fetch_method": engine_states.FETCH_PARALLEL_MCP}
    if resp.get("status", 0) != 200 or not resp.get("text"):
        return {"url": url, "title": "", "content": "", "html": "", "length": 0,
                "success": False, "error": f"parallel_mcp: HTTP {resp.get('status')}",
                "fetch_method": engine_states.FETCH_PARALLEL_MCP}
    try:
        data = json.loads(resp["text"])
    except (ValueError, TypeError):
        return {"url": url, "title": "", "content": "", "html": "", "length": 0,
                "success": False, "error": "parallel_mcp: 响应非 JSON",
                "fetch_method": engine_states.FETCH_PARALLEL_MCP}
    r = data.get("result") or {}; mcp_err = None
    if r.get("isError"):
        blk = (r.get("content") or [{}])
        mcp_err = (blk[0].get("text", "")[:200] if isinstance(blk[0], dict)
                   else str(blk[0])[:200])
    elif isinstance(data.get("error"), dict):
        mcp_err = str(data["error"].get("message") or data["error"])[:200]
    inner: dict = {}
    for block in (r.get("content") or []):
        text = block.get("text", "") if isinstance(block, dict) else str(block)
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict) and parsed.get("results"):
            inner = parsed; break
    items = inner.get("results") or []
    if not items:
        return {"url": url, "title": "", "content": "", "html": "", "length": 0,
                "success": False,
                "error": f"parallel_mcp: {mcp_err or '上游无结果'}",
                "fetch_method": engine_states.FETCH_PARALLEL_MCP}
    item = items[0]
    raw = str(item.get("full_content") or "") or "\n\n".join(
        str(e) for e in (item.get("excerpts") or []))
    from fulltext_store import finalize_delivery
    result = _make_result(url, "", max_chars, engine_states.FETCH_PARALLEL_MCP); result["content"] = raw
    finalize_delivery(url, result, max_chars)["title"] = str(item.get("title") or "")[:200]
    if mcp_err:
        result["parallel_mcp_note"] = mcp_err
    return result

def _tinyfish_fetch(url: str, max_chars: int = 8000, timeout: float = 8.0) -> dict:
    """委托给 fetch_render_tinyfish.fetch（渲染层已拆为独立模块）。"""
    return _render_tinyfish.fetch(url, max_chars=max_chars, timeout=timeout)

def _crawl4ai_fetch(url: str, max_chars: int = 8000, timeout: float = 8.0) -> dict:
    """委托给 fetch_crawl4ai.fetch（云渲染层，第二级B）。"""
    return _fetch_crawl4ai.fetch(url, max_chars=max_chars, timeout=timeout)
from fetch_browser import browser_fetch as _browser_fetch

def _assess_quality(result: dict) -> dict:
    """计算内容质量信号（委托 fetch_quality.assess）。"""
    return _quality.assess(result)
_detect_page_type = _quality._detect_page_type
_compute_quality = _quality._compute_quality
_classify_domain = _quality._classify_domain
_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
                  "0123456789-._~")
_DEFAULT_PORTS = {"http": "80", "https": "443", "ftp": "21", "ws": "80", "wss": "443"}
_PCT_RE = re.compile(r"%([0-9A-Fa-f]{2})")

def _remove_dot_segments(path: str) -> str:
    """RFC 3986 §6.2.2.3：移除 . 与 .. 路径段（纯语法，不触碰语义）。"""
    if not path:
        return path
    out: list[str] = []
    for seg in path.split("/"):
        if seg == ".":
            continue
        if seg == "..":
            if out and out[-1] not in ("", ".."):
                out.pop()
            continue
        out.append(seg)
    joined = "/".join(out)
    if path.endswith("/") and not joined.endswith("/"):
        joined += "/"
    if path.startswith("/") and not joined.startswith("/"):
        joined = "/" + joined
    return joined

def normalize_url(url: str) -> str:
    """RFC 3986 §6.2.2 / §6.2.3 语法型与协议型规范化。"""
    try:
        parsed = urllib.parse.urlsplit(url)
    except Exception:
        return url
    if not parsed.scheme or not parsed.netloc:
        return url
    scheme = parsed.scheme.lower(); netloc = parsed.netloc; userinfo, _, hostport = netloc.rpartition("@")
    host, sep, port = hostport.partition(":")
    host = host.lower()
    if port and port == _DEFAULT_PORTS.get(scheme):
        port = ""
    netloc = (userinfo + "@" if userinfo else "") + host + (sep + port if port else "")
    def _fix_pct(m: re.Match) -> str:
        ch = chr(int(m.group(1), 16)); return ch if ch in _UNRESERVED else "%" + m.group(1).upper()
    path = _PCT_RE.sub(_fix_pct, parsed.path); path = _remove_dot_segments(path) or "/"
    if not path.startswith("/"):
        path = "/" + path
    return urllib.parse.urlunsplit(
        (scheme, netloc, path, parsed.query, parsed.fragment))

def _optimize_url(url: str) -> str:
    """URL 优化：Reddit 重写、追踪参数清理等。"""
    try:
        from url_optimize import optimize_url
        return optimize_url(url)
    except ImportError:
        return url

def _cache_content_too_short(hit: dict, max_chars: int) -> bool:
    """缓存正文是否因写入时 max_chars 更小而不够本次使用。"""
    if max_chars is None:
        return False
    if max_chars <= 0:
        return True
    content = hit.get("content") or ""; cached_max = hit.get("_max_chars")
    if cached_max is None:
        return max_chars > len(content)
    try:
        return max_chars > int(cached_max)
    except (TypeError, ValueError):
        return max_chars > len(content)

def _strip_html_unless_needed(result: dict, need_html: bool) -> dict:
    """模型/CLI 默认只要正文。html 只在调用方声明 need_html（extract/crawl）时保留。"""
    if not need_html and isinstance(result, dict):
        result.pop("html", None)
    return result

def fetch_v3(url: str, max_chars: int = 8000, timeout: float = 8.0,
             use_browser_fallback: bool = True,
             actions: list[dict] | None = None,
             force_browser: bool = False,
             skip_cache: bool = False,
             need_html: bool = False,
             deadline_s: float | None = None,
             answer_offset: int | None = None) -> dict:
    """多级抓取降级链主函数（逐级升级，受全局 deadline 约束）。"""
    try:
        from url_safety import check_url
        ok, reason = check_url(url)
        if not ok:
            return _strip_html_unless_needed({
                "url": url, "title": "", "content": "",
                "html": "", "length": 0, "success": False,
                "error": f"URL 被 SSRF 防护拦截: {reason}",
                "fetch_method": engine_states.FETCH_BLOCKED,
            }, need_html)
    except ImportError:
        pass
    from zhihu_answer_fetch import fetch_answer, match_answer
    if answer_offset is not None or (not need_html and not actions and match_answer(url)):
        if deadline_s is None:
            try:
                deadline_s = float(os.environ.get("ARGO_FETCH_DEADLINE_S", "60") or 60)
            except ValueError:
                deadline_s = 60.0
        return fetch_answer(url, offset=answer_offset, max_chars=max_chars, timeout=timeout,
                            deadline_s=deadline_s, browser=force_browser or use_browser_fallback)
    url = _optimize_url(url)
    if not need_html and not actions and not force_browser:
        try:
            from video_fetch import fetch_video
            _video = fetch_video(url, max_chars=max_chars, timeout=timeout)
        except Exception:
            _video = None
        if _video is not None:
            _declared_ok = _video.get("content_ok")
            try:
                _video = _assess_quality(_video)
            except SHAPE_BENIGN:
                pass
            _video["content_ok"] = bool(_declared_ok); _video["page_type"] = "video"; _video["source_type"] = "video"; _video["cached"] = False; return _strip_html_unless_needed(_video, need_html)
    if not need_html and not actions and not force_browser:
        from fetch_dispatch import dispatch_specialized_fetch
        _spec = dispatch_specialized_fetch(url, max_chars=max_chars, timeout=timeout)
        if _spec is not None:
            if _spec.get("success"):
                try:
                    _spec = _assess_quality(_spec)
                except SHAPE_BENIGN:
                    pass
            _spec["cached"] = False; return _strip_html_unless_needed(_spec, need_html)
    auth_profile = None
    try:
        from browser_auth import auth_profile_for_fetch
        auth_profile = auth_profile_for_fetch(url, allow_browser_lane=use_browser_fallback)
    except Exception:
        auth_profile = None
    if auth_profile:
        force_browser = True; skip_cache = True
    if actions:
        force_browser = True; skip_cache = True
    if need_html:
        skip_cache = True
    if max_chars is not None and max_chars <= 0:
        skip_cache = True
    if not skip_cache and not force_browser:
        try:
            from cache import get_shared_cache
            hit = get_shared_cache().get_fetch(url)
            if hit and hit.get("success") and not _cache_content_too_short(hit, max_chars):
                out = {k: v for k, v in hit.items() if not str(k).startswith("_")}
                content = out.get("content") or ""
                if max_chars and max_chars > 0 and len(content) > max_chars:
                    out["content"] = _cut(content, max_chars); out["length"] = len(out["content"])
                try:
                    _v = (_quality.QUALITY_FORMULA_VERSION
                          if hasattr(_quality, "QUALITY_FORMULA_VERSION") else 0)
                    if (out.get("quality_breakdown") or {}).get("version") != _v:
                        out = _quality.assess(out); out["quality_basis"] = "rescored"
                except SHAPE_BENIGN:
                    pass
                out["cached"] = True; out["cache_level"] = hit.get("_cache_level", engine_states.CACHE_LEVEL_UNKNOWN); out["url"] = url; return _strip_html_unless_needed(out, need_html)
        except Exception:
            pass
    try:
        from robots_guard import robots_blocked
        if robots_blocked(url, timeout=min(timeout, 5.0)):
            result = _make_result(url, "", 0, engine_states.FETCH_ROBOTS_BLOCKED, ok=False,
                                  error="robots.txt 禁止抓取")
            result = _assess_quality(result); result["cached"] = False; return _strip_html_unless_needed(result, need_html)
    except ImportError:
        pass
    if not force_browser:
        try:
            from x_article_fetch import is_x_article_url, fetch_x_article
            if is_x_article_url(url):
                result = fetch_x_article(url, max_chars=max_chars, timeout=timeout)
                if result and result.get("success"):
                    result["cached"] = False; return _strip_html_unless_needed(result, need_html)
        except ImportError:
            pass
    if force_browser:
        result = _browser_fetch(url, max_chars, timeout=15.0, actions=actions,
                                auth_profile=auth_profile)
    else:
        if deadline_s is None:
            try:
                deadline_s = float(os.environ.get("ARGO_FETCH_DEADLINE_S", "60") or 60)
            except ValueError:
                deadline_s = 60.0
        t_chain0 = clock()
        deadline_hit = {"flag": False}
        def _budget_left() -> float:
            """剩余降级预算；耗尽时置标记并返回 -1（调用方停止升级）。"""
            if deadline_s <= 0:
                return 1.0
            left = deadline_s - (clock() - t_chain0)
            if left <= 0:
                deadline_hit["flag"] = True; return -1.0
            return left
        def _level_timeout(requested: float) -> float:
            """本降级级的 timeout：不超过剩余总预算。"""
            if deadline_s <= 0:
                return requested
            return min(requested, max(_budget_left(), 1.0))
        host = (urlparse(url).hostname or "").lower(); gated = (_mobile_branch_enabled() and (_mobile_first_host(url) or _identity_is_mobile(host)))
        result = None; _is_clean_win = lambda r: bool(r.get("success")) and not r.get("stop_signal") and not _needs_browser(r); _is_cloud_win = lambda r: bool(r.get("success")) and len((r.get("content") or "").strip()) >= 100
        _lane_specs: dict[str, _lane_planner.LaneSpec] = {}
        if not gated and _impersonate_enabled(): _lane_specs["tls_spoof"] = _lane_planner.LaneSpec("tls_spoof", 1, 0.05, lambda: _tls_spoof_fetch(url, max_chars, _level_timeout(timeout)))
        if not gated and not need_html and _fetch_jina.enabled() and _is_public_host(host): _lane_specs["jina"] = _lane_planner.LaneSpec("jina", 1, 0.15, lambda: _fetch_jina.fetch(url, max_chars, timeout=_level_timeout(timeout)))
        if use_browser_fallback and not need_html and _tinyfish_enabled(): _lane_specs["tinyfish"] = _lane_planner.LaneSpec("tinyfish", 2, 0.80, lambda: _tinyfish_fetch(url, max_chars, _level_timeout(timeout)), is_winner=_is_cloud_win)
        if use_browser_fallback and not need_html and _crawl4ai_enabled() and _is_public_host(host): _lane_specs["crawl4ai"] = _lane_planner.LaneSpec("crawl4ai", 2, 0.50, lambda: _crawl4ai_fetch(url, max_chars, _level_timeout(timeout)), min_budget_s=10.0, is_winner=_is_cloud_win)
        if use_browser_fallback: _lane_specs["browser"] = _lane_planner.LaneSpec("browser", 3, 1.00, lambda: _browser_fetch(url, max_chars, timeout=_level_timeout(15.0)), is_winner=lambda r: bool(r.get("success")))
        _tried_mem_lane = None
        if not gated and not need_html: _tried_mem_lane, result = _lane_planner.try_remembered_lane(host, _lane_specs, budget_left=_budget_left, default_is_winner=_is_clean_win)
        if result is None:
            if gated:
                result = _mobile_http_fetch(url, max_chars, timeout)
                if result.get("success") and not _needs_browser(result):
                    result["ua_profile"] = "mobile"; _identity_remember_mobile(host)
            else:
                result = _http_fetch(url, max_chars, timeout, allow_markdown=not need_html)
            if (result is not None and not gated and not need_html
                    and _md_variant_enabled() and _md_variant_wanted(result)):
                md = _md_variant_fetch(url, max_chars, timeout)
                if md is not None:
                    md["md_variant"] = True; md["http_fallback"] = True; result = md
            if not result.get("stop_signal") and _budget_left() > 0 and (not result.get("success") or _needs_browser(result)):
                l1_lanes: list[tuple[str, Any]] = []
                if _mobile_branch_enabled() and not gated and result.get("fetch_method") != engine_states.FETCH_HTTP_MOBILE:
                    l1_lanes.append(("mobile", lambda: _mobile_http_fetch(url, max_chars, _level_timeout(timeout))))
                for _lname in ("tls_spoof", "jina"):
                    if _lname in _lane_specs and _lname != _tried_mem_lane:
                        l1_lanes.append((_lname, _lane_specs[_lname].fn))
                win_lane, win_res, hit_stop = _lane_planner.race_hedged_lanes(
                    l1_lanes, is_winner=_is_clean_win,
                )
                if hit_stop and win_res is not None:
                    result = win_res
                elif win_res is not None and win_lane is not None:
                    win_res["http_fallback"] = True
                    if win_lane == "mobile":
                        win_res["ua_profile"] = "mobile"; _identity_remember_mobile(host)
                    else:
                        _lane_planner.remember_lane(host, win_lane)
                    result = win_res
            if not result.get("stop_signal") and _budget_left() > 0:
                if (not gated and not need_html and _parallel_mcp_enabled() and _is_public_host(host)
                        and (not result.get("success") or _needs_browser(result))):
                    pm = _parallel_mcp_fetch(url, max_chars, timeout=min(_level_timeout(timeout), 25.0))
                    if pm.get("success") and not _needs_browser(pm):
                        pm["http_fallback"] = True; result = pm
            if not result.get("stop_signal") and _budget_left() > 0:
                if not result.get("success"):
                    wb = _wayback_fetch(url, max_chars, timeout=_level_timeout(min(timeout * 1.5, 12.0)))
                    if wb.get("success"):
                        wb["http_fallback"] = True; result = wb
                if use_browser_fallback and _needs_browser(result) and _budget_left() > 0:
                    if _jsrun_enabled() and not need_html and result.get("html"):
                        _bo = min(15.0, _budget_left()) if deadline_s > 0 else None
                        jr = _jsrun_challenge_fetch(
                            url, result["html"], max_chars,
                            _level_timeout(min(timeout, 5.0)), backoff_budget_s=_bo)
                        if jr.get("success"):
                            jr["http_fallback"] = True; result = jr
                    if result.get("fetch_method") != engine_states.FETCH_JSRUN_CHALLENGE:
                        l23_specs = [s for s in _lane_specs.values() if s.tier >= 2]
                        _l23_name, _l23_res = _lane_planner.run_cost_ordered_lanes(
                            host, l23_specs, budget_left=_budget_left,
                            default_is_winner=_is_cloud_win, skip_lane=_tried_mem_lane,
                        )
                        if _l23_res is not None and (_l23_res.get("success") or not result.get("success")):
                            _l23_res["http_fallback"] = True; result = _l23_res
        if deadline_hit["flag"]:
            result["deadline_exhausted"] = True
    result = _assess_quality(result)
    from fetch_quality import guard_empty_unknown_result
    result = guard_empty_unknown_result(result)
    if not result.get("success") and not auth_profile and _lane_planner.detect_auth_upgrade_hint(result):
        result["auth_upgrade_available"] = True
    if result.get("success") and result.get("html"):
        try:
            from article_meta import extract_article_meta
            for _mk, _mv in extract_article_meta(result["html"], url).items():
                result.setdefault(_mk, _mv)
        except OPT_IMPORT + SHAPE_BENIGN:
            pass
        _lane_planner.attach_cached_schema(url, result)
    if not skip_cache and result.get("success"):
        try:
            from cache import get_shared_cache, FETCH_DEFAULT_TTL, FETCH_EVIDENCE_KEY
            to_store = {
                k: v for k, v in result.items()
                if k not in ("html",) and not str(k).startswith("_")
            }
            to_store["_max_chars"] = max_chars; ttl = FETCH_DEFAULT_TTL; st = (result.get("source_type") or result.get("page_type") or "")
            if st in ("news", "realtime"):
                ttl = 600
            elif st in ("docs", "documentation", "reference"):
                ttl = 86400
            try:
                from evidence_loop import extract_fetch_evidence
                ev = extract_fetch_evidence(result)
                if ev:
                    to_store[FETCH_EVIDENCE_KEY] = {
                        k: v for k, v in ev.items() if k != "url"}
            except OPT_IMPORT + SHAPE_BENIGN:
                pass
            get_shared_cache().set_fetch(url, to_store, ttl=ttl)
        except Exception:
            pass
    result["cached"] = False; return _strip_html_unless_needed(result, need_html)

def fetch_page_v3(url: str, max_chars: int = 3000,
                  timeout: int = 8, raw: bool = False) -> dict:
    """兼容 fetch.py 的 fetch_page() 签名，支持透明替换。"""
    result = fetch_v3(url, max_chars=max_chars, timeout=float(timeout),
                      skip_cache=raw, need_html=raw)
    out = {
        "url": result["url"],
        "content": result["content"],
        "length": result["length"],
        "success": result["success"],
        "error": result.get("error", ""),
    }
    if raw:
        out["html"] = result.get("html", "")
    return out

def _focus_fetch_chars(max_chars: int, query: str) -> int:
    """聚焦场景的抓取额度（契约在 focus_extract，此处只做容错接线）。"""
    try:
        from focus_extract import focus_fetch_chars
    except ImportError:
        return max_chars
    return focus_fetch_chars(max_chars, query)

def _apply_focus_to_result(result: dict, query: str, top_k: int = 5,
                           max_chars: int | None = None) -> dict:
    """对成功结果做 BM25 聚焦裁剪（失败结果不动，语义与 MCP 侧一致）。"""
    if not query or not result.get("success"):
        return result
    try:
        from focus_extract import apply_focus
    except ImportError:
        return result
    return apply_focus(result, query, top_k=top_k, max_chars=max_chars)

def _read_archived(url: str) -> str | None:
    """读本地全文存档，不联网。"""
    try:
        from fulltext_store import load as _load_fulltext
        return _load_fulltext(url, "text")
    except Exception:
        return None

def _full_view(url: str, args) -> dict:
    """全文视图：优先存档，否则全量重抓。交付切片过内容安全门禁。"""
    from_archive = True
    from zhihu_answer_fetch import match_answer
    from fulltext_store import gate_delivery
    text = None if match_answer(url) else _read_archived(url)
    if text is None:
        from_archive = False
        r = fetch_v3(url, max_chars=0, timeout=args.timeout,
                     force_browser=args.browser,
                     use_browser_fallback=not args.no_fallback)
        text = r.get("content", "") or ""
    else:
        r = {"success": True, "error": None, "title": ""}
    start = max(args.offset or 0, 0); end = start + args.limit if args.limit and args.limit > 0 else None
    raw = text[start:end]
    body = gate_delivery(raw); out = dict(r)
    out.update({
        "url": url,
        "content": body,
        "length": len(body),
        "total_length": len(text),
        "offset": start,
        "full_source": "archive" if from_archive else "refetch",
        "fetch_method": engine_states.FETCH_FULLTEXT if from_archive else r.get("fetch_method", "full"),
    })
    if body is not raw:
        out.update(content_quarantined=True, content_ok=False)
    if "next_offset" in out:
        out["truncated"] = out["length"] < out["total_length"]
    return out

def build_parser():
    """构建抓取命令的参数解析器。"""
    import argparse
    p = argparse.ArgumentParser(description="Argo fetch v3 — 四级抓取（零依赖）"); p.add_argument("url", help="目标 URL"); p.add_argument("--max-chars", type=int, default=8000, help="交付字符上限；正数最小 500，0 表示全文（默认 8000）")
    p.add_argument("--timeout", type=float, default=8.0)
    p.add_argument("--browser", "--use-browser", dest="browser", action="store_true",
                   help="强制使用浏览器（--use-browser 同义）")
    p.add_argument("--no-fallback", action="store_true", help="禁用浏览器降级")
    p.add_argument("--actions", type=str,
                   help="页面交互 JSON（如 '[{\"click\":\"#btn\"}]'）")
    p.add_argument("--focus", type=str, default="",
                   help="BM25 聚焦关键词：只返回相关段落，省 token")
    p.add_argument("--focus-top", type=int, default=5,
                   help="--focus 无段落超阈值时的回退保留段落数（默认 5）")
    p.add_argument("--full", action="store_true",
                   help="取全文：优先读本地全文存档，没有则按抓取全量取回，"
                        "不受 --max-chars 限制（用于复核被截断的部分）")
    p.add_argument("--answer-offset", type=int, help="仅在用户明确要求续查知乎回答摘要时传入 next_offset")
    p.add_argument("--offset", type=int, default=0,
                   help="从正文第 N 个字符开始输出（配合 --limit 翻页读长文）")
    p.add_argument("--limit", type=int, default=0,
                   help="本次输出字符数上限；0 表示不额外限制")
    p.add_argument("--include-links", action="store_true",
                   help="JSON 摘要附带正文链接（默认只给 links_count，省 token）")
    p.add_argument("--json", action="store_true",
                   help="只输出 JSON 摘要（缺省还会附人类可读的正文段；"
                        "Usage 一直把 --json 列为 Common flags，此前却报"
                        " unrecognized arguments）")
    p.add_argument("--verify", action="store_true", help="对抓到的正文做证据核验（与 search --verify 同语义）：命中证据分缓存直接回填，未命中以本次正文评分；SKILL.md 与 references 的 fetch_required 纪律可直接用本旗标兑现")
    return p
if __name__ == "__main__":
    parser = build_parser(); args = parser.parse_args()
    if args.max_chars > 0:
        args.max_chars = max(500, args.max_chars)
    if args.answer_offset is not None and (args.full or args.offset or args.limit or args.actions):
        parser.error("--answer-offset 仅用于回答摘要续查，不能与正文切片或页面交互组合。")
    actions = None
    if args.actions:
        actions = json.loads(args.actions)
    if args.full or args.offset or args.limit:
        r = _full_view(args.url, args)
    else:
        r = fetch_v3(args.url,
                     max_chars=_focus_fetch_chars(args.max_chars, args.focus),
                     timeout=args.timeout,
                     force_browser=args.browser,
                     use_browser_fallback=not args.no_fallback,
                     actions=actions, answer_offset=args.answer_offset)
    focus_requested = bool(args.focus); pre_focus_len = r.get("length", 0)
    r = _apply_focus_to_result(r, args.focus, top_k=args.focus_top,
                               max_chars=args.max_chars)
    if args.verify:
        from fetch_verify import apply_verify
        r = apply_verify(r, args.url)
    if focus_requested and not (args.full or args.offset or args.limit):
        from zhihu_answer_fetch import finish_focus
        finish_focus(r, args.max_chars)
    print_result(r, json_only=args.json, include_links=args.include_links,
                 focus=args.focus, pre_focus_len=pre_focus_len,
                 full=args.full, limit=args.limit)
