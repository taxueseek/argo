#!/usr/bin/env python3
"""engine_env.py — 引擎密钥与启用策略（环境变量优先）

规范：
  - 敏感信息只走环境变量，禁止硬编码
  - 新名优先：ARGO_<ENGINE>_API_KEY / ARGO_<NAME>
  - 兼容旧名：TAVILY_API_KEY、EXA_API_KEY、QWEATHER_KEY 等
  - 启用控制：ARGO_ENABLE_ENGINES / ARGO_DISABLE_ENGINES（逗号分隔）

对外：
  resolve_env_name / get_env / expand_placeholders
  required_env_for / missing_env_for / env_ready
  parse_engine_list_env / is_engine_allowed_by_env
"""

from __future__ import annotations

import os
import re
import json
import shlex
import sys
import threading
from pathlib import Path
from typing import Any

# ── 密钥文件热读（平台惯例位置，多候选合并）─────────────────────────────────
# os.environ 优先（显式覆盖/测试注入），文件保底：进程未经 mcp_launch.sh
# 注入密钥时仍能拿到，且改文件无需重启——多候选签名缓存，任一变更即重读。
#
# 位置按平台惯例解析（候选按优先级排列）：
#   1. ARGO_ENV_FILE：显式指定，**只读这一个**，不做合并（权威覆盖）
#   2. Windows：%APPDATA%\argo\env；POSIX：$XDG_CONFIG_HOME/argo/env（若该变量设置了）
#   3. 历史路径 ~/.config/argo/env（POSIX 上它就是 XDG 默认值）
# 读取时**合并**全部候选（靠前者逐键优先），而不是只认第一个存在的文件：
# 否则「用户在 XDG 目录放了一份、历史路径还留着一份」会让一部分密钥读得到、
# 一部分读不到——那正是本仓反复踩过的「装了没通电」形态（引擎按状态层可用、
# 实际取不到 key，静默 0 结果）。
_envfile_lock = threading.Lock()
_envfile_cache: dict[str, str] = {}
_envfile_sig: tuple = ()

ENV_ENV_FILE = "ARGO_ENV_FILE"
ENV_USER_ENGINES_DIR = "ARGO_USER_ENGINES_DIR"
ENV_XDG_CONFIG = "XDG_CONFIG_HOME"
ENV_APPDATA = "APPDATA"
_LEGACY_ENVFILE = "~/.config/argo/env"
_LEGACY_USER_ENGINES_DIR = "~/.config/argo/engines"


def user_engines_dir(env: "os._Environ[str] | dict[str, str] | None" = None,
                     platform: str | None = None) -> Path:
    """用户级外置引擎目录（仓库外真源，升级不冲突、CLI/MCP/DSH/AGY 共读）。

    解析顺序与 `_envfile_paths` 同口径：
      1. ARGO_USER_ENGINES_DIR（显式指定，测试隔离与自定义目录用）
      2. 平台配置根 / argo / engines（Windows: %APPDATA%\\argo\\engines；POSIX: $XDG_CONFIG_HOME/argo/engines）
      3. ~/.config/argo/engines
    """
    env_map = os.environ if env is None else env
    explicit = str(env_map.get(ENV_USER_ENGINES_DIR) or "").strip()
    if explicit:
        return Path(os.path.expanduser(explicit))
    root = _platform_config_root(env=env_map, platform=platform)
    if root is not None:
        return root / "argo" / "engines"
    return Path(os.path.expanduser(_LEGACY_USER_ENGINES_DIR))


def _platform_config_root(env: "os._Environ[str] | dict[str, str] | None" = None,
                          platform: str | None = None) -> Path | None:
    """平台惯例的配置根（不含应用名）：Windows → %APPDATA%；其余 → $XDG_CONFIG_HOME。

    未设置对应变量时返回 None，由调用方回落到 Unix 惯例 ~/.config。抽成纯函数
    （可注入 env 与 platform）是为了能在 macOS 上直接单测 Windows 分支——否则
    「Windows 上取哪个目录」永远只有真机才能验证。
    """
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if platform.startswith("win"):
        base = str(env.get(ENV_APPDATA) or "").strip()
    else:
        base = str(env.get(ENV_XDG_CONFIG) or "").strip()
    return Path(os.path.expanduser(base)) if base else None


