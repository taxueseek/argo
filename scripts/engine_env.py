#!/usr/bin/env python3
"""engine_env.py — 引擎密钥与启用策略（环境变量优先）"""
from __future__ import annotations
import os, re, json, shlex, sys, threading, hashlib
from pathlib import Path
from typing import Any
_envfile_lock = threading.Lock()
_envfile_cache: dict[str, str] = {}
_envfile_sig: tuple = ()
ENV_ENV_FILE = "ARGO_ENV_FILE"
ENV_USER_ENGINES_DIR = "ARGO_USER_ENGINES_DIR"
ENV_XDG_CONFIG = "XDG_CONFIG_HOME"
ENV_APPDATA = "APPDATA"
GROK_OFFICIAL = "https://api.x.ai/v1"
_LEGACY_ENVFILE = "~/.config/argo/env"
_LEGACY_USER_ENGINES_DIR = "~/.config/argo/engines"
def user_engines_dir(env: "os._Environ[str] | dict[str, str] | None" = None, platform: str | None = None) -> Path:
    """用户级外置引擎目录（仓库外真源，升级不冲突、CLI/MCP/DSH/AGY 共读）。"""
    env_map = os.environ if env is None else env; explicit = str(env_map.get(ENV_USER_ENGINES_DIR) or "").strip()
    if explicit: return Path(os.path.expanduser(explicit))
    root = _platform_config_root(env=env_map, platform=platform)
    if root is not None: return root / "argo" / "engines"
    return Path(os.path.expanduser(_LEGACY_USER_ENGINES_DIR))
def _platform_config_root(env: "os._Environ[str] | dict[str, str] | None" = None, platform: str | None = None) -> Path | None:
    env = os.environ if env is None else env; platform = sys.platform if platform is None else platform
    if platform.startswith("win"): base = str(env.get(ENV_APPDATA) or "").strip()
    else:
        base = str(env.get(ENV_XDG_CONFIG) or "").strip()
    return Path(os.path.expanduser(base)) if base else None
def _envfile_paths() -> list[Path]:
    explicit = os.environ.get(ENV_ENV_FILE, "").strip()
    if explicit: return [Path(os.path.expanduser(explicit))]
    cands: list[Path] = []
    root = _platform_config_root()
    if root is not None: cands.append(root / "argo" / "env")
    cands.append(Path(os.path.expanduser(_LEGACY_ENVFILE)))
    out: list[Path] = []
    for p in cands:
        if p not in out: out.append(p)
    return out
def _envfile_path() -> Path: return _envfile_paths()[0]
def _parse_envfile(text: str) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "): line = line[len("export "):]
        if "=" not in line: continue
        k, _, v = line.partition("="); k = k.strip(); v = v.strip()
        if not k or not v: continue
        try:
            parts = shlex.split(v); val = parts[0] if parts else ""
        except ValueError:
            val = v.strip("'\"")
        data[k] = val
    return data
_envfile_stat_sig: tuple = ()
def _envfile_fast_sig(paths: list[Path]) -> tuple[bool, tuple[tuple[str, int, int, int, int], ...]]:
    """返回 (fast, sig)：fast=False 表示该平台不能用元数据判内容是否变化。

    签名含 ctime_ns：POSIX 上 st_ctime 是「状态变更时间」，写入内容、chmod、
    utime 改时间戳都会更新它，用户态无法伪造，因此能捕捉「同 mtime、同尺寸
    原地改写」——只比 mtime/size/ino 会被 `os.utime` 一句话绕过（f3f3ccef
    引入的回归）。mtime/size/ino 仍保留：三者任一变化都说明内容可能变了，
    省掉一次读盘。

    Windows 的 st_ctime 是创建时间，不随写入更新，拿它当判据会恒等命中旧缓存，
    故那里返回 (False, ())，由调用方退回内容哈希。
    """
    if sys.platform.startswith("win"): return False, ()
    entries: list[tuple[str, int, int, int, int]] = []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        entries.append((str(p), st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino))
    return True, tuple(entries)
