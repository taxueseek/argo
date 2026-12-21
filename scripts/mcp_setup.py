#!/usr/bin/env python3
"""mcp_setup.py — Argo 多客户端 MCP 一键注入/诊断/还原（自研，零第三方依赖）"""
from __future__ import annotations
import argparse, difflib, json, os, shutil, subprocess, sys, time
from datetime import datetime
from cli_io import dumps, dumps_pretty
from pathlib import Path
from typing import Any
try:
    import yaml  # pyyaml（Argo 已有依赖）
except ImportError:  # pragma: no cover
    yaml = None
ENTRY_NAME = "argo"
CUA_ENTRY_NAME = "dsh_cua"
def _backup_dir() -> Path: return _home() / ".argo" / "mcp-backup"
def _clients_file() -> Path:
    override = os.environ.get("ARGO_CLIENTS_PATH", "").strip()
    if override: return Path(override).expanduser()
    return Path(__file__).resolve().parent.parent / "mcp" / "clients.yaml"
def load_clients() -> list[dict[str, Any]]:
    """读取 mcp/clients.yaml（声明式来源）。读取失败抛异常（fail-loud）。"""
    path = _clients_file()
    if not path.exists(): raise FileNotFoundError(f"客户端真源不存在: {path}")
    if yaml is None: raise RuntimeError("需要 pyyaml（Argo 已有依赖）")
    from yaml_load import load as _yaml_load
    data = _yaml_load(path) or {}; clients = data.get("clients") or []
    if not isinstance(clients, list) or not clients: raise ValueError(f"clients.yaml 缺少 clients 列表: {path}")
    return clients
def _home() -> Path: override = os.environ.get("ARGO_HOME_OVERRIDE", "").strip(); home = Path(override).expanduser() if override else Path.home(); return home
def _resolve(path_str: str) -> Path:
    s = path_str.strip()
    if s.startswith("{home}"): s = s.replace("{home}", str(_home()), 1)
    p = Path(s).expanduser()
    if not p.is_absolute(): p = _home() / p
    return p
def _client_config_path(client: dict[str, Any]) -> str:
    plat = sys.platform
    if plat == "darwin" and "config_path_darwin" in client: return client["config_path_darwin"]
    if plat == "win32" and "config_path_win32" in client: return client["config_path_win32"]
    if plat.startswith("linux") and "config_path_linux" in client: return client["config_path_linux"]
    return client.get("config_path", "")
def _client_detects(client: dict[str, Any]) -> list[str]:
    plat = sys.platform
    if plat == "darwin" and "detect_darwin" in client: return client["detect_darwin"]
    if plat == "win32" and "detect_win32" in client: return client["detect_win32"]
    if plat.startswith("linux") and "detect_linux" in client: return client["detect_linux"]
    return client.get("detect") or []
def detect(client: dict[str, Any]) -> bool:
    """客户端是否已安装（detect 路径任一存在）。无 detect 字段则看 config_path 父目录。"""
    detects = _client_detects(client)
    if detects: return any(_resolve(d).exists() for d in detects)
    return _resolve(_client_config_path(client)).parent.exists()
def _mcp_command(client: dict[str, Any]) -> dict[str, Any]:
    install_dir = Path(__file__).resolve().parent.parent
    env = {"PYTHONIOENCODING": "utf-8"}
    if sys.platform == "win32":
        cmd = sys.executable
        args = ["-u", str(install_dir / "scripts" / "mcp_server.py")]
    else:
        cmd = str(install_dir / "scripts" / "mcp_launch.sh")
        args = []
    cid = str(client.get("id") or "")
    if cid == "opencode":
        return {"type": "local", "command": [cmd, *args], "environment": env, "enabled": True}
    if cid == "zed":
        return {"command": {"path": cmd, "args": args, "env": env}}
    return {"command": cmd, "args": args, "env": env}
def _dsh_bin() -> str:
    """定位 dsh 可执行文件（官方要求写绝对路径）；缺失时 fail-loud。"""
    found = shutil.which("dsh")
    if not found: raise FileNotFoundError("未找到 dsh 命令：请先安装 DeepSeek Harness 并把 dsh 加入 PATH，或手动在客户端配置 dsh --profile cua-mcp")
    return str(Path(found).absolute())
