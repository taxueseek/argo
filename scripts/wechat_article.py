#!/usr/bin/env python3
"""wechat_article.py — 微信公众号文章多级降级抓取。"""
from __future__ import annotations
import engine_states, argparse, json, os, re, subprocess, sys, time
import html as htmllib
from typing import Optional
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from article import strip_tags, fetch_article
from fetch_browser import browser_fetch
from net_proxy import http_get
from yaml_load import loads
_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
def _http_fetch(url: str, timeout: int = 5) -> dict:
    try:
        return fetch_article(url, timeout=timeout)
    except Exception as e:
        return {"ok": False, "error": f"HTTP 直取失败: {e}"}
def _cdp_fetch(url: str, timeout: int = 15) -> dict:
    try:
        result = browser_fetch(url, max_chars=20000, timeout=timeout)
        if not result.get("success"): return {"ok": False, "error": result.get("error", "CDP 抓取失败")}
        content = result.get("content", ""); title = result.get("title", ""); html = result.get("html", ""); author = ""; pubtime = ""
        if html:
            m = re.search(r'id="js_name"[^>]*>([^<]+)<', html)
            if m: author = m.group(1).strip()
            m = re.search(r'id="publish_time"[^>]*>([^<]+)<', html)
            if m: pubtime = m.group(1).strip()
        imgs = []
        if html:
            imgs = re.findall(r'data-src="(https://mmbiz\.qpic\.cn/[^"]+)"', html)
            if not imgs: imgs = re.findall(r'src="(https://mmbiz\.qpic\.cn/[^"]+)"', html)
        return {"ok": True, "url": url, "title": title, "author": author, "publish_time": pubtime, "char_count": len(content), "image_count": len(imgs), "images": imgs, "content": content, "fetch_method": engine_states.FETCH_CHROME_CDP}
    except Exception as e:
        return {"ok": False, "error": f"CDP 通道异常: {e}"}
