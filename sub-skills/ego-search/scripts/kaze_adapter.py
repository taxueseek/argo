#!/usr/bin/env python3
"""Kaze 适配：登录态 search / fetch / api（Kaze 浏览器内置 BrowserMCP，Electron 后端）。

驱动层经 Kaze 自带的 bridge.mjs（stdio ⇄ unix socket 的 MCP 代理） speaking MCP：
open_tab → js(browser.tabs.get + tab.evaluate 字符串脚本) → close_tab / session_finish。
提取逻辑与 Browse/Ego/WebBridge 共用 serp_spec 的页面 JS，只换运行时驱动层。
实测要点（2026-12-19 同题对照）：evaluate 须传字符串（传函数在 Node 侧求值会报
document is not defined）；tab.read() 返回对象需取 .text；内置站点适配器
（bilibili 等 7 站）走 site_run 返回结构化行，本适配不依赖它（覆盖面以 serp_spec 为准）。
"""
from __future__ import annotations
import json, os, re, subprocess, sys, time
from pathlib import Path
from typing import Any
for _p in (Path(__file__).resolve().parents[3] / "scripts", Path(__file__).resolve().parent):
    if str(_p) not in sys.path: sys.path.insert(0, str(_p))
import safety  # noqa: E402
import webbridge_adapter as wb  # noqa: E402
from serp_spec import READY_SELECTORS, build_body_js, build_serp_js, decode_redirect_url, resolve_target  # noqa: E402
from runtime import env_opt  # noqa: E402  双读：ARGO_SEARCH_*（新）> EGO_SEARCH_*（旧回退）
import browse_adapter as _browse_for_wall  # noqa: E402  复用墙检与 _looks_real 判据（不另造一套）

KAZE_BRIDGE = env_opt("KAZE_BRIDGE", "~/Library/Application Support/Kite/browsermcp/bridge.mjs")
KAZE_APP = env_opt("KAZE_APP", "/Applications/Kaze.app")
KAZE_NODE = env_opt("KAZE_NODE", "node")
DEFAULT_TIMEOUT = int(env_opt("KAZE_TIMEOUT", "90"))
_PROTOCOL = "2024-11-05"


def _bridge_path() -> str:
    return os.path.expanduser(KAZE_BRIDGE)


def _node_bin() -> str:
    import shutil
    return shutil.which(KAZE_NODE) or (
        "/Applications/Kaze.app/Contents/Frameworks/Kaze Helper.app/Contents/MacOS/Kaze Helper"
        if os.path.exists("/Applications/Kaze.app/Contents/Frameworks/Kaze Helper.app/Contents/MacOS/Kaze Helper") else "node")


def available() -> dict[str, Any]:
    """探测 Kaze 是否可用：bridge 存在且 MCP doctor 通（不拉起浏览器做重活）。

    doctor 经 bridge 转发：Kaze 未运行时 bridge 会尝试 open 拉起（见 bridge.mjs start），
    故只有“应用与 bridge 都在”才算可用；探针超时即判不可用，绝不无限等待。
    """
    bp = _bridge_path()
    if not os.path.isfile(bp):
        return {"available": False, "bin": KAZE_BRIDGE, "path": None, "error": "bridge_not_found",
                "install_hint": f"Kaze 浏览器未安装或 bridge 不在 {bp}（可设 ARGO_SEARCH_KAZE_BRIDGE 覆盖）"}
    if not os.path.isdir(KAZE_APP):
        return {"available": False, "bin": KAZE_BRIDGE, "path": bp, "error": "app_not_found"}
    try:
        mcp = _MCP(timeout=12)
    except Exception as e:  # noqa: BLE001
        return {"available": False, "bin": KAZE_BRIDGE, "path": bp, "error": str(e)[:200]}
    try:
        doc = mcp.call("doctor", {})
        data = _parse_jsonish(doc.get("text") or "")
        connected = isinstance(data, dict) and data.get("ok") is True and (data.get("browser") or {}).get("connected") is True
        return {"available": bool(connected), "bin": KAZE_BRIDGE, "path": bp,
                "version": None, "browsers": [{"id": "kaze", "name": "Kaze"}] if connected else [],
                "error": None if connected else "browser_not_connected",
                "sites": data.get("sites") if isinstance(data, dict) else None,
                "commands": data.get("commands") if isinstance(data, dict) else None}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "bin": KAZE_BRIDGE, "path": bp, "error": str(e)[:200]}
    finally:
        mcp.close()


def _parse_jsonish(val: Any) -> Any:
    return wb._parse_jsonish(val)


