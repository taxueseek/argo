#!/usr/bin/env python3
"""code_cli.py — argo code 子命令：qa / doc / snippet 三模式代码搜索。"""
from __future__ import annotations

import argparse
import sys
from cli_io import dumps, ensure_utf8_stdio


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="argo code", description="代码搜索门面：qa 排障问答、doc 文档说明、snippet 真实源码；支持过滤与二跳读取")
    p.add_argument("mode", choices=("qa", "doc", "snippet"), help="qa=问题排障，doc=文档与 README，snippet=真实源码")
    p.add_argument("query", help="搜索词；snippet 模式建议传代码片段、符号或正则")
    p.add_argument("--repo", default="", help="限定仓库（owner/repo）；qa/doc 映射为库作用域，snippet 为源码过滤")
    p.add_argument("--library", default="", help="限定库名或 owner/repo（仅 qa/doc；与 --repo 二选一）")
    p.add_argument("--lang", default="", help="限定编程语言（仅 snippet），如 Python")
    p.add_argument("--path", default="", help="限定文件或目录路径（仅 snippet），如 src/components/")
    p.add_argument("--regex", action="store_true", help="snippet 模式按正则匹配（默认字面或自动识别）")
    p.add_argument("--full", action="store_true", help="二跳读取全文（AnySearch read_id 或 GitHub raw）")
    p.add_argument("--max-results", "-n", type=int, default=5, help="返回条数（1-10，默认 5）")
    p.add_argument("--timeout", type=float, default=None, help="单引擎超时秒数")
    p.add_argument("--json", action="store_true", help="JSON 输出")
    return p


def _format_text(payload: dict) -> str:
    lines = [f"[{payload.get('mode')}] {payload.get('query')} — {payload.get('count', 0)} 条（outcome={payload.get('outcome')}）"]
    for i, r in enumerate(payload.get("results") or [], 1):
        lines.append(f"{i}. {r.get('title', '')}")
        if r.get("url"): lines.append(f"   {r['url']}")
        if r.get("snippet"): lines.append(f"   {str(r['snippet']).replace(chr(10), ' ')[:300]}")
        if r.get("full_content"): lines.append(f"   [全文 {len(str(r['full_content']))} 字，来源 {r.get('context_source', '')}]")
    for e in payload.get("errors") or []:
        lines.append(f"! {e.get('engine', '?')}: {e.get('error', '')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    from code_search import search_code
    try:
        payload = search_code(
            args.mode, args.query,
            repo=args.repo or None, lang=args.lang or None, path=args.path or None,
            library=args.library or None, regex=args.regex, full=args.full,
            n=args.max_results, timeout=args.timeout,
        )
    except ValueError as e:
        if args.json: print(dumps({"outcome": "error", "error": str(e)}))
        else: print(f"错误：{e}", file=sys.stderr)
        return 2
    print(dumps(payload) if args.json else _format_text(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
