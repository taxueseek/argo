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

from runtime import env_opt  # noqa: E402  双读：ARGO_SEARCH_*（新）> EGO_SEARCH_*（旧回退）
BROWSE_BIN = env_opt("BROWSE_BIN", "browse")
DEFAULT_TIMEOUT = int(env_opt("BROWSE_TIMEOUT", "90"))
GROUP = "argo-search"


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
        # snapshot 等工具输出纯文本 outline（非 JSON），上限要足够装下整段快照
        data = {"raw": out[:100000]}
    if proc.returncode != 0:
        # handoff 等用户超时时 browse 退出码非 0 但 stdout 是合法 {outcome:...}——
        # 这是结构化超时而非失败，须按成功上抛 outcome，否则墙交接永远记 error
        if isinstance(data, dict) and "outcome" in data:
            return {"ok": True, "data": data}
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


# ── CUA 五环原语（方案甲）：观察 / 行动 / 滚动增量 / 截图自证 / 遇墙交还 ──
# 全部走 browse 原生原语驱动真实浏览器；snapshot 返回紧凑 outline（refs 稳定），
# token 远小于整页 DOM，适合 agent 决策循环。
WALL_MARKERS = ("验证一下", "人机验证", "滑动验证", "安全验证", "请先登录", "登录后查看", "登录后即可使用搜索", "登录/注册", "欢迎登录", "用户登录", "扫码登录", "captcha", "verify you are human")
# 验证码类墙优先 handoff（人过验证后 agent 继续）；登录墙若已登录态多半不会出现。


def snapshot(tab: Any, *, within: str | None = None, interactive: bool = False, compact: bool = True,
             find: str | None = None, max_items: int = 200, timeout: int = 30) -> dict[str, Any]:
    """页 outline 快照：标题/地标/可交互元素 + ref，供 agent 决定下一步动作。"""
    args = ["snapshot", "--tab", str(tab)]
    if within:
        args += ["--within", within]
    if interactive:
        args.append("--interactive")
    if not compact:
        args.append("--compact", "false")
    if find:
        args += ["--find", find]
    args += ["--maxItems", str(max(1, min(200, max_items)))]
    r = _cli(args, timeout=timeout)
    if not r.get("ok"):
        return r
    data = r.get("data")
    # browse snapshot 走 CLI 时 stdout 是纯文本 outline，经 _cli 兜底为 {"raw": 全文}
    text = data if isinstance(data, str) else (data.get("snapshot") or data.get("text") or data.get("raw") or "")
    return {"ok": True, "snapshot": text, "tab": tab}


def click(tab: Any, *, ref: str | None = None, selector: str | None = None, force: bool = False, timeout: int = 30) -> dict[str, Any]:
    """点击元素（优先 snapshot ref，其次 CSS/Playwright selector）。返回 clicked/url/是否遇 dialog 或挑战页。"""
    args = ["click", "--tab", str(tab)]
    if ref:
        args += ["--ref", ref]
    elif selector:
        args += ["--selector", selector]
    else:
        return {"ok": False, "error": "click 需要 ref 或 selector"}
    if force:
        args.append("--force")
    r = _cli(args, timeout=timeout)
    if not r.get("ok"):
        return r
    return {"ok": True, "result": r.get("data") or {}}


def fill(tab: Any, *, ref: str | None = None, selector: str | None = None, value: str = "", timeout: int = 30) -> dict[str, Any]:
    """填表单字段（文本/日期/开关选择）。已有 interactive 站点搜索在用；链 DSL 的 fill 步同走此原语。"""
    args = ["fill", "--tab", str(tab)]
    if ref:
        args += ["--ref", ref]
    elif selector:
        args += ["--selector", selector]
    else:
        return {"ok": False, "error": "fill 需要 ref 或 selector"}
    args += ["--value", value]
    r = _cli(args, timeout=timeout)
    if not r.get("ok"):
        return r
    return {"ok": True, "result": r.get("data") or {}}


def scroll(tab: Any, *, ref: str | None = None, selector: str | None = None, delta_y: int = 1200, to: str | None = None, timeout: int = 30) -> dict[str, Any]:
    """增量滚动：返 scrollY/scrollHeight/atBottom，循环据此停（懒加载列表滚动到无新增为止）。"""
    args = ["scroll", "--tab", str(tab)]
    if ref:
        args += ["--ref", ref]
    elif selector:
        args += ["--selector", selector]
    if to:
        args += ["--to", to]
    else:
        args += ["--deltaY", str(delta_y)]
    r = _cli(args, timeout=timeout)
    if not r.get("ok"):
        return r
    return {"ok": True, "result": r.get("data") or {}}


