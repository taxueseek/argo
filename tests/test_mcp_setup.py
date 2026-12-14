#!/usr/bin/env python3
"""tests/test_mcp_setup.py — 多客户端 MCP 注入/还原单测（隔离 home，不碰真实配置）"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import mcp_setup as ms  # noqa: E402


class TestMcpSetupBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="argo-mcp-test-")
        # 隔离 home：配置路径 + 备份目录均落在 tmp，不污染真实 ~/.argo 与配置文件
        os.environ["ARGO_HOME_OVERRIDE"] = self.tmp
        # 保证 mcp/clients.yaml 来源可被加载（真实路径）
        os.environ["ARGO_CLIENTS_PATH"] = str(
            Path(__file__).resolve().parents[1] / "mcp" / "clients.yaml"
        )

    def tearDown(self):
        os.environ.pop("ARGO_HOME_OVERRIDE", None)
        os.environ.pop("ARGO_CLIENTS_PATH", None)


class TestSelect(TestMcpSetupBase):
    def _clients(self):
        return [
            {"id": "codex", "name": "Codex", "config_path": ".codex/config.toml",
             "servers_key": "mcp_servers", "format": "toml", "detect": [".codex"]},
            {"id": "cursor", "name": "Cursor", "config_path": ".cursor/mcp.json",
             "servers_key": "mcpServers", "format": "json", "detect": [".cursor"]},
        ]

    def test_all_selects_detected(self):
        os.makedirs(os.path.join(self.tmp, ".codex"))
        os.makedirs(os.path.join(self.tmp, ".cursor"))
        got = ms._select(self._clients(), ["all"])
        self.assertEqual({c["id"] for c in got}, {"codex", "cursor"})

    def test_comma_split(self):
        got = ms._select(self._clients(), ["codex,cursor"])
        self.assertEqual({c["id"] for c in got}, {"codex", "cursor"})

    def test_unknown_ignored(self):
        os.makedirs(os.path.join(self.tmp, ".codex"))
        got = ms._select(self._clients(), ["codex,ghost"])
        self.assertEqual({c["id"] for c in got}, {"codex"})


class TestJsonInjectRemove(TestMcpSetupBase):
    def test_inject_then_remove_preserves_siblings(self):
        cfg = Path(self.tmp) / ".cursor" / "mcp.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"mcpServers": {"other": {"url": "x"}}}), encoding="utf-8")
        client = {"id": "cursor", "config_path": ".cursor/mcp.json",
                  "servers_key": "mcpServers", "format": "json", "url_key": "url"}
        entry = {"command": "python3", "args": ["a.py"], "env": {"K": "v"}}

        new = ms._inject_json(client, entry)
        ms.atomic_write(cfg, new, secret=False)
        data = json.loads(new)
        self.assertIn("argo", data["mcpServers"])
        self.assertIn("other", data["mcpServers"])  # 兄弟保留

        removed = ms._remove_json(client)
        assert removed is not None
        data2 = json.loads(removed)
        self.assertNotIn("argo", data2["mcpServers"])
        self.assertIn("other", data2["mcpServers"])  # 兄弟保留

    def test_remove_missing_returns_none(self):
        client = {"id": "cursor", "config_path": ".cursor/mcp.json",
                  "servers_key": "mcpServers", "format": "json"}
        self.assertIsNone(ms._remove_json(client))


class TestTomlInjectRemove(TestMcpSetupBase):
    def test_toml_bom_config_roundtrip(self):
        """带 BOM 的 TOML 配置（Windows 记事本产物）注入/移除/存在判断不被 BOM 卡死。

        与密钥 envfile 的 BOM 剥离（utf-8-sig）同族：无 BOM 文件逐字节等价，
        带 BOM 文件剥头后 marker 判断与重写恢复正常，写回归一无 BOM。
        """
        cfg = Path(self.tmp) / ".codex" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("# 手写注释\nmodel = \"gpt-5\"\n", encoding="utf-8-sig")
        client = {"id": "codex", "config_path": ".codex/config.toml",
                  "servers_key": "mcp_servers", "format": "toml"}
        entry = {"command": "python3", "args": ["mcp_server.py"], "env": {}}

        self.assertFalse(ms._entry_present(client), "BOM 文件存在判断应剥 BOM 后生效")
        new = ms._inject_toml(client, entry)
        ms.atomic_write(cfg, new, secret=False)
        self.assertTrue(ms._entry_present(client))
        self.assertIn("# 手写注释", new)
        self.assertIn("[mcp_servers.argo]", new)

        removed = ms._remove_toml(client)
        assert removed is not None
        self.assertIn("# 手写注释", removed)
        self.assertNotIn("[mcp_servers.argo]", removed)

    def test_toml_preserves_comment_and_appends_block(self):
        cfg = Path(self.tmp) / ".codex" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("# 手写注释\nmodel = \"gpt-5\"\n", encoding="utf-8")
        client = {"id": "codex", "config_path": ".codex/config.toml",
                  "servers_key": "mcp_servers", "format": "toml"}
        entry = {"command": "python3", "args": ["mcp_server.py"], "env": {"PYTHONIOENCODING": "utf-8"}}

        new = ms._inject_toml(client, entry)
        ms.atomic_write(cfg, new, secret=False)
        self.assertIn("# 手写注释", new)
        self.assertIn("model = \"gpt-5\"", new)
        self.assertIn("[mcp_servers.argo]", new)
        self.assertIn("command = \"python3\"", new)

        removed = ms._remove_toml(client)
        assert removed is not None
        self.assertIn("# 手写注释", removed)
        self.assertIn("model = \"gpt-5\"", removed)
        self.assertNotIn("[mcp_servers.argo]", removed)

    def test_toml_duplicate_block_raises(self):
        cfg = Path(self.tmp) / ".codex" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("[mcp_servers.argo]\ncommand = \"x\"\n", encoding="utf-8")
        client = {"id": "codex", "config_path": ".codex/config.toml",
                  "servers_key": "mcp_servers", "format": "toml"}
        entry = {"command": "python3", "args": ["a.py"]}
        with self.assertRaises(ValueError):
            ms._inject_toml(client, entry)

    def test_toml_multi_env_single_inline_table(self):
        """多个 env 键必须合并进一个内联表。

        TOML 同键重复定义非法：旧实现每个 env 键各写一行 `env = {...}`，
        一个键时侥幸合法，第二个键起 codex 配置直接解析失败（潜伏雷）。
        """
        client = {"id": "codex", "config_path": ".codex/config.toml",
                  "servers_key": "mcp_servers", "format": "toml"}
        entry = {"command": "python3", "args": ["mcp_server.py"],
                 "env": {"PYTHONIOENCODING": "utf-8", "ARGO_STATE_DIR": "/x"}}
        block = ms._toml_block(client, entry)
        self.assertEqual(block.count("env = {"), 1, "env 内联表必须只有一行")
        self.assertIn("PYTHONIOENCODING", block)
        self.assertIn("ARGO_STATE_DIR", block)

    def test_toml_remove_no_marker_returns_none(self):
        cfg = Path(self.tmp) / ".codex" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("model = \"x\"\n", encoding="utf-8")
        client = {"id": "codex", "config_path": ".codex/config.toml",
                  "servers_key": "mcp_servers", "format": "toml"}
        self.assertIsNone(ms._remove_toml(client))


class TestBackupRestore(TestMcpSetupBase):
    def test_backup_created_and_restored(self):
        cfg = Path(self.tmp) / ".codex" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("model = \"x\"\n", encoding="utf-8")

        backup = ms.backup_file(cfg)
        self.assertIsNotNone(backup)
        self.assertTrue(backup.exists())
        # 修改后从备份恢复
        cfg.write_text("model = \"y\"\n", encoding="utf-8")
        backups = ms.list_backups("config.toml")
        self.assertGreaterEqual(len(backups), 1)
        shutil_copy = __import__("shutil")
        shutil_copy.copy2(backups[0], cfg)
        self.assertIn("model = \"x\"", cfg.read_text(encoding="utf-8"))

    def test_backup_missing_file_returns_none(self):
        self.assertIsNone(ms.backup_file(Path(self.tmp) / "nope.json"))


class TestAtomicWrite(TestMcpSetupBase):
    def test_atomic_write_creates_parent_and_content(self):
        p = Path(self.tmp) / "a" / "b" / "c.json"
        ms.atomic_write(p, '{"k":1}\n', secret=True)
        self.assertEqual(p.read_text(encoding="utf-8"), '{"k":1}\n')

    def test_atomic_write_secret_mode(self):
        p = Path(self.tmp) / "secret.json"
        if os.name == "nt":
            # Windows 的 chmod 只控制只读标志，stat 无法区分 0600 与 0666。
            # 确认真正发布的临时文件收到 0600，而不是以可写性推断 ACL。
            with patch.object(os, "chmod", wraps=os.chmod) as chmod, \
                    patch.object(os, "replace", wraps=os.replace) as replace:
                ms.atomic_write(p, "x", secret=True)
            replace.assert_called_once()
            chmod.assert_called_once_with(replace.call_args.args[0], 0o600)
            self.assertFalse(p.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
        else:
            ms.atomic_write(p, "x", secret=True)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)


class TestPlatformAndNewClients(TestMcpSetupBase):
    def test_load_all_clients_from_yaml(self):
        clients = ms.load_clients()
        ids = {c["id"] for c in clients}
        self.assertIn("claude-desktop", ids)
        self.assertIn("zed", ids)
        self.assertIn("roo-code", ids)

    def test_platform_specific_config_path_resolution(self):
        client = {
            "id": "mock-multi-os",
            "name": "Mock",
            "config_path": "fallback/cfg.json",
            "config_path_darwin": "Library/Mock/cfg.json",
            "config_path_win32": "AppData/Roaming/Mock/cfg.json",
            "config_path_linux": ".config/Mock/cfg.json",
            "servers_key": "mcpServers",
            "format": "json",
        }
        old_plat = sys.platform
        try:
            sys.platform = "darwin"
            self.assertEqual(ms._client_config_path(client), "Library/Mock/cfg.json")
            sys.platform = "win32"
            self.assertEqual(ms._client_config_path(client), "AppData/Roaming/Mock/cfg.json")
            sys.platform = "linux"
            self.assertEqual(ms._client_config_path(client), ".config/Mock/cfg.json")
        finally:
            sys.platform = old_plat

    def test_shared_env_file_resolution(self):
        old = os.environ.pop("ARGO_ENV_FILE", None)
        try:
            env_file = ms._get_shared_env_file()
            self.assertTrue(str(env_file).endswith("env"))
            self.assertIn(self.tmp, str(env_file))
        finally:
            if old is not None:
                os.environ["ARGO_ENV_FILE"] = old

    def test_home_override_beats_xdg_config(self):
        """HOME 覆盖（隔离跑）必须压过 XDG_CONFIG_HOME。

        2026-11-06 实证：CI 分片 2 里 `XDG_CONFIG_HOME` 有值，隔离用的
        `ARGO_HOME_OVERRIDE` 被它顶掉，共享 env 文件指回真实用户目录，
        用例只在含本文件的这一片红。
        """
        old = os.environ.pop("ARGO_ENV_FILE", None)
        old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = "/var/tmp/not-the-isolated-home"
        try:
            self.assertEqual(ms._get_shared_env_file(),
                             Path(self.tmp) / ".config" / "argo" / "env")
        finally:
            if old is not None:
                os.environ["ARGO_ENV_FILE"] = old
            if old_xdg is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old_xdg

    def test_cmd_config_outputs(self):
        from io import StringIO
        buf = StringIO()
        old_stdout = sys.stdout
        try:
            sys.stdout = buf
            ms.cmd_config(as_path=True)
            self.assertIn("env", buf.getvalue())
        finally:
            sys.stdout = old_stdout

    def test_opencode_and_zed_mcp_command_schemas(self):
        oc = ms._mcp_command({"id": "opencode"})
        self.assertEqual(oc["type"], "local")
        self.assertIsInstance(oc["command"], list)
        self.assertIn("environment", oc)
        zed = ms._mcp_command({"id": "zed"})
        self.assertIsInstance(zed["command"], dict)
        self.assertIn("path", zed["command"])
        self.assertIn("args", zed["command"])
        self.assertIn("env", zed["command"])


if __name__ == "__main__":
    unittest.main()
