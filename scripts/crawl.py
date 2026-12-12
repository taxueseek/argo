#!/usr/bin/env python3
"""crawl.py — 站点级爬取（fetch_v3 降级链：增强 HTTP → TLS 指纹 → Wayback）。"""
from __future__ import annotations
import hashlib, re, time
from collections import deque
from bounded_run import TaskError, run_bounded
from cli_io import dumps
from crawl_frontier import (Frontier, canonical, extract_links, looks_html, strip_session_params)
from crawl_policy import HostGate, retry_after_seconds, status_of
_FETCH_CHARS = 200000
_PER_PAGE_LINKS = 200
_DEFAULT_MAX_CHARS = 2000
def _crawl_fetch(url: str, max_chars: int, timeout: int, raw: bool = True) -> dict:
    from fetch_v3 import fetch_v3
    return fetch_v3(url, max_chars=max_chars, timeout=float(timeout), use_browser_fallback=False, skip_cache=raw, need_html=raw)
def fetch_page(url: str, max_chars: int, timeout: int, raw: bool = True) -> dict: return _crawl_fetch(url, max_chars, timeout, raw=raw)
def _content_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", text or "").strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
def _focus(content: str, query: str) -> str:
    if not query or not content: return content
    try:
        from focus_extract import focus_extract
        return focus_extract(content, query, top_k=5)
    except Exception:
        return content
# 自适应停机（方案三）：--query 非空时启用；每批算新增信息增益（新页数 + 新独特
# 正文块数）。连续 _NO_GAIN_STREAK 批增益为 0 → no_gain；累积独特块达标 → covered。
# 无 --query 时不启用，输出形状与旧版逐位一致（加 stopped_reason 仅为统一合同）。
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
    if not content: return None
    focused = _focus(content, query)
    delivered = focused if max_chars <= 0 else focused[:max_chars]
    return {"url": url, "depth": depth, "title": str(result.get("title") or "")[:200], "content": delivered, "length": len(focused), "hash": _content_hash(content), "status": status_of(result)}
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
    finished, unfinished = run_bounded(batch, worker, wait_s=float(timeout) * 2 + interval * max(1, len(batch)) + 5, max_workers=min(len(batch), 8)); stats["unfinished_urls"] += len(unfinished); out = []
    for (url, depth), result in finished:
        if isinstance(result, TaskError) or not isinstance(result, dict): stats["fetch_failed"] += 1; continue
        out.append((url, depth, result))
    order = {url: index for index, (url, _depth) in enumerate(batch)}
    out.sort(key=lambda item: order.get(item[0], len(order)))
    return out
def _crawl(url: str, max_pages: int, max_depth: int, timeout: int, strategy: str, query: str = "", scope: str = "auto", max_chars: int = _DEFAULT_MAX_CHARS, interval: float = 1.0, policy: HostGate | None = None) -> dict:
    t0 = time.monotonic(); frontier = Frontier(url, scope=scope); gate = policy or HostGate(interval=interval)
    stats = {key: 0 for key in ("offsite", "asset", "pathological", "out_of_scope", "non_html", "duplicate", "fetch_failed", "unfinished_urls")}
    pages: list[dict] = []
    seen_hashes: set[str] = set()
    visited: set[str] = set()
    # 自适应停机状态（仅 query 非空时生效；见 _NO_GAIN_STREAK/_COVERED_BLOCKS）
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
            if depth > max_depth: continue
            ok, reason = frontier.accept(candidate)
            if not ok: stats[reason] += 1; continue
            if candidate in visited: continue
            visited.add(candidate); batch.append((candidate, depth))
        if not batch: break
        batch_new_pages = 0
        batch_new_blocks: set[str] = set()
        for candidate, depth, result in _fetch_batch(batch, timeout, gate, stats):
            if not result.get("success"): stats["fetch_failed"] += 1; continue
            html = result.get("html") or ""
            if html and not looks_html(html): stats["non_html"] += 1; continue
            page = _shape_page(result, candidate, depth, max_chars, query)
            if page is None: stats["non_html"] += 1; continue
            if page["hash"] in seen_hashes: stats["duplicate"] += 1
            else:
                seen_hashes.add(page["hash"]); pages.append(page); batch_new_pages += 1
            # 信息增益按原文块计（focused 交付文本会丢块，不能拿它判停）
            if adaptive:
                _bh = _block_hashes(result.get("content") or "")
                batch_new_blocks |= (_bh - seen_blocks)
                seen_blocks |= _bh
            if len(pages) >= max_pages: break
            if depth >= max_depth: continue
            for link in extract_links(html, candidate)[:_PER_PAGE_LINKS]:
                link = strip_session_params(link)
                if link not in visited: queue.append((link, depth + 1))
        if len(pages) >= max_pages:
            stopped_reason = "max_pages"; break
        if adaptive:
            from stop_control import crawl_decision
            decision = crawl_decision(
                pages=len(pages),
                max_pages=max_pages,
                adaptive=True,
                covered_blocks=len(seen_blocks),
                covered_goal=covered_goal,
                gain=batch_new_pages + len(batch_new_blocks),
                no_gain_streak=no_gain_streak,
                stall_limit=_NO_GAIN_STREAK,
            )
            no_gain_streak = decision.streak
            if decision.action == "stop":
                stopped_reason = decision.reason; break
    out = {"url": url, "pages": pages, "total": len(pages), "skipped": stats, "elapsed_ms": int((time.monotonic() - t0) * 1000)}
    # 统一合同：始终带 stopped_reason；adaptive 时再带覆盖进度（无 query 时省略增益字段）
    out["stopped_reason"] = stopped_reason
    if adaptive:
        out["covered_blocks"] = len(seen_blocks)
        out["covered_goal"] = covered_goal
    return out
