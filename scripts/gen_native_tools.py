#!/usr/bin/env python3
"""gen_native_tools.py — 从 Python 真源生成 DSH 侧两个 ESM 常量表。"""
from __future__ import annotations
import json, sys
from pathlib import Path
from cli_io import dumps_pretty
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import engine_states  # noqa: E402
from mcp_tools import TOOLS, sanitize_tool  # noqa: E402
OUT_PATH = SCRIPT_DIR.parent / "packages" / "dsh-plugin" / "dsh" / "native-tools.mjs"
_EXCLUDED = {"argo_research"}
HEADER = """\
// 本文件由 scripts/gen_native_tools.py 从 Python 真源生成 —— 勿手改；
// 改 mcp_tools.py 或 engine_states.py 后重新生成，
// tests/test_native_tools_sync.py 负责漂移门禁。
//
// 说明：
//   - NATIVE_TOOLS：description / parameters 与 MCP 模型可见 schema 完全一致
//   - allowed = parameters.properties 键序（原生侧 pickArgs 白名单）
//   - 不含 argo_research：分钟级编排不适合 CLI 单发（默认超时会中断），
//     走 MCP 形态或 wide_research 入口
//   - STATES：engine_states.py 状态词表的只读投影，按状态机分组；
//     JS 侧一律从这里取值，不再手写 ready/low/running 等字面量
//
"""
def build_native_tools() -> dict:
    out: dict[str, dict] = {}
    for tool in TOOLS:
        tool = sanitize_tool(tool); name = tool["name"]
        if name in _EXCLUDED: continue
        schema = tool["inputSchema"]
        out[name] = {"description": tool["description"], "parameters": {**schema, "additionalProperties": False}, "allowed": list(schema.get("properties", {}).keys())}
    return out
def build_states() -> dict:
    """engine_states.py 跨侧需要的词表投影（按状态机分组）。"""
    def as_enum(values) -> dict: return {v: v for v in sorted(values)}
    return {"plugin": as_enum(engine_states.PLUGIN_STATES), "daemon": as_enum(engine_states.DAEMON_STATES), "conclusionCap": as_enum(engine_states.CONCLUSION_CAP_STATUSES)}
def build_paid_engines() -> list[str]:
    """按次计费/非免费引擎清单（真源 config.yaml 的 cost_tier 与 cost_per_call）。

    DSH 侧 makeNativeTool 在 MCP 连接断开后不得对按次付费引擎单发重放（丢失响应
    不代表上游未计费）；此前 JS 侧手写 11 个引擎名，与 33 个非免费引擎漂移
    （2026-12-26 实测漏 parallel/you/octen/seltz/yuanbao/zhihu_global 等 22 个）。
    """
    from config import load_config
    engines = (load_config(include_local=False).get("engines") or {})
    paid: list[str] = []
    for name, spec in engines.items():
        if not isinstance(spec, dict): continue
        tier = str(spec.get("cost_tier") or "free").strip().lower()
        try: cpc = float(spec.get("cost_per_call") or 0)
        except (TypeError, ValueError): cpc = 0.0
        if tier != "free" or cpc > 0: paid.append(name)
    return sorted(paid)
def render(native_tools: dict, states: dict, paid_engines: list[str]) -> str: tools_body = dumps_pretty(native_tools); states_body = dumps_pretty(states); paid_body = dumps_pretty(paid_engines); return (HEADER + "export const NATIVE_TOOLS = " + tools_body + ";\n\n" + "export const STATES = " + states_body + ";\n\n" + "export const PAID_ENGINES = " + paid_body + ";\n")
def main() -> int:
    native_tools = build_native_tools(); states = build_states(); paid_engines = build_paid_engines(); rendered = render(native_tools, states, paid_engines)
    if "--check" in sys.argv:
        current = OUT_PATH.read_text(encoding="utf-8") if OUT_PATH.exists() else ""
        if current != rendered:
            print(f"FAIL: {OUT_PATH.name} 与 Python 真源漂移——请运行 " f"python3 scripts/gen_native_tools.py 重新生成", file=sys.stderr)
            return 1
        print(f"OK: {len(native_tools)} 个原生工具规格 + {len(states)} 组状态词表 + {len(paid_engines)} 个非免费引擎与真源一致")
        return 0
    OUT_PATH.write_text(rendered, encoding="utf-8"); print(f"已生成 {OUT_PATH}（{len(native_tools)} 个工具 + {len(states)} 组状态词表 + {len(paid_engines)} 个非免费引擎）"); return 0
if __name__ == "__main__": sys.exit(main())
