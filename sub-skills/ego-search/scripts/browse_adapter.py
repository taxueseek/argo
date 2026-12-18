#!/usr/bin/env python3
"""Browse 适配：登录态 search / fetch / api（用户真实浏览器 + Browse 扩展/relay）。

通过 browse CLI 驱动真实浏览器（Chrome 家族扩展或 Firefox BiDi），
提取逻辑复用 serp_spec 的页面 JS，与 Ego/WebBridge 通道共用，只换运行时驱动层。
"""
from __future__ import annotations
import json, os, re, shutil, subprocess, sys
from pathlib import Path
from typing import Any
for _p in (Path(__file__).resolve().parents[3] / "scripts", Path(__file__).resolve().parent):
    if str(_p) not in sys.path: sys.path.insert(0, str(_p))
import safety  # noqa: E402
import webbridge_adapter as wb  # noqa: E402
from serp_spec import build_body_js, build_serp_js, resolve_target  # noqa: E402

BROWSE_BIN = os.environ.get("EGO_SEARCH_BROWSE_BIN", "browse")
DEFAULT_TIMEOUT = int(os.environ.get("EGO_SEARCH_BROWSE_TIMEOUT", "90"))
GROUP = "ego-search"


def _cli(args: list[str], timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    bin_path = shutil.which(BROWSE_BIN) or BROWSE_BIN
    try:
        proc = subprocess.run([bin_path, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError:
        return {"ok": False, "error": "未找到 browse 命令。请先安装：curl -fsSL https://opencode.ai/browse/install | bash"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"browse 命令超时（>{timeout}s）: {' '.join(args[:2])}"}
    out = proc.stdout or ""
    try:
        data = json.loads(out) if out.strip() else {}
    except json.JSONDecodeError:
        data = {"raw": out[:500]}
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or out or f"exit_{proc.returncode}").strip()[:500], "data": data}
    return {"ok": True, "data": data}


def available() -> dict[str, Any]:
    """探测/browse 是否可用：二进制存在且 status 显示浏览器已连接。"""
    path = shutil.which(BROWSE_BIN)
    if not path:
        return {"available": False, "bin": BROWSE_BIN, "path": None, "error": "not_found",
                "install_hint": "curl -fsSL https://opencode.ai/browse/install | bash"}
    r = _cli(["status", "--json"], timeout=15)
    if not r.get("ok"):
        return {"available": False, "bin": BROWSE_BIN, "path": path, "error": r.get("error") or "status_failed"}
    st = r.get("data") or {}
    ext = st.get("extension") if isinstance(st.get("extension"), dict) else {}
    conn = bool(st.get("connected")) and bool(ext.get("browserConnected"))
    browsers = ext.get("browsers") or []
    return {"available": conn, "bin": BROWSE_BIN, "path": path,
            "version": (st.get("relay") or {}).get("version"),
            "browsers": [{"id": b.get("id"), "name": b.get("name")} for b in browsers if isinstance(b, dict)],
            "error": None if conn else "browser_not_connected",
            "next_step": st.get("nextStep")}


def _open_tab(url: str, *, read_only: bool = False, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    v = safety.validate_browser_url(url, context="browse_navigate")
    if not v.get("ok"):
        return {"ok": False, "error": v.get("error")}
    args = ["navigate", v["url"], "--group", GROUP]
    if read_only:
        args.append("--readOnly")
    r = _cli(args, timeout=timeout)
    if not r.get("ok"):
        return r
    data = r.get("data") or {}
    tab = data.get("tab")
    if tab is None:
        return {"ok": False, "error": f"navigate 未返回 tab: {str(data)[:300]}"}
    return {"ok": True, "tab": tab, "data": data}


def _close_tab(tab: Any) -> None:
    try:
        _cli(["tabs", "close", "--tab", str(tab)], timeout=15)
    except Exception:
        pass


def _close_group(group: str = GROUP) -> None:
    """按 group 一次回收本批标签（比逐个 close 少 N-1 次 CLI 往返）。"""
    try:
        _cli(["tabs", "close", "--group", group], timeout=15)
    except Exception:
        pass


def _eval(tab: Any, code: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    if not code.strip():
        return {"ok": False, "error": "eval 代码为空"}
    r = _cli(["eval", "--tab", str(tab), "--expression", code, "--timeout", str(max(1000, timeout * 1000 - 5000))], timeout=timeout + 10)
    if not r.get("ok"):
        return r
    val = r.get("data")
    if isinstance(val, dict) and "value" in val:
        val = val["value"]
    return {"ok": True, "value": wb._parse_jsonish(val) if isinstance(val, str) else val}


def _wait_selector(tab: Any, selector: str, timeout_ms: int = 5000) -> None:
    if not selector:
        return
    _cli(["wait_for", "--tab", str(tab), "--selector", selector, "--timeout", str(timeout_ms)], timeout=timeout_ms // 1000 + 10)


def _page_info(tab: Any) -> dict[str, Any]:
    r = _eval(tab, "({url: location.href, title: document.title})", timeout=15)
    if r.get("ok") and isinstance(r.get("value"), dict):
        return {"url": r["value"].get("url") or "", "title": r["value"].get("title") or ""}
    return {"url": "", "title": ""}


def search(query: str, *, engine: str = "bing", n: int = 8, session: str = "ego-search", timeout: int = DEFAULT_TIMEOUT,
           since: str | None = None, until: str | None = None, read: int = 0) -> dict[str, Any]:
    spec = resolve_target(engine, query)
    url = spec["url"]
    if tp := wb.time_url_params(spec["name"], since, until):
        url += ("&" if "?" in url else "?") + "&".join(f"{k}={v}" for k, v in tp.items())
    mode = spec.get("mode", "serp")
    nav = _open_tab(url, timeout=timeout)
    if not nav.get("ok"):
        return nav
    tab = nav["tab"]
    try:
        if mode == "ai":
            from serp_spec import READY_SELECTORS  # noqa: PLC0415
            ready = READY_SELECTORS.get(spec["name"], "")
            if ready:
                _wait_selector(tab, ready, 8000)
            ai = _eval(tab, _AI_EXTRACT_JS, timeout=timeout)
            if not ai.get("ok"):
                return ai
            data = ai.get("value") if isinstance(ai.get("value"), dict) else {}
            citations = data.get("citations") or []
            return {"ok": True, "payload": {"query": query, "engine": f"browse_{spec['name']}", "source": "browse",
                                             "runtime": "browse", "url": data.get("url") or url, "page_title": data.get("title") or "",
                                             "answer": data.get("answer") or "", "citations": citations,
                                             "results": citations, "count": len(citations), "fetch_method": "browser", "mode": "ai"}}
        if mode == "interactive":
            sel = _eval(tab, _FIND_INPUT_JS, timeout=30).get("value") or ""
            if sel == "__trig__":
                _eval(tab, "document.querySelector('button[aria-label*=\"search\" i],button[aria-label*=\"搜索\"],[class*=\"search-btn\" i]')?.click()", timeout=15)
                sel = _eval(tab, _FIND_INPUT_JS, timeout=15).get("value") or ""
            if sel and sel != "__trig__":
                _cli(["fill", "--tab", str(tab), "--selector", sel, query], timeout=30)
                _cli(["press", "--tab", str(tab), "--selector", sel, "Enter"], timeout=15)
        ready = ""
        try:
            from serp_spec import READY_SELECTORS  # noqa: PLC0415
            ready = READY_SELECTORS.get(spec["name"], "") or ""
        except Exception:
            pass
        if ready:
            _wait_selector(tab, ready, 5000)
        ev = _eval(tab, build_serp_js(spec["name"], n), timeout=timeout)
        if not ev.get("ok"):
            return ev
        verv = ev.get("value")
        results = verv if isinstance(verv, list) else (wb._parse_jsonish(verv) if isinstance(verv, str) else [])
        if not results and mode == "interactive":
            host = os.path.basename(os.path.dirname(url)) or url
            fb = _open_tab(f"https://www.bing.com/search?q=site%3A{host}+{query}", timeout=30)
            if fb.get("ok"):
                try:
                    ev2 = _eval(fb["tab"], build_serp_js("bing", n), timeout=30)
                    v2 = ev2.get("value")
                    results = v2 if isinstance(v2, list) else (wb._parse_jsonish(v2) if isinstance(v2, str) else [])
                finally:
                    _close_tab(fb["tab"])
        def _looks_real(rs: list) -> bool:
            # 知乎等 SPA 会先出现导航页签（综合/用户/论文）链接，结果卡随后渲染；
            # 这种「假结果」须继续等渲染完成再采信。
            if not rs:
                return False
            real = [x for x in rs if isinstance(x, dict) and x.get("url")]
            return bool(real) and not all("type=" in str(x.get("url") or "") and "search" in str(x.get("url") or "") for x in real)
        if not _looks_real(results):
            for _ in range(10):
                _cli(["wait_for", "--tab", str(tab), "--ms", "1500"], timeout=10)
                if ready:
                    _wait_selector(tab, ready, 3000)
                ev = _eval(tab, build_serp_js(spec["name"], n), timeout=30)
                rv = ev.get("value")
                cand = rv if isinstance(rv, list) else (wb._parse_jsonish(rv) if isinstance(rv, str) else [])
                if _looks_real(cand):
                    results = cand
                    break
                if cand and not results:
                    results = cand
        info = _page_info(tab)
        details: list[dict[str, Any]] = []
        if read and read > 0:
            urls = [r.get("url") for r in results if isinstance(r, dict) and r.get("url")][:read]
            for u in urls:
                try:
                    fn = fetch(u, timeout=timeout, _keep_tab=True)
                    details.append(fn.get("payload") or {"url": u, "error": fn.get("error") or ""})
                except Exception as exc:  # noqa: BLE001
                    details.append({"url": u, "error": str(exc)[:200], "content": ""})
            _close_group()  # read 的详情页由 search 统一批量回收（fetch 不再逐个关）
        payload: dict[str, Any] = {"query": query, "engine": f"browse_{spec['name']}", "source": "browse", "runtime": "browse",
                                   "url": info.get("url") or url, "page_title": info.get("title") or "",
                                   "results": results, "count": len(results), "fetch_method": "browser", "mode": mode}
        if details:
            payload["details"] = details
            if read == 1:
                payload["detail"] = details[0]
        return {"ok": True, "payload": payload}
    finally:
        _close_tab(tab)


def fetch(url: str, *, focus: str | None = None, session: str = "ego-search", timeout: int = DEFAULT_TIMEOUT, _keep_tab: bool = False) -> dict[str, Any]:
    nav = _open_tab(url, timeout=timeout)
    if not nav.get("ok"):
        return nav
    tab = nav["tab"]
    try:
        ev = _eval(tab, build_body_js(60_000), timeout=timeout)
        if not ev.get("ok"):
            return ev
        data = ev.get("value") if isinstance(ev.get("value"), dict) else {"title": "", "content": str(ev.get("value") or ""), "url": url}
        body, extra = wb._deliver_body(url, (data.get("content") or "").strip())
        if focus and (hit := [p for p in body.split("\n\n") if focus.lower() in p.lower()]):
            body = "\n\n".join(hit)
            if len(body) < 200:
                body, extra = wb._deliver_body(url, (data.get("content") or "").strip())
        cookies_ev = _eval(tab, "(document.cookie||'').split(';').map(s=>s.split('=')[0].trim()).filter(Boolean)", timeout=15)
        cookie_names = cookies_ev.get("value") if isinstance(cookies_ev.get("value"), list) else []
        return {"ok": True, "payload": {"url": data.get("url") or url, "title": data.get("title") or "", "content": body,
                                        "word_count": len(body.split()), "cookie_names": cookie_names, **extra,
                                        "fetch_method": "browser", "source": "browse", "runtime": "browse"}}
    finally:
        if not _keep_tab:
            _close_tab(tab)


def api(api_url: str, *, origin: str | None = None, session: str = "ego-search", timeout: int = DEFAULT_TIMEOUT, health_probe_url: str = "") -> dict[str, Any]:
    import urllib.parse  # noqa: PLC0415
    p = urllib.parse.urlparse(api_url)
    origin = origin or f"{p.scheme}://{p.netloc}"
    cur = _open_tab(origin, timeout=timeout)
    if not cur.get("ok"):
        return cur
    tab = cur["tab"]
    try:
        code = ("await (async (u, probe) => {"
                "const get = async (x) => { const resp = await fetch(x, {credentials:'include'}); const t = await resp.text();"
                " try { return {data: JSON.parse(t), type:'json'}; } catch { return {data: t, type:'text'}; } };"
                "let data = null, dataType = 'unknown', healthProbe = null;"
                "try { const g = await get(u); data = g.data; dataType = g.type; }"
                "catch (e) { dataType = 'error'; data = String(e).slice(0, 300); }"
                "if (probe && (dataType === 'error' || !data || (Array.isArray(data.items) && !data.items.length))) {"
                " try { healthProbe = (await get(probe)).data; } catch (e) { healthProbe = String(e).slice(0, 200); } }"
                "return {url: location.href, title: document.title, data, dataType, healthProbe};"
                f"}})({json.dumps(api_url)}, {json.dumps(health_probe_url)})")
        r = _eval(tab, code, timeout=timeout)
        if not r.get("ok"):
            return r
        raw = r.get("value") if isinstance(r.get("value"), dict) else {}
        cookies_ev = _eval(tab, "(document.cookie||'').split(';').map(s=>s.split('=')[0].trim()).filter(Boolean)", timeout=15)
        cookie_names = cookies_ev.get("value") if isinstance(cookies_ev.get("value"), list) else []
        return {"ok": True, "payload": {"api_url": api_url, "page_url": raw.get("url") or origin, "page_title": raw.get("title") or "",
                                        "data": raw.get("data"), "data_type": raw.get("dataType") or "json",
                                        "cookie_names": cookie_names, "health_probe": raw.get("healthProbe"),
                                        "fetch_method": "browser_api", "source": "browse", "runtime": "browse"}}
    finally:
        _close_tab(tab)


_FIND_INPUT_JS = r"""(() => { const vis = (e) => { if (!e) return false; const r = e.getBoundingClientRect(); return r.width > 20 && r.height > 12; };
for (const s of ['textarea','[contenteditable="true"]','[role="textbox"]','input[type="search"]','[role="searchbox"]','input[name*="q" i]','input[name*="search" i]','input[name*="keyword" i]','input[placeholder*="search" i]','input[placeholder*="搜索"]','input[placeholder*="问"]','input[type="text"]']) {
  const el = [...document.querySelectorAll(s)].find(vis);
  if (el) { el.setAttribute('data-argo-in', '1'); return '[data-argo-in="1"]'; } }
const trig = [...document.querySelectorAll('button[aria-label*="search" i],button[aria-label*="搜索"],[class*="search-btn" i]')].find(vis);
if (trig) { trig.click(); return '__trig__'; } return ''; })()"""

_AI_EXTRACT_JS = r"""(() => { const root = document.querySelector('[class*="answer"],[class*="markdown"],[class*="prose"],article,main,[role="main"]') || document.body;
const cl = root.cloneNode(true); cl.querySelectorAll('nav,header,footer,aside,script,style,textarea,form').forEach(n => n.remove());
const seen = new Set(), citations = [];
root.querySelectorAll('a[href^="http"]').forEach(a => { if (!seen.has(a.href) && !a.href.includes(location.hostname)) { seen.add(a.href); citations.push({title: (a.innerText || a.title || a.href).trim().slice(0, 160), url: a.href, snippet: ''}); } });
return {url: location.href, title: document.title, answer: (cl.innerText || '').replace(/\n{3,}/g, '\n\n').trim().slice(0, 12000), citations: citations.slice(0, 15)}; })()"""
