#!/usr/bin/env python3
"""search_v3.py — local-search 主入口 v3"""
from __future__ import annotations
import argparse, atexit, functools, json, logging, os, re, shlex, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
_TMP_FILES: set[str] = set()
def _cleanup_tmp_files() -> None:
    for p in list(_TMP_FILES):
        try:
            os.unlink(p)
        except OSError:
            pass
        _TMP_FILES.discard(p)
atexit.register(_cleanup_tmp_files)
SKILL_DIR = Path(__file__).resolve().parent
UNIFIED_SCRIPT_DIR = SKILL_DIR.parent.parent / "scripts"
if str(SKILL_DIR) not in sys.path: sys.path.insert(0, str(SKILL_DIR))
if UNIFIED_SCRIPT_DIR.exists() and str(UNIFIED_SCRIPT_DIR) not in sys.path: sys.path.insert(1, str(UNIFIED_SCRIPT_DIR))
try:
    from cache import SearchCache
except ImportError:
    SearchCache = None  # type: ignore
from engine_registry import EngineRegistry, get_registry
from local_health_check import get_available_engines
from smart_router import route_query
def _no_cache_enabled(skip_cache: bool) -> bool:
    """无缓存开关：与 cache_guard.no_cache_enabled 同源；缺 scripts 目录时退回 engine_env.flag_value。

    此前兜底手写真值集（1/true/yes/on/y/t），与 engine_env.flag_value「非假值即为真」口径不同：
    ARGO_NO_CACHE=maybe 在主搜索绕过缓存、这里照常命中（2026-12-26 实测）。"""
    try:
        from cache_guard import no_cache_enabled
        return no_cache_enabled(skip_cache)
    except ImportError:
        if skip_cache:
            return True
        try:
            from engine_env import flag_value
            return flag_value(os.environ.get("ARGO_NO_CACHE"), False)
        except ImportError:
            return False
def _get_circuit_breaker():
    try:
        import circuit_breaker
        return circuit_breaker.get_breaker()
    except Exception:
        return None
logger = logging.getLogger("local_search.search_v3")
if not logger.handlers: logger.setLevel(logging.WARNING); logger.addHandler(logging.StreamHandler(sys.stderr))
try:
    from bm25 import rerank as _bm25_rerank
except ImportError as _bm25_err:  # 与本文件同目录，缺阵=部署残缺
    _bm25_rerank = None
    logger.warning(f"bm25 模块缺失，BM25 重排全路径停用: {_bm25_err}")
CONFIG_PATH = SKILL_DIR / "config.yaml"
PARSE_MAPS_PATH = SKILL_DIR / "parse_maps.yaml"
_TIME_CAPABLE_ENGINES: frozenset[str] = frozenset({"local_bing_news", "local_google_news", "local_duckduckgo_news", "local_ddgs_news"})
_CLI_AVAIL_CACHE: dict[str, tuple[float, bool]] = {}
_CLI_AVAIL_TTL = 60.0
_MAX_FETCH_BYTES = 10 * 1024 * 1024  # 单次抓取解压后上限（与 decompress_guard 同口径）
def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        from yaml_load import load as _yaml_load
        with path.open("r", encoding="utf-8") as f: data = _yaml_load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        try:
            import yaml  # type: ignore
            with path.open("r", encoding="utf-8") as f: data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
        except Exception as e:
            logger.warning(f"加载 YAML 失败 {path}: {e}")
            return {}
_CACHE_INSTANCE: tuple[tuple[str, Any], Any] | None = None
def _get_search_cache() -> Any:
    global _CACHE_INSTANCE
    if SearchCache is None: return None
    try:
        import argo_paths
        db_p = str(argo_paths.db_path())
    except Exception:
        db_p = ""
    key = (db_p, SearchCache)
    if _CACHE_INSTANCE is not None and _CACHE_INSTANCE[0] == key: return _CACHE_INSTANCE[1]
    inst = SearchCache(); _CACHE_INSTANCE = (key, inst); return inst
