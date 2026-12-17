#!/usr/bin/env python3
"""crawl.py — 站点级爬取（本地 BFS/sitemap；Context.dev 云端 crawl/map；auto 透明回退）。"""
from __future__ import annotations
import argparse, hashlib, json, re, time, urllib.parse
from collections import deque
from pathlib import Path
from bounded_run import TaskError, run_bounded
from cli_io import dumps
from crawl_frontier import (Frontier, canonical, extract_links, looks_html, strip_session_params)
from crawl_policy import HostGate, retry_after_seconds, status_of
import contextdev
from engine_states import FETCH_CONTEXTDEV as _CONTEXTDEV
_FETCH_CHARS = 200000
_PER_PAGE_LINKS = 200
_DEFAULT_MAX_CHARS = 2000
_SKIP_KEYS = ("offsite", "asset", "pathological", "out_of_scope", "non_html", "duplicate", "fetch_failed", "unfinished_urls")


def _crawl_fetch(url: str, max_chars: int, timeout: int, raw: bool = True) -> dict:
    from fetch_v3 import fetch_v3
    return fetch_v3(url, max_chars=max_chars, timeout=float(timeout), use_browser_fallback=False, skip_cache=raw, need_html=raw)


def fetch_page(url: str, max_chars: int, timeout: int, raw: bool = True) -> dict:
    return _crawl_fetch(url, max_chars, timeout, raw=raw)


def _content_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", text or "").strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _focus(content: str, query: str) -> str:
    if not query or not content:
        return content
    try:
        from focus_extract import focus_extract
        return focus_extract(content, query, top_k=5)
    except Exception:
        return content


# 自适应停机：--query 非空时启用；每批算新增信息增益（新页数 + 新独特正文块数）。
_NO_GAIN_STREAK = 2
_COVERED_BLOCKS = 20


def _block_hashes(text: str) -> set[str]:
    """按空行切块、规范化空白后哈希；块集合是跨页判重的最小单位。"""
    try:
        from focus_extract import _split_blocks
        blocks = _split_blocks(text or "")
    except Exception:
        blocks = [ln for ln in (text or "").splitlines() if ln.strip()]
    return {_content_hash(b) for b in blocks if b.strip()}


def _shape_page(result: dict, url: str, depth: int, max_chars: int, query: str) -> dict | None:
    content = result.get("content") or ""
    if not content:
        return None
    focused = _focus(content, query)
    delivered = focused if max_chars <= 0 else focused[:max_chars]
    return {"url": url, "depth": depth, "title": str(result.get("title") or "")[:200], "content": delivered,
            "length": len(focused), "hash": _content_hash(content), "status": status_of(result), "source": "local"}


def _fetch_batch(batch: list[tuple[str, int]], timeout: int, gate: HostGate, stats: dict) -> list[tuple[str, int, dict]]:
    interval = gate.interval

    def worker(item: tuple[str, int]) -> dict:
        url, _depth = item
        with gate.slot(url) as lease:
            try:
                result = fetch_page(url, _FETCH_CHARS, timeout, raw=True)
            except Exception as exc:  # noqa: BLE001 - 单页失败不拖垮整次爬取
                lease.note(0); stats["fetch_failed"] += 1
                return {"success": False, "error": str(exc)[:160]}
            lease.note(status_of(result), retry_after_seconds(result)); return result
    finished, unfinished = run_bounded(batch, worker, wait_s=float(timeout) * 2 + interval * max(1, len(batch)) + 5, max_workers=min(len(batch), 8))
    stats["unfinished_urls"] += len(unfinished); out = []
    for (url, depth), result in finished:
        if isinstance(result, TaskError) or not isinstance(result, dict):
            stats["fetch_failed"] += 1; continue
        out.append((url, depth, result))
    order = {url: index for index, (url, _depth) in enumerate(batch)}
    out.sort(key=lambda item: order.get(item[0], len(order)))
    return out