def _envfile_paths() -> list[Path]:
    """密钥文件的候选路径，按优先级排列（去重保序）。

    这里是**唯一**的位置解析入口：读取、签名、诊断都走它，任何新增候选都只
    改这一处（此前写死 ~/.config/argo/env，Windows 与自定义 XDG 都无处安放）。
    """
    explicit = os.environ.get(ENV_ENV_FILE, "").strip()
    if explicit:
        return [Path(os.path.expanduser(explicit))]
    cands: list[Path] = []
    root = _platform_config_root()
    if root is not None:
        cands.append(root / "argo" / "env")
    cands.append(Path(os.path.expanduser(_LEGACY_ENVFILE)))
    out: list[Path] = []
    for p in cands:
        if p not in out:
            out.append(p)
    return out


def _envfile_path() -> Path:
    """首选（最高优先级）密钥文件路径——展示与错误提示用。

    读取请用 `_envfile_paths()`：只认这一个会漏掉另一份候选里的密钥。
    """
    return _envfile_paths()[0]


def _parse_envfile(text: str) -> dict[str, str]:
    """解析 env 文件文本（export 前缀、引号、注释都按既有计算方式处理）。"""
    data: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip()
        if not k or not v:
            continue
        try:
            parts = shlex.split(v)
            val = parts[0] if parts else ""
        except ValueError:
            val = v.strip("'\"")
        data[k] = val
    return data


def _envfile_load() -> dict[str, str]:
    global _envfile_cache, _envfile_sig
    paths = _envfile_paths()
    stats: list[tuple[str, int, int]] = []
    for p in paths:
        try:
            st = p.stat()
            stats.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    sig = tuple(stats)
    with _envfile_lock:
        if sig == _envfile_sig:
            return _envfile_cache
        data: dict[str, str] = {}
        # 靠前的候选优先：先读的键不被后面的覆盖（显式覆盖 > 平台惯例 > 历史）
        for p in paths:
            try:
                # utf-8-sig 剥 BOM：Windows 记事本默认带 BOM 落盘，普通 utf-8
                # 会把首行键名读成 \ufeffKEY 而静默失效（2026-11-29 跨平台
                # 探针实锤）。无 BOM 的文件 utf-8-sig 逐字节等价。
                text = p.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for k, v in _parse_envfile(text).items():
                data.setdefault(k, v)
        _envfile_cache = data
        _envfile_sig = sig
        return data


def reset_envfile_cache() -> None:
    """清空 env 文件缓存，强制下次读取重新读盘。

    缓存内容与签名是一对状态，必须一起清。只把签名改回旧值会让本进程内的
    密钥读取**永久失效**：签名与真实文件对得上，函数就直接返回那份不属于
    该文件的缓存。2026-09-15 实测到的现场——某测试用「改签名 + 临时路径」
    强制重读，结束时只恢复签名，于是此后 get_env 再也读不到
    ~/.config/argo/env 里的任何密钥，路由把带密钥的引擎全判为不可用，
    表现为「单独跑通过、和别的测试一起跑就失败」。

    需要强制重读的调用方（测试隔离、密钥热更新）都走这里，别再各自操作
    那两个全局变量：只做一半的状态在测试里几乎看不出来，排查成本极高。
    """
    global _envfile_cache, _envfile_sig, _zhihu_keychain_cache
    with _envfile_lock:
        _envfile_cache = {}
        _envfile_sig = ()
        _zhihu_keychain_cache = None