def _envfile_load() -> dict[str, str]:
    global _envfile_cache, _envfile_sig, _envfile_stat_sig
    env_key = (
        os.environ.get(ENV_ENV_FILE, ""),
        os.environ.get(ENV_XDG_CONFIG, ""),
        os.environ.get(ENV_APPDATA, ""),
        os.environ.get("HOME", ""),
    )
    rs = sys.modules.get("router_select")
    sess = rs.current_session() if rs is not None and hasattr(rs, "current_session") else None
    if sess is not None and sess.envfile is not None and sess.envfile_key == env_key:
        return sess.envfile
    paths = _envfile_paths()
    fast, stat_sig = _envfile_fast_sig(paths)
    if fast:
        with _envfile_lock:
            if stat_sig == _envfile_stat_sig and (stat_sig or _envfile_sig == ()):
                res = _envfile_cache
                if sess is not None:
                    sess.envfile_key = env_key
                    sess.envfile = res
                return res
    blobs: list[tuple[Path, bytes]] = []
    for p in paths:
        try:
            blobs.append((p, p.read_bytes()))
        except OSError:
            continue
    sig = tuple((str(p), hashlib.blake2b(raw, digest_size=16).hexdigest()) for p, raw in blobs)
    with _envfile_lock:
        _envfile_stat_sig = stat_sig
        if sig == _envfile_sig:
            res = _envfile_cache
        else:
            data: dict[str, str] = {}
            for _p, raw in blobs:
                text = raw.decode("utf-8-sig", errors="replace")
                for k, v in _parse_envfile(text).items(): data.setdefault(k, v)
            _envfile_cache = data; _envfile_sig = sig; res = data
    if sess is not None:
        sess.envfile_key = env_key
        sess.envfile = res
    return res
def reset_envfile_cache() -> None:
    """清空 env 文件缓存（含当前选源会话缓存），强制下次读取重新读盘。"""
    global _envfile_cache, _envfile_sig, _envfile_stat_sig, _zhihu_keychain_cache
    with _envfile_lock: _envfile_cache = {}; _envfile_sig = (); _envfile_stat_sig = (); _zhihu_keychain_cache = None
    rs = sys.modules.get("router_select")
    sess = rs.current_session() if rs is not None and hasattr(rs, "current_session") else None
    if sess is not None:
        sess.envfile = None
        sess.envfile_key = None
_ZHIHU_KEYCHAIN_NEG_TTL_S = 60.0
_zhihu_keychain_cache: tuple[float, str] | None = None
def _decode_keyring_secret(raw: str) -> str:
    raw = (raw or "").strip()
    if raw.startswith("go-keyring-base64:"):
        import base64
        _, b64_val = raw.split(":", 1)
        return base64.b64decode(b64_val).decode("utf-8", "replace").strip()
    return raw
def _read_zhihu_keychain() -> str:
    global _zhihu_keychain_cache
    import time as _time
    with _envfile_lock:
        if _zhihu_keychain_cache is not None:
            _ts, _val = _zhihu_keychain_cache
            if _val or (_time.monotonic() - _ts) < _ZHIHU_KEYCHAIN_NEG_TTL_S: return _val
    import shutil, sys
    val = ""
    try:
        import subprocess
        if sys.platform == "darwin": raw = subprocess.check_output(["security", "find-generic-password", "-s", "zhihu-cli", "-a", "access-secret", "-w"], stderr=subprocess.DEVNULL, timeout=1.5).decode("utf-8", "replace"); val = _decode_keyring_secret(raw)
        elif sys.platform.startswith("linux") and shutil.which("secret-tool"): raw = subprocess.check_output(["secret-tool", "lookup", "service", "zhihu-cli", "account", "access-secret"], stderr=subprocess.DEVNULL, timeout=1.5).decode("utf-8", "replace"); val = _decode_keyring_secret(raw)
        elif sys.platform.startswith("win"):
            try:
                import keyring  # 可选系统依赖，不强绑
                got = keyring.get_password("zhihu-cli", "access-secret"); val = _decode_keyring_secret(got or "")
            except ImportError:
                val = ""
    except Exception:
        val = ""
    with _envfile_lock: _zhihu_keychain_cache = (_time.monotonic(), val); return val
