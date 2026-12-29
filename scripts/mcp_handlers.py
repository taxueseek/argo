#!/usr/bin/env python3
"""mcp_handlers.py — MCP 工具执行逻辑与集中分发。"""
from __future__ import annotations
import copy, functools, importlib, importlib.util, json, os, subprocess, sys, threading, time, cli_io
from typing import Any
from mcp_compact import (_cap_extract_output, _compact_research_result, _compact_search_result, _trim_snippet)
from mcp_local import (_LOCAL_READ_ALLOWED_EXTS, _local_read_preview, _local_read_whitelist, _seek_py, handle_local_read, handle_local_search, handle_recompute)
from cache_guard import no_cache_enabled
from mcp_warm import (_prewarm_anysearch_connection, _resolve_research_profile as _warm_resolve_research_profile, _search_social_platforms as _warm_search_social_platforms, _warm_core_async as _warm_core_async_impl)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ARGO_DIR = os.path.dirname(SCRIPT_DIR)  # argo 根目录
sys.path.insert(0, SCRIPT_DIR)
SUB_SKILLS_DIR = os.path.join(ARGO_DIR, "sub-skills")
if os.path.isdir(SUB_SKILLS_DIR):
    for sub in os.listdir(SUB_SKILLS_DIR):
        sub_path = os.path.join(SUB_SKILLS_DIR, sub)
        if os.path.isdir(sub_path) and sub_path not in sys.path: sys.path.append(sub_path)
os.chdir(ARGO_DIR)
sys.stderr.write("[argo-mcp] starting (lazy imports enabled)\n")
sys.stderr.flush()
_cache_instance = None
_module_cache: dict[str, Any] = {}
_L1_LOCK = threading.Lock()
_L1_CACHE: dict[tuple, tuple[float, Any]] = {}
_L1_TTL_S = 120.0
_L1_MAX = 128

def _l1_get(key: tuple) -> Any | None:
    if no_cache_enabled(): return None
    with _L1_LOCK:
        hit = _L1_CACHE.get(key)
        if hit is not None and (time.monotonic() - hit[0]) < _L1_TTL_S: return copy.deepcopy(hit[1])
    return None

def _l1_set(key: tuple, val: Any) -> None:
    if no_cache_enabled(): return
    with _L1_LOCK:
        if len(_L1_CACHE) >= _L1_MAX: _L1_CACHE.pop(next(iter(_L1_CACHE)), None)
        _L1_CACHE[key] = (time.monotonic(), copy.deepcopy(val))
def _lazy_cached(module_name: str):
    m = _module_cache.get(module_name)
    if m is None: m = importlib.import_module(module_name); _module_cache[module_name] = m
    return m
_TL_REDACTED = threading.local()
def _get_cache():
    global _cache_instance
    if _cache_instance is None:
        with _L1_LOCK:
            if _cache_instance is None:
                cache = _lazy_cached("cache"); _cache_instance = cache.get_shared_cache()
    return _cache_instance
def _dumps(obj: Any, pretty: bool = False) -> str: return cli_io.dumps_pretty(obj) if pretty else cli_io.dumps(obj)
def _err_is(message: str) -> dict[str, Any]: return {"content": [{"type": "text", "text": _dumps({"error": message})}], "isError": True}
def _fetch_failure_next_step(payload: Any) -> str:
    """把常见抓取失败映射成模型可直接执行的下一步建议。"""
    error = str((payload or {}).get("error") or "").lower() if isinstance(payload, dict) else ""
    if "robots" in error:
        return "站点 robots.txt 禁止自动抓取：请改用搜索结果中的其它来源，或寻找转载/镜像链接"
    if "ssrf" in error or "私有" in error or "保留段" in error:
        return "目标地址属于私有或保留网段并被安全策略拦截：请改用公网 URL"
    if "empty content" in error or "no readable" in error or "nothing extracted" in error:
        return "页面未提取到可读正文（可能需要登录或动态渲染）：请换来源，或用浏览器查看"
    if "timeout" in error or "timed out" in error:
        return "抓取超时：请稍后重试，或改用更具体的 URL 或镜像"
    return "抓取失败：请改用其它来源，或确认 URL 是否需要登录或授权"