def _cua_command(client: dict[str, Any]) -> dict[str, Any]:
    """DSH 自动电脑操作 MCP（dsh --profile cua-mcp）的客户端条目。

    默认 DSH_CUA_CONSENT=elicit（每个应用逐次询问）；仅当用户显式设
    DSH_CUA_CONSENT=allow 时才写入无人值守放行。形态复用 argo 条目的
    opencode/zed/通用三套 schema。
    """
    _dsh_bin()
    consent = "allow" if os.environ.get("DSH_CUA_CONSENT", "").strip().lower() == "allow" else "elicit"
    env = {"DSH_CUA_CONSENT": consent}
    if sys.platform == "win32":
        cmd, args = "cmd", ["/c", "dsh", "--profile", "cua-mcp"]
    else:
        cmd, args = _dsh_bin(), ["--profile", "cua-mcp"]
    cid = str(client.get("id") or "")
    if cid == "opencode":
        return {"type": "local", "command": [cmd, *args], "environment": env, "enabled": True}
    if cid == "zed":
        return {"command": {"path": cmd, "args": args, "env": env}}
    return {"command": cmd, "args": args, "env": env}
def backup_file(path: Path) -> Path | None:
    """写入前备份原文件（带时间戳）。成功返回备份路径，原文件不存在返回 None。"""
    if not path.exists(): return None
    backup_dir = _backup_dir(); backup_dir.mkdir(parents=True, exist_ok=True); ts = datetime.now().strftime("%Y%m%dT%H%M%S"); backup = backup_dir / f"{ts}_{path.name}"; shutil.copy2(path, backup); return backup
def list_backups(file_name: str) -> list[Path]:
    """列出某配置文件的所有历史备份（按时间倒序）。"""
    backup_dir = _backup_dir()
    if not backup_dir.exists(): return []
    return sorted((p for p in backup_dir.glob(f"*_{file_name}") if p.is_file()), key=lambda p: p.name, reverse=True)
def atomic_write(path: Path, content: str, secret: bool = False) -> None:
    """原子写文本（薄转发到 argo_paths 唯一来源）。含密钥时 0600 权限。"""
    import argo_paths
    argo_paths.atomic_write_text(path, content, mode=0o600 if secret else None)
def _json_read(path: Path) -> dict[str, Any]:
    if not path.exists(): return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise ValueError(f"配置非法 JSON（未修改）: {path}: {e}") from e
    if not isinstance(data, dict): raise ValueError(f"配置根非对象（未修改）: {path}")
    return data
def _inject_json(client: dict[str, Any], entry: dict[str, Any], entry_name: str = ENTRY_NAME) -> str:
    path = _resolve(_client_config_path(client)); config = _json_read(path); servers_key = client["servers_key"]
    if not isinstance(config.get(servers_key), dict): config[servers_key] = {}
    config[servers_key][entry_name] = entry; return dumps_pretty(config) + "\n"
def _remove_json(client: dict[str, Any], entry_name: str = ENTRY_NAME) -> str | None:
    path = _resolve(_client_config_path(client))
    if not path.exists(): return None
    config = _json_read(path); servers = config.get(client["servers_key"])
    if isinstance(servers, dict) and entry_name in servers:
        del servers[entry_name]
        return dumps_pretty(config) + "\n"
    return None
def _toml_escape(s: str) -> str: return s.replace("\\", "\\\\").replace('"', '\\"')
def _toml_block(client: dict[str, Any], entry: dict[str, Any], entry_name: str = ENTRY_NAME) -> str:
    servers_key = client["servers_key"]; lines = [f"[{servers_key}.{entry_name}]", f'command = "{_toml_escape(entry["command"])}"']; args = entry.get("args") or []
    args_repr = ", ".join(f'"{_toml_escape(a)}"' for a in args); lines.append(f"args = [{args_repr}]"); env = entry.get("env") or {}
    if env: pairs = ", ".join(f'{k} = "{_toml_escape(v)}"' for k, v in env.items()); lines.append(f"env = {{ {pairs} }}")
    return "\n".join(lines)
