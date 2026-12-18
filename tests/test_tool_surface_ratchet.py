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


# 第四、五侧（2026-12-18）：模型实际读到的指引面。6ab17843 退役五个别名时只同步了
# 上面三侧，漏了 plan.py 的运行时建议与四份现行文档——`argo plan` 仍在建议模型调用
# tools/list 里已不存在的 argo_pdf。退役说明的真源只有 references/operations.md，
# 其余现行指引一律不得出现退役名。
_GUIDANCE_FILES = (
    "AGENT_INSTALL_GUIDE.md", "docs/ARGO_INTRO.md", "references/architecture.md",
    "references/engines.md", "SKILL.md",
    "README.md", "README.zh.md", "README.es.md", "README.ja.md", "README.ko.md",
)
_RETIRED_RE = re.compile(r"\b(" + "|".join(sorted(LEGACY_ALIAS_TOOLS)) + r")\b")
_TOOL_TOKEN_RE = re.compile(r"\bargo_[a-z_]+\b")


def test_retired_aliases_absent_from_live_guidance():
    files = [ROOT / rel for rel in _GUIDANCE_FILES]
    files += sorted((ROOT / "sub-skills").glob("*/SKILL.md"))
    offenders = {}
    for path in files:
        hit = sorted(set(_RETIRED_RE.findall(path.read_text(encoding="utf-8"))))
        if hit:
            offenders[str(path.relative_to(ROOT))] = hit
    assert not offenders, (
        f"现行指引仍在教模型用已退役的工具：{offenders}——"
        "改用 argo_search 的 domain / argo_fetch 的 mode；退役说明只留在 references/operations.md"
    )


def test_doc_tool_lists_match_surface():
    """三份逐一点名工具的清单必须与真源同集合同计数。"""
    tools = {t["name"] for t in TOOLS}
    text = (ROOT / "AGENT_INSTALL_GUIDE.md").read_text(encoding="utf-8")
    m = re.search(r"### MCP 工具（(\d+) 个）(.*?)(?=\n### |\Z)", text, re.S)
    assert m, "AGENT_INSTALL_GUIDE.md 缺少「### MCP 工具（N 个）」小节"
    assert int(m.group(1)) == len(tools), (
        f"安装指引写 {m.group(1)} 个工具，真源 {len(tools)} 个"
    )
    named = set(_TOOL_TOKEN_RE.findall(m.group(2)))
    assert named == tools, (
        f"安装指引工具清单与真源漂移：多 {sorted(named - tools)}，缺 {sorted(tools - named)}"
    )

    text = (ROOT / "docs" / "ARGO_INTRO.md").read_text(encoding="utf-8")
    m = re.search(r"全量 (\d+) 个按需开启.*?全量清单：(.*?)。\n", text, re.S)
    assert m, "docs/ARGO_INTRO.md 缺少「全量 N 个按需开启 … 全量清单：」一句"
    assert int(m.group(1)) == len(tools), (
        f"介绍页写 {m.group(1)} 个工具，真源 {len(tools)} 个"
    )
    named = set(_TOOL_TOKEN_RE.findall(m.group(2)))
    assert named == tools, (
        f"介绍页全量清单与真源漂移：多 {sorted(named - tools)}，缺 {sorted(tools - named)}"
    )

    text = (ROOT / "references" / "architecture.md").read_text(encoding="utf-8")
    m = re.search(r"## MCP 工具契约(.*?)(?=\n## |\Z)", text, re.S)
    assert m, "references/architecture.md 缺少「## MCP 工具契约」一节"
    first_col = [line.strip().strip("|").split("|")[0].strip()
                 for line in m.group(1).splitlines() if line.lstrip().startswith("|")]
    named = set(_TOOL_TOKEN_RE.findall("\n".join(first_col)))
    assert named <= tools, f"工具契约表列出了不存在的工具：{sorted(named - tools)}"


def test_plan_handoff_suggests_only_visible_tools():
    """`argo plan` 的交接建议只能指向模型看得见的工具或已登记的 CLI 子命令。"""
    import plan

    allowed = {t["name"] for t in TOOLS} | set(plan.CLI_HANDOFF_COMMANDS)
    bad = {}
    for url in ("https://docs.python.org/3/", "https://arxiv.org/pdf/1706.03762",
                "https://example.com/a.pdf?x=1", "https://x.com/jack/status/20"):
        for item in plan.build_plan(url, input_kind="auto")["handoff"]["suggested_tools"]:
            if re.match(r"[a-z_]+", item).group(0) not in allowed:
                bad.setdefault(url, []).append(item)
    assert not bad, f"交接建议里有模型看不见的工具：{bad}"
