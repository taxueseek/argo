#!/usr/bin/env python3
"""双运行时探测：ego lite（ego-browser）与 WebBridge（扩展桥）。"""
from __future__ import annotations
import json, os, shutil, subprocess, urllib.error, urllib.request
from typing import Any, Literal
try: from net_proxy import open_url as _open_url
except ImportError: _open_url = urllib.request.urlopen  # type: ignore[assignment]
RuntimeName = Literal["ego", "browse", "webbridge", "kaze", "none"]

# 环境变量双读（2026-12-19 更名统一 argo-search）：ARGO_SEARCH_*（主名）> EGO_SEARCH_*（旧回退，保留一个大版本）。
# 空字符串视为未设置（与 pacing 现有口径一致）。
def env_opt(name: str, default: str = "") -> str:
    """读 ARGO_SEARCH_<name>（主名）> EGO_SEARCH_<name>（旧名回退）> default。"""
    for prefix in ("ARGO_SEARCH_", "EGO_SEARCH_"):
        v = os.environ.get(prefix + name, "")
        if v.strip():
            return v
    return default


EGO_BIN = env_opt("EGO_BIN", "ego-browser")
BROWSE_BIN = env_opt("BROWSE_BIN", "browse")
KAZE_BRIDGE = env_opt("KAZE_BRIDGE", "~/Library/Application Support/Kite/browsermcp/bridge.mjs")
WEBBRIDGE_URL = env_opt("WEBBRIDGE_URL", "http://127.0.0.1:10086/command")
WEBBRIDGE_START = os.path.expanduser(env_opt("WEBBRIDGE_START", "~/.kimi-webbridge/bin/kimi-webbridge"))
PROBE_TIMEOUT = float(env_opt("PROBE_TIMEOUT", "3"))
def ego_available(*, version: bool = False) -> dict[str, Any]:
    if not (path := shutil.which(EGO_BIN)): return {"available": False, "bin": EGO_BIN, "path": None, "error": "not_found"}
    if not version: return {"available": True, "bin": EGO_BIN, "path": path, "error": None}
    try:
        proc = subprocess.run([EGO_BIN, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PROBE_TIMEOUT)
        ver = (proc.stdout or proc.stderr or "").strip().splitlines()[:3]; ok = proc.returncode == 0 or bool(ver)
        return {"available": bool(ok), "bin": EGO_BIN, "path": path, "version_lines": ver, "error": None if ok else f"exit_{proc.returncode}"}
    except (OSError, subprocess.TimeoutExpired) as e: return {"available": False, "bin": EGO_BIN, "path": path, "error": str(e)}
def browse_available() -> dict[str, Any]:
    if not (path := shutil.which(BROWSE_BIN)): return {"available": False, "bin": BROWSE_BIN, "path": None, "error": "not_found", "install_hint": "curl -fsSL https://opencode.ai/browse/install | bash"}
    try:
        proc = subprocess.run([BROWSE_BIN, "status", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PROBE_TIMEOUT)
        st = json.loads(proc.stdout or "{}")
        ext = st.get("extension") if isinstance(st.get("extension"), dict) else {}
        conn = bool(st.get("connected")) and bool(ext.get("browserConnected"))
        return {"available": conn, "bin": BROWSE_BIN, "path": path, "version": (st.get("relay") or {}).get("version"),
                "browsers": [{"id": b.get("id"), "name": b.get("name")} for b in (ext.get("browsers") or []) if isinstance(b, dict)],
                "error": None if conn else "browser_not_connected", "next_step": st.get("nextStep")}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e: return {"available": False, "bin": BROWSE_BIN, "path": path, "error": str(e)}
def kaze_available() -> dict[str, Any]:
    """Kaze 探测只查 bridge 文件在不在（零副作用）；真正的 doctor 通断在 kaze_adapter.available()。

    resolve_runtime 的自动链需要同步快判，故此处不发 MCP 请求（避免探针拉起浏览器）。
    """
    bp = os.path.expanduser(KAZE_BRIDGE)
    ok = os.path.isfile(bp)
    return {"available": ok, "bin": KAZE_BRIDGE, "path": bp if ok else None,
            "error": None if ok else "bridge_not_found",
            "install_hint": "安装 Kaze 浏览器（dev.kite.browser）并保持其窗口打开，或设 ARGO_SEARCH_KAZE_BRIDGE 指向 bridge.mjs" if not ok else ""}
def webbridge_available(*, try_start: bool = False) -> dict[str, Any]:
    if try_start and (os.path.isfile(WEBBRIDGE_START) or shutil.which(WEBBRIDGE_START)):
        try: subprocess.run([WEBBRIDGE_START, "start"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        except (OSError, subprocess.TimeoutExpired): pass
    try:
        req = urllib.request.Request(WEBBRIDGE_URL, data=json.dumps({"action": "list_tabs", "args": {}, "session": "argo-search-probe"}, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with _open_url(req, timeout=PROBE_TIMEOUT) as resp: raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw else {}; inner = data.get("data") if isinstance(data.get("data"), dict) else data
        ok = bool(data.get("ok", True)) and not (isinstance(inner, dict) and inner.get("success") is False)
        return {"available": ok, "url": WEBBRIDGE_URL, "error": None if ok else "bridge_error", "sample": {"ok": data.get("ok"), "keys": list(data.keys())[:6]}}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e: return {"available": False, "url": WEBBRIDGE_URL, "error": str(e)}
def detect_runtimes(*, try_start_webbridge: bool = False) -> dict[str, Any]:
    ego, wb, br = ego_available(version=True) if ego_available.__module__ == __name__ else ego_available(), webbridge_available(try_start=try_start_webbridge), browse_available()
    kz = kaze_available()
    # auto 链序：browse → kaze → ego → webbridge（Kaze 实测提速于 Ego：同题知乎 Ego 单路 9 秒 0 条）；
    # browse 不在时 kaze 次之。与 search.run_with_fallback 的降级序保持一致。
    preferred: RuntimeName = "browse" if br.get("available") else ("kaze" if kz.get("available") else ("ego" if ego.get("available") else ("webbridge" if wb.get("available") else "none")))
    hints = ([] if br.get("available") else ["安装 Browse 并连接浏览器扩展：`curl -fsSL https://opencode.ai/browse/install | bash`（轻量：7.7 MB 二进制 + 真实浏览器登录态）"]) + ([] if ego.get("available") else ["安装/启用 ego lite 并完成 onboarding，使 ego-browser 在 PATH 上可用（见 sub-skills/argo-search/references/install.md）"]) + ([] if kz.get("available") else ["安装 Kaze 浏览器并保持窗口打开（登录态与 Helium/Ego 不互通，适合多浏览器并行）"]) + ([] if wb.get("available") else [f"安装 WebBridge 扩展并启动本地桥：`{WEBBRIDGE_START} start`（扩展需已连接）"]) + (["任一运行时可用即可做登录态专业搜索；常规 argo 检索与登录态分区隔离，汇总分析阶段再融合"] if preferred != "none" else [])
    return {"ego": ego, "browse": br, "webbridge": wb, "kaze": kz, "preferred": preferred, "login_search_ready": preferred != "none", "install_hints": hints}
def resolve_runtime(explicit: str | None = None) -> RuntimeName:
    c = (explicit or "auto").lower().strip()
    if c == "ego": return "ego" if ego_available().get("available") else "none"
    if c in ("browse", "opencode-browse", "chrome", "extension"): return "browse" if browse_available().get("available") else "none"
    if c in ("kaze", "kite"): return "kaze" if kaze_available().get("available") else "none"
    if c in ("webbridge", "wb"): return "webbridge" if webbridge_available(try_start=True).get("available") else "none"
    if browse_available().get("available"): return "browse"
    return "kaze" if kaze_available().get("available") else ("ego" if ego_available().get("available") else ("webbridge" if webbridge_available(try_start=True).get("available") else "none"))