def _ok(payload: Any, pretty: bool = False) -> dict[str, Any]:
    try:
        from secret_guard import redact_data
    except ImportError:
        raise RuntimeError("secret_guard 不可用：拒绝输出未经脱敏的工具结果")
    payload = redact_data(payload)
    res = {"content": [{"type": "text", "text": _dumps(payload, pretty=pretty)}]}
    _TL_REDACTED.obj = res
    return res
def _warm_core_async() -> None: _warm_core_async_impl(_lazy_cached, _get_cache)
def _resolve_research_profile(arguments: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]: return _warm_resolve_research_profile(arguments, _lazy_cached)
def _search_social_platforms(platforms: list[str], query: str, n: int, timeout: float = 20.0, **kwargs) -> tuple[dict[str, list], list[str], list[str]]: return _warm_search_social_platforms(platforms, query, n, timeout=timeout, lazy_cached_fn=_lazy_cached, **kwargs)
def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "")
    if raw == "": return default
    return raw.strip().lower() in ("1", "true", "yes", "on")
def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "")
    if raw == "": return default
    try:
        return int(raw)
    except ValueError:
        return default
def _clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(int(value), hi))
    except (TypeError, ValueError):
        return default
class _InvalidParam(Exception):
    """工具参数类型/取值非法：外层转 -32602（区别于引擎内部故障的 -32000）。"""
def _int_param(arguments: dict[str, Any], key: str, default: int) -> int:
    value = arguments.get(key, default)
    try:
        return int(value)
    except (TypeError, ValueError):
        raise _InvalidParam(f"{key} 必须是整数，收到 {value!r}")
# 退役别名必填回退（方案乙 2026-12-17）：旧名退出 TOOLS 后查不到 schema，
# 必填校验必须保留原口径，否则缺参会穿透到 handler 炸成 -32000。
_ALIAS_REQUIRED: dict[str, tuple[str, ...]] = {
    "argo_social_search": ("query",), "argo_job": ("query",),
    "argo_pdf": ("url",), "argo_article": ("url",), "argo_extract": ("url",),
}
def _required_params(name: str) -> tuple[str, ...]:
    try:
        from mcp_tools import TOOLS as _TOOLS
    except Exception:
        return _ALIAS_REQUIRED.get(name, ())
    for entry in _TOOLS or ():
        if isinstance(entry, dict) and entry.get("name") == name: req = (entry.get("inputSchema") or {}).get("required"); return tuple(req) if isinstance(req, list) else ()
    return _ALIAS_REQUIRED.get(name, ())
# 历史兼容键（不在 schema 声明内但 handler 仍读，传了就生效）：未知键拒绝前
# 必须放行本表，否则存量调用（timeout 数值守卫、pretty 输出等）会集体误伤。
# "*" 为全工具通用；其余按工具仅在本工具分支被读到的键登记。
_EXTRA_ACCEPTED: dict[str, frozenset[str]] = {
    "*": frozenset({"pretty", "timeout", "num", "skip_cache"}),
    "argo_search": frozenset({"city", "fetch_detail", "loose"}),
    "argo_fetch": frozenset({"summary"}),
    "argo_research": frozenset({"cite_bind", "cross_lingual_trace", "followup", "pointer_only", "write_report"}),
    "argo_local_search": frozenset({"mode"}),
    "argo_crawl": frozenset({"timeout"}),
}
_ALIAS_CANONICAL: dict[str, str] = {
    "argo_social_search": "argo_search", "argo_job": "argo_search",
    "argo_pdf": "argo_fetch", "argo_article": "argo_fetch", "argo_extract": "argo_fetch",
}
def _unknown_params(name: str, arguments: dict[str, Any]) -> list[str]:
    """返回未登记的参数名（排序后的键名清单）。规范工具查 TOOLS schema，
    退役别名查其规范入口 schema；兼容键与 CORE 隐藏字段一并放行。"""
    canonical = _ALIAS_CANONICAL.get(name, name)
    try:
        from mcp_tools import TOOLS as _TOOLS, CORE_HIDDEN_PARAMS
    except Exception:
        return []
    allowed: set[str] = set()
    for entry in _TOOLS or ():
        if isinstance(entry, dict) and entry.get("name") == canonical:
            allowed |= set(((entry.get("inputSchema") or {}).get("properties") or {}).keys())
            break
    allowed |= set(CORE_HIDDEN_PARAMS.get(canonical, frozenset()))
    allowed |= set(_EXTRA_ACCEPTED.get("*", frozenset()))
    allowed |= set(_EXTRA_ACCEPTED.get(name, frozenset()))
    allowed |= set(_EXTRA_ACCEPTED.get(canonical, frozenset()))
    return sorted(k for k in arguments if k not in allowed)
