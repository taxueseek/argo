#!/usr/bin/env python3
"""crawl_frontier.py — 爬取前沿的质量规则。"""
from __future__ import annotations
import html as _html
import re
from urllib.parse import urldefrag, urljoin, urlparse
try:
    from url_canon import canonical_url
except ImportError:  # pragma: no cover - 脚本目录不在 sys.path 时退回原样
    def canonical_url(url: str, **_kwargs) -> str:  # type: ignore
        return url
_ASSET_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp", ".avif", ".tif", ".tiff", ".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".mp4", ".webm", ".mov", ".avi", ".mkv", ".m3u8", ".mpd", ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".tar", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".exe", ".dmg", ".pkg", ".deb", ".rpm", ".apk", ".ipa", ".css", ".js", ".mjs", ".cjs", ".map", ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".epub"})
_SESSION_PARAMS = frozenset({"jsessionid", "phpsessid", "sessionid", "session_id", "zenid", "oscsid", "cfid", "cftoken"})
_MAX_URL_LEN = 2048
_MAX_DEPTH = 8
_MAX_QUERY_LEN = 512
def canonical(url: str, base: str = "") -> str:
    """绝对化 + 归一化。解析失败时原样返回（fail-open，不让坏 URL 中断整次爬取）。"""
    if base: url = urljoin(base, url)
    url, _fragment = urldefrag(url)
    try:
        return canonical_url(url, fold_scheme=False)
    except Exception:
        return url
def strip_session_params(url: str) -> str:
    """删掉路径里的 ;jsessionid=... 与会话类查询参数。"""
    parsed = urlparse(url)
    path = re.sub(r";(?:%s)=[^/]*" % "|".join(_SESSION_PARAMS), "", parsed.path, flags=re.IGNORECASE)
    if not parsed.query: return parsed._replace(path=path).geturl() if path != parsed.path else url
    kept = []
    for part in parsed.query.split("&"):
        name = part.split("=", 1)[0].lower()
        if name in _SESSION_PARAMS: continue
        kept.append(part)
    query = "&".join(kept); return parsed._replace(path=path, query=query).geturl()
def is_asset(url: str) -> bool:
    """路径后缀是静态资产即判定为不该按页面抓取。"""
    path = urlparse(url).path.lower(); dot = path.rfind(".")
    if dot < 0: return False
    suffix = path[dot:]
    return suffix in _ASSET_SUFFIXES
def is_pathological(url: str) -> bool:
    """坏链接的确定性判据：重复路径段、层级过深、URL 过长。"""
    if len(url) > _MAX_URL_LEN: return True
    parsed = urlparse(url)
    if len(parsed.query) > _MAX_QUERY_LEN: return True
    path = parsed.path or "/"
    if re.search(r"(/[^/]+)\1{2,}", path): return True
    depth = len([seg for seg in path.split("/") if seg]); return depth > _MAX_DEPTH
def looks_html(html: str) -> bool:
    """没有可靠的 Content-Type 时按内容嗅探：只要出现标签就算 HTML。"""
    head = (html or "")[:4096].lstrip().lower()
    if not head: return False
    if head.startswith(("<?xml", "{", "[", "%pdf")): return False
    return "<" in head and ">" in head
def extract_links(html: str, base: str) -> list[str]:
    """提取 href，绝对化后按归一化 URL 去重；不做资产/范围判断（调用方分层）。"""
    out: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"""href\s*=\s*["']([^"'#]+)""", html or "",
                             flags=re.IGNORECASE):
        raw = _html.unescape(match.group(1).strip())
        if not raw or raw.lower().startswith(("javascript:", "mailto:", "tel:", "data:", "javascript:")): continue
        absolute = urljoin(base, raw); scheme = urlparse(absolute).scheme.lower()
        if scheme not in ("http", "https"): continue
        key = canonical(strip_session_params(absolute))
        if key in seen: continue
        seen.add(key); out.append(key)
    return out
def scope_prefix(start_url: str, scope: str = "auto") -> str:
    """返回路径前缀；`/` 表示整个主机。"""
    path = urlparse(start_url).path or "/"
    if scope == "domain": return "/"
    segments = [seg for seg in path.split("/") if seg]
    if scope == "path": return path if path.endswith("/") else path + "/"
    if path.endswith("/"): return path
    if not segments: return "/"
    parent = "/" + "/".join(segments[:-1]) if len(segments) > 1 else ""
    return (parent + "/") if parent else "/"
class Frontier:
    """持有一段爬取的起始主机、路径前缀与子域开关。"""
    def __init__(self, start_url: str, scope: str = "auto", subdomains: bool = False):
        parsed = urlparse(start_url); self.start_url = start_url; self.host = parsed.netloc.lower(); self.root_host = parsed.hostname.lower() if parsed.hostname else ""
        self.prefix = scope_prefix(start_url, scope); self.scope = scope; self.subdomains = subdomains
    def _host_ok(self, url: str) -> bool:
        parsed = urlparse(url); host = parsed.netloc.lower()
        if host == self.host: return True
        if not self.subdomains: return False
        name = parsed.hostname or ""; return bool(self.root_host) and (name == self.root_host or name.endswith("." + self.root_host))
    def _path_ok(self, url: str) -> bool:
        if self.prefix == "/": return True
        path = urlparse(url).path or "/"; return path == self.prefix.rstrip("/") or path.startswith(self.prefix)
    def accept(self, url: str) -> tuple[bool, str]:
        """返回 (是否接受, 拒绝原因)。原因用于汇总统计，不进上下文。"""
        if not self._host_ok(url): return False, "offsite"
        if is_asset(url): return False, "asset"
        if is_pathological(url): return False, "pathological"
        if not self._path_ok(url): return False, "out_of_scope"
        return True, ""
