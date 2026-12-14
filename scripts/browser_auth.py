#!/usr/bin/env python3
"""browser_auth.py — argo 自持浏览器登录态（持久 profile，A2 车道）"""
from __future__ import annotations
import json, os, re, shutil, sys, time
from pathlib import Path
ENV_AUTH_FETCH = "ARGO_AUTH_FETCH"
ENV_AUTH_FETCH_ALIAS = "ARGO_FETCH_AUTH"
_HOST_RE = re.compile(r"[^a-z0-9.-]")
def auth_fetch_enabled() -> bool:
    """抓取侧登录态车道开关：ARGO_AUTH_FETCH / ARGO_FETCH_AUTH=0 关闭，默认开启。"""
    for name in (ENV_AUTH_FETCH, ENV_AUTH_FETCH_ALIAS):
        try:
            from engine_env import get_env
            val = get_env(name)
        except ImportError:
            val = os.environ.get(name, "")
        if str(val).strip().lower() in ("0", "false", "no", "off"): return False
        if str(val).strip(): return True
    return True
def profile_root() -> Path:
    """持久 profile 根目录：状态根/browser-profiles（ARGO_STATE_DIR 可整体隔离）。"""
    from argo_paths import state_root
    return state_root() / "browser-profiles"
def site_host(url_or_host: str) -> str:
    """URL 或主机名 → 站点身份（去 scheme/port/path，去 www.，小写）。"""
    s = (url_or_host or "").strip()
    if "://" in s: s = s.split("://", 1)[1]
    s = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if s.endswith(":80") or s.endswith(":443"): s = s.rsplit(":", 1)[0]
    if ":" in s:  # 带端口（或 IPv6 字面量）→ 取端口前段；IPv6 不支持，报错更诚实
        head = s.split(":", 1)[0]
        if not head: raise ValueError(f"unsupported site: {url_or_host!r}")
        s = head
    s = s.lower()
    if s.startswith("www."): s = s[4:]
    if not s or _HOST_RE.search(s): raise ValueError(f"invalid site: {url_or_host!r}")
    if s.startswith("."):  # "." / ".." / ".com"：点号打头做目录名就是穿越
        raise ValueError(f"invalid site: {url_or_host!r}")
    if "." not in s and s != "localhost": raise ValueError(f"invalid site (no dot): {url_or_host!r}")
    return s
def _profile_dir(host: str) -> Path: return profile_root() / host
def _read_meta(d: Path) -> dict:
    try:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        return {}
