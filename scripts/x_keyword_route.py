"""X keyword channels share a bounded deadline and per-attempt search outcomes."""
from __future__ import annotations
import re, subprocess, time
import engine_states as st
from except_sets import PROC_BENIGN, STATE_BENIGN
X_ENGINES = frozenset({"twitter", "twitter_cli", "fxtwitter", "x_nitter"})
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
    return handler(query, n, timeout=timeout, since=since, until=until)
def search_x_keywords(query, n=5, *, engine="auto", since=None, until=None, timeout=45):
    from engine_dispatch import classify_engine_outcome
    from engines_twitter_cli import parse_x_constraints, matches_x_constraints
    from time_utils import parse_time_value
    start = time.monotonic()
    def bound(value):
        if value and re.fullmatch(r"\d+\s*[dhw]|\d+", str(value), re.I): return parse_time_value(value)[0] or value
        return value
    since, until = bound(since), bound(until); attempts, errors, hits = [], [], []
    # 含免登录腿时总截止至少 32s（探活+轮换+回退）；显式调用方更紧的
    # timeout 仍受上限夹住，不无界放大。入口默认 10s 时 fxtwitter 秒败
    # 后剩余会被夹死，故在此抬底到容纳一轮免登录腿。
    _has_nitter = engine in ("auto", "x_nitter")
    _floor = 32.0 if _has_nitter else 10.0
    timeout = max(float(timeout or 0), min(_floor, 32.0)) if _has_nitter else timeout
    try:
        constraints = parse_x_constraints(query, since, until)
    except ValueError as exc:
        errors.append(f"X: invalid query window: {exc}")
        order = []
    else:
        # x_nitter（Nitter 免登录）垫在 fxtwitter 之后、ego 登录态之前：
        # fxtwitter 503 时先走免登录腿，不必等冷会话；严格约束查询
        # （from:/时间窗）访客索引返空，免登录腿排在 twitter_cli 后兜底。
        order = ((["twitter_cli", "fxtwitter", "x_nitter", "twitter"] if constraints.strict else ["fxtwitter", "x_nitter", "twitter_cli", "twitter"]) if engine == "auto" else [engine])
    for name in order:
        before = time.monotonic(); remaining = timeout - (before - start)
        if remaining <= 0:
            errors.append("X: search deadline exceeded")
            break
        try:
            # fxtwitter 上限 10s 防拖尾；x_nitter 探活+轮换+回退需 ~18s，
            # 给 20s 上限但不得越过整条 X 通道总截止（remaining 夹紧）。
            channel_timeout = (min(10, remaining) if name == "fxtwitter" and engine == "auto" else min(20, remaining) if name == "x_nitter" and engine == "auto" else remaining); rows = _call(name, query, n, channel_timeout, since, until)
        except FileNotFoundError as exc:
            rows = [{"error": str(exc), "error_kind": st.PLUGIN_UNAVAILABLE}]
        except STATE_BENIGN + PROC_BENIGN as exc:
            rows = ([{"error": f"{name}: {type(exc).__name__}"}] if isinstance(exc, subprocess.TimeoutExpired) else [{"error": str(exc)}])
        checked = []
        for row in rows:
            if "error" in row: checked.append(row); continue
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