# (monotonic 读取时刻, 值)。非空值黏进程生命周期（envfile 写回 reset 时清除，
# 与密钥轮换联动）；空值（Keychain 超时/未录入）只黏短 TTL——否则 daemon/MCP
# 长驻进程首次读失败（如安全弹窗未应答）会让知乎全族整进程判缺钥且无自愈。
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
    """跨平台读取系统凭证库中知乎官方 CLI 管理的 Access Secret（macOS Keychain / Linux secret-tool / Windows keyring）。"""
    global _zhihu_keychain_cache
    import time as _time
    with _envfile_lock:
        if _zhihu_keychain_cache is not None:
            _ts, _val = _zhihu_keychain_cache
            # 非空值长期有效；空值短 TTL 后重探（自愈对称：envfile 有签名
            # 热读，keychain 也不能黏死）
            if _val or (_time.monotonic() - _ts) < _ZHIHU_KEYCHAIN_NEG_TTL_S:
                return _val
    import shutil
    import sys
    val = ""
    try:
        import subprocess
        if sys.platform == "darwin":
            raw = subprocess.check_output(
                ["security", "find-generic-password", "-s", "zhihu-cli", "-a", "access-secret", "-w"],
                stderr=subprocess.DEVNULL, timeout=1.5,
            ).decode("utf-8", "replace")
            val = _decode_keyring_secret(raw)
        elif sys.platform.startswith("linux") and shutil.which("secret-tool"):
            raw = subprocess.check_output(
                ["secret-tool", "lookup", "service", "zhihu-cli", "account", "access-secret"],
                stderr=subprocess.DEVNULL, timeout=1.5,
            ).decode("utf-8", "replace")
            val = _decode_keyring_secret(raw)
        elif sys.platform.startswith("win"):
            try:
                import keyring  # 可选系统依赖，不强绑
                got = keyring.get_password("zhihu-cli", "access-secret")
                val = _decode_keyring_secret(got or "")
            except ImportError:
                val = ""
    except Exception:
        val = ""
    with _envfile_lock:
        _zhihu_keychain_cache = (_time.monotonic(), val)
        return val

# 引擎 → 候选环境变量（从左到右优先）
# 第一项为推荐新名（ARGO_ 前缀），后续为历史兼容名
KNOWN_ENV_ALIASES: dict[str, list[str]] = {
    "tavily": ["ARGO_TAVILY_API_KEY", "TAVILY_API_KEY"],
    "bocha": ["ARGO_BOCHA_API_KEY", "BOCHA_API_KEY"],
    "bocha_ai": ["ARGO_BOCHA_API_KEY", "BOCHA_API_KEY"],
    "brave": ["ARGO_BRAVE_API_KEY", "BRAVE_API_KEY"],
    "byted": ["ARGO_BYTED_API_KEY", "ARGO_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"],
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
    "firecrawl": ["ARGO_FIRECRAWL_API_KEY", "FIRECRAWL_API_KEY"],  # 可选（keyless 免费层）
    "weread": ["ARGO_WEREAD_API_KEY", "WEREAD_API_KEY"],  # 微信读书 Agent Gateway
    "em_miaoxiang": ["ARGO_EASTMONEY_APIKEY", "EASTMONEY_APIKEY"],  # 东财妙想（可选）
    # 腾讯元宝搜索：官方文档用的名字是 TENCENTCLOUD_WSA_APIKEY，
    # argo 推荐名在前；两个都认，便于照文档配的用户直接可用。
    "yuanbao": ["ARGO_YUANBAO_API_KEY", "TENCENTCLOUD_WSA_APIKEY",
                "YUANBAO_API_KEY"],
    # Pixiv App API 的 OAuth refresh token：缺失时引擎走匿名 Web Ajax，
    # 配了之后才切到 App API（认证后可见范围更全）。
    "pixiv": ["ARGO_PIXIV_REFRESH_TOKEN"],
}

# 占位符名 → 候选 env（用于 config 中 {TAVILY_API_KEY} 展开）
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
    "FIRECRAWL_API_KEY": ["ARGO_FIRECRAWL_API_KEY", "FIRECRAWL_API_KEY"],
    "WEREAD_API_KEY": ["ARGO_WEREAD_API_KEY", "WEREAD_API_KEY"],
    "UNPAYWALL_EMAIL": ["ARGO_UNPAYWALL_EMAIL", "UNPAYWALL_EMAIL"],
}

