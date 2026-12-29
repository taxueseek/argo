#!/usr/bin/env python3
"""专用构建器：技术社区 / 文档 / AI 搜索"""
from __future__ import annotations
from search_outcome import make_error_outcome
import html, json, os, re, sys, threading, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from engines_base import (safe_search, _run, _resolve, _get_path, _coerce_field, rank_score, UA, _http_get_raw, _parse_rss_feed_items, mcp_error_of as _mcp_error_of, http_open, _note_http_failure, note_failure)
from engine_env import get_env
from engines_http import lazy_logger
logger = lazy_logger()
_EXA_MCP_URL = "https://mcp.exa.ai/mcp"
_EXA_BLOCK_LABEL_RE = re.compile(r"^(Title|URL|Published(?:\s+Date)?|Author|Highlights?):\s*(.*)$")
def _parse_exa_text_blocks(text: str) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    last_key = ""
    for line in (text or "").splitlines():
        m = _EXA_BLOCK_LABEL_RE.match(line.strip())
        if m:
            key = m.group(1).split()[0].lower()  # "Published Date" → published
            val = m.group(2).strip()
            if key == "title" and cur: blocks.append(cur); cur = {}
            if val: cur[key] = val
            else:
                cur.setdefault(key, "")
            last_key = key
        elif line.strip() and cur and last_key: cur[last_key] = (cur[last_key] + " " + line.strip()).strip()
    if cur: blocks.append(cur)
    return blocks
def _parse_mcp_wire(raw: str) -> dict | None:
    text = (raw or "").strip()
    if not text: return None
    if text.startswith("{"):
        try:
            data = json.loads(text); return data if isinstance(data, dict) else None
        except ValueError:
            return None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"): continue
        payload = line[len("data:"):].strip()
        if not payload or payload == "[DONE]": continue
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if isinstance(obj, dict) and ("result" in obj or "error" in obj): return obj
    return None
def _exa_mcp_keyless(query: str, n: int, to: float, spec: dict[str, Any]) -> list[dict[str, Any]]:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "web_search_exa", "arguments": {"query": query, "numResults": min(n, 10)}}}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " "AppleWebKit/537.36 (KHTML, like Gecko) " "Chrome/120.0.0.0 Safari/537.36"}
    req = urllib.request.Request(_EXA_MCP_URL, data=body, headers=headers)
    try:
        with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: raw = resp.read().decode("utf-8", "replace")
    except Exception as e:
        logger.warning(f"exa 匿名 MCP 通道失败: {e}")
        return make_error_outcome("exa", f"exa mcp: {type(e).__name__}: {e}", source="exa")
    data = _parse_mcp_wire(raw)
    if not isinstance(data, dict): return make_error_outcome("exa", "exa mcp: 响应不是可解析的 MCP 应答（SSE/JSON 均失败）", source="exa")
    mcp_err = _mcp_error_of(data)
    if mcp_err:
        logger.warning(f"exa 匿名 MCP 上游错误: {mcp_err}")
        return make_error_outcome("exa", mcp_err, source="exa")
    result = data.get("result")
    if not isinstance(result, dict): return make_error_outcome("exa", "exa mcp: 响应缺少 result 字段（非 tools/call 应答）", source="exa")
    text = "".join(str(c.get("text", "")) for c in (result.get("content") or []) if isinstance(c, dict)); results = []
    for i, blk in enumerate(_parse_exa_text_blocks(text)[:max(1, n)]):
        url = blk.get("url", ""); title = (blk.get("title") or url).strip()
        if not url and not title: continue
        r: dict[str, Any] = {"title": title[:200], "url": url, "snippet": (blk.get("highlights") or "").strip()[:400], "source": "exa", "score": rank_score(0.75, len(results))}
        published = blk.get("published", "").strip()
        if published and published.lower() != "n/a": r["published_at"] = published
        author = blk.get("author", "").strip()
        if author and author.lower() != "n/a": r["metadata"] = {"author": author}
        results.append(r)
    return results