def _sogou_cmd(title: str) -> list: return [sys.executable, os.path.join(_SCRIPTS_DIR, "sogou_weixin_browser.py"), title, "--n", "3"]
def _sogou_fallback(url: str) -> dict:
    try:
        title = ""
        try:
            raw = http_get(url, {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) " "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"}, timeout=5)[0].decode("utf-8", errors="ignore")
            m = re.search(r'<meta property="og:title" content="([^"]+)"', raw)
            if m: title = m.group(1).strip()
        except Exception:
            pass
        if not title: return {"ok": False, "error": "无法获取标题，搜狗兜底失败"}
        result = subprocess.run(_sogou_cmd(title), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
        if result.returncode != 0: return {"ok": False, "error": f"搜狗搜索失败: {result.stderr[:200]}"}
        try:
            items = loads(result.stdout)
        except Exception:
            return {"ok": False, "error": "搜狗搜索结果解析失败"}
        if not items: return {"ok": False, "error": "搜狗搜索无结果"}
        best = items[0]
        return {"ok": True, "url": best.get("url", url), "title": best.get("title", title), "author": "", "publish_time": best.get("published_at", ""), "char_count": len(best.get("snippet", "")), "image_count": 0, "images": [], "content": best.get("snippet", ""), "fetch_method": engine_states.FETCH_SOGOU_FALLBACK, "is_fulltext": False, "note": "通过搜狗搜索间接获取，仅摘要非全文"}
    except Exception as e:
        return {"ok": False, "error": f"搜狗兜底异常: {e}"}
_WECHAT_ERROR_MARKERS = ("参数错误", "该内容已被发布者删除", "此内容因违规无法查看", "环境异常", "访问过于频繁", "请在微信客户端打开链接", "系统繁忙", "网页包含诱导分享", "该公众号已迁移", "此账号已自主注销")
def _has_content(result: dict) -> bool:
    if not result.get("ok"): return False
    content = (result.get("content") or "").strip(); n = result.get("char_count")
    if not isinstance(n, (int, float)) or n <= 0: n = len(content)
    if n <= 0: return False
    head = content[:20]
    for marker in _WECHAT_ERROR_MARKERS:
        if marker in head: return False
    title = (result.get("title") or "").strip()
    if not title and not result.get("images") and len(content) < 60: return False
    return True
def _classify_failure(result: dict, channel: str) -> str:
    if not result: return f"{channel}: 空响应"
    if result.get("error"): return str(result["error"])
    content = (result.get("content") or "").strip()
    head = content[:20]
    for marker in _WECHAT_ERROR_MARKERS:
        if marker in head: return f"微信提示页（{marker}）"
    if not content: return "http_short_shell（HTTP 200 但缺少正文容器）" if channel == "http_direct" else "正文为空"
    if len(content) < 60 and not (result.get("title") or "").strip() and not result.get("images"): return f"短壳页面（仅 {len(content)} 字且无标题/图片）"
    return "未通过正文有效性检查"
def fetch_wechat_article(url: str) -> dict:
    """多级降级链主函数。"""
    if not re.match(r"https?://mp\.weixin\.qq\.com/", url): return {"ok": False, "error": "仅支持 mp.weixin.qq.com 链接", "attempts": []}
    attempts: list[dict] = []
    result = _http_fetch(url, timeout=5)
    if _has_content(result):
        result["fetch_method"] = engine_states.FETCH_HTTP_DIRECT; result["is_fulltext"] = True; result.setdefault("char_count", len(result.get("content") or ""))
        result["attempts"] = [{"channel": engine_states.FETCH_HTTP_DIRECT, "ok": True}]
        return result
    attempts.append({"channel": engine_states.FETCH_HTTP_DIRECT, "ok": False, "reason": _classify_failure(result, "http_direct")})
    result = _cdp_fetch(url, timeout=15)
    if _has_content(result):
        result["is_fulltext"] = True
        attempts.append({"channel": engine_states.FETCH_CHROME_CDP, "ok": True})
        result["attempts"] = attempts; return result
    attempts.append({"channel": engine_states.FETCH_CHROME_CDP, "ok": False, "reason": _classify_failure(result, "chrome_cdp")})
    result = _sogou_fallback(url)
    if _has_content(result):
        result["is_fulltext"] = False
        attempts.append({"channel": engine_states.FETCH_SOGOU_FALLBACK, "ok": True})
        result["attempts"] = attempts; return result
    attempts.append({"channel": engine_states.FETCH_SOGOU_FALLBACK, "ok": False, "reason": _classify_failure(result, "sogou_fallback")})
    detail = "; ".join(f"{a['channel']}: {a['reason']}" for a in attempts)
    return {"ok": False, "error": f"所有通道均失败 [{detail}]。建议：1) 稍后重试 2) 用浏览器手动打开", "url": url, "attempts": attempts}
def main():
    ap = argparse.ArgumentParser(description="微信公众号文章多级降级抓取"); ap.add_argument("url", help="mp.weixin.qq.com 文章链接"); ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(); out = fetch_wechat_article(args.url)
    if args.json:
        from cli_io import dumps
        print(dumps(out))
        if not out.get("ok"): sys.exit(1)
    else:
        if not out["ok"]:
            print(f"抓取失败: {out['error']}", file=sys.stderr)
            sys.exit(1)
        print(f"标题: {out.get('title', '')}")
        print(f"作者: {out.get('author', '')}  时间: {out.get('publish_time', '')}  " f"正文 {out.get('char_count', 0)} 字 / {out.get('image_count', 0)} 图")
        print(f"通道: {out.get('fetch_method', '')}")
        print("---"); print(out.get("content", ""))
        if out.get("images"):
            print("---")
            for i, u in enumerate(out["images"], 1): print(f"[图{i}] {u}")
if __name__ == "__main__": main()
