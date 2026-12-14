#!/usr/bin/env python3
"""微博搜索引擎"""
import json, urllib.parse, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from search_outcome import make_error_outcome  # noqa: E402
from net_proxy import http_get  # noqa: E402
def search(query: str, n: int = 5) -> list[dict]:
    """通过微博搜索 API 搜索"""
    encoded = urllib.parse.quote(query)
    url = f"https://m.weibo.cn/api/container/getIndex?containerid=100103type%3D1%26q%3D{encoded}&page_type=searchall"
    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15", "Referer": "https://m.weibo.cn"}
    try:
        body, _ = http_get(url, headers, timeout=10, max_retries=2); data = json.loads(body.decode("utf-8")); return _parse_weibo_response(data, n)
    except Exception as e:
        return make_error_outcome("weibo", f"weibo {type(e).__name__}: {e}", source="weibo")
def _parse_weibo_response(data: dict, n: int) -> list[dict]:
    results = []
    for card in data.get("data", {}).get("cards", []):
        for card_group in card.get("card_group", []):
            mblog = card_group.get("mblog", {})
            if not mblog: continue
            text = mblog.get("text", "")
            import re
            text = re.sub(r'<[^>]+>', '', text).strip()
            if len(text) < 10: continue
            results.append({
                "title": text[:100] + ("..." if len(text) > 100 else ""),
                "url": f"https://weibo.com/{mblog.get('user', {}).get('id', '')}/{mblog.get('bid', '')}",
                "snippet": text[:300],
                "source": "weibo",
                "score": max(1.0 - len(results) * 0.1, 0.1),
                "social_meta": {"platform": "weibo", "content_type": "post", "author": mblog.get("user", {}).get("screen_name", ""), "likes": mblog.get("attitudes_count", 0), "reposts": mblog.get("reposts_count", 0), "comments": mblog.get("comments_count", 0), "verified": mblog.get("user", {}).get("verified", False)}
            })
            if len(results) >= n: break
        if len(results) >= n: break
    return results
def main():
    import argparse
    parser = argparse.ArgumentParser(description="Weibo search engine"); parser.add_argument("action", nargs="?", default="search"); parser.add_argument("query", nargs="?"); parser.add_argument("-n", type=int, default=5)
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