def _inject_toml(client: dict[str, Any], entry: dict[str, Any], entry_name: str = ENTRY_NAME) -> str:
    path = _resolve(_client_config_path(client)); existing = path.read_text(encoding="utf-8-sig") if path.exists() else ""; servers_key = client["servers_key"]; marker = f"[{servers_key}.{entry_name}]"
    if marker in existing: raise ValueError(f"TOML 已含 {entry_name} 配置（若需更新请先 undo）: {path}")
    block = _toml_block(client, entry, entry_name)
    if existing and not existing.endswith("\n"): existing += "\n\n"
    elif existing: existing += "\n"
    return existing + block + "\n"
def _remove_toml(client: dict[str, Any], entry_name: str = ENTRY_NAME) -> str | None:
    path = _resolve(_client_config_path(client))
    if not path.exists(): return None
    text = path.read_text(encoding="utf-8-sig"); servers_key = client["servers_key"]; marker = f"[{servers_key}.{entry_name}]"
    if marker not in text: return None
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i = 0; in_target = False
    while i < len(lines):
        line = lines[i]; stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"): in_target = stripped == marker
        if not in_target: out.append(line)
        i += 1
    result = "".join(out).rstrip("\n") + "\n"; return result
def _entry_present(client: dict[str, Any], entry_name: str = ENTRY_NAME) -> bool:
    path = _resolve(_client_config_path(client))
    if not path.exists(): return False
    fmt = client.get("format", "json")
    if fmt == "toml": return f"[{client['servers_key']}.{entry_name}]" in path.read_text(encoding="utf-8-sig")
    try:
        config = _json_read(path)
    except ValueError:
        return False
    servers = config.get(client["servers_key"]); return isinstance(servers, dict) and entry_name in servers
def _status_line(client: dict[str, Any], entry_name: str = ENTRY_NAME) -> str:
    id_ = client["id"]; name = client["name"]; installed = detect(client); configured = _entry_present(client, entry_name); state = (f"已配置（{entry_name} 已注入）" if configured else f"已安装（{entry_name} 未注入）" if installed else "未安装")
    return f"  {id_:<12} {name:<14} {state}"
def _get_shared_env_file() -> Path:
    override = os.environ.get("ARGO_ENV_FILE", "").strip()
    if override: return Path(override).expanduser()
    if os.environ.get("ARGO_HOME_OVERRIDE", "").strip(): return _home() / ".config" / "argo" / "env"
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA", "").strip()
        if base: return Path(base).expanduser() / "argo" / "env"
    else:
        base = os.environ.get("XDG_CONFIG_HOME", "").strip()
        if base: return Path(base).expanduser() / "argo" / "env"
    return _home() / ".config" / "argo" / "env"
def _mask_secret(val: str) -> str:
    try:
        from env_store import mask
        return mask(val)
    except ImportError:
        return "已配置" if (val or "").strip() else ""
def cmd_config(as_path: bool = False) -> None:
    env_path = _get_shared_env_file()
    if as_path: print(env_path); return
    print("Argo MCP 统一配置中心（单一真源）\n")
    print(f"  配置文件: {env_path}")
    print(f"  生效范围: 所有已注入 MCP 客户端（Cursor / Claude Code / Windsurf / Codex / DSH 等）")
    print(f"  生效机制: 热重读生效（修改文件无需重启 MCP 进程）\n")
    if not env_path.exists():
        print("  当前状态: 尚未创建配置文件。")
        print(f"  配置方法: 创建 {env_path} 并写入环境变量，例如：")
        print("    export BOCHA_API_KEY=\"sk-...\""); print("    export EXA_API_KEY=\"...\""); print("    export TAVILY_API_KEY=\"tvly-...\""); return
    try:
        from engine_env import _parse_envfile
        data = _parse_envfile(env_path.read_text(encoding="utf-8-sig"))
    except Exception:
        data = {}
    keys = sorted(k for k in data.keys() if ("KEY" in k or "SECRET" in k or "TOKEN" in k)); other_switches = sorted(k for k in data.keys() if k not in keys)
    print(f"  已配置凭证 ({len(keys)} 个):")
    if keys:
        for k in keys: print(f"    - {k:<24} : {_mask_secret(data[k])}")
    else:
        print("    （暂未配置任何引擎 API Key，当前使用 240+ 免密公开源）")
    if other_switches:
        print(f"\n  已配置行为开关 ({len(other_switches)} 个):")
        for k in other_switches: print(f"    - {k:<24} : {data[k]}")
    print(f"\n  编辑命令: vim {env_path}")