def _build_exa_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, depth: str = "fast", **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; api_key = get_env(["ARGO_EXA_API_KEY", "EXA_API_KEY"])
        if not api_key: return _exa_mcp_keyless(query, n, to, spec)
        url = "https://api.exa.ai/search"
        _hl_cap = 600 if depth == "deep" else 400
        # 官方文档（docs.exa.ai）推荐 Agent 默认用 query-focused highlights（500 字精度持平 8000 字正文）。
        payload: dict[str, Any] = {"query": query, "type": "auto", "numResults": min(n, 10), "contents": {"highlights": {"maxCharacters": _hl_cap}}}
        from query_operators import compile_provider_params, format_exa_notices
        payload.update(compile_provider_params("exa", query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until"), depth=depth)); body = json.dumps(payload).encode("utf-8")
        headers = {"x-api-key": api_key, "Content-Type": "application/json"}
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp:
                data = json.loads(resp.read().decode("utf-8")); notices = format_exa_notices(data.get("notices")); results = []
                for r in data.get("results", []):
                    hls = r.get("highlights")
                    if isinstance(hls, list) and hls:
                        raw_snip = " … ".join(str(h).strip() for h in hls if str(h).strip())
                    else:
                        raw_snip = str(r.get("text") or r.get("snippet") or "")
                    snippet = raw_snip[:_hl_cap]
                    if snippet.startswith("---"):
                        idx = snippet.find("---", 3)
                        if idx != -1: snippet = snippet[idx + 3:].strip()
                    _raw_score = r.get("score"); _base_score = 0.75 if _raw_score is None or _raw_score == "" else _raw_score
                    item: dict[str, Any] = {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": snippet, "source": "exa", "score": rank_score(_base_score, len(results))}
                    pub = str(r.get("publishedDate") or "").strip()
                    if pub and pub.lower() != "n/a": item["published_at"] = pub
                    author = str(r.get("author") or "").strip()
                    if author and author.lower() != "n/a": item["metadata"] = {"author": author}
                    if notices and not results: item["_notices"] = notices
                    results.append(item)
                return results
        except Exception as e:
            logger.warning(f"Exa 引擎失败: {e}")
            return make_error_outcome("exa", f"exa 请求失败: {e}", source="exa")
    return _engine
def _coerce_engine_param(value: Any) -> Any:
    """--engine-param 传来的是字符串：把 true/false 还原为布尔值，其余原样。"""
    if not isinstance(value, str): return value
    low = value.strip().lower()
    if low == "true": return True
    if low == "false": return False
    return value
def _build_anysearch_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 8)
    url = "https://api.anysearch.com/mcp"
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, domain: str = "", sub_domain: str = "", sub_domain_params: dict[str, Any] | None = None, engine_params: dict[str, Any] | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout
        params: dict[str, Any] = {}
        for src in (sub_domain_params, engine_params):
            if isinstance(src, dict):
                params.update({k: _coerce_engine_param(v) for k, v in src.items() if v is not None and v != ""})
        args: dict[str, Any] = {"query": query, "max_results": min(n, 10)}
        if domain: args["domain"] = domain
        if sub_domain: args["sub_domain"] = sub_domain
        if params: args["sub_domain_params"] = params
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search", "arguments": args}}
        headers = {"Content-Type": "application/json"}
        api_key = get_env(["ARGO_ANYSEARCH_API_KEY", "ANYSEARCH_API_KEY"])
        if api_key: headers["Authorization"] = f"Bearer {api_key}"
        try:
            from http_client import HttpClient
            client = HttpClient(timeout=to, max_retries=0, jitter=False); resp = client.post(url, body=body, extra_headers=headers)
        except ImportError:
            return []
        if resp.get("status", 0) >= 400 or not resp.get("text"):
            _note_http_failure("anysearch", resp.get("status") or 0, resp.get("text") or resp.get("error", ""))
            return []
        try:
            data = json.loads(resp["text"])
        except (ValueError, TypeError) as e:
            _note_http_failure("anysearch", resp.get("status") or 0, f"JSON 解析失败: {e}")
            return []
        mcp_err = _mcp_error_of(data)
        if mcp_err:
            logger.warning(f"anysearch 上游错误: {mcp_err}")
            return make_error_outcome("anysearch", mcp_err, source="anysearch")
        content = data.get("result", {}).get("content", []) or []; records = [(i.get("text", "") if isinstance(i, dict) else str(i)) for i in content]; joined = "".join(records).lower()
        has_result_blocks = any("### " in t for t in records)
        if (not has_result_blocks) and any(k in joined for k in ("quota", "exhausted", "recharge", "rate limit", "429", "daily_free_quota")):
            _note_http_failure("anysearch", 429, joined[:200])
            return []
        results = []
        _snippet_cap = 12000 if params.get("read_id") else 500
        for item in content:
            text = item.get("text", "") if isinstance(item, dict) else str(item)
            blocks = re.split(r"(?m)^### \d+\.\s", text)
            for block in blocks[1:]:
                lines = block.strip().split("\n"); block_text = "\n".join(lines); title = lines[0].strip() if lines else ""; item_url = ""; snippet_lines = []
                for line in lines[1:]:
                    ls = line.strip()
                    if ls.startswith("- **URL**: "): item_url = ls.replace("- **URL**: ", "")
                    elif ls.startswith("**URL**: "): item_url = ls.replace("**URL**: ", "")
                    else:
                        snippet_lines.append(line)
                snippet = "\n".join(snippet_lines).strip()[:_snippet_cap]
                if title:
                    row: dict[str, Any] = {"title": title[:200], "url": item_url, "snippet": snippet, "source": "anysearch", "score": rank_score(0.7, len(results))}
                    _rid = re.search(r"read_id:\s*(\S+)", block_text)
                    if _rid: row["read_id"] = _rid.group(1)
                    _pub = re.search(r"(?m)^- \*\*Published\*\*:\s*(\S+)", block_text)
                    if _pub: row["published_at"] = _pub.group(1)
                    results.append(row)
        if not results:
            raw_joined = "".join(records).strip()
            has_url = ("http://" in joined) or ("https://" in joined)
            is_empty_hint = any(k in joined for k in ("no results", "0 results", "未找到", "没有找到", "无相关结果"))
            if raw_joined and (has_url or (len(raw_joined) > 80 and not is_empty_hint)):
                logger.warning("anysearch 响应格式漂移（parse_drift）: 非空正文未解析出结果块，snippet=%r", raw_joined[:160])
                try:
                    import source_lifecycle
                    source_lifecycle.record_result("anysearch", False, "parse_drift: markdown format mismatch")
                except ImportError:
                    pass
                return make_error_outcome("anysearch", "parse_drift: anysearch markdown format mismatch", source="anysearch")
        return results
    return _engine
_SOGOU_RESOLVE_TIMEOUT_CAP = 3.5    # 单条解析请求超时封顶（秒）
_SOGOU_RESOLVE_BUDGET_S = 4.0       # 单轮解析墙钟预算，超预算的余下结果回落中间链
_SOGOU_RESOLVE_BODY_CAP = 65536     # 反爬 JS 页很小，响应体读取上限
_SOGOU_RESOLVE_FAIL_LIMIT = 3       # 连续失败达阈值 → 冷却期内跳过解析
_SOGOU_RESOLVE_COOLDOWN_S = 300.0
_SOGOU_RESOLVE_MAX_PER_CALL = 5     # 单轮解析条数封顶：n>5 无收益，少发请求降风控暴露
def _sogou_is_intermediate(url: str) -> bool:
    if "weixin.sogou.com" not in url: return False
    return "/link?" in url or "/weixin?" in url
def _resolve_sogou_link(url: str, to: float, engine_name: str, cookie: str = "") -> str:
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " "AppleWebKit/537.36 (KHTML, like Gecko) " "Chrome/120.0.0.0 Safari/537.36", "Referer": "https://weixin.sogou.com/", "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if cookie: headers["Cookie"] = cookie
    url = url.replace(" ", "%20"); req = urllib.request.Request(url, headers=headers)
    with http_open(req, timeout=min(to, _SOGOU_RESOLVE_TIMEOUT_CAP), engine=engine_name) as resp:
        final = resp.geturl() if hasattr(resp, "geturl") else ""
        if "mp.weixin.qq.com" in final: return final
        body = resp.read(_SOGOU_RESOLVE_BODY_CAP).decode("utf-8", errors="replace")
    candidate = "".join(re.findall(r"\burl\b\s*\+?=\s*['\"]([^'\"]*)['\"]", body))
    if "mp.weixin.qq.com" in candidate: return candidate
    return ""
def _build_wechat_sogou_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10); engine_name = spec.get("_name") or "wechat_sogou"
    resolve_state = {"fails": 0, "cooldown_until": 0.0}
    def _resolve_results(results: list[dict[str, Any]], to: float, cookie: str) -> None:
        import random, engine_budget as _eb
        started, pending = time.monotonic(), 0
        for r in results:
            if not _sogou_is_intermediate(r.get("url", "")): continue
            _rem = _eb.remaining()
            if (pending >= _SOGOU_RESOLVE_MAX_PER_CALL or time.monotonic() - started > _SOGOU_RESOLVE_BUDGET_S or (_rem is not None and _rem < _eb.MIN_ATTEMPT_S) or time.monotonic() < resolve_state["cooldown_until"]): r["url_resolved"] = False; continue
            pending += 1
            _eb.sleep(random.uniform(0.05, 0.15))  # 逐条限速，贴近引擎 qps 声明
            try:
                real = _resolve_sogou_link(r["url"], to, engine_name, cookie)
            except Exception as e:
                logger.warning(f"搜狗中间链解析失败: {e}")
                real = ""
            if real: resolve_state["fails"] = 0; r["url"] = real; r["url_resolved"] = True
            else:
                resolve_state["fails"] += 1; r["url_resolved"] = False
                if resolve_state["fails"] >= _SOGOU_RESOLVE_FAIL_LIMIT: resolve_state["cooldown_until"] = (time.monotonic() + _SOGOU_RESOLVE_COOLDOWN_S)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout
        url = f"https://weixin.sogou.com/weixin?type=2&query={urllib.parse.quote(query)}&ie=utf8"
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36", "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
        req = urllib.request.Request(url, headers=headers)
        try:
            with http_open(req, timeout=to, engine=engine_name) as resp:
                html = resp.read().decode("utf-8", errors="replace"); hdrs = getattr(resp, "headers", None); ctype = hdrs.get("Content-Type", "") if hasattr(hdrs, "get") else ""
                _set_cookies = hdrs.get_all("Set-Cookie") if hasattr(hdrs, "get_all") else None
            if not html.strip(): note_failure(engine_name, "blocked", "empty-anti-bot-shell", f"http-200 0B {ctype}".strip(), status=200); return []
            cookie = "; ".join(c.split(";")[0] for c in _set_cookies) if _set_cookies else ""; results = []; li_pattern = re.compile(r'<li\s+id="sogou_vr_11002601_box_\d+"[^>]*>(.*?)</li>', re.DOTALL)
            for li in li_pattern.findall(html)[:n]:
                title_match = re.search(r'<h3[^>]*>.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', li, re.DOTALL)
                if not title_match: continue
                href = title_match.group(1).replace("&amp;", "&"); title = re.sub(r"<[^>]+>", "", title_match.group(2)).strip().replace("<!--red_beg-->", "").replace("<!--red_end-->", "")
                summary_match = re.search(r'<p[^>]*class="txt-info"[^>]*>(.*?)</p>', li, re.DOTALL)
                summary = re.sub(r"<[^>]+>", "", summary_match.group(1)).strip().replace("<!--red_beg-->", "").replace("<!--red_end-->", "") if summary_match else ""
                account_match = re.search(r'<span[^>]*class="all-time-y2"[^>]*>(.*?)</span>', li, re.DOTALL); account = re.sub(r"<[^>]+>", "", account_match.group(1)).strip() if account_match else ""
                time_match = re.search(r"timeConvert\('?(\d{10})'?\)", li); published_at = ""
                if time_match:
                    try:
                        published_at = datetime.fromtimestamp(int(time_match.group(1))).astimezone().isoformat(timespec="seconds")
                    except (ValueError, OSError):
                        published_at = ""
                result = {"title": title[:80], "url": "https://weixin.sogou.com" + href if href.startswith("/") else href, "snippet": summary[:200], "account": account, "source": "wechat_sogou"}
                if published_at: result["published_at"] = published_at
                results.append(result)
            if results:
                if str(kwargs.get("mode", "auto")) == "fast":
                    for r in results:
                        if _sogou_is_intermediate(r.get("url", "")): r["url_resolved"] = False
                else:
                    _resolve_results(results, to, cookie)
            elif any(m in html.lower() for m in ("antispider", "请输入验证码", "访问过于频繁", "seccode")): note_failure(engine_name, "blocked", "anti-bot-page", url, status=200)
            return results
        except urllib.error.HTTPError as e:
            _note_http_failure(engine_name, e.code, url)
            logger.warning(f"搜狗微信搜索失败: HTTP {e.code}")
            return []
        except Exception as e:
            note_failure(engine_name, "network", type(e).__name__, str(e))
            logger.warning(f"搜狗微信搜索失败: {e}")
            return []
    return _engine
_SE_SITE_RE = re.compile(r"(?i)^\s*site:([a-z0-9\-]+)\s+")
def _build_stackoverflow_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 8)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        import urllib.parse as up
        to = _timeout or timeout; site = "stackoverflow"; q = query.strip(); m = _SE_SITE_RE.match(q)
        if m:
            site = m.group(1).lower()
            q = q[m.end():].strip()
        if not q: return []
        url = f"https://api.stackexchange.com/2.3/search/advanced?order=desc&sort=relevance&q={up.quote(q)}&site={site}&pagesize={min(n, 10)}"
        headers = {"User-Agent": UA, "Accept-Encoding": "gzip"}
        req = urllib.request.Request(url, headers=headers)
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp:
                raw = resp.read()
                # 连接池路径已解压并剥离编码头，这里只处理仍带 gzip 魔数的原始响应；
                # 解压上限收口到 decompress_guard（20MB），与 engines_http / http_client 同口径。
                if raw[:2] == b"\x1f\x8b":
                    from decompress_guard import decompress_limited
                    raw = decompress_limited(raw, "gzip", 20 * 1024 * 1024) or b""
                data = json.loads(raw)
            results = []
            for item in data.get("items", []):
                tags = ", ".join(item.get("tags", [])[:3])
                prefix = f"[{site}] " if site != "stackoverflow" else ""
                results.append({"title": item.get("title", ""), "url": item.get("link", ""), "snippet": f"{prefix}score: {item.get('score', 0)} | answers: {item.get('answer_count', 0)} | tags: {tags}", "source": "stackoverflow"})
            return results
        except Exception as e:
            logger.warning(f"StackOverflow 引擎失败: {e}")
            return []
    return _engine