def _mcp_job_search(arguments: dict[str, Any], *, pretty: bool, intent_res: dict[str, Any] | None = None) -> dict[str, Any]:
    """MCP 招聘入口：复用 job_bridge（统一 outcome/truncated 契约 + SearchCache），limit=None 保持全量返回。"""
    bridge = _lazy_cached("job_bridge")
    try:
        out = bridge.search(
            arguments["query"], city=arguments.get("city", ""),
            n=_clamp_int(arguments.get("max_results", arguments.get("num", 5)), 5, 1, 20), limit=None,
            platforms=arguments.get("platforms", ""), loose=bool(arguments.get("loose", False)),
            fetch_n=_clamp_int(arguments.get("fetch_detail", 0), 0, 0, 10),
            skip_cache=_env_bool("ARGO_MCP_SKIP_CACHE", no_cache_enabled()), cache=_get_cache(),
            intent_reason=(intent_res or {}).get("reason", ""),
        )
    except ValueError as e:
        return {"content": [{"type": "text", "text": _dumps({"error": str(e)})}], "isError": True}
    if intent_res is not None:
        out["intent_resolution"] = {"intent": intent_res["intent"], "engine": intent_res["engine"], "domain": intent_res.get("domain"), "depth": intent_res["depth"], "degraded": intent_res.get("degraded"), "reason": intent_res.get("reason")}
    return _ok(out, pretty=pretty)


