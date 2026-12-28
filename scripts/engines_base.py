#!/usr/bin/env python3
"""engines_base — 公共工具 + cli/http/html 构建器 + 通用解析。"""
from __future__ import annotations
from search_outcome import make_error_outcome
import functools
import html as _htmllib
import io, json, math, os, re, subprocess, sys, threading
import engine_states as _st  # 失败归因词表唯一真源
from engines_http import UA, contact_email as _contact_email, normalize_ua_headers
from engines_fields import _coerce_body_value, _coerce_field  # 取值/收敛原语真源在 engines_fields（无依赖底层），本模块复导出
import serp_kill_log  # noqa: E402  守卫接线+误杀账本（2026-10-10 拆出，stdlib 级轻量）
import time, urllib.error, urllib.parse, urllib.request as _urllib_request_orig
_ORIG_URLOPEN = _urllib_request_orig.urlopen
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from time_utils import normalize_epoch as _normalize_epoch
try:
    from config import load_config, get_engines
except ImportError:
    sys.path.insert(0, str(Path(__file__).parent))
    from config import load_config, get_engines
from image_ops import (  # noqa: E402
    CLI_PASSTHROUGH_FIELDS as _CLI_PASSTHROUGH_FIELDS,
    _cli_result_row,
    _license_allows_commercial,
    finalize_image_fields,
    image_output_map_fields,
)
_logger = None
def _get_logger():
    global _logger
    if _logger is None:
        import logging
        _logger = logging.getLogger("unified_search.engines")
        if not _logger.handlers: _logger.setLevel(logging.WARNING); _logger.addHandler(logging.StreamHandler(sys.stderr))
    return _logger
from engine_failure import ThreadLocalNotes as _ThreadLocalNotes
_FAIL_NOTES = _ThreadLocalNotes()
_FAIL_NOTES_LOCK = threading.Lock()
_HTTP_ERROR_BODY_CAP = 64 * 1024
try:
    from archive_run import redact_secrets as _redact_secrets
except Exception:  # pragma: no cover - archive_run 不可用时退化为基本脱敏
    _FALLBACK_BEARER_RE = re.compile(r'(Bearer\s+)[A-Za-z0-9._\-]+')
    _FALLBACK_KEY_RE = re.compile(r'((?:api[_-]?key|token|secret)["\']?\s*[:=]\s*["\']?)[A-Za-z0-9._\-]{8,}')
    def _redact_secrets(text: str) -> str: text = _FALLBACK_BEARER_RE.sub(r'\1***', text); text = _FALLBACK_KEY_RE.sub(r'\1***', text); return text
def note_failure(engine: str, category: str, reason: str, detail: str = "", status: int | None = None) -> None:
    """记录引擎最近一次失败的归因（覆盖式：只留最后一次）。"""
    if not engine: return
    with _FAIL_NOTES_LOCK: _FAIL_NOTES[engine] = {"category": category, "reason": reason, "detail": _redact_secrets(detail or "")[:200], "ts": time.time(), **({"status": int(status)} if status else {})}
def pop_failure_note(engine: str) -> dict[str, Any] | None:
    """取走引擎的失败归因（读后即清，避免陈旧归因污染后续查询）。"""
    with _FAIL_NOTES_LOCK: return _FAIL_NOTES.pop(engine, None)
def peek_failure_note(engine: str) -> dict[str, Any] | None:
    """只读失败归因，不清除。"""
    with _FAIL_NOTES_LOCK: note = _FAIL_NOTES.get(engine); return dict(note) if note else None
def _lang_param(param: str, query: str) -> str:
    try:
        from lang_detect import engine_lang_param, detect_language
        preferred = ""
        try:
            from lang_pref import effective_engine_lang
            preferred = effective_engine_lang(detect_language(query))
        except ImportError:
            pass
        return engine_lang_param(param, query, preferred_lang=preferred)
    except ImportError:
        return ""