def cmd_status(clients: list[dict[str, Any]], cua: bool = False) -> None:
    entry_name = CUA_ENTRY_NAME if cua else ENTRY_NAME
    print(("DSH CUA MCP 客户端状态\n" if cua else "Argo MCP 客户端状态\n"))
    for c in clients: print(_status_line(c, entry_name))
    env_path = _get_shared_env_file()
    print(f"\n统一配置真源: {env_path} ({'已配置' if env_path.exists() else '待创建'}，所有客户端共享)")
    print("\n可用: inject [--all|--client ...] [--cua] [--dry-run] | undo [--all|--client ...] [--cua] | test [--json] [--all] | config [--path] | status [--cua]")
def _select(clients: list[dict[str, Any]], flags: list[str]) -> list[dict[str, Any]]:
    if not flags: return []
    expanded: list[str] = []
    for f in flags: expanded.extend(x.strip() for x in f.split(",") if x.strip())
    if any(x == "all" for x in expanded): return [c for c in clients if detect(c)]
    wanted = set(expanded); unknown = wanted - {c["id"] for c in clients}
    if unknown: print(f"  （忽略未知客户端: {', '.join(sorted(unknown))}）")
    return [c for c in clients if c["id"] in wanted]
def _format_unified_diff(path: Path, old_content: str, new_content: str) -> str:
    """生成写入前的 unified diff 预览（便于人工核对每行改动）。"""
    diff_lines = list(difflib.unified_diff(
        old_content.splitlines(keepends=True),
        new_content.splitlines(keepends=True),
        fromfile=f"{path} (before)",
        tofile=f"{path} (after)",
        n=2,
    ))
    return "".join(diff_lines)
def _send_and_read_ndjson(proc: subprocess.Popen[str], payload: dict[str, Any], expected_id: int, deadline: float) -> dict[str, Any]:
    """向 MCP stdio 子进程发一行 NDJSON 并读回匹配 id 的响应（带总截止时间）。"""
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"等待 JSON-RPC 响应超时（id={expected_id}）")
        if hasattr(os, "set_blocking") and sys.platform != "win32":
            import select
            ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 0.5))
            if not ready:
                if proc.poll() is not None:
                    raise RuntimeError(f"MCP 服务提前退出（code={proc.returncode}）")
                continue
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError(f"MCP 服务 EOF（id={expected_id}, code={proc.poll()}）")
        text = line.strip()
        if not text: continue
        msg = json.loads(text)
        if isinstance(msg, dict) and msg.get("id") == expected_id:
            return msg