KNOWN_ENV_ALIASES: dict[str, list[str]] = {
    "tavily": ["ARGO_TAVILY_API_KEY", "TAVILY_API_KEY"],
    "bocha": ["ARGO_BOCHA_API_KEY", "BOCHA_API_KEY"],
    "bocha_ai": ["ARGO_BOCHA_API_KEY", "BOCHA_API_KEY"],
    "brave": ["ARGO_BRAVE_API_KEY", "BRAVE_API_KEY"],
    "byted": ["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"],
    "byted_global": ["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"],
    "byted_global_image": ["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"],
    "byted_global_visual": ["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"],
    "exa": ["ARGO_EXA_API_KEY", "EXA_API_KEY"],
    "octen": ["ARGO_OCTEN_API_KEY", "OCTEN_API_KEY"],
    "felo": ["ARGO_FELO_API_KEY", "FELO_API_KEY"],
    "metaso": ["ARGO_METASO_API_KEY", "METASO_API_KEY"],
    "qweather": ["ARGO_QWEATHER_KEY", "QWEATHER_KEY"],
    "github": ["ARGO_GITHUB_TOKEN", "GITHUB_TOKEN"],
    "wolframalpha": ["ARGO_WOLFRAM_APPID", "WOLFRAM_APPID"],
    "zhihu": ["ARGO_ZHIHU_ACCESS_SECRET", "ZHIHU_ACCESS_SECRET"],
    "zhihu_global": ["ARGO_ZHIHU_ACCESS_SECRET", "ZHIHU_ACCESS_SECRET"],
    "zhihu_hot": ["ARGO_ZHIHU_ACCESS_SECRET", "ZHIHU_ACCESS_SECRET"],
    "zhihu_questions": ["ARGO_ZHIHU_ACCESS_SECRET", "ZHIHU_ACCESS_SECRET"],
    "zhihu_kb": ["ARGO_ZHIHU_ACCESS_SECRET", "ZHIHU_ACCESS_SECRET"],
    "zhihu_user": ["ARGO_ZHIHU_ACCESS_SECRET", "ZHIHU_ACCESS_SECRET"],
    "anysearch": ["ARGO_ANYSEARCH_API_KEY", "ANYSEARCH_API_KEY"],  # 可选
    "keenable": ["ARGO_KEENABLE_API_KEY", "KEENABLE_API_KEY"],
    "contextdev": ["ARGO_CONTEXT_DEV_API_KEY", "CONTEXT_DEV_API_KEY"],  # 可选（免 Key 10 条；Key 解锁 highlights）
    "firecrawl": ["ARGO_FIRECRAWL_API_KEY", "FIRECRAWL_API_KEY"],  # 可选（keyless 免费层）
    "weread": ["ARGO_WEREAD_API_KEY", "WEREAD_API_KEY"],  # 微信读书 Agent Gateway
    "em_miaoxiang": ["ARGO_EASTMONEY_APIKEY", "EASTMONEY_APIKEY"],  # 东财妙想（可选）
    "yuanbao": ["ARGO_YUANBAO_API_KEY", "TENCENTCLOUD_WSA_APIKEY", "YUANBAO_API_KEY"],
    "pixiv": ["ARGO_PIXIV_REFRESH_TOKEN"],
}
PLACEHOLDER_ALIASES: dict[str, list[str]] = {
    "TAVILY_API_KEY": ["ARGO_TAVILY_API_KEY", "TAVILY_API_KEY"],
    "BOCHA_API_KEY": ["ARGO_BOCHA_API_KEY", "BOCHA_API_KEY"],
    "BRAVE_API_KEY": ["ARGO_BRAVE_API_KEY", "BRAVE_API_KEY"],
    "WEB_SEARCH_API_KEY": ["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"],
    "EXA_API_KEY": ["ARGO_EXA_API_KEY", "EXA_API_KEY"],
    "OCTEN_API_KEY": ["ARGO_OCTEN_API_KEY", "OCTEN_API_KEY"],
    "FELO_API_KEY": ["ARGO_FELO_API_KEY", "FELO_API_KEY"],
    "METASO_API_KEY": ["ARGO_METASO_API_KEY", "METASO_API_KEY"],
    "QWEATHER_KEY": ["ARGO_QWEATHER_KEY", "QWEATHER_KEY"],
    "GITHUB_TOKEN": ["ARGO_GITHUB_TOKEN", "GITHUB_TOKEN"],
    "WOLFRAM_APPID": ["ARGO_WOLFRAM_APPID", "WOLFRAM_APPID"],
    "ZHIHU_ACCESS_SECRET": ["ARGO_ZHIHU_ACCESS_SECRET", "ZHIHU_ACCESS_SECRET"],
    "ANYSEARCH_API_KEY": ["ARGO_ANYSEARCH_API_KEY", "ANYSEARCH_API_KEY"],
    "KEENABLE_API_KEY": ["ARGO_KEENABLE_API_KEY", "KEENABLE_API_KEY"],
    "CONTEXT_DEV_API_KEY": ["ARGO_CONTEXT_DEV_API_KEY", "CONTEXT_DEV_API_KEY"],
    "FIRECRAWL_API_KEY": ["ARGO_FIRECRAWL_API_KEY", "FIRECRAWL_API_KEY"],
    "WEREAD_API_KEY": ["ARGO_WEREAD_API_KEY", "WEREAD_API_KEY"],
    "UNPAYWALL_EMAIL": ["ARGO_UNPAYWALL_EMAIL", "UNPAYWALL_EMAIL"],
}
_PLACEHOLDER_RE = re.compile(r"\{([A-Z_][A-Z0-9_]*)\}")
_NON_SECRET_PLACEHOLDERS = {"QUERY", "N", "TIMESTAMP", "MODE", "DEPTH", "UUID"}
OPTIONAL_ENV_ENGINES: set[str] = {
    "exa",          # 无 key 走官方 MCP 匿名通道（engines_builders_tech._exa_mcp_keyless）
    "github",       # GITHUB_TOKEN 仅提高限频
    "anysearch",    # ANYSEARCH_API_KEY 可选
    "contextdev",   # CONTEXT_DEV_API_KEY 可选：免 Key 可搜 web 10 条，配 Key 解锁 highlights
    "firecrawl",    # FIRECRAWL_API_KEY 可选：官方免费层匿名（keyless）即可搜索
    "pixiv",        # ARGO_PIXIV_REFRESH_TOKEN 可选：无 token 走匿名 Web Ajax
}
def _name_variants(name: str) -> list[str]:
    if not name: return []
    if name.startswith("ARGO_"): return [name, name[len("ARGO_"):]]
    return [f"ARGO_{name}", name]