def _js_value(text: str) -> Any:
    """Kaze js 工具返回：首行 {"ok":true,"value":null}，其后为 REPL 结果表达式文本。

    evaluate 结果分两种落盘形态，须都认：对象经 JSON.stringify 落成 {...} 行；
    字符串（如 serp 提取返回 JSON 文本）被外层 JSON.stringify 包成带引号转义行
    （"[\\"...\\" ]"），须先解外层引号再交 _parse_jsonish 解内层。取最后一个可解析行。
    """
    if not text:
        return None
    best = None
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith(("{", "[", '"')):
            continue
        try:
            v = json.loads(s)
        except Exception:
            continue
        if isinstance(v, dict) and v.get("ok") is True and "value" in v and v.get("value") is None:
            continue  # 状态行，非结果
        if isinstance(v, str) and not (v.lstrip().startswith(("{", "[")) or v.strip()):
            continue
        best = v
    return best


class _MCP:
    """单会话 Kaze MCP 客户端（bridge.mjs stdio 子进程）。并发由上层槽位控制。"""

    def __init__(self, timeout: int = DEFAULT_TIMEOUT):
        self._timeout = timeout
        self._id = 0
        self._buf = b""
        env = dict(os.environ)
        if KAZE_APP:
            env.setdefault("KAZE_APP", os.path.expanduser(KAZE_APP))
        # 二进制管道 + 自管字节缓冲：select 守门需要能自证“已读未消费”的字节，
        # 不能与 Python 文本缓冲混用（数据进文本缓冲后 select 恒报无数据 -> 假死等满超时，实测踩过）。
        self.p = subprocess.Popen([_node_bin(), _bridge_path()], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, bufsize=0, env=env)
        self.request("initialize", {"protocolVersion": _PROTOCOL, "capabilities": {},
                                     "clientInfo": {"name": "argo-ego-search", "version": "2.1.0"}})
        self.notify("notifications/initialized", {})

    def _send(self, obj: dict[str, Any]) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        self.p.stdin.flush()

    def _readline(self, deadline: float) -> str:
        """取一行（自管缓冲 + select 守门）：缓冲已有整行直接切分；读到 EOF 返回空串；超时抛错。"""
        import select as _select  # noqa: PLC0415
        while b"\n" not in self._buf:
            if self.p.poll() is not None and not _select.select([self.p.stdout], [], [], 0)[0]:
                break
            if time.time() > deadline:
                try:
                    self.p.kill()
                except Exception:
                    pass
                raise RuntimeError("kaze bridge timeout")
            if not _select.select([self.p.stdout], [], [], 2.0)[0]:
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
        deadline = time.time() + max(8.0, timeout_s if timeout_s is not None else min(25.0, float(self._timeout)))
        while True:
            try:
                line = self._readline(deadline)
            except RuntimeError:
                raise RuntimeError(f"kaze bridge timeout (id={want_id})")
            if not line.strip():
                if self._buf:
                    continue
                err = ""
                try:
                    err = (self.p.stderr.read(2000) or b"").decode("utf-8", errors="replace") if self.p.stderr else ""
                except Exception:
                    pass
                raise RuntimeError(f"kaze bridge EOF (id={want_id}): {err[:500]}")
            s = line.strip()
            try:
                msg = json.loads(s)
            except Exception:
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
        # open_tab 冷启动需等 Kaze 窗口/会话就绪，给足时间；session_finish 是收尾清理，快速失败即可（不拖降级链）。
        cap = 25.0 if name == "open_tab" else (8.0 if name in ("session_finish", "close_tab", "doctor") else float(min(30, max(12, self._timeout))))
        r = self.request("tools/call", {"name": name, "arguments": args or {}}, timeout_s=cap)
        if r.get("error"):
            return {"ok": False, "error": str(r["error"])[:500], "text": ""}
        res = r.get("result") or {}
        texts = [c.get("text", "") for c in (res.get("content") or []) if isinstance(c, dict)]
        return {"ok": not res.get("isError"), "error": None if not res.get("isError") else ("\n".join(texts)[:500]),
                "text": "\n".join(texts)}

    def close(self) -> None:
        try:
            if self.p.stdin:
                self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()