def safe_search(fn: Callable) -> Callable:
    """统一错误处理装饰器。所有异常返回 []，并写入失败归因便笺供调度层升级状态。"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs) -> list[dict[str, Any]]:
        name = getattr(fn, "_engine_name", "") or fn.__name__.replace("_engine", "").strip("_")
        try:
            return fn(*args, **kwargs)
        except (subprocess.TimeoutExpired, TimeoutError) as e:
            _get_logger().warning(f"引擎 {name} 超时: {e}"); note_failure(name, _st.FAILURE_NETWORK, "timeout", str(e))
        except FileNotFoundError as e:
            _get_logger().warning(f"引擎 {name} 命令不存在: {e}"); note_failure(name, _st.FAILURE_UNKNOWN, "not-found", str(e))
        except (urllib.error.URLError, urllib.error.HTTPError) as e:
            _get_logger().warning(f"引擎 {name} HTTP 错误: {e}"); note_failure(name, _st.FAILURE_NETWORK, "http-error", str(e), status=getattr(e, "code", None))
        except (json.JSONDecodeError, ValueError) as e:
            _get_logger().warning(f"引擎 {name} 解析错误: {e}"); note_failure(name, _st.FAILURE_UNKNOWN, "parse-error", str(e))
        except Exception as e:
            _get_logger().error(f"引擎 {name} 未预期异常: {type(e).__name__}: {e}", exc_info=True); note_failure(name, _st.FAILURE_UNKNOWN, "exception", f"{type(e).__name__}: {e}")
        return []
    return wrapper
RANK_DECAY = 0.03
def rank_score(base: float, rank: int) -> float:
    """把常量基础分 + 结果序位转成单调递减的相关性分（保序、不夸大）。"""
    try:
        b = float(base); r = int(rank)
    except (TypeError, ValueError):
        return float(base) if isinstance(base, (int, float)) else 0.7
    if not math.isfinite(b): return 0.7
    b = min(max(b, 0.0), 1.0)
    if r <= 0: return b
    return round(b / (1.0 + r * RANK_DECAY), 4)
def _run(cmd: list[str], timeout: float = 8, engine_name: str = "?", env: dict[str, str] | None = None) -> str:
    try:
        from engine_budget import clamp_timeout
        timeout = clamp_timeout(timeout, engine_name)
        # CLI 参数全部经 argv 传递；标准输入由 MCP 读循环独占。
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
        if r.returncode == 0: return r.stdout
        tail = (r.stderr or "").strip()[:200]
        _get_logger().warning(f"引擎 {engine_name} 失败 (rc={r.returncode}): {tail}")
        return r.stdout if r.stdout.strip() else ""
    except (subprocess.TimeoutExpired, TimeoutError):
        _get_logger().warning(f"引擎 {engine_name} 超时 (>{timeout}s)")
    except FileNotFoundError as e:
        _get_logger().error(f"引擎 {engine_name} CLI 缺失: {e}")
    except Exception as e:
        _get_logger().error(f"引擎 {engine_name} 异常: {type(e).__name__}: {e}")
    return ""
_PROC_UUID: str | None = None
def _proc_uuid() -> str:
    global _PROC_UUID
    if _PROC_UUID is None:
        import uuid as _uuid
        _PROC_UUID = _uuid.uuid4().hex.upper()
    return _PROC_UUID
def _resolve(template: list[str] | str, query: str, n: int, allowed_env: frozenset[str] | set[str] | None = None, **extra: Any) -> list[str] | str:
    if isinstance(template, list): return [_resolve(item, query, n, allowed_env=allowed_env, **extra) for item in template]
    s = template.replace("{query_quoted}", urllib.parse.quote(str(query))).replace("{query}", query).replace("{n}", str(n))
    if "{query_slug}" in s:
        _slug = next((_t for _tok in re.split(r"[\s,，。/?]+", str(query)) if (_t := _tok.strip().lower()) and re.fullmatch(r"[a-z][a-z0-9.\-_]{1,30}", _t) and not any(_w in _t for _w in ("生命周期", "支持到", "eol", "support", "lifecycle", "什么时候", "停更"))), "")
        s = s.replace("{query_slug}", _slug or urllib.parse.quote(str(query)))
    s = s.replace("{TIMESTAMP}", str(int(time.time())))
    if "{UUID}" in s: s = s.replace("{UUID}", _proc_uuid())
    for key, val in extra.items(): s = s.replace(f"{{{key}}}", str(val))
    if s.startswith("~"): s = str(Path.home() / s[1:])
    try:
        from engine_env import resolve_env_placeholders
        return resolve_env_placeholders(s, allowed_env=allowed_env)
    except ImportError:
        return re.sub(r"\{([A-Z_][A-Z0-9_]*)\}", lambda m: os.environ.get(m.group(1), "") if (allowed_env is None or m.group(1) in allowed_env) else "", s)
_AUTH_PREFIXES = ("Bearer", "token", "Basic", "Key", "Api-Key", "X-Key", "Secret", "Appid")
def _header_meaningful(v: Any) -> bool:
    if not v: return False
    raw = str(v)
    if not raw.strip(): return False
    for prefix in _AUTH_PREFIXES:
        marker = prefix + " "
        if raw.lower().startswith(marker.lower()):
            if not raw[len(prefix):].strip(): return False
    return True
def _get_path(obj: Any, path: str) -> Any:
    if path in ("", ".", "$", "[]", None): return obj
    cur = obj
    for part in str(path).split("."):
        if cur is None: return None
        if isinstance(cur, dict): cur = cur.get(part)
        elif isinstance(cur, (list, tuple)) and part.isdigit(): idx = int(part); cur = cur[idx] if 0 <= idx < len(cur) else None
        else:
            return None
    return cur
def _format_url_template(template: str, item: dict) -> str:
    from engines_parsers import _format_url_template as _impl
    return _impl(template, item)
def _make_field_parser(path: str, fields: dict[str, str], url_template: str | None = None, max_items: int = 10, templates: dict[str, str] | None = None, url_item_template: str | None = None) -> Callable:
    from engines_parsers import make_field_parser as _impl
    return _impl(path, fields, url_template, max_items, templates, url_item_template)
def _build_cli_engine(spec: dict[str, Any]) -> Any:
    cmd_template = spec.get("cmd", []); search_args = spec.get("search_args", [])
    output_format = spec.get("output_format", "")   # "yaml" | ""（JSON/文本自动）
    filter_args = spec.get("filter_args", {})       # {kwarg: [参数模板...]}，kwargs 携带时追加
    eng = spec.get("_name", "cli")
    from engine_env import allowed_placeholders_for, build_child_env
    _allowed = allowed_placeholders_for(eng, spec)
    @safe_search
    def _engine(query: str, n: int = 5, timeout: float = 8, mode: str = "fast", **kwargs) -> list[dict[str, Any]]:
        cmd = _resolve(cmd_template, query, n, allowed_env=_allowed, mode=mode, **kwargs); args = _resolve(search_args, query, n, allowed_env=_allowed, mode=mode, **kwargs)
        if not cmd: return []
        if isinstance(cmd, list) and cmd and cmd[0] == "python3":
            import shutil  # 仅 CLI 引擎解析解释器时需要，不进模块级导入链
            cmd[0] = sys.executable or shutil.which("python3") or shutil.which("python")
        for key, tmpl in filter_args.items():
            if kwargs.get(key) not in (None, ""): args += _resolve(tmpl, query, n, allowed_env=_allowed, mode=mode, **kwargs)
        return _apply_url_kind(_parse_text_output(_run(cmd + args, timeout=timeout, engine_name=eng, env=build_child_env(eng, spec)), eng, output_format=output_format, n=n), spec)
    return _engine
_ARXIV_SYNTAX_RE = re.compile(r'(?:\b(?:all|ti|au|abs|co|jr|cat|rn|id):|\b(?:AND|OR|ANDNOT)\b|")')
_ARXIV_STOPWORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "of", "for", "in", "on", "to", "and", "or", "with", "from", "by",
    "at", "as", "it", "its", "you", "your", "all", "this", "that",
    "these", "those", "into", "over", "under", "about", "what", "when",
})
def _format_arxiv_query(query: str) -> str:
    """将自然语言查询编译为 arXiv Atom API 语法，避免裸多词退化为 OR 噪声。"""
    q = (query or "").strip()
    if not q: return ""
    if _ARXIV_SYNTAX_RE.search(q) or not q.isascii(): return q
    raw_tokens = [t.strip(".,;:!?()[]{}") for t in q.split()]
    tokens = [t for t in raw_tokens if t]
    if not tokens: return q
    if len(tokens) >= 2:
        without_platform = [t for t in tokens if t.casefold() != "arxiv"]
        if len(without_platform) >= 2:
            tokens = without_platform
    if len(tokens) == 1: return f"all:{tokens[0]}"
    stop_count = sum(1 for t in tokens if t.casefold() in _ARXIV_STOPWORDS)
    if len(tokens) >= 3 and stop_count >= 2:
        return f'all:"{" ".join(tokens)}"'
    content = [t for t in tokens if t.casefold() not in _ARXIV_STOPWORDS][:8]
    if not content: return f'all:"{" ".join(tokens)}"'
    return " AND ".join(f"all:{t}" for t in content)
def _clamp_query_len(q: str, limit: int = 280) -> str:
    s = (q or "").strip(); cut = s[:limit].rsplit(" ", 1)[0].strip() if len(s) > limit else s
    return cut if len(s) <= limit or len(cut) >= limit // 2 else s[:limit].rstrip()
def _build_http_engine(spec: dict[str, Any]) -> Any:
    url_template = spec.get("url", "")
    headers = spec.get("headers", {"Content-Type": "application/json"})
    headers = normalize_ua_headers(headers); query_param = spec.get("query_param", "q"); fmt = spec.get("format", ""); format_is_query_param = spec.get("format_is_query_param", True)
    timeout = spec.get("timeout", 8); extra_params = spec.get("extra_params", {}); output_map = spec.get("output_map", {}); is_get = spec.get("method", "GET") == "GET"; body_template = spec.get("body", {}); eng = spec.get("_name", "")
    from engine_env import allowed_placeholders_for, env_flag
    _allowed = allowed_placeholders_for(eng, spec)
    if spec.get("max_concurrency") is not None or \
            spec.get("min_interval_ms") is not None:
        try:
            from http_client import register_spec_limit
            register_spec_limit(eng, spec.get("max_concurrency"), spec.get("min_interval_ms"))
        except ImportError:
            pass
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, depth: str = "fast", **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout
        from engine_capabilities import supports_as_of, requires_as_of
        _as_of = kwargs.get("as_of") or ""
        if requires_as_of(spec) and not _as_of:
            return make_error_outcome(eng, "缺少 as_of：该引擎需要 --as-of（RFC 3339 / ISO 8601 过去时间点）", source=eng)
        if _as_of and not supports_as_of(spec):
            return make_error_outcome(eng, f"引擎 {eng} 未声明 supports_as_of，不接受 --as-of", source=eng)
        import urllib.parse as up
        if is_get:
            resolved_url = _resolve(url_template, query, n, allowed_env=_allowed, **kwargs)
            parts: list[str] = []
            from query_operators import compile_provider_params
            compiled = compile_provider_params(eng, query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until"), depth=depth)
            if query_param:  # 空字符串表示该 API 不用查询参数名（仅 extra_params）
                q_val = _format_arxiv_query(query) if eng in ("arxiv", "local_arxiv") and query_param == "search_query" else query
                sd = compiled.pop("submittedDate", None) if eng in ("arxiv", "local_arxiv") and query_param == "search_query" else None
                if sd and q_val: q_val = f"({q_val}) AND submittedDate:{sd}"
                if query_param == "srsearch": q_val = _clamp_query_len(q_val, 280)
                parts.append(f"{query_param}={up.quote(q_val)}")
            if fmt and format_is_query_param: parts.append(f"format={up.quote(str(fmt))}")
            for k, v in extra_params.items():
                if k in ("setlang", "hl", "lang", "uselang", "mkt"): v = _lang_param(k, query) or v
                if k == "mailto":
                    v = _contact_email()
                    if not v: continue
                parts.append(f"{k}={up.quote(_resolve(str(v), query, n, allowed_env=_allowed, **kwargs))}")
            for pk, pv in compiled.items():
                if pv not in (None, ""): parts.append(f"{pk}={up.quote(str(pv))}")
            if parts: separator = "&" if "?" in resolved_url else "?"; full_url = resolved_url + separator + "&".join(parts)
            else:
                full_url = resolved_url
            resolved_headers = {
                k: v for k, v in (
                    (k, _resolve(v, query, n, allowed_env=_allowed, **kwargs))
                    for k, v in headers.items()
                ) if _header_meaningful(v)  # 过滤空/认证前缀残留头（未配置的 {ENV} 不发送）
            }
            raw = _http_get_raw(full_url, resolved_headers, to, engine=eng)
            if raw is None:
                if eng == "fxtwitter": return make_error_outcome(eng, "FxTwitter HTTP request failed", source=eng)
                return []
            return _parse_http_payload(raw, fmt, eng, n, output_map, spec)
        else:
            body: dict[str, Any] = {}
            for k, v in body_template.items():
                raw_tpl = str(v); resolved = _resolve(raw_tpl, query, n, allowed_env=_allowed, **kwargs)
                if k == "search_depth": body[k] = {"fast": "fast", "balanced": "basic", "deep": "advanced", "basic": "basic", "advanced": "advanced", "ultra-fast": "ultra-fast"}.get(str(depth), resolved or "basic")
                elif "{query}" in raw_tpl: body[k] = resolved  # 查询词禁强转：防股票代码 600519/000001 或 true 变 int/bool
                else: body[k] = _coerce_body_value(resolved)
            # 操作符下推统一走 compile_provider_params：未声明映射的引擎返回空
            # dict（零副作用），因此不按引擎逐个 if。此前只有 tavily 走这条线，
            # keenable 的 site: 被剥离后无处可去，平台限定查询全落空。
            from query_operators import compile_provider_params
            body.update(compile_provider_params(eng, query, operators=kwargs.get("operators"), since=kwargs.get("since"), until=kwargs.get("until"), depth=depth))
            resolved_url = _resolve(url_template, query, n, allowed_env=_allowed, **kwargs)
            resolved_headers = {k: v for k, v in ((k, _resolve(v, query, n, allowed_env=_allowed, **kwargs)) for k, v in headers.items()) if _header_meaningful(v)}
            import urllib.request as _urllib_request
            if env_flag("ARGO_ENGINE_HTTP_CLIENT") and getattr(_urllib_request.urlopen, "__module__", "") == "urllib.request":
                from http_client import HttpClient
                resp = HttpClient(timeout=to, max_retries=0, jitter=False).post(resolved_url, body=body, extra_headers=resolved_headers, engine=eng); raw = (resp.get("text") or "") if resp.get("status") == 200 else ""
                if not raw: _note_http_failure(eng, resp.get("status") or 0, resp.get("text") or resp.get("error", "")); return []
            else:
                req = _urllib_request.Request(resolved_url, data=json.dumps(body).encode("utf-8"), headers=resolved_headers)
                try:
                    with http_open(req, timeout=to, engine=eng) as resp: raw = resp.read().decode("utf-8")
                except Exception as e:
                    _get_logger().warning(f"HTTP 引擎失败: {e}")
                    return []
            return _parse_http_payload(raw, fmt, eng, n, output_map, spec)
    return _engine
def _http_get_raw(url: str, headers: dict, timeout: float, engine: str = "?", tls_profiles: list[str] | None = None) -> str | None:
    from engine_env import env_flag
    use_client = env_flag("ARGO_ENGINE_HTTP_CLIENT")
    if use_client:
        try:
            from http_client import HttpClient
            resp = HttpClient(timeout=timeout, max_retries=0, jitter=False).get(url, extra_headers=headers, follow_redirects=True, engine=engine, impersonate_profiles=tls_profiles)
            status = resp.get("status") or 0; text = resp.get("text") or ""
            if status == 200 and text: return text
            if status >= 400 or status == 0:
                _get_logger().warning(f"HTTP 引擎失败: status={status} {resp.get('error', '')[:120]}")
                _note_http_failure(engine, status, text or resp.get("error", "")); return None
            return None
        except Exception as e:
            _get_logger().warning(f"HTTP 引擎失败(HttpClient): {type(e).__name__} {e}")
            from engine_failure import classify as _classify_exc, LOCAL_BUDGET as _LOCAL_BUDGET_CAT
            _cat = _LOCAL_BUDGET_CAT if _classify_exc(error=e)["category"] == _LOCAL_BUDGET_CAT else _st.FAILURE_NETWORK
            note_failure(engine, _cat, "exception", f"{type(e).__name__}: {e}")
            return None
    import http.client  # except 元组求值需要；走到这里 urlopen 已加载过，零成本
    try:
        from net_proxy import open_url as _proxy_open
        import urllib.request as _urllib_request
        req = _urllib_request.Request(url, headers=headers)
        with _proxy_open(req, timeout=timeout) as resp: return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")[:400]
        except (OSError, http.client.HTTPException):
            pass
        _get_logger().warning(f"HTTP 引擎失败: HTTP {e.code} {engine}")
        _note_http_failure(engine, e.code, body); return None
    except Exception as e:
        _get_logger().warning(f"HTTP 引擎失败: {e}")
        note_failure(engine, _st.FAILURE_NETWORK, "exception", str(e)); return None
def _note_http_failure(engine: str, status: int, body: str) -> None:
    raw = body or ""; note = "[失败响应体含潜在对抗性内容，已隔离]"
    try: from content_security import body_is_hostile; note = "" if not body_is_hostile(raw) else note
    except Exception: pass  # 门禁不可用时按隔离处理，不放行原文
    if status == 429 and note: note = "HTTP 429 rate-limited (response body omitted)"  # 不泄漏原文，免误导隔离文案
    try:
        from engine_failure import classify
    except ImportError:  # 模块缺失时退化为最小事实，不猜类别
        note_failure(engine, _st.FAILURE_UNKNOWN, f"http-{status}", note or raw[:120], status=status)
        return
    res = classify(status_code=status, output=raw[:2000])
    note_failure(engine, res["category"], res["reason"], note or res.get("evidence") or raw[:120], status=status)
@contextmanager
def http_open(req: Any, timeout: float = 10.0, engine: str = ""):
    """执行单次 HTTP 请求并在失败现场归因——直连 `urllib.request.urlopen` 的替代。"""
    if isinstance(req, str):
        import urllib.request as _urllib_request
        req = _urllib_request.Request(req)
    import http.client  # except 元组求值需要；走到这里 urlopen 已加载过，零成本
    import urllib.request as _ur
    import net_proxy as _np
    _use_pool = (_ur.urlopen is _ORIG_URLOPEN and getattr(_np.open_url, "__module__", "") == "net_proxy")
    try:
        resp = None
        if _use_pool:
            from conn_pool import pooled_open
            resp = pooled_open(req, timeout=timeout, engine=engine)
        if resp is None:
            resp = _np.open_url(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        body_bytes = b""
        try:
            body_bytes = e.read(_HTTP_ERROR_BODY_CAP) or b""
        except (OSError, http.client.HTTPException, KeyError):
            pass
        _get_logger().warning(f"HTTP 引擎失败: HTTP {e.code} {engine}")
        _note_http_failure(engine, e.code, body_bytes.decode("utf-8", errors="replace")[:400])
        _restore_error_body(e, body_bytes); raise
    except urllib.error.URLError as e:
        _get_logger().warning(f"HTTP 引擎失败: {e}")
        note_failure(engine, _st.FAILURE_NETWORK, "urlopen", str(e)[:160])
        raise
    except OSError as e:
        if type(e).__name__ == "BudgetExhausted": note_failure(engine, _st.FAILURE_LOCAL_BUDGET, "budget-exhausted", str(e)[:160]); raise
        _get_logger().warning(f"HTTP 引擎失败: {e}"); note_failure(engine, _st.FAILURE_NETWORK, "exception", f"{type(e).__name__}: {e}"); raise
    except Exception as e:
        _get_logger().warning(f"HTTP 引擎失败: {type(e).__name__} {e}")
        note_failure(engine, _st.FAILURE_NETWORK, "exception", f"{type(e).__name__}: {e}")
        raise
    with resp: yield resp
def _restore_error_body(e: urllib.error.HTTPError, body: bytes) -> None:
    try:
        restored = io.BytesIO(body); e.fp = restored; e.file = restored
        for attr in ("read", "readline", "readlines", "seek", "tell", "close", "__iter__"): e.__dict__.pop(attr, None)
    except AttributeError:
        pass
def _envelope_error(data: Any) -> str:
    if not isinstance(data, dict): return ""
    rm = data.get("ResponseMetadata")
    if isinstance(rm, dict):
        e = rm.get("Error")
        if isinstance(e, dict) and (e.get("Code") or e.get("Message")): return f"{e.get('Code')}: {e.get('Message')}"
    code = data.get("Code"); msg = data.get("Message") or data.get("message")
    if msg and code not in (0, None, "", "0", "OK", "ok", "success", 200): return f"{code}: {msg}"
    for key in ("error", "Error"):
        e = data.get(key)
        if isinstance(e, dict):
            code = e.get("Code") or e.get("code") or ""; msg = e.get("Message") or e.get("message") or ""
            if code or msg: return f"{code}: {msg}" if code and msg else str(msg or code)
        elif isinstance(e, str) and e: return e
    return ""
def _apply_url_kind(rows: list[dict[str, Any]], spec: dict) -> list[dict[str, Any]]:
    kind = spec.get("url_kind")
    if not kind: return rows
    for r in rows:
        if isinstance(r, dict): r.setdefault("url_kind", kind)
    return rows
_TAGISH_RE = re.compile(r"</?[a-zA-Z][^>]{0,160}?>")
def _parse_http_payload(raw: str, fmt: str, eng: str, n: int, output_map: dict, spec: dict) -> list[dict[str, Any]]:
    if fmt == "xml": return _parse_xml(raw, eng, limit=max(1, int(n or 5)))
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        _get_logger().warning(f"HTTP 引擎解析失败: {eng} 非 JSON/XML 响应")
        if eng == "fxtwitter": return make_error_outcome(eng, "FxTwitter returned invalid JSON", source=eng)
        return []
    if eng == "fxtwitter" and (not isinstance(data, dict) or data.get("code", 200) != 200 or not isinstance(data.get("results"), list)): return make_error_outcome(eng, "FxTwitter returned an unsuccessful or invalid search envelope", source=eng)
    if eng == "fxtwitter" and any(not isinstance(item, dict) or not item.get("url") or "error" in item for item in data["results"]): return make_error_outcome(eng, "FxTwitter returned an invalid post row", source=eng)
    env_err = _envelope_error(data)
    if env_err:
        _get_logger().warning(f"HTTP 引擎业务错误: {eng} {env_err[:120]}")
        return make_error_outcome(eng, f"{eng} {env_err}", source=eng)
    limit = max(1, int(n or 5))
    try:
        from engines_parsers import resolve as _resolve_parsers
        _parsers = _resolve_parsers(spec)
        if _parsers:
            _cur = data
            for _p in _parsers: _cur = _p(_cur, spec)
            return _apply_url_kind(_ensure_engine_source(_cur, eng)[:limit], spec)
    except Exception as _pe:
        _get_logger().warning(f"注册解析器失败: {eng} {_pe}")
    custom = _CUSTOM_JSON_PARSERS.get(eng)
    if custom: return _apply_url_kind(_ensure_engine_source(custom(data), eng)[:limit], spec)
    if output_map:
        items_path = output_map.get("items", "")
        if isinstance(data, list) and not items_path: items_path = "."
        parsed = _make_field_parser(items_path, {
            "title": output_map.get("item_title", "title"),
            "url": output_map.get("item_url", "url"),
            "snippet": output_map.get("item_summary", "snippet"),
            "source": output_map.get("item_source", "source"),
            "published_at": output_map.get("item_published_at", "published_at"),
            "upstream": output_map.get("item_upstream", ""),
            "upstream_authority": output_map.get("item_upstream_authority", ""),
            "upstream_score": output_map.get("item_upstream_score", ""),
            "image_url": output_map.get("item_image", ""),
            "image_license": output_map.get("item_image_license", ""),
            **image_output_map_fields(output_map),
        }, url_template=output_map.get("url_template") or spec.get("url_template"),
            templates={k: output_map.get(k) for k in ("item_title_template", "item_summary_template", "item_image_template")},
            url_item_template=output_map.get("item_url_template"))(data)
        _lic = spec.get("image_license"); _raw_smax = spec.get("snippet_max") or (spec.get("body") or {}).get("snippet_max_length") or (spec.get("body") or {}).get("MaxSnippetLength")
        try: _snippet_cap = min(max(int(_raw_smax), 300), 1500) if _raw_smax else 300
        except (TypeError, ValueError): _snippet_cap = 300
        for r in parsed:
            r.setdefault("source", eng)
            if r.get("published_at"): r["published_at"] = _normalize_epoch(r["published_at"], precise=eng == "fxtwitter")
            if _lic and r.get("image_url"): r.setdefault("image_license", _lic)
            for _fk, _cap in (("title", 500), ("snippet", _snippet_cap)):
                _fv = r.get(_fk)
                if isinstance(_fv, str):
                    if _TAGISH_RE.search(_fv): _fv = _TAGISH_RE.sub("", _fv)
                    if "&" in _fv: _fv = _htmllib.unescape(_fv)
                    r[_fk] = (_fv.strip() if _fk == "title" else _fv)[:_cap]
        finalize_image_fields(parsed, _lic or "")
        return _apply_url_kind(_ensure_engine_source(parsed, eng, preserve=bool(spec.get("preserve_source")))[:limit], spec)
    parsed = _parse_generic(data, eng, limit, spec)
    return _apply_url_kind(_ensure_engine_source(parsed, eng, preserve=bool(spec.get("preserve_source")))[:limit], spec)
def _load_parse_maps() -> dict:
    maps_path = Path(__file__).parent.parent / "sub-skills" / "local-search" / "parse_maps.yaml"
    if not maps_path.exists(): return {}
    try:
        from yaml_load import load as _yaml_load
        # YAML，与原实现显式 encoding="utf-8" 等价）
        return _yaml_load(maps_path) or {}
    except Exception as _e:
        _get_logger().warning("parse_maps.yaml 加载失败（本次按空映射继续，请检查文件）：%s", _e)
        return {}
def _html_has_many_links(html: str, threshold: int = 20) -> bool:
    """判断大页面是否含足够多 <a> 链接（优先 selectolax，缺失回退 BeautifulSoup）。"""
    try:
        from selectolax.lexbor import LexborHTMLParser
        return len(LexborHTMLParser(html).css("a")) > threshold
    except ImportError:
        pass
    except Exception:
        pass
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        return len(soup.find_all("a")) > threshold
    except Exception:
        return False


def _detect_anti_bot(html: str) -> bool:
    if not html: return True
    if len(html.strip()) < 500: return True
    anti_bot_head = ["captcha", "challenge", "cf-browser-verification", "access denied", "rate limit", "too many requests", "checking your browser", "ddos-guard", "perimeterx"]
    lowered_head = html[:2000].lower()
    for marker in anti_bot_head:
        if marker in lowered_head: return True
    lowered = html.lower()
    for marker in (
        "bots use duckduckgo",                   # DDG challenge 页实测文案
        "select all squares containing a duck",  # 同上，点选验证题干
    ):
        if marker in lowered: return True
    if len(html) > 50000 and _html_has_many_links(html, 20):
        return False
    return False


def _parse_html_links_selectolax(
    html: str,
    selector: str,
    *,
    source: str,
    limit: int = 5,
    exclude_substrings: tuple[str, ...] = (),
    require_http: bool = False,
) -> list[dict[str, Any]]:
    """用 selectolax (Lexbor) 从 SERP HTML 抽取链接列表，缺失时回退轻量正则。"""
    results: list[dict[str, Any]] = []
    if not html:
        return results
    try:
        from selectolax.lexbor import LexborHTMLParser
        tree = LexborHTMLParser(html)
        for node in tree.css(selector):
            href = (node.attributes.get("href") or "").strip()
            title = node.text(strip=True)
            if not title or not href:
                continue
            if require_http and not href.startswith(("http://", "https://")):
                continue
            if any(ex in href for ex in exclude_substrings):
                continue
            results.append({"title": title[:80], "url": href, "snippet": "", "source": source, "score": max(1.0 - len(results) * 0.1, 0.1)})
            if len(results) >= limit:
                break
        return results
    except ImportError:
        pass
    for m in re.finditer(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        href, title = m.group(1).strip(), re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if not title or not href:
            continue
        if require_http and not href.startswith(("http://", "https://")):
            continue
        if any(ex in href for ex in exclude_substrings):
            continue
        results.append({"title": title[:80], "url": href, "snippet": "", "source": source, "score": max(1.0 - len(results) * 0.1, 0.1)})
        if len(results) >= limit:
            break
    return results


def _parse_html_serp_selectolax(
    html: str,
    *,
    resolved_url: str,
    engine_name: str,
    container_sel: str,
    title_sel: str | None,
    url_sel: str | None,
    snippet_sel: str | None,
    url_attr: str,
    default_score: float,
    n: int,
) -> tuple[list[dict[str, Any]], bool]:
    """用 selectolax (Lexbor) 解析 SERP HTML，返回 (results, is_wiki_fallback)。"""
    from selectolax.lexbor import LexborHTMLParser
    from urllib.parse import urljoin

    tree = LexborHTMLParser(html)
    raw_containers = tree.css(container_sel)
    if "," in container_sel and len(raw_containers) > 1:
        seen_ids: set[int] = set()
        containers = []
        for node in raw_containers:
            mid = node.mem_id
            if mid not in seen_ids:
                seen_ids.add(mid)
                containers.append(node)
    else:
        containers = raw_containers
    if not containers:
        try:
            heading = tree.css_first("h1#firstHeading") or tree.css_first("h1")
            title = heading.text(deep=True, separator="", strip=False).strip()[:200] if heading else ""
            if not title:
                t_node = tree.css_first("title")
                if t_node:
                    title = t_node.text(deep=True, separator="", strip=False).split(" - ")[0].strip()[:200]
            if title:
                snippet = ""
                for p in tree.css("div.mw-parser-output p")[:5]:
                    t = p.text(deep=True, separator="", strip=False).strip()
                    if t:
                        snippet = t[:300]
                        break
                canonical = tree.css_first('link[rel="canonical"]')
                href = (canonical.attributes.get("href") or "") if canonical else ""
                page_url = href if href else resolved_url
                return (
                    [{"title": title, "url": page_url, "snippet": snippet, "score": default_score, "source": engine_name}],
                    True,
                )
        except Exception:
            pass
        return [], False

    results: list[dict[str, Any]] = []
    for idx, item in enumerate(containers[:n * 2]):
        try:
            title_el = item.css_first(title_sel) if title_sel else None
            url_el = item.css_first(url_sel) if url_sel else None
            snippet_el = item.css_first(snippet_sel) if snippet_sel else None
            title = title_el.text(deep=True, separator="", strip=False).strip()[:200] if title_el else ""
            url = ""
            if url_el is not None and url_attr in url_el.attributes:
                url = url_el.attributes.get(url_attr) or ""
            elif url_attr in item.attributes:
                url = item.attributes.get(url_attr) or ""
            snippet = snippet_el.text(deep=True, separator="", strip=False).strip()[:300] if snippet_el else ""
            if not title and not url:
                continue
            if url and url.startswith("/"):
                url = urljoin(resolved_url, url)
            score = max(default_score - idx * 0.05, 0.1)
            results.append({"title": title, "url": url, "snippet": snippet, "score": round(score, 3), "source": engine_name})
        except Exception:
            continue
    return results, False
SERP_GUARD_ENGINES = serp_kill_log.SERP_GUARD_ENGINES
def _serp_guard_apply(engine_name: str, query: str, results: list[dict[str, Any]]) -> list[dict[str, Any]]: return serp_kill_log.serp_guard_apply(engine_name, query, results)
def _build_html_engine(spec: dict[str, Any]) -> Any:
    url_template = spec.get("url", "")
    # 设 Accept-Encoding: br 会导致收到 Brotli 压缩但 urllib 无法解压
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Sec-Ch-Ua": '"Not_A Brand";v="8", "Chromium";v="120"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"macOS"',
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Upgrade-Insecure-Requests": "1",
    }
    headers.update(spec.get("headers", {}))
    headers = normalize_ua_headers(headers)  # UA 单源归一：同 _build_http_engine
    query_param = spec.get("query_param", "q"); timeout = spec.get("timeout", 8); extra_params = spec.get("extra_params", {}); engine_name = spec.get("_name", "html")
    from engine_env import allowed_placeholders_for
    _allowed = allowed_placeholders_for(engine_name, spec)
    if spec.get("max_concurrency") is not None or \
            spec.get("min_interval_ms") is not None:
        try:
            from http_client import register_spec_limit
            register_spec_limit(engine_name, spec.get("max_concurrency"), spec.get("min_interval_ms"))
        except ImportError:
            pass
    _parse_maps_cache: dict = {}
    _tls_raw = spec.get("tls_impersonate"); _tls_profiles = ([_tls_raw] if isinstance(_tls_raw, str) else list(_tls_raw)) if _tls_raw else None; _resolve_redir = bool(spec.get("resolve_redirects"))
    def _get_parse_maps() -> dict:
        if not _parse_maps_cache: _parse_maps_cache.update(_load_parse_maps())
        return _parse_maps_cache
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        import urllib.parse as up
        to = _timeout or timeout; resolved_url = _resolve(url_template, query, n, allowed_env=_allowed); separator = "&" if "?" in resolved_url else "?"; full_url = f"{resolved_url}{separator}{query_param}={up.quote(query)}"
        for k, v in extra_params.items():
            if k in ("setlang", "hl", "lang", "uselang", "mkt"): v = _lang_param(k, query) or v
            if k == "mailto":
                v = _contact_email()
                if not v: continue
            full_url += f"&{k}={up.quote(_resolve(str(v), query, n, allowed_env=_allowed, **kwargs))}"  # **kwargs 必传（声明式路径 :441 传了）：否则 {MODE}/{DEPTH} 带字面量花括号进 URL
        resolved_headers = {
            k: v for k, v in (
                (k, _resolve(v, query, n, allowed_env=_allowed))
                for k, v in headers.items()
            ) if _header_meaningful(v)  # 过滤空/认证前缀残留头（未配置的 {ENV} 不发送）
        }
        html = _http_get_raw(full_url, resolved_headers, to, engine=engine_name, tls_profiles=_tls_profiles)
        if html is None: return []
        if _detect_anti_bot(html): note_failure(engine_name, _st.FAILURE_BLOCKED, "anti-bot-page", full_url); return []
        maps = _get_parse_maps(); html_maps = maps.get("html", {}); mapping = html_maps.get(engine_name, html_maps.get("default", {})); container_sel = mapping.get("container")
        title_sel = mapping.get("title", "h2 a, h3 a"); url_sel = mapping.get("url", "a"); snippet_sel = mapping.get("snippet"); url_attr = mapping.get("url_attr", "href"); default_score = mapping.get("score", 0.7)
        if not container_sel: return []
        results: list[dict[str, Any]] | None = None
        try:
            sx_results, is_wiki_fallback = _parse_html_serp_selectolax(
                html,
                resolved_url=resolved_url,
                engine_name=engine_name,
                container_sel=container_sel,
                title_sel=title_sel,
                url_sel=url_sel,
                snippet_sel=snippet_sel,
                url_attr=url_attr,
                default_score=default_score,
                n=n,
            )
            if is_wiki_fallback:
                return _serp_guard_apply(engine_name, query, sx_results)
            results = sx_results
        except ImportError:
            results = None
        except Exception:
            results = None
        if results is None:
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html, "html.parser"); containers = soup.select(container_sel)
            except Exception:
                return []
            from bs4 import Comment, NavigableString
            def _el_text(el) -> str:
                if el is None: return ""
                if isinstance(el, str): return el
                parts = []; stack = list(el.contents)
                while stack:
                    node = stack.pop(0)
                    if isinstance(node, NavigableString):
                        if not isinstance(node, Comment): parts.append(str(node))
                    elif hasattr(node, "contents"): stack = node.contents + stack
                return "".join(parts)
            if not containers:
                try:
                    heading = (soup.select_one("h1#firstHeading") or soup.select_one("h1"))
                    title = ""
                    if heading: title = _el_text(heading).strip()[:200]
                    if not title and soup.title: title = soup.title.get_text().split(" - ")[0].strip()[:200]
                    if title:
                        snippet = ""
                        for p in soup.select("div.mw-parser-output p")[:5]:
                            t = _el_text(p).strip()
                            if t:
                                snippet = t[:300]
                                break
                        canonical = soup.find("link", rel="canonical"); page_url = canonical["href"] if canonical and canonical.get("href") else resolved_url
                        results = [{"title": title, "url": page_url, "snippet": snippet, "score": default_score, "source": engine_name}]
                        return _serp_guard_apply(engine_name, query, results)
                except Exception:
                    pass
            results = []
            for idx, item in enumerate(containers[:n * 2]):
                try:
                    title_el = item.select_one(title_sel) if title_sel else None; url_el = item.select_one(url_sel) if url_sel else None; snippet_el = item.select_one(snippet_sel) if snippet_sel else None
                    title = _el_text(title_el).strip()[:200] if title_el else ""
                    url = ""
                    if url_el and url_el.has_attr(url_attr): url = url_el[url_attr]
                    elif item.has_attr(url_attr): url = item[url_attr]
                    snippet = _el_text(snippet_el).strip()[:300] if snippet_el else ""
                    if not title and not url: continue
                    if url and url.startswith("/"):
                        from urllib.parse import urljoin
                        url = urljoin(resolved_url, url)
                    score = max(default_score - idx * 0.05, 0.1)
                    results.append({"title": title, "url": url, "snippet": snippet, "score": round(score, 3), "source": engine_name})
                except Exception:
                    continue
        if _resolve_redir and results:
            from jump_resolver import is_jump_url, resolve_jump_url
            try:
                from engine_budget import remaining, MIN_ATTEMPT_S
            except ImportError:  # pragma: no cover
                remaining, MIN_ATTEMPT_S = (lambda: None), 0.0
            kept = []
            for r in results[:n]:
                u = str(r.get("url") or "")
                if is_jump_url(u):
                    left = remaining()
                    if left is not None and left < MIN_ATTEMPT_S: continue
                    real = resolve_jump_url(u, _tls_profiles)
                    if not real:
                        continue  # 解不开的跳转壳 = 不可核验信源，P0 也会滤它
                    r["url"] = real
                kept.append(r)
            results = kept
        else:
            try:
                from jump_resolver import unwrap_offline_url
                for r in results:
                    u = str(r.get("url") or ""); real = unwrap_offline_url(u)
                    if real: r["url"] = real
            except ImportError:
                pass
        return _serp_guard_apply(engine_name, query, results[:n])
    return _engine
def _parse_text_output(text: str, engine_name: str, output_format: str = "", n: int = 10) -> list[dict[str, Any]]:
    if not text or not text.strip(): return []
    text = text.strip()
    if output_format == "yaml": return _parse_yaml_output(text, engine_name, n=n)
    try:
        data = json.loads(text); limit = max(1, n)
        if isinstance(data, list): return finalize_image_fields([_cli_result_row(i, engine_name) for i in data[:limit] if isinstance(i, dict)])
        if isinstance(data, dict):
            items = data.get("results", data.get("items", data.get("data", [])))
            if isinstance(items, list): return finalize_image_fields([_cli_result_row(i, engine_name) for i in items[:limit] if isinstance(i, dict)])
    except (json.JSONDecodeError, ValueError):
        pass
    results, cur = [], {}; seen_url = False
    for line in text.split("\n"):
        s = line.strip()
        if s.startswith("### "):
            if cur: results.append(cur)
            cur = {"title": re.sub(r'^\d+\.\s*', '', s[4:].strip()), "source": engine_name, "score": max(1.0 - len(results) * 0.1, 0.1)}
            seen_url = False
        elif s.startswith("- **URL**: ") and cur:
            cur["url"] = s[11:].strip()
            seen_url = True
        elif s.startswith("- ") and not s.startswith("- **") and seen_url and cur:
            cur["snippet"] = " ".join(s[2:].strip().split())[:300]
            seen_url = False
    if cur: results.append(cur)
    return results[:max(1, n)]
def _parse_yaml_output(text: str, engine_name: str, n: int = 10) -> list[dict[str, Any]]:
    try:
        from yaml_load import loads as _yaml_loads
        data = _yaml_loads(text)
    except Exception as _e:
        _get_logger().warning("%s YAML 输出解析失败（按零结果返回，请检查上游格式漂移）：%s", engine_name, _e)
        return []
    if isinstance(data, dict): items = data.get("results", data.get("items", data.get("data", [])))
    elif isinstance(data, list): items = data
    else:
        return []
    if not isinstance(items, list): return []
    results = []
    for i in items:
        if not isinstance(i, dict): continue
        title = i.get("title") or i.get("name") or ""; url = i.get("url") or i.get("link") or ""; snippet = i.get("snippet") or i.get("description") or i.get("content") or ""
        if not title and not url: continue
        r = {"title": str(title)[:200], "url": str(url), "snippet": str(snippet)[:300], "source": engine_name}
        published = i.get("published_at")
        if published: r["published_at"] = str(published)[:64]
        results.append(r)
    return results[:max(1, n)]
def _strip_xml_decl(text: str) -> str:
    return re.sub(r"^\s*<\?xml[^>]*\?>", "", (text or "").strip())


def _rss_items_from_root(root: Any, engine_name: str, limit: int | None = None) -> list[dict[str, Any]]:
    """RSS 2.0 / RSS 1.0 的 `<item>` 行；Bing News 等 RSS 出口共用。"""
    from email.utils import parsedate_to_datetime
    results: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        if limit is not None and len(results) >= max(1, int(limit)):
            break
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if not title or not link:
            continue
        desc = re.sub(r"<[^>]+>", "", item.findtext("description") or "").strip()
        if "&" in desc:
            desc = _htmllib.unescape(desc)
        row: dict[str, Any] = {"title": title[:200], "url": link, "snippet": desc[:300], "source": engine_name}
        pub = (item.findtext("pubDate") or "").strip()
        if pub:
            try:
                row["published_at"] = parsedate_to_datetime(pub).astimezone().isoformat(timespec="seconds")
            except (TypeError, ValueError):
                row["published_at"] = pub
        results.append(row)
    return results


def _parse_rss_feed_items(text: str, engine_name: str, limit: int | None = None) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(_strip_xml_decl(text))
    except ET.ParseError:
        return []
    return _rss_items_from_root(root, engine_name, limit)


def _parse_xml(text: str, engine_name: str, limit: int | None = None) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET
    results = []
    try:
        root = ET.fromstring(_strip_xml_decl(text))
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall(".//atom:entry", ns) or root.findall(".//{http://www.w3.org/2005/Atom}entry")
        for entry in entries:
            title = entry.findtext("atom:title", "", ns).strip().replace("\n", " ")[:200]
            summary = entry.findtext("atom:summary", "", ns).strip().replace("\n", " ")[:300]
            entry_id = entry.findtext("atom:id", "", ns)
            url = entry_id
            for link in entry.findall("atom:link", ns):
                if link.get("title") == "pdf": url = link.get("href", url); break
            if title:
                row: dict[str, Any] = {"title": title, "url": url, "snippet": summary, "source": engine_name}
                pub = (entry.findtext("atom:published", "", ns) or "").strip()
                if pub: row["published_at"] = pub
                authors = [a.findtext("atom:name", "", ns).strip() for a in entry.findall("atom:author", ns) if (a.findtext("atom:name", "", ns) or "").strip()]
                if authors: row["metadata"] = {"author": ", ".join(authors[:5])}
                results.append(row)
        if not results:
            results = _rss_items_from_root(root, engine_name, limit)
    except ET.ParseError:
        return []
    return results[:limit] if limit is not None else results
def _parse_generic(data: dict[str, Any] | list, engine_name: str = "?", limit: int = 10, spec: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    from engines_parsers import parse_smart_generic
    return parse_smart_generic(data, engine_name, limit, spec)
def _ensure_engine_source(results: list[dict[str, Any]] | Any, engine_name: str, preserve: bool = False) -> list[dict[str, Any]]:
    if not isinstance(results, list) or not engine_name: return results if isinstance(results, list) else []
    for r in results:
        if not isinstance(r, dict) or "error" in r: continue
        src = str(r.get("source") or "")
        if engine_name == "wigolo_npx" and src.startswith("wigolo"): continue
        if not src or src == "generic": r["source"] = engine_name
        elif not preserve and src != engine_name and not src.startswith(engine_name + "/"): r["source"] = engine_name
    return results
def _parse_uapi(data: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(data, dict): return []
    results = data.get("results", [])
    if not isinstance(results, list): return []
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("snippet", "")[:300], "source": "uapi"} for r in results if isinstance(r, dict)][:10]
def _parse_semantic_scholar(data: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not isinstance(data.get("data"), list): return []
    results: list[dict[str, Any]] = []
    for paper in data["data"]:
        if not isinstance(paper, dict): continue
        title = paper.get("title", ""); abstract = paper.get("abstract", "") or ""; cites = paper.get("citationCount", 0) or 0
        pdf_info = paper.get("openAccessPdf"); oa_url = str(pdf_info.get("url") or "").strip() if isinstance(pdf_info, dict) else ""
        ext_ids = paper.get("externalIds") if isinstance(paper.get("externalIds"), dict) else {}
        doi = str(ext_ids.get("DOI") or "").strip(); pid = str(paper.get("paperId") or "").strip()
        url = oa_url or str(paper.get("url") or "").strip() or (f"https://doi.org/{doi}" if doi else "") or (f"https://www.semanticscholar.org/paper/{pid}" if pid else "")
        author_str = ", ".join([a.get("name", "") for a in (paper.get("authors") or []) if isinstance(a, dict) and a.get("name")][:3])
        snippet = f"{abstract[:200]}" + (f" [引用: {cites}]" if cites else "") + (f" [作者: {author_str}]" if author_str else "")
        pub = str(paper.get("publicationDate") or "").strip() or (str(paper.get("year")) if paper.get("year") else "")
        row: dict[str, Any] = {"title": title, "url": url, "snippet": snippet[:300], "score": min(1.0, cites / 1000) if cites else 0.5, "source": "semantic_scholar"}
        results.append({**row, **{k: v for k, v in (("published_at", pub), ("doi", doi), ("full_text_url", oa_url), ("citations", int(cites) if cites else 0)) if v}})
    return results
def _parse_unpaywall(data: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(data, dict): return []
    title = str(data.get("title") or "").strip(); doi = str(data.get("doi") or "").strip()
    if not title: return []
    is_oa = data.get("is_oa") is True; best = data.get("best_oa_location") or {}; oa_url = ""
    if isinstance(best, dict): oa_url = str(best.get("url") or best.get("url_for_pdf") or "").strip()
    url = oa_url or (f"https://doi.org/{doi}" if doi else "")
    if not url: return []
    journal = str(data.get("journal_name") or "").strip(); year = str(data.get("year") or "").strip(); host = str(best.get("host_type") or "").strip() if isinstance(best, dict) else ""
    status = ("有合法免费全文" if (is_oa and oa_url) else "有 OA 记录但未给出链接" if is_oa else "无开放获取版本（需订阅或文献互助）"); parts = [p for p in (journal, year, host, status) if p]
    return [{"title": f"{title} — {status}"[:500], "url": url, "snippet": " · ".join(parts)[:300], "source": "unpaywall", "published_at": year}]
def _parse_doi(data: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(data, dict): return []
    title = data.get("title") or ""
    if isinstance(title, list): title = " ".join(str(t) for t in title)
    title = str(title).strip(); container = data.get("container-title") or ""
    if isinstance(container, list): container = " ".join(str(c) for c in container)
    doi = str(data.get("DOI") or "").strip()
    url = str(data.get("URL") or "").strip() or (f"https://doi.org/{doi}" if doi else "")
    if not title or not url: return []
    snippet_parts = [str(p) for p in (container, data.get("publisher") or "") if p]
    out: dict[str, Any] = {"title": title[:500], "url": url, "source": "doi"}
    if snippet_parts: out["snippet"] = " · ".join(snippet_parts)[:300]
    issued = data.get("issued") or {}; dp = issued.get("date-parts") or [] if isinstance(issued, dict) else []
    if dp and dp[0]: out["published_at"] = "-".join(str(p) for p in dp[0] if p)
    authors = data.get("author") or []
    if isinstance(authors, list):
        names = []
        for a in authors[:3]:
            if isinstance(a, dict):
                name = f"{a.get('given', '')} {a.get('family', '')}".strip()
                if name: names.append(name)
        if names: out["authors"] = "; ".join(names)
    return [out]
_CUSTOM_JSON_PARSERS: dict[str, Callable[[dict[str, Any]], list[dict[str, Any]]]] = {"uapi": _parse_uapi, "semantic_scholar": _parse_semantic_scholar, "doi": _parse_doi, "unpaywall": _parse_unpaywall}
def mcp_error_of(data: Any, source: str = "mcp") -> str | None:
    """检查 MCP JSON-RPC 响应是否含错误，返回错误描述；无错误返回 None。"""
    if not isinstance(data, dict): return f"{source}: 响应非 JSON 对象"
    err = data.get("error")
    if isinstance(err, dict):
        msg = err.get("message") or err.get("code") or "unknown"
        return f"{source}: JSON-RPC 错误 {msg}"
    if isinstance(err, str) and err: return f"{source}: {err}"
    result = data.get("result")
    if not isinstance(result, dict):
        return None  # 交回调用方按业务语义判断（可能是另一种响应形态）
    if result.get("isError") is True:
        texts = []
        for item in (result.get("content") or []):
            if isinstance(item, dict) and item.get("text"): texts.append(str(item["text"]))
            elif isinstance(item, str): texts.append(item)
        detail = " ".join(texts).strip()[:200] or "isError=true（无详情）"
        return f"{source}: {detail}"
    return None