def get_env(names: str | list[str], default: str = "") -> str:
    """按优先级读取第一个非空环境变量；os.environ 优先，~/.config/argo/env"""
    if isinstance(names, str): names = _name_variants(names)
    for name in names:
        if not name: continue
        val = os.environ.get(name)
        if val is not None and str(val).strip() != "": return str(val)
    try:
        file_env = _envfile_load()
    except Exception:
        file_env = {}
    for name in names:
        if not name: continue
        val = file_env.get(name)
        if val is not None and str(val).strip() != "": return str(val)
    zhihu_keys = {"ZHIHU_ACCESS_SECRET", "ARGO_ZHIHU_ACCESS_SECRET"}
    if any(n in zhihu_keys for n in names):
        explicit_empty = any(n in zhihu_keys and n in os.environ and os.environ[n] == "" for n in names)
        if not explicit_empty:
            kc = _read_zhihu_keychain()
            if kc: return kc
    return default
_FALSY_VALUES = frozenset({"0", "false", "no", "off", "n", "disable", "disabled", "none"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "y", "t"})
def flag_value(raw: Any, default: bool = True, *, strict: bool = False) -> bool:
    """把一个开关的原始值判成布尔：空值取 default；strict 只认 _TRUE_VALUES，否则非假值即为真。

    值不是来自环境变量时（如 daemon 按请求级 env 字典判开关）走这里，真值集与 env_flag 同源。"""
    val = "" if raw is None else str(raw).strip().lower()  # None 是「没给」，不是字符串 "none"
    if val == "": return default
    if strict: return val in _TRUE_VALUES
    return val not in _FALSY_VALUES
