#!/usr/bin/env python3
"""静态 RSS/Atom 种子源构建器：实时流按「热榜」用，不混进通用搜索。"""
from __future__ import annotations
import logging
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any
from cache_guard import no_cache_enabled
from engines_base import http_open, rank_score, safe_search
logger = logging.getLogger("unified_search.engines")
_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15")
_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_FEED_TTL_S = 300.0
_feed_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_MIN_ATTEMPT_S = 0.4
def _read_disk_feed(url: str) -> list[dict[str, Any]] | None:
    """跨进程轻量磁盘缓存（TTL 300s，避免 CLI 进程频繁重拉 RSS）。"""
    try:
        import argo_paths
        p = argo_paths.state_path("feed_cache.json")
        if not p.is_file(): return None
        import json
        with open(p, "r", encoding="utf-8") as f: data = json.load(f)
        entry = data.get(url)
        if isinstance(entry, dict) and (time.time() - float(entry.get("ts", 0))) < _FEED_TTL_S: return entry.get("items")
    except Exception:
        pass
    return None
def _write_disk_feed(url: str, items: list[dict[str, Any]]) -> None:
    """原子更新跨进程轻量磁盘缓存（读改写全程持锁，防并发互覆盖）。"""
    if not items or "example.test" in url: return
    try:
        import argo_paths
        import json
        p = argo_paths.state_path("feed_cache.json")
        with argo_paths.file_lock(p):
            data: dict[str, Any] = {}
            if p.is_file():
                try:
                    with open(p, "r", encoding="utf-8") as f: data = json.load(f)
                except Exception:
                    data = {}
            data[url] = {"ts": time.time(), "items": items}
            now = time.time()
            data = {k: v for k, v in data.items() if isinstance(v, dict) and (now - float(v.get("ts", 0))) < 86400}
            argo_paths.atomic_write_json(p, data)
    except Exception:
        pass
def _clean(text: str) -> str:
    """种子字段 → 纯文本（CDATA 安全）。"""
    if not text: return ""
    out = _CDATA_RE.sub(r"\1", text); out = _TAG_RE.sub(" ", out); return _WS_RE.sub(" ", out).strip()
def _local_name(tag: str) -> str:
    """去命名空间取标签本地名（RSS 2.0 无命名空间，Atom 有）。"""
    return tag.rsplit("}", 1)[-1].lower()
def _namespace(tag: str) -> str:
    """取元素命名空间 URI（无命名空间返回空串）。"""
    if tag.startswith("{"): return tag[1:].split("}", 1)[0]
    return ""