_PLACEHOLDER_RE = re.compile(r"\{([A-Z_][A-Z0-9_]*)\}")
# 动态生成的非密钥占位符，不算 required_env
# （UUID = engines_base._proc_uuid 的进程级一次性身份，见其 docstring）
_NON_SECRET_PLACEHOLDERS = {"QUERY", "N", "TIMESTAMP", "MODE", "DEPTH", "UUID"}

# 可选密钥：有则更好，缺失不阻断自动路由
OPTIONAL_ENV_ENGINES: set[str] = {
    "exa",          # 无 key 走官方 MCP 匿名通道（engines_builders_tech._exa_mcp_keyless）
    "github",       # GITHUB_TOKEN 仅提高限频
    "anysearch",    # ANYSEARCH_API_KEY 可选
    "firecrawl",    # FIRECRAWL_API_KEY 可选：官方免费层匿名（keyless）即可搜索
    "pixiv",        # ARGO_PIXIV_REFRESH_TOKEN 可选：无 token 走匿名 Web Ajax
}


def _name_variants(name: str) -> list[str]:
    """单个名字展开为候选链：原名 + 前缀规范名（去重保序）。

    密钥有两套写法：推荐名 `ARGO_<NAME>` 与历史裸名 `<NAME>`，用户只写其中
    一套是常态（文档推 ARGO_ 名、老集成留裸名）。所以「单名」入口必须两套
    都认——否则同一把 key 会出现「一部分读得到、一部分读不到」的分裂：
    `get_env("TINYFISH_API_KEY")` 只查裸名，而 config.yaml / ENGINE_CATALOG
    都要求配 `ARGO_TINYFISH_API_KEY`，实测结果是 fetch 渲染层被悄悄关掉
    （`_api_key()` 拿到空串）而 search 三引擎正常。
    """
    if not name:
        return []
    if name.startswith("ARGO_"):
        return [name, name[len("ARGO_"):]]
    # 裸名入参也把推荐名排前：双写不同值时全仓读到同一个值——别名表与
    # 占位表调用方都是 ARGO_ 优先，单裸名入口若裸名优先会分裂出「同一把
    # key 两种取值」（2026-11-29 跨环境探针实锤）。
    return [f"ARGO_{name}", name]


def get_env(names: str | list[str], default: str = "") -> str:
    """按优先级读取第一个非空环境变量；os.environ 优先，~/.config/argo/env
    热读保底（改文件即生效，无需重启）。

    单名字符串会展开为「前缀变体 + 原名」候选链（见 _name_variants）；显式
    列表按调用方给定顺序与内容原样使用（调用方已写全两个名字时不做二次展开，
    保持既有优先级语义）。"""
    if isinstance(names, str):
        names = _name_variants(names)
    for name in names:
        if not name:
            continue
        val = os.environ.get(name)
        if val is not None and str(val).strip() != "":
            return str(val)
    try:
        file_env = _envfile_load()
    except Exception:
        file_env = {}
    for name in names:
        if not name:
            continue
        val = file_env.get(name)
        if val is not None and str(val).strip() != "":
            return str(val)

    # 凭证回退：macOS Keychain（zhihu-cli 统一凭据托管）；显式置空 "" 时跳过回退
    zhihu_keys = {"ZHIHU_ACCESS_SECRET", "ARGO_ZHIHU_ACCESS_SECRET"}
    if any(n in zhihu_keys for n in names):
        explicit_empty = any(n in zhihu_keys and n in os.environ and os.environ[n] == "" for n in names)
        if not explicit_empty:
            kc = _read_zhihu_keychain()
            if kc:
                return kc

    return default


# 布尔开关的「关」值集合（统一定义在这一处，见 env_flag）
_FALSY_VALUES = frozenset({
    "0", "false", "no", "off", "n", "disable", "disabled", "none",
})

