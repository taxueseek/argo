#!/usr/bin/env python3
"""WebBridge 适配：登录态 search / fetch / api（用户 Chrome/Edge + 扩展桥）。"""
from __future__ import annotations
import json, os, re, sys, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
try: from net_proxy import open_url as _open_url
except ImportError: _open_url = urllib.request.urlopen  # type: ignore[assignment]
for _p in (Path(__file__).resolve().parents[3] / "scripts", Path(__file__).resolve().parent):
    if str(_p) not in sys.path: sys.path.insert(0, str(_p))
import safety  # noqa: E402
from serp_spec import SEARCH_URLS, build_body_js, build_serp_js, resolve_target  # noqa: E402
from runtime import env_opt  # noqa: E402  双读：ARGO_SEARCH_*（新）> EGO_SEARCH_*（旧回退）
WEBBRIDGE_URL = env_opt("WEBBRIDGE_URL", "http://127.0.0.1:10086/command")
DEFAULT_TIMEOUT = int(env_opt("WEBBRIDGE_TIMEOUT", "90"))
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
def time_url_params(engine: str, since: str | None, until: str | None) -> dict[str, str]:
    s_iso, u_iso = _parse_time(since), _parse_time(until, is_upper=True)
    if engine == "google" and (s_iso or u_iso): return {"tbs": ",".join(["cdr:1"] + ([f"cd_min:{s_iso}"] if s_iso else []) + ([f"cd_max:{u_iso}"] if u_iso else []))}
    if engine == "bing" and s_iso: return {"qft": f"+filterui:age-lt{max((datetime.now() - datetime.fromisoformat(s_iso)).days, 1) * 86400}"}
    if engine == "baidu" and (s_iso or u_iso):
        ms = lambda x: str(int(datetime.fromisoformat(x).timestamp() * 1000)) if x else ""
        return {"gpc": f"stf={ms(s_iso)},{ms(u_iso) or str(int(datetime.now().timestamp() * 1000))}|stftype=2"}
    return {}
def _date_key(value: Any) -> tuple[int, int, int] | None:
    """published_at → (年, 月, 日)；带时刻的 ISO 串只取日期段，解析不了返回 None。"""
    m = re.match(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})", str(value or ""))
    if not m: return None
    return int(m[1]), int(m[2]), int(m[3])
def filter_window(results: list, since: str | None, until: str | None) -> list:
    s_iso, u_iso = _parse_time(since), _parse_time(until, is_upper=True)
    if not s_iso and not u_iso: return results
    s_key, u_key = _date_key(s_iso), _date_key(u_iso)
    out = []
    for r in results:
        if not isinstance(r, dict): continue
        k = _date_key(r.get("published_at"))
        if k is None: continue
        if s_key and k < s_key: continue
        if u_key and k > u_key: continue
        out.append(r)
    return out
