#!/usr/bin/env python3
"""fetch_dispatch.py — argo fetch 统一 URL 专用提取器自动分发层。"""
from __future__ import annotations
import re
from typing import Any
from urllib.parse import urlparse
import engine_states
from fulltext_store import finalize_delivery, slice_text
_TWEET_URL_RE = re.compile(r"^https?://(?:(?:www|mobile)\.)?(?:x\.com|twitter\.com|fxtwitter\.com|fixupx\.com)/(?:i/(?:web/)?status|[^/]+/status)/\d+", re.IGNORECASE)
_X_ARTICLE_URL_RE = re.compile(r"^https?://(?:(?:www|mobile)\.)?x\.com/i/article/\d+", re.IGNORECASE)
_ARXIV_ABS_RE = re.compile(r"^https?://(?:www\.)?arxiv\.org/(?:abs|html)/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)", re.IGNORECASE)
_ARXIV_PDF_RE = re.compile(r"^https?://(?:www\.)?arxiv\.org/pdf/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)(?:\.pdf)?", re.IGNORECASE)
def classify_specialized_url(url: str) -> str | None:
    """识别适合走专有提取器的 URL 类型；普通网页返回 None。"""
    if not url or not isinstance(url, str): return None
    u = url.strip()
    try:
        parsed = urlparse(u)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower(); path = parsed.path or ""
    if host == "mp.weixin.qq.com" and (path == "/s" or path.startswith("/s/")): return "wechat"
    if _X_ARTICLE_URL_RE.match(u): return "x_article"
    if _TWEET_URL_RE.match(u): return "tweet"
    if _ARXIV_PDF_RE.match(u) or path.lower().endswith(".pdf"): return "pdf"
    if _ARXIV_ABS_RE.match(u): return "paper"
    return None
def _dispatch_wechat(url: str, max_chars: int, deadline_s: float | None = None) -> dict[str, Any]:
    try:
        from wechat_article import fetch_wechat_article
        # 预算贯穿（2026-12-24 补）：本通道此前是五个专用通道里唯一不接收
        # 总预算的，紧预算下 HTTP→CDP→搜狗三级仍各跑满自己的超时。
        # 窄桩（只收 url 的既有测试桩与外部调用）兼容：TypeError 时退回单参调用，
        # 与 ego 的 _ego_budget_kw 同款「不改变既有签名契约」原则。
        try:
            wx = fetch_wechat_article(url, deadline_s=deadline_s) if deadline_s is not None else fetch_wechat_article(url)
        except TypeError:
            wx = fetch_wechat_article(url)
    except Exception as exc:
        wx = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if wx and wx.get("ok"):
        full_content = wx.get("content") or ""
        out: dict[str, Any] = {"url": url, "title": wx.get("title") or "", "content": full_content, "html": "", "length": len(full_content), "success": True, "fetch_method": engine_states.FETCH_WECHAT + str(wx.get("fetch_method") or engine_states.FETCH_HTTP_DIRECT), "author": wx.get("author") or "", "publish_time": wx.get("publish_time") or "", "is_fulltext": bool(wx.get("is_fulltext", True)), "dispatch_handler": "wechat"}
        if wx.get("images"): out["images"] = wx["images"]; out["image_count"] = len(wx["images"])
        if wx.get("attempts"): out["attempts"] = wx["attempts"]
        if wx.get("note"): out["note"] = wx["note"]
        return finalize_delivery(url, out, max_chars)
    fail: dict[str, Any] = {"url": url, "title": "", "content": "", "html": "", "length": 0, "success": False, "error": (wx or {}).get("error") or "微信公众号文章抓取失败（HTTP/浏览器/搜狗三通道均未取到正文）", "fetch_method": engine_states.FETCH_WECHAT_FAILED, "dispatch_handler": "wechat"}
    if isinstance(wx, dict) and wx.get("attempts"): fail["attempts"] = wx["attempts"]
    return fail
