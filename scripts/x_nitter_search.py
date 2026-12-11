#!/usr/bin/env python3
"""X (Twitter) 关键词搜索（Nitter 公开实例免登录通道，零 Key）。

移植自 muse-xkit（MIT，https://github.com/Jonnyhlkw/muse-xkit）的 Nitter
搜索腿机制：实例池健康探针 + 30 分钟缓存排序、Latest/Top 双页签、
多词查询分解 + 全词覆盖打分、cursor 分页。不搬运其 FxEmbed/SearXNG/
Grok/Weir 通道——Argo 已有 fxtwitter（FxEmbed HTTP）与 twitter
（ego-browser 登录态）两腿，缺的只是免登录且不依赖单一上游的搜索腿。

出口：经 net_proxy.open_url（Argo 统一代理调度），每跳过 url_safety
SSRF 校验；重定向只允许 https 且同主机（与 http_curl 同口径）。
健康状态写 argo_paths.state_path("x_nitter_health.json")，原子写；
ARGO_NITTER_HOSTS 可覆盖内置实例池（逗号分隔主机名）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120 Safari/537.36")
_MAX_BODY = 5_000_000
_HEALTH_TTL_S = 1800
_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_BOT_MARKERS = ("anubis", "galadriel", "gandalf", "verifying you're not a bot",
                "proof-of-work", "just a moment", "cf-challenge")
_DEFAULT_HOSTS = [
    # 与 muse-xkit 同源实例池（2026-12-11 刷新）；实例月月翻牌，视为临时通道，
    # 运行时健康探针会重排；可用 ARGO_NITTER_HOSTS 覆盖。
    "nitter.mie.foundation", "nitter.netbub.com", "nitter.privacyredirect.com",
    "nitter.catsarch.com", "nitter.r4fo.com", "nitter.tiekoetter.is",
    "nitter.click", "nitter.ip6arpa.uk", "nitter.femboy.delivery",
    "nuku.trabun.org", "nitter.kareem.one", "nitter.pp.ua", "nitter.jaydenha.uk",
]


def _hosts() -> list[str]:
    raw = os.environ.get("ARGO_NITTER_HOSTS", "")
    hosts = [h.strip() for h in raw.split(",") if h.strip()]
    hosts = [h for h in hosts if _HOST_RE.match(h) and ".." not in h]
    return hosts or list(_DEFAULT_HOSTS)


def _strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = (text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", '"').replace("&#39;", "'").replace("&nbsp;", " "))
    return re.sub(r"\s+", " ", text).strip()


def _clean_text(text: str) -> str:
    try:
        from content_boundary import strip_boundary_markers
        return strip_boundary_markers(text)
    except Exception:
        return text


def _parse_count(raw: str) -> int:
    raw = (raw or "").strip()
    if not raw:
        return 0
    m = re.match(r"^([\d.]+)\s*([KMB])?$", raw)
    if not m:
        return 0
    try:
        val = float(m.group(1))
    except ValueError:
        return 0
    return int(val * {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(m.group(2) or "", 1))


def _parse_nitter_search(html_text: str) -> list[dict[str, Any]]:
    posts: list[dict[str, Any]] = []
    for chunk in re.split(r'class="timeline-item', html_text)[1:]:
        m_user = re.search(r'data-username="([^"]+)"', chunk)
        m_link = re.search(r'tweet-link" href="/[^"]+/status/(\d+)#m"', chunk)
        m_date = re.search(r'tweet-date"><a[^>]*title="([^"]+)"', chunk)
        m_text = re.search(r'class="tweet-content[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        if not (m_user and m_link):
            continue
        handle = m_user.group(1)
        if not _HANDLE_RE.match(handle):
            continue
        stats: dict[str, int] = {}
        for key, icon in (("replies", "icon-comment"), ("reposts", "icon-retweet"),
                          ("likes", "icon-heart"), ("views", "icon-views")):
            m = re.search(icon + r'" title=""></span>([^<]*)</div>', chunk)
            stats[key] = _parse_count(m.group(1) if m else "")
        posts.append({
            "handle": handle, "id": m_link.group(1),
            "date": m_date.group(1) if m_date else "",
            "text": _clean_text(_strip_html(m_text.group(1) if m_text else "")),
            "stats": stats,
            "url": f"https://x.com/{handle}/status/{m_link.group(1)}",
        })
    return posts


def _classify_page(code: int, text: str) -> str:
    if code == 0:
        return "transport"
    if code != 200:
        return f"http-{code}"
    low = (text or "").lower()
    if any(m in low for m in _BOT_MARKERS):
        return "bot-wall"
    if "no items found" in low:
        return "empty"
    return "ok"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止 opener 自动跟重定向：3xx 交回 _safe_fetch 手工逐跳校验。

    urllib 默认跟随重定向且不查目标主机——跨主机跳转能绕过同主机守卫，
    故必须关掉自动跟随（与 http_curl「curl 自身不跟、Python 侧安全跟随」同口径）。
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _open_no_redirect(req: urllib.request.Request, url: str, timeout: float):
    """代理感知（net_proxy 唯一真源）+ 禁自动重定向的 opener.open。"""
    handlers: list[Any] = [_NoRedirectHandler()]
    try:
        from net_proxy import explicit_direct, resolve_proxy
        px = resolve_proxy(url, include_standard_env=False)
        if px:
            scheme = urllib.parse.urlparse(url).scheme or "https"
            handlers.append(urllib.request.ProxyHandler({scheme: px}))
        elif explicit_direct(url):
            handlers.append(urllib.request.ProxyHandler({}))
    except Exception:
        pass  # 解析失败按默认 opener（环境代理）走，不阻断主路径
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _safe_fetch(url: str, timeout: float) -> tuple[int, str]:  # noqa: C901 - 跳数循环内含打开/重定向/读体三段
    """GET 一页：SSRF 校验 + 同主机 https 重定向跟随 + 5MB 上限。

    返回 (http_code, body)；校验不过或传输失败返回 (0, "")。
    """
    want_host = urllib.parse.urlparse(url).netloc
    cur = url
    for _hop in range(6):
        try:
            from url_safety import check_url
            ok, _reason = check_url(cur)
            if not ok:
                return 0, ""
            if urllib.parse.urlparse(cur).scheme != "https":
                return 0, ""
            req = urllib.request.Request(
                cur, headers={"User-Agent": _UA, "Accept": "text/html,*/*"})
            try:
                resp = _open_no_redirect(req, cur, timeout)
            except urllib.error.HTTPError as e:
                code = int(e.code or 0)
                if code in (301, 302, 303, 307, 308):
                    loc = e.headers.get("Location", "") if e.headers else ""
                    try:
                        e.close()
                    except Exception:
                        pass
                    if not loc:
                        return code, ""
                    dest = urllib.parse.urljoin(cur, loc)
                    dp = urllib.parse.urlparse(dest)
                    if dp.scheme != "https" or dp.netloc != want_host:
                        return 0, ""  # 重定向到外主机不跟（防 SSRF 拐带）
                    cur = dest
                    continue
                return code, ""
            with resp:
                code = int(getattr(resp, "status", 200) or 200)
                if code != 200:
                    return code, ""
                try:
                    raw = resp.read(_MAX_BODY + 1)
                except Exception:
                    return 0, ""
                if len(raw) > _MAX_BODY:
                    raw = raw[:_MAX_BODY]
                return 200, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return int(e.code or 0), ""
        except Exception:
            return 0, ""
    return 0, ""


# ---------------- 健康状态（30 分钟缓存，文件原子写） ----------------

def _health_path():
    try:
        import argo_paths
        return argo_paths.state_path("x_nitter_health.json")
    except Exception:
        from pathlib import Path
        return Path.home() / ".cache" / "unified-search" / "x_nitter_health.json"


def _load_health() -> dict[str, Any]:
    try:
        data = json.loads(_health_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_health(health: dict[str, Any]) -> None:
    try:
        import argo_paths
        argo_paths.atomic_write_json(_health_path(), health, indent=None)
    except Exception:
        pass  # 缓存是加速层，写失败不影响功能


def _probe_timeout(deadline: float) -> float:
    """探活单次超时：预算内至多 8s（xkit 原为 4s；本机并发下 4s 误判率过高）。"""
    try:
        from engine_budget import clamp_timeout
        return max(1.0, min(8.0, clamp_timeout(8.0), max(0.5, deadline - time.time())))
    except Exception:
        return max(1.0, min(8.0, max(0.5, deadline - time.time())))


def _probe_instance(host: str, timeout: float = 8.0) -> str:
    code, text = _safe_fetch(f"https://{host}/", timeout=timeout)
    cls = _classify_page(code, text)
    if cls == "ok" and len(text) < 1000:
        return "unknown"
    if code in (401, 403, 429):
        return "bot-wall"
    return cls


def _ordered_hosts(deadline: float) -> list[str]:
    hosts = _hosts()
    health = _load_health()
    now = time.time()
    stale = [h for h in hosts if now - float((health.get(h) or {}).get("ts", 0) or 0) > _HEALTH_TTL_S]
    if stale:
        pt = _probe_timeout(deadline)
        try:
            from engine_budget import propagate
            # propagate 绑预算截止时间到子线程；漏透传时探活被预算闸误杀（首次实测根因）。
            probe = propagate(lambda h: _probe_instance(h, pt))
        except Exception:
            probe = lambda h: _probe_instance(h, pt)  # noqa: E731
        with ThreadPoolExecutor(max_workers=min(8, len(stale))) as ex:
            results = list(ex.map(probe, stale))
        for host, status in zip(stale, results):
            health[host] = {"status": status, "ts": time.time()}
        _save_health(health)
    rank = {"ok": 0, "unknown": 1, "empty": 1}
    return sorted(hosts, key=lambda h: (rank.get((health.get(h) or {}).get("status"), 2), hosts.index(h)))


def _mark_degraded(host: str, status: str) -> None:
    try:
        health = _load_health()
        health[host] = {"status": status, "ts": time.time()}
        _save_health(health)
    except Exception:
        pass


def _cursor_of(html_text: str) -> str | None:
    # 真实页结构：<div class="show-more"><a class="... " href="...cursor=...">
    # class 后允许其他属性（xkit/scrape 共用同一截取口径）。
    m = re.search(r'class="show-more"[^>]*>\s*<a [^>]*href="([^"]+)"', html_text)
    if not m:
        m = re.search(r'class="show-more"[^>]*>\s*<a href="([^"]+)"', html_text)
    if not m:
        return None
    href = m.group(1).replace("&amp;", "&")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
    cur = (q.get("cursor") or [None])[0]
    return cur if cur and re.fullmatch(r"[A-Za-z0-9_.\-]{1,400}", cur) else None


def _search_page(host: str, query: str, tab: str, page_timeout: float,
                 cursor: str | None = None) -> tuple[list[dict[str, Any]], str, str | None]:
    """一页搜索。tab：tweets=Latest，top=Top。"""
    params = {"f": tab, "q": query}
    if cursor:
        params["cursor"] = cursor
    url = f"https://{host}/search?" + urllib.parse.urlencode(params)
    code, text = _safe_fetch(url, timeout=page_timeout)
    if code != 200:
        return [], _classify_page(code, text), None
    posts = _parse_nitter_search(text)
    if posts:
        return posts, "ok", _cursor_of(text)
    cls = _classify_page(code, text)
    return [], ("parse-miss" if cls == "ok" else cls), None


_STOP_BIGRAMS = frozenset({
    "推特", "大家", "怎么", "么看", "看法", "评价", "讨论", "网友", "评论", "观点", "怎么说",
})
_CJK_RUN_RE = re.compile(r"[぀-ヿ가-힣一-鿿]{2,}")


def _decompose_terms(query: str) -> list[str]:
    """拆词：算子词（lang:/from:/since: 等）丢弃——访客索引对算子查询返空。

    整句无空格中文查询（如「推特上怎么看人工智能」）按 2-gram 展开再
    剔停用词，否则访客索引按整句查必空（实测）。已有空格的多词查询
    保持原拆分；分解词只用于回退合并打分，不改原查询直查路径。
    """
    terms = [t for t in re.split(r"\s+", (query or "").strip()) if t]
    terms = [t for t in terms if not re.match(r"^[a-z_]+:", t)]
    if len(terms) == 1 and _CJK_RUN_RE.search(terms[0]):
        run = terms[0]
        grams = [run[i:i + 2] for i in range(len(run) - 1)]
        terms = [g for g in grams if g not in _STOP_BIGRAMS] or terms

    def rank(term: str) -> tuple[int, int]:
        cjk = 1 if re.search(r"[぀-ヿ가-힣一-鿿]", term) else 0
        return (cjk, len(term))

    return sorted(terms, key=rank, reverse=True)


def _term_score(post: dict[str, Any], terms: list[str]) -> int:
    text = (post.get("text") or "").lower()
    return sum(1 for t in terms if t.lower() in text)


def _short_phrases(query: str) -> list[str]:
    """整句中文查询的短语回退词：尾部话题段优先，去掉整句。

    「推特上怎么看人工智能」实测：整句直查空、2-gram 分解无相关性；
    子串「人工智能」直查 24 条。回退取查询尾部的连续话题段，而非
    逐字 bigram，也非整句（整句必空）。整句由主直查路径负责。
    """
    raw = (query or "").strip()
    runs = _CJK_RUN_RE.findall(raw)
    phrases: list[str] = []
    for run in runs:
        # 长串取尾段（话题常在句末）；短串（<8 字）整段即话题
        cand = run[-4:] if len(run) >= 8 else run
        if len(cand) >= 2 and cand not in phrases and cand != raw and cand != run[:4]:
            phrases.append(cand)
        elif len(cand) >= 2 and cand not in phrases and cand != raw:
            phrases.append(cand)
    # 去整句与前缀停用段，只留尾部话题
    return [p for p in phrases if p != raw.strip()][:2]


def _decomposed(host: str, query: str, count: int, deadline: float,
                page_timeout: float) -> tuple[list[dict[str, Any]], bool]:
    """回退：短语直查优先（整句场景），多词再用分解合并打分。

    整句中文：先查最长短语/尾部话题段，命中即返回（实测「人工智能」24 条）；
    无短语或短语全空时才按分解词分别查、合并按全词覆盖打分。
    """
    score_terms = _decompose_terms(query)
    collected: dict[str, dict[str, Any]] = {}
    for phrase in _short_phrases(query)[:2]:
        if time.time() > deadline:
            break
        posts, cls, cursor = _search_page(host, phrase, "tweets", page_timeout)
        if cls != "ok":
            continue
        for p in posts:
            collected.setdefault(p["id"], p)
        if collected:
            break
    if collected:
        ranked = sorted(collected.values(), key=lambda p: -_term_score(p, score_terms))
        full = bool(ranked) and score_terms and _term_score(ranked[0], score_terms) == len(score_terms)
        return ranked[:count], bool(full)
    terms = _decompose_terms(query)
    if len(terms) < 2:
        return [], False
    for term in terms[:2]:
        cursor: str | None = None
        for _page in range(3):
            if time.time() > deadline:
                break
            posts, cls, cursor = _search_page(host, term, "tweets", page_timeout, cursor)
            for p in posts:
                collected.setdefault(p["id"], p)
            if cls != "ok" or not cursor:
                break
    if not collected:
        return [], False
    ranked = sorted(collected.values(), key=lambda p: -_term_score(p, terms))
    full = bool(ranked) and _term_score(ranked[0], terms) == len(terms)
    return ranked[:count], full


def _remaining(deadline: float) -> float:
    return deadline - time.time()


def _page_timeout(deadline: float, cap: float = 12.0) -> float:
    try:
        from engine_budget import clamp_timeout
        return max(0.5, min(cap, clamp_timeout(cap)))
    except Exception:
        return max(0.5, min(cap, _remaining(deadline)))


def search_nitter(query: str, count: int = 10, budget_s: float = 18.0) -> tuple[list[dict[str, Any]], str, str]:
    """免登录搜索：健康实例轮换直查 → 全空时短语/分解回退。

    返回 (posts, instance_host, mode)；全灭返回 ([], "", "")。
    budget_s 是本腿墙钟上限（默认 18s；深搜可经 --budget 放宽到桥接上限）。
    实例可用性分钟级漂移（mie 同词先后 24 条/超时），失败快速落下一腿，
    不在单腿上死磕——Argo 多腿并行/串行兜底才是此腿的定位。
    """
    # 预算起点须在偏好序（探活）之前：探活耗时算进本腿总预算，
    # 否则首查总延迟 = 探活 + 搜索两段预算叠加（首次实测 90s+ 根因）。
    deadline = time.time() + max(5.0, budget_s)
    terms = _decompose_terms(query)
    multi = len(terms) >= 2
    ordered = _ordered_hosts(deadline)
    health = _load_health()
    live = [h for h in ordered if (health.get(h) or {}).get("status") in ("ok", "unknown", "empty")]
    # 两轮轮换（探活状态是「刚才的提示」不是「搜索的判决」）：
    # 第一轮试健康优先的前 4 个；全灭再按池序兜底试其余实例——
    # 探活 GET / 的可达性与搜索端点可达性本就可能不一致（实测 mie 探活
    # transport 但搜索 27 条）。每轮内失败即换实例，墙钟由 deadline 夹住。
    # 每实例只试一次：整句空结果在同实例换 Top/分解多半仍空（实测整句直查
    # 24 条 vs 分解 0 条——分解只救多词空格查询）。轮换预算花在换实例上，
    # 不在单实例上重复烧。空结果不标 degraded（实例没死，是查询不对）。
    candidates = list(dict.fromkeys(
        (live + [h for h in ordered if h not in live] + ordered[:2])[:6]))
    # 单实例单发到此为止；transport（超时/连接失败）不立刻雪藏——同一实例
    # 慢查询常是瞬时抖动，上轮探活 transport 的 mie 照样能出 25 条。
    # 全部候选无果后，在候选序首个实例上补一次整句分解回退（多词/整句
    # 中文查询访客索引返空的经典形态）；分解也在已有预算内，不新开预算。
    seen_empty = 0
    for host in candidates:
        if time.time() > deadline:
            break
        posts, cls, cursor = _search_page(host, query, "tweets", _page_timeout(deadline))
        if cls == "ok":
            while len(posts) < count and cursor and time.time() < deadline:
                more, cls2, cursor = _search_page(host, query, "tweets", _page_timeout(deadline), cursor)
                if cls2 != "ok":
                    break
                posts += more
            return posts[:count], host, "latest"
        if cls == "empty":
            seen_empty += 1
            continue
    # 整句直查全空/全败时短语回退：轮换候选各试短语（实测「智能」3.8s 出 25 条，
    # 「人工」12s 超时——同实例不同词延迟差 3 倍，逐实例试短语才稳）。
    # 直查已证明实例可达（empty）或候选未试满预算时执行；预算内为止。
    if multi and time.time() < deadline:
        for host in candidates:
            posts, _full = _decomposed(host, query, count, deadline, _page_timeout(deadline))
            if posts:
                return posts, host, "decomposed"
            if time.time() > deadline:
                break
    return [], "", ""


def _to_rows(posts: list[dict[str, Any]], instance: str, mode: str) -> list[dict[str, Any]]:
    rows = []
    for p in posts:
        text = (p.get("text") or "").strip()
        stats = p.get("stats") or {}
        rows.append({
            "title": (text[:100] + ("..." if len(text) > 100 else "")) or f"Tweet {p['id']}",
            "url": p["url"],
            "snippet": text[:300],
            "source": "x_nitter",
            "published_at": p.get("date") or None,
            "social_meta": {
                "platform": "twitter",
                "content_type": "tweet",
                "id": p["id"],
                "author": p["handle"],
                "likes": stats.get("likes", 0),
                "reposts": stats.get("reposts", 0),
                "replies": stats.get("replies", 0),
                "views": stats.get("views", 0),
                "provider": "nitter",
                "instance": instance,
                "search_mode": mode,
            },
        })
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="argo x-nitter",
        description="X (Twitter) 关键词搜索（Nitter 公开实例，免登录）")
    ap.add_argument("query", help="搜索词；多词查询访客索引返空时自动分解")
    ap.add_argument("-n", "--n", type=int, default=10, help="最多返回条数（默认 10）")
    ap.add_argument("--budget", type=float, default=18.0, help="本腿墙钟上限秒（默认 18，深搜可放宽）")
    ap.add_argument("--json", action="store_true", help="JSON 数组输出（供引擎桥接）")
    args = ap.parse_args(argv)
    query = (args.query or "").strip()
    if not query:
        print("x_nitter_search: 搜索词为空", file=sys.stderr)
        return 1
    try:
        posts, instance, mode = search_nitter(query, max(1, args.n), budget_s=args.budget)
    except Exception as exc:  # 引擎语义：失败走 stderr + 非零退出，由桥接层判失败
        print(f"x_nitter_search: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    rows = _to_rows(posts, instance, mode)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    if not rows:
        print(f"x_nitter_search: 「{query}」无结果（通道：{instance or '全部实例失败'}）", file=sys.stderr)
        return 0
    for i, r in enumerate(rows, 1):
        meta = r.get("social_meta") or {}
        print(f"### {i}. {r['title']}")
        print(f"- **URL**: {r['url']}")
        print(f"- @{meta.get('author', '')} · {r.get('published_at') or ''} · "
              f"渠道 nitter:{instance} mode={mode}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