def execute_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """执行 MCP 工具，按需导入模块。"""
    pretty = _env_bool("ARGO_MCP_PRETTY", bool(arguments.get("pretty", False)))
    try:
        unknown = _unknown_params(name, arguments)
        if unknown: return {"content": [{"type": "text", "text": _dumps({"error": {"code": -32602, "message": f"未知参数: {', '.join(unknown)}（该工具支持的参数见 tools/list 的 inputSchema）"}})}], "isError": True}
        missing = [p for p in _required_params(name) if p not in arguments or arguments[p] is None]
        if missing: return {"content": [{"type": "text", "text": _dumps({"error": {"code": -32602, "message": f"Missing required parameter(s): {', '.join(missing)}"}})}], "isError": True}
        if name == "argo_social_search": args = dict(arguments); args["domain"] = "social"; return execute_tool("argo_search", args)
        elif name == "argo_job": args = dict(arguments); args["domain"] = "job"; return execute_tool("argo_search", args)
        elif name == "argo_pdf": args = dict(arguments); args["mode"] = "pdf"; return execute_tool("argo_fetch", args)
        elif name == "argo_article": args = dict(arguments); args["mode"] = "article"; return execute_tool("argo_fetch", args)
        if name == "argo_search":
            from route_policy import GROK_ENGINES, GROK_TIMEOUT_CAP, grok_route_error
            domain = arguments.get("domain", "web")
            engine = arguments.get("engine", "auto")
            error = grok_route_error(engine, domain)
            if error:
                return _err_is(error)
            _as_of = None
            if arguments.get("as_of") is not None:
                if domain != "web":
                    return _err_is("--as-of 仅用于 domain=web，且需显式指定支持时间点检索的引擎")
                from time_utils import normalize_as_of
                from engine_capabilities import validate_request as _validate_cap
                try:
                    _as_of = normalize_as_of(arguments.get("as_of"))
                except ValueError as e:
                    return _err_is(str(e))
                _cap_err = _validate_cap(engine, _as_of)
                if _cap_err:
                    return _err_is(_cap_err)
            # 时间窗入参与 CLI 同源校验（is_valid_time_window）：此前 MCP 入口不校验，
            # since="garbage" 会原样回显在响应里且 time_filtered=0，调用方误以为已筛过。
            from time_utils import is_valid_time_window as _valid_window, WINDOW_FORMATS_HINT as _win_hint
            for _wk in ("since", "until"):
                _wv = arguments.get(_wk)
                if not _valid_window(_wv):
                    raise _InvalidParam(f"{_wk} 无法解析的时间窗 {_wv!r}：{_win_hint}")
            if domain == "social":
                platforms_str = arguments.get("platforms", "hackernews,zhihu,bilibili"); platforms = [p.strip() for p in platforms_str.split(",") if p.strip()]; query = arguments["query"]
                n = _clamp_int(arguments.get("max_results", arguments.get("num", 5)), 5, 1, 20)
                from x_keyword_route import X_ENGINES
                if engine in X_ENGINES: platforms = ["twitter"]
                outcomes = []
                timeout = 20
                if engine == "grok_x":
                    timeout = min(GROK_TIMEOUT_CAP, _env_int("ARGO_MCP_TIMEOUT", _int_param(arguments, "timeout", GROK_TIMEOUT_CAP)))
                platform_results, engines_used, errors = _search_social_platforms(platforms, query, n, timeout=timeout, x_engine=engine if engine in X_ENGINES else "auto", since=arguments.get("since"), until=arguments.get("until"), outcomes=outcomes)
                if str(arguments.get("mode", "text")).strip().lower() in ("sentiment", "social-sentiment"): research_mod = _lazy_cached("research"); output = research_mod.aggregate_social_sentiment(query=query, platforms=platforms, platform_results=platform_results)
                else:
                    all_results: list = []
                    for p in platforms: all_results.extend(platform_results.get(p) or [])
                    output = {"query": query, "platforms": platforms, "results": all_results, "count": len(all_results), "engines_used": engines_used}
                if outcomes: output["engine_outcomes"] = outcomes; output["engines_used"] = engines_used
                if errors: output["errors"] = errors
                return _ok(output, pretty=pretty)
            elif domain == "job":
                return _mcp_job_search(arguments, pretty=pretty)
            elif domain == "local": return handle_local_search(arguments, pretty=pretty, ok_fn=_ok, clamp_int_fn=_clamp_int, lazy_cached_fn=_lazy_cached)
            depth = arguments.get("depth", "fast")
            mode = arguments.get("mode", "auto")
            intent_res = None
            if arguments.get("intent"):
                from intent_router import resolve_intent
                try:
                    intent_res = resolve_intent(str(arguments["intent"]).strip().lower(), engine=engine, domain=None, depth=str(depth), mode=str(mode))
                except ValueError as e:
                    return _err_is(str(e))
                engine = intent_res.get("engine") or engine
                depth = intent_res.get("depth") or depth
                if intent_res.get("intent") == "job" and engine == "job":
                    out = _mcp_job_search(arguments, pretty=pretty, intent_res=intent_res)
                    if out.get("isError"): return out
                    return out
            search_mod = _lazy_cached("search")
            result = search_mod.super_search(
                query=arguments["query"],
                engine=engine,
                n=arguments.get("max_results", 5),
                skip_cache=_env_bool("ARGO_MCP_SKIP_CACHE", no_cache_enabled() or bool(arguments.get("skip_cache", False))),
                timeout=_env_int("ARGO_MCP_TIMEOUT", _int_param(arguments, "timeout", GROK_TIMEOUT_CAP if engine in GROK_ENGINES else 10)),
                depth=depth,
                mode=mode,
                since=arguments.get("since"),
                until=arguments.get("until"),
                as_of=_as_of,
                sort=arguments.get("sort", "relevance"),
                include_local=bool(arguments.get("include_local", True)),
                include_domains=arguments.get("include_domains") or None,
                exclude_domains=arguments.get("exclude_domains") or None,
                engines_boost=intent_res.get("engines_boost") if intent_res else None,
                engine_domain=intent_res.get("domain") if intent_res else None,
                academic_pipe=bool(intent_res and intent_res.get("intent") == "academic"),
                declared_intent=(intent_res.get("intent") if intent_res else None),
                cache=_get_cache(),
                envelope=False,
                context="search",
            )
            if intent_res is not None:
                result["intent_resolution"] = {"intent": intent_res["intent"], "engine": intent_res["engine"], "domain": intent_res.get("domain"), "depth": intent_res["depth"], "degraded": intent_res.get("degraded"), "reason": intent_res.get("reason")}
                if intent_res.get("warnings"): result["intent_resolution"]["warnings"] = intent_res["warnings"]
            summary = arguments.get("summary", True)
            if summary or not pretty: payload = _compact_search_result(result, summary=bool(summary))
            else:
                payload = result
            if str(depth).lower() == "deep" and isinstance(payload, dict) and payload.get("count"):
                payload.setdefault("research_hint", "深度检索已完成；若还需多来源对比、连续取证或形成研究报告，请改用 wide_research（或 argo_research），避免多轮重复 argo_search。")
            return _ok(payload, pretty=pretty)
        elif name == "argo_code":
            code_mod = _lazy_cached("code_search")
            try:
                payload = code_mod.search_code(
                    str(arguments.get("mode") or ""), arguments["query"],
                    repo=arguments.get("repo") or None, lang=arguments.get("lang") or None,
                    path=arguments.get("path") or None, library=arguments.get("library") or None,
                    regex=bool(arguments.get("regex", False)), full=bool(arguments.get("full", False)),
                    n=_clamp_int(arguments.get("max_results", 5), 5, 1, 10),
                )
            except ValueError as e:
                raise _InvalidParam(str(e)) from None
            return _ok(payload, pretty=pretty)
        elif name == "argo_local_search": return handle_local_search(arguments, pretty=pretty, ok_fn=_ok, clamp_int_fn=_clamp_int, lazy_cached_fn=_lazy_cached)
        elif name == "argo_local_read": return handle_local_read(arguments, pretty=pretty, ok_fn=_ok, int_param_fn=_int_param)
        elif name == "argo_recompute": return handle_recompute(arguments, pretty=pretty, ok_fn=_ok, clamp_int_fn=_clamp_int)
        elif name == "argo_research":
            mode = arguments.get("mode", "auto")
            if mode == "wide":
                wide_mod = _lazy_cached("wide_research")
                raw_tracks = arguments.get("tracks")
                parsed_tracks = wide_mod.normalize_tracks(raw_tracks, 9) if raw_tracks else None
                out = wide_mod.run_wide_research(
                    question=arguments["query"],
                    tracks=parsed_tracks,
                    preset=str(arguments.get("preset") or ""),
                    max_results=_clamp_int(arguments.get("max_results", 5), 5, 1, 10),
                    depth=str(arguments.get("depth") or "balanced"),
                    mode="auto",
                    followup=bool(arguments.get("followup", True)),
                    cite_bind=bool(arguments.get("cite_bind", False)),
                    write_report=bool(arguments.get("write_report", False)),
                    write_html=bool(arguments.get("write_html", False)),
                    pointer_only=bool(arguments.get("pointer_only", False)),
                )
                return _ok(out, pretty=pretty)
            research_mod = _lazy_cached("research")
            if mode == "social-sentiment":
                platforms_str = arguments.get("platforms", "hackernews,zhihu,bilibili"); platforms = [p.strip() for p in platforms_str.split(",") if p.strip()]
                result = research_mod.social_sentiment_research(query=arguments["query"], platforms=platforms, max_results=arguments.get("max_results", 5))
            else:
                profile, profile_key = _resolve_research_profile(arguments); num_sub = arguments.get("num_sub_queries"); max_results = arguments.get("max_results"); depth = arguments.get("depth")
                if profile:
                    num_sub = num_sub if num_sub is not None else profile.get("sub_queries", 4); max_results = max_results if max_results is not None else profile.get("max_results", 5)
                    depth = depth if depth is not None else profile.get("depth", "balanced")
                result = research_mod.deep_research(query=arguments["query"], num_sub_queries=int(num_sub or 4), max_results=int(max_results or 5), depth=str(depth or "balanced"), mode=mode, profile=profile, work_packages=arguments.get("work_packages"), allow_recompute=bool(arguments.get("allow_recompute", False)), cross_lingual_trace=bool(arguments.get("cross_lingual_trace", False)))
                if profile and profile_key: result["topic_profile"] = profile.get("name"); result["topic_profile_key"] = profile_key
            summary = arguments.get("summary", True)
            if result.get("mode") == "social-sentiment": payload = result
            elif summary or not pretty: payload = _compact_research_result(result, summary=bool(summary))
            else:
                payload = result
            return _ok(payload, pretty=pretty)
        elif name == "argo_evidence":
            results_json_str = arguments.get("results_json", "")
            ev_ckey = ("evidence", arguments["query"], results_json_str, int(arguments.get("max_results", 10)))
            cached_ev = _l1_get(ev_ckey)
            if cached_ev is not None: return _ok(cached_ev, pretty=pretty)
            if not results_json_str or not results_json_str.strip():
                search_mod = _lazy_cached("search"); search_result = search_mod.super_search(query=arguments["query"], n=arguments.get("max_results", 10), depth="fast", mode="auto", cache=_get_cache())
                results = search_result.get("results", [])
            else:
                results_data = json.loads(results_json_str); results = results_data.get("results", [])
            evidence_mod = _lazy_cached("evidence"); result = evidence_mod.compute_credibility(results, arguments["query"]); _l1_set(ev_ckey, result); return _ok(result, pretty=pretty)
        elif name == "argo_clarify":
            cl_ckey = ("clarify", arguments["query"])
            cached_cl = _l1_get(cl_ckey)
            if cached_cl is not None: return _ok(cached_cl, pretty=pretty)
            clarify_mod = _lazy_cached("clarify"); analysis = clarify_mod.analyze_query(arguments["query"]); routing = clarify_mod.recommend_routing(analysis); analysis["routing"] = routing; _l1_set(cl_ckey, analysis); return _ok(analysis, pretty=pretty)
        elif name == "argo_crawl":
            from engine_states import FETCH_CONTEXTDEV as _CONTEXTDEV
            crawl_mod = _lazy_cached("crawl"); strategy = str(arguments.get("strategy", "auto")).strip().lower()
            if strategy not in ("auto", "bfs", "sitemap", _CONTEXTDEV, "map"): raise _InvalidParam(f"strategy 不支持: {strategy}")
            if strategy == "map": max_pages = _clamp_int(arguments.get("max_pages", 100), 100, 1, 1000)
            elif strategy in (_CONTEXTDEV, "auto"): max_pages = _clamp_int(arguments.get("max_pages", 10), 10, 1, 500)
            else: max_pages = _clamp_int(arguments.get("max_pages", 10), 10, 1, 50)
            max_depth = _clamp_int(arguments.get("max_depth", 2), 2, 0 if strategy in (_CONTEXTDEV, "auto") else 1, 5)
            if "stop_after_ms" in arguments:
                stop_after_ms = _int_param(arguments, "stop_after_ms", 30000)
                if not 10000 <= stop_after_ms <= 110000: raise _InvalidParam("stop_after_ms 需在 10000-110000 之间")
            else: stop_after_ms = 30000
            if "wait_ms" in arguments:
                wait_ms = _int_param(arguments, "wait_ms", 500)
                if not 0 <= wait_ms <= 30000: raise _InvalidParam("wait_ms 需在 0-30000 之间")
            else: wait_ms = 500
            timeout = _env_int("ARGO_MCP_TIMEOUT_CRAWL", _int_param(arguments, "timeout", 8))
            query = str(arguments.get("query") or ""); url = arguments["url"]
            include_subdomains = bool(arguments.get("include_subdomains", False)); pdf = bool(arguments.get("pdf", False))
            url_rx = str(arguments.get("url_regex") or ""); exclude_rx = str(arguments.get("exclude_url_regex") or "")
            main_only = bool(arguments.get("main_only", True))
            if strategy == "sitemap": result = crawl_mod.crawl_sitemap(url, max_pages=max_pages, timeout=timeout)
            elif strategy == "bfs": result = crawl_mod.crawl_bfs(url, max_pages=max_pages, max_depth=max_depth, timeout=timeout)
            elif strategy == _CONTEXTDEV:
                result = crawl_mod.crawl_contextdev(url, max_pages=max_pages, max_depth=max_depth, stop_after_ms=stop_after_ms,
                    query=query, wait_for_ms=wait_ms, include_subdomains=include_subdomains, pdf=pdf, url_regex=url_rx,
                    exclude_url_regex=exclude_rx, main_content_only=main_only)
            elif strategy == "map":
                result = crawl_mod.crawl_map(url, max_pages=max_pages, include_subdomains=include_subdomains,
                    url_regex=url_rx, exclude_url_regex=exclude_rx, query=query)
            else:
                result = crawl_mod.crawl_auto(url, max_pages=max_pages, max_depth=max_depth, timeout=timeout,
                    query=query, stop_after_ms=stop_after_ms, wait_for_ms=wait_ms, include_subdomains=include_subdomains, pdf=pdf,
                    url_regex=url_rx, exclude_url_regex=exclude_rx, main_content_only=main_only)
            if isinstance(result, dict) and result.get("outcome") == "error":
                payload = {k: v for k, v in result.items() if k != "pages"}; payload["error"] = payload.get("error") or "crawl failed"
                res = _ok(payload, pretty=pretty); res["isError"] = True; return res
            return _ok(result, pretty=pretty)
        elif name == "argo_fetch":
            url = arguments["url"]; mode = arguments.get("mode", "text")
            if "answer_offset" in arguments and (mode != "text" or type(arguments["answer_offset"]) is not int or arguments["answer_offset"] < 0): raise ValueError("answer_offset 仅用于 text 模式，须为非负整数。")
            if "answer_offset" in arguments:
                from zhihu_answer_fetch import match_answer
                if not match_answer(url): raise ValueError("answer_offset 需要精确的知乎回答 URL。")
            def _wrap_fetch(payload: Any) -> Any:
                if not isinstance(payload, dict): return payload
                try:
                    from content_boundary import CONTENT_TRUST_UNTRUSTED, strip_boundary_markers
                    payload["content_trust"] = CONTENT_TRUST_UNTRUSTED
                    for field in ("title", "content", "text", "markdown"):
                        if isinstance(payload.get(field), str): payload[field] = strip_boundary_markers(payload[field])
                except ImportError:
                    pass
                return payload
            from urllib.parse import urlparse as _urlparse
            from url_safety import check_url as _check_url
            _is_pdf_req = url.lower().endswith(".pdf") or ".pdf?" in url.lower() or mode == "pdf"
            if not _is_pdf_req:
                # 先校验数值参数类型（守住 -32602 参数契约），再执行 SSRF 边界校验。
                _int_param(arguments, "timeout", 15)
                _int_param(arguments, "max_chars", 8000)
                _url_ok, _url_err = _check_url(url)
                if not _url_ok:
                    return {"content": [{"type": "text", "text": _dumps({"success": False, "error": f"URL 被安全边界拦截: {_url_err}"})}], "isError": True}
            elif "://" in url:
                _url_ok, _url_err = _check_url(url)
                if not _url_ok:
                    return {"content": [{"type": "text", "text": _dumps({"success": False, "error": f"URL 被安全边界拦截: {_url_err}"})}], "isError": True}
            if (_urlparse(url).hostname or "").lower() == "mp.weixin.qq.com" or mode == "article":
                article_mod = _lazy_cached("article")
                try:
                    out = article_mod.fetch_article(url, timeout=_env_int("ARGO_MCP_TIMEOUT_FETCH", _int_param(arguments, "timeout", 30)))
                except ValueError as e:
                    return {"content": [{"type": "text", "text": _dumps({"error": str(e)})}], "isError": True}
                if out.get("ok"):
                    max_c = _clamp_int(_int_param(arguments, "max_chars", 20000), 20000, 500, 50000)
                    if len(out.get("content", "")) > max_c:
                        out["content"] = out["content"][:max_c]
                        out["truncated"] = True
                return _ok(_wrap_fetch(out), pretty=pretty)
            if url.lower().endswith(".pdf") or ".pdf?" in url.lower() or mode == "pdf": pdf_mod = _lazy_cached("pdf_extract"); result = pdf_mod.extract_pdf(url_or_path=url, pages=arguments.get("pages"), password=arguments.get("password")); return _ok(_wrap_fetch(result), pretty=pretty)
            if mode == "extract":
                extract_mod = _lazy_cached("extract"); fetch_mod = _lazy_cached("fetch_v3"); emode = arguments.get("extract_mode", "all"); max_chars = _clamp_int(_int_param(arguments, "max_chars", 8000), 8000, 500, 50000)
                fetch_result = fetch_mod.fetch_page_v3(url, max_chars=max_chars, timeout=_env_int("ARGO_MCP_TIMEOUT_FETCH", _int_param(arguments, "timeout", 15)), raw=True)
                if not fetch_result["success"]: return {"content": [{"type": "text", "text": _dumps({"error": fetch_result.get("error", "fetch failed")})}], "isError": True}
                html = fetch_result["html"]; output = {}
                if emode in ("tables", "all"): output["tables"] = extract_mod.extract_tables(html)
                if emode in ("metadata", "all"): output["metadata"] = extract_mod.extract_metadata(html)
                if emode in ("jsonld", "all"): output["jsonld"] = extract_mod.extract_jsonld(html)
                output["url"] = fetch_result["url"]; return _ok(_wrap_fetch(_cap_extract_output(output)), pretty=pretty)
            focus_query = arguments.get("focus"); fetch_v3_mod = _lazy_cached("fetch_v3")
            result = fetch_v3_mod.fetch_v3(url=url, max_chars=fetch_v3_mod._focus_fetch_chars(_clamp_int(_int_param(arguments, "max_chars", 8000), 8000, 500, 50000), focus_query), timeout=_env_int("ARGO_MCP_TIMEOUT_FETCH", _int_param(arguments, "timeout", 15)), skip_cache=bool(arguments.get("skip_cache", False)), use_browser_fallback=True, force_browser=arguments.get("use_browser", False), answer_offset=arguments.get("answer_offset"))
            if focus_query and result.get("success"):
                focus_mod = _lazy_cached("focus_extract"); focus_mod.apply_focus(result, focus_query, max_chars=_clamp_int(_int_param(arguments, "max_chars", 8000), 8000, 500, 50000))
                from zhihu_answer_fetch import finish_focus
                finish_focus(result, _clamp_int(_int_param(arguments, "max_chars", 8000), 8000, 500, 50000))
                if not result.get("focus_applied"): result["focus_note"] = "内容未达聚焦阈值，按字符上限返回"
            if arguments.get("summary", True) and isinstance(result.get("content"), str):
                max_c = _clamp_int(_int_param(arguments, "max_chars", 8000), 8000, 500, 50000)
                if len(result["content"]) > max_c:
                    result["content"] = result["content"][:max_c]
                    result["truncated"] = True
            if isinstance(result, dict):
                result.pop("html", None)
                if not arguments.get("include_links", False): result.pop("links", None)
            fetched = _wrap_fetch(result)
            if isinstance(fetched, dict) and (fetched.get("success") is False or (fetched.get("success") is True and not str(fetched.get("content") or "").strip())):
                if fetched.get("success") is not False: fetched["success"] = False
                fetched.setdefault("next_step", _fetch_failure_next_step(fetched))
                res = _ok(fetched, pretty=pretty); res["isError"] = True; return res
            return _ok(fetched, pretty=pretty)
        elif name == "argo_screenshot":
            import time as _time
            import tempfile
            from url_safety import check_url as _check_url
            _ss_ok, _ss_err = _check_url(str(arguments.get("url") or ""))
            if not _ss_ok:
                return {"content": [{"type": "text", "text": _dumps({"success": False, "error": f"URL 被安全边界拦截: {_ss_err}"})}], "isError": True}
            raw_out = arguments.get("output_path")
            if raw_out:
                import argo_paths as _ap
                resolved_out = os.path.realpath(os.path.expanduser(str(raw_out)))
                allowed_roots = [os.path.realpath(tempfile.gettempdir()), os.path.realpath("/tmp"), os.path.realpath(str(_ap.state_root()))]
                if not any(resolved_out.startswith(r + os.sep) for r in allowed_roots):
                    return {"content": [{"type": "text", "text": _dumps({"success": False, "error": "output_path 须位于临时目录或 ARGO_STATE_DIR 内部"})}], "isError": True}
                output = resolved_out
            else:
                output = os.path.join(tempfile.gettempdir(), f"argo_screenshot_{int(_time.time() * 1000)}_{os.getpid()}.png")
            full_page = arguments.get("full_page", False)
            try:
                cdp_mod = _lazy_cached("chrome_cdp")
                with cdp_mod.ChromeCDP(auto_start=True) as cdp:
                    cdp.navigate(arguments["url"]); path = cdp.screenshot(output, full_page=full_page)
                    if path and os.path.exists(path): return _ok({"success": True, "screenshot": path, "url": arguments["url"]}, pretty=pretty)
                    return {"content": [{"type": "text", "text": _dumps({"success": False, "error": "screenshot failed"})}], "isError": True}
            except Exception as e:
                return {"content": [{"type": "text", "text": _dumps({"success": False, "error": str(e)[:200]})}], "isError": True}
        surface = _lazy_cached("mcp_handlers_surface"); surface_result = surface.handle_surface_tool(name, arguments, pretty=pretty)
        if surface_result is not None: return surface_result
        else:
            return {"content": [{"type": "text", "text": _dumps({"error": {"code": -32601, "message": f"Unknown tool: {name}"}})}], "isError": True}
    except _InvalidParam as e:
        return {"content": [{"type": "text", "text": _dumps({"error": {"code": -32602, "message": f"Invalid parameter: {e}"}})}], "isError": True}
    except Exception as e:
        return {"content": [{"type": "text", "text": _dumps({"error": {"code": -32000, "message": f"{type(e).__name__}: {e}"}})}], "isError": True}