# 授权位的「开」值白名单（strict=True 时使用）：只有明确写出的真值算放行
_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "y", "t"})


def env_flag(name: str, default: bool = True, *, expand: bool = True,
             strict: bool = False) -> bool:
    """布尔环境开关的统一解析（全仓只有这一处）。

    此前全仓有四套互不兼容的判断规则，同一写法在不同开关上行为不同：
      - `not in ("0","false","False")`      → 不认 no/off（ARGO_FETCH_PARALLEL、
                                               ARGO_USAGE_LOG）
      - `not in ("0","false","False","no")` → 不认 off（fetch_v3 的四个开关、
                                               引擎 HTTP、robots、tinyfish、search 两处）
      - `not in {"","0","false","off","no"}` → 空串算关（recompute，语义不同）
    用户写 `ARGO_FETCH_JINA=off` 关得掉，写 `ARGO_FETCH_PARALLEL=off` 却关不掉
    ——「开关看着生效、其实没生效」是最难查的一类问题。

    判定规则：忽略大小写与首尾空白，以下算关：0/false/no/off/n/disable/disabled/none。
    未设置或值为空 → default。读取走 get_env：os.environ 优先，随后
    ~/.config/argo/env 热读——此前这些开关只认 os.environ，把开关写进 env
    文件（密钥的规范位置）是不生效的。

    expand=False 只认**字面名字**，不做别名展开。授权类开关（决定「是否放行
    一个受限动作」的开关，如 ARGO_ALLOW_RECOMPUTE）必须用它：别名展开是给
    密钥用的便利（`X_API_KEY` 与 `ARGO_X_API_KEY` 都认），一旦落在授权位上就
    变成了授权扩张——环境里任何一个工具随手设 `ALLOW_RECOMPUTE=1`（少写了
    ARGO_ 前缀的一个无关变量）就等于替用户放行了受限子进程执行脚本。授权只
    认推荐名这一条明确信号，误触不了；能力开关（超时、并发、渲染降级）继续
    保留两套写法的容忍度。

    strict=True 只认**明确写出的真值**（1/true/yes/on/y/t），其余一律算关。
    授权位必须同时用 expand=False + strict=True：默认计算方式是「非关即开」，那对
    能力开关没问题（最坏是换个行为），对授权位就是「任何拼错的值都放行」——
    `ARGO_ALLOW_RECOMPUTE=0x0`、`=maybe`、`=ture` 全都会授权。检查见
    tests/test_static_lint_gate.py（漏写任一项即报红）。
    """
    raw = get_env(_name_variants(name) if expand else [name])
    val = str(raw).strip().lower()
    if val == "":
        return default
    if strict:
        return val in _TRUE_VALUES
    return val not in _FALSY_VALUES


def sync_envfile_to_environ() -> list[str]:
    """把 ~/.config/argo/env 同步进 os.environ（只填缺失，不覆盖已有值）。

    兼容计算方式：读取方保持标准 os.environ 直读不动（含其他 AGT/客户端的
    既有集成，零改动零破坏），由入口（bin/argo / mcp_server）调用本函数
    把文件密钥「同步一份过去」。os.environ 已有变量永远优先——显式覆盖
    与测试注入不受影响。重复执行结果一致，可重复调用。
    """
    try:
        file_env = _envfile_load()
    except Exception:
        return []
    injected: list[str] = []
    for k, v in file_env.items():
        cur = os.environ.get(k)
        if cur is None or cur.strip() == "":
            os.environ[k] = v
            injected.append(k)
    return injected


def resolve_env_name(engine_id: str, logical: str = "api_key") -> list[str]:
    """返回某引擎逻辑密钥的候选环境变量名列表。"""
    aliases = KNOWN_ENV_ALIASES.get(engine_id)
    if aliases:
        return list(aliases)
    upper = engine_id.upper().replace("-", "_")
    if logical == "api_key":
        return [f"ARGO_{upper}_API_KEY", f"{upper}_API_KEY"]
    upper_logic = logical.upper()
    return [f"ARGO_{upper}_{upper_logic}", f"{upper}_{upper_logic}"]