@functools.lru_cache(maxsize=1)
def _load_config() -> dict[str, Any]:
    reg = get_registry()
    if reg.config_path == CONFIG_PATH and reg._config: return reg._config
    return _load_yaml(CONFIG_PATH)
@functools.lru_cache(maxsize=1)
def _load_parse_maps() -> dict[str, Any]:
    reg = get_registry()
    if reg.parse_maps_path == PARSE_MAPS_PATH and reg._parse_maps: return reg._parse_maps
    return _load_yaml(PARSE_MAPS_PATH)
_HEADERS = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8", "Accept-Encoding": "gzip, deflate", "DNT": "1", "Connection": "keep-alive", "Upgrade-Insecure-Requests": "1"}
def _resolve(template: str | list[str], query: str, n: int, **extra: Any) -> str | list[str]:
    if isinstance(template, list):
        return [_resolve(item, query, n, **extra) for item in template]  # type: ignore
    s = str(template).replace("{query}", query).replace("{n}", str(n))
    for k, v in extra.items(): s = s.replace(f"{{{k}}}", str(v))
    return s
def _parse_time_fallback(text: str, *, is_upper: bool = False) -> str | None:
    """主仓 time_utils 不可用时的最小实现（独立安装子技能场景）。"""
    import calendar
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", text)
    if m:
        yr = int(m[1]); mo = int(m[2]) if m[2] else (12 if is_upper else 1)
        try: return datetime(yr, mo, calendar.monthrange(yr, mo)[1] if is_upper else 1).date().isoformat()
        except ValueError: return None
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", text)
    if m:
        try: return datetime(int(m[1]), int(m[2]), int(m[3])).date().isoformat()
        except ValueError: return None
    if text.isdigit() and len(text) == 10:
        try: return datetime.fromtimestamp(int(text)).date().isoformat()
        except (ValueError, OSError): return None
    try: return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError: pass
    m = re.fullmatch(r"(\d+)([hdwmy])", text.lower())
    if m:
        n, u = int(m[1]), m[2]
        return (datetime.now() - {"h": timedelta(hours=n), "d": timedelta(days=n), "w": timedelta(weeks=n), "m": timedelta(days=30 * n), "y": timedelta(days=365 * n)}[u]).date().isoformat()
    return None
def _parse_time(s: str | None, *, is_upper: bool = False) -> str | None:
    """时间窗入参 → YYYY-MM-DD，与主仓 time_utils 同一判据（不另写一套正则）。

    支持 7d/24h/2w/1m/1y、YYYY、YYYY-MM、YYYY-MM-DD、YYYYMMDD、ISO 8601 与 epoch 秒；
    非法日历值（2026-02-30 / 2026-13-01）返回 None，不再原样透传成「看似生效」的边界；
    粗粒度上界（until=YYYY / YYYY-MM）锚定年末/月末，与主仓 normalize_time_window 同口径。
    """
    if not s: return None
    text = str(s).strip()
    if not text: return None
    m = re.fullmatch(r"(\d+)([my])", text.lower())
    if m:  # 主仓相对时间只认 d/h/w；m/y 是子技能既有承诺，先本地换算
        n = int(m[1]); days = 30 * n if m[2] == "m" else 365 * n
        return (datetime.now() - timedelta(days=days)).date().isoformat()
    try:
        from time_utils import normalize_time_window, parse_time_value
    except ImportError:
        return _parse_time_fallback(text, is_upper=is_upper)
    if is_upper:
        _si, u_iso, _st, u_ts = normalize_time_window(None, text)
        return u_iso[:10] if (u_ts is not None and u_iso) else None
    iso, ts = parse_time_value(text)
    return iso[:10] if (ts is not None and iso) else None