def _open(mcp: _MCP, url: str) -> dict[str, Any]:
    v = safety.validate_browser_url(url, context="kaze_open")
    if not v.get("ok"):
        return {"ok": False, "error": v.get("error")}
    r = mcp.call("open_tab", {"url": v["url"]})
    if not r["ok"]:
        return {"ok": False, "error": r.get("error") or "open_tab_failed"}
    data = _parse_jsonish(r["text"])
    tab_id = data.get("tabId") if isinstance(data, dict) else None
    if not tab_id and isinstance(data, dict):
        m = re.search(r'"tabId"\s*:\s*"([^"]+)"', json.dumps(data))
        tab_id = m.group(1) if m else None
    if not tab_id:
        return {"ok": False, "error": f"open_tab 未返回 tabId: {str(data)[:300]}"}
    return {"ok": True, "tab": tab_id}


def _eval(mcp: _MCP, tab_id: str, page_js: str, *, timeout_ms: int = 60000) -> dict[str, Any]:
    """在页内求值：tab.evaluate(字符串脚本)；结果经 JSON.stringify 回传，取最后一行 JSON。"""
    code = (
        f"const __ka_t = await browser.tabs.get({json.dumps(tab_id)});\n"
        f"const __ka_r = await __ka_t.evaluate({json.dumps(page_js)});\n"
        "nodeRepl.write(JSON.stringify(__ka_r));"
    )
    r = mcp.call("js", {"code": code, "timeoutMs": int(timeout_ms)})
    if not r["ok"]:
        return {"ok": False, "error": r.get("error") or "js_failed", "value": None}
    val = _js_value(r["text"] or "")
    if isinstance(val, dict) and val.get("ok") is False and "error" in val:
        return {"ok": False, "error": str(val["error"])[:500], "value": None}
    return {"ok": True, "value": _parse_jsonish(val) if isinstance(val, str) else val}


def _page_info(mcp: _MCP, tab_id: str) -> dict[str, str]:
    r = _eval(mcp, tab_id, "({url: location.href, title: document.title})", timeout_ms=15000)
    v = r.get("value") if isinstance(r.get("value"), dict) else {}
    return {"url": v.get("url") or "", "title": v.get("title") or ""}


def _close(mcp: _MCP, tab_id: str) -> None:
    try:
        mcp.call("close_tab", {"tabId": tab_id})
    except Exception:
        pass


def _wall_hit(mcp: _MCP, tab_id: str) -> str:
    """墙检：与 browse_adapter._wall_hit 同标记表，但走 Kaze evaluate 读首段正文。"""
    r = _eval(mcp, tab_id, "(document.title + ' ' + (document.body?.innerText || '').slice(0, 2000))", timeout_ms=15000)
    text = str(r.get("value") or "") if r.get("ok") else ""
    low = text.lower()
    for m in _browse_for_wall.WALL_MARKERS:
        if m.lower() in low:
            return m
    return ""


def _looks_real(results: list, cur_url: str) -> bool:
    # browse_adapter._looks_real 是 search() 内嵌闭包无法直调；此处同判据自洽实现（同 host+path 过半即假）。
    if not results:
        return False
    from urllib.parse import urlparse  # noqa: PLC0415
    try:
        p = urlparse(cur_url or "")
        cur_host, cur_path = p.netloc, p.path
    except Exception:
        return True
    real = [x for x in results if isinstance(x, dict) and x.get("url")]
    if not real or not cur_host or not cur_path:
        return bool(real)
    def _nav(u: str) -> bool:
        try:
            q = urlparse(u)
            return q.netloc == cur_host and q.path == cur_path
        except Exception:
            return False
    nav_n = sum(1 for x in real if _nav(str(x.get("url") or "")))
    return nav_n * 2 < len(real)