def probe_mcp_server(
    cmd: list[str] | None = None,
    env_overrides: dict[str, str] | None = None,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """对 Argo MCP 服务执行真实 stdio 握手自检（initialize + tools/list + ping）。"""
    install_dir = Path(__file__).resolve().parent.parent
    argv = list(cmd) if cmd is not None else [sys.executable, "-u", str(install_dir / "scripts" / "mcp_server.py")]
    from engine_env import build_child_env
    extra: dict[str, str | None] = {"PYTHONIOENCODING": "utf-8"}
    if env_overrides:
        extra.update(env_overrides)
    env = build_child_env("mcp_probe", extra_env=extra)
    mode = (env.get("ARGO_MCP_TOOLS") or "core").strip().lower()
    if mode in ("", "default"): mode = "core"
    started = time.monotonic()
    deadline = started + timeout_s
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        init_resp = _send_and_read_ndjson(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "argo-mcp-test", "version": "1.0"},
                },
            },
            expected_id=1,
            deadline=deadline,
        )
        if "error" in init_resp:
            raise RuntimeError(f"initialize 返回错误: {init_resp['error']}")
        init_result = init_resp.get("result") or {}
        assert proc.stdin is not None
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n")
        proc.stdin.flush()
        tools_resp = _send_and_read_ndjson(
            proc,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            expected_id=2,
            deadline=deadline,
        )
        if "error" in tools_resp:
            raise RuntimeError(f"tools/list 返回错误: {tools_resp['error']}")
        tools = (tools_resp.get("result") or {}).get("tools") or []
        tools_json = json.dumps(tools, ensure_ascii=False)
        ping_resp = _send_and_read_ndjson(
            proc,
            {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
            expected_id=3,
            deadline=deadline,
        )
        ping_ok = "error" not in ping_resp and isinstance(ping_resp.get("result"), dict)
        elapsed_ms = round((time.monotonic() - started) * 1000)
        return {
            "ok": True,
            "mode": mode,
            "elapsed_ms": elapsed_ms,
            "protocol_version": init_result.get("protocolVersion"),
            "server_info": init_result.get("serverInfo") or {},
            "tool_count": len(tools),
            "tools": [t.get("name") for t in tools],
            "schema_chars": len(tools_json),
            "schema_bytes": len(tools_json.encode("utf-8")),
            "est_tokens": round(len(tools_json) / 3.5),
            "ping_ok": ping_ok,
        }
    except (OSError, ValueError, RuntimeError, TimeoutError, json.JSONDecodeError) as e:
        stderr_tail = ""
        if proc is not None and proc.poll() is not None and proc.stderr is not None:
            stderr_tail = proc.stderr.read().strip()[-400:]
        return {
            "ok": False,
            "mode": mode,
            "elapsed_ms": round((time.monotonic() - started) * 1000),
            "error": str(e) + (f" | stderr: {stderr_tail}" if stderr_tail else ""),
        }
    finally:
        if proc is not None:
            try:
                if proc.stdin is not None: proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
def cmd_test(as_json: bool = False, all_tools: bool = False, timeout_s: float = 15.0) -> int:
    env_overrides = {"ARGO_MCP_TOOLS": "all" if all_tools else "core"}
    result = probe_mcp_server(env_overrides=env_overrides, timeout_s=timeout_s)
    if as_json:
        print(dumps(result))
    elif result["ok"]:
        info = result["server_info"]
        print(f"Argo MCP 握手自检通过（{result['elapsed_ms']} ms）")
        print(f"  服务:   {info.get('name')} v{info.get('version')} (protocol {result['protocol_version']})")
        print(f"  模式:   {result['mode']}（工具面 {result['tool_count']} 个：{', '.join(result['tools'])}）")
        print(f"  体积:   {result['schema_bytes']} bytes / ~{result['est_tokens']} est tokens")
        print(f"  Ping:   {'ok' if result['ping_ok'] else 'failed'}")
    else:
        print(f"Argo MCP 握手自检失败（{result['elapsed_ms']} ms）: {result['error']}", file=sys.stderr)
    return 0 if result["ok"] else 1
def cmd_inject(clients: list[dict[str, Any]], flags: list[str], dry_run: bool, cua: bool = False) -> None:
    targets = _select(clients, flags)
    if not targets: print("未找到匹配的已安装客户端。可执行 status 查看，或用 --all。"); return
    entry_name = CUA_ENTRY_NAME if cua else ENTRY_NAME
    print(f"将注入 {', '.join(c['name'] for c in targets)}{' 的 DSH CUA MCP' if cua else ''} ...\n")
    for c in targets:
        path = _resolve(_client_config_path(c)); fmt = c.get("format", "json")
        try:
            entry = _cua_command(c) if cua else _mcp_command(c)
            if dry_run:
                old_content = path.read_text(encoding="utf-8-sig") if path.exists() else ""
                new_content = (_inject_toml(c, entry, entry_name) if fmt == "toml" else _inject_json(c, entry, entry_name))
                print(f"  [dry-run] {c['name']} → {path}")
                diff_text = _format_unified_diff(path, old_content, new_content)
                if diff_text:
                    for line in diff_text.splitlines():
                        print(f"    {line}")
                else:
                    print("    （无变化）")
                continue
            backup = backup_file(path); new_content = _inject_toml(c, entry, entry_name) if fmt == "toml" else _inject_json(c, entry, entry_name); atomic_write(path, new_content, secret=True); note = f"（备份 {backup.name}）" if backup else ""
            print(f"  ✔ 已注入 {c['name']} → {path} {note}")
        except (OSError, ValueError) as e:
            print(f"  ✘ {c['name']}: {e}")
    if not dry_run and not cua: env_file = _get_shared_env_file(); print(f"\n💡 提示：所有已注入客户端自动共享配置真源 {env_file}，直接在文件中配置 API Key 即全局生效，无需各客户端重复填写。")
    if cua and not dry_run: print("\n提示：dsh_cua 走 DSH 自动电脑操作（需 dsh --version ≥ 0.3.0-rc.2）；首次操作需在系统设置授予辅助功能与屏幕录制权限，默认 DSH_CUA_CONSENT=elicit 逐应用询问。")
def cmd_undo(clients: list[dict[str, Any]], flags: list[str], dry_run: bool, cua: bool = False) -> None:
    targets = _select(clients, flags)
    if not targets: print("未找到匹配的客户端。可用 status 查看，或用 --all。"); return
    entry_name = CUA_ENTRY_NAME if cua else ENTRY_NAME
    print(f"将还原 {', '.join(c['name'] for c in targets)}{' 的 DSH CUA MCP' if cua else ''} ...\n")
    for c in targets:
        path = _resolve(_client_config_path(c)); fmt = c.get("format", "json")
        try:
            if dry_run: print(f"  [dry-run] {c['name']} → 移除 {entry_name} entry" + ("" if cua else " (或从备份回滚)")); continue
            new_content = _remove_toml(c, entry_name) if fmt == "toml" else _remove_json(c, entry_name)
            if new_content is None:
                if cua:
                    print(f"  - {c['name']} 无 {entry_name} entry，无需还原")
                    continue
                backups = list_backups(path.name)
                if backups: shutil.copy2(backups[0], path); print(f"  ↺ 从备份恢复 {c['name']} → {backups[0].name}")
                else:
                    print(f"  - {c['name']} 无 argo entry，无备份可恢复")
                continue
            atomic_write(path, new_content, secret=True); print(f"  ✔ 已还原 {c['name']} → {path}")
        except (OSError, ValueError) as e:
            print(f"  ✘ {c['name']}: {e}")
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Argo 多客户端 MCP 注入/诊断/还原"); sub = parser.add_subparsers(dest="command", required=True); p_status = sub.add_parser("status", help="诊断各客户端")
    p_inject = sub.add_parser("inject", help="注入 MCP 配置"); p_inject.add_argument("--all", action="store_true", help="所有已安装客户端"); p_inject.add_argument("--client", action="append", default=[], help="指定客户端 id（可多次）")
    p_inject.add_argument("--dry-run", action="store_true", help="只预览不写"); p_inject.add_argument("--cua", action="store_true", help="改为注入 DSH 自动电脑操作 MCP（dsh_cua）而不是 argo entry")
    p_undo = sub.add_parser("undo", help="还原 MCP 配置"); p_undo.add_argument("--all", action="store_true", help="所有客户端")
    p_undo.add_argument("--client", action="append", default=[], help="指定客户端 id（可多次）"); p_undo.add_argument("--dry-run", action="store_true", help="只预览不写"); p_undo.add_argument("--cua", action="store_true", help="改为移除 DSH 自动电脑操作 MCP（dsh_cua）entry")
    p_status.add_argument("--cua", action="store_true", help="查看 DSH 自动电脑操作 MCP（dsh_cua）配置状态")
    p_config = sub.add_parser("config", help="查看跨客户端共享的 MCP 配置中心")
    p_config.add_argument("--path", action="store_true", help="仅输出配置文件绝对路径")
    p_test = sub.add_parser("test", help="对 Argo MCP 服务执行真实 JSON-RPC 握手自检")
    p_test.add_argument("--json", action="store_true", help="输出结构化 JSON 结果")
    p_test.add_argument("--all", action="store_true", help="以 ARGO_MCP_TOOLS=all 测试全量 15 工具面")
    p_test.add_argument("--timeout", type=float, default=15.0, help="握手超时秒数（默认 15）")
    args = parser.parse_args(argv)
    if args.command == "test":
        return cmd_test(as_json=args.json, all_tools=args.all, timeout_s=args.timeout)
    try:
        clients = load_clients()
    except Exception as e:
        print(f"加载客户端真源失败: {e}", file=sys.stderr)
        return 1
    if args.command == "status": cmd_status(clients, args.cua)
    elif args.command == "config": cmd_config(args.path)
    elif args.command == "inject": cmd_inject(clients, (["all"] if args.all else args.client), args.dry_run, args.cua)
    elif args.command == "undo": cmd_undo(clients, (["all"] if args.all else args.client), args.dry_run, args.cua)
    return 0
if __name__ == "__main__": raise SystemExit(main())
