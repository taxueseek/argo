#!/usr/bin/env python3
"""静态 RSS/Atom 种子源构建器：实时流按「热榜」用，不混进通用搜索。

覆盖：
  guardian_rss   卫报（世界版，摘要密度最高的一手 RSS）
  france24       法国 24（英/法双语国际新闻）
  dw_news        德国之声（英语版，条目数最多）
  factcheck_org  FactCheck.org（美国事实核查）
  full_fact      Full Fact（英国事实核查）

## 两种形态，按数据性质分（spec 的 feed_mode 决定）

**hot（热榜语义）** —— 新闻 RSS 走这条。种子是固定的最近 N 条，本质是
实时流而不是检索索引，所以它**忽略 query、返回最新条目**。新闻 RSS 归
world_news 族（2026-11-11 从 hot_trending 移出：热榜族与百度/微博/抖音
热榜共用 dedupe_by_family(max_per_family=2) 名额，国际新闻流不该争位）。
engine_families._REFILL_EXCLUDED_FAMILIES 同时排除了 hot_trending 与
world_news——两者都产出「非查询相关」内容，回填通用 combo 只会引入噪声。
实时流应当由「热搜/今日要闻」这类域按需取用，不参与话题检索的槽位竞争。
world_news 还是语言绑定族：只声明 en 的源在中文查询里会被语言互斥摘除，
这点由 route._filter_lang_bound_family 决定，与本构建器无关。

**filter（本地过滤）** —— 事实核查源走这条。核查文不是实时流，而是
「某个声明被判定为真伪」的查询型内容，用户问的是具体说法，所以本地关键词
过滤是对的。种子里没有就返回空。

**多份种子（spec 的 feeds）** —— 一个引擎订多份固定窗口，过滤后合并。
每份自己带 url、label、langs。纯中文查询不下载英文种子，纯拉丁查询
不下载只声明了 zh 的种子；一份下载失败只丢掉这一份。label 非空时，
标题在输出上加「出处 · 」，不改缓存里的原文。没写 feeds 的旧引擎
仍是单份 feed_url，标题不加前缀。热榜模式仍然忽略查询、不加前缀。

## 匹配口径（filter 模式）

拉丁词走词边界，CJK 走子串——汉字全属 \\w，\\b 对中文无效（「俄乌冲突」
用 \\b 包起来永远不匹配）。纯 CJK 查询打到声明了 langs 且不含 zh 的英文种子
时直接放弃，避免空跑占掉路由槽位（同 GBIF 的 ASCII 守卫）。
"""

from __future__ import annotations

import logging
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

from engines_base import http_open, rank_score, safe_search

logger = logging.getLogger("unified_search.engines")

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
       "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15")

# 种子正文里的 HTML 实体与标签清理。先剥 CDATA 标记再剥标签——顺序反了会把
# `<![CDATA[...]]>` 整体当成一个标签吃掉（实测把 BBC 的摘要从 106 字清成 0）。
_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_RE = re.compile(r"[A-Za-z]")

# 种子进程内短缓存：同一 URL 被多个域引用时不重复下载（RSS 单份 50–110KB）
_FEED_TTL_S = 300.0
_feed_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
# 截止时间剩不到这么多就不再发起尝试（单次 HTTP 留不到半秒只会多一条超时）。
_MIN_ATTEMPT_S = 0.4


def _read_disk_feed(url: str) -> list[dict[str, Any]] | None:
    """跨进程轻量磁盘缓存（TTL 300s，避免 CLI 进程频繁重拉 RSS）。"""
    try:
        import argo_paths
        p = argo_paths.state_path("feed_cache.json")
        if not p.is_file():
            return None
        import json
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        entry = data.get(url)
        if isinstance(entry, dict) and (time.time() - float(entry.get("ts", 0))) < _FEED_TTL_S:
            return entry.get("items")
    except Exception:
        pass
    return None


def _write_disk_feed(url: str, items: list[dict[str, Any]]) -> None:
    """原子更新跨进程轻量磁盘缓存（读改写全程持锁，防并发互覆盖）。"""
    if not items or "example.test" in url:
        return
    try:
        import argo_paths
        import json
        p = argo_paths.state_path("feed_cache.json")
        with argo_paths.file_lock(p):
            data: dict[str, Any] = {}
            if p.is_file():
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = {}
            data[url] = {"ts": time.time(), "items": items}
            now = time.time()
            # 清理 24h 前历史条目，防无界膨胀
            data = {k: v for k, v in data.items() if isinstance(v, dict) and (now - float(v.get("ts", 0))) < 86400}
            argo_paths.atomic_write_json(p, data)
    except Exception:
        pass