_GH_REPO_SYNTAX = ("user:", "org:", "lang:", "in:name", "in:description", "stars:", "topic:", "size:", "pushed:")
_GH_ISSUE_SYNTAX = ("repo:", "is:issue", "is:pr", "is:open", "is:closed", "label:", "milestone:", "author:", "assignee:", "comments:", "created:", "updated:", "in:title", "in:body")
_GH_CODE_SYNTAX = ("in:file", "filename:", "extension:", "path:", "in:readme", "in:path")
def _github_endpoint(query: str, has_token: bool) -> str:
    if any(s in query for s in _GH_CODE_SYNTAX):
        return "code" if has_token else "issues"  # code 需认证；无 token 尽力退到 issues
    if any(s in query for s in _GH_ISSUE_SYNTAX): return "issues"
    return "repositories"
def _github_url(endpoint: str, query: str, n: int) -> str:
    q = urllib.parse.quote(query); per = min(n, 30)
    base = {"repositories": "https://api.github.com/search/repositories", "issues": "https://api.github.com/search/issues", "code": "https://api.github.com/search/code"}[endpoint]
    return f"{base}?q={q}&per_page={per}"
def _gh_repo_result(item: dict) -> dict[str, Any] | None:
    name = item.get("full_name") or item.get("name") or ""; url = item.get("html_url") or ""; desc = (item.get("description") or "").strip()
    if not name and not url: return None
    stars = item.get("stargazers_count")
    snippet = desc or f"stars: {stars} | language: {item.get('language')}"
    return {"title": name or url, "url": url, "snippet": snippet[:300], "source": "github", "score": 0.7, "published_at": item.get("updated_at"), "metadata": {"stars": stars, "language": item.get("language"), "forks": item.get("forks_count")}}