def _crawl(url: str, max_pages: int, max_depth: int, timeout: int, strategy: str, query: str = "", scope: str = "auto",
           max_chars: int = _DEFAULT_MAX_CHARS, interval: float = 1.0, policy: HostGate | None = None) -> dict:
    t0 = time.monotonic(); frontier = Frontier(url, scope=scope); gate = policy or HostGate(interval=interval)
    stats = {key: 0 for key in _SKIP_KEYS}
    pages: list[dict] = []
    seen_hashes: set[str] = set()
    visited: set[str] = set()
    adaptive = bool((query or "").strip())
    covered_goal = _COVERED_BLOCKS
    seen_blocks: set[str] = set()
    no_gain_streak = 0
    stopped_reason = "exhausted"
    if strategy == "sitemap":
        seeds = _sitemap_seeds(url, timeout, gate, stats)
        queue = deque((seed, 0) for seed in seeds[:max_pages * 2])
    else:
        queue = deque([(strip_session_params(canonical(url)), 0)])
    while queue and len(pages) < max_pages:
        batch: list[tuple[str, int]] = []
        while queue and len(batch) < max_pages - len(pages):
            candidate, depth = queue.popleft()
            if depth > max_depth:
                continue
            ok, reason = frontier.accept(candidate)
            if not ok:
                stats[reason] += 1; continue
            if candidate in visited:
                continue
            visited.add(candidate); batch.append((candidate, depth))
        if not batch:
            break
        batch_new_pages = 0
        batch_new_blocks: set[str] = set()
        for candidate, depth, result in _fetch_batch(batch, timeout, gate, stats):
            if not result.get("success"):
                stats["fetch_failed"] += 1; continue
            html = result.get("html") or ""
            if html and not looks_html(html):
                stats["non_html"] += 1; continue
            page = _shape_page(result, candidate, depth, max_chars, query)
            if page is None:
                stats["non_html"] += 1; continue
            if page["hash"] in seen_hashes:
                stats["duplicate"] += 1
            else:
                seen_hashes.add(page["hash"]); pages.append(page); batch_new_pages += 1
            if adaptive:
                _bh = _block_hashes(result.get("content") or "")
                batch_new_blocks |= (_bh - seen_blocks)
                seen_blocks |= _bh
            if len(pages) >= max_pages:
                break
            if depth >= max_depth:
                continue
            for link in extract_links(html, candidate)[:_PER_PAGE_LINKS]:
                link = strip_session_params(link)
                if link not in visited:
                    queue.append((link, depth + 1))
        if len(pages) >= max_pages:
            stopped_reason = "max_pages"; break
        if adaptive:
            from stop_control import crawl_decision
            decision = crawl_decision(
                pages=len(pages), max_pages=max_pages, adaptive=True, covered_blocks=len(seen_blocks),
                covered_goal=covered_goal, gain=batch_new_pages + len(batch_new_blocks),
                no_gain_streak=no_gain_streak, stall_limit=_NO_GAIN_STREAK,
            )
            no_gain_streak = decision.streak
            if decision.action == "stop":
                stopped_reason = decision.reason; break
    out = {"url": url, "pages": pages, "total": len(pages), "skipped": stats,
           "elapsed_ms": int((time.monotonic() - t0) * 1000), "stopped_reason": stopped_reason,
           "outcome": "partial" if stats["unfinished_urls"] else ("ok" if pages else "empty"),
           "source": "local", "partial": False, "credits_consumed": None, "credits_remaining": None}
    if adaptive:
        out["covered_blocks"] = len(seen_blocks)
        out["covered_goal"] = covered_goal
    return out


def _sitemap_seeds(url: str, timeout: int, gate: HostGate, stats: dict) -> list[str]:
    sitemap_url = url.rstrip("/") + "/sitemap.xml"
    try:
        with gate.slot(sitemap_url) as lease:
            result = fetch_page(sitemap_url, _FETCH_CHARS, timeout, raw=True)
            lease.note(status_of(result), retry_after_seconds(result))
    except Exception:
        return []
    if not result.get("success"):
        return []
    text = result.get("html") or ""; locs = re.findall(r"<loc>\s*(.*?)\s*</loc>", text, flags=re.IGNORECASE | re.DOTALL)
    frontier = Frontier(url, scope="domain"); seeds = []
    for loc in locs:
        loc = strip_session_params(canonical(loc)); ok, reason = frontier.accept(loc)
        if not ok:
            stats[reason] += 1; continue
        seeds.append(loc)
    return seeds