_SKIP_NS = frozenset({"http://search.yahoo.com/mrss/", "http://purl.org/dc/elements/1.1/", "http://purl.org/rss/1.0/modules/syndication/"})
def _parse_feed(xml_text: str) -> list[dict[str, Any]]:
    """RSS 2.0 <item> 与 Atom <entry> 统一解析成 (title, url, text, published)。"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    items: list[dict[str, Any]] = []
    for node in root.iter():
        if _local_name(node.tag) not in ("item", "entry"): continue
        fields: dict[str, str] = {}
        links: list[tuple[str, str]] = []
        for child in node:
            if _namespace(child.tag) in _SKIP_NS: continue
            name = _local_name(child.tag)
            if name == "link":
                href = (child.get("href") or "").strip()
                if href: links.append((child.get("rel") or "", href))
                elif (child.text or "").strip(): links.append(("", child.text.strip()))
            elif name in ("title", "description", "summary", "content", "encoded", "pubdate", "published", "updated"):
                if child.text and child.text.strip() and name not in fields: fields[name] = child.text
        url = ""
        for rel, href in links:
            if rel in ("alternate", ""): url = href; break
        if not url and links: url = links[0][1]
        title = _clean(fields.get("title", ""))
        if not title: continue
        body = _clean(fields.get("encoded") or fields.get("content") or fields.get("description") or fields.get("summary") or "")
        items.append({"title": title[:200], "url": url, "text": body, "published_at": _clean(fields.get("pubdate") or fields.get("published") or fields.get("updated") or "")})
    return items
def _term_hit(term: str, low_text: str) -> bool:
    """单词命中判定：CJK 子串 / 拉丁词边界。"""
    if _CJK_RE.search(term): return term in low_text
    return re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", low_text) is not None
def _is_pure_cjk(query: str) -> bool: return bool(_CJK_RE.search(query)) and not _LATIN_RE.search(query)
def _feed_cache_disabled(kwargs: dict[str, Any] | None = None) -> bool:
    """skip_cache 参数或 ARGO_NO_CACHE=1 时禁用 RSS 内存与磁盘缓存（委托 cache_guard 单一真源）。"""
    return no_cache_enabled(bool(kwargs and kwargs.get("skip_cache")))
def _can_match_en_only_filter(query: str, min_ratio: float) -> bool:
    """纯英文 filter 源的可达性短路：全 CJK 或非 CJK 词占比低于 min_ratio 时数学上必出 0 条。"""
    if _is_pure_cjk(query):
        return False
    terms = _query_terms(query)
    if not terms:
        return False
    non_cjk_terms = sum(1 for t in terms if not _CJK_RE.search(t))
    if non_cjk_terms == 0:
        return False
    if non_cjk_terms < len(terms) and (non_cjk_terms / len(terms)) < min_ratio:
        return False
    return True
_STOPWORDS = frozenset({"the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "but", "is", "are", "was", "were", "be", "been", "being", "by", "with", "from", "as", "that", "this", "these", "those", "it", "its", "into", "over", "after", "about", "than", "then", "so", "if", "not", "no", "up", "out", "how", "why", "latest", "news", "update", "updates", "breaking"})
def _query_terms(query: str) -> list[str]:
    """切检索词并滤掉英文虚词（CJK 无虚词表，原样保留）。"""
    raw = [t for t in re.split(r"[\s\u3000]+", (query or "").strip()) if t]; return [t for t in raw if t.lower() not in _STOPWORDS]
_MULTI_SLICE_S = 8.0
_MAX_FEED_WORKERS = 6
def _feed_sources(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """声明收成种子清单。feeds 非空时用它；否则退回单份 feed_url / url。"""
    sources: list[dict[str, Any]] = []
    raw = spec.get("feeds")
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict): continue
            url = str(item.get("url") or item.get("feed_url") or "").strip()
            if not url: continue
            langs = item.get("langs") or []
            sources.append({"url": url, "label": str(item.get("label") or "").strip(), "langs": [str(x) for x in langs] if isinstance(langs, list) else []})
    if sources: return sources
    url = str(spec.get("feed_url") or spec.get("url") or "").strip()
    if not url: return []
    langs = spec.get("langs") or []
    return [{"url": url, "label": "", "langs": [str(x) for x in langs] if isinstance(langs, list) else []}]
def _feed_relevant(query: str, feed_langs: list[str]) -> bool:
    """这份种子值不值得为这次查询下载。"""
    langs = {str(x).lower() for x in feed_langs if x}
    if not langs or "*" in langs: return True
    text = query or ""; cjk = bool(_CJK_RE.search(text)); latin = bool(_LATIN_RE.search(text))
    if cjk and not latin: return "zh" in langs
    if latin and not cjk: return not (langs <= {"zh"})
    return True
def _build_rss_feed_engine(spec: dict[str, Any]) -> Any:
    """静态 RSS/Atom 种子引擎（spec 驱动，新增源只需一个 YAML）。"""
    timeout = float(spec.get("timeout", 12)); sources = _feed_sources(spec); single = len(sources) <= 1; req_timeout = timeout if single else min(timeout, _MULTI_SLICE_S)
    name = spec.get("_name", "") or spec.get("engine_id", "") or "rss_feed"; langs = set(spec.get("langs") or []); mode = str(spec.get("feed_mode") or "hot").lower(); min_ratio = float(spec.get("match_min_ratio", 0.34))
    snippet_max = int(spec.get("snippet_max", 300)); hot_base = float(spec.get("hot_base_score", 0.55)); tls_impersonate = bool(spec.get("tls_impersonate"))
    def _row(it: dict[str, Any], rank: int, score: float, label: str = "") -> dict[str, Any]:
        title = it["title"]
        if label: title = f"{label} · {title}"
        return {"title": title, "url": it["url"], "snippet": it["text"][:snippet_max], "source": name, "published_at": it["published_at"], "score": rank_score(score, rank)}
    def _load_one(url: str, one_timeout: float, deadline: float | None = None, *, skip_cache: bool = False) -> list[dict[str, Any]]:
        if not skip_cache:
            hit = _feed_cache.get(url)
            if hit and (time.monotonic() - hit[0]) < _FEED_TTL_S: return hit[1]
            disk_hit = _read_disk_feed(url)
            if disk_hit is not None: _feed_cache[url] = (time.monotonic(), disk_hit); return disk_hit
        if one_timeout <= 0: return []
        last_exc: Exception | None = None
        for attempt in (1, 2):
            attempt_to = one_timeout
            if deadline is not None:
                left = deadline - time.monotonic()
                if left < _MIN_ATTEMPT_S: break
                attempt_to = min(one_timeout, left)
            try:
                if tls_impersonate:
                    from http_client import HttpClient
                    client = HttpClient(timeout=attempt_to, max_retries=0)
                    resp = client.get_impersonated(url, extra_headers={"User-Agent": _UA, "Accept": "*/*"})
                    if resp.get("status") != 200: raise IOError(f"HTTP {resp.get('status')}")
                    raw = resp.get("text") or ""
                else:
                    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "*/*"})
                    with http_open(req, timeout=attempt_to, engine=name) as resp: raw = resp.read().decode("utf-8-sig", "replace")
                items = _parse_feed(raw)
                if not skip_cache:
                    _feed_cache[url] = (time.monotonic(), items); _write_disk_feed(url, items)
                return items
            except Exception as exc:
                last_exc = exc
        logger.warning("rss 种子失败 %s: %s", url, last_exc)
        return []
    @safe_search
    def _engine(query: str, n: int = 10, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        no_cache = _feed_cache_disabled(kwargs)
        if mode == "hot": chosen = sources; stamp = False
        else:
            if langs and "zh" not in langs and not _can_match_en_only_filter(query, min_ratio): return []
            chosen = [s for s in sources if _feed_relevant(query, s["langs"])]; stamp = True
        if not chosen: return []
        deadline = None
        if _timeout:
            try:
                budget = float(_timeout)
            except (TypeError, ValueError):
                budget = 0.0
            if budget > 0: deadline = time.monotonic() + budget
        rows: list[tuple[dict[str, Any], str]] = []
        if len(chosen) <= 1:
            for src in chosen:
                if deadline is None: one_timeout = req_timeout
                else:
                    left = deadline - time.monotonic()
                    if left < _MIN_ATTEMPT_S: break
                    one_timeout = min(req_timeout, left)
                label = src["label"] if stamp else ""
                for it in _load_one(src["url"], one_timeout, deadline, skip_cache=no_cache): rows.append((it, label))
        else:
            # 多源 RSS 聚合有界并发扇出（Scatter-Gather）：共享同一单调 deadline，
            # 仍按 chosen 声明顺序收集结果，保证排序与测试确定性同时把冷拉从串行和压到单源最大值。
            def _fetch_src(src: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
                if deadline is None: one_timeout = req_timeout
                else:
                    left = deadline - time.monotonic()
                    if left < _MIN_ATTEMPT_S: return [], ""
                    one_timeout = min(req_timeout, left)
                label = src["label"] if stamp else ""
                return _load_one(src["url"], one_timeout, deadline, skip_cache=no_cache), label

            workers = min(_MAX_FEED_WORKERS, len(chosen))
            pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="argo-feed")
            try:
                futures = [pool.submit(_fetch_src, src) for src in chosen]
                for fut in futures:
                    if deadline is not None:
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            fut.cancel()
                            continue
                        try:
                            items, label = fut.result(timeout=rem)
                        except (TimeoutError, FuturesTimeoutError):
                            logger.debug("rss 并发种子超预算跳过 (%s)", name)
                            continue
                        except Exception as exc:
                            logger.warning("rss 并发种子异常 (%s): %s", name, exc)
                            continue
                    else:
                        try:
                            items, label = fut.result()
                        except Exception as exc:
                            logger.warning("rss 并发种子异常 (%s): %s", name, exc)
                            continue
                    for it in items: rows.append((it, label))
            finally:
                # 截止时间已到时立即释放返回，不在 shutdown 上阻塞等待卡死的慢种子线程
                pool.shutdown(wait=False, cancel_futures=True)
        if not rows: return []
        if mode == "hot": return [_row(it, i, hot_base, label) for i, (it, label) in enumerate(rows[:max(1, n)])]
        terms = _query_terms(query)
        if not terms: return []
        scored: list[tuple[float, int, dict[str, Any], str]] = []
        for rank, (it, label) in enumerate(rows):
            low = f"{it['title']} {it['text']}".lower(); hits = sum(1 for t in terms if _term_hit(t, low))
            if not hits: continue
            ratio = hits / len(terms)
            if ratio < min_ratio: continue
            title_bonus = 0.15 if any(_term_hit(t, it["title"].lower()) for t in terms) else 0.0; scored.append((ratio + title_bonus, rank, it, label))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [_row(it, rank_i, min(0.6 + score * 0.2, 0.85), label) for score, rank_i, it, label in scored[:n]]
    return _engine
