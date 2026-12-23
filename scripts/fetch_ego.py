#!/usr/bin/env python3
"""fetch_ego.py — fetch 浏览器档 ego 后端（ARGO_FETCH_BROWSER=ego 时启用）。

借 ego-browser 的任务空间取正文：goto（常规路径显式加长超时，实测默认 15s 对慢页脆弱；
上层预算链传入 <15s 紧预算时紧贴剩余预算）+ evaluate 取 title/正文/最终 URL，
归一为 browser_fetch 同构结果。
只读抓取：不 fill/click、不登录、不截图落盘；任务空间经 try/finally finish 关闭。
不可用时诚实失败（fetch_method=ego + error），由上层降级链继续，不冒充正文。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid

import engine_states


def _fail(url: str, error: str) -> dict:
    return {"url": url, "content": "", "html": "", "title": "", "length": 0,
            "success": False, "error": error, "fetch_method": engine_states.FETCH_EGO}


def ego_enabled() -> bool:
    """ARGO_FETCH_BROWSER=ego 且本机有 ego-browser 时启用。"""
    if os.environ.get("ARGO_FETCH_BROWSER", "").strip().lower() != "ego":
        return False
    return shutil.which("ego-browser") is not None


def _ego_script(url: str, timeout_ms: int, space_name: str) -> str:
    """ego nodejs 脚本：单页只读提取。URL/空间名只经 JSON 字面量注入，禁拼接；finally 收尾。"""
    return (
        "const task = await createTaskSpace(" + json.dumps(space_name) + ");\n"
        "try {\n"
        "const page = task.page('p1');\n"
        "await page.goto(" + json.dumps(url) + ", { timeout: " + str(int(timeout_ms)) + " });\n"
        "const out = await page.evaluate(() => ({\n"
        "  title: document.title || '',\n"
        "  url: location.href,\n"
        "  text: (document.body && document.body.innerText) || '',\n"
        "  html: document.documentElement ? document.documentElement.outerHTML : ''\n"
        "}));\n"
        "console.log(JSON.stringify(out));\n"
        "} finally {\n"
        "try { await task.finish({ keep: [] }); } catch (e) {}\n"
        "}\n"
    )


def _ego_timeouts_s(timeout: float | None) -> tuple[float, float]:
    """返回 (goto 超时秒, 子进程总超时秒)。

    上游 fetch_v3 降级链把剩余预算夹到 [1, 15] 秒传入 timeout：小于 15s 视为紧预算，
    goto 取 max(timeout, 2s)，收尾预算取 min(10s, max(3s, 0.5*goto))，不再被 30s 下限穿透。
    其余常规调用（含 browser_fetch 默认 15s、ego_fetch 默认 30s）保持 goto=max(t,30s)+20s 收尾。
    """
    t = float(timeout if timeout is not None else 30.0)
    if 0 < t < 15.0:
        goto_s = max(t, 2.0)
        return goto_s, goto_s + min(10.0, max(3.0, goto_s * 0.5))
    goto_s = max(t, 30.0)
    return goto_s, goto_s + 20.0


def _parse_ego_output(stdout: str) -> dict | None:
    """从 ego stdout 抽第一条 JSON 对象行（尾行为任务空间状态行，须跳过）。"""
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict) and ("text" in obj or "title" in obj or "url" in obj):
            return obj
    return None


def ego_fetch(url: str, max_chars: int = 8000, timeout: float = 30.0, actions: list[dict] | None = None) -> dict:
    """ego 只读抓取一跳；actions 非空时诚实拒绝（只读后端不执行交互）。

    超时口径：常规调用（timeout >= 15s 或默认）goto 超时 = max(timeout, 30s)（实测 ego
    默认 15s 对 HN 类慢页超时，须显式加长），子进程总超时 = goto 超时 + 20s 收尾；
    上层预算链传入 <15s 紧预算时紧贴预算（goto=max(t,2s)，收尾 +3~10s），不穿透降级链总预算。
    """
    if actions:
        return _fail(url, "ego 只读后端不支持 actions 交互（需交互请用默认 CDP 后端）")
    exe = shutil.which("ego-browser")
    if exe is None:
        return _fail(url, "ego-browser 未安装或不在 PATH")
    goto_s, proc_timeout = _ego_timeouts_s(timeout)
    goto_ms = int(goto_s * 1000)
    space = "argo-fetch-" + uuid.uuid4().hex[:8]
    script = _ego_script(url, goto_ms, space)
    try:
        proc = subprocess.run(
            [exe, "nodejs", "-e", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=proc_timeout,
        )
    except subprocess.TimeoutExpired:
        return _fail(url, f"ego 子进程超时（{proc_timeout:.0f}s）：goto 未在预算内完成")
    except Exception as exc:  # noqa: BLE001 — 诚实失败由上层降级，不反噬抓取链
        return _fail(url, f"ego 启动失败：{type(exc).__name__}: {str(exc)[:120]}")
    # ego 的 console.log 在本机版落 stderr（实测 -e 模式 stdout 为空、JSON 在 stderr 首行）；
    # 顺序合并解析，两路都试，真实结果行优先于任务空间状态尾行。
    obj = _parse_ego_output(proc.stdout or "") or _parse_ego_output(proc.stderr or "")
    if obj is None:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1][:160] if (proc.stderr or proc.stdout) else ""
        return _fail(url, f"ego 无有效输出（exit={proc.returncode}）：{tail}")
    text = str(obj.get("text") or "")
    html = str(obj.get("html") or "")
    title = str(obj.get("title") or "")
    final_url = str(obj.get("url") or url)
    if not text.strip():
        return {"url": final_url, "content": "", "html": html[:2000], "title": title,
                "length": 0, "full_length": 0, "truncated": False, "success": False,
                "error": "empty content", "fetch_method": engine_states.FETCH_EGO}
    from fulltext_store import slice_text
    delivered = slice_text(text, max_chars)
    html_limit = (max_chars * 2) if (max_chars and max_chars > 0) else 0
    return {"url": final_url, "content": delivered,
            "html": slice_text(html, html_limit) if html_limit else "",
            "title": title, "length": len(delivered), "full_length": len(text),
            "truncated": len(text) > len(delivered), "success": True, "error": None,
            "fetch_method": engine_states.FETCH_EGO}
