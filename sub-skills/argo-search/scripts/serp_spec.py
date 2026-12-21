#!/usr/bin/env python3
"""serp_spec.py — 任意网站与 AI 平台检索规格、通用提取器与 URL 规范唯一真源。"""
from __future__ import annotations
import base64, json as _json, urllib.parse, urllib.request
from typing import Any
try: from net_proxy import open_url as _open_url
except ImportError: _open_url = urllib.request.urlopen  # type: ignore[assignment]
SEARCH_URLS: dict[str, str] = {
    "bing": "https://www.bing.com/search?q={q}", "baidu": "https://www.baidu.com/s?wd={q}", "google": "https://www.google.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}", "kagi": "https://kagi.com/search?q={q}", "sogou": "https://www.sogou.com/web?query={q}",
    "github": "https://github.com/search?q={q}&type=repositories", "reddit": "https://www.reddit.com/search/?q={q}",
    "zhihu": "https://www.zhihu.com/search?type=content&q={q}", "xiaohongshu": "https://www.xiaohongshu.com/search_result?keyword={q}",
    "bilibili": "https://search.bilibili.com/all?keyword={q}", "weibo": "https://s.weibo.com/weibo?q={q}",
    "x": "https://x.com/search?q={q}&src=typed_query", "xueqiu": "https://xueqiu.com/k?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}", "arxiv": "https://arxiv.org/search/?query={q}&searchtype=all",
    "stackoverflow": "https://stackoverflow.com/search?q={q}", "hackernews": "https://hn.algolia.com/?q={q}",
    "pypi": "https://pypi.org/search/?q={q}", "npm": "https://www.npmjs.com/search?q={q}",
    "huggingface": "https://huggingface.co/search/full-text?q={q}", "douban": "https://www.douban.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}", "juejin": "https://juejin.cn/search?query={q}",
    "v2ex": "https://www.v2ex.com/search?q={q}", "wechat": "https://weixin.sogou.com/weixin?type=2&query={q}",
}
AI_PLATFORMS: dict[str, tuple[str, bool]] = {
    "perplexity": ("https://www.perplexity.ai/search?q={q}", True), "phind": ("https://www.phind.com/search?q={q}", True),
    "chatgpt": ("https://chatgpt.com/?q={q}", True), "metaso": ("https://metaso.cn/", False),
    "deepseek": ("https://chat.deepseek.com/", False), "kimi": ("https://www.kimi.com/", False),
    "claude": ("https://claude.ai/new", False), "doubao": ("https://www.doubao.com/chat/", False),
    "yuanbao": ("https://yuanbao.tencent.com/", False), "gemini": ("https://gemini.google.com/app", False), "grok": ("https://grok.com/", False),
}
PLATFORM_ALIASES = {"ddg": "duckduckgo", "xhs": "xiaohongshu", "bili": "bilibili", "twitter": "x", "yt": "youtube", "so": "stackoverflow", "hn": "hackernews", "hf": "huggingface", "wiki": "wikipedia", "gpt": "chatgpt", "ds": "deepseek", "pplx": "perplexity"}
# 就绪选择器：每平台一个「结果已渲染」信号，等到即采，避免跑满轮询回路（19 个无等待的站原先等满 17 秒）
READY_SELECTORS = {
    "bing": "li.b_algo", "baidu": "#content_left", "google": "div.g", "github": "[data-testid='results-list'], .repo-list",
    "arxiv": "li.arxiv-result", "wikipedia": ".mw-search-results, #mw-content-text", "hackernews": ".Story_title",
    "duckduckgo": ".result, .web-result", "kagi": ".result, .search-result", "sogou": ".results div.vrwrap, #results .vr-1",
    "reddit": "shreddit-post, [data-testid='post-content']", "zhihu": ".ContentItem", "xiaohongshu": ".feeds-page, .note-item, section[data-sr-top]",
    "bilibili": ".bili-video-card", "weibo": ".card-wrap, [class*='card-wrap']", "x": "article[data-testid='tweet']",
    "xueqiu": ".status-list, .timeline__item, [class*='quote']", "youtube": "ytd-video-renderer",
    "stackoverflow": ".s-post-summary", "pypi": ".package-snippet__name, [class*='package-snippet']",
    "npm": "a[href*='/package/']", "huggingface": "[class*='dataset'] a, a[href*='/models/']",
    "douban": ".result li, li.subject-item", "juejin": ".entry", "v2ex": ".cell", "wechat": ".txt-info, .news-list li",
}
FAST_ASSET_BLOCK_ENGINES = frozenset({"bing", "baidu", "google", "duckduckgo", "sogou", "arxiv", "wikipedia", "pypi", "v2ex", "wechat"})
BLOCKED_ASSET_URLS = ["*.png", "*.jpg", "*.jpeg", "*.gif", "*.webp", "*.svg", "*.ico", "*.woff*", "*.ttf", "*.mp4", "*.webm", "*.css"]
DIRECT_API_SPECS: dict[str, tuple[str, Any]] = {
    "github": ("https://api.github.com/search/repositories?q={q}&per_page={n}", lambda d, n: [{"title": r.get("full_name", ""), "url": r.get("html_url", ""), "snippet": (r.get("description") or "")[:300], "published_at": (r.get("updated_at") or "")[:10]} for r in (d.get("items") or [])[:n]]),
    "wikipedia": ("https://en.wikipedia.org/w/api.php?action=opensearch&search={q}&limit={n}&format=json", lambda d, n: [{"title": t, "url": u, "snippet": s[:300], "published_at": ""} for t, s, u in zip(d[1], d[2], d[3])][:n] if isinstance(d, list) and len(d) >= 4 else []),
    "npm": ("https://registry.npmjs.org/-/v1/search?text={q}&size={n}", lambda d, n: [{"title": o["package"]["name"], "url": o["package"]["links"]["npm"], "snippet": (o["package"].get("description") or "")[:300], "published_at": (o["package"].get("date") or "")[:10]} for o in (d.get("objects") or [])[:n]]),
    "stackoverflow": ("https://api.stackexchange.com/2.3/search/advanced?order=desc&sort=relevance&q={q}&site=stackoverflow&pagesize={n}", lambda d, n: [{"title": r.get("title", ""), "url": r.get("link", ""), "snippet": "", "published_at": ""} for r in (d.get("items") or [])[:n]]),
    "hackernews": ("https://hn.algolia.com/api/v1/search?query={q}&hitsPerPage={n}", lambda d, n: [{"title": h.get("title") or h.get("story_title") or "", "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID', '')}", "snippet": "", "published_at": (h.get("created_at") or "")[:10]} for h in (d.get("hits") or [])[:n]]),
    "huggingface": ("https://huggingface.co/api/models?search={q}&limit={n}", lambda d, n: [{"title": r.get("id", ""), "url": f"https://huggingface.co/{r.get('id', '')}", "snippet": "", "published_at": (r.get("lastModified") or "")[:10]} for r in (d if isinstance(d, list) else [])[:n]]),
}
def direct_api_search(name: str, query: str, n: int = 8, timeout: float = 3.5) -> dict[str, Any] | None:
    """Tier-0 结构化 API 直取（零浏览器开销）；失败或空结果返回 None 由调用方自动升级浏览器。"""
    if (spec := DIRECT_API_SPECS.get(name)) is None: return None
    url = spec[0].format(q=urllib.parse.quote(query), n=max(1, min(int(n), 20)))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "argo-search/2.1", "Accept": "application/json"})
        with _open_url(req, timeout=timeout) as resp: data = _json.loads(resp.read().decode("utf-8", errors="replace"))
        items = [it for it in spec[1](data, n) if it.get("url") and it.get("title")]
        return {"name": name, "mode": "direct_api", "url": url, "title": f"{name} API", "results": items} if items else None
    except Exception: return None