def _gh_issue_result(item: dict) -> dict[str, Any] | None:
    title = item.get("title") or ""; url = item.get("html_url") or ""
    repo_full = (item.get("repository_url") or "").replace("https://api.github.com/repos/", "")
    if not title and not url: return None
    state = item.get("state") or ""; comments = item.get("comments"); user = (item.get("user") or {}).get("login") or ""
    snippet = f"[{repo_full}] {state} | comments: {comments} | by @{user}" if repo_full else f"{state} | by @{user}"
    return {"title": title or url, "url": url, "snippet": snippet[:300], "source": "github", "score": 0.7, "published_at": item.get("created_at"), "metadata": {"repo": repo_full, "state": state, "comments": comments}}
def _gh_code_result(item: dict) -> dict[str, Any] | None:
    name = item.get("name") or ""; url = item.get("html_url") or ""; repo = (item.get("repository") or {}).get("full_name") or ""; path = item.get("path") or ""
    if not name and not url: return None
    snippets = [(tm.get("fragment") or "").strip() for tm in (item.get("text_matches") or []) if tm.get("fragment")]
    snippet = " / ".join(snippets)[:300] or path
    return {"title": f"{repo}:{path or name}", "url": url, "snippet": snippet, "source": "github", "score": 0.7, "metadata": {"repo": repo, "path": path}}