def _window_arg(value: str) -> str:
    """CLI 时间窗入参校验：非法值 rc=2 拒绝，不再静默变成「不设窗」。"""
    if value in (None, ""): return value
    if _parse_time(value) is None:
        raise argparse.ArgumentTypeError(f"无法解析的时间窗 {value!r}（支持 7d/24h/2w/1m/1y、2026-09-01、YYYY-MM、YYYYMMDD、epoch 秒、ISO 8601）")
    return value
def _to_epoch(s: str | None, *, is_upper: bool = False) -> str | None:
    iso = _parse_time(s, is_upper=is_upper)
    if not iso: return None
    try:
        return str(int(datetime.fromisoformat(iso).timestamp()))
    except ValueError:
        return None
def _normalize_date(v: Any) -> str | None:
    if v is None: return None
    if isinstance(v, (list, tuple)): v = "-".join(str(x) for x in v if x is not None)
    s = str(v).strip()
    if not s: return None
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m: return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{4})-(\d{1,2})$", s)
    if m: return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.match(r"^(\d{4})$", s)
    if m: return m.group(1)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.date().isoformat()
    except ValueError:
        pass
    if re.fullmatch(r"\d{9,11}", s):
        try:
            return datetime.fromtimestamp(int(s)).date().isoformat()
        except (ValueError, OSError):
            pass
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError):
        return None
def _date_key(s: str) -> tuple[int, ...]: return tuple(int(x) for x in str(s).split("-"))
def _apply_time_window(results: list[dict[str, Any]], since: str | None, until: str | None) -> list[dict[str, Any]]:
    since_iso = _parse_time(since); until_iso = _parse_time(until, is_upper=True)
    if not since_iso and not until_iso: return results
    kept: list[dict[str, Any]] = []
    for r in results:
        pa = _normalize_date(r.get("published_at"))
        if not pa: continue
        if since_iso and _date_key(pa) < _date_key(since_iso): continue
        if until_iso and _date_key(pa) > _date_key(until_iso): continue
        kept.append(r)
    return kept