def screenshot(tab: Any, *, path: str | None = None, full_page: bool = False, fmt: str = "jpeg", timeout: int = 60) -> dict[str, Any]:
    """截图自证：落盘返路径（relative 须在 browse 私有根内）；缺省由调用方给绝对路径保证可读。"""
    args = ["screenshot", "--tab", str(tab), "--format", fmt]
    if full_page:
        args.append("--fullPage")
    if path:
        args += ["--path", path]
    r = _cli(args, timeout=timeout)
    if not r.get("ok"):
        return r
    return {"ok": True, "result": r.get("data") or {}}


def handoff(tab: Any, message: str, *, timeout_seconds: int = 600) -> dict[str, Any]:
    """遇墙/登录交还用户：tabs 卡片提示 + 等待用户完成（含点验证/登录）后返回 outcome。"""
    r = _cli(["handoff", "--tab", str(tab), "--message", message, "--timeoutSeconds", str(timeout_seconds)],
             timeout=timeout_seconds + 30)
    if not r.get("ok"):
        return r
    return {"ok": True, "result": r.get("data") or {}}


def _wall_hit(tab: Any, *, snapshot_text: str = "") -> str:
    """人机验证/登录墙检测：snapshot outline 不含正文段落，须与页面标题+正文首段合并检测。

    实测京东登录页 outline 只剩控件，正文「请登录」不在其中，故始终补读页面文本再判。
    """
    text = snapshot_text
    r = _eval(tab, "(document.title + ' ' + (document.body?.innerText || '').slice(0, 2000))", timeout=15)
    if r.get("ok"):
        text = text + " " + str(r.get("value") or "")
    low = text.lower()
    for m in WALL_MARKERS:
        if m.lower() in low:
            return m
    return ""


