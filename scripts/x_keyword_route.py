"""X keyword channels share a bounded deadline and per-attempt search outcomes."""
from __future__ import annotations
import re, subprocess, time
import engine_states as st
from except_sets import PROC_BENIGN, STATE_BENIGN
from search_outcome import is_search_outcome, make_error_outcome
X_ENGINES = frozenset({"twitter", "twitter_cli", "fxtwitter", "x_nitter", "grok_x"})
def is_x_request(engine, query, decision):
    if engine != "auto": return engine in X_ENGINES
    from route_domains import platform_native_engine
    return (decision.get("domain") == "social" and platform_native_engine(query) == "fxtwitter" or bool(re.search(r"(?:^|\s)from:@?[A-Za-z0-9_]{1,15}(?:\s|$)", query, re.I)))
def _call(engine, query, n, timeout, since, until):
    from engines import get_registry
    handler = get_registry().get(engine)
    if handler is None: raise FileNotFoundError(f"{engine} not enabled or available")
    if engine == "twitter":
        from x_search import search_browser
        return search_browser(query, n, timeout)
    if engine == "grok_x":
        return handler(query, n, timeout=timeout, since=since, until=until, grok_explicit=True)
    return handler(query, n, timeout=timeout, since=since, until=until)
def search_x_keywords(query, n=5, *, engine="auto", since=None, until=None, timeout=45):
    from engine_dispatch import classify_engine_outcome
    from engines_twitter_cli import parse_x_constraints, matches_x_constraints
    from time_utils import normalize_time_window, parse_time_value
    start = time.monotonic()
    from datetime import datetime, timezone
    def _aware(iso: str) -> str:
        # 主仓 CLI 接受无时区时刻（按本地时间）；X 约束要求带时区，这里补本地时区。
        if "T" in iso and not re.search(r"(?:Z|[+-]\d{2}:\d{2})$", iso):
            return datetime.fromisoformat(iso).astimezone().isoformat()
        return iso
    def bound(value, *, is_upper: bool = False):
        if not value: return value
        text = str(value).strip()
        if is_upper:
            # 日期/粗粒度/相对上界：沿用 X 约束既有契约（纯日期以 UTC 零点计、until 排他），
            # 仅把粗粒度 YYYY/YYYY-MM 锚定到年末/月末（与主搜索下推口径一致）。
            if re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?|\d{8}|\d+\s*[dhw]", text, re.I):
                _si, u_iso, _st, u_ts = normalize_time_window(None, text)
                return u_iso if (u_ts is not None and u_iso) else value
            iso, ts = parse_time_value(text)
            return _aware(iso) if (ts is not None and iso) else value
        # since：纯日期沿用 UTC 零点契约；粗粒度 YYYY/YYYY-MM 与相对时间归一成日期；
        # 无时区时刻补本地时区（主仓 CLI 接受、X 约束要求带时区）。
        if re.fullmatch(r"\d{4}(?:-\d{2})?|\d+\s*[dhw]", text, re.I):
            s_iso, _ui, s_ts, _ut = normalize_time_window(text, None)
            return s_iso if (s_ts is not None and s_iso) else value
        iso, ts = parse_time_value(text)
        return _aware(iso) if (ts is not None and iso) else value
    since, until = bound(since), bound(until, is_upper=True); attempts, errors, hits = [], [], []
    # 包含免登录搜索时，总时间至少给到 32 秒（检查站点 + 换站重试 + 回退查询）；
    # 调用方如果明确要求更短，仍按其要求执行，不无限放大。入口默认只有 10 秒时，
    # 第一种搜索很快失败后就没有时间试免登录搜索了，所以这里至少留出足够时间。
    _has_nitter = engine in ("auto", "x_nitter")
    _floor = 32.0 if _has_nitter else 10.0
    timeout = max(float(timeout or 0), min(_floor, 32.0)) if _has_nitter else timeout
    try:
        constraints = parse_x_constraints(query, since, until)
    except ValueError as exc:
        errors.append(f"X: invalid query window: {exc}")
        order = []
    else:
        # 顺序：先试 fxtwitter，失败再试 x_nitter（免登录），最后才试需要登录的
        # ego 浏览器。fxtwitter 返回 503 时先走免登录搜索，不必等浏览器登录态；
        # 带 from: 或时间窗这类严格条件时，免登录搜索通常查不到，排在后面即可。
        order = ((["twitter_cli", "fxtwitter", "x_nitter", "twitter"] if constraints.strict else ["fxtwitter", "x_nitter", "twitter_cli", "twitter"]) if engine == "auto" else [engine])
    for name in order:
        before = time.monotonic(); remaining = timeout - (before - start)
        if remaining <= 0:
            errors.append("X: search deadline exceeded")
            break
        try:
            # fxtwitter 最多等 10 秒，避免一直拖住后面的搜索；x_nitter 检查站点、
            # 换站重试和回退查询共用同一段时间，上限 20 秒，但不能超过本次 X 搜索的总时间。
            channel_timeout = (min(10, remaining) if name == "fxtwitter" and engine == "auto" else min(20, remaining) if name == "x_nitter" and engine == "auto" else remaining); raw_rows = _call(name, query, n, channel_timeout, since, until)
        except FileNotFoundError as exc:
            raw_rows = make_error_outcome(name, str(exc), source=name, error_kind=st.PLUGIN_UNAVAILABLE)
        except STATE_BENIGN + PROC_BENIGN as exc:
            err_msg = f"{name}: {type(exc).__name__}" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            raw_rows = make_error_outcome(name, err_msg, source=name)
        if is_search_outcome(raw_rows):
            err_rows = list(raw_rows["errors"])
            item_rows = list(raw_rows["items"])
        else:
            err_rows = [r for r in (raw_rows or []) if isinstance(r, dict) and "error" in r]
            item_rows = [r for r in (raw_rows or []) if isinstance(r, dict) and "error" not in r]
        rows = item_rows + err_rows
        checked = list(err_rows)
        for row in item_rows:
            if not row.get("url"):
                checked.append({"error": "response row has no post URL"})
                continue
            author = row.get("author") or (row.get("social_meta") or {}).get("author")
            if name == "fxtwitter" and row.get("source") != "fxtwitter": author = row.get("source")
            published = row.get("published_at")
            if (constraints.author and not author) or ((constraints.since or constraints.until) and not published): checked.append({"error": "post lacks metadata needed to verify X search constraints"})
            elif matches_x_constraints(constraints, author, published): checked.append(row)
        outcome = classify_engine_outcome(name, checked, round((time.monotonic() - before) * 1000))
        for row in checked:
            if "error" in row:
                kind = row.get("error_kind")
                if kind: outcome["error_kind"] = kind
                errors.append(f"{name}: {kind + ': ' if kind else ''}{str(row['error'])[:200]}")
            else:
                hits.append(row)
        attempts.append(outcome)
        if hits or not rows or (checked == [] and engine != "auto"): break
    used = [o["engine"] for o in attempts]
    return {"query": query, "domain": "social", "engine": used[-1] if used else engine, "engines_used": used, "results": hits[:n], "count": len(hits[:n]), "errors": errors, "engine_outcomes": attempts, "elapsed_ms": round((time.monotonic() - start) * 1000)}
