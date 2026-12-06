#!/usr/bin/env python3
"""mcp_server.py — Argo MCP 服务入口（P2-4 拆分后为聚合薄壳）"""
from __future__ import annotations
import json, os
import subprocess  # noqa: F401  — 兼容面：测试 monkeypatch mcp_server.subprocess.run
import sys
from mcp_handlers import (_module_cache, _compact_research_result, _compact_search_result, _dumps, _resolve_research_profile, _search_social_platforms, execute_tool)
from mcp_tools import TOOLS
from mcp_transport import handle_rpc, run_stdio
__all__ = ["TOOLS", "execute_tool", "handle_rpc", "run_stdio", "_module_cache", "_compact_search_result", "_compact_research_result", "_dumps", "_resolve_research_profile", "_search_social_platforms"]
def test_mode():
    """本地测试。"""
    print("=== Argo MCP 工具测试 ===\n"); print("--- argo_search 测试（fast模式）---")
    result = execute_tool("argo_search", {"query": "Python async best practices", "max_results": 3, "depth": "fast", "mode": "fast"})
    print(result["content"][0]["text"][:500])
    print(); argo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); print("--- argo_local_search 测试 ---")
    result = execute_tool("argo_local_search", {"query": "数据抓取", "path": argo_root, "max_results": 3})
    print(result["content"][0]["text"][:500])
    print(); print("--- clarify 测试 ---")
    result = execute_tool("argo_clarify", {"query": "Python 吞苹果 兼容吗"})
    print(result["content"][0]["text"][:500])
    print(); print("--- research 测试（fast模式）---")
    result = execute_tool("argo_research", {"query": "React Server Components 2025 生产环境案例", "num_sub_queries": 2, "max_results": 3, "depth": "fast", "mode": "fast"})
    text = result["content"][0]["text"]
    print(text[:500])
    print(); print("--- evidence 测试 ---")
    sample_results = json.dumps({"results": [{"title": "Python docs", "url": "https://docs.python.org", "snippet": "Official Python documentation", "source": "wikipedia", "score": 0.9}, {"title": "Some blog", "url": "https://random-blog.com/python", "snippet": "Python tutorial", "source": "byted", "score": 0.6}]})
    result = execute_tool("argo_evidence", {"query": "Python tutorial", "results_json": sample_results})
    print(result["content"][0]["text"][:500])
def call_mode(tool: str, payload: str) -> int:
    """CLI 单发（--call <tool> '<json-args>'）。"""
    try:
        arguments = json.loads(payload) if payload.strip() else {}
    except json.JSONDecodeError as e:
        print(_dumps({"error": f"invalid --call payload: {e}"}))
        return 2
    if not isinstance(arguments, dict):
        print(_dumps({"error": "--call payload must be a JSON object"}))
        return 2
    result = execute_tool(tool, arguments); print(_dumps(result)); is_error = bool(result.get("isError")) or (isinstance(result.get("error"), dict) and "content" not in result); return 1 if is_error else 0
def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not sys.flags.utf8_mode and os.name == "nt":
        import subprocess as _sp
        _rc = _sp.run([sys.executable, "-X", "utf8", __file__, *args], env={**os.environ, "PYTHONUTF8": "1"}).returncode
        return _rc
    try:
        from engine_env import sync_envfile_to_environ
        sync_envfile_to_environ()
    except Exception as e:
        import logging
        logging.getLogger("unified_search").warning("env 文件同步失败（%s）：依赖密钥的引擎可能静默返回空——" "请检查 ~/.config/argo/env 的权限与格式", e)
    _skip = 0
    for _a in args:
        if _skip: _skip -= 1; continue
        if _a == "--call":
            _skip = 2  # 工具名与 JSON payload 是它的操作数
            continue
        if _a.startswith("-") and _a != "--test":
            print(_dumps({"error": f"未知参数: {_a}（支持 --test / --call <tool> [json]；无参数 = stdio 服务）"}))
            return 2
    if "--test" in args: test_mode(); return 0
    elif "--call" in args:
        _i = args.index("--call"); _tool = args[_i + 1] if len(args) > _i + 1 else ""
        if not _tool:
            print(_dumps({"error": "usage: mcp_server.py --call <tool> [json-args]"}))
            return 2
        _payload = args[_i + 2] if len(args) > _i + 2 else "{}"; return call_mode(_tool, _payload)
    else:
        run_stdio(); return 0
if __name__ == "__main__": sys.exit(main())