def _build_github_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; token = get_env(["ARGO_GITHUB_TOKEN", "GITHUB_TOKEN"]).strip(); endpoint = _github_endpoint(query, bool(token)); url = _github_url(endpoint, query, n)
        headers = {"User-Agent": UA, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token: headers["Authorization"] = f"token {token}"
        if endpoint == "code": headers["Accept"] = "application/vnd.github.v3.text-match+json"
        req = urllib.request.Request(url, headers=headers)
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            logger.warning(f"GitHub {endpoint} 失败 HTTP {e.code}: {e.reason}")
            return make_error_outcome("github", f"GitHub {endpoint} HTTP {e.code}: {e.reason}", source="github")
        except Exception as e:
            logger.warning(f"GitHub {endpoint} 失败: {e}")
            return make_error_outcome("github", f"GitHub {endpoint} 失败: {e}", source="github")
        results = []
        if endpoint == "repositories":
            for item in data.get("items", [])[:n]:
                r = _gh_repo_result(item)
                if r: results.append(r)
        elif endpoint == "issues":
            for item in data.get("items", [])[:n]:
                r = _gh_issue_result(item)
                if r: results.append(r)
        else:
            for item in data.get("items", [])[:n]:
                r = _gh_code_result(item)
                if r: results.append(r)
        return [dict(r, score=rank_score(r.get("score", 0.7), i)) for i, r in enumerate(results)]
    return _engine
def _build_google_scholar_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        import urllib.parse as up
        to = _timeout or timeout
        url = f"https://scholar.google.com/scholar?q={up.quote(query)}&hl=en&as_sdt=0%2C5&num={min(n, 10)}"
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36", "Accept": "text/html,application/xhtml+xml"}
        req = urllib.request.Request(url, headers=headers)
        try:
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: html = resp.read().decode("utf-8")
            results = []; titles = re.findall(r'<h3[^>]*class="[^"]*gs_rt[^"]*"[^>]*>(.*?)</h3>', html, re.DOTALL); snippets = re.findall(r'<div[^>]*class="[^"]*gs_rs[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL)
            for i, t in enumerate(titles[:n]):
                title = re.sub(r'<[^>]+>', '', t).strip(); snippet = re.sub(r'<[^>]+>', '', snippets[i]).strip() if i < len(snippets) else ""
                if title: results.append({"title": title[:100], "url": f"https://scholar.google.com/scholar?q={up.quote(title[:50])}", "snippet": snippet[:200], "source": "google_scholar"})
            return results
        except Exception as e:
            logger.warning(f"Google Scholar 引擎失败: {e}")
            return []
    return _engine
MIN_LATIN_TERM_LEN = 2
_SOV2EX_API = "https://www.sov2ex.com/api/search"
def _sov2ex_search(query: str, n: int, timeout: float, engine: str) -> list[dict[str, Any]] | None:
    q = (query or "").strip()
    if not q: return None
    u = f"{_SOV2EX_API}?{urllib.parse.urlencode({'q': q, 'size': n})}"
    raw = _http_get_raw(u, {"Accept": "application/json"}, timeout, engine=engine)
    if not raw: return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict): return None
    hits = data.get("hits")
    if not isinstance(hits, list) or not hits: return None
    results: list[dict[str, Any]] = []
    for i, hit in enumerate(hits[:max(1, n)]):
        if not isinstance(hit, dict): continue
        src = hit.get("_source") if isinstance(hit.get("_source"), dict) else hit; tid = str(hit.get("_id") or src.get("id") or "").strip()
        if not tid: continue
        hl = hit.get("highlight"); snippet = ""
        if isinstance(hl, dict):
            frag = hl.get("content")
            if isinstance(frag, list) and frag: snippet = " … ".join(str(x) for x in frag)
            elif isinstance(frag, str): snippet = frag
        if not snippet: snippet = str(src.get("content") or "")
        snippet = re.sub(r"</?em>", "", snippet).strip(); published = ""
        try:
            published = datetime.fromtimestamp(int(src.get("created"))).astimezone().isoformat(timespec="seconds")
        except (TypeError, ValueError, OSError):
            published = ""
        r: dict[str, Any] = {"title": (str(src.get("title") or "").strip() or tid)[:120], "url": f"https://www.v2ex.com/t/{tid}", "snippet": snippet[:300], "source": "v2ex", "score": rank_score(0.85, len(results)), "social_meta": {"platform": "v2ex", "content_type": "topic", "url_verifiable": True, "retrieval_mode": "sov2ex_fulltext", "sov2ex_score": hit.get("_score")}}
        if published: r["published_at"] = published
        results.append(r)
    return results or None
def _build_v2ex_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; sov2ex_hits = _sov2ex_search(query, n, to, spec.get("_name", "v2ex"))
        if sov2ex_hits: return sov2ex_hits
        def _fetch_json(path: str, params: dict | None = None):
            u = f"https://www.v2ex.com{path}"
            if params: u += "?" + urllib.parse.urlencode(params)
            raw = _http_get_raw(u, {"Accept": "application/json"}, to, engine=spec.get("_name", "v2ex"))
            if not raw: return None
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("status") == "error":
                rl = data.get("rate_limit") or {}
                logger.warning("V2EX API 返回错误: %s (rate_limit used=%s quota=%s)", data.get("message"), rl.get("used"), rl.get("quota"))
                return None
            return data
        topics: dict[int, dict] = {}
        routed = {"nodes": [], "confidence": 0.0, "layer": "none", "scores": {}}
        try:
            from v2ex_nodes import pick_nodes
            routed = pick_nodes(query, top_k=3, fetcher=lambda u: _http_get_raw(u, {"Accept": "application/json"}, to, engine=spec.get("_name", "v2ex")))
        except Exception as e:
            logger.debug(f"V2EX 节点路由失败，回落 hot/latest: {e}")
        for node_name in routed.get("nodes") or []:
            try:
                for t in _fetch_json("/api/topics/show.json", {"node_name": node_name, "page": 1}) or []:
                    tid = t.get("id")
                    if tid and tid not in topics: t["_v2ex_node_routed"] = node_name; topics[tid] = t
            except Exception as e:
                logger.debug(f"V2EX 节点 {node_name} 拉取失败: {e}")
        for path in ("/api/topics/hot.json", "/api/topics/latest.json"):
            try:
                for t in _fetch_json(path) or []:
                    tid = t.get("id")
                    if tid and tid not in topics: topics[tid] = t
            except Exception as e:
                logger.debug(f"V2EX {path} 拉取失败: {e}")
        if not topics: return []
        q_norm = (query or "").strip().lower(); terms = [w for w in re.split(r"[\s,，、/]+", q_norm) if w]
        def _term_hits(term: str, blob: str) -> bool:
            if not term: return False
            if re.search(r"[\u4e00-\u9fff]", term):
                return term in blob           # CJK：子串匹配
            if len(term) < MIN_LATIN_TERM_LEN:
                return False                  # 单字符拉丁词：放弃
            return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", blob) is not None
        def _relevance(t: dict) -> float:
            if not q_norm: return 0.0
            blob = f"{(t.get('title') or '').lower()} {(t.get('content') or '').lower()}"
            if _term_hits(q_norm, blob): return 3.0
            if not terms: return 0.0
            hit = sum(1 for w in terms if _term_hits(w, blob))
            if hit == 0: return 0.0
            if hit == len(terms): return 2.0
            if len(terms) >= 2 and hit / len(terms) >= 0.5: return 1.0 * (hit / len(terms))
            return 0.0
        scored = []
        for t in topics.values():
            rel = _relevance(t)
            if rel <= 0: continue
            scored.append((rel, t))
        scored.sort(key=lambda x: (-x[0], -(x[1].get("replies") or 0)))
        results = []
        for rel, t in scored[:n]:
            node = t.get("node") or {}; member = t.get("member") or {}; snippet = (t.get("content") or "").strip()
            if not snippet: snippet = re.sub(r"<[^>]+>", "", t.get("content_rendered") or "").strip()
            results.append({
                "title": (t.get("title") or "")[:120],
                "url": t.get("url") or f"https://www.v2ex.com/t/{t.get('id')}",
                "snippet": snippet[:300],
                "source": "v2ex",
                "published_at": t.get("created"),
                "social_meta": {
                    "platform": "v2ex",
                    "content_type": "topic",
                    "node": node.get("title") or "",
                    "node_name": node.get("name") or "",
                    "author": member.get("username") or "",
                    "replies": t.get("replies"),
                    "url_verifiable": True,
                    "retrieval_mode": "node_routed_pool" if (routed.get("nodes")) else "candidate_pool_filter",
                    "pool_size": len(topics),
                    "routed_nodes": routed.get("nodes") or [],
                    "route_layer": routed.get("layer"),
                    "route_confidence": routed.get("confidence"),
                    "from_routed_node": bool(t.get("_v2ex_node_routed")),
                },
            })
        return results
    return _engine
_DEPS_SYSTEM_ALIASES = {"npm": "npm", "node": "npm", "nodejs": "npm", "js": "npm", "javascript": "npm", "pypi": "pypi", "python": "pypi", "pip": "pypi", "go": "go", "golang": "go", "maven": "maven", "java": "maven", "jvm": "maven", "cargo": "cargo", "rust": "cargo", "crate": "cargo"}
def _build_deps_dev_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        import urllib.parse as up
        to = _timeout or timeout; parts = (query or "").strip().split()
        if not parts: return []
        system = "npm"
        if parts[0].lower() in _DEPS_SYSTEM_ALIASES:
            system = _DEPS_SYSTEM_ALIASES[parts[0].lower()]
            parts = parts[1:]
        package = " ".join(parts).strip()
        if not package: return []
        pkg_encoded = up.quote(package, safe="")
        url = f"https://api.deps.dev/v3/systems/{system}/packages/{pkg_encoded}"
        from engines_base import _http_get_raw
        raw = _http_get_raw(url, {"Accept": "application/json"}, to, engine="deps_dev")
        if not raw: return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        versions = data.get("versions") or []
        if not versions: return []
        versions.sort(key=lambda v: str(v.get("publishedAt") or ""), reverse=True)
        latest = next((v for v in versions if v.get("isDefault")), versions[0]); dep_count = sum(1 for v in versions if v.get("isDeprecated"))
        web_url = f"https://deps.dev/{system}/{pkg_encoded}"
        overview = {"title": f"{package} ({system}) 最新 {latest.get('versionKey', {}).get('version', '?')}", "url": web_url, "snippet": (f"共 {len(versions)} 个版本" f"（{dep_count} 个已弃用），" f"最新发布 {str(latest.get('publishedAt') or '')[:10]}"), "source": "deps_dev", "score": 0.95, "published_at": str(latest.get("publishedAt") or "")[:10]}
        results = [overview]
        for _rk1, v in enumerate(versions[: max(1, n - 1)]):
            vname = v.get("versionKey", {}).get("version", "")
            if vname == latest.get("versionKey", {}).get("version"): continue
            results.append({"title": f"{package}@{vname}", "url": web_url, "snippet": (f"发布 {str(v.get('publishedAt') or '')[:10]}" + ("（已弃用）" if v.get("isDeprecated") else "")), "source": "deps_dev", "score": rank_score(0.7, _rk1), "published_at": str(v.get("publishedAt") or "")[:10]})
        return results[:n]
    return _engine
def _build_bing_rss_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q: return []
        to = _timeout or timeout
        u = (f"https://www.bing.com/search?q={urllib.parse.quote(q)}" f"&format=rss&count={min(max(int(n), 1), 20)}")
        raw = _http_get_raw(u, {"Accept": "application/rss+xml, application/xml, text/xml"}, to, engine=spec.get("_name", ""))
        if not raw: return []
        out = _parse_rss_feed_items(raw, "bing_rss", limit=min(max(int(n), 1), 20))
        for i, r in enumerate(out):
            r["score"] = rank_score(0.7, i)
        return out
    return _engine

_WECHAT_MP_HOST = "mp.weixin.qq.com"
_WECHAT_QUERY_NOISE_RE = re.compile(r"(?i)(微信公众号|公众号文章|公众号|微信文章|微信搜索|搜公众号|搜狗微信|微信|wechat|mp\.weixin\.qq\.com)")
_WECHAT_ARTICLE_RE = re.compile(r"^/s(?:/|\?|$)")
_WECHAT_DROP_PARAMS = frozenset({"isappinstalled", "scene", "srcid", "sharer_sharetime", "sharer_shareid", "from", "clicktime", "enterid", "ascene", "devicetype", "version", "nettype", "lang", "exportkey", "pass_ticket", "wx_header", "sessionid"})
_WECHAT_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
_WECHAT_READ_BYTES = 32768


def _wechat_clean_query(query: str) -> str:
    q = _WECHAT_QUERY_NOISE_RE.sub(" ", str(query or ""))
    return re.sub(r"\s+", " ", q).strip()


def _wechat_article_key(url: str) -> str:
    """公众号文章归一化键：短链按 token，长链按 (__biz, mid, idx)。"""
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    host = (p.hostname or "").lower()
    if host != _WECHAT_MP_HOST: return ""
    path = p.path or ""
    if not _WECHAT_ARTICLE_RE.match(path): return ""
    if path.startswith("/s/"):
        token = path.split("/s/", 1)[1].strip("/").split("?")[0]
        return f"s:{token}" if token else ""
    qs = urllib.parse.parse_qs(p.query)
    biz = (qs.get("__biz") or [""])[0]
    mid = (qs.get("mid") or [""])[0]
    idx = (qs.get("idx") or [""])[0]
    if biz and mid: return f"b:{biz}:{mid}:{idx}"
    sig = (qs.get("signature") or [""])[0]
    if sig: return f"sig:{sig[:48]}"  # 元宝/搜狗签名链（src=11&timestamp&signature）
    return ""


_WECHAT_JUNK_META_RE = re.compile(r"(?i)(No information is available|Parameter error|Weixin Official Accounts Platform|环境异常|访问过于频繁|视频 小程序 赞)")
def _wechat_fetch_meta(url: str, timeout: float) -> dict[str, str] | None:
    """只读文章页首 64KB 抽 og 元数据（标题/摘要/公众号名）。

    返回 None = 网络失败（保留原条目）；返回 {} = 抓到了但不是有效文章页（删稿/参数错误/验证页，应丢弃）。
    """
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _WECHAT_UA, "Accept": "text/html,application/xhtml+xml"})
        with http_open(req, timeout=max(1.5, min(timeout, 5.0)), engine="wechat_mp") as resp:
            raw = resp.read(_WECHAT_READ_BYTES).decode("utf-8", errors="replace")
    except Exception:
        return None
    def _g(pat: str) -> str:
        m = re.search(pat, raw, re.S | re.I)
        return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    title = _g(r'<meta\s+property="og:title"\s+content="([^"]*)"') or _g(r'<meta\s+name="twitter:title"\s+content="([^"]*)"')
    snippet = _g(r'<meta\s+property="og:description"\s+content="([^"]*)"') or _g(r'<meta\s+name="description"\s+content="([^"]*)"')
    account = _g(r'<meta\s+property="og:article:author"\s+content="([^"]*)"') or _g(r'<meta\s+name="author"\s+content="([^"]*)"')
    if not title or _WECHAT_JUNK_META_RE.search(title) or _WECHAT_JUNK_META_RE.search(snippet):
        return {}
    out = {"title": title, "snippet": snippet, "account": account}
    return {k: v for k, v in out.items() if v}