def _sort_results(results: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    if sort not in ("oldest", "newest"): return results
    if len(results) <= 1: return results
    def _key(r: dict[str, Any]) -> tuple[int, tuple[int, ...]]:
        pa = r.get("published_at")
        if not pa:
            return (1, ())  # 无日期恒排最后
        try:
            dk = _date_key(str(pa)[:10])
        except ValueError:
            return (1, ())
        return (0, dk if sort == "oldest" else tuple(-x for x in dk))
    return sorted(results, key=_key)
def _dedup_near_duplicates(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def _norm(s: Any) -> str: return re.sub(r"\s+", " ", str(s or "")).strip().lower()
    kept: list[dict[str, Any]] = []
    seen_url: dict[str, int] = {}
    seen_text: dict[tuple[str, str, str], int] = {}
    for r in results:
        if not isinstance(r, dict): continue
        url = str(r.get("url") or "").strip()
        if url:
            key = url.rstrip("/")
            if key in seen_url:
                idx = seen_url[key]
                if float(r.get("score") or 0) > float(kept[idx].get("score") or 0): kept[idx] = r
                continue
            seen_url[key] = len(kept)
        title = _norm(r.get("title"))[:200]
        snippet = _norm(r.get("snippet"))[:80]
        eng = str(r.get("_engine") or r.get("source") or "")
        if title and snippet:
            tkey = (eng, title, snippet)
            if tkey in seen_text:
                idx = seen_text[tkey]
                if url and not str(kept[idx].get("url") or "").strip():
                    kept[idx] = r  # 同文异链：保留有链接的那条
                    seen_url[url.rstrip("/")] = idx
                continue
            seen_text[tkey] = len(kept)
        kept.append(r)
    return kept
def _fetch(url: str, method: str = "GET", data: bytes | None = None, headers: dict[str, str] | None = None, timeout: float = 8, user_agent: str = "") -> str:
    req_headers = dict(_HEADERS)
    if headers: req_headers.update(headers)
    if user_agent: req_headers["User-Agent"] = user_agent
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        from net_proxy import open_url
    except ImportError:
        open_url = urllib.request.urlopen  # type: ignore[assignment]
    try:
        with open_url(req, timeout=timeout) as resp:
            raw = resp.read()
            if raw.startswith(b"\x1f\x8b"):
                # 解压上限收口到 decompress_guard（10MB）：此前 gzip.decompress(raw) 无上限，
                # 远端 gzip 炸弹可撑爆内存；缺 scripts 目录时抛 ImportError 由下方兜底返回空。
                from decompress_guard import decompress_limited
                raw = decompress_limited(raw, "gzip", _MAX_FETCH_BYTES) or b""
            return raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        logger.warning(f"HTTP {e.code} for {url}")
    except urllib.error.URLError as e:
        logger.warning(f"URL error for {url}: {e.reason}")
    except Exception as e:
        logger.warning(f"Fetch error for {url}: {e}")
    return ""
def _build_url(spec: dict[str, Any], query: str, n: int, since: str | None = None, until: str | None = None) -> str:
    url = _resolve(spec["url"], query, n); qp = spec.get("query_param", "q"); extra = spec.get("extra_params", {})
    params = {qp: query}
    for k, v in extra.items():
        if k in ("setlang", "hl", "lang", "uselang"): v = _lang_param(k, query) or v
        params[k] = _resolve(str(v), query, n)
    filter_args = spec.get("filter_args", {})
    time_vals = {"since": since, "until": until, "since_iso": _parse_time(since), "until_iso": _parse_time(until, is_upper=True), "since_epoch": _to_epoch(since), "until_epoch": _to_epoch(until, is_upper=True)}
    for key, tmpls in filter_args.items():
        raw = time_vals.get(key)
        if raw in (None, ""): continue
        for pair in tmpls if isinstance(tmpls, list) else [tmpls]:
            if not (isinstance(pair, (list, tuple)) and len(pair) == 2): continue
            pname, pvalue = pair; pvalue = _resolve(str(pvalue), query, n, **time_vals)
            if pname == qp: base = params.get(pname, ""); params[pname] = f"{base} {pvalue}".strip()
            else:
                params[pname] = pvalue
    sep = "&" if "?" in url else "?"; return f"{url}{sep}{urllib.parse.urlencode(params)}"
def _lang_param(param: str, query: str) -> str:
    try:
        from lang_detect import engine_lang_param
        return engine_lang_param(param, query)
    except ImportError:
        return ""
from parsers import (_fallback_extract, _format_url, _get_path, _parse_html, _parse_json as _raw_parse_json, _parse_xml as _raw_parse_xml, _select_first_with_bs4, _select_with_bs4)
def _parse_xml(engine_name: str, text: str, maps: dict[str, Any], is_rss: bool = False) -> list[dict[str, Any]]: return _raw_parse_xml(engine_name, text, maps, is_rss=is_rss, normalize_date_fn=_normalize_date)
def _parse_json(engine_name: str, text: str, maps: dict[str, Any]) -> list[dict[str, Any]]: return _raw_parse_json(engine_name, text, maps, normalize_date_fn=_normalize_date)
from cli_runner import (_CLI_AVAIL_CACHE, _CLI_AVAIL_TTL, _CLI_ERROR_MARKERS, _CLI_RETRIES, _DDGS_TIMELIMITS, _RETRY_FAST_S, _attempt_loop, _check_cli_available, _parse_cli_json, _parse_cli_output, _run_cli_engine as _raw_run_cli_engine, _since_to_ddgs_timelimit)
_CONSENSUS_GRACE_S = 1.0
_CONSENSUS_POLL_S = 0.25
def _run_cli_engine(spec: dict[str, Any], query: str, n: int, timeout: float, since: str | None = None, until: str | None = None) -> tuple[list[dict[str, Any]], str]: return _raw_run_cli_engine(spec, query, n, timeout, since=since, until=until, lang_param_fn=_lang_param)
def _resolve_redirect_results(results: list[dict[str, Any]], n: int, engine_timeout: float) -> list[dict[str, Any]]:
    try:
        from jump_resolver import is_jump_url, resolve_jump_urls
    except ImportError:
        return results
    suspects = [r for r in results[:n] if is_jump_url(str(r.get("url") or ""))]
    if not suspects: return results
    resolved = resolve_jump_urls([str(r.get("url") or "") for r in suspects], timeout=min(2.5, max(1.0, engine_timeout / 2)))
    kept: list[dict[str, Any]] = []
    for r in results[:n]:
        u = str(r.get("url") or ""); real = resolved.get(u)
        if real: r["url"] = real
        elif is_jump_url(u): continue
        kept.append(r)
    return kept
def _search_one(engine_name: str, query: str, n: int = 5, timeout: float | None = None, since: str | None = None, until: str | None = None) -> tuple[list[dict[str, Any]], str]:
    cfg = _load_config(); maps = _load_parse_maps(); settings = cfg.get("settings", {}); engines = cfg.get("engines", {}); raw_spec = engines.get(engine_name, {})
    if not raw_spec: return [], f"未找到引擎配置: {engine_name}"
    if not raw_spec.get("enabled", True): return [], f"引擎已禁用: {engine_name}"
    spec = dict(raw_spec)
    to = timeout or spec.get("timeout") or settings.get("default_timeout", 8); user_agent = settings.get("user_agent", ""); fmt = spec.get("format", "html"); method = spec.get("method", "GET")
    headers = spec.get("headers", {}); time_aware = engine_name in _TIME_CAPABLE_ENGINES
    if spec.get("type") == "cli":
        results, err = _run_cli_engine(spec, query, n, to, since=since, until=until)
        fb_err: str | None = None
        if not results and spec.get("fallback_type"):
            fmt = spec["fallback_type"]; fb_url = spec.get("fallback_url", "")
            if fb_url:
                fb_spec = dict(spec); fb_spec["url"] = fb_url
                if spec.get("fallback_param"): fb_spec["query_param"] = spec["fallback_param"]
                fb_spec["extra_params"] = dict(spec.get("fallback_params", {})); url = _build_url(fb_spec, query, n, since=since, until=until); fb_spec["_base"] = url
                try:
                    text = _fetch(url, method="GET", headers=headers, timeout=to, user_agent=user_agent)
                    if text:
                        if fmt == "html": results = _parse_html(engine_name, text, fb_spec, maps)
                        elif fmt == "json": results = _parse_json(engine_name, text, maps)
                        elif fmt in ("rss", "xml"): results = _parse_xml(engine_name, text, maps, is_rss=(fmt=="rss"))
                except Exception as e:
                    fb_err = f"{engine_name} fallback 抓取失败: {e}"
                if (since or until) and results: results = _apply_time_window(results, since, until)
        if not results: combined_err = "; ".join(x for x in (err, fb_err) if x); return results, combined_err or f"{engine_name} CLI and fallback both failed"
        if (since or until) and results: results = _apply_time_window(results, since, until)
        for r in results: r["_engine"] = engine_name; r["_elapsed"] = 0
        return results[:n], ""
    url = _build_url(spec, query, n, since=since, until=until); spec["_base"] = spec.get("url", ""); t0 = time.time()
    try:
        text = _fetch(url, method=method, headers=headers, timeout=to, user_agent=user_agent)
    except Exception as e:
        return [], f"{engine_name} 请求异常: {e}"
    elapsed = round((time.time() - t0) * 1000, 2)
    if not text: return [], f"{engine_name} 返回空内容"
    if fmt == "html": results = _parse_html(engine_name, text, spec, maps)
    elif fmt == "xml": results = _parse_xml(engine_name, text, maps, is_rss=False)
    elif fmt == "rss": results = _parse_xml(engine_name, text, maps, is_rss=True)
    elif fmt == "json": results = _parse_json(engine_name, text, maps)
    else:
        results = []
    if results and spec.get("resolve_redirects"): results = _resolve_redirect_results(results, n, to)
    if (since or until): results = _apply_time_window(results, since, until)
    for r in results: r["_engine"] = engine_name; r["_elapsed"] = elapsed
    return results[:n], ""
def _cache_key(engines: list[str]) -> str: return "local_search+" + "+".join(sorted(engines)) if engines else "local_search"
_CATEGORY_CACHE_DOMAIN = {"news": "local_news", "academic": "local_academic", "code": "local_code", "reference": "local_reference"}
def _infer_cache_domain(engines: list[str], reg: EngineRegistry) -> str:
    for e in engines:
        spec = reg.get_engine(e) or {}; cats = spec.get("categories") or []
        if isinstance(cats, str): cats = [cats]
        for c in cats:
            if c in _CATEGORY_CACHE_DOMAIN: return _CATEGORY_CACHE_DOMAIN[c]
    return "local_general"
def _cache_domain(domain: str | None) -> str: return domain or "local_general"
def search_engines(query: str, engines: list[str] | None = None, n: int = 5, timeout: float | None = None, max_parallel: int = 5, skip_cache: bool = False, registry: EngineRegistry | None = None, mode: str = "fast", since: str | None = None, until: str | None = None, sort: str = "relevance", total_budget: float | None = None) -> dict[str, Any]:
    """local-search 主入口：批量调用本地引擎，返回 unified-search schema。"""
    reg = registry or get_registry(); cfg = _load_config(); settings = cfg.get("settings", {}); max_parallel = max_parallel or settings.get("max_parallel_engines", 5); is_auto_routed = engines is None
    if not engines: decision = route_query(query, registry=reg, max_engines=3, require_available=False); engines = decision["engines"]; domain = decision.get("domain")
    else:
        domain = _infer_cache_domain(engines, reg)
    engines_dropped: list[str] = []
    if is_auto_routed and _get_circuit_breaker is not None:
        try:
            _breaker = _get_circuit_breaker()
            active_engines: list[str] = []
            for e in engines:
                allowed, reason = _breaker.allow(e)
                if allowed: active_engines.append(e)
                else:
                    engines_dropped.append(f"{e}({reason})")
            if active_engines: engines = active_engines
        except Exception as e:
            logger.debug(f"熔断器过滤跳过: {e}")
    if mode in ("fast", "budget"):
        try:
            available = set(get_available_engines(registry=reg, engine_names=engines)); engines_dropped.extend(e for e in engines if e not in available); engines = [e for e in engines if e in available]
        except Exception as e:
            logger.warning(f"可用性检查失败: {e}")
    if not engines:
        cand = reg.list_engines(enabled_only=True)
        if is_auto_routed and _get_circuit_breaker is not None:
            try:
                _b = _get_circuit_breaker()
                _ok = (lambda e: _b.is_dispatchable(e)) if hasattr(_b, "is_dispatchable") else (lambda e: _b.allow(e)[0])
                cand = [e for e in cand if _ok(e)] or cand
            except (ImportError, OSError, RuntimeError, AttributeError):
                pass
        engines = cand[:3]
    has_time_window = bool(since or until); cache = _get_search_cache(); cache_key = _cache_key(engines)
    if since: cache_key += f"|since={since}"
    if until: cache_key += f"|until={until}"
    cache_domain = _cache_domain(domain)
    _bypass_cache = _no_cache_enabled(skip_cache)
    if not _bypass_cache and cache is not None:
        hit = cache.get(query, engine=cache_key, max_results=n, domain=cache_domain, mode=mode, depth="fast")
        if hit:
            hit_results = _sort_results([{k: v for k, v in r.items() if k != "relevance"} if isinstance(r, dict) else r for r in hit.get("results", [])], sort)
            return {"query": query, "engine": engines[0] if engines else "local_search", "engines": engines, "engines_combo": engines, "cached": True, "cache_level": hit.get("_cache_level", "L?"), "domain": cache_domain, "elapsed_ms": 0, "tfidf_scores": [], "results": hit_results, "count": len(hit_results), "engines_used": engines, "errors": [], "mode": mode}
    t0_all = time.time()
    all_results: list[dict[str, Any]] = []
    engines_used: list[str] = []
    errors: list[str] = []
    by_engine: dict[str, list[dict[str, Any]]] = {}
    def _collect(name: str, res) -> None:
        if res: all_results.extend(res); by_engine.setdefault(name, []).extend(res); engines_used.append(name)
    def _task(name: str) -> tuple[str, list[dict[str, Any]], str]: res, err = _search_one(name, query, n=n, timeout=timeout, since=since, until=until); return name, res, err
    budget = total_budget if total_budget is not None else (timeout or 30); enough = mode in ("fast", "auto")
    running: list[tuple[threading.Thread, str, dict]] = []
    waiting: list[str] = list(engines)
    slots = max(1, min(len(engines), max_parallel)); done_evt = threading.Event()
    def _start_worker(name: str) -> None:
        holder: dict = {}
        def _work() -> None:
            try:
                holder["r"] = _task(name)
            except BaseException as e:  # noqa: BLE001 - 单引擎异常不得炸整组
                holder["r"] = (name, [], f"{name}: {e}")
            finally:
                done_evt.set()  # 完成即唤醒主循环（见下方等待注释）
        t = threading.Thread(target=_work, daemon=True); t.start(); running.append((t, name, holder))
    for _ in range(slots):
        if waiting: _start_worker(waiting.pop(0))
    def _ingest(entry: tuple[threading.Thread, str, dict]) -> None:
        _t, name, holder = entry
        _n, res, err = holder.get("r", (name, [], f"{name}: 线程结束但没有返回值"))
        _collect(_n, res); _cb = _get_circuit_breaker() if _get_circuit_breaker is not None else None
        if err:
            errors.append(err)
            if _cb is not None: err_low = err.lower(); kind = "timeout" if "timeout" in err_low else ("blocked" if ("captcha" in err_low or "429" in err_low) else "error"); _cb.record_failure(_n, kind=kind)
        elif res:
            if _cb is not None: _cb.record_success(_n)
    try:
        enough_at: float | None = None
        hit_budget = False
        while running or waiting:
            done_evt.clear()
            for entry in list(running):
                if not entry[0].is_alive():
                    running.remove(entry); _ingest(entry)
                    if waiting: _start_worker(waiting.pop(0))
            now = time.time()
            if enough and len(all_results) >= n:
                if len(engines_used) >= 2:
                    break  # 双引擎共识达成
                if len(all_results) >= 2 * n:
                    break  # 单引擎已给足 2n：共识边际价值低于宽限墙钟（自适应免宽限）
                if enough_at is None: enough_at = now
                elif now - enough_at >= _CONSENSUS_GRACE_S:
                    break  # 宽限到点：够数放行，不等慢引擎
            if now - t0_all >= budget: hit_budget = True; break
            if running: done_evt.wait(_CONSENSUS_POLL_S)
        for entry in list(running):
            if not entry[0].is_alive(): running.remove(entry); _ingest(entry)
        if hit_budget:
            for _t, name, _h in running: errors.append(f"{name}: timeout")
            for name in waiting: errors.append(f"{name}: timeout")
    except (TimeoutError, FutureTimeoutError):
        pass
    _used = set(engines_used); engines_used = [e for e in engines if e in _used]
    if engines_used:
        try:
            _reg = get_registry(); _now_ts = time.time(); _dirty = False
            for _eng_ok in engines_used:
                _h = _reg.get_health(_eng_ok)
                if (not _h or not _h.get("available", True) or (_now_ts - float(_h.get("last_checked") or 0)) >= 60.0): _reg.update_availability(_eng_ok, True, persist=False); _dirty = True
            if _dirty: _reg._save_health()
        except Exception:
            pass
    if _bm25_rerank is not None:
        try:
            _bm25_rerank(by_engine, query)
        except Exception as e:
            logger.warning(f"BM25 重排不可用，保持位次分: {e}")
    if len(by_engine) > 1:
        try:
            _root_scripts = Path(__file__).resolve().parents[2] / "scripts"
            if str(_root_scripts) not in sys.path: sys.path.insert(0, str(_root_scripts))
            from search import rrf_merge as _rrf_merge
            fused = _rrf_merge(list(by_engine.values()))
            fused.sort(key=lambda r: float(r.get("_rrf_score", 0) or 0), reverse=True)
            all_results = fused
        except Exception as e:
            logger.warning(f"rrf_merge 融合不可用，退回相关度排序: {e}")
            all_results.sort(key=lambda x: x.get("score", 0), reverse=True)
    else:
        all_results.sort(key=lambda x: x.get("score", 0), reverse=True)
    elapsed = int((time.time() - t0_all) * 1000); all_results = _dedup_near_duplicates(all_results)
    final_results = all_results[: n * len(engines)] if engines else all_results[:n]
    payload = {"results": final_results, "engines_used": engines_used}
    if not _bypass_cache and cache is not None:
        cache_payload = {"results": [{**r, "relevance": r.get("score", 0.0)} for r in payload.get("results", []) if isinstance(r, dict)], "engines_used": engines_used}
        try:
            cache.set(query, engine=cache_key, max_results=n, results=cache_payload, domain=cache_domain, mode=mode, depth="fast")
        except Exception as e:
            logger.warning(f"缓存写入被拒绝/失败，本次跳过: {e}")
    out_results = _sort_results(final_results, sort)
    return {"query": query, "engine": engines[0] if engines else "local_search", "engines": engines, "engines_combo": engines, "engines_dropped": engines_dropped, "cached": False, "cache_level": None, "domain": cache_domain, "elapsed_ms": elapsed, "tfidf_scores": [], "results": out_results, "count": len(out_results), "engines_used": engines_used, "errors": errors, "mode": mode}
def _parse_engine_list(value: str) -> list[str]: return [x.strip() for x in value.replace("，", ",").split(",") if x.strip()]
def main():
    parser = argparse.ArgumentParser(description="local-search v3 子技能入口"); parser.add_argument("query", nargs="?", help="搜索关键词"); parser.add_argument("--engine", "-e", default="", help="引擎名，多个用逗号分隔")
    parser.add_argument("--n", type=int, default=5, help="每引擎结果数"); parser.add_argument("--timeout", "-t", type=float, default=None, help="超时秒数"); parser.add_argument("--max-parallel", type=int, default=5)
    parser.add_argument("--no-cache", action="store_true", help="跳过缓存"); parser.add_argument("--mode", default="fast", choices=["fast", "auto", "deep", "budget"], help="unified-search 模式透传")
    parser.add_argument("--since", default=None, type=_window_arg, help="发布时间下限（7d / 2026-08-01），下推到支持时间参数的引擎"); parser.add_argument("--until", default=None, type=_window_arg, help="发布时间上限（7d / 2026-08-01），下推到支持时间参数的引擎")
    parser.add_argument("--sort", default="relevance", choices=["relevance", "oldest", "newest"], help="时间排序：relevance=相关度（默认）, oldest=最早在前（溯源）, newest=最新在前"); parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    if not args.query: parser.error("必须提供搜索关键词")
    engines = _parse_engine_list(args.engine) if args.engine else None
    result = search_engines(args.query, engines=engines, n=args.n, timeout=args.timeout, max_parallel=args.max_parallel, skip_cache=args.no_cache, mode=args.mode, since=args.since, until=args.until, sort=args.sort)
    print(json.dumps(result, ensure_ascii=False, indent=2))
if __name__ == "__main__": main()