def crawl_sitemap(url: str, max_pages: int = 20, timeout: int = 10, query: str = "", scope: str = "auto",
                  max_chars: int = _DEFAULT_MAX_CHARS, interval: float = 1.0, policy: HostGate | None = None) -> dict:
    return _crawl(url, max_pages, 0, timeout, "sitemap", query=query, scope=scope, max_chars=max_chars, interval=interval, policy=policy)


def crawl_bfs(url: str, max_pages: int = 10, max_depth: int = 2, timeout: int = 8, query: str = "", scope: str = "auto",
              max_chars: int = _DEFAULT_MAX_CHARS, interval: float = 1.0, policy: HostGate | None = None) -> dict:
    return _crawl(url, max_pages, max_depth, timeout, "bfs", query=query, scope=scope, max_chars=max_chars, interval=interval, policy=policy)


# ─── Context.dev 云端站点能力（单一服务端封装在 contextdev.py） ─────────────────

def _empty_skipped() -> dict:
    return {key: 0 for key in _SKIP_KEYS}


def _domain_of(url: str) -> str:
    raw = str(url or "").strip()
    if "://" not in raw:
        raw = "https://" + raw
    host = (urllib.parse.urlparse(raw).hostname or "").strip().lower()
    if not host:
        raise ValueError("无法从 URL 解析域名")
    return host


def _credits(data: dict) -> tuple[int | None, int | None]:
    km = data.get("key_metadata") if isinstance(data.get("key_metadata"), dict) else {}

    def _int(value):
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None
    return _int(km.get("credits_consumed")), _int(km.get("credits_remaining"))


def _shape_contextdev_page(item: dict, fallback_url: str, max_chars: int, query: str) -> dict | None:
    if not isinstance(item, dict):
        return None
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    if meta.get("success") is False:
        return None
    md = item.get("markdown")
    content = md.strip() if isinstance(md, str) else ""
    if not content:
        return None
    focused = _focus(content, query)
    delivered = focused if max_chars <= 0 else focused[:max_chars]
    page_url = str(meta.get("url") or meta.get("sourceUrl") or meta.get("finalUrl") or fallback_url)
    try:
        depth = int(meta.get("crawlDepth") or 0)
    except (TypeError, ValueError):
        depth = 0
    try:
        status = int(meta.get("statusCode") or 0)
    except (TypeError, ValueError):
        status = 0
    return {"url": page_url, "depth": depth, "title": str(meta.get("title") or "")[:200], "content": delivered,
            "length": len(focused), "hash": _content_hash(content), "status": status, "source": "contextdev"}


def _contextdev_base(url: str) -> dict:
    return {"url": url, "pages": [], "total": 0, "skipped": _empty_skipped(), "elapsed_ms": 0,
            "stopped_reason": "error", "outcome": "error", "source": "contextdev", "partial": False,
            "credits_consumed": None, "credits_remaining": None}


def crawl_contextdev(url: str, max_pages: int = 10, max_depth: int = 2, stop_after_ms: int = 30000,
                     max_chars: int = _DEFAULT_MAX_CHARS, query: str = "", wait_for_ms: int = 500,
                     include_subdomains: bool = False,
                     pdf: bool = False, url_regex: str = "", exclude_url_regex: str = "",
                     main_content_only: bool = True, timeout: float | None = None, opener=None) -> dict:
    """Context.dev 云端多页抓取：一次请求返回站点页面 Markdown。"""
    t0 = time.monotonic(); out = _contextdev_base(url)
    try:
        data = contextdev.crawl(
            url, max_pages=max_pages, max_depth=max_depth, stop_after_ms=stop_after_ms, wait_for_ms=wait_for_ms,
            include_subdomains=include_subdomains, pdf=pdf, url_regex=url_regex,
            exclude_url_regex=exclude_url_regex, main_content_only=main_content_only,
            timeout=timeout, opener=opener,
        )
    except (contextdev.ContextDevError, ValueError) as e:
        out["error"] = str(e)[:240]; out["elapsed_ms"] = int((time.monotonic() - t0) * 1000); return out
    results = data.get("results") if isinstance(data.get("results"), list) else []
    pages: list[dict] = []
    failed = 0
    for item in results:
        if isinstance(item, dict) and isinstance(item.get("metadata"), dict) and item["metadata"].get("success") is False:
            failed += 1; continue
        page = _shape_contextdev_page(item, url, max_chars, query)
        if page is None:
            failed += 1; continue
        pages.append(page)
    run_meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    try:
        num_failed = int(run_meta.get("numFailed") if run_meta.get("numFailed") is not None else failed)
    except (TypeError, ValueError):
        num_failed = failed
    try:
        num_skipped = int(run_meta.get("numSkipped") or 0)
    except (TypeError, ValueError):
        num_skipped = 0
    partial = bool(data.get("partial"))
    skipped = out["skipped"]; skipped["fetch_failed"] = max(num_failed, failed)
    skipped["upstream_skipped"] = num_skipped
    consumed, remaining = _credits(data)
    if partial:
        outcome, reason = "partial", "time_budget"
    elif pages:
        outcome, reason = "ok", ("max_pages" if len(pages) >= int(max_pages) else "exhausted")
    else:
        outcome, reason = "empty", "exhausted"
    out.update({"pages": pages, "total": len(pages), "outcome": outcome, "partial": partial,
                "stopped_reason": reason, "credits_consumed": consumed, "credits_remaining": remaining,
                "elapsed_ms": int((time.monotonic() - t0) * 1000)})
    if data.get("request_id"):
        out["request_id"] = str(data["request_id"])[:80]
    return out


