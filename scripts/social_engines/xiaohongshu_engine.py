#!/usr/bin/env python3
"""小红书搜索引擎"""
import json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from search_outcome import make_error_outcome  # noqa: E402
_DEFAULT_TIMEOUT = 8
def _subprocess_timeout() -> int:
    try:
        v = int(os.environ.get("ARGO_XHS_TIMEOUT", "").strip()); return v if v > 0 else _DEFAULT_TIMEOUT
    except (TypeError, ValueError):
        return _DEFAULT_TIMEOUT
def _child_env() -> dict:
    from engine_env import build_child_env
    env = build_child_env("xiaohongshu", {"allowed_env": ["ARGO_XHS_TIMEOUT"]})
    env.setdefault("PYTHONUTF8", "1"); env.setdefault("PYTHONIOENCODING", "utf-8")
    for key in ("NO_PROXY", "no_proxy"):
        raw = env.get(key)
        if not raw: continue
        kept = [p for p in raw.split(",") if p.strip() and p.strip() != "[::1]"]
        if kept: env[key] = ",".join(kept)
        else:
            env.pop(key, None)
    return env
def search(query: str, n: int = 5) -> list[dict]:
    """主搜索入口"""
    try:
        result = subprocess.run(
            ["xhs", "search", "--json", query],
            stdin=subprocess.DEVNULL,  # 社交入口直接调用 search()，不能让 xhs 继承 MCP 管道。
            capture_output=True, text=True, timeout=_subprocess_timeout(),
            encoding="utf-8", errors="replace",  # Windows GBK locale 下 UTF-8 输出会解码崩
            env=_child_env(),  # UTF-8 环境 + 剥 [::1]，见 _child_env（issue #36）
        )
        if result.returncode == 0 and result.stdout.strip(): return _parse_xhs_output(result.stdout, n)
        if result.returncode != 0:
            err_msg = (result.stdout or result.stderr or "").strip()
            if "not_authenticated" in err_msg or "NoCookieError" in err_msg: return make_error_outcome("xiaohongshu", "xhs not_authenticated (run `xhs login --qrcode`)", source="xiaohongshu")
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return make_error_outcome("xiaohongshu", f"xhs CLI {type(e).__name__}", source="xiaohongshu")
    return []
def _parse_xhs_output(raw: str, n: int) -> list[dict]:
    results = []
    try:
        data = json.loads(raw); items = data.get("items", data.get("data", []))
        if isinstance(items, dict): items = items.get("items", [])
        for item in items[:n]:
            if not isinstance(item, dict): continue
            note_card = item.get("note_card", item); title = note_card.get("display_title", note_card.get("title", "")); desc = note_card.get("desc", ""); interact = note_card.get("interact_info", {})
            raw_url = (item.get("url") or item.get("note_url") or note_card.get("url") or ""); xsec = (item.get("xsec_token") or note_card.get("xsec_token") or ""); note_id = item.get("id") or note_card.get("note_id") or ""
            if raw_url: url = raw_url; verifiable = True
            elif note_id and xsec:
                url = (f"https://www.xiaohongshu.com/explore/{note_id}" f"?xsec_token={xsec}")
                verifiable = True
            elif note_id:
                url = f"https://www.xiaohongshu.com/explore/{note_id}"
                verifiable = False   # 裸 ID 必被 302 拦截
            else:
                continue             # 无 ID 无 URL：不可核验，不产出
            results.append({
                "title": title[:100] + ("..." if len(title) > 100 else ""),
                "url": url,
                "snippet": (desc or title)[:300],
                "source": "xiaohongshu",
                "score": max(1.0 - len(results) * 0.1, 0.1),
                "social_meta": {
                    "platform": "xiaohongshu",
                    "content_type": "note",
                    "author": note_card.get("user", {}).get("nickname", ""),
                    "likes": interact.get("liked_count", 0),
                    "comments": interact.get("comment_count", 0),
                    "collects": interact.get("collected_count", 0),
                    "type": note_card.get("type", "normal"),  # normal / video
                    "note_id": note_id,
                    "has_xsec_token": bool(xsec),
                    "url_verifiable": verifiable,
                }
            })
    except (json.JSONDecodeError, ValueError):
        pass
    return results
def main():
    import argparse
    parser = argparse.ArgumentParser(description="Xiaohongshu search engine"); parser.add_argument("action", nargs="?", default="search"); parser.add_argument("query", nargs="?"); parser.add_argument("-n", type=int, default=5)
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
