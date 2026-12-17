#!/usr/bin/env python3
"""test_tool_surface_ratchet.py — 方案乙工具面棘轮（2026-12-17）。

工具面只减不增：len(TOOLS) 不得超过 TOOL_SURFACE_BASELINE；五个纯别名工具
不得回流模型可见面（它们已有规范入口：search 的 domain、fetch 的 mode，
execute_tool 软别名保留直接调用兼容）。新增工具须先删一并下调基线。

另钉住三侧计数同源：Python 真源、DSH 生成物（native-tools.mjs）、
DSH 设置页手写清单（client.js TOOLS）。手写清单漂移此前无人发现，
本门禁把它纳入机械对账。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from mcp_tools import LEGACY_ALIAS_TOOLS, TOOL_SURFACE_BASELINE, TOOLS  # noqa: E402


def test_tool_surface_never_grows():
    assert len(TOOLS) <= TOOL_SURFACE_BASELINE, (
        f"工具面 {len(TOOLS)} 超过基线 {TOOL_SURFACE_BASELINE}——"
        "新增工具须先删一（方案乙棘轮），或在本文件同步下调基线并说明理由"
    )


def test_legacy_aliases_stay_off_surface():
    names = {t["name"] for t in TOOLS}
    assert not (names & set(LEGACY_ALIAS_TOOLS)), (
        f"别名工具回流模型可见面：{names & set(LEGACY_ALIAS_TOOLS)}——"
        "规范入口已存在（search domain / fetch mode），旧名只走 execute_tool 转发"
    )
    assert set(LEGACY_ALIAS_TOOLS) == {
        "argo_social_search", "argo_job", "argo_pdf", "argo_article", "argo_extract",
    }


def test_native_projection_matches_surface():
    text = (ROOT / "packages" / "dsh-plugin" / "dsh" / "native-tools.mjs").read_text(encoding="utf-8")
    m = re.search(r"export const NATIVE_TOOLS = (\{.*?\n\});", text, re.S)
    assert m, "native-tools.mjs 缺少 NATIVE_TOOLS 导出"
    native_names = set(json.loads(m.group(1)))
    expected = {t["name"] for t in TOOLS} - {"argo_research"}
    assert native_names == expected, (
        f"DSH 生成物与真源漂移：缺 {sorted(expected - native_names)}，"
        f"多 {sorted(native_names - expected)}——请运行 python3 scripts/gen_native_tools.py"
    )


def test_dsh_settings_list_matches_surface():
    text = (ROOT / "packages" / "dsh-plugin" / "dsh" / "client.js").read_text(encoding="utf-8")
    m = re.search(r"const TOOLS = \[(.*?)\n    \];", text, re.S)
    assert m, "client.js 缺少手写 TOOLS 清单"
    listed = set(re.findall(r"\{ id: '(argo_[a-z_]+)'", m.group(1)))
    expected = {t["name"] for t in TOOLS} - {"argo_research"}
    assert listed == expected, (
        f"DSH 设置页清单与真源漂移：缺 {sorted(expected - listed)}，"
        f"多 {sorted(listed - expected)}——勾选项必须是当前真实工具"
    )