def crawl_map(url: str, max_pages: int = 100, include_subdomains: bool = False, url_regex: str = "",
              exclude_url_regex: str = "", query: str = "", timeout: float | None = None, opener=None) -> dict:
    """Context.dev 站点 URL 地图：只列 URL，不抓正文。"""
    t0 = time.monotonic()
    out = {"url": url, "domain": "", "urls": [], "total": 0, "skipped": _empty_skipped(), "elapsed_ms": 0,
           "stopped_reason": "error", "outcome": "error", "source": "contextdev", "partial": False,
           "credits_consumed": None, "credits_remaining": None}
    try:
        domain = _domain_of(url); out["domain"] = domain
        data = contextdev.map_urls(
            domain, max_links=max_pages, include_subdomains=include_subdomains,
            url_regex=url_regex, exclude_url_regex=exclude_url_regex, search=query,
            timeout=timeout or 60.0, opener=opener,
        )
    except (contextdev.ContextDevError, ValueError) as e:
        out["error"] = str(e)[:240]; out["elapsed_ms"] = int((time.monotonic() - t0) * 1000); return out
    urls: list[dict] = []
    for item in data.get("urls") or []:
        if not isinstance(item, dict):
            continue
        u = str(item.get("url") or "").strip()
        if not u:
            continue
        rec = {"url": u, "title": str(item.get("title") or "")[:200], "description": str(item.get("description") or "")[:1200]}
        if item.get("language"):
            rec["language"] = str(item["language"])[:32]
        urls.append(rec)
    partial = bool(data.get("partial"))
    consumed, remaining = _credits(data)
    if partial:
        outcome, reason = "partial", "time_budget"
    elif urls:
        outcome, reason = "ok", ("max_pages" if len(urls) >= int(max_pages) else "exhausted")
    else:
        outcome, reason = "empty", "exhausted"
    out.update({"urls": urls, "total": len(urls), "outcome": outcome, "partial": partial,
                "stopped_reason": reason, "credits_consumed": consumed, "credits_remaining": remaining,
                "elapsed_ms": int((time.monotonic() - t0) * 1000)})
    if data.get("request_id"):
        out["request_id"] = str(data["request_id"])[:80]
    return out


def _auto_skip_reason(url: str, max_pages: int) -> str:
    if not contextdev.crawl_enabled():
        return "ARGO_CRAWL_CONTEXTDEV=0 已关闭云端爬取"
    if not contextdev.configured():
        return "未配置 CONTEXT_DEV_API_KEY"
    if int(max_pages) > 500:
        return "max_pages 超过云端上限 500"
    try:
        from fetch_v3 import _is_public_host
        raw = url if "://" in str(url or "") else "https://" + str(url or "")
        host = (urllib.parse.urlparse(raw).hostname or "").lower()
        if not _is_public_host(host):
            return "非公网主机"
    except Exception:
        pass
    return ""