def env_flag(name: str, default: bool = True, *, expand: bool = True, strict: bool = False) -> bool:
    """布尔环境开关的统一解析（全仓只有这一处）。"""
    return flag_value(get_env(_name_variants(name) if expand else [name]), default, strict=strict)
def sync_envfile_to_environ() -> list[str]:
    """把 ~/.config/argo/env 同步进 os.environ（只填缺失，不覆盖已有值）。"""
    try:
        file_env = _envfile_load()
    except Exception:
        return []
    injected: list[str] = []
    for k, v in file_env.items():
        cur = os.environ.get(k)
        if cur is None or cur.strip() == "": os.environ[k] = v; injected.append(k)
    return injected
def resolve_env_name(engine_id: str, logical: str = "api_key") -> list[str]:
    """返回某引擎逻辑密钥的候选环境变量名列表。"""
    aliases = KNOWN_ENV_ALIASES.get(engine_id)
    if aliases: return list(aliases)
    upper = engine_id.upper().replace("-", "_")
    if logical == "api_key": return [f"ARGO_{upper}_API_KEY", f"{upper}_API_KEY"]
    upper_logic = logical.upper(); return [f"ARGO_{upper}_{upper_logic}", f"{upper}_{upper_logic}"]
def expand_placeholders(value: Any) -> Any:
    """递归展开字符串中的 {ENV_NAME}，支持 ARGO_ 别名。"""
    if isinstance(value, str):
        def _sub(m: re.Match[str]) -> str:
            key = m.group(1)
            if key in _NON_SECRET_PLACEHOLDERS: return m.group(0)
            candidates = PLACEHOLDER_ALIASES.get(key, [f"ARGO_{key}", key]); resolved = get_env(candidates, ""); return resolved if resolved else m.group(0)
        return _PLACEHOLDER_RE.sub(_sub, value)
    if isinstance(value, list): return [expand_placeholders(v) for v in value]
    if isinstance(value, dict): return {k: expand_placeholders(v) for k, v in value.items()}
    return value
def _placeholders_in_spec(spec: dict[str, Any]) -> list[str]:
    """扫描引擎声明里的 `{ENV_NAME}` 占位符（C 层 repr + 正则，免 json.dumps 序列化）。"""
    found: list[str] = []
    for key in _PLACEHOLDER_RE.findall(repr(spec)):
        if key not in _NON_SECRET_PLACEHOLDERS and key not in found:
            found.append(key)
    return found
def required_env_for(engine_id: str, spec: dict[str, Any] | None = None) -> list[str]:
    """推断引擎必填环境变量（返回「逻辑/主推荐」名列表，用于展示与检查）。"""
    spec = spec or {}
    if engine_id in OPTIONAL_ENV_ENGINES and not spec.get("require_api_key"): return []
    explicit = spec.get("required_env")
    if explicit:
        out: list[str] = []
        for item in explicit:
            if isinstance(item, list) and item: out.append(item[0])
            elif isinstance(item, str) and item: out.append(item)
        return out
    if engine_id in KNOWN_ENV_ALIASES: return [KNOWN_ENV_ALIASES[engine_id][0]]
    type_defaults = {"exa": ["ARGO_EXA_API_KEY"], "octen": ["ARGO_OCTEN_API_KEY"], "qweather": ["ARGO_QWEATHER_KEY"]}
    t = str(spec.get("type", ""))
    if t in type_defaults: return type_defaults[t]
    placeholders = _placeholders_in_spec(spec)
    mapped: list[str] = []
    for p in placeholders: candidates = PLACEHOLDER_ALIASES.get(p, [f"ARGO_{p}", p]); mapped.append(candidates[0])
    return mapped
