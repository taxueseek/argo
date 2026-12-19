#!/usr/bin/env python3
"""mcp_audit.py — MCP 工具面自明审计（tools/list 体检）。

对应原帖提示词第 0 步「先量再改」：打印工具数、JSON 字节与粗估 token、
描述平均/最大值长度、标注覆盖、根 anyOf/oneOf 泄漏与 strict 声明缺口，
并以退出码 0/1 供门禁与发布前核对。只读，不调用任何工具、不联网。

用法：
  python3 scripts/mcp_audit.py                 # 默认 CORE 视图
  python3 scripts/mcp_audit.py --all           # 全量 15 工具
  python3 scripts/mcp_audit.py --json          # 机器可读（供 CI / 对账）
  ARGO_MCP_TOOLS=all python3 scripts/mcp_audit.py
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp_tools import listed_tools, sanitize_tool  # noqa: E402

# 标注契约（原帖第 3 项）：每个工具必须声明 readOnlyHint；破坏性仅限
# 删除/覆盖/难撤销动作。这里是审计的期待值，与 mcp_tools.ANNOTATIONS 同源对拍。
EXPECTED_ANNOTATIONS: dict[str, dict[str, Any]] = {
    "argo_search": {"readOnlyHint": True, "openWorldHint": True},
    "argo_local_search": {"readOnlyHint": True, "openWorldHint": False},
    "argo_local_read": {"readOnlyHint": True, "openWorldHint": False},
    "argo_recompute": {"readOnlyHint": False, "openWorldHint": False},
    "argo_research": {"readOnlyHint": True, "openWorldHint": True},
    "argo_evidence": {"readOnlyHint": True, "openWorldHint": True},
    "argo_clarify": {"readOnlyHint": True, "openWorldHint": False},
    "argo_crawl": {"readOnlyHint": True, "openWorldHint": True},
    "argo_fetch": {"readOnlyHint": True, "openWorldHint": True},
    "argo_screenshot": {"readOnlyHint": True, "openWorldHint": True},
    "argo_preflight": {"readOnlyHint": True, "openWorldHint": True},
    "argo_answer": {"readOnlyHint": True, "openWorldHint": True},
    "argo_watch": {"readOnlyHint": False, "openWorldHint": True},
    "argo_cite": {"readOnlyHint": True, "openWorldHint": True},
    "argo_code": {"readOnlyHint": True, "openWorldHint": True},
}

MAX_DESCRIPTION_CHARS = 250


def _rough_tokens(text: str) -> int:
    """粗估 token 数：UTF-8 字节 / 3.2（中英混排近似，量级判断用）。"""
    return max(1, round(len(text.encode("utf-8")) / 3.2))


def _root_forbidden(schema: Any) -> list[str]:
    if not isinstance(schema, dict):
        return []
    return [k for k in ("anyOf", "oneOf", "allOf") if k in schema]


def audit_tools(tools: list[dict[str, Any]]) -> dict[str, Any]:
    """对一组工具（已价 sanitized 视图）计算审计指标与问题清单。"""
    payload = json.dumps({"tools": tools}, ensure_ascii=False, separators=(",", ":"))
    descs = [str(t.get("description") or "") for t in tools]
    problems: list[str] = []
    rows: list[dict[str, Any]] = []
    for tool in tools:
        name = str(tool.get("name") or "?")
        desc = str(tool.get("description") or "")
        schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
        ann = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
        row: dict[str, Any] = {
            "name": name,
            "description_chars": len(desc),
            "props": sorted((schema.get("properties") or {}).keys()),
            "annotations": ann,
            "additionalProperties": schema.get("additionalProperties"),
            "root_forbidden": _root_forbidden(schema),
        }
        rows.append(row)
        if len(desc) > MAX_DESCRIPTION_CHARS:
            problems.append(f"{name}: 描述 {len(desc)} 字符 > {MAX_DESCRIPTION_CHARS}")
        if not ann:
            problems.append(f"{name}: 缺 annotations（客户端无法区分只读/破坏性）")
        else:
            exp = EXPECTED_ANNOTATIONS.get(name)
            if exp:
                for key, want in exp.items():
                    if ann.get(key) is not want:
                        problems.append(f"{name}: annotations.{key}={ann.get(key)!r}，期待 {want!r}")
        if row["root_forbidden"]:
            problems.append(f"{name}: inputSchema 根含 {row['root_forbidden']}（泄漏兄弟动作字段）")
        if schema.get("additionalProperties") is not False:
            problems.append(f"{name}: inputSchema.additionalProperties={schema.get('additionalProperties')!r}，期待 False（严格模式）")
    return {
        "tool_count": len(tools),
        "json_bytes": len(payload.encode("utf-8")),
        "rough_tokens": _rough_tokens(payload),
        "desc_avg_chars": round(sum(len(d) for d in descs) / len(descs), 1) if descs else 0,
        "desc_max_chars": max((len(d) for d in descs), default=0),
        "annotations_missing": sum(1 for r in rows if not r["annotations"]),
        "problems": problems,
        "tools": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Argo MCP 工具面审计（tools/list 只读体检）")
    parser.add_argument("--all", action="store_true", help="审计全量工具（等价 ARGO_MCP_TOOLS=all）")
    parser.add_argument("--core", action="store_true", help="审计默认 CORE 视图（默认）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    spec = "all" if args.all else ("core" if args.core else None)
    tools = [sanitize_tool(t) for t in listed_tools(spec)]
    report = audit_tools(tools)
    report["view"] = "all" if args.all else "core(default)"
    if args.json:
        print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    else:
        print(f"MCP 工具面审计 [{report['view']}]")
        print(f"  工具数:       {report['tool_count']}")
        print(f"  tools/list:   {report['json_bytes']} B（约 {report['rough_tokens']} tokens 粗估）")
        print(f"  描述长:       平均 {report['desc_avg_chars']} / 最大 {report['desc_max_chars']} 字符（上限 {MAX_DESCRIPTION_CHARS}）")
        print(f"  缺标注:       {report['annotations_missing']} 个")
        for row in report["tools"]:
            ann = row["annotations"] or {}
            print(f"  - {row['name']:<18} 描述 {row['description_chars']:>3} 字符  props {len(row['props']):>2}  "
                  f"readOnly={ann.get('readOnlyHint')} destructive={ann.get('destructiveHint')} openWorld={ann.get('openWorldHint')}  "
                  f"additionalProperties={row['additionalProperties']}")
        if report["problems"]:
            print("问题:")
            for p in report["problems"]:
                print(f"  ! {p}")
        else:
            print("问题: 无（标注全覆盖、根无 anyOf/oneOf、additionalProperties=false、描述达标）")
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