def search(query: str, *, engine: str = "bing", n: int = 8, session: str = "ego-search", timeout: int = DEFAULT_TIMEOUT,
           since: str | None = None, until: str | None = None, read: int = 0) -> dict[str, Any]:
    spec = resolve_target(engine, query)
    url = spec["url"]
    if tp := wb.time_url_params(spec["name"], since, until):
        url += ("&" if "?" in url else "?") + "&".join(f"{k}={v}" for k, v in tp.items())
    mode = spec.get("mode", "serp")
    try:
        mcp = _MCP(timeout=timeout)
    except Exception as e:  # noqa: BLE001  桥断开/未拉起：结构化失败，降级链继续往下走
        return {"ok": False, "error": f"kaze_unavailable: {e}"[:500]}
    try:
        nav = _open(mcp, url)
        if not nav.get("ok"):
            return nav
        tab_id = nav["tab"]
        try:
            if mode == "ai":
                ev = _eval(mcp, tab_id, _AI_EXTRACT_JS, timeout_ms=max(15000, timeout * 1000 - 5000))
                if not ev.get("ok"):
                    return ev
                data = ev.get("value") if isinstance(ev.get("value"), dict) else {}
                citations = data.get("citations") or []
                return {"ok": True, "payload": {"query": query, "engine": f"kaze_{spec['name']}", "source": "kaze",
                                                 "runtime": "kaze", "url": data.get("url") or url,
                                                 "page_title": data.get("title") or "", "answer": data.get("answer") or "",
                                                 "citations": citations, "results": citations, "count": len(citations),
                                                 "fetch_method": "browser", "mode": "ai"}}
            # SPA 就绪等待：轮询 evaluate（与 browse 通道同构）。上限对齐 browse 的 10 轮回路（约 17 秒）：
            # 登录墙首屏即检（见轮询内墙检），真空结果无须等满 45 秒——实测未登录知乎轮询 45 秒纯浪费。
            ready = READY_SELECTORS.get(spec["name"], "") or ""
            results: list = []
            wall_seen = ""
            t_end = time.time() + max(8, min(timeout, 20))
            rnd = 0
            while time.time() < t_end:
                ev = _eval(mcp, tab_id, build_serp_js(spec["name"], n), timeout_ms=20000)
                if not ev.get("ok"):
                    if rnd == 0:
                        return ev
                    break
                v = ev.get("value")
                cand = v if isinstance(v, list) else (_parse_jsonish(v) if isinstance(v, str) else [])
                info = _page_info(mcp, tab_id)
                if _looks_real(cand, info.get("url") or url):
                    results = cand
                    break
                if cand and not results:
                    results = cand
                if not wall_seen:
                    wall_seen = _wall_hit(mcp, tab_id)
                    if wall_seen:
                        break
                if ready and rnd >= 2:
                    # ready 选择器已出现且两轮后仍无真结果：多半真空，提前收（与 browse 的 10 轮回路等价收敛）
                    chk = _eval(mcp, tab_id, f"!!document.querySelector({json.dumps(ready)})", timeout_ms=8000)
                    if chk.get("value") is True and rnd >= 4:
                        break
                time.sleep(1.2)
                rnd += 1
            info = _page_info(mcp, tab_id)
            results = [({**r, "url": decode_redirect_url(r["url"])} if isinstance(r, dict) and r.get("url") else r) for r in results]
            if since or until:
                results = wb.filter_window(results, since, until)
            payload: dict[str, Any] = {"query": query, "engine": f"kaze_{spec['name']}", "source": "kaze", "runtime": "kaze",
                                       "url": info.get("url") or url, "page_title": info.get("title") or "",
                                       "results": results, "count": len(results), "fetch_method": "browser", "mode": mode}
            if wall_seen:
                payload["wall"] = wall_seen
            # read>0：逐条 fetch 详情（复用本适配 fetch，详情页由外层统一回收由 _close 负责）
            if read and read > 0 and results:
                details = []
                for r in results[:read]:
                    u = r.get("url") if isinstance(r, dict) else None
                    if not u:
                        continue
                    try:
                        fn = fetch(u, timeout=timeout)
                        details.append(fn.get("payload") or {"url": u, "error": fn.get("error") or ""})
                    except Exception as exc:  # noqa: BLE001
                        details.append({"url": u, "error": str(exc)[:200], "content": ""})
                if details:
                    payload["details"] = details
                    if read == 1:
                        payload["detail"] = details[0]
            return {"ok": True, "payload": payload}
        finally:
            _close(mcp, tab_id)
    finally:
        try:
            mcp.call("session_finish", {"keep": []})
        except Exception:
            pass
        mcp.close()


