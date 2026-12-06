#!/usr/bin/env python3
"""serp_spec.py — SERP 提取选择器/搜索 URL 唯一来源（ego-search 内部共用）。"""
from __future__ import annotations
import json as _json
SEARCH_URLS = {
    "bing": "https://www.bing.com/search?q={q}",
    "baidu": "https://www.baidu.com/s?wd={q}",
    "google": "https://www.google.com/search?q={q}",
}
SERP_EXTRACT_TEMPLATE = r"""(() => {
  const configs = {
    bing: { item: 'li.b_algo', link: 'h2 a', snippet: '.b_caption p, p' },
    baidu: { item: "div#content_left div[class*='c-container'], div#content_left div.result", link: 'h3 a', snippet: ".c-abstract, [class*='content-right']" },
    google: { item: 'div.g, div[data-sncf]', link: 'a h3', snippet: 'div.VwiC3b, div[data-sncf]' }
  };
  const engine = %%ENGINE_JSON%%;
  const n = %%N%%;
  const cfg = configs[engine] || configs.bing;
  const items = [];
  const extractDate = (t) => {
    const m = t.match(/(20\d{2})[年\/\-\.](\d{1,2})[月\/\-\.](\d{1,2})/);
    if (m) return m[1] + '-' + String(m[2]).padStart(2,'0') + '-' + String(m[3]).padStart(2,'0');
    const m2 = t.match(/(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{4})/i);
    if (m2) { const mo={jan:'01',feb:'02',mar:'03',apr:'04',may:'05',jun:'06',jul:'07',aug:'08',sep:'09',oct:'10',nov:'11',dec:'12'}; return m2[3] + '-' + mo[m2[2].toLowerCase().slice(0,3)] + '-' + String(m2[1]).padStart(2,'0'); }
    const m3 = t.match(/(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2}),? (\d{4})/i);
    if (m3) { const mo={jan:'01',feb:'02',mar:'03',apr:'04',may:'05',jun:'06',jul:'07',aug:'08',sep:'09',oct:'10',nov:'11',dec:'12'}; return m3[3] + '-' + mo[m3[1].toLowerCase().slice(0,3)] + '-' + String(m3[2]).padStart(2,'0'); }
    return '';
  };
  document.querySelectorAll(cfg.item).forEach(el => {
    const a = el.querySelector(cfg.link);
    if (!a) return;
    const p = el.querySelector(cfg.snippet);
    const text = (el.innerText || '') + ' ' + (a.href || '');
    items.push({
      title: (a.innerText || '').trim(),
      url: a.href || '',
      snippet: (p ? p.innerText : '').trim().slice(0, 300),
      published_at: extractDate(text),
    });
  });
  if (!items.length) {
    document.querySelectorAll('h2 a, h3 a').forEach(a => {
      if (items.length >= n) return;
      items.push({ title: (a.innerText || '').trim(), url: a.href || '', snippet: '', published_at: extractDate((a.innerText || '') + ' ' + (a.href || '')) });
    });
  }
  return JSON.stringify(items.slice(0, n));
})()"""
READY_SELECTORS = {
    "bing": "li.b_algo",
    "baidu": "#content_left",
    "google": "div.g",
}

def build_serp_js(engine: str, n: int) -> str:
    """按引擎与条数生成 SERP 提取 IIFE（占位符注入的唯一入口）。"""
    return (SERP_EXTRACT_TEMPLATE
            .replace("%%ENGINE_JSON%%", _json.dumps(str(engine)))
            .replace("%%N%%", str(int(n))))
BODY_EXTRACT_TEMPLATE = r"""(() => {
  const max = %%CONTENT_MAX%%;
  const q = (sel) => document.querySelector(sel);
  const title = (q('h1') || {}).innerText || document.title || '';
  const candidates = ['article', '[role="main"]', '.article-content', '.post-content',
                      '.entry-content', '#content', '.content', 'main'];
  let best = null, bestLen = 0;
  for (const sel of candidates) {
    const el = q(sel);
    if (!el) continue;
    const len = (el.innerText || '').length;
    if (len > bestLen) { best = el; bestLen = len; }
  }
  const root = best || document.body;
  const clone = root.cloneNode(true);
  clone.querySelectorAll('nav, footer, header, aside, script, style, noscript, iframe, .ad, .ads, .banner, .comment, .recommend, .related, .share, .sidebar').forEach(n => n.remove());
  let content = clone.innerText || '';
  if (!content && document.body) content = document.body.innerText;
  return JSON.stringify({ title: (title || '').trim(), content: (content || '').slice(0, max), url: location.href });
})()"""

def build_body_js(content_max: int = 60_000) -> str:
    """按字符上限生成正文提取 IIFE（占位符注入唯一入口）。"""
    return BODY_EXTRACT_TEMPLATE.replace("%%CONTENT_MAX%%", str(int(content_max)))