def expand_placeholders(value: Any) -> Any:
    """递归展开字符串中的 {ENV_NAME}，支持 ARGO_ 别名。"""
    if isinstance(value, str):
        def _sub(m: re.Match[str]) -> str:
            key = m.group(1)
            if key in _NON_SECRET_PLACEHOLDERS:
                return m.group(0)
            candidates = PLACEHOLDER_ALIASES.get(key, [f"ARGO_{key}", key])
            resolved = get_env(candidates, "")
            return resolved if resolved else m.group(0)

        return _PLACEHOLDER_RE.sub(_sub, value)
    if isinstance(value, list):
        return [expand_placeholders(v) for v in value]
    if isinstance(value, dict):
        return {k: expand_placeholders(v) for k, v in value.items()}
    return value


def _placeholders_in_spec(spec: dict[str, Any]) -> list[str]:
    """从引擎 spec 中提取 {ENV} 占位符名（不含非密钥）。"""
    try:
        blob = json.dumps(spec, ensure_ascii=False, default=str)
    except Exception:
        blob = str(spec)
    found = []
    for m in _PLACEHOLDER_RE.finditer(blob):
        key = m.group(1)
        if key in _NON_SECRET_PLACEHOLDERS:
            continue
        if key not in found:
            found.append(key)
    return found


def required_env_for(engine_id: str, spec: dict[str, Any] | None = None) -> list[str]:
    """推断引擎必填环境变量（返回「逻辑/主推荐」名列表，用于展示与检查）。

    优先级：
      1. spec.required_env（显式列表，元素可以是 str 或候选列表）
      2. KNOWN_ENV_ALIASES
      3. 从 spec 占位符推断
      4. 专用 type 映射
    """
    spec = spec or {}
    if engine_id in OPTIONAL_ENV_ENGINES and not spec.get("require_api_key"):
        # 仍可在 detail 中展示 optional，但不作为 required
        return []

    explicit = spec.get("required_env")
    if explicit:
        out: list[str] = []
        for item in explicit:
            if isinstance(item, list) and item:
                out.append(item[0])
            elif isinstance(item, str) and item:
                out.append(item)
        return out

    if engine_id in KNOWN_ENV_ALIASES:
        return [KNOWN_ENV_ALIASES[engine_id][0]]

    # type 级默认
    type_defaults = {
        "exa": ["ARGO_EXA_API_KEY"],
        "octen": ["ARGO_OCTEN_API_KEY"],
        "qweather": ["ARGO_QWEATHER_KEY"],
    }
    t = str(spec.get("type", ""))
    if t in type_defaults:
        return type_defaults[t]

    placeholders = _placeholders_in_spec(spec)
    # 把占位符映射到推荐 ARGO 名
    mapped: list[str] = []
    for p in placeholders:
        candidates = PLACEHOLDER_ALIASES.get(p, [f"ARGO_{p}", p])
        mapped.append(candidates[0])
    return mapped