def crawl_auto(url: str, max_pages: int = 10, max_depth: int = 2, timeout: float = 8, query: str = "",
               scope: str = "auto", max_chars: int = _DEFAULT_MAX_CHARS, interval: float = 1.0,
               policy: HostGate | None = None, stop_after_ms: int = 30000, wait_for_ms: int = 500, include_subdomains: bool = False,
               pdf: bool = False, url_regex: str = "", exclude_url_regex: str = "",
               main_content_only: bool = True, cloud_timeout: float | None = None, opener=None) -> dict:
    """自动策略：有 Key 且为公网主机时优先 Context.dev；失败或不可用透明回退本地 BFS。"""
    if not 10000 <= int(stop_after_ms) <= 110000:
        raise ValueError("stop_after_ms 需在 10000–110000 之间")
    reason = _auto_skip_reason(url, max_pages)
    if not reason:
        cloud = crawl_contextdev(
            url, max_pages=max_pages, max_depth=max_depth, stop_after_ms=stop_after_ms, wait_for_ms=wait_for_ms,
            max_chars=max_chars, query=query, include_subdomains=include_subdomains, pdf=pdf,
            url_regex=url_regex, exclude_url_regex=exclude_url_regex,
            main_content_only=main_content_only, timeout=cloud_timeout, opener=opener,
        )
        if cloud.get("outcome") != "error":
            cloud["fallback_reason"] = ""
            return cloud
        reason = "contextdev 失败，回退本地 BFS：" + str(cloud.get("error") or "unknown error")
    local = crawl_bfs(url, max_pages=max_pages, max_depth=max_depth, timeout=timeout, query=query, scope=scope,
                      max_chars=max_chars, interval=interval, policy=policy)
    local["source"] = "local"
    local["fallback_reason"] = reason[:240]
    return local


# ─── 结果落盘（可选 --out-dir） ────────────────────────────────────────────────

def _slug(text: str, fallback: str = "page") -> str:
    raw = urllib.parse.unquote(str(text or ""))
    raw = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-._")
    return raw[:60] or fallback