def _write_meta(d: Path, host: str, created: str | None = None) -> None:
    import argo_paths
    prev = _read_meta(d)
    meta = {"site": host, "created": created or prev.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S"), "last_used": time.strftime("%Y-%m-%dT%H:%M:%S"), "argo": "browser-profiles/v1"}
    argo_paths.atomic_write_json(d / "meta.json", meta)
def profile_for(url_or_host: str) -> str | None:
    """该站点的持久 profile 路径；没登录过（或站点名不合法）返回 None。"""
    try:
        host = site_host(url_or_host)
    except ValueError:
        return None
    d = _profile_dir(host)
    if d.is_dir() and (d / "meta.json").is_file(): return str(d)
    return None
def auth_profile_for_fetch(url_or_host: str, allow_browser_lane: bool = True) -> str | None:
    """抓取侧入口：车道让路（开关关 / 调用方禁浏览器 / 未登录）→ None。"""
    if not allow_browser_lane or not auth_fetch_enabled(): return None
    return profile_for(url_or_host)
def login(url_or_host: str, chrome_path: str | None = None, confirm=None) -> dict:
    """开可见 Chrome 窗口让用户登录一次，profile 持久保存。"""
    host = site_host(url_or_host); d = _profile_dir(host); fresh = not d.is_dir(); d.mkdir(parents=True, exist_ok=True); target = url_or_host.strip()
    if "://" not in target: target = "https://" + target
    from chrome_cdp import _ChromeProcess
    proc = _ChromeProcess(chrome_path=chrome_path, headless=False, user_data_dir=str(d), start_url=target)
    try:
        proc.start()
    except Exception as e:
        if fresh: shutil.rmtree(d, ignore_errors=True)
        msg = str(e)
        if "CDP failed to start" in msg or "Singleton" in msg: msg += "（该 profile 可能已有 Chrome 在跑：关掉它或先 argo auth logout）"
        return {"ok": False, "site": host, "error": msg[:200]}
    saved = False
    try:
        if confirm is None:
            print(f"\n[{host}] 已在打开的 Chrome 窗口中登录/扫码。", file=sys.stderr); print("完成后回到终端按 Enter 保存登录态（Ctrl-C 放弃）：", file=sys.stderr)
            try:
                input()
            except EOFError:
                return {"ok": False, "site": host, "error": "非交互终端无法确认登录完成（需要 tty）"}
        else:
            confirm()
        _write_meta(d, host); saved = True
        return {"ok": True, "site": host, "profile": str(d)}
    finally:
        try:
            proc.stop()
        except Exception:
            pass
        if fresh and not saved: shutil.rmtree(d, ignore_errors=True)
def status() -> list[dict]:
    """已登录站点清单（只读 meta，绝不触碰 profile 内的浏览器存储）。"""
    root = profile_root()
    if not root.is_dir(): return []
    out = []
    for d in sorted(root.iterdir()):
        if not (d.is_dir() and (d / "meta.json").is_file()): continue
        m = _read_meta(d)
        out.append({"site": m.get("site") or d.name, "created": m.get("created"), "last_used": m.get("last_used"), "path": str(d)})
    return out
def _lock_owner_alive(pid: int) -> bool:
    if os.name == "nt":
        # Windows 的 os.kill(pid, 0) 可能终止进程。只申请等待权限，不发送信号。
        import _winapi
        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 87:  # ERROR_INVALID_PARAMETER: PID 不存在
                return False
            raise
        try:
            return _winapi.WaitForSingleObject(handle, 0) != _winapi.WAIT_OBJECT_0
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True

def logout(url_or_host: str) -> dict:
    """删除站点 profile。Chrome 还开着该 profile 时拒绝（SingletonLock 探活）。"""
    host = site_host(url_or_host); d = _profile_dir(host)
    if not d.is_dir(): return {"ok": False, "site": host, "error": f"no profile for {host}"}
    lock = d / "SingletonLock"
    if lock.is_symlink():
        try:
            suffix = os.readlink(lock).rsplit("-", 1)[-1]
            # Windows 的 DWORD 参数会截断超范围 PID，不能据此判定残锁。
            if not suffix.isdecimal() or not 0 < int(suffix) <= 0xFFFFFFFF:
                raise ValueError("invalid SingletonLock pid")
            pid = int(suffix)
            alive = _lock_owner_alive(pid)
        except (OSError, ValueError, OverflowError):
            return {"ok": False, "site": host, "error": "无法确认 Chrome 进程状态，保留该 profile"}
        if alive:
            return {"ok": False, "site": host, "error": f"Chrome(pid {pid}) 正在使用该 profile，先关闭再 logout"}
    shutil.rmtree(d)
    return {"ok": True, "site": host}
def touch(url_or_host: str) -> None:
    """抓取命中登录态车道时更新 last_used（失败静默——只是观测字段）。"""
    try:
        host = site_host(url_or_host); d = _profile_dir(host)
        if d.is_dir() and (d / "meta.json").is_file(): _write_meta(d, host)
    except Exception:
        pass
_SEC_VERIFY_URL_RE = re.compile(r"captcha|security[._-]?verif|challenge|/account/access", re.I)
_SEC_VERIFY_TEXT_RE = re.compile(r"安全验证|安全限制|IP存在风险|访问受限|异常访问|操作频繁|请完成验证|verify you are human", re.I)
_SIGNED_OUT_URL_RE = re.compile(r"website-login|/i/flow/login|/login(?:/|\?|$)|/signin(?:/|\?|$)", re.I)
_LOGIN_WALL_TEXT_RE = re.compile(r"登录后推荐更懂你的笔记|登录后查看|请先登录|立即登录以继续|log in to continue|sign in to view", re.I)
def detect_page_auth_state(url: str, title: str = "", body_text: str = "", *, has_security_modal: bool = False, has_login_modal: bool = False, after_search: bool = False) -> str:
    """四态(+搜索受限)判别纯函数：全部返回 engine_states.PAGE_AUTH_* 常量。"""
    import engine_states as _es
    href = str(url) if url else ""
    combined = "{}\n{}".format(str(title or ""), str(body_text or "")[:4000])
    if has_security_modal or _SEC_VERIFY_URL_RE.search(href) or _SEC_VERIFY_TEXT_RE.search(combined): return _es.PAGE_AUTH_SECURITY_VERIFY
    if _SIGNED_OUT_URL_RE.search(href): return _es.PAGE_AUTH_SIGNED_OUT
    if has_login_modal or _LOGIN_WALL_TEXT_RE.search(combined): return _es.PAGE_AUTH_SEARCH_RESTRICTED if after_search else _es.PAGE_AUTH_LOGIN_WALL
    return _es.PAGE_AUTH_READY
def wait_for_stable_page_auth_state(probe_fn, *, settle_s: float = 0.6, interval_s: float = 0.25, consecutive: int = 3, max_samples: int = 7, sleep_fn=time.sleep) -> str:
    """多帧防抖状态机：连续 consecutive 次观测一致才裁决，避免 SPA 水合瞬间误判。"""
    import engine_states as _es
    if settle_s > 0: sleep_fn(settle_s)
    last: str | None = None
    repeated = 0
    for idx in range(max(1, max_samples)):
        current = probe_fn()
        if current == last: repeated += 1
        else:
            last = current; repeated = 1
        if repeated >= max(1, consecutive): return current
        if interval_s > 0 and idx + 1 < max_samples: sleep_fn(interval_s)
    return last or _es.PAGE_AUTH_SIGNED_OUT
def verify_live_session(url_or_host: str, *, cdp_factory=None, timeout: float = 10.0, settle_s: float = 0.6, interval_s: float = 0.25) -> dict:
    """活体会话校验：确认持久 profile 存在且打开页面后经多帧防抖处于 PAGE_AUTH_READY。"""
    import engine_states as _es
    host = site_host(url_or_host); prof = profile_for(host)
    if not prof: return {"ok": False, "site": host, "state": _es.PAGE_AUTH_SIGNED_OUT, "retryable": False, "handoff_required": True, "error": f"未找到 {host} 的登录态 profile（请先 argo auth login {host}）"}
    target = url_or_host.strip()
    if "://" not in target: target = "https://" + target
    if cdp_factory is None:
        from chrome_cdp import ChromeCDP
        cdp_factory = lambda: ChromeCDP(auto_start=True, user_data_dir=prof)
    cdp = None
    try:
        cdp = cdp_factory(); cdp.navigate(target, wait_until="networkidle", timeout=timeout)
        def _probe() -> str: return detect_page_auth_state(cdp.get_url() or target, cdp.get_title() or "", cdp.get_text() or "")
        state = wait_for_stable_page_auth_state(_probe, settle_s=settle_s, interval_s=interval_s); usable = _es.is_page_auth_usable(state); non_retry = _es.is_page_auth_non_retryable(state)
        return {"ok": usable, "site": host, "state": state, "retryable": not non_retry, "handoff_required": non_retry, "error": None if usable else f"{host} 会话不可用（state={state}），请人工重新登录或通过验证"}
    except (OSError, RuntimeError, ValueError) as e:
        return {"ok": False, "site": host, "state": _es.PAGE_AUTH_SIGNED_OUT, "retryable": True, "handoff_required": False, "error": f"活体探测失败: {str(e)[:120]}"}
    finally:
        if cdp is not None:
            try:
                cdp.stop()
            except (OSError, RuntimeError):
                pass
def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    use_json = "--json" in argv; argv = [a for a in argv if a != "--json"]
    if not argv or argv[0] in ("-h", "--help"): print(__doc__.strip() or "argo auth — 浏览器登录态"); sys.exit(0 if argv else 1)
    cmd, rest = argv[0], argv[1:]
    def _emit_json(payload: dict) -> None:
        try:
            from cli_io import dumps
            print(dumps(payload))
        except ImportError:
            print(json.dumps(payload, ensure_ascii=False))
    if cmd == "login":
        if not rest:
            print("用法：argo auth login <url>（如 argo auth login https://example.com）", file=sys.stderr)
            sys.exit(1)
        chrome_path = None
        if "--chrome-path" in rest:
            i = rest.index("--chrome-path")
            if i + 1 < len(rest):
                chrome_path = rest[i + 1]
                del rest[i:i + 2]
        out = login(rest[0], chrome_path=chrome_path)
        if use_json: _emit_json(out)
        elif out.get("ok"): print(f"已保存 {out['site']} 的登录态（{out['profile']}）\n" f"之后 argo fetch 该站点自动带会话；argo auth status 可查看。")
        else:
            print(f"登录失败：{out.get('error')}", file=sys.stderr)
        sys.exit(0 if out.get("ok") else 1)
    if cmd == "status":
        profiles = status()
        if use_json: _emit_json({"profiles": profiles})
        elif not profiles: print("（尚无已登录站点——argo auth login <url> 添加）")
        else:
            for p in profiles: print(f"{p['site']}  建于 {p.get('created') or '?'}  " f"最近使用 {p.get('last_used') or '?'}")
        sys.exit(0)
    if cmd == "logout":
        if not rest: print("用法：argo auth logout <site>（站点见 argo auth status）", file=sys.stderr); sys.exit(1)
        out = logout(rest[0])
        if use_json: _emit_json(out)
        elif out.get("ok"): print(f"已删除 {out['site']} 的登录态 profile。")
        else:
            print(f"删除失败：{out.get('error')}", file=sys.stderr)
        sys.exit(0 if out.get("ok") else 1)
    if cmd == "verify":
        if not rest: print("用法：argo auth verify <url_or_host>（活体验证已保存会话）", file=sys.stderr); sys.exit(1)
        out = verify_live_session(rest[0])
        if use_json: _emit_json(out)
        elif out.get("ok"): print(f"{out['site']} 登录态活体校验通过（state={out['state']}）。")
        else:
            print(f"{out['site']} 校验未通过（state={out.get('state')}）：{out.get('error')}", file=sys.stderr)
        sys.exit(0 if out.get("ok") else 1)
    print(f"Unknown auth subcommand: {cmd}（可用：login / status / verify / logout）", file=sys.stderr)
    sys.exit(1)
if __name__ == "__main__": main()