def _sitemap_seeds(url: str, timeout: int, gate: HostGate, stats: dict) -> list[str]:
    sitemap_url = url.rstrip("/") + "/sitemap.xml"
    try:
        with gate.slot(sitemap_url) as lease: result = fetch_page(sitemap_url, _FETCH_CHARS, timeout, raw=True); lease.note(status_of(result), retry_after_seconds(result))
    except Exception:
        return []
    if not result.get("success"): return []
    text = result.get("html") or ""; locs = re.findall(r"<loc>\s*(.*?)\s*</loc>", text, flags=re.IGNORECASE | re.DOTALL); frontier = Frontier(url, scope="domain"); seeds = []
    for loc in locs:
        loc = strip_session_params(canonical(loc)); ok, reason = frontier.accept(loc)
        if not ok: stats[reason] += 1; continue
        seeds.append(loc)
    return seeds
def crawl_sitemap(url: str, max_pages: int = 20, timeout: int = 10, query: str = "", scope: str = "auto", max_chars: int = _DEFAULT_MAX_CHARS, interval: float = 1.0, policy: HostGate | None = None) -> dict: return _crawl(url, max_pages, 0, timeout, "sitemap", query=query, scope=scope, max_chars=max_chars, interval=interval, policy=policy)
def crawl_bfs(url: str, max_pages: int = 10, max_depth: int = 2, timeout: int = 8, query: str = "", scope: str = "auto", max_chars: int = _DEFAULT_MAX_CHARS, interval: float = 1.0, policy: HostGate | None = None) -> dict: return _crawl(url, max_pages, max_depth, timeout, "bfs", query=query, scope=scope, max_chars=max_chars, interval=interval, policy=policy)
if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(); p.add_argument('url'); p.add_argument('--strategy', default='bfs', choices=['sitemap', 'bfs']); p.add_argument('--max-pages', type=int, default=10); p.add_argument('--max-depth', type=int, default=2)
    p.add_argument('--query', default='', help='BM25 聚焦：每页只回与查询相关的段落'); p.add_argument('--question', default='', help='问题驱动自适应停机：非空时同 --query 并启用信息增益停机（covered/no_gain），stopped_reason 标注终止原因'); p.add_argument('--scope', default='auto', choices=['auto', 'path', 'domain'], help='auto=起始目录（叶子页上提一层）/ path=严格前缀 / domain=整站')
    p.add_argument('--max-chars', type=int, default=_DEFAULT_MAX_CHARS, help='每页交付字符数，0=不截断'); p.add_argument('--full', action='store_true', help='等价于 --max-chars 0')
    p.add_argument('--interval', type=float, default=1.0, help='同一主机两次请求的最小间隔（秒），默认 1'); p.add_argument('--json', action='store_true', help='输出完整 JSON（默认为 2000 字符截断预览）'); args = p.parse_args(); max_chars = 0 if args.full else args.max_chars
    _q = args.question or args.query
    if args.strategy == 'sitemap': r = crawl_sitemap(args.url, args.max_pages, query=_q, scope=args.scope, max_chars=max_chars, interval=args.interval)
    else:
        r = crawl_bfs(args.url, args.max_pages, args.max_depth, query=_q, scope=args.scope, max_chars=max_chars, interval=args.interval)
    out = dumps(r)
    print(out if args.json else out[:2000])