def _write_out_dir(result: dict, out_dir: str) -> dict:
    """把结果落盘：crawl 写 index.json + pages/*.md；map 写 index.json。"""
    root = Path(out_dir).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    pages = result.get("pages")
    if isinstance(pages, list):
        pages_dir = root / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)
        summaries = []
        for idx, page in enumerate(pages, 1):
            if not isinstance(page, dict):
                continue
            url = str(page.get("url") or "")
            title = str(page.get("title") or "")
            rel = f"pages/{idx:03d}_{_slug(url.rsplit('/', 1)[-1] or title, 'page')}.md"
            fm = f"---\nurl: {url}\ntitle: {title.replace(chr(10), ' ').replace(chr(13), ' ')}\ndepth: {page.get('depth', 0)}\n---\n\n"
            (root / rel).write_text(fm + str(page.get("content") or ""), encoding="utf-8")
            summary = {k: page.get(k) for k in ("url", "depth", "title", "length", "hash", "status", "source") if k in page}
            summary["file"] = rel
            summaries.append(summary)
        index = {k: v for k, v in result.items() if k not in ("pages", "urls")}
        index["pages"] = summaries
        (root / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    elif isinstance(result.get("urls"), list):
        (root / "index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["out_dir"] = str(root)
    return result


def _main(argv=None) -> int:
    p = argparse.ArgumentParser(description="站点爬取与 URL 地图（本地 BFS/sitemap；Context.dev 云端 crawl/map；auto 透明回退）")
    p.add_argument("url")
    p.add_argument("--strategy", default="auto", choices=["bfs", "sitemap", "contextdev", "map", "auto"],
                   help="爬取策略：auto 有 Key 优先 Context.dev 并回退本地 BFS；bfs/sitemap 本地；contextdev 云端多页 Markdown；map 站点 URL 地图")
    p.add_argument("--max-pages", type=int, default=None, help="最大页数/URL 数（bfs/contextdev/auto 默认 10，sitemap 默认 20，map 默认 100；contextdev 上限 500）")
    p.add_argument("--max-depth", type=int, default=2, help="最大链接深度（默认 2；contextdev 支持 0）")
    p.add_argument("--query", default="", help="聚焦词：本地/云端抓取按 BM25 聚焦正文；map 按主题排序 URL")
    p.add_argument("--question", default="", help="问题驱动自适应停机：非空时同 --query 并启用信息增益停机（本地 BFS）")
    p.add_argument("--scope", default="auto", choices=["auto", "path", "domain"], help="auto=起始目录（叶子页上提一层）/ path=严格前缀 / domain=整站")
    p.add_argument("--max-chars", type=int, default=_DEFAULT_MAX_CHARS, help="每页交付字符数，0=不截断")
    p.add_argument("--full", action="store_true", help="等价于 --max-chars 0")
    p.add_argument("--interval", type=float, default=1.0, help="本地同一主机两次请求的最小间隔（秒），默认 1")
    p.add_argument("--timeout", type=float, default=None, help="单页/客户端超时秒数（默认本地 8~10；云端按 stop-after-ms 推导）")
    p.add_argument("--stop-after-ms", type=int, default=30000, help="Context.dev crawl 软时间预算（10000–110000 毫秒，默认 30000）")
    p.add_argument("--wait-ms", type=int, default=500, help="Context.dev 每页加载后额外等待毫秒（0–30000，默认 500；越小越快）")
    p.add_argument("--include-subdomains", action="store_true", help="跟随子域名（Context.dev crawl/map）")
    p.add_argument("--pdf", action="store_true", help="解析 PDF 页面（Context.dev crawl）")
    p.add_argument("--url-regex", default="", help="只保留匹配的 URL（Context.dev crawl/map，RE2）")
    p.add_argument("--exclude-url-regex", default="", help="跳过匹配的 URL（Context.dev crawl/map，RE2）")
    p.add_argument("--main-only", action=argparse.BooleanOptionalAction, default=True, help="只取正文（Context.dev crawl，默认开）")
    p.add_argument("--out-dir", default="", help="可选落盘目录：crawl 写 index.json 与 pages/*.md；map 写 index.json")
    p.add_argument("--json", action="store_true", help="输出完整 JSON（默认为 2000 字符截断预览）")
    args = p.parse_args(argv)
    if not 10000 <= args.stop_after_ms <= 110000:
        p.error("--stop-after-ms 需在 10000–110000 之间")
    if not 0 <= args.wait_ms <= 30000:
        p.error("--wait-ms 需在 0–30000 之间")
    max_chars = 0 if args.full else args.max_chars
    _q = args.question or args.query
    strategy = args.strategy
    if strategy == "map":
        r = crawl_map(args.url, max_pages=args.max_pages or 100, include_subdomains=args.include_subdomains,
                      url_regex=args.url_regex, exclude_url_regex=args.exclude_url_regex, query=_q, timeout=args.timeout)
    elif strategy == _CONTEXTDEV:
        r = crawl_contextdev(args.url, max_pages=args.max_pages or 10, max_depth=args.max_depth,
                             stop_after_ms=args.stop_after_ms, max_chars=max_chars, query=_q, wait_for_ms=args.wait_ms,
                             include_subdomains=args.include_subdomains, pdf=args.pdf, url_regex=args.url_regex,
                             exclude_url_regex=args.exclude_url_regex, main_content_only=args.main_only,
                             timeout=args.timeout)
    elif strategy == "auto":
        r = crawl_auto(args.url, max_pages=args.max_pages or 10, max_depth=args.max_depth, timeout=args.timeout or 8,
                       query=_q, scope=args.scope, max_chars=max_chars, interval=args.interval,
                       stop_after_ms=args.stop_after_ms, wait_for_ms=args.wait_ms, include_subdomains=args.include_subdomains, pdf=args.pdf,
                       url_regex=args.url_regex, exclude_url_regex=args.exclude_url_regex,
                       main_content_only=args.main_only)
    elif strategy == "sitemap":
        kw = {} if args.timeout is None else {"timeout": args.timeout}
        r = crawl_sitemap(args.url, args.max_pages or 20, query=_q, scope=args.scope, max_chars=max_chars,
                          interval=args.interval, **kw)
    else:
        kw = {} if args.timeout is None else {"timeout": args.timeout}
        r = crawl_bfs(args.url, args.max_pages or 10, args.max_depth, query=_q, scope=args.scope,
                      max_chars=max_chars, interval=args.interval, **kw)
    if args.out_dir:
        _write_out_dir(r, args.out_dir)
    out = dumps(r)
    print(out if args.json else out[:2000])
    return 1 if r.get("outcome") == "error" else 0


if __name__ == "__main__":
    raise SystemExit(_main())
