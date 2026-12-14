#!/usr/bin/env python3
"""Reddit 搜索引擎"""
import html as _html
import json, re, subprocess, urllib.parse
import xml.etree.ElementTree as ET
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from search_outcome import make_error_outcome  # noqa: E402
from net_proxy import http_get  # noqa: E402
from engines_http import UA  # noqa: E402
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
def _strip_html(raw: str) -> str: text = re.sub(r"<[^>]+>", " ", raw or ""); return _html.unescape(re.sub(r"\s+", " ", text)).strip()
def search_reddit_api(query: str, n: int = 5) -> list[dict]:
    """通过 Reddit RSS（Atom）搜索"""
    url = (f"https://www.reddit.com/search.rss?q={urllib.parse.quote(query)}" f"&sort=relevance&limit={n}")
    try:
        body, _ = http_get(url, {"User-Agent": UA}, timeout=10)
        return _parse_reddit_rss(body, n)
    except Exception as e:
        return make_error_outcome("reddit", f"reddit {type(e).__name__}: {e}", source="reddit")
def _parse_reddit_rss(body: bytes, n: int) -> list[dict]:
    root = ET.fromstring(body.decode("utf-8", errors="replace")); results = []
    for entry in root.findall("atom:entry", _ATOM_NS)[:n]:
        link_el = entry.find("atom:link", _ATOM_NS)
        url = link_el.get("href", "") if link_el is not None else ""
        m = re.match(r"https://(?:www\.)?reddit\.com/r/([^/]+)/", url or "")
        title = (entry.findtext("atom:title", "", _ATOM_NS) or "").strip()
        author = entry.findtext("atom:author/atom:name", "", _ATOM_NS) or ""
        if author.startswith("/u/"): author = author[3:]
        snippet = _strip_html(entry.findtext("atom:content", "", _ATOM_NS))
        results.append({"title": title[:100] + ("..." if len(title) > 100 else ""), "url": url, "snippet": snippet[:300] or title, "source": "reddit", "score": max(1.0 - len(results) * 0.1, 0.1), "social_meta": {"platform": "reddit", "content_type": "post" if "/comments/" in url else "listing", "subreddit": m.group(1) if m else "", "author": author, "upvotes": 0, "comments": 0, "awards": 0}})
    return results
def search(query: str, n: int = 5) -> list[dict]:
    """主搜索入口"""
    try:
        result = subprocess.run(
            ["rdt", "search", query, "--limit", str(n), "--json"],
            stdin=subprocess.DEVNULL,  # 非交互 CLI，避免继承常驻 MCP 标准输入
            capture_output=True, text=True, timeout=10,
            encoding="utf-8", errors="replace",  # Windows GBK locale 下 UTF-8 输出会解码崩
        )
        if result.returncode == 0 and result.stdout.strip(): return _parse_rdt_json(result.stdout, n)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return search_reddit_api(query, n)
def _parse_rdt_json(raw: str, n: int) -> list[dict]:
    results = []
    try:
        data = json.loads(raw)
        if isinstance(data, list): items = data
        elif isinstance(data, dict): items = data.get("results", data.get("posts", []))
        else:
            items = []
        for post in items[:n]:
            if not isinstance(post, dict): continue
            title = post.get("title", "")
            results.append({"title": title, "url": post.get("url", post.get("permalink", "")), "snippet": (post.get("selftext", "") or title)[:300], "source": "reddit", "score": max(1.0 - len(results) * 0.1, 0.1), "social_meta": {"platform": "reddit", "content_type": "post", "subreddit": post.get("subreddit", ""), "author": post.get("author", ""), "upvotes": post.get("ups", post.get("upvotes", 0)), "comments": post.get("num_comments", 0)}})
    except (json.JSONDecodeError, ValueError):
        pass
    return results
def main():
    import argparse
    parser = argparse.ArgumentParser(description="Reddit search engine"); parser.add_argument("action", nargs="?", default="search"); parser.add_argument("query", nargs="?"); parser.add_argument("-n", type=int, default=5)
    parser.add_argument("--json", action="store_true"); args = parser.parse_args()
    if not args.query: print("[]"); return
    results = search(args.query, args.n)
    if args.json: print(json.dumps(results, ensure_ascii=False))
    else:
        for i, r in enumerate(results, 1):
            print(f"### {i}. {r['title']}")
            print(f"- **URL**: {r['url']}")
            print(f"- {r['snippet'][:200]}")
            print()
if __name__ == "__main__": main()
