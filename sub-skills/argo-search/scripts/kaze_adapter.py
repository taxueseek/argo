#!/usr/bin/env python3
"""Kaze 适配：登录态 search / fetch / api（Kaze 浏览器 v2 Playwright MCP）。

驱动层经 Kaze 自带的 bridge.mjs（stdio ⇄ mcp.sock）讲新版 4 工具 MCP：
  - browser_run_code：单次调用内完成 page.goto → 等待就绪 → 提取 → 墙检 → 页面信息（原版 16 工具需 6–8 次往返）
  - browser_tabs：action="finish" 统一收尾关页
  - browser_docs：topic="status" 核实连接状态

探测零副作用：available() 先经 runtime.kaze_available() 探 mcp.sock，未运行时绝不触发 bridge.mjs 冷启动 Electron。
仅当显式设 ARGO_SEARCH_KAZE_ALLOW_LAUNCH=1 时才把 KAZE_APP 传给 bridge.mjs 允许按需拉起。
"""
from __future__ import annotations
import json, os, re, select, shutil, subprocess, sys, time
from pathlib import Path
from typing import Any
for _p in (Path(__file__).resolve().parents[3] / "scripts", Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import browse_adapter as _browse_for_wall  # noqa: E402  复用墙检标记表
import runtime as _rt  # noqa: E402
import safety  # noqa: E402
import webbridge_adapter as wb  # noqa: E402
from runtime import env_opt  # noqa: E402  双读：ARGO_SEARCH_*（新）> EGO_SEARCH_*（旧回退）
from serp_spec import READY_SELECTORS, build_body_js, build_serp_js, decode_redirect_url, resolve_target  # noqa: E402

KAZE_BRIDGE = env_opt("KAZE_BRIDGE", "~/Library/Application Support/Kite/browsermcp/bridge.mjs")
KAZE_APP = env_opt("KAZE_APP", "/Applications/Kaze.app")
KAZE_NODE = env_opt("KAZE_NODE", "node")
KAZE_ALLOW_LAUNCH = env_opt("KAZE_ALLOW_LAUNCH", "0") == "1"
DEFAULT_TIMEOUT = int(env_opt("KAZE_TIMEOUT", "90"))
_PROTOCOL = "2024-11-05"


def _bridge_path() -> str:
    return os.path.expanduser(KAZE_BRIDGE)


def _node_bin() -> str:
    helper = "/Applications/Kaze.app/Contents/Frameworks/Kaze Helper.app/Contents/MacOS/Kaze Helper"
    return shutil.which(KAZE_NODE) or (helper if os.path.exists(helper) else "node")


def _parse_jsonish(val: Any) -> Any:
    return wb._parse_jsonish(val)


def _extract_result_json(text: str) -> Any:
    """解析 Kaze v2 MCP 工具返回体：提取 `### Result` 段落中的 JSON 值（兼容纯 JSON 文本）。"""
    if not text:
        return None
    s = text.strip()
    m = re.search(r"### Result\s*\n(.*?)(?:\n\s*### |\Z)", s, re.S)
    block = m.group(1).strip() if m else s
    if not block:
        return None
    try:
        v = json.loads(block)
        return _parse_jsonish(v) if isinstance(v, str) else v
    except json.JSONDecodeError:
        for line in reversed(block.splitlines()):
            ls = line.strip()
            if ls.startswith(("{", "[", '"')):
                try:
                    v = json.loads(ls)
                    return _parse_jsonish(v) if isinstance(v, str) else v
                except json.JSONDecodeError:
                    continue
    return None


def _find_wall(text: str) -> str:
    low = (text or "").lower()
    for m in _browse_for_wall.WALL_MARKERS:
        if m.lower() in low:
            return m
    return ""


def _looks_real(results: list, cur_url: str) -> bool:
    """同源同路径占比过半判为导航页签假结果。"""
    if not results:
        return False
    from urllib.parse import urlparse  # noqa: PLC0415
    try:
        p = urlparse(cur_url or "")
        cur_host, cur_path = p.netloc, p.path
    except ValueError:
        return True
    real = [x for x in results if isinstance(x, dict) and x.get("url")]
    if not real or not cur_host or not cur_path:
        return bool(real)
    nav_n = 0
    for x in real:
        try:
            q = urlparse(str(x.get("url") or ""))
            if q.netloc == cur_host and q.path == cur_path:
                nav_n += 1
        except ValueError:
            continue
    return nav_n * 2 < len(real)


def available() -> dict[str, Any]:
    """零副作用探测 Kaze：先探 mcp.sock（不拉起浏览器），通了再调 browser_docs {topic:"status"} 核实连接。"""
    fast = _rt.kaze_available()
    if not fast.get("available"):
        return {**fast, "version": None, "browsers": []}
    try:
        mcp = _MCP(timeout=12)
    except (OSError, RuntimeError) as e:
        return {"available": False, "bin": KAZE_BRIDGE, "path": fast.get("path"), "error": str(e)[:200], "browsers": []}
    try:
        st = mcp.call("browser_docs", {"topic": "status"})
        if not st.get("ok"):
            return {"available": False, "bin": KAZE_BRIDGE, "path": fast.get("path"),
                    "error": st.get("error") or "status_failed", "browsers": []}
        data = _extract_result_json(st.get("text") or "")
        connected = isinstance(data, dict) and data.get("ok") is True and (data.get("browser") or {}).get("connected") is True
        return {
            "available": bool(connected),
            "bin": KAZE_BRIDGE,
            "path": fast.get("path"),
            "backend": data.get("backend") if isinstance(data, dict) else None,
            "browsers": [{"id": "kaze", "name": "Kaze"}] if connected else [],
            "error": None if connected else "browser_not_connected",
        }
    except (OSError, RuntimeError) as e:
        return {"available": False, "bin": KAZE_BRIDGE, "path": fast.get("path"), "error": str(e)[:200], "browsers": []}
    finally:
        mcp.close()


class _MCP:
    """单会话 Kaze MCP 客户端（bridge.mjs stdio 子进程）。"""

    def __init__(self, timeout: int = DEFAULT_TIMEOUT):
        self._timeout = timeout
        self._id = 0
        self._buf = b""
        env = dict(os.environ)
        if KAZE_ALLOW_LAUNCH and KAZE_APP:
            env.setdefault("KAZE_APP", os.path.expanduser(KAZE_APP))
        else:
            # 防止 bridge.mjs 在 socket 暂不可用时静默 open -g 拉起 1.7 GB Electron 进程
            env.pop("KAZE_APP", None)
        self.p = subprocess.Popen(
            [_node_bin(), _bridge_path()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, env=env,
        )
        self.request("initialize", {
            "protocolVersion": _PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "argo-search", "version": "2.4.0"},
        })
        self.notify("notifications/initialized", {})

    def _send(self, obj: dict[str, Any]) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        self.p.stdin.flush()

    def _readline(self, deadline: float) -> str:
        while b"\n" not in self._buf:
            if self.p.poll() is not None and not select.select([self.p.stdout], [], [], 0)[0]:
                break
            if time.time() > deadline:
                self.p.kill()
                raise RuntimeError("kaze bridge timeout")
            if not select.select([self.p.stdout], [], [], 2.0)[0]:
                continue
            chunk = os.read(self.p.stdout.fileno(), 65536)
            if not chunk:
                break
            self._buf += chunk
        line, sep, rest = self._buf.partition(b"\n")
        self._buf = rest if sep else b""
        return line.decode("utf-8", errors="replace") if (line or sep) else ""

    def _recv(self, want_id: int, timeout_s: float | None = None) -> dict[str, Any]:
        assert self.p.stdout is not None
        deadline = time.time() + max(8.0, timeout_s if timeout_s is not None else min(30.0, float(self._timeout)))
        while True:
            try:
                line = self._readline(deadline)
            except RuntimeError as e:
                raise RuntimeError(f"kaze bridge timeout (id={want_id})") from e
            if not line.strip():
                if self._buf:
                    continue
                err = ""
                if self.p.stderr:
                    try:
                        err = (self.p.stderr.read(2000) or b"").decode("utf-8", errors="replace")
                    except OSError:
                        err = ""
                raise RuntimeError(f"kaze bridge EOF (id={want_id}): {err[:500]}")
            try:
                msg = json.loads(line.strip())
            except json.JSONDecodeError:
                continue
            if msg.get("id") == want_id:
                return msg

    def request(self, method: str, params: dict[str, Any] | None = None, timeout_s: float | None = None) -> dict[str, Any]:
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        return self._recv(rid, timeout_s=timeout_s)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        cap = 8.0 if name in ("browser_tabs", "browser_docs") else float(min(60, max(15, self._timeout)))
        r = self.request("tools/call", {"name": name, "arguments": args or {}}, timeout_s=cap)
        if r.get("error"):
            return {"ok": False, "error": str(r["error"])[:500], "text": ""}
        res = r.get("result") or {}
        texts = [c.get("text", "") for c in (res.get("content") or []) if isinstance(c, dict)]
        return {
            "ok": not res.get("isError"),
            "error": None if not res.get("isError") else ("\n".join(texts)[:500]),
            "text": "\n".join(texts),
        }

    def close(self) -> None:
        if self.p.stdin:
            try:
                self.p.stdin.close()
            except OSError:
                pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.kill()


def _finish(mcp: _MCP) -> None:
    try:
        mcp.call("browser_tabs", {"action": "finish", "keep": []})
    except (OSError, RuntimeError):
        pass


def _open_mcp(timeout: int) -> tuple[_MCP | None, str | None]:
    if not KAZE_ALLOW_LAUNCH:
        fast = _rt.kaze_available()
        if not fast.get("available"):
            return None, f"kaze_unavailable: {fast.get('error') or 'kaze_not_running'}"
    try:
        return _MCP(timeout=timeout), None
    except (OSError, RuntimeError) as e:
        return None, f"kaze_unavailable: {e}"[:500]


def search(query: str, *, engine: str = "bing", n: int = 8, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT,
           since: str | None = None, until: str | None = None, read: int = 0) -> dict[str, Any]:
    spec = resolve_target(engine, query)
    url = spec["url"]
    if tp := wb.time_url_params(spec["name"], since, until):
        url += ("&" if "?" in url else "?") + "&".join(f"{k}={v}" for k, v in tp.items())
    v = safety.validate_browser_url(url, context="kaze_search")
    if not v.get("ok"):
        return {"ok": False, "error": v.get("error")}
    url = v["url"]
    mode = spec.get("mode", "serp")
    mcp, err = _open_mcp(timeout)
    if mcp is None:
        return {"ok": False, "error": err}
    try:
        nav_timeout = max(12000, min(25000, timeout * 1000))
        if mode == "ai":
            code = f"""
await page.goto({json.dumps(url)}, {{ waitUntil: 'domcontentloaded', timeout: {nav_timeout} }});
await page.waitForTimeout(2000);
return await page.evaluate({json.dumps(_AI_EXTRACT_JS)});
"""
            r = mcp.call("browser_run_code", {"code": code, "timeout_ms": max(15000, timeout * 1000 - 5000)})
            if not r.get("ok"):
                return {"ok": False, "error": r.get("error") or "kaze_ai_failed"}
            data = _extract_result_json(r.get("text") or "") or {}
            citations = data.get("citations") or [] if isinstance(data, dict) else []
            return {"ok": True, "payload": {
                "query": query, "engine": f"kaze_{spec['name']}", "source": "kaze", "runtime": "kaze",
                "url": (data.get("url") if isinstance(data, dict) else None) or url,
                "page_title": (data.get("title") if isinstance(data, dict) else None) or "",
                "answer": (data.get("answer") if isinstance(data, dict) else None) or "",
                "citations": citations, "results": citations, "count": len(citations),
                "fetch_method": "browser", "mode": "ai",
            }}
        ready = READY_SELECTORS.get(spec["name"], "") or ""
        serp_js = build_serp_js(spec["name"], n)
        poll_ms = max(6000, min(16000, timeout * 1000))
        markers_json = json.dumps(list(_browse_for_wall.WALL_MARKERS))
        code = f"""
await page.goto({json.dumps(url)}, {{ waitUntil: 'domcontentloaded', timeout: {nav_timeout} }});
const ready = {json.dumps(ready)};
if (ready) {{
  await page.waitForSelector(ready, {{ timeout: 6000 }}).catch(() => {{}});
}}
const markers = {markers_json};
const deadline = Date.now() + {poll_ms};
let results = [], wall = '', info = {{ url: page.url() || {json.dumps(url)}, title: '' }};
for (let rnd = 0; Date.now() < deadline; rnd++) {{
  const cur = await page.evaluate(() => ({{
    url: location.href,
    title: document.title,
    head: (document.title + ' ' + (document.body?.innerText || '').slice(0, 2000))
  }}));
  info = {{ url: cur.url, title: cur.title }};
  const raw = await page.evaluate({json.dumps(serp_js)});
  let cand = [];
  try {{ cand = typeof raw === 'string' ? JSON.parse(raw) : (Array.isArray(raw) ? raw : []); }} catch {{ cand = []; }}
  if (Array.isArray(cand) && cand.length) {{
    results = cand;
    break;
  }}
  if (!wall) {{
    const low = (cur.head || '').toLowerCase();
    for (const m of markers) {{ if (low.includes(m.toLowerCase())) {{ wall = m; break; }} }}
    if (wall) break;
  }}
  if (ready && rnd >= 3) break;
  await page.waitForTimeout(900);
}}
return {{ url: info.url, title: info.title, results, wall }};
"""
        r = mcp.call("browser_run_code", {"code": code, "timeout_ms": max(20000, timeout * 1000 - 5000)})
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error") or "kaze_search_failed"}
        data = _extract_result_json(r.get("text") or "")
        if not isinstance(data, dict):
            return {"ok": False, "error": f"kaze_bad_payload: {(r.get('text') or '')[:300]}"}
        cur_url = data.get("url") or url
        raw_results = data.get("results") if isinstance(data.get("results"), list) else []
        results = raw_results if _looks_real(raw_results, cur_url) else []
        results = [({**it, "url": decode_redirect_url(it["url"])} if isinstance(it, dict) and it.get("url") else it) for it in results]
        if since or until:
            results = wb.filter_window(results, since, until)
        wall_seen = str(data.get("wall") or "")
        payload: dict[str, Any] = {
            "query": query, "engine": f"kaze_{spec['name']}", "source": "kaze", "runtime": "kaze",
            "url": cur_url, "page_title": data.get("title") or "",
            "results": results, "count": len(results), "fetch_method": "browser", "mode": mode,
        }
        if wall_seen:
            payload["wall"] = wall_seen
        if read and read > 0 and results:
            details = []
            for item in results[:read]:
                u = item.get("url") if isinstance(item, dict) else None
                if not u:
                    continue
                fn = fetch(u, timeout=timeout)
                details.append(fn.get("payload") or {"url": u, "error": fn.get("error") or ""})
            if details:
                payload["details"] = details
                if read == 1:
                    payload["detail"] = details[0]
        return {"ok": True, "payload": payload}
    finally:
        _finish(mcp)
        mcp.close()


def fetch(url: str, *, focus: str | None = None, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    v = safety.validate_browser_url(url, context="kaze_fetch")
    if not v.get("ok"):
        return {"ok": False, "error": v.get("error")}
    url = v["url"]
    mcp, err = _open_mcp(timeout)
    if mcp is None:
        return {"ok": False, "error": err}
    try:
        nav_timeout = max(12000, min(25000, timeout * 1000))
        code = f"""
await page.goto({json.dumps(url)}, {{ waitUntil: 'domcontentloaded', timeout: {nav_timeout} }});
await page.waitForTimeout(800);
const raw = await page.evaluate({json.dumps(build_body_js(60_000))});
const data = typeof raw === 'string' ? JSON.parse(raw) : raw;
const cookie_names = await page.evaluate(() => (document.cookie || '').split(';').map(s => s.split('=')[0].trim()).filter(Boolean));
return {{ url: data?.url || location.href, title: data?.title || document.title || '', content: data?.content || '', cookie_names }};
"""
        r = mcp.call("browser_run_code", {"code": code, "timeout_ms": max(15000, timeout * 1000 - 5000)})
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error") or "kaze_fetch_failed"}
        data = _extract_result_json(r.get("text") or "")
        if not isinstance(data, dict):
            return {"ok": False, "error": f"kaze_bad_fetch_payload: {(r.get('text') or '')[:300]}"}
        body, extra = wb._deliver_body(url, str(data.get("content") or "").strip())
        if focus and (hit := [p for p in body.split("\n\n") if focus.lower() in p.lower()]):
            body = "\n\n".join(hit)
            if len(body) < 200:
                body, extra = wb._deliver_body(url, str(data.get("content") or "").strip())
        cookie_names = data.get("cookie_names") if isinstance(data.get("cookie_names"), list) else []
        return {"ok": True, "payload": {
            "url": data.get("url") or url, "title": data.get("title") or "", "content": body,
            "word_count": len(body.split()), "cookie_names": cookie_names, **extra,
            "fetch_method": "browser", "source": "kaze", "runtime": "kaze",
        }}
    finally:
        _finish(mcp)
        mcp.close()


def api(api_url: str, *, origin: str | None = None, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT, health_probe_url: str = "") -> dict[str, Any]:
    import urllib.parse  # noqa: PLC0415
    p = urllib.parse.urlparse(api_url)
    origin_url = origin or f"{p.scheme}://{p.netloc}"
    v = safety.validate_browser_url(origin_url, context="kaze_api")
    if not v.get("ok"):
        return {"ok": False, "error": v.get("error")}
    origin_url = v["url"]
    mcp, err = _open_mcp(timeout)
    if mcp is None:
        return {"ok": False, "error": err}
    try:
        nav_timeout = max(12000, min(25000, timeout * 1000))
        code = f"""
await page.goto({json.dumps(origin_url)}, {{ waitUntil: 'domcontentloaded', timeout: {nav_timeout} }});
await page.waitForTimeout(600);
const out = await page.evaluate(async ({{ u, probe }}) => {{
  const get = async (x) => {{
    const resp = await fetch(x, {{ credentials: 'include' }});
    const t = await resp.text();
    try {{ return {{ data: JSON.parse(t), type: 'json' }}; }} catch {{ return {{ data: t, type: 'text' }}; }}
  }};
  let data = null, dataType = 'unknown', healthProbe = null;
  try {{ const g = await get(u); data = g.data; dataType = g.type; }}
  catch (e) {{ dataType = 'error'; data = String(e).slice(0, 300); }}
  if (probe && (dataType === 'error' || !data || (Array.isArray(data.items) && !data.items.length))) {{
    try {{ healthProbe = (await get(probe)).data; }} catch (e) {{ healthProbe = String(e).slice(0, 200); }}
  }}
  const cookie_names = (document.cookie || '').split(';').map(s => s.split('=')[0].trim()).filter(Boolean);
  return {{ url: location.href, title: document.title, data, dataType, healthProbe, cookie_names }};
}}, {{ u: {json.dumps(api_url)}, probe: {json.dumps(health_probe_url)} }});
return out;
"""
        r = mcp.call("browser_run_code", {"code": code, "timeout_ms": max(15000, timeout * 1000 - 5000)})
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error") or "kaze_api_failed"}
        raw = _extract_result_json(r.get("text") or "")
        if not isinstance(raw, dict):
            return {"ok": False, "error": f"kaze_bad_api_payload: {(r.get('text') or '')[:300]}"}
        cookie_names = raw.get("cookie_names") if isinstance(raw.get("cookie_names"), list) else []
        return {"ok": True, "payload": {
            "api_url": api_url, "page_url": raw.get("url") or origin_url, "page_title": raw.get("title") or "",
            "data": raw.get("data"), "data_type": raw.get("dataType") or "json",
            "cookie_names": cookie_names, "health_probe": raw.get("healthProbe"),
            "fetch_method": "browser_api", "source": "kaze", "runtime": "kaze",
        }}
    finally:
        _finish(mcp)
        mcp.close()


_AI_EXTRACT_JS = r"""(() => { const root = document.querySelector('[class*="answer"],[class*="markdown"],[class*="prose"],article,main,[role="main"]') || document.body;
const cl = root.cloneNode(true); cl.querySelectorAll('nav,header,footer,aside,script,style,textarea,form').forEach(n => n.remove());
const seen = new Set(), citations = [];
root.querySelectorAll('a[href^="http"]').forEach(a => { if (!seen.has(a.href) && !a.href.includes(location.hostname)) { seen.add(a.href); citations.push({title: (a.innerText || a.title || a.href).trim().slice(0, 160), url: a.href, snippet: ''}); } });
return {url: location.href, title: document.title, answer: (cl.innerText || '').replace(/\n{3,}/g, '\n\n').trim().slice(0, 12000), citations: citations.slice(0, 15)}; })()"""