def decode_redirect_url(url: str) -> str:
    if not url or "bing.com/ck/a" not in url: return url
    u = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("u", [""])[0]
    if u.startswith("a1") and len(u) > 2:
        try:
            if (d := base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode("utf-8", errors="strict")).startswith(("http://", "https://")): return d
        except Exception: pass
    return url
def resolve_target(target: str, query: str) -> dict[str, Any]:
    raw = (target or "bing").strip(); key = PLATFORM_ALIASES.get(raw.lower(), raw.lower()); q_enc = urllib.parse.quote(query)
    if key in AI_PLATFORMS:
        tmpl, seeded = AI_PLATFORMS[key]
        return {"name": key, "mode": "ai", "url": tmpl.format(q=q_enc) if seeded else tmpl, "url_seeded": seeded, "block_assets": False, "ready_selector": ""}
    if key in SEARCH_URLS: return {"name": key, "mode": "serp", "url": SEARCH_URLS[key].format(q=q_enc), "url_seeded": True, "block_assets": key in FAST_ASSET_BLOCK_ENGINES, "ready_selector": READY_SELECTORS.get(key, "")}
    url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"; host = urllib.parse.urlparse(url).hostname or raw
    if "{q}" in raw: return {"name": host, "mode": "serp", "url": url.replace("{q}", q_enc), "url_seeded": True, "block_assets": False, "ready_selector": ""}
    return {"name": host, "mode": "interactive", "url": url, "url_seeded": False, "block_assets": False, "ready_selector": ""}