def _wechat_token_hit(q: str, blob: str) -> bool:
    """查询整词（CJK 连续串 / 拉丁词）至少一个原样出现在标题或摘要里。

    噪声门按整词判相关度：只命中「电池」这类子串的结果对「固态电池」是 0 分，
    整组会被判低相关丢弃。故这里用整词门，而不是 bigram 覆盖率。
    """
    toks = [t for t in re.findall(r"[a-z0-9]{2,}|[一-鿿]{2,}", (q or "").lower()) if t]
    if not toks: return True
    b = (blob or "").lower()
    return any(t in b for t in toks)


def _wechat_relevance(query: str, title: str, snippet: str) -> float:
    q = (query or "").lower(); blob = f"{title or ''} {snippet or ''}".lower()
    if not q or not blob: return 0.0
    units: list[str] = re.findall(r"[a-z0-9]{2,}", q)
    cjk = re.findall(r"[\u4e00-\u9fff]+", q)
    for seg in cjk:
        units.extend(seg[i:i + 2] for i in range(max(0, len(seg) - 1)))
        if len(seg) == 1: units.append(seg)
    if not units: return 0.0
    hit = sum(1 for u in set(units) if u in blob)
    return hit / len(set(units))


_WECHAT_YB_HOME = "https://so.qq.com/"
_WECHAT_YB_SEARCH = "https://so.qq.com/isearch"
_WECHAT_YB_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/160.0.0.0 Safari/537.36"
_WECHAT_YB_MIN_INTERVAL_S = 8.0     # 两次请求最小间隔：实测 10s 间隔 3/3 成功，连发会触发验证码
_WECHAT_YB_COOLDOWN_S = 300.0       # 撞验证码后的冷却窗，期间直接返回空（不打扰其它后端）
_WECHAT_YB_STATE: dict[str, Any] = {"opener": None, "last_ts": 0.0, "cooldown_until": 0.0}
_WECHAT_YB_LOCK = threading.Lock()