def _command(action: str, args: dict | None, session: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    req = urllib.request.Request(WEBBRIDGE_URL, data=json.dumps({"action": action, "args": args or {}, "session": session}, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with _open_url(req, timeout=timeout) as resp: raw = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e: return {"ok": False, "error": f"webbridge_unreachable: {e}"}
    try: data = json.loads(raw) if raw else {}
    except json.JSONDecodeError: return {"ok": False, "error": f"webbridge_bad_json: {raw[:200]}"}
    return {"ok": False, "error": data.get("error") or data.get("message") or str(data)[:300]} if data.get("ok") is False else {"ok": True, "data": data.get("data", data)}
def _parse_jsonish(val: Any) -> Any:
    if isinstance(val, str) and (s := val.strip()) and ((s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]"))):
        try: return json.loads(s)
        except json.JSONDecodeError: return val
    return val
def navigate(url: str, session: str, *, new_tab: bool = True, group_title: str = "argo-search") -> dict:
    v = safety.validate_browser_url(url, context="webbridge_navigate")
    return _command("navigate", {"url": v["url"], "newTab": new_tab, "group_title": group_title}, session) if v.get("ok") else {"ok": False, "error": v.get("error")}
def evaluate(code: str, session: str) -> dict:
    r = _command("evaluate", {"code": code}, session)
    if not r.get("ok"): return r
    d = r.get("data")
    val = d["value"] if isinstance(d, dict) and "value" in d else (d["data"]["value"] if isinstance(d, dict) and isinstance(d.get("data"), dict) and "value" in d["data"] else d)
    return {"ok": True, "value": _parse_jsonish(val)}
_LOGIN_ARCHIVE_KIND = "text_login"
_BODY_LIMIT = 8000

def _deliver_body(url: str, full: str, limit: int = _BODY_LIMIT) -> tuple[str, dict]:
    full = full or ""
    if len(full) <= limit: return full, {"truncated": False, "full_length": len(full)}
    out: dict[str, Any] = {"truncated": True, "full_length": len(full)}
    try:
        from fulltext_store import save as _save_fulltext
        if path := _save_fulltext(url, full, _LOGIN_ARCHIVE_KIND): out["full_text_path"] = path
    except Exception: pass
    return full[:limit], out
def search(query: str, *, engine: str = "bing", n: int = 8, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT, since: str | None = None, until: str | None = None) -> dict[str, Any]:
    spec = resolve_target(engine, query); url = spec["url"]
    if tp := time_url_params(spec["name"], since, until): url += ("&" if "?" in url else "?") + urllib.parse.urlencode(tp)
    if not (nav := navigate(url, session, group_title=f"search:{query[:40]}")).get("ok"): return nav
    if not (ev := evaluate(build_serp_js(spec["name"], n), session)).get("ok"): return ev
    results = r if isinstance(r := _parse_jsonish(ev.get("value")), list) else []
    if since or until: results = filter_window(results, since, until)
    return {"ok": True, "payload": {"query": query, "engine": f"webbridge_{spec['name']}", "source": "webbridge", "runtime": "webbridge", "url": url, "results": results, "count": len(results), "fetch_method": "browser", "since": since, "until": until}}
def fetch(url: str, *, focus: str | None = None, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    if not (nav := navigate(url, session, group_title=f"fetch:{url[:48]}")).get("ok"): return nav
    if not (ev := evaluate(build_body_js(60_000), session)).get("ok"): return ev
    data = d if isinstance(d := _parse_jsonish(ev.get("value")), dict) else {"title": "", "content": str(ev.get("value") or ""), "url": url}
    body, extra = (data.get("content") or "").replace("\n\n\n", "\n\n").strip(), {}
    if focus and (hit := [p for p in body.split("\n\n") if focus.lower() in p.lower()]): body = "\n\n".join(hit)
    if not focus or len(body) < 200: body, extra = _deliver_body(url, (data.get("content") or "").strip())
    return {"ok": True, "payload": {"url": data.get("url") or url, "title": data.get("title") or "", "content": body, **extra, "word_count": len(body.split()), "fetch_method": "browser", "source": "webbridge", "runtime": "webbridge"}}
def api(api_url: str, *, origin: str | None = None, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    p = urllib.parse.urlparse(api_url); origin = origin or f"{p.scheme}://{p.netloc}"
    if not (nav := navigate(origin, session, group_title=f"api:{origin[:48]}")).get("ok"): return nav
    code = f"(() => fetch({json.dumps(api_url)}, {{credentials:'include'}}).then(async r => {{const t=await r.text();try{{return JSON.stringify({{ok:true,data:JSON.parse(t),data_type:'json'}})}}catch(e){{return JSON.stringify({{ok:true,data:t.slice(0,100000),data_type:'text'}})}}}}).catch(e => JSON.stringify({{ok:false,error:String(e).slice(0,300)}})))()"
    if not (ev := evaluate(code, session)).get("ok"): return ev
    raw = _parse_jsonish(ev.get("value"))
    if not isinstance(raw, dict): return {"ok": False, "error": f"api_bad_response: {raw!r}"[:300]}
    return {"ok": True, "payload": {"api_url": api_url, "page_url": origin, "data": raw.get("error") if raw.get("ok") is False else raw.get("data"), "data_type": "error" if raw.get("ok") is False else (raw.get("data_type") or "json"), "fetch_method": "browser_api", "source": "webbridge", "runtime": "webbridge"}}