def missing_env_for(engine_id: str, spec: dict[str, Any] | None = None) -> list[str]:
    """返回缺失的环境变量（用候选链检查：任一候选有值即视为满足）。

    spec 未传时自取注册表侧表（get_engine_spec）：spec 声明的 required_env
    只存在侧表里，不带 spec 的调用方（paid_policy._key_ready /
    engine_dispatch 的缺失检测）此前全部看不到它——deepseek_search 因此
    在无 key 时被 paid 门判「key 就绪」插进 combo 第二位（2026-11-29 探针
    实锤）。search.py 的「UNKNOWN 裸名兜底」与 cache_guard 的「未设置」
    文本兜底都是这个盲区的下游补丁。
    """
    if spec is None:
        try:
            engines_mod = sys.modules.get("engines")
            if engines_mod is not None and hasattr(engines_mod, "get_engine_spec"):
                spec = engines_mod.get_engine_spec(engine_id)
            else:
                from config import get_engines, load_config
                spec = get_engines(load_config()).get(engine_id)
        except Exception:
            spec = None
    spec = spec or {}
    if engine_id in OPTIONAL_ENV_ENGINES and not spec.get("require_api_key"):
        return []

    missing: list[str] = []

    explicit = spec.get("required_env")
    if explicit:
        for item in explicit:
            if isinstance(item, list):
                candidates = item
                display = item[0] if item else "?"
            else:
                display = str(item)
                if display in PLACEHOLDER_ALIASES:
                    candidates = PLACEHOLDER_ALIASES[display]
                elif display.startswith("ARGO_"):
                    legacy = display[len("ARGO_"):]
                    candidates = [display, legacy]
                else:
                    candidates = [f"ARGO_{display}", display]
            if not get_env(candidates):
                missing.append(display)
        return missing

    if engine_id in KNOWN_ENV_ALIASES:
        aliases = KNOWN_ENV_ALIASES[engine_id]
        if not get_env(aliases):
            missing.append(aliases[0])
        return missing

    t = str((spec or {}).get("type", ""))
    type_map = {
        "exa": KNOWN_ENV_ALIASES["exa"],
        "octen": KNOWN_ENV_ALIASES["octen"],
        "qweather": KNOWN_ENV_ALIASES["qweather"],
    }
    if t in type_map:
        if not get_env(type_map[t]):
            missing.append(type_map[t][0])
        return missing

    for p in _placeholders_in_spec(spec or {}):
        candidates = PLACEHOLDER_ALIASES.get(p, [f"ARGO_{p}", p])
        if not get_env(candidates):
            missing.append(candidates[0])
    return missing


def env_ready(engine_id: str, spec: dict[str, Any] | None = None) -> bool:
    return len(missing_env_for(engine_id, spec)) == 0


def parse_engine_list_env(var_name: str) -> set[str] | None:
    """解析逗号分隔引擎列表；未设置返回 None。"""
    raw = os.environ.get(var_name, "").strip()
    if not raw:
        return None
    return {p.strip() for p in raw.split(",") if p.strip()}


def is_engine_allowed_by_env(engine_id: str) -> bool:
    """ARGO_ENABLE_ENGINES 白名单 / ARGO_DISABLE_ENGINES 黑名单。

    - 仅设置 ENABLE：不在名单内 → False
    - DISABLE 命中 → False
    - 都未设置 → True
    """
    enabled = parse_engine_list_env("ARGO_ENABLE_ENGINES")
    disabled = parse_engine_list_env("ARGO_DISABLE_ENGINES")
    if disabled and engine_id in disabled:
        return False
    if enabled is not None and engine_id not in enabled:
        return False
    return True


