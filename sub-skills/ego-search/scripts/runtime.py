#!/usr/bin/env python3
"""双运行时探测：ego lite（ego-browser）与 WebBridge（扩展桥）。"""
from __future__ import annotations
import json, os, shutil, subprocess, urllib.error, urllib.request
from typing import Any, Literal
try: from net_proxy import open_url as _open_url
except ImportError: _open_url = urllib.request.urlopen  # type: ignore[assignment]
RuntimeName = Literal["ego", "webbridge", "none"]
EGO_BIN = os.environ.get("EGO_SEARCH_EGO_BIN", "ego-browser")
WEBBRIDGE_URL = os.environ.get("EGO_SEARCH_WEBBRIDGE_URL", "http://127.0.0.1:10086/command")
WEBBRIDGE_START = os.path.expanduser(os.environ.get("EGO_SEARCH_WEBBRIDGE_START", "~/.kimi-webbridge/bin/kimi-webbridge"))
PROBE_TIMEOUT = float(os.environ.get("EGO_SEARCH_PROBE_TIMEOUT", "3"))
def ego_available(*, version: bool = False) -> dict[str, Any]:
    if not (path := shutil.which(EGO_BIN)): return {"available": False, "bin": EGO_BIN, "path": None, "error": "not_found"}
    if not version: return {"available": True, "bin": EGO_BIN, "path": path, "error": None}
    try:
        proc = subprocess.run([EGO_BIN, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PROBE_TIMEOUT)
        ver = (proc.stdout or proc.stderr or "").strip().splitlines()[:3]; ok = proc.returncode == 0 or bool(ver)
        return {"available": bool(ok), "bin": EGO_BIN, "path": path, "version_lines": ver, "error": None if ok else f"exit_{proc.returncode}"}
    except (OSError, subprocess.TimeoutExpired) as e: return {"available": False, "bin": EGO_BIN, "path": path, "error": str(e)}
def webbridge_available(*, try_start: bool = False) -> dict[str, Any]:
    if try_start and (os.path.isfile(WEBBRIDGE_START) or shutil.which(WEBBRIDGE_START)):
        try: subprocess.run([WEBBRIDGE_START, "start"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        except (OSError, subprocess.TimeoutExpired): pass
    try:
        req = urllib.request.Request(WEBBRIDGE_URL, data=json.dumps({"action": "list_tabs", "args": {}, "session": "ego-search-probe"}, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with _open_url(req, timeout=PROBE_TIMEOUT) as resp: raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw else {}; inner = data.get("data") if isinstance(data.get("data"), dict) else data
        ok = bool(data.get("ok", True)) and not (isinstance(inner, dict) and inner.get("success") is False)
        return {"available": ok, "url": WEBBRIDGE_URL, "error": None if ok else "bridge_error", "sample": {"ok": data.get("ok"), "keys": list(data.keys())[:6]}}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e: return {"available": False, "url": WEBBRIDGE_URL, "error": str(e)}
def detect_runtimes(*, try_start_webbridge: bool = False) -> dict[str, Any]:
    ego, wb = ego_available(version=True) if ego_available.__module__ == __name__ else ego_available(), webbridge_available(try_start=try_start_webbridge)
    preferred: RuntimeName = "ego" if ego.get("available") else ("webbridge" if wb.get("available") else "none")
    hints = ([] if ego.get("available") else ["安装/启用 ego lite 并完成 onboarding，使 ego-browser 在 PATH 上可用（见 sub-skills/ego-search/references/install.md）"]) + ([] if wb.get("available") else [f"安装 WebBridge 扩展并启动本地桥：`{WEBBRIDGE_START} start`（扩展需已连接）"]) + (["任一运行时可用即可做登录态专业搜索；常规 argo 检索与登录态分区隔离，汇总分析阶段再融合"] if preferred != "none" else [])
    return {"ego": ego, "webbridge": wb, "preferred": preferred, "login_search_ready": preferred != "none", "install_hints": hints}
def resolve_runtime(explicit: str | None = None) -> RuntimeName:
    c = (explicit or "auto").lower().strip()
    if c == "ego": return "ego" if ego_available().get("available") else "none"
    if c in ("webbridge", "wb", "extension"): return "webbridge" if webbridge_available(try_start=True).get("available") else "none"
    return "ego" if ego_available().get("available") else ("webbridge" if webbridge_available(try_start=True).get("available") else "none")
