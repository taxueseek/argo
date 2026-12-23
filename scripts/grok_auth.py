#!/usr/bin/env python3
"""grok_auth.py — Grok(xAI) OAuth 登录态：login / status / logout + 令牌复用。

背景：`grok_web` / `grok_x` 走 `https://api.x.ai/v1/responses` 的服务端工具，
此前只认裸名 `XAI_API_KEY`。有 Grok 会员（grok.com 订阅）的用户其实已经持有
可用的 OAuth 登录态，却还要另外买按次计费的 API key 才能用这两个引擎。

本模块把会员登录态变成 argo 的一等凭据：
  - `argo grok login`  设备/环回授权（PKCE），令牌落盘为 0600
  - `argo grok status` 只读检查，不联网
  - `argo grok logout` 删除本地令牌
  - 引擎侧：`XAI_API_KEY` 缺失时回落到这里，过期前 120 秒自动刷新

令牌文件位置与 `argo env` 同目录（`grok-auth.json`），沿用 engine_env 的
平台惯例（POSIX `~/.config/argo/`，Windows `%APPDATA%\\argo\\`）。

格式（与 grok-search-rs 的 auth.json 同构，便于互相识别）::

    {"access_token": ..., "refresh_token": ..., "id_token": ...,
     "token_endpoint": ..., "base_url": ..., "last_refresh": ...}

安全约定：
  - 任何输出、日志、错误都不回显令牌本体；错误里的上游响应先做令牌擦除
  - 文件权限 POSIX 0600 / 目录 0700；Windows 依赖用户目录 ACL
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
from pathlib import Path

from cli_io import ensure_utf8_stdio
from net_proxy import open_url

XAI_OAUTH_ISSUER = "https://auth.x.ai"
XAI_OAUTH_DISCOVERY_URL = XAI_OAUTH_ISSUER + "/.well-known/openid-configuration"
XAI_OAUTH_CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
XAI_OAUTH_SCOPE = "openid profile email offline_access grok-cli:access api:access"
XAI_OAUTH_REDIRECT_HOST = "127.0.0.1"
XAI_OAUTH_REDIRECT_PORT = 56121
XAI_OAUTH_REDIRECT_PATH = "/callback"
XAI_ACCESS_TOKEN_REFRESH_SKEW_S = 120
XAI_API_BASE = "https://api.x.ai/v1"
AUTH_FILENAME = "grok-auth.json"
AUTH_ENV_OVERRIDE = "ARGO_GROK_AUTH_FILE"
CALLBACK_TIMEOUT_S = 180
HTTP_TIMEOUT_S = 30


# ── 路径 ────────────────────────────────────────────────────────────────────

def auth_file_path() -> Path:
    """令牌文件路径：`ARGO_GROK_AUTH_FILE` > 与 argo env 同目录 > 平台惯例。"""
    override = str(os.environ.get(AUTH_ENV_OVERRIDE) or "").strip()
    if override:
        return Path(os.path.expanduser(override))
    try:
        from engine_env import _envfile_path  # type: ignore

        return Path(_envfile_path()).parent / AUTH_FILENAME
    except (ImportError, OSError):
        pass
    if os.name == "nt":
        base = str(os.environ.get("APPDATA") or "").strip()
        if base:
            return Path(base) / "argo" / AUTH_FILENAME
    return Path(os.path.expanduser("~/.config/argo")) / AUTH_FILENAME


# ── 令牌存取 ────────────────────────────────────────────────────────────────

def load_store(path: Path | None = None) -> dict | None:
    path = path or auth_file_path()
    if not path.exists():
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def save_store(store: dict, path: Path | None = None) -> None:
    path = path or auth_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _chmod(path.parent, 0o700)
    tmp = path.with_name(path.name + ".tmp." + secrets.token_hex(6))
    payload = json.dumps(store, ensure_ascii=False, indent=2)
    _write_private(tmp, payload)
    try:
        os.replace(tmp, path)
    except OSError:
        # Windows 上目标被占用时先删再替换
        try:
            path.unlink()
        except OSError:
            pass
        os.replace(tmp, path)
    _chmod(path, 0o600)


def _write_private(path: Path, payload: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    try:
        fd = os.open(str(path), flags, 0o600)
    except OSError:
        fd = os.open(str(path), flags)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(payload)


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def delete_store(path: Path | None = None) -> bool:
    path = path or auth_file_path()
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


# ── 过期判断 ────────────────────────────────────────────────────────────────

def jwt_exp(token: str) -> int | None:
    """解出 JWT 的 `exp`；不是 JWT 时返回 None（视为不过期）。"""
    parts = token.split(".")
    if len(parts) < 2:
        return None
    payload = parts[1]
    pad = "=" * (-len(payload) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload + pad)
        value = json.loads(decoded.decode("utf-8"))
        exp = value.get("exp")
        return int(exp) if isinstance(exp, int) else None
    except Exception:
        return None


def token_is_expiring(token: str, skew: int = XAI_ACCESS_TOKEN_REFRESH_SKEW_S) -> bool:
    exp = jwt_exp(token)
    if exp is None:
        return False
    return exp <= int(time.time()) + skew


def has_credentials(path: Path | None = None) -> bool:
    """是否存在「能拿来用」的登录态（不联网、不刷新）。"""
    store = load_store(path)
    if not store:
        return False
    return bool(str(store.get("access_token") or "").strip() and str(store.get("refresh_token") or "").strip())


# ── HTTP ────────────────────────────────────────────────────────────────────

def _post_form(url: str, fields: dict) -> dict:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with open_url(req, timeout=HTTP_TIMEOUT_S) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = _redact(_read_err_body(err))
        raise RuntimeError("oauth_token_request_failed: HTTP %s%s" % (err.code, detail))
    except urllib.error.URLError as err:
        raise RuntimeError("oauth_token_request_failed: %s" % (err.reason,))


def _read_err_body(err: urllib.error.HTTPError) -> str:
    try:
        return err.read().decode("utf-8", "replace").strip()
    except Exception:
        return ""


def _redact(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        return ""
    return " (%s)" % text[:200]


def _discover() -> dict:
    req = urllib.request.Request(XAI_OAUTH_DISCOVERY_URL, headers={"Accept": "application/json"})
    with open_url(req, timeout=HTTP_TIMEOUT_S) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for key in ("authorization_endpoint", "token_endpoint"):
        endpoint = str(data.get(key) or "")
        if not endpoint.startswith(XAI_OAUTH_ISSUER + "/"):
            raise RuntimeError("oauth_discovery_invalid_%s" % key)
    return data


# ── 登录 ────────────────────────────────────────────────────────────────────

def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def _authorize_url(endpoint: str, redirect_uri: str, challenge: str, state: str, nonce: str) -> str:
    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": XAI_OAUTH_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "scope": XAI_OAUTH_SCOPE,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "nonce": nonce,
            "plan": "generic",
            "referrer": "argo",
        }
    )
    return endpoint + ("&" if "?" in endpoint else "?") + query


def _wait_for_callback(expect_state: str) -> str:
    """在 127.0.0.1:56121 上等一次回调，返回 authorization code。"""
    import http.server
    import socketserver
    import threading

    holder: dict = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != XAI_OAUTH_REDIRECT_PATH:
                self.send_response(404)
                self.end_headers()
                return
            params = urllib.parse.parse_qs(parsed.query)
            holder["code"] = (params.get("code") or [""])[0]
            holder["state"] = (params.get("state") or [""])[0]
            body = "xAI login complete. You can close this tab.".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done.set()

        def log_message(self, *args):
            return

    class Server(socketserver.TCPServer):
        allow_reuse_address = True

    with Server((XAI_OAUTH_REDIRECT_HOST, XAI_OAUTH_REDIRECT_PORT), Handler) as srv:
        srv.timeout = 1
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        deadline = time.time() + CALLBACK_TIMEOUT_S
        try:
            while time.time() < deadline and not done.is_set():
                time.sleep(0.2)
        finally:
            srv.shutdown()
            thread.join(timeout=2)
    if not done.is_set():
        raise RuntimeError("oauth_callback_timeout: no callback within %ss" % CALLBACK_TIMEOUT_S)
    state = str(holder.get("state") or "")
    if state != expect_state:
        raise RuntimeError("oauth_state_mismatch")
    code = str(holder.get("code") or "")
    if not code:
        raise RuntimeError("oauth_code_missing")
    return code


def login(open_browser: bool = True, non_interactive: bool = False) -> dict:
    """跑一次 OAuth 授权并落盘。返回 store。"""
    discovery = _discover()
    redirect_uri = "http://%s:%s%s" % (XAI_OAUTH_REDIRECT_HOST, XAI_OAUTH_REDIRECT_PORT, XAI_OAUTH_REDIRECT_PATH)
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(16)
    nonce = secrets.token_urlsafe(16)
    url = _authorize_url(discovery["authorization_endpoint"], redirect_uri, challenge, state, nonce)

    print("Open this URL to authorize with xAI:", file=sys.stderr)
    print(url, file=sys.stderr)
    print("", file=sys.stderr)
    print("Waiting for callback on %s" % redirect_uri, file=sys.stderr)
    if open_browser and not non_interactive:
        try:
            _open_browser(url)
            print("Browser opened for xAI authorization.", file=sys.stderr)
        except Exception:
            print("Could not open a browser; open the URL above.", file=sys.stderr)

    code = _wait_for_callback(state)
    payload = _post_form(
        discovery["token_endpoint"],
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": XAI_OAUTH_CLIENT_ID,
            "code_verifier": verifier,
        },
    )
    access = str(payload.get("access_token") or "").strip()
    refresh = str(payload.get("refresh_token") or "").strip()
    if not access or not refresh:
        raise RuntimeError("oauth_token_response_missing_fields")
    store = {
        "access_token": access,
        "refresh_token": refresh,
        "id_token": str(payload.get("id_token") or ""),
        "token_endpoint": discovery["token_endpoint"],
        "base_url": XAI_API_BASE,
        "last_refresh": str(int(time.time())),
    }
    save_store(store)
    return store


def _open_browser(url: str) -> None:
    if os.name == "nt":
        os.startfile(url)  # type: ignore[attr-defined]
        return
    import subprocess

    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, url])


# ── 刷新 ────────────────────────────────────────────────────────────────────

def refresh_store(store: dict, path: Path | None = None) -> dict:
    refresh_token = str(store.get("refresh_token") or "").strip()
    endpoint = str(store.get("token_endpoint") or "").strip()
    if not refresh_token or not endpoint:
        raise RuntimeError("oauth_refresh_missing_token: run `argo grok login` again")
    if not endpoint.startswith(XAI_OAUTH_ISSUER + "/"):
        raise RuntimeError("oauth_refresh_invalid_endpoint")
    payload = _post_form(
        endpoint,
        {"grant_type": "refresh_token", "client_id": XAI_OAUTH_CLIENT_ID, "refresh_token": refresh_token},
    )
    access = str(payload.get("access_token") or "").strip()
    if not access:
        raise RuntimeError("oauth_refresh_missing_access_token: run `argo grok login` again")
    store["access_token"] = access
    rotated = str(payload.get("refresh_token") or "").strip()
    if rotated:
        store["refresh_token"] = rotated
    if payload.get("id_token"):
        store["id_token"] = str(payload["id_token"])
    store["last_refresh"] = str(int(time.time()))
    save_store(store, path)
    return store


def access_token(path: Path | None = None) -> str:
    """拿一个可用的 access token；临近过期时先刷新。没有登录态返回空串。"""
    store = load_store(path)
    if not store:
        return ""
    token = str(store.get("access_token") or "").strip()
    if not token:
        return ""
    if token_is_expiring(token):
        try:
            store = refresh_store(store, path)
            token = str(store.get("access_token") or "").strip()
        except Exception:
            # 刷新失败就把旧令牌交出去，让调用方拿到 401 而不是静默空结果
            return token
    return token


# ── CLI ─────────────────────────────────────────────────────────────────────

def _status_payload() -> dict:
    path = auth_file_path()
    store = load_store(path) or {}
    token = str(store.get("access_token") or "")
    exp = jwt_exp(token) if token else None
    return {
        "auth_file": str(path),
        "authenticated": bool(token),
        "refresh_token_present": bool(str(store.get("refresh_token") or "")),
        "access_expires_at": exp,
        "access_expires_in": (exp - int(time.time())) if exp else None,
        "base_url": store.get("base_url") or XAI_API_BASE,
    }


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()  # 入口第一件事：钉住 stdout/stderr 编码（见 cli_io）
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args
    args = [a for a in args if a != "--json"]
    cmd = args[0] if args else "status"
    if cmd in ("-h", "--help", "help"):
        print("usage: argo grok [login|status|logout] [--json] [--no-browser]")
        print("  login    设备/环回授权（PKCE），令牌落盘")
        print("  status   只读检查登录态（默认）")
        print("  logout   删除本地令牌")
        return 0

    if cmd == "login":
        try:
            store = login(open_browser="--no-browser" not in args)
        except RuntimeError as err:
            print("grok login failed: %s" % err, file=sys.stderr)
            return 1
        payload = _status_payload()
        if as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print("Signed in. Credentials saved to %s" % payload["auth_file"])
            print("Access token expires at: %s" % _fmt_exp(payload["access_expires_at"]))
        return 0

    if cmd == "status":
        payload = _status_payload()
        if as_json:
            print(json.dumps(payload, ensure_ascii=False))
            return 0
        print("grok OAuth status")
        print("  Auth file: %s" % payload["auth_file"])
        print("  Authenticated: %s" % ("yes" if payload["authenticated"] else "no"))
        print("  Refresh token: %s" % ("present" if payload["refresh_token_present"] else "missing"))
        print("  Access expires at: %s" % _fmt_exp(payload["access_expires_at"]))
        print("  Base URL: %s" % payload["base_url"])
        return 0 if payload["authenticated"] else 1

    if cmd == "logout":
        removed = delete_store()
        if as_json:
            print(json.dumps({"removed": removed}, ensure_ascii=False))
        else:
            print("Credentials removed." if removed else "No credentials to remove.")
        return 0

    print("usage: argo grok [login|status|logout] [--json] [--no-browser]", file=sys.stderr)
    return 2


def _fmt_exp(exp: int | None) -> str:
    if not exp:
        return "unknown"
    return time.strftime("%Y-%m-%d %H:%M:%S %z", time.localtime(exp))


if __name__ == "__main__":
    sys.exit(main())