def _clean(text: str) -> str:
    """种子字段 → 纯文本（CDATA 安全）。"""
    if not text:
        return ""
    out = _CDATA_RE.sub(r"\1", text)
    out = _TAG_RE.sub(" ", out)
    return _WS_RE.sub(" ", out).strip()


def _local_name(tag: str) -> str:
    """去命名空间取标签本地名（RSS 2.0 无命名空间，Atom 有）。"""
    return tag.rsplit("}", 1)[-1].lower()


def _namespace(tag: str) -> str:
    """取元素命名空间 URI（无命名空间返回空串）。"""
    if tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


# 要忽略的命名空间。Media RSS 的 <media:content> 本地名同样是 content，且文本
# 常为纯空白——实测它会顶掉卫报真正的 <description>（1028 字的正文导语），
# 表现是摘要恒为空。作者/日期这类元数据命名空间同理不参与正文提取。
_SKIP_NS = frozenset({
    "http://search.yahoo.com/mrss/",
    "http://purl.org/dc/elements/1.1/",
    "http://purl.org/rss/1.0/modules/syndication/",
})


def _parse_feed(xml_text: str) -> list[dict[str, Any]]:
    """RSS 2.0 <item> 与 Atom <entry> 统一解析成 (title, url, text, published)。

    不用 ET 的 findall 固定路径：两种格式、有无命名空间、字段命名差异
    （pubDate/published/updated、link 文本节点/link@href）都要兼容。
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    items: list[dict[str, Any]] = []
    for node in root.iter():
        if _local_name(node.tag) not in ("item", "entry"):
            continue
        fields: dict[str, str] = {}
        links: list[tuple[str, str]] = []
        for child in node:
            if _namespace(child.tag) in _SKIP_NS:
                continue
            name = _local_name(child.tag)
            if name == "link":
                href = (child.get("href") or "").strip()
                if href:
                    links.append((child.get("rel") or "", href))
                elif (child.text or "").strip():
                    links.append(("", child.text.strip()))
            elif name in ("title", "description", "summary", "content",
                          "encoded", "pubdate", "published", "updated"):
                # 空白文本不算命中：空元素与缩进换行都会走到这里
                if child.text and child.text.strip() and name not in fields:
                    fields[name] = child.text
        # Atom：优先 rel=alternate，避开 rel=self 的种子自指链接
        url = ""
        for rel, href in links:
            if rel in ("alternate", ""):
                url = href
                break
        if not url and links:
            url = links[0][1]
        title = _clean(fields.get("title", ""))
        if not title:
            continue
        body = _clean(fields.get("encoded") or fields.get("content")
                      or fields.get("description") or fields.get("summary") or "")
        items.append({
            "title": title[:200],
            "url": url,
            "text": body,
            "published_at": _clean(fields.get("pubdate") or fields.get("published")
                                   or fields.get("updated") or ""),
        })
    return items


def _term_hit(term: str, low_text: str) -> bool:
    """单词命中判定：CJK 子串 / 拉丁词边界。"""
    if _CJK_RE.search(term):
        return term in low_text
    return re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])",
                     low_text) is not None


def _is_pure_cjk(query: str) -> bool:
    return bool(_CJK_RE.search(query)) and not _LATIN_RE.search(query)


# 英文虚词：不承载主题信息，却会命中几乎每一条种子。实测「the fed」若不滤，
# 只含 the 的条目也能拿到 1/2 命中比而通过阈值——虚词把阈值架空了。
#
# 新闻体虚词同理：latest / news / breaking 这类是时效与体裁标记而非主题词，
# 在任何一份新闻种子里的命中率接近 100%（实测「latest news」两词全中三条），
# 留着它们等于给查询发了一张「整份种子都算命中」的通行证。
_STOPWORDS = frozenset({
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "but",
    "is", "are", "was", "were", "be", "been", "being", "by", "with", "from",
    "as", "that", "this", "these", "those", "it", "its", "into", "over", "after",
    "about", "than", "then", "so", "if", "not", "no", "up", "out", "how", "why",
    "latest", "news", "update", "updates", "breaking",
})


def _query_terms(query: str) -> list[str]:
    """切检索词并滤掉英文虚词（CJK 无虚词表，原样保留）。"""
    raw = [t for t in re.split(r"[\s\u3000]+", (query or "").strip()) if t]
    return [t for t in raw if t.lower() not in _STOPWORDS]


# 多份种子时单份请求的上限。引擎级 timeout 是「这一次调用」的预算，
# 四份串行若各吃满 12s 会到 48s。单份引擎不切片，超时与改前一致。
_MULTI_SLICE_S = 8.0


def _feed_sources(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """声明收成种子清单。feeds 非空时用它；否则退回单份 feed_url / url。

    单份路径的 label 留空、langs 用引擎自己的声明，这样旧引擎的标题
    不加出处前缀，语言守卫仍看得到。
    """
    sources: list[dict[str, Any]] = []
    raw = spec.get("feeds")
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or item.get("feed_url") or "").strip()
            if not url:
                continue
            langs = item.get("langs") or []
            sources.append({
                "url": url,
                "label": str(item.get("label") or "").strip(),
                "langs": [str(x) for x in langs] if isinstance(langs, list) else [],
            })
    if sources:
        return sources
    url = str(spec.get("feed_url") or spec.get("url") or "").strip()
    if not url:
        return []
    langs = spec.get("langs") or []
    return [{
        "url": url,
        "label": "",
        "langs": [str(x) for x in langs] if isinstance(langs, list) else [],
    }]


def _feed_relevant(query: str, feed_langs: list[str]) -> bool:
    """这份种子值不值得为这次查询下载。

    没声明语言的一律下载。纯中文只下载声明了 zh 的；纯拉丁跳过
    「语言集合只有 zh」的。中英混写两边都下载。
    """
    langs = {str(x).lower() for x in feed_langs if x}
    if not langs or "*" in langs:
        return True
    text = query or ""
    cjk = bool(_CJK_RE.search(text))
    latin = bool(_LATIN_RE.search(text))
    if cjk and not latin:
        return "zh" in langs
    if latin and not cjk:
        return not (langs <= {"zh"})
    return True


def _build_rss_feed_engine(spec: dict[str, Any]) -> Any:
    """静态 RSS/Atom 种子引擎（spec 驱动，新增源只需一个 YAML）。

    feed_mode 决定语义，默认 hot——种子是实时流，按实时流处理才是诚实默认；
    需要查询式行为的源（事实核查）显式声明 filter。
    """
    timeout = float(spec.get("timeout", 12))
    sources = _feed_sources(spec)
    single = len(sources) <= 1
    # 每次尝试的超时上限：单份保持声明里的 timeout；多份每份封顶，避免一份挂起
    # 吃完整段预算。调用方给的 _timeout 另作整次调用的截止时间，见 _engine。
    req_timeout = timeout if single else min(timeout, _MULTI_SLICE_S)
    name = spec.get("_name", "") or spec.get("engine_id", "") or "rss_feed"
    langs = set(spec.get("langs") or [])
    mode = str(spec.get("feed_mode") or "hot").lower()
    min_ratio = float(spec.get("match_min_ratio", 0.34))
    snippet_max = int(spec.get("snippet_max", 300))
    hot_base = float(spec.get("hot_base_score", 0.55))
    # 部分站点（如 linux.do）的 Cloudflare 按 TLS 指纹拦 Python 客户端：
    # urllib 403、curl/curl_cffi 200。声明 tls_impersonate: true 的源走
    # curl_cffi 指纹伪造；其余源保持 urllib 路径，行为不变。
    tls_impersonate = bool(spec.get("tls_impersonate"))

    def _row(it: dict[str, Any], rank: int, score: float,
             label: str = "") -> dict[str, Any]:
        title = it["title"]
        if label:
            title = f"{label} · {title}"
        return {
            "title": title,
            "url": it["url"],
            "snippet": it["text"][:snippet_max],
            "source": name,
            "published_at": it["published_at"],
            "score": rank_score(score, rank),
        }

    def _load_one(url: str, one_timeout: float,
                  deadline: float | None = None) -> list[dict[str, Any]]:
        hit = _feed_cache.get(url)
        if hit and (time.monotonic() - hit[0]) < _FEED_TTL_S:
            return hit[1]
        disk_hit = _read_disk_feed(url)
        if disk_hit is not None:
            _feed_cache[url] = (time.monotonic(), disk_hit)
            return disk_hit
        if one_timeout <= 0:
            return []
        # 实测 lobste.rs 会偶发 TLS EOF，重试一次；仍失败只丢这一份。
        last_exc: Exception | None = None
        for attempt in (1, 2):
            attempt_to = one_timeout
            if deadline is not None:
                # 重试只吃这次调用剩下的时间：两个尝试各用满 one_timeout，
                # 一次调用的墙钟就是声明超时的两倍。
                left = deadline - time.monotonic()
                if left < _MIN_ATTEMPT_S:
                    break
                attempt_to = min(one_timeout, left)
            try:
                if tls_impersonate:
                    from http_client import HttpClient
                    client = HttpClient(timeout=attempt_to, max_retries=0)
                    resp = client.get_impersonated(
                        url, extra_headers={"User-Agent": _UA,
                                            "Accept": "*/*"})
                    if resp.get("status") != 200:
                        raise IOError(f"HTTP {resp.get('status')}")
                    raw = resp.get("text") or ""
                else:
                    req = urllib.request.Request(
                        url, headers={"User-Agent": _UA, "Accept": "*/*"})
                    with http_open(req, timeout=attempt_to, engine=name) as resp:
                        # utf-8-sig 去掉美联储 press_all.xml 开头的 BOM。
                        # ElementTree 见到 U+FEFF 会整份解析失败。
                        raw = resp.read().decode("utf-8-sig", "replace")
                items = _parse_feed(raw)
                _feed_cache[url] = (time.monotonic(), items)
                _write_disk_feed(url, items)
                return items
            except Exception as exc:
                last_exc = exc
        logger.warning("rss 种子失败 %s: %s", url, last_exc)
        return []

    @safe_search
    def _engine(query: str, n: int = 10, _timeout: float | None = None,
                **kwargs) -> list[dict[str, Any]]:
        # 热榜语义：种子即最新流，query 与语言守卫都不参与。
        # 「今日要闻」没有主题词，硬筛只会返回空。
        if mode == "hot":
            chosen = sources
            stamp = False
        else:
            # 引擎级 langs 不含 zh 时，纯中文查询整引擎放弃、一次都不下载。
            # 多份种子要让中文源留下，引擎级 langs 必须含 zh，逐份再筛。
            if langs and "zh" not in langs and _is_pure_cjk(query):
                return []
            chosen = [s for s in sources if _feed_relevant(query, s["langs"])]
            stamp = True
        if not chosen:
            return []

        # 调用方传入的 _timeout 是这次调用的预算（engines.search 已按「声明超时是
        # 硬上限」夹过，调度层另按单引擎预算 / 半开探测收紧传入）：
        #   - 多份种子：按剩余份数均分，一份挂起不吃完整段预算；
        #   - 单份：首试可用满预算（上限仍是声明值），重试只吃剩余量。
        # 此前单份完全不看它，两个尝试各用满声明值（12-15s），一次调用最坏 24-30s，
        # 调度层的单引擎预算（10s）与半开探测收紧（2s）对全部 25 个单份源失效
        # （2026-11-30 实测：cisa_alerts 传 timeout=2 跑了 10s，吃满整段调度预算）。
        deadline = None
        if _timeout:
            try:
                budget = float(_timeout)
            except (TypeError, ValueError):
                budget = 0.0
            if budget > 0:
                deadline = time.monotonic() + budget

        rows: list[tuple[dict[str, Any], str]] = []
        pending = list(chosen)
        while pending:
            src = pending.pop(0)
            if deadline is None:
                one_timeout = req_timeout
            else:
                left = deadline - time.monotonic()
                if left < _MIN_ATTEMPT_S:
                    break
                one_timeout = (min(req_timeout, left) if single
                               else min(req_timeout, left / (len(pending) + 1)))
            label = src["label"] if stamp else ""
            for it in _load_one(src["url"], one_timeout, deadline):
                rows.append((it, label))
        if not rows:
            return []

        if mode == "hot":
            return [_row(it, i, hot_base, label)
                    for i, (it, label) in enumerate(rows[:max(1, n)])]

        terms = _query_terms(query)
        if not terms:
            # 全是虚词（"the" / "latest news"）：没有可依据的主题词，
            # 返回空，不把整份种子当结果交出去。
            return []

        scored: list[tuple[float, int, dict[str, Any], str]] = []
        for rank, (it, label) in enumerate(rows):
            low = f"{it['title']} {it['text']}".lower()
            hits = sum(1 for t in terms if _term_hit(t, low))
            if not hits:
                continue
            ratio = hits / len(terms)
            if ratio < min_ratio:
                continue
            # 标题命中额外加权：正文顺带提到的词不如标题直指主题。
            # 用缓存里的原标题，不用加过出处前缀的那份。
            title_bonus = 0.15 if any(
                _term_hit(t, it["title"].lower()) for t in terms) else 0.0
            scored.append((ratio + title_bonus, rank, it, label))

        scored.sort(key=lambda x: (-x[0], x[1]))
        return [_row(it, rank_i, min(0.6 + score * 0.2, 0.85), label)
                for score, rank_i, it, label in scored[:n]]

    return _engine
