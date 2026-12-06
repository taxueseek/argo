#!/usr/bin/env python3
"""template_cli.py — argo template 子命令：查询模板的发现、展开与执行。"""
from __future__ import annotations
import argparse, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cli_io import dumps  # noqa: E402
from query_templates import (  # noqa: E402
    TemplateError, expand, get_template, list_templates, load_templates)
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
_COMMAND_SCRIPTS = {"search": ("search.py", ["--json"]), "x-search": ("x_search.py", [])}
def _run_list(registry: dict, as_json: bool) -> int:
    rows = list_templates(registry)
    if as_json: print(dumps(rows)); return 0
    if not rows: print("（注册表为空）"); return 0
    cur = None
    for t in rows:
        if t["category"] != cur: cur = t["category"]; print(f"\n{cur}")
        print(f"  {t['id']:<20} {t['description']}")
    print(f"\n共 {len(rows)} 个模板。展开看命令：argo template <id> --dry-run"); return 0
def _run_template(tid: str, adds: list[str], dry_run: bool, as_json: bool, forwarded: list[str], registry: dict) -> int:
    t = get_template(registry, tid); query = expand(t, adds); command = t["command"]; script, defaults = _COMMAND_SCRIPTS[command]
    if dry_run:
        if as_json: print(dumps({"id": tid, "command": command, "query": query, "script": script}))
        else:
            print(f"# 模板: {tid}  →  {command}")
            print(query)
        return 0
    argv = [sys.executable, os.path.join(SCRIPTS_DIR, script)]; argv += defaults + [query] + forwarded; proc = subprocess.run(argv, encoding="utf-8", errors="replace", timeout=120); return proc.returncode
def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(prog="argo template", description="查询模板：命名好的检索模式，一步展开并执行", epilog="示例：\n" "  argo template --list\n" "  argo template ai_model_release --add \"GPT-5\" -n 20\n" "  argo template ai_zh --sort top --json", formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("template", nargs="?", help="模板 id（见 --list）"); ap.add_argument("--list", action="store_true", help="列出全部模板"); ap.add_argument("--dry-run", action="store_true", help="只打印展开后的命令与查询串，不执行")
    ap.add_argument("--add", action="append", default=[], metavar="词", help="追加检索词（可多次；空格即 AND），与模板 query 组合"); ap.add_argument("--json", action="store_true", help="JSON 输出"); args, forwarded = ap.parse_known_args(argv)
    try:
        registry = load_templates()
    except TemplateError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    if args.list: return _run_list(registry, args.json)
    if not args.template: ap.print_help(); return 1
    fwd = list(forwarded)
    if args.json: fwd.append("--json")
    try:
        return _run_template(args.template, args.add, args.dry_run, args.json, fwd, registry)
    except TemplateError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
if __name__ == "__main__": sys.exit(main())
