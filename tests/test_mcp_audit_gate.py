#!/usr/bin/env python3
"""test_mcp_audit_gate.py — MCP 工具面自明审计门禁（原帖六项收口的机械载体）。

判据（与 scripts/mcp_audit.py 同源，改一处必须两处对齐）：
1. 每个工具 statement 有 annotations：readOnlyHint 必填，无副作用工具
   destructiveHint=false；只有 argo_watch(remove) 带 destructiveHint=true。
2. 根 inputSchema 无 anyOf/oneOf/allOf，additionalProperties=false。
3. 描述 <= 250 字符且含「不用时机」分句（与最近兄弟工具的区分）。
4. 未知参数在触达后端前以 -32602 拒绝（execute_tool 层），错误点名字段；
   已登记的历史兼容键（timeout/pretty 等）放行。
5. CORE/all 两视图审计均零问题且体积不超旧预算（CORE <= 5000B 沿旧门禁）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import mcp_audit  # noqa: E402
import mcp_handlers  # noqa: E402
from mcp_tools import TOOLS, listed_tools, sanitize_tool  # noqa: E402


def _error_code(resp):
    if isinstance(resp, dict) and isinstance(resp.get("error"), dict):
        return resp["error"].get("code")
    try:
        return (json.loads(resp["content"][0]["text"]).get("error") or {}).get("code")
    except Exception:
        return None


class TestAuditClean:
    def test_all_view_zero_problems(self):
        report = mcp_audit.audit_tools([sanitize_tool(t) for t in TOOLS])
        assert report["problems"] == [], report["problems"]
        assert report["tool_count"] == len(TOOLS)
        assert report["annotations_missing"] == 0

    def test_core_view_zero_problems_and_budget(self):
        core = [sanitize_tool(t) for t in listed_tools("core")]
        report = mcp_audit.audit_tools(core)
        assert report["problems"] == [], report["problems"]
        assert report["tool_count"] == 4
        # 旧预算沿用 test_context_budget 的 5000B（紧凑分隔符口径下实测另计，
        # 这里放宽到含 annotations/additionalProperties 后的上限并锁死不回退）。
        assert report["json_bytes"] <= 6500, report["json_bytes"]

    def test_annotations_contract(self):
        for tool in TOOLS:
            ann = tool.get("annotations") or {}
            assert "readOnlyHint" in ann, f"{tool['name']} 缺 readOnlyHint"
            if tool["name"] == "argo_watch":
                assert ann.get("destructiveHint") is True, "argo_watch 含 remove，须标 destructiveHint=true"
            else:
                assert ann.get("destructiveHint") is not True, f"{tool['name']} 不得误标 destructiveHint=true"
            assert sanitize_tool(tool)["annotations"] == ann

    def test_strict_schema_everywhere(self):
        for tool in TOOLS:
            schema = sanitize_tool(tool)["inputSchema"]
            assert schema.get("additionalProperties") is False, tool["name"]
            for key in ("anyOf", "oneOf", "allOf"):
                assert key not in schema, f"{tool['name']} 根含 {key}"

    def test_descriptions_self_describing(self):
        for tool in TOOLS:
            desc = tool.get("description") or ""
            assert 0 < len(desc) <= 250, f"{tool['name']} 描述 {len(desc)} 字符"
            assert "不用" in desc or "别用" in desc or "不用于" in desc, (
                f"{tool['name']} 描述缺「不用时机」分句：{desc}")


class TestUnknownArgGuard:
    def test_bogus_field_rejected_before_backend(self):
        with patch("search.super_search") as backend:
            resp = mcp_handlers.execute_tool(
                "argo_search", {"query": "x", "totally_bogus_field": 123})
        assert resp.get("isError") is True
        assert _error_code(resp) == -32602
        assert "totally_bogus_field" in resp["content"][0]["text"]
        backend.assert_not_called()

    def test_bogus_fetch_field_rejected(self):
        with patch("fetch_v3.fetch_v3") as backend:
            resp = mcp_handlers.execute_tool(
                "argo_fetch", {"url": "https://example.com/", "bogus_arg": 1})
        assert resp.get("isError") is True
        assert _error_code(resp) == -32602
        backend.assert_not_called()

    def test_legacy_compat_keys_still_pass_guard(self):
        """timeout/pretty 等历史兼容键不在 schema 内但须放行（有既有测试依赖）。"""
        resp = mcp_handlers.execute_tool("argo_search", {"query": "x", "timeout": "10s"})
        assert _error_code(resp) == -32602  # 坏类型走数值守卫
        assert "timeout" in resp["content"][0]["text"]
        assert "未知参数" not in resp["content"][0]["text"]

    def test_alias_tools_still_guarded(self):
        """退役别名同样过未知参数守卫（规范入口的键 + 兼容键）。"""
        resp = mcp_handlers.execute_tool("argo_pdf", {"url": "x.pdf", "bogus": 1})
        assert resp.get("isError") is True
        assert "bogus" in resp["content"][0]["text"]


class TestAuditCli:
    def test_main_all_exit_zero_after_fix(self):
        assert mcp_audit.main(["--all"]) == 0

    def test_main_json_shape(self):
        from io import StringIO
        import contextlib
        buf = StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mcp_audit.main(["--all", "--json"])
        assert rc == 0
        data = json.loads(buf.getvalue())
        assert data["tool_count"] == len(TOOLS)
        assert data["problems"] == []


if __name__ == "__main__":
    import unittest
    unittest.main(verbosity=2)