def _wechat_yb_time(raw: str) -> str:
    """元宝时间文案 → ISO 日期：今天/昨天/N天前/N小时前/N分钟前/YYYY-MM-DD。"""
    t = (raw or "").strip()
    if not t: return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t): return t
    now = datetime.now()
    if t == "今天": return now.strftime("%Y-%m-%d")
    if t == "昨天": return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    m = re.fullmatch(r"(\d+)\s*天前", t)
    if m: return (now - timedelta(days=int(m.group(1)))).strftime("%Y-%m-%d")
    m = re.fullmatch(r"(\d+)\s*(?:小时|分鐘|分钟)前", t)
    if m: return now.strftime("%Y-%m-%d")
    return ""


def _wechat_yb_parse(raw: str, limit: int) -> list[dict[str, Any]]:
    """解析 so.qq.com isearch?tab=weixin_article 结果页（<article class="result-card">）。"""
    def _clean(x: str) -> str:
        return html.unescape(re.sub(r"<[^>]+>", "", x or "")).strip()
    rows: list[dict[str, Any]] = []
    for block in re.findall(r'<article class="result-card".*?</article>', raw or "", re.S):
        m_link = re.search(r'href="(http[^"]*mp\.weixin\.qq\.com[^"]*)"', block)
        if not m_link: continue
        url = html.unescape(m_link.group(1))
        key = _wechat_article_key(url)
        if not key: continue
        m_title = re.search(r'linkid&quot;:&quot;title&quot;[^>]*>(.*?)</a>', block, re.S)
        m_acc = re.search(r'text-yb-primary">([^<]+)</span>', block)
        m_time = re.search(r'flex-shrink-0">([^<]+)</span>', block)
        m_snip = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        title = _clean(m_title.group(1)) if m_title else ""
        if not title: continue
        row: dict[str, Any] = {"title": title, "url": url, "snippet": _clean(m_snip.group(1)) if m_snip else "", "account": _clean(m_acc.group(1)) if m_acc else "", "_key": key}
        pub = _wechat_yb_time(_clean(m_time.group(1)) if m_time else "")
        if pub: row["published_at"] = pub
        rows.append(row)
        if len(rows) >= limit: break
    return rows


def _wechat_yuanbao_web_rows(q: str, want: int, to: float) -> list[dict[str, Any]]:
    """元宝搜索网页版「公众号」频道（so.qq.com tab=weixin_article，搜狗微信索引）。

    实测：腾讯元宝 WSA API 的索引不含 mp.weixin（Site=mp.weixin.qq.com 恒 0），
    但 so.qq.com 的「公众号」tab 返回真实公众号文章（标题/公众号名/时间/摘要/链接）。
    反爬：连发会跳 /captcha，故进程内共享 cookie 会话 + 最小间隔 + 撞墙冷却。
    """
    import http.cookiejar
    with _WECHAT_YB_LOCK:
        now = time.time()
        if now < float(_WECHAT_YB_STATE.get("cooldown_until") or 0): return []
        wait = _WECHAT_YB_MIN_INTERVAL_S - (now - float(_WECHAT_YB_STATE.get("last_ts") or 0))
        if wait > 0 and wait <= _WECHAT_YB_MIN_INTERVAL_S: time.sleep(wait)
        try:
            if _WECHAT_YB_STATE.get("opener") is None:
                jar = http.cookiejar.CookieJar()
                opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
                _WECHAT_YB_STATE["opener"] = opener
                req = urllib.request.Request(_WECHAT_YB_HOME, headers={"User-Agent": _WECHAT_YB_UA, "Accept-Language": "zh-CN,zh;q=0.9"})
                with http_open(req, timeout=min(max(2.0, to * 0.5), 8.0), engine="wechat_mp") as r: r.read(1)
            opener = _WECHAT_YB_STATE["opener"]
            url = _WECHAT_YB_SEARCH + "?" + urllib.parse.urlencode({"query": q, "tab": "weixin_article"})
            req = urllib.request.Request(url, headers={"User-Agent": _WECHAT_YB_UA, "Accept-Language": "zh-CN,zh;q=0.9", "Referer": _WECHAT_YB_HOME})
            with http_open(req, timeout=max(3.0, min(to, 10.0)), engine="wechat_mp") as resp:
                final = resp.geturl() if hasattr(resp, "geturl") else ""
                raw = resp.read(3 * 1024 * 1024).decode("utf-8", errors="replace")
            _WECHAT_YB_STATE["last_ts"] = time.time()
        except Exception as e:
            _WECHAT_YB_STATE["last_ts"] = time.time()
            logger.warning(f"wechat_mp 元宝公众号频道失败: {e}")
            return []
        if "/captcha" in str(final) or ("result-card" not in raw and "captcha" in raw.lower()):
            _WECHAT_YB_STATE["cooldown_until"] = time.time() + _WECHAT_YB_COOLDOWN_S
            note_failure("wechat_mp", "blocked", "captcha", "so.qq.com 公众号频道触发验证码，冷却 300s")
            return []
        return _wechat_yb_parse(raw, max(want * 3, 20))