def missing_env_for(engine_id: str, spec: dict[str, Any] | None = None) -> list[str]:
    """返回缺失的环境变量（用候选链检查：任一候选有值即视为满足）。"""
    if spec is None:
        try:
            engines_mod = sys.modules.get("engines")
            if engines_mod is not None and hasattr(engines_mod, "get_engine_spec"): spec = engines_mod.get_engine_spec(engine_id)
            else:
                from config import get_engines, load_config
                spec = get_engines(load_config()).get(engine_id)
        except Exception:
            spec = None
    spec = spec or {}
    if engine_id in OPTIONAL_ENV_ENGINES and not spec.get("require_api_key"): return []
    missing: list[str] = []
    explicit = spec.get("required_env")
    if explicit and engine_id.startswith("grok"):
        from route_policy import GROK_ENGINES
        if engine_id in GROK_ENGINES:
            # 两组密钥分别对应不同地址，不能互相替代，也不要求同时存在。
            base = get_env(["ARGO_GROK_BASE_URL"], GROK_OFFICIAL).strip().rstrip("/")
            if base == GROK_OFFICIAL:
                if get_env(["XAI_API_KEY"]):
                    return []
                # 会员登录态（`argo grok login`）与 API key 等价，都算「凭据就绪」
                try:
                    from grok_auth import has_credentials

                    if has_credentials():
                        return []
                except ImportError:
                    pass
                return ["XAI_API_KEY"]
            if base != get_env(["ARGO_GROK_KEY_BASE_URL"]).strip().rstrip("/"):
                return ["ARGO_GROK_KEY_BASE_URL"]
            return [] if get_env(["ARGO_GROK_API_KEY"]) else ["ARGO_GROK_API_KEY"]
    if explicit:
        for item in explicit:
            if isinstance(item, list): candidates = item; display = item[0] if item else "?"
            else:
                display = str(item)
                if display in PLACEHOLDER_ALIASES: candidates = PLACEHOLDER_ALIASES[display]
                elif display.startswith("ARGO_"):
                    legacy = display[len("ARGO_"):]
                    candidates = [display, legacy]
                else:
                    candidates = [f"ARGO_{display}", display]
            if not get_env(candidates): missing.append(display)
        return missing
    if engine_id in KNOWN_ENV_ALIASES:
        aliases = KNOWN_ENV_ALIASES[engine_id]
        if not get_env(aliases): missing.append(aliases[0])
        return missing
    t = str((spec or {}).get("type", ""))
    type_map = {"exa": KNOWN_ENV_ALIASES["exa"], "octen": KNOWN_ENV_ALIASES["octen"], "qweather": KNOWN_ENV_ALIASES["qweather"]}
    if t in type_map:
        if not get_env(type_map[t]): missing.append(type_map[t][0])
        return missing
    for p in _placeholders_in_spec(spec or {}):
        candidates = PLACEHOLDER_ALIASES.get(p, [f"ARGO_{p}", p])
        if not get_env(candidates): missing.append(candidates[0])
    return missing
def env_ready(engine_id: str, spec: dict[str, Any] | None = None) -> bool: return len(missing_env_for(engine_id, spec)) == 0
_ENGINE_LIST_ENV_CACHE: dict[str, tuple[str, frozenset[str] | None]] = {}
def parse_engine_list_env(var_name: str) -> set[str] | None:
    """解析逗号分隔引擎列表；未设置返回 None。按当前原始值缓存，返回独立副本防调用方污染。"""
    raw = os.environ.get(var_name, "")
    cached = _ENGINE_LIST_ENV_CACHE.get(var_name)
    if cached is not None and cached[0] == raw:
        return set(cached[1]) if cached[1] is not None else None
    stripped = raw.strip()
    parsed = frozenset(p.strip() for p in stripped.split(",") if p.strip()) if stripped else None
    _ENGINE_LIST_ENV_CACHE[var_name] = (raw, parsed)
    return set(parsed) if parsed is not None else None
def is_engine_allowed_by_env(engine_id: str) -> bool:
    """ARGO_ENABLE_ENGINES 白名单 / ARGO_DISABLE_ENGINES 黑名单。"""
    enabled = parse_engine_list_env("ARGO_ENABLE_ENGINES"); disabled = parse_engine_list_env("ARGO_DISABLE_ENGINES")
    if disabled and engine_id in disabled: return False
    if enabled is not None and engine_id not in enabled: return False
    return True
