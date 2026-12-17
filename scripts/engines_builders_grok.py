"""Explicit, paid xAI Responses searches. Only server-side tool citations are results."""
from __future__ import annotations

import json
import re
from datetime import time, timedelta
from urllib.parse import urlsplit

import engine_states as st
from search_outcome import make_error_outcome
from engine_env import GROK_OFFICIAL, env_flag, get_env, is_engine_allowed_by_env
from engines_twitter_cli import matches_x_constraints, parse_x_constraints
from grok_results import parse_results
from http_client import HttpClient
from route_policy import GROK_ENGINES

def _endpoint():
    base = get_env(["ARGO_GROK_BASE_URL"], GROK_OFFICIAL).strip().rstrip("/")
    try:
        parsed = urlsplit(base)
        valid = (parsed.scheme == "https" and parsed.hostname and parsed.username is None
                 and parsed.port != 0 and not re.search(r"[\\?#\s\x00-\x1f]", base))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Grok requires an HTTPS base URL without credentials, query or fragment")
    if base == GROK_OFFICIAL:
        key = get_env(["XAI_API_KEY"])
        if not key.strip():
            # 没有按次计费的 API key 时，回落到 `argo grok login` 保存的会员登录态
            try:
                from grok_auth import access_token as _oauth_access_token

                key = _oauth_access_token() or ""
            except Exception:
                key = ""
    else:
        if base != get_env(["ARGO_GROK_KEY_BASE_URL"]).strip().rstrip("/"):
            raise ValueError("Save a separate Grok credential for this base URL")
        key = get_env(["ARGO_GROK_API_KEY"])
    if not key.strip():
        raise ValueError("Missing Grok credential: set XAI_API_KEY or run `argo grok login`")
    return base + "/responses", key.strip()


def _limit(name, default, maximum):
    raw = get_env([name], str(default)).strip()
    if not re.fullmatch(r"[0-9]{1,3}", raw) or not 1 <= int(raw) <= maximum:
        raise ValueError(f"{name} must be an integer in 1..{maximum}")
    return int(raw)


def _x_tool(c):
    if c.complex_query and re.search(r"\b(?:from|since|until):", c.query, re.I):
        raise ValueError("Use simple from:, since: and until: constraints for Grok X")
    tool = {"type": "x_search"}
    if c.author:
        tool["allowed_x_handles"] = [c.author]
    if c.since:
        tool["from_date"] = c.since.date().isoformat()
    if c.until:
        # The API accepts whole UTC days. Check the exact half-open interval locally.
        end = c.until.date()
        if c.until.time() != time.min and end < end.max:
            end += timedelta(days=1)
        tool["to_date"] = end.isoformat()
    if env_flag("ARGO_GROK_VIDEO_UNDERSTANDING", False, expand=False, strict=True):
        tool["enable_video_understanding"] = True
    return tool


def _web_tool(include, exclude):
    tool = {"type": "web_search"}
    if include and exclude:
        raise ValueError("Grok Web accepts either include_domains or exclude_domains, not both")
    domains = include or exclude
    if domains:
        if not isinstance(domains, list) or len(domains) > 5 or not all(
            isinstance(d, str) and re.fullmatch(r"[a-zA-Z0-9.-]+", d) for d in domains
        ):
            raise ValueError("Grok Web accepts up to five plain domain names")
        tool["filters"] = {"allowed_domains" if include else "excluded_domains": domains}
    return tool


def _usage(data):
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return {}
    details = usage.get("server_side_tool_usage_details")
    counts = {**usage, **details} if isinstance(details, dict) else usage
    return {k: counts[k] for k in ("input_tokens", "output_tokens", "web_search_calls",
            "x_search_calls", "x_posts_fetched", "x_users_fetched", "cost_in_usd_ticks")
            if type(counts.get(k)) is int and counts[k] >= 0}