_WECHAT_MP_BACKENDS: tuple[tuple[str, bool], ...] = (
    ("yuanbao_web", False),     # 元宝搜索网页版「公众号」频道（搜狗微信索引，免密钥，含公众号名/时间）
    ("exa", True),              # 站点下推 + 相关性最好（实测 6/6 命中）
    ("deepseek_search", True),  # 原生 site: 操作符，备选
    ("tavily", True),           # include_domains 下推，标题常为 URL（靠富化补）
    ("keenable_free", False),   # 免密钥兜底（相关性弱，但零成本）
)


def _wechat_backend_rows(q: str, backend: str, want: int, to: float, mode: str) -> list[dict[str, Any]]:
    """向支持 site 下推的后端要 mp.weixin.qq.com 结果（复用统一引擎入口，策略/预算口径一致）。"""
    from engines import search as _engine_search
    try:
        rows = _engine_search(q, backend, n=max(want * 2, 10), timeout=max(2.0, min(to, 8.0)), depth="fast", mode=mode, operators={"sites": [_WECHAT_MP_HOST]})
    except Exception as e:
        logger.warning(f"wechat_mp 后端 {backend} 失败: {e}")
        return []
    out: list[dict[str, Any]] = []
    for it in rows or []:
        if not isinstance(it, dict) or "error" in it: continue
        url = str(it.get("url") or "").strip()
        key = _wechat_article_key(url)
        if not key: continue
        out.append({"title": str(it.get("title") or "").strip(), "url": url, "snippet": " ".join(str(it.get("snippet") or "").split()), "account": str(it.get("account") or "").strip(), "_key": key})
    return out


def _wechat_backend_ready(backend: str, is_paid: bool, mode: str, paid_ok: bool) -> bool:
    if is_paid and (not paid_ok or mode == "budget"): return False
    try:
        from engine_state_view import check_engine_gate
        ok, _why = check_engine_gate(backend, mode=mode, paid_candidates=frozenset({backend}) if is_paid else frozenset(), paid_enabled=paid_ok)
        return bool(ok)
    except Exception:
        return True


def _build_wechat_mp_engine(spec: dict[str, Any]) -> Any:
    """微信公众号文章直连：对支持 site 下推的后端逐级检索 + 只留 /s 文章链 + 首 64KB 元数据富化。"""
    timeout = spec.get("timeout", 12)
    source_name = spec.get("_name") or "wechat_mp"

    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout
        want = max(1, min(int(n or 5), 10))
        q = _wechat_clean_query(kwargs.get("ori_question") or query)
        if not q: return []
        mode = str(kwargs.get("mode") or "auto")
        try:
            from paid_policy import paid_search_enabled
            paid_ok = paid_search_enabled()
        except ImportError:
            paid_ok = True
        from concurrent.futures import ThreadPoolExecutor
        for backend, is_paid in _WECHAT_MP_BACKENDS:
            if not _wechat_backend_ready(backend, is_paid, mode, paid_ok): continue
            if backend == "yuanbao_web":
                yb_rows = _wechat_yuanbao_web_rows(q, want, to)
                if yb_rows:
                    out_yb: list[dict[str, Any]] = []
                    seen_yb: set[str] = set()
                    for r in yb_rows:
                        if r["_key"] in seen_yb: continue
                        seen_yb.add(r["_key"])
                        title, snippet = r["title"], r["snippet"]
                        rel = _wechat_relevance(q, title, snippet)
                        if not _wechat_token_hit(q, f"{title} {snippet}"): continue
                        row_yb: dict[str, Any] = {"title": title[:200], "url": r["url"], "snippet": snippet[:300], "source": source_name, "score": rank_score(min(0.99, 0.9 + 0.09 * rel), len(out_yb))}
                        if r.get("account"): row_yb["account"] = r["account"][:80]
                        if r.get("published_at"): row_yb["published_at"] = r["published_at"]
                        out_yb.append(row_yb)
                    if out_yb:
                        out_yb.sort(key=lambda x: (-float(x.get("score") or 0),))
                        return out_yb[:want]
                continue
            rows = _wechat_backend_rows(q, backend, want, to, mode)
            if not rows: continue
            seen: set[str] = set(); uniq: list[dict[str, Any]] = []
            for r in rows:
                if r["_key"] in seen: continue
                seen.add(r["_key"]); uniq.append(r)
            head, tail = uniq[:want], uniq[want:]
            with ThreadPoolExecutor(max_workers=min(6, len(head))) as ex:
                metas = list(ex.map(lambda r: _wechat_fetch_meta(r["url"], to), head))
            out: list[dict[str, Any]] = []
            for r, meta in zip(head, metas):
                if meta == {}: continue  # 抓到了但不是有效文章页（删稿/参数错误/验证页）
                meta = meta or {}
                title = meta.get("title") or r["title"]
                snippet = meta.get("snippet") or r["snippet"]
                account = meta.get("account") or r["account"]
                if not title or title.lower() in (_WECHAT_MP_HOST, _WECHAT_MP_HOST + "/s"): title = snippet[:40] or r["url"]
                rel = _wechat_relevance(q, title, snippet)
                if not _wechat_token_hit(q, f"{title} {snippet}"): continue  # 主题整词零命中：不进结果（防噪声门整组判低相关）
                row: dict[str, Any] = {"title": title[:200], "url": r["url"], "snippet": snippet[:300], "source": source_name, "score": rank_score(min(0.99, 0.9 + 0.09 * rel), len(out))}
                if account: row["account"] = account[:80]
                out.append(row)
            for r in tail:
                title = r["title"] if r["title"] and r["title"].lower() not in (_WECHAT_MP_HOST, _WECHAT_MP_HOST + "/s") else (r["snippet"][:40] or r["url"])
                rel = _wechat_relevance(q, title, r["snippet"])
                if not _wechat_token_hit(q, f"{title} {r['snippet']}"): continue
                row = {"title": title[:200], "url": r["url"], "snippet": r["snippet"][:300], "source": source_name, "score": rank_score(min(0.9, 0.8 + 0.1 * rel), len(out))}
                if r.get("account"): row["account"] = r["account"][:80]
                out.append(row)
            if out:
                out.sort(key=lambda x: (-float(x.get("score") or 0),))
                return out[:want]
        return []

    return _engine
