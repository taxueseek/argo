#!/usr/bin/env python3
"""release_check.py — 发布一致性预检（10 秒回答「这棵树能不能发」）。"""
from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path
JSON_DECLS = (
    "package.json",
    "packages/dsh-plugin/package.json",
    "server.json",
)
README_LANGS = ("README.md", "README.zh.md", "README.ja.md", "README.ko.md", "README.es.md")
SRC_DECLS = (
    ("scripts/mcp_transport.py", r'ARGO_MCP_VERSION\s*=\s*"([^"]+)"'),
)
MACHINE_DECL_SPECS: tuple[tuple[str, str, int], ...] = (
    ("pyproject.toml", r'(?m)^version\s*=\s*"([^"]+)"', 1),
    ("package.json", r'"version":\s*"([^"]+)"', 1),
    ("packages/dsh-plugin/package.json", r'"version":\s*"([^"]+)"', 1),
    ("server.json", r'"version":\s*"([^"]+)"', 2),
    ("scripts/mcp_transport.py", r'ARGO_MCP_VERSION\s*=\s*"([^"]+)"', 1),
    ("argo_search/__init__.py", r'__version__\s*=\s*"([^"]+)"', 1),
    ("SKILL.md", r'(?m)^version:\s*(\S+)', 1),
)

def _read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")

def _safe_read(root: Path, rel: str, problems: list[str]) -> str | None:
    """读文件；缺失/不可读记一条问题而不是抛 traceback。"""
    try:
        return _read(root, rel)
    except OSError as e:
        problems.append(f"{rel}: 读取失败（{e.strerror or e}）")
        return None

def _pyproject_version(root: Path) -> str:
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', _read(root, "pyproject.toml")); return m.group(1) if m else ""

def check(root: Path) -> list[str]:
    """返回问题清单；空列表 = 一致。"""
    problems: list[str] = []
    if not (root / "pyproject.toml").is_file():
        return [f"{root} 不像 argo 检出（缺 pyproject.toml）"]
    ver = _pyproject_version(root)
    if not ver:
        return ["pyproject.toml 读不出 version（真源缺失，预检无法进行）"]
    for rel in JSON_DECLS:
        text = _safe_read(root, rel, problems)
        if text is None:
            continue
        try:
            got = str(json.loads(text).get("version") or "")
        except ValueError as e:
            problems.append(f"{rel}: JSON 解析失败（{e}）")
            continue
        if got != ver:
            problems.append(f"{rel}: {got} ≠ pyproject {ver}")
    text = _safe_read(root, "server.json", problems)
    if text is not None:
        try:
            for pkg in json.loads(text).get("packages") or []:
                got = str(pkg.get("version") or "")
                if got != ver:
                    problems.append(
                        f"server.json[{pkg.get('identifier')}]: {got} ≠ {ver}")
        except ValueError as e:
            problems.append(f"server.json: JSON 解析失败（{e}）")
    for rel, pat in SRC_DECLS:
        if not (root / rel).is_file():
            continue
        m = re.search(pat, _read(root, rel))
        if not m:
            problems.append(f"{rel}: 找不到版本声明")
        elif m.group(1) != ver:
            problems.append(f"{rel}: {m.group(1)} ≠ {ver}")
    text = _safe_read(root, "argo_search/__init__.py", problems)
    if text is not None:
        m = re.search(r'(?m)^__version__\s*=\s*"([^"]+)"', text)
        if not m:
            problems.append("argo_search/__init__.py: 找不到 __version__")
        elif m.group(1) != ver:
            problems.append(f"argo_search/__init__.py: {m.group(1)} ≠ {ver}")
    text = _safe_read(root, "SKILL.md", problems)
    if text is not None:
        m = re.search(r"(?m)^version:\s*(\S+)\s*$", text[:2000])
        if not m:
            problems.append("SKILL.md: 前置字段缺 version")
        elif m.group(1) != ver:
            problems.append(f"SKILL.md: {m.group(1)} ≠ {ver}")
    for rel in ("sub-skills/local-seek/SKILL.md", "sub-skills/argo-wide-research/SKILL.md"):
        if not (root / rel).is_file():
            continue
        text = _safe_read(root, rel, problems)
        if text is None:
            continue
        m = re.search(r"(?m)^version:\s*(\S+)\s*$", text[:2000])
        if not m:
            problems.append(f"{rel}: 前置字段缺 version")
        elif m.group(1) != ver:
            problems.append(f"{rel}: {m.group(1)} ≠ {ver}")
    for rel, title in (("references/usage.md", "Argo 详细用法"),
                       ("references/architecture.md", "Argo 架构与原理")):
        if not (root / rel).is_file():
            continue
        text = _safe_read(root, rel, problems)
        if text is not None and f"{title}（v{ver}）" not in text:
            problems.append(f"{rel}: 标题未同步到 v{ver}")
    if (root / "uv.lock").is_file():
        text = _safe_read(root, "uv.lock", problems)
        if text is not None:
            m = re.search(
                r'\[\[package\]\]\nname\s*=\s*"argo-search"\nversion\s*=\s*"([^"]+)"',
                text,
            )
            if not m:
                problems.append("uv.lock: 找不到可编辑包 argo-search 的版本块")
            elif m.group(1) != ver:
                problems.append(f"uv.lock: argo-search {m.group(1)} ≠ {ver}")
    for rel in README_LANGS:
        text = _safe_read(root, rel, problems)
        if text is None:
            continue
        if f"badge/version-{ver}-" not in text:
            problems.append(f"{rel}: 徽标不是 {ver}")
        if f"| **v{ver}** |" not in text:
            problems.append(f"{rel}: 发布记录表缺 | **v{ver}** | 行")
    notes = f"docs/RELEASE_NOTES_v{ver}.md"
    if not (root / notes).is_file():
        problems.append(f"{notes}: 发布说明不存在")
    text = _safe_read(root, "package.json", problems); files = []
    if text is not None:
        try:
            files = json.loads(text).get("files") or []
        except ValueError:
            files = []
    if notes not in files:
        problems.append(f"package.json files 白名单缺 {notes}（npm 包会缺发布说明）")
    # 历史 RELEASE_NOTES 不再要求进 npm 包（2026-12-09 收窄包体）：文件留盘供
    # 仓库查阅，包内只带当前版本发布说明（见 release.py ensure_whitelist）。
    return problems

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="发布一致性预检")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent),
                    help="检出根目录（默认本仓库）")
    args = ap.parse_args(argv); root = Path(args.root); problems = check(root)
    try:
        ver = _pyproject_version(root) or "?"
    except OSError:
        ver = "?"  # 非检出目录：check() 已记问题，这里只负责别在报错路径上再炸
    if problems:
        print(f"release_check: v{ver} 不一致，{len(problems)} 项待修：", file=sys.stderr)
        for p in problems:
            print(f"  !! {p}", file=sys.stderr)
        return 1
    print(f"release_check: v{ver} 一致（8 处机器声明 + 五语 README + 发布说明与白名单）")
    return 0
if __name__ == "__main__":
    sys.exit(main())