def env_status_for(engine_id: str, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """单引擎 env 状态摘要（供 list/validate）。"""
    required = required_env_for(engine_id, spec)
    missing = missing_env_for(engine_id, spec)
    return {
        "required_env": required,
        "missing_env": missing,
        "env_ready": len(missing) == 0,
        "allowed_by_env": is_engine_allowed_by_env(engine_id),
    }


# ── 子进程最小环境白名单 & 占位符作用域隔离 ──────────────────────────────────
# CLI 子进程只继承运行必需的非敏感环境变量 + 该引擎显式声明的 required_env /
# allowed_env / KNOWN_ENV_ALIASES，避免无关 API key 随 os.environ.copy() 泄露。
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
        if s:
            out.append(s)
    elif isinstance(raw, (list, tuple, set, frozenset)):
        for item in raw:
            out.extend(_flatten_env_names(item))
    return out


def _expand_allowed_names(names: list[str]) -> frozenset[str]:
    allowed: set[str] = set()
    for name in names:
        allowed.add(name)
        allowed.update(_name_variants(name))
        for alias in PLACEHOLDER_ALIASES.get(name, ()):
            allowed.add(alias)
            allowed.update(_name_variants(alias))
        for ph_key, candidates in PLACEHOLDER_ALIASES.items():
            if name in candidates:
                allowed.add(ph_key)
                allowed.update(candidates)
    return frozenset(allowed)


def allowed_placeholders_for(engine_id: str, spec: dict[str, Any] | None = None) -> frozenset[str]:
    """返回单引擎被授权读取/展开的 env 变量与占位符白名单。

    来源仅限 spec.required_env、spec.allowed_env 与 KNOWN_ENV_ALIASES[engine_id]，
    不反推模板里的 {VAR}，从而阻止 Confused Deputy 越权展开其他引擎密钥。
    """
    names: list[str] = []
    if isinstance(spec, dict):
        names.extend(_flatten_env_names(spec.get("required_env")))
        names.extend(_flatten_env_names(spec.get("allowed_env")))
    if engine_id and engine_id in KNOWN_ENV_ALIASES:
        names.extend(KNOWN_ENV_ALIASES[engine_id])
    return _expand_allowed_names(names)


def resolve_env_placeholders(
    text: str,
    allowed_env: frozenset[str] | set[str] | None = None,
    engine_id: str = "",
) -> str:
    """展开模板中残留的 {ENV_VAR} 占位符；传入 allowed_env 时强制白名单校验。"""
    def _sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in _NON_SECRET_PLACEHOLDERS:
            return get_env([f"ARGO_{key}", key], "")
        if allowed_env is not None and key not in allowed_env:
            import logging
            logging.getLogger("argo.env").warning(
                f"引擎 {engine_id or '?'} 模板占位符 {{{key}}} 未在 required_env/allowed_env 中声明，已阻断展开"
            )
            return ""
        candidates = PLACEHOLDER_ALIASES.get(key) or _name_variants(key)
        return get_env(candidates, "")

    return _PLACEHOLDER_RE.sub(_sub, text)


def build_child_env(
    engine_id: str,
    spec: dict[str, Any] | None = None,
    *,
    extra_env: dict[str, str | None] | None = None,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """构建隔离后的 CLI 子进程环境变量字典（最小基础集 + 引擎授权集）。"""
    source = base_env if base_env is not None else os.environ
    allowed = allowed_placeholders_for(engine_id, spec)
    out: dict[str, str] = {}
    for k in BASE_CHILD_ENV_ALLOWLIST:
        if k in source:
            out[k] = source[k]
    envfile = _envfile_load() if base_env is None else {}
    for k in sorted(allowed):
        if k in source:
            out[k] = source[k]
        elif k in envfile and envfile[k]:
            out[k] = envfile[k]
    if isinstance(spec, dict):
        spec_env = spec.get("env")
        if isinstance(spec_env, dict):
            for k, v in spec_env.items():
                if v is not None:
                    out[str(k)] = resolve_env_placeholders(
                        str(v), allowed_env=allowed, engine_id=engine_id
                    )
    if extra_env:
        for k, v in extra_env.items():
            if v is None:
                out.pop(str(k), None)
            else:
                out[str(k)] = str(v)
    return out


# ── CLI 入口的 env 文件自动同步 ──────────────────────────────────────────────
# MCP server 在入口显式调 sync_envfile_to_environ()；CLI 的 scripts/*.py 此前
# 没有任何同步点，导致约 22 处 os.environ 直读的 ARGO_* 开关在 CLI 下不认
# env 文件（net_proxy.py 头注记录的「MCP 同步、CLI 不同步」分裂）。放在模块
# 加载时一次性幂等同步：import 本模块的 CLI 入口即被覆盖，子进程经 environ
# 继承同样受益。os.environ 已有值永远优先——显式覆盖与测试注入不受影响；
# 与 get_env 的热读语义同源，只是把同一份数据提前灌进 environ。
try:
    sync_envfile_to_environ()
except Exception:
    pass  # env 文件缺失/损坏时静默走 os.environ 现状，不阻塞 import