def env_status_for(engine_id: str, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """单引擎 env 状态摘要（供 list/validate）。"""
    required = required_env_for(engine_id, spec); missing = missing_env_for(engine_id, spec)
    return {"required_env": required, "missing_env": missing, "env_ready": len(missing) == 0, "allowed_by_env": is_engine_allowed_by_env(engine_id)}
BASE_CHILD_ENV_ALLOWLIST: frozenset[str] = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "USERNAME", "SHELL",
    "TMPDIR", "TEMP", "TMP", "PWD",
    "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "TERM", "COLORTERM", "NO_COLOR",
    "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONPATH", "VIRTUAL_ENV",
    "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
    "APPDATA", "LOCALAPPDATA", "USERPROFILE", "SYSTEMROOT", "COMSPEC", "PATHEXT",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    "ARGO_STATE_DIR", "ARGO_ADMISSION_DIR", "ARGO_PROXY",
    "ARGO_ALLOW_PRIVATE_URLS", "ARGO_ENGINE_HTTP_CLIENT", "ARGO_ENV_FILE",
})
def _flatten_env_names(raw: Any) -> list[str]:
    out: list[str] = []
    if isinstance(raw, str):
        s = raw.strip()
        if s: out.append(s)
    elif isinstance(raw, (list, tuple, set, frozenset)):
        for item in raw: out.extend(_flatten_env_names(item))
    return out
def _expand_allowed_names(names: list[str]) -> frozenset[str]:
    allowed: set[str] = set()
    for name in names:
        allowed.add(name); allowed.update(_name_variants(name))
        for alias in PLACEHOLDER_ALIASES.get(name, ()): allowed.add(alias); allowed.update(_name_variants(alias))
        for ph_key, candidates in PLACEHOLDER_ALIASES.items():
            if name in candidates: allowed.add(ph_key); allowed.update(candidates)
    return frozenset(allowed)
def allowed_placeholders_for(engine_id: str, spec: dict[str, Any] | None = None) -> frozenset[str]:
    """返回单引擎被授权读取/展开的 env 变量与占位符白名单。"""
    names: list[str] = []
    if isinstance(spec, dict): names.extend(_flatten_env_names(spec.get("required_env"))); names.extend(_flatten_env_names(spec.get("allowed_env")))
    if engine_id and engine_id in KNOWN_ENV_ALIASES: names.extend(KNOWN_ENV_ALIASES[engine_id])
    return _expand_allowed_names(names)
def resolve_env_placeholders(text: str, allowed_env: frozenset[str] | set[str] | None = None, engine_id: str = "") -> str:
    """展开模板中残留的 {ENV_VAR} 占位符；传入 allowed_env 时强制白名单校验。"""
    def _sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in _NON_SECRET_PLACEHOLDERS: return get_env([f"ARGO_{key}", key], "")
        if allowed_env is not None and key not in allowed_env:
            import logging
            logging.getLogger("argo.env").warning(f"引擎 {engine_id or '?'} 模板占位符 {{{key}}} 未在 required_env/allowed_env 中声明，已阻断展开"); return ""
        candidates = PLACEHOLDER_ALIASES.get(key) or _name_variants(key); return get_env(candidates, "")
    return _PLACEHOLDER_RE.sub(_sub, text)
def build_child_env(engine_id: str, spec: dict[str, Any] | None = None, *, extra_env: dict[str, str | None] | None = None, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """构建隔离后的 CLI 子进程环境变量字典（最小基础集 + 引擎授权集）。"""
    source = base_env if base_env is not None else os.environ; allowed = allowed_placeholders_for(engine_id, spec)
    out: dict[str, str] = {}
    for k in BASE_CHILD_ENV_ALLOWLIST:
        if k in source: out[k] = source[k]
    envfile = _envfile_load() if base_env is None else {}
    for k in sorted(allowed):
        if k in source: out[k] = source[k]
        elif k in envfile and envfile[k]: out[k] = envfile[k]
    if isinstance(spec, dict):
        spec_env = spec.get("env")
        if isinstance(spec_env, dict):
            for k, v in spec_env.items():
                if v is not None: out[str(k)] = resolve_env_placeholders(str(v), allowed_env=allowed, engine_id=engine_id)
    if extra_env:
        for k, v in extra_env.items():
            if v is None: out.pop(str(k), None)
            else:
                out[str(k)] = str(v)
    return out
try:
    sync_envfile_to_environ()
except Exception:
    pass  # env 文件缺失/损坏时静默走 os.environ 现状，不阻塞 import