def fetch(url: str, *, focus: str | None = None, session: str = "ego-search", timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    try:
        mcp = _MCP(timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"kaze_unavailable: {e}"[:500]}
    try:
        nav = _open(mcp, url)
        if not nav.get("ok"):
            return nav
        tab_id = nav["tab"]
        try:
            ev = _eval(mcp, tab_id, build_body_js(60_000), timeout_ms=max(15000, timeout * 1000 - 5000))
            if not ev.get("ok"):
                return ev
            data = ev.get("value") if isinstance(ev.get("value"), dict) else {"title": "", "content": str(ev.get("value") or ""), "url": url}
            body, extra = wb._deliver_body(url, (data.get("content") or "").strip())
            if focus and (hit := [p for p in body.split("\n\n") if focus.lower() in p.lower()]):
                body = "\n\n".join(hit)
                if len(body) < 200:
                    body, extra = wb._deliver_body(url, (data.get("content") or "").strip())
            cookies_ev = _eval(mcp, tab_id, "(document.cookie||'').split(';').map(s=>s.split('=')[0].trim()).filter(Boolean)", timeout_ms=15000)
            cookie_names = cookies_ev.get("value") if isinstance(cookies_ev.get("value"), list) else []
            return {"ok": True, "payload": {"url": data.get("url") or url, "title": data.get("title") or "", "content": body,
                                            "word_count": len(body.split()), "cookie_names": cookie_names, **extra,
                                            "fetch_method": "browser", "source": "kaze", "runtime": "kaze"}}
        finally:
            _close(mcp, tab_id)
    finally:
        try:
            mcp.call("session_finish", {"keep": []})
        except Exception:
            pass
        mcp.close()


def api(api_url: str, *, origin: str | None = None, session: str = "ego-search", timeout: int = DEFAULT_TIMEOUT, health_probe_url: str = "") -> dict[str, Any]:
    p_owner = origin or ""
    import urllib.parse  # noqa: PLC0415
    p = urllib.parse.urlparse(api_url)
    origin = p_owner or f"{p.scheme}://{p.netloc}"
    try:
        mcp = _MCP(timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"kaze_unavailable: {e}"[:500]}
    try:
        nav = _open(mcp, origin)
        if not nav.get("ok"):
            return nav
        tab_id = nav["tab"]
        try:
            code = ("await (async (u, probe) => {"
                    "const get = async (x) => { const resp = await fetch(x, {credentials:'include'}); const t = await resp.text();"
                    " try { return {data: JSON.parse(t), type:'json'}; } catch { return {data: t, type:'text'}; } };"
                    "let data = null, dataType = 'unknown', healthProbe = null;"
                    "try { const g = await get(u); data = g.data; dataType = g.type; }"
                    "catch (e) { dataType = 'error'; data = String(e).slice(0, 300); }"
                    "if (dataType === 'error') { try { const x = await new Promise((res, rej) => { const xhr = new XMLHttpRequest(); xhr.open('GET', u, true); xhr.withCredentials = true; xhr.onload = () => { try { res(JSON.parse(xhr.responseText)); } catch { res(xhr.responseText); } }; xhr.onerror = () => rej(new Error('xhr_error')); xhr.send(); }); data = x; dataType = (typeof x === 'object' ? 'json' : 'text'); } catch (e2) { data = String(e2).slice(0, 300); } }"
                    "if (probe && (dataType === 'error' || !data || (Array.isArray(data.items) && !data.items.length))) {"
                    " try { healthProbe = (await get(probe)).data; } catch (e) { healthProbe = String(e).slice(0, 200); } }"
                    "return {url: location.href, title: document.title, data, dataType, healthProbe};"
                    f"}})({json.dumps(api_url)}, {json.dumps(health_probe_url)})")
            r = _eval(mcp, tab_id, code, timeout_ms=max(15000, timeout * 1000 - 5000))
            if not r.get("ok"):
                return r
            raw = r.get("value") if isinstance(r.get("value"), dict) else {}
            cookies_ev = _eval(mcp, tab_id, "(document.cookie||'').split(';').map(s=>s.split('=')[0].trim()).filter(Boolean)", timeout_ms=15000)
            cookie_names = cookies_ev.get("value") if isinstance(cookies_ev.get("value"), list) else []
            return {"ok": True, "payload": {"api_url": api_url, "page_url": raw.get("url") or origin, "page_title": raw.get("title") or "",
                                            "data": raw.get("data"), "data_type": raw.get("dataType") or "json",
                                            "cookie_names": cookie_names, "health_probe": raw.get("healthProbe"),
                                            "fetch_method": "browser_api", "source": "kaze", "runtime": "kaze"}}
        finally:
            _close(mcp, tab_id)
    finally:
        try:
            mcp.call("session_finish", {"keep": []})
        except Exception:
            pass
        mcp.close()


_AI_EXTRACT_JS = r"""(() => { const root = document.querySelector('[class*="answer"],[class*="markdown"],[class*="prose"],article,main,[role="main"]') || document.body;
const cl = root.cloneNode(true); cl.querySelectorAll('nav,header,footer,aside,script,style,textarea,form').forEach(n => n.remove());
const seen = new Set(), citations = [];
root.querySelectorAll('a[href^="http"]').forEach(a => { if (!seen.has(a.href) && !a.href.includes(location.hostname)) { seen.add(a.href); citations.push({title: (a.innerText || a.title || a.href).trim().slice(0, 160), url: a.href, snippet: ''}); } });
return {url: location.href, title: document.title, answer: (cl.innerText || '').replace(/\n{3,}/g, '\n\n').trim().slice(0, 12000), citations: citations.slice(0, 15)}; })()"""