def list_platforms() -> dict[str, list[str]]: return {"search": sorted(SEARCH_URLS), "ai": sorted(AI_PLATFORMS), "aliases": sorted(PLATFORM_ALIASES)}
SERP_EXTRACT_TEMPLATE = r"""(() => {
  const configs = {
    bing: { item: 'li.b_algo', link: 'h2 a', snippet: '.b_caption p, p' },
    baidu: { item: "div#content_left div[class*='c-container'], div#content_left div.result", link: 'h3 a', snippet: ".c-abstract, [class*='content-right']" },
    google: { item: 'div.g, div[data-sncf]', link: 'a h3', snippet: 'div.VwiC3b, div[data-sncf]' },
    zhihu: { item: '.ContentItem', link: 'a', snippet: '.RichContent, .ContentItem-excerpt, .RichText' },
    duckduckgo: { item: '.result, .web-result', link: 'h2 a', snippet: '.result__snippet' },
    kagi: { item: '.result, .search-result', link: 'a', snippet: '.abstract, .snippet' },
    sogou: { item: '.results .vrwrap, .vr-1', link: 'h3 a', snippet: '.str_info, .str-text' },
    github: { item: "[data-testid='results-list'] div, .repo-list li", link: 'a', snippet: 'p' },
    reddit: { item: 'shreddit-post, [data-testid="post-content"]', link: 'a', snippet: 'p' },
    xiaohongshu: { item: '.note-item, section[data-sr-top]', link: 'a.title, a[href*="/search_result/"]', title: 'a.title, .title', snippet: '.author, .name, p' },
    bilibili: { item: '.bili-video-card', link: '.bili-video-card__info--tit a, a[href*="/video/"]', title: '.bili-video-card__info--tit, .bili-video-card__info--rightTitle', snippet: '.bili-video-card__info--author, .bili-video-card__info--desc' },
    weibo: { item: '.card-wrap', link: 'a', snippet: '.txt, p' },
    x: { item: "article[data-testid='tweet']", link: 'a', snippet: "div[data-testid='tweetText']" },
    xueqiu: { item: '.status-list li, .timeline__item', link: 'a', snippet: 'p, .status-content' },
    youtube: { item: 'ytd-video-renderer', link: '#video-title, a#video-title-link', snippet: '#description-text, ytd-video-meta-block' },
    arxiv: { item: 'li.arxiv-result', link: 'p.title a', snippet: '.abstract-full, .abstract-short' },
    stackoverflow: { item: '.s-post-summary, .question-summary', link: 'h3 a, .s-link', snippet: '.s-post-summary--content-excerpt, .excerpt' },
    hackernews: { item: '.Story_title', link: 'a', snippet: '.subtext' },
    pypi: { item: '.package-snippet', link: 'a', snippet: '.package-snippet__description' },
    npm: { item: "a[href*='/package/']", link: 'a', snippet: 'p' },
    huggingface: { item: "a[href*='/models/'], a[href*='/datasets/'], [class*='dataset'] a", link: 'a', snippet: 'p' },
    douban: { item: '.result li, li.subject-item', link: 'a', snippet: '.content p, p' },
    wikipedia: { item: '.mw-search-result', link: 'a', snippet: '.searchresult' },
    juejin: { item: '.entry', link: 'a', snippet: '.content-wrapper, p' },
    v2ex: { item: '.cell', link: 'a.item_title', snippet: '.topic-content, p' },
    wechat: { item: '.news-list li, .txt-info', link: 'a', snippet: 'p, .txt-info p' }
  };
  const engine = %%ENGINE_JSON%%; const n = %%N%%;
  const decodeUrl = (u) => {
    try { if (u && u.includes('bing.com/ck/a')) { const p = new URL(u).searchParams.get('u') || ''; if (p.startsWith('a1')) { const b = p.slice(2).replace(/-/g, '+').replace(/_/g, '/'); const d = atob(b + '='.repeat((4 - b.length % 4) % 4)); if (/^https?:\/\//.test(d)) return d; } } } catch {}
    return u || '';
  };
  const mo = {jan:'01',feb:'02',mar:'03',apr:'04',may:'05',jun:'06',jul:'07',aug:'08',sep:'09',oct:'10',nov:'11',dec:'12'};
  const extractDate = (t) => {
    let m = t.match(/(20\d{2})[年\/\-\.](\d{1,2})[月\/\-\.](\d{1,2})/);
    if (m) return `${m[1]}-${String(m[2]).padStart(2,'0')}-${String(m[3]).padStart(2,'0')}`;
    if ((m = t.match(/(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{4})/i))) return `${m[3]}-${mo[m[2].toLowerCase().slice(0,3)]}-${String(m[1]).padStart(2,'0')}`;
    if ((m = t.match(/(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2}),? (\d{4})/i))) return `${m[3]}-${mo[m[1].toLowerCase().slice(0,3)]}-${String(m[2]).padStart(2,'0')}`;
    return '';
  };
  const items = [], seen = new Set();
  const push = (title, href, snippet, rawText) => {
    const url = decodeUrl(href), t = (title || '').replace(/\s+/g, ' ').trim();
    if (!url || !/^https?:\/\//.test(url) || t.length < 2 || seen.has(url)) return;
    seen.add(url);
    items.push({ title: t.slice(0, 200), url, snippet: (snippet || '').replace(/\s+/g, ' ').trim().slice(0, 300), published_at: extractDate((rawText || t) + ' ' + url) });
  };
  const cfg = configs[engine];
  if (cfg) document.querySelectorAll(cfg.item).forEach(el => {
    const a = el.querySelector(cfg.link), anchor = a ? (a.tagName === 'A' ? a : a.closest('a')) : null;
    if (!anchor) return;
    const tEl = cfg.title ? el.querySelector(cfg.title) : null;
    const title = (tEl && (tEl.getAttribute('title') || tEl.innerText)) || a.getAttribute('title') || a.innerText || anchor.innerText;
    const p = el.querySelector(cfg.snippet);
    push(title, anchor.href, p ? p.innerText : '', el.innerText || '');
  });
  if (!items.length) {
    // 通用假结果过滤：导航页签（当前搜索页同 host+path 加 type= 参数，如知乎综合/用户/论文、
    // 豆瓣「全部」）与当前页同源同路径，SPA 渲染完成前回退会先抓到它们。统一在此剔除，
    // 免得每加一个平台就再写一份 _looks_real 变体。
    const curPath = location.pathname, curHost = location.hostname;
    const root = document.querySelector('main, [role="main"], #content, #search, .search-results') || document.body;
    root.querySelectorAll('article a[href], [role="listitem"] a[href], h1 a[href], h2 a[href], h3 a[href], h4 a[href], li a[href]').forEach(a => {
      if (items.length >= n * 2 || a.closest('nav, header, footer, aside')) return;
      try { const u = new URL(a.getAttribute('href') || '', location.href);
        if (u.hostname === curHost && u.pathname === curPath) return; } catch {}
      const box = a.closest('article, li, [role="listitem"], section, div');
      push(a.innerText, a.href, box ? (box.innerText || '').replace(a.innerText || '', '') : '', box ? box.innerText : a.innerText);
    });
  }
  return JSON.stringify(items.slice(0, n));
})()"""
def build_serp_js(engine: str, n: int) -> str:
    return SERP_EXTRACT_TEMPLATE.replace("%%ENGINE_JSON%%", _json.dumps(str(engine))).replace("%%N%%", str(int(n)))
BODY_EXTRACT_TEMPLATE = r"""(() => {
  const max = %%CONTENT_MAX%%, q = (s) => document.querySelector(s);
  const title = (q('h1') || {}).innerText || document.title || '';
  const candidates = ['article', '[role="main"]', '.article-content', '.post-content', '.entry-content', '#content', '.content', 'main'];
  let best = null, bestLen = 0;
  for (const sel of candidates) { const el = q(sel); if (el && (el.innerText || '').length > bestLen) { best = el; bestLen = el.innerText.length; } }
  const clone = (best || document.body).cloneNode(true);
  clone.querySelectorAll('nav, footer, header, aside, script, style, noscript, iframe, .ad, .ads, .banner, .comment, .recommend, .related, .share, .sidebar').forEach(n => n.remove());
  return JSON.stringify({ title: title.trim(), content: (clone.innerText || (document.body ? document.body.innerText : '') || '').slice(0, max), url: location.href });
})()"""
def build_body_js(content_max: int = 60_000) -> str:
    return BODY_EXTRACT_TEMPLATE.replace("%%CONTENT_MAX%%", str(int(content_max)))