def _explicit_fail(url: str, handler: str, method: str, error: str) -> dict[str, Any]:
    """专用通道显式失败：不回落通用 HTML 链冒充成功（与公众号/PDF 同口径）。"""
    return {"url": url, "title": "", "content": "", "html": "", "length": 0, "full_length": 0, "truncated": False, "success": False, "error": error, "fetch_method": method, "dispatch_handler": handler}
def _dispatch_tweet(url: str, max_chars: int, timeout: float) -> dict[str, Any] | None:
    try:
        import fxtwitter_api as fx_mod
        import tweet as tweet_mod
        status_id, bundle = tweet_mod.build_bundle(url, mode="status", timeout=max(5, int(timeout)))
        if not bundle: return _explicit_fail(url, "tweet", engine_states.FETCH_X_ARTICLE, "帖子打包返回空（接口无结果或帖子不可见）")
        posts = [p for p in (bundle.get("posts") or []) if isinstance(p, dict)]
        main_post = bundle.get("root_status") or (posts[0] if posts else None)
        if not main_post: return _explicit_fail(url, "tweet", engine_states.FETCH_X_ARTICLE, "帖子打包无主帖（接口无结果或帖子不可见）")
        has_body = any(fx_mod.status_text(p) for p in posts) or any(fx_mod.iter_photos(p) or fx_mod.iter_videos(p) for p in posts) or bool(bundle.get("embedded_quotes"))
        if not has_body: return _explicit_fail(url, "tweet", engine_states.FETCH_X_ARTICLE, "帖子正文为空（无文本、无文章且无媒体）")
        rendered = tweet_mod._render_text(status_id, "status", bundle); author = tweet_mod._author_handle(main_post, bundle.get("author")); full_text = rendered or ""
        if not full_text.strip(): return _explicit_fail(url, "tweet", engine_states.FETCH_X_ARTICLE, "帖子正文为空")
        return finalize_delivery(url, {"url": url, "title": f"X 帖子 @{author} ({status_id})" if author else f"X 帖子 ({status_id})", "content": full_text, "html": "", "length": len(full_text), "success": True, "fetch_method": engine_states.FETCH_X_ARTICLE, "author": author, "dispatch_handler": "tweet"}, max_chars)
    except Exception as exc:
        return _explicit_fail(url, "tweet", engine_states.FETCH_X_ARTICLE, f"帖子提取异常: {type(exc).__name__}: {exc}")
def _dispatch_x_article(url: str, max_chars: int, timeout: float) -> dict[str, Any] | None:
    try:
        from x_article_fetch import fetch_x_article
        res = fetch_x_article(url, max_chars=max_chars, timeout=timeout)
    except Exception as exc:
        return _explicit_fail(url, "x_article", engine_states.FETCH_X_ARTICLE, f"X Article 提取异常: {type(exc).__name__}: {exc}")
    if res and res.get("success"):
        res["dispatch_handler"] = "x_article"; return res
    return _explicit_fail(url, "x_article", engine_states.FETCH_X_ARTICLE, "X Article 提取失败（无正文块或接口不可用）")
def _dispatch_paper(url: str, max_chars: int, timeout: float = 15.0) -> dict[str, Any] | None:
    m = _ARXIV_ABS_RE.match(url.strip())
    if not m: return None
    arxiv_id = m.group(1)
    try:
        import paper as paper_mod
        meta = paper_mod.fetch_meta(paper_mod.normalize_arxiv_id(arxiv_id), timeout=timeout)
        if not meta or not meta.get("title"):
            detail = str((meta or {}).get("error") or "无标题") if isinstance(meta, dict) else "空响应"
            return _explicit_fail(url, "paper", engine_states.FETCH_HTTP, f"论文元数据不可用: {detail}")
        authors = ", ".join(meta.get("authors") or []); abstract = str(meta.get("abstract") or meta.get("summary") or "").strip()
        lines = [
            f"# {meta['title']}",
            f"- arXiv: {meta.get('id') or meta.get('arxiv_id') or arxiv_id}",
        ]
        if authors: lines.append(f"- Authors: {authors}")
        if meta.get("published"): lines.append(f"- Published: {meta['published']}")
        if meta.get("pdf_url"): lines.append(f"- PDF: {meta['pdf_url']}")
        if abstract:
            lines.extend(["", "## Abstract", abstract])
        full_text = "\n".join(lines)
        return finalize_delivery(url, {"url": url, "title": str(meta["title"]), "content": full_text, "html": "", "length": len(full_text), "success": True, "fetch_method": engine_states.FETCH_HTTP, "author": authors, "publish_time": str(meta.get("published") or ""), "dispatch_handler": "paper"}, max_chars)
    except Exception as exc:
        return _explicit_fail(url, "paper", engine_states.FETCH_HTTP, f"论文元数据异常: {type(exc).__name__}: {exc}")
