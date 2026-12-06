"""jump_resolver — 不透明跳转壳解析（baidu/sogou/so /link 30x Location）。"""
from __future__ import annotations
import base64
import html as _html
import re, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
JUMP_MARKERS = ("baidu.com/link", "baidu.com/baidu.php", "sogou.com/link", "so.com/link", "bing.com/ck/a")
_JS_TARGET_RES = (
    re.compile(r"window\.location\.replace\(\s*[\"']([^\"']+)[\"']\s*\)"),
    re.compile(r"window\.location\.href\s*=\s*[\"']([^\"']+)[\"']"),
    re.compile(r"location\.href\s*=\s*[\"']([^\"']+)[\"']"),
    re.compile(r"location\.replace\(\s*[\"']([^\"']+)[\"']\s*\)"),
    re.compile(r"""<meta[^>]+http-equiv=["']refresh["'][^>]+
                content=["'][^"']*url=([^"';]+)""", re.IGNORECASE | re.VERBOSE),
)
_MAX_REDIRECT_PAGE_BYTES = 8192
_BATCH_CAP = 16
_BATCH_WORKERS = 8
def _clamp_for_budget(timeout: float, engine: str = "jump_resolver") -> float:
    try:
        from engine_budget import clamp_timeout
    except ImportError:  # pragma: no cover - 模块缺失时不阻断解链
        return timeout
    return clamp_timeout(timeout, engine)
def is_jump_url(u: str) -> bool: return any(m in (u or "") for m in JUMP_MARKERS)
_BING_CK_HOSTS = ("bing.com", "www.bing.com", "cn.bing.com")
def _unwrap_bing(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.netloc.lower() not in _BING_CK_HOSTS: return ""
        if not parsed.path.startswith("/ck/"): return ""
        raw = (urllib.parse.parse_qs(parsed.query).get("u") or [""])[0]
        if not isinstance(raw, str) or not raw: return ""
        if raw.startswith("a1"): raw = raw[2:]
        padded = raw + "=" * (-len(raw) % 4); target = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", "replace").strip()
        if not target.lower().startswith(("http://", "https://")): return ""
        if _is_usable_target(target, url): return target
        return ""
    except Exception:
        return ""
def unwrap_offline_url(url: str) -> str:
    """不需要网络的跳转壳还原；不适用/失败返回空串。"""
    u = url or ""
    if not u: return ""
    if "bing.com/ck/" in u: return _unwrap_bing(u)
    return ""
def _extract_js_target(body: str) -> str:
    for rx in _JS_TARGET_RES:
        m = rx.search(body)
        if m: return _html.unescape(m.group(1).strip())
    return ""
def _is_usable_target(target: str, source_url: str) -> bool:
    if not target or not target.lower().startswith(("http://", "https://")): return False
    try:
        src_origin = urllib.parse.urlsplit(source_url).netloc.lower(); tgt_origin = urllib.parse.urlsplit(target).netloc.lower()
    except ValueError:
        return False
    return bool(tgt_origin) and tgt_origin != src_origin
def _fetch_no_redirect(url: str, timeout: float, profiles: list[str]) -> tuple[int, dict[str, str], str]:
    try:
        from curl_cffi import requests as cr
    except ImportError:
        req = urllib.request.Request(url, headers={"User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " "AppleWebKit/537.36 (KHTML, like Gecko) " "Chrome/126.0.0.0 Safari/537.36")})
        opener = urllib.request.build_opener(_NoRedirectHandler)
        try:
            with opener.open(req, timeout=_clamp_for_budget(timeout)) as resp: return resp.status, dict(resp.headers), ""
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers or {}), ""
    proxies = None
    try:
        from net_proxy import resolve_proxy
        purl = resolve_proxy(url)
        if purl: proxies = {"http": purl, "https": purl}
    except Exception:
        pass
    last_err: Exception | None = None
    for fp in profiles:
        try:
            resp = cr.get(url, timeout=_clamp_for_budget(timeout), allow_redirects=False, proxies=proxies, impersonate=fp)
        except Exception as e:
            if type(e).__name__ == "BudgetExhausted": raise
            last_err = e; continue
        status = int(resp.status_code); body = ""
        if status == 200 and len(resp.content or b"") <= _MAX_REDIRECT_PAGE_BYTES: body = resp.text or ""
        return status, dict(resp.headers), body
    if last_err is not None: raise last_err
    return 0, {}, ""
class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # 拦下 3xx，把 Location 留给调用方
def _resolve_core(url: str, timeout: float, profiles: list[str]) -> str:
    try:
        status, headers, body = _fetch_no_redirect(url, timeout, profiles)
    except Exception:
        return ""
    try:
        if 300 <= status < 400: target = urllib.parse.urljoin(url, (headers.get("Location") or "").strip())
        elif status == 200 and body: target = urllib.parse.urljoin(url, _extract_js_target(body))
        else:
            return ""
    except Exception:
        return ""
    return target if _is_usable_target(target, url) else ""
def resolve_jump_url(url: str, profiles: list[str] | None = None, timeout: float = 8.0) -> str:
    """跳转壳 → 真实 URL（离线参数优先，其次单跳 Location / JS 落点）。"""
    offline = unwrap_offline_url(url)
    if offline: return offline
    return _resolve_core(url, timeout, profiles or ["chrome131"])
def resolve_jump_urls(urls: list[str], timeout: float = 2.5, profiles: list[str] | None = None, acceptable=None) -> dict[str, str]:
    """批量并行解析，返回 {原URL: 落点URL}（只含解析成功的）。"""
    uniq = [u for u in dict.fromkeys(urls) if u][:_BATCH_CAP]
    if not uniq: return {}
    profiles = profiles or ["chrome131"]; workers = max(1, min(_BATCH_WORKERS, len(uniq)))
    try:
        from engine_budget import propagate
    except ImportError:  # pragma: no cover
        propagate = None
    _one = lambda u: _resolve_core(u, timeout, profiles)
    job = propagate(_one) if propagate is not None else _one
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="jump-resolve") as ex: targets = dict(zip(uniq, ex.map(job, uniq)))
    out: dict[str, str] = {}
    for src, target in targets.items():
        if not target: continue
        if acceptable is not None and not acceptable(target): continue
        out[src] = target
    return out