def build_grok_engine(spec):
    engine = spec["_name"]

    def error(message, kind=st.OUTCOME_ERROR):
        return make_error_outcome(engine, message, source=engine, error_kind=kind)

    def search(query, n=5, timeout=None, *, since=None, until=None, include_domains=None,
               exclude_domains=None, grok_explicit=False, **kwargs):
        if engine not in GROK_ENGINES:
            return error("Select a single Grok engine explicitly", st.PLUGIN_UNAVAILABLE)
        # explicit_only 才是「只许点名」的开关：Grok 按次计费，默认如此。
        # 把它改成 false（config.local.yaml 覆盖层或自建 spec）时允许自动路由选中，
        # 此时一次请求也只会命中一个 Grok 引擎，不会叠加两份计费。
        if not grok_explicit and spec.get("explicit_only", True):
            return error("Select a single Grok engine explicitly", st.PLUGIN_UNAVAILABLE)
        if not (spec.get("enabled", True) and is_engine_allowed_by_env(engine) and env_flag("ARGO_PAID_SEARCH")):
            return error("Grok or paid search disabled", st.PLUGIN_UNAVAILABLE)
        try:
            url, key = _endpoint()
            seconds = _limit("ARGO_GROK_TIMEOUT", 60, 120)
            turns = _limit("ARGO_GROK_MAX_TURNS", 2, 5)
            if engine == "grok_x":
                c = parse_x_constraints(query, since, until)
                tool = _x_tool(c)
            else:
                if since or until:
                    return error("Grok Web cannot verify a publication time window")
                tool = _web_tool(include_domains, exclude_domains)
        except ValueError as exc:
            return error(str(exc))
        if env_flag("ARGO_GROK_IMAGE_UNDERSTANDING", False, expand=False, strict=True):
            tool["enable_image_understanding"] = True
        limit = max(1, min(n, 20))
        body = {
            "model": get_env(["ARGO_GROK_MODEL"], "grok-4.7").strip(),
            "instructions": (f"Use {tool['type']} to find up to {limit} distinct sources. "
                             "Give one short summary per line in the query language, "
                             "each ending in its inline citation. For X cite original posts."),
            "input": query, "tools": [tool], "max_turns": turns, "store": False,
        }
        if timeout is not None:
            seconds = min(seconds, timeout)
        if seconds <= 0:
            return error("Grok deadline exceeded", st.OUTCOME_TIMEOUT)
        from budget import budget_for
        from quota import get_quota_manager
        if budget_for(engine) is not None:
            return error("Grok variable costs cannot enforce a monetary budget; use a request limit instead",
                         st.OUTCOME_SKIPPED_BUDGET)
        try:
            if not get_quota_manager().reserve_attempt(engine):
                return error("Grok request limit reached", st.OUTCOME_QUOTA_EXHAUSTED)
        except OSError:
            return error("Cannot record Grok request quota")
        client = HttpClient(timeout=seconds, max_retries=0, jitter=False, retry_stale_post=False)
        response = client.post(url, body, extra_headers={"Authorization": f"Bearer {key}",
                               "Content-Type": "application/json"}, follow_redirects=False, engine=engine)
        status = response.get("status")
        if status != 200:
            if not status and "timed out" in str(response.get("error", "")).lower():
                return error("Grok request timed out", st.OUTCOME_TIMEOUT)
            return error(f"Grok HTTP {status}" if status else "Grok connection failed")
        try:
            data = json.loads(response["text"])
        except (ValueError, TypeError, KeyError):
            return error("Invalid Grok JSON response")
        try:
            rows = parse_results(data, engine, 100)
        except ValueError as exc:
            return error(str(exc))
        if engine == "grok_x":
            rows = [r for r in rows if matches_x_constraints(c, r.get("author"), r.get("published_at"))]
        if include_domains or exclude_domains:
            from search_rank import filter_results_by_domains
            rows, _ = filter_results_by_domains(rows, include_domains, exclude_domains)
        if rows and (usage := _usage(data)):
            rows[0]["grok_usage"] = usage
        return rows[:limit]

    return search