def _dispatch_pdf(url: str, max_chars: int, timeout: float = 15.0) -> dict[str, Any] | None:
    try:
        from pdf_extract import extract_pdf
        res = extract_pdf(url, timeout=timeout)
        if not res: return _explicit_fail(url, "pdf", engine_states.FETCH_PDF_FAILED, "PDF 提取返回空")
        # extract_pdf 真实合同：成功不带 success 键，以 error 缺失且 content_ok（或有正文）判定；页数字段为 page_count。
        full_text = str(res.get("content") or "")
        if res.get("error") or (res.get("content_ok") is False and not full_text.strip()):
            return _explicit_fail(url, "pdf", engine_states.FETCH_PDF_FAILED, str(res.get("error") or "PDF 提取失败"))
        if not full_text.strip(): return _explicit_fail(url, "pdf", engine_states.FETCH_PDF_FAILED, "PDF 正文为空（可能为扫描图片页，需启用 OCR）")
        return finalize_delivery(url, {"url": url, "title": str(res.get("title") or url.rsplit("/", 1)[-1]), "content": full_text, "html": "", "length": len(full_text), "success": True, "fetch_method": engine_states.FETCH_HTTP, "pages": res.get("page_count", res.get("pages")), "dispatch_handler": "pdf"}, max_chars)
    except Exception as exc:
        return _explicit_fail(url, "pdf", engine_states.FETCH_PDF_FAILED, f"PDF 提取异常: {type(exc).__name__}: {exc}")
def dispatch_specialized_fetch(url: str, *, max_chars: int = 8000, timeout: float = 15.0,
                               deadline_s: float | None = None) -> dict[str, Any] | None:
    """按 URL 特征自动分发至专有提取器；非专用链接或可回落失败时返回 None。

    deadline_s：fetch_v3 降级链的剩余总墙钟预算（秒），仅公众号通道需要——
    其余四个通道已在各自函数里按 timeout 递减，见各 _dispatch_* 实现。
    """
    kind = classify_specialized_url(url)
    if kind is None: return None
    if kind == "wechat": return _dispatch_wechat(url, max_chars, deadline_s)
    if kind == "x_article": return _dispatch_x_article(url, max_chars, timeout)
    if kind == "tweet": return _dispatch_tweet(url, max_chars, timeout)
    if kind == "paper": return _dispatch_paper(url, max_chars, timeout)
    if kind == "pdf": return _dispatch_pdf(url, max_chars, timeout)
    return None
def fetch_pages_parallel(urls: list[str], max_chars: int = 3000, timeout: int = 8, max_workers: int = 3) -> list[dict[str, Any]]:
    """并行抓取多个页面（复用 fetch_v3 降级链与 SSRF 防护）。总时限 timeout+3 秒，到点未完成的页面以失败结果占位返回。"""
    from bounded_run import run_bounded, TaskError
    if not urls: return []
    from fetch_v3 import fetch_page_v3
    def _fail(url: str) -> dict[str, Any]: return {"url": url, "content": "", "length": 0, "success": False}
    finished, unfinished = run_bounded(urls, lambda u: fetch_page_v3(u, max_chars, int(timeout)), timeout + 3, max_workers=min(len(urls), max_workers))
    results: list[dict[str, Any]] = []
    for url, page in finished: results.append(_fail(url) if isinstance(page, TaskError) else page)
    for url in unfinished: results.append(_fail(url))
    return results