def run_chain(start_url: str, steps: list[dict[str, Any]], *, session: str = "argo-search",
              timeout: int = DEFAULT_TIMEOUT, keep_tab: bool = False,
              screenshot_path: str | None = None, handoff_timeout: int = 600) -> dict[str, Any]:
    """长程操作链（CUA 核心）：开页 → 逐步执行，遇验证/登录墙自动 handoff 一次后继续。

    步骤 DSL（每步一个 dict）：
      {"op": "snapshot", "find"?: str, "interactive"?: bool, "max_items"?: int}
      {"op": "click", "ref"?: str, "selector"?: str, "force"?: bool}
      {"op": "fill", "ref"?: str, "selector"?: str, "value": str}
      {"op": "scroll_until_stop", "max_rounds"?: int, "delta_y"?: int}   # 懒加载滚到无新增
      {"op": "wait", "ms"?: int, "selector"?: str}
      {"op": "eval", "code": str}
      {"op": "extract"}                                                  # 末态正文提取（复用 fetch JS）
      {"op": "screenshot", "path"?: str, "full_page"?: bool}
      {"op": "handoff", "message"?: str}                               # 显式交还（如付款确认）
    每步留痕进 trace；任一步失败在 trace 标错并提前返回 ok=False（已执行的步数保留），
    撞墙自动 handoff 后在 snapshot 步重试一次，仍墙则以 wall 字段返回（不静默吞）。
    """
    nav = _open_tab(start_url, timeout=timeout)
    if not nav.get("ok"):
        return nav
    tab = nav["tab"]
    trace: list[dict[str, Any]] = []
    try:
        handoff_done = False
        for i, step in enumerate(steps):
            op = (step.get("op") or "").strip()
            t0_op = step
            entry: dict[str, Any] = {"step": i, "op": op}
            try:
                if op == "snapshot":
                    s = snapshot(tab, within=step.get("within"), interactive=bool(step.get("interactive")),
                                 find=step.get("find"), max_items=int(step.get("max_items") or 200), timeout=timeout)
                    entry["snapshot"] = s.get("snapshot") or ""
                    entry["ok_step"] = bool(s.get("ok"))
                    if s.get("error"):
                        entry["error"] = str(s["error"])[:300]
                    # 墙检：snapshot 文本命中验证/登录墙标记时自动交还用户一次
                    wall = _wall_hit(tab, snapshot_text=entry["snapshot"])
                    if wall and not handoff_done:
                        handoff_done = True
                        entry["wall"] = wall
                        h = handoff(tab, f"页面出现「{wall}」需要你处理，完成后点 Continue，agent 将继续。", timeout_seconds=handoff_timeout)
                        entry["handoff"] = (h.get("result") or {}).get("outcome") or ("error" if not h.get("ok") else "unknown")
                        if h.get("ok"):
                            s2 = snapshot(tab, max_items=int(step.get("max_items") or 200), timeout=timeout)
                            entry["snapshot_after_handoff"] = s2.get("snapshot") or ""
                elif op == "click":
                    r = click(tab, ref=step.get("ref"), selector=step.get("selector"), force=bool(step.get("force")), timeout=timeout)
                    entry["ok_step"] = bool(r.get("ok"))
                    entry["result"] = r.get("result") or {}
                    if r.get("error"):
                        entry["error"] = str(r["error"])[:300]
                elif op == "fill":
                    r = fill(tab, ref=step.get("ref"), selector=step.get("selector"), value=str(step.get("value") or ""), timeout=timeout)
                    entry["ok_step"] = bool(r.get("ok"))
                    entry["result"] = r.get("result") or {}
                    if r.get("error"):
                        entry["error"] = str(r["error"])[:300]
                elif op == "scroll_until_stop":
                    max_rounds = int(step.get("max_rounds") or 15)
                    dy = int(step.get("delta_y") or 1200)
                    rounds = 0
                    last_h = -1
                    stalled = 0
                    while rounds < max_rounds:
                        r = scroll(tab, delta_y=dy, timeout=timeout)
                        if not r.get("ok"):
                            entry["error"] = str(r.get("error") or "")[:300]
                            break
                        res = r.get("result") or {}
                        h_now = int(res.get("scrollHeight") or 0)
                        rounds += 1
                        if res.get("atBottom"):
                            break
                        if h_now == last_h:
                            stalled += 1
                            if stalled >= 2:
                                break
                        else:
                            stalled = 0
                        last_h = h_now
                    entry["rounds"] = rounds
                    entry["ok_step"] = "error" not in entry
                elif op == "wait":
                    ms = int(step.get("ms") or 1000)
                    sel = step.get("selector") or ""
                    if sel:
                        _wait_selector(tab, sel, ms)
                    else:
                        _cli(["wait_for", "--tab", str(tab), "--ms", str(ms)], timeout=ms // 1000 + 10)
                    entry["ok_step"] = True
                elif op == "eval":
                    r = _eval(tab, str(step.get("code") or ""), timeout=timeout)
                    entry["ok_step"] = bool(r.get("ok"))
                    entry["value"] = r.get("value")
                    if r.get("error"):
                        entry["error"] = str(r["error"])[:300]
                elif op == "extract":
                    ev = _eval(tab, build_body_js(60_000), timeout=timeout)
                    if ev.get("ok"):
                        data = ev.get("value") if isinstance(ev.get("value"), dict) else {}
                        body, extra = wb._deliver_body(start_url, (data.get("content") or "").strip())
                        entry["extract"] = {"title": data.get("title") or "", "content": body, **extra}
                        entry["ok_step"] = True
                    else:
                        entry["ok_step"] = False
                        entry["error"] = str(ev.get("error") or "")[:300]
                elif op == "screenshot":
                    pth = step.get("path") or screenshot_path
                    r = screenshot(tab, path=pth, full_page=bool(step.get("full_page")), timeout=timeout)
                    entry["ok_step"] = bool(r.get("ok"))
                    entry["result"] = r.get("result") or {}
                    if r.get("error"):
                        entry["error"] = str(r["error"])[:300]
                elif op == "handoff":
                    h = handoff(tab, str(step.get("message") or "请确认当前页面操作后点 Continue。"), timeout_seconds=int(step.get("timeout_seconds") or handoff_timeout))
                    entry["ok_step"] = bool(h.get("ok"))
                    entry["result"] = h.get("result") or {}
                    if h.get("error"):
                        entry["error"] = str(h["error"])[:300]
                else:
                    entry["ok_step"] = False
                    entry["error"] = f"未知 op: {op}"
            except Exception as exc:  # noqa: BLE001
                entry["ok_step"] = False
                entry["error"] = str(exc)[:300]
            trace.append(entry)
            if not entry.get("ok_step"):
                info = _page_info(tab)
                return {"ok": False, "error": entry.get("error") or f"步骤 {i} ({op}) 失败", "trace": trace,
                        "url": info.get("url") or start_url, "title": info.get("title") or "", "tab": tab}
            _ = t0_op
        info = _page_info(tab)
        wall = _wall_hit(tab)
        payload: dict[str, Any] = {"url": info.get("url") or start_url, "title": info.get("title") or "",
                                   "trace": trace, "steps_done": len(trace), "source": "browse", "runtime": "browse",
                                   "fetch_method": "browser_chain"}
        if wall:
            payload["wall"] = wall
        # 末步自动补一次 extract（链尾未显式 extract 时），让结果含正文而非只有 trace
        if steps and (steps[-1].get("op") != "extract"):
            ev = _eval(tab, build_body_js(60_000), timeout=timeout)
            if ev.get("ok") and isinstance(ev.get("value"), dict):
                data = ev["value"]
                body, extra = wb._deliver_body(start_url, (data.get("content") or "").strip())
                payload["content"] = body
                payload.update(extra)
        return {"ok": True, "payload": payload}
    finally:
        if not keep_tab:
            _close_tab(tab)


def search(query: str, *, engine: str = "bing", n: int = 8, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT,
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
            # 通用假结果判据：SPA 先渲染导航页签（当前搜索页同 host+path，加 type= 等参数，
            # 如知乎综合/用户/论文、豆瓣「全部」），结果卡随后到。原 zhihu 专属的 type=+search
            # 硬编码只覆盖一家；现按「同 host+path 链接占比过半即假」适用于所有平台，
            # 与 serp_spec 回退路径的同名过滤（JS 侧）互为镜像。
            if not rs:
                return False
            real = [x for x in rs if isinstance(x, dict) and x.get("url")]
            if not real:
                return False
            cur = _page_info(tab)
            cur_host, cur_path = "", ""
            try:
                from urllib.parse import urlparse  # noqa: PLC0415
                p = urlparse(cur.get("url") or "")
                cur_host, cur_path = p.netloc, p.path
            except Exception:
                pass
            def _nav_like(u: str) -> bool:
                if not cur_host or not cur_path:
                    return False
                try:
                    from urllib.parse import urlparse  # noqa: PLC0415
                    p = urlparse(u)
                    return p.netloc == cur_host and p.path == cur_path
                except Exception:
                    return False
            nav_n = sum(1 for x in real if _nav_like(str(x.get("url") or "")))
            return nav_n * 2 < len(real)  # 过半导航链接即假结果，继续等渲染
        # 撞墙早期失败：页面是验证/登录墙时结果永远等不到，首屏即检墙、轮询再复检，
        # 不再等满 10 轮（约 17 秒）才报错。墙标记标注到 payload，让上层知道是登录态问题而非「无结果」。
        wall_seen = _wall_hit(tab) if not results else ""
        if not _looks_real(results) and not wall_seen:
            for rnd in range(10):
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
                # 墙检须每轮都做：雪球这类慢站首轮正文未渲染、登录文案后至，
                # 只在首轮检会漏检并继续等满回路。命中即停，不再耗满剩余轮次。
                if not wall_seen:
                    wall_seen = _wall_hit(tab)
                    if wall_seen:
                        break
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
        if wall_seen:
            payload["wall"] = wall_seen  # 撞验证/登录墙：上层据此走 handoff 或提示登录，而非误判「无结果」
        if details:
            payload["details"] = details
            if read == 1:
                payload["detail"] = details[0]
        return {"ok": True, "payload": payload}
    finally:
        _close_tab(tab)


def fetch(url: str, *, focus: str | None = None, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT, _keep_tab: bool = False) -> dict[str, Any]:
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


def api(api_url: str, *, origin: str | None = None, session: str = "argo-search", timeout: int = DEFAULT_TIMEOUT, health_probe_url: str = "") -> dict[str, Any]:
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
                # 雪球等站同源 fetch 会 TypeError(Failed to fetch)（疑似 CSP/网络层拦截），
                # 放宽到 XHR 重试一次；仍失败才记 error，走原有 health_probe 兜底
                "if (dataType === 'error') { try { const x = await new Promise((res, rej) => { const xhr = new XMLHttpRequest(); xhr.open('GET', u, true); xhr.withCredentials = true; xhr.onload = () => { try { res(JSON.parse(xhr.responseText)); } catch { res(xhr.responseText); } }; xhr.onerror = () => rej(new Error('xhr_error')); xhr.send(); }); data = x; dataType = (typeof x === 'object' ? 'json' : 'text'); } catch (e2) { data = String(e2).slice(0, 300); } }"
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
