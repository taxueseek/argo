#!/usr/bin/env python3
"""seek_inspect.py — local-seek 精读层（文件结构大纲、符号体一跳直读、流式按行读取）。

从 seek.py 拆出：纯标准库实现，职责严格限定在「已知单文件后的局部结构与源码读取」。
支持文本与结构化 JSON 双形态输出（供 --agent / DSH 工作台直接消费）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

_AST_CODE_EXTS: frozenset[str] = frozenset({
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".java", ".kt", ".swift", ".rb", ".php", ".cs", ".scala", ".lua",
})

_DEFAULT_SKIP_DIRS: frozenset[str] = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    "target", ".trash", ".pytest_cache", ".mypy_cache", ".ruff_cache",
})

_SG_OUTLINE_CACHE: dict[str, str | None] = {}

# 探针内容：一个最小 Python 文件，用与真实调用完全相同的参数跑一次。
_SG_PROBE_SOURCE = "def argo_probe_fn(x: int) -> int:\n    return x + 1\n"


def _resolve_sg_outline() -> str | None:
    """探测本机是否装有**真能跑 outline** 的 ast-grep（>= 0.51），按 PATH 缓存。

    `outline --help` 返回 0 只证明子命令存在，不证明本项目用的那组参数能跑出
    可解析结果。2026-12-03 CI 实锤：探针放行了某个 `sg` 可执行文件，真实调用
    却返回空，目录大纲静默退回 regex，三条断言红在「装了却没用上」。探针改为
    用**同一组参数**（`--items structure --view expanded --json=stream`）在
    临时文件上跑一次，只有拿到可解析的 JSON 行才算可用。
    """
    key = os.environ.get("PATH", "")
    if key in _SG_OUTLINE_CACHE:
        return _SG_OUTLINE_CACHE[key]
    cand = None
    for name in ("ast-grep", "sg"):
        p = shutil.which(name)
        if p:
            cand = p
            break
    if not cand:
        for fb in ("/opt/homebrew/bin/ast-grep", "/usr/local/bin/ast-grep",
                   str(Path.home() / ".local" / "bin" / "ast-grep")):
            if os.path.isfile(fb) and os.access(fb, os.X_OK):
                cand = fb
                break
    _SG_OUTLINE_CACHE[key] = cand if cand and _sg_outline_works(cand) else None
    return _SG_OUTLINE_CACHE[key]


def _sg_outline_works(sg: str) -> bool:
    """用真实参数跑一次 outline，要求输出至少一行可解析的 JSON。"""
    import tempfile

    try:
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "argo_probe.py"
            probe.write_text(_SG_PROBE_SOURCE, encoding="utf-8")
            r = subprocess.run(
                [sg, "outline", "--items", "structure", "--view", "expanded",
                 "--json=stream", str(probe)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5.0,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0:
        return False
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            json.loads(line)
        except json.JSONDecodeError:
            continue
        return True
    return False


def _extract_ast_items(items: list[dict[str, Any]], total_lines: int) -> list[tuple[int, int, int, str]]:
    """将 ast-grep outline JSON items（含直接 members）展平为 [(start, end, span, sig), ...]。"""
    out: list[tuple[int, int, int, str]] = []

    def _visit(nodes: list[dict[str, Any]], prefix: str = "") -> None:
        for node in nodes:
            rng = node.get("range") or {}
            st = (rng.get("start") or {}).get("line")
            en = (rng.get("end") or {}).get("line")
            if not isinstance(st, int) or not isinstance(en, int):
                continue
            start = max(1, st + 1)
            end = min(total_lines, max(start, en + 1)) if total_lines > 0 else max(start, en + 1)
            sig = (node.get("signature") or node.get("name") or "").strip()
            if not sig:
                continue
            out.append((start, end, end - start + 1, sig))
            members = node.get("members")
            if isinstance(members, list) and members:
                _visit(members)

    _visit(items)
    out.sort(key=lambda x: (x[0], -x[2]))
    return out


def _ast_outline_entries(
    path: Path, total_lines: int, items: str = "structure"
) -> list[tuple[int, int, int, str]] | None:
    """用 ast-grep outline --json=stream 提取单文件精确 AST 结构；不可用或失败返回 None。"""
    if path.suffix.lower() not in _AST_CODE_EXTS:
        return None
    sg = _resolve_sg_outline()
    if not sg:
        return None
    eff_items = items if items in ("structure", "exports", "imports", "all") else "structure"
    try:
        proc = subprocess.run(
            [sg, "outline", "--items", eff_items, "--view", "expanded", "--json=stream", str(path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        raw_items = obj.get("items")
        if isinstance(raw_items, list):
            return _extract_ast_items(raw_items, total_lines)
    return []

_OUTLINE_RULES: dict[str, list[re.Pattern[str]]] = {
    ".py": [re.compile(r"^\s*(async\s+)?(def|class)\s+\w+")],
    ".pyi": [re.compile(r"^\s*(async\s+)?(def|class)\s+\w+")],
    ".js": [
        re.compile(r"^\s*(export\s+)?(async\s+)?(function|class)\s+\w+"),
        re.compile(r"^\s*(export\s+)?(const|let|var)\s+\w+"),
    ],
    ".jsx": [
        re.compile(r"^\s*(export\s+)?(async\s+)?(function|class)\s+\w+"),
        re.compile(r"^\s*(export\s+)?(const|let|var)\s+\w+"),
    ],
    ".ts": [
        re.compile(r"^\s*(export\s+)?(async\s+)?(function|class|interface|type|enum)\s+\w+"),
        re.compile(r"^\s*(export\s+)?(const|let|var)\s+\w+"),
    ],
    ".tsx": [
        re.compile(r"^\s*(export\s+)?(async\s+)?(function|class|interface|type|enum)\s+\w+"),
        re.compile(r"^\s*(export\s+)?(const|let|var)\s+\w+"),
    ],
    ".go": [
        re.compile(r"^\s*func\s+\w+"),
        re.compile(r"^\s*type\s+\w+\s+(struct|interface)\b"),
    ],
    ".rs": [re.compile(r"^\s*(pub\s+)?(fn|struct|enum|impl|trait|mod|type)\s+\w+")],
    ".java": [
        re.compile(r"^\s*(public|private|protected|static|\s)*(class|interface|enum)\s+\w+"),
        re.compile(r"^\s*(public|private|protected|static|\s)*[\w<>,\[\] ]+\s+\w+\s*\("),
    ],
    ".sh": [
        re.compile(r"^\s*function\s+\w+"),
        re.compile(r"^\s*[a-zA-Z_]\w*\s*\(\)\s*\{?"),
    ],
    ".bash": [
        re.compile(r"^\s*function\s+\w+"),
        re.compile(r"^\s*[a-zA-Z_]\w*\s*\(\)\s*\{?"),
    ],
    ".zsh": [
        re.compile(r"^\s*function\s+\w+"),
        re.compile(r"^\s*[a-zA-Z_]\w*\s*\(\)\s*\{?"),
    ],
    ".md": [re.compile(r"^#{1,6}\s+")],
    ".mdx": [re.compile(r"^#{1,6}\s+")],
    ".json": [re.compile(r'^\s*"[^"]+"\s*:')],
    ".yaml": [re.compile(r"^[a-zA-Z_][\w.-]*\s*:")],
    ".yml": [re.compile(r"^[a-zA-Z_][\w.-]*\s*:")],
}


def _outline_level(line: str, suffix: str) -> int:
    """返回结构行的层级：Markdown 按 # 数量，其余按前导空白长度。"""
    if suffix in (".md", ".mdx"):
        m = re.match(r"^(#{1,6})\s+", line)
        return len(m.group(1)) if m else 99
    return len(line) - len(line.lstrip(" \t"))


def _compute_outline_entries(
    lines: list[str], rules: list[re.Pattern[str]], suffix: str
) -> list[tuple[int, int, int, str]]:
    """计算文件结构项及其精确起止行 [(start, end, span, text), ...]。"""
    raw_hits = []
    is_md = suffix in (".md", ".mdx")
    fence_char = ""
    fence_len = 0
    for i, ln in enumerate(lines, 1):
        if is_md:
            stripped_lead = ln.lstrip(" ")
            lead_spaces = len(ln) - len(stripped_lead)
            if lead_spaces <= 3:
                fm = re.match(r"^(`{3,}|~{3,})", stripped_lead)
                if fm:
                    tok = fm.group(1)
                    if not fence_char:
                        fence_char, fence_len = tok[0], len(tok)
                        continue
                    if tok[0] == fence_char and len(tok) >= fence_len and not stripped_lead[len(tok):].strip():
                        fence_char, fence_len = "", 0
                        continue
            if fence_char:
                continue
        if any(r.match(ln) for r in rules):
            raw_hits.append((i, _outline_level(ln, suffix), ln.strip()))
    total = len(lines)
    entries = []
    for idx, (start, lvl, text) in enumerate(raw_hits):
        end = total
        for nxt_start, nxt_lvl, _ in raw_hits[idx + 1:]:
            if nxt_lvl <= lvl:
                end = nxt_start - 1
                break
        while end > start and not lines[end - 1].strip():
            end -= 1
        entries.append((start, end, end - start + 1, text))
    return entries


def _get_file_entries(
    p: Path, lines: list[str], items: str = "structure"
) -> tuple[list[tuple[int, int, int, str]] | None, str]:
    """统一获取单文件结构条目，返回 (entries_or_None, backend)。"""
    ast_entries = _ast_outline_entries(p, len(lines), items=items)
    if ast_entries is not None:
        return ast_entries, "ast-grep"
    suffix = p.suffix.lower()
    rules = _OUTLINE_RULES.get(suffix)
    if not rules:
        return None, "none"
    return _compute_outline_entries(lines, rules, suffix), "regex"


def _is_excluded_path(rel_parts: tuple[str, ...], skip_names: set[str], dots: bool) -> bool:
    for part in rel_parts[:-1]:
        if part in skip_names:
            return True
        if not dots and part.startswith("."):
            return True
    if not dots and rel_parts and rel_parts[-1].startswith("."):
        return True
    return False


def _outline_md_dir(
    root: Path, *, max_files: int, skip_names: set[str], dots: bool, as_json: bool
) -> tuple[str, int]:
    """扫描目录下 Markdown 文档的 H1-H2 章节大纲（跳过代码块）。"""
    md_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in skip_names and (dots or not d.startswith("."))
        )
        for fn in sorted(filenames):
            if not dots and fn.startswith("."):
                continue
            if Path(fn).suffix.lower() in (".md", ".mdx"):
                md_files.append(Path(dirpath) / fn)
                if len(md_files) >= max_files:
                    break
        if len(md_files) >= max_files:
            break

    rules = _OUTLINE_RULES[".md"]
    file_items: list[dict[str, Any]] = []
    text_lines: list[str] = []
    for fp in md_files:
        try:
            lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        entries = _compute_outline_entries(lines, rules, ".md")
        top = [(s, e, sp, t) for s, e, sp, t in entries if _outline_level(t, ".md") <= 2]
        if not top:
            top = entries[:6]
        rel = str(fp.relative_to(root))
        file_items.append({
            "path": rel,
            "total_lines": len(lines),
            "entries": [{"start": s, "end": e, "span": sp, "signature": t[:120]} for s, e, sp, t in top[:12]],
        })
        if top:
            summary = " | ".join(f"{s}-{e} {t[:40]}" for s, e, _, t in top[:6])
            more = f" (+{len(top) - 6})" if len(top) > 6 else ""
            text_lines.append(f"{rel} ({len(lines)}L): {summary}{more}")
        else:
            text_lines.append(f"{rel} ({len(lines)}L): (无标题)")

    if as_json:
        return json.dumps({
            "ok": True,
            "path": str(root),
            "kind": "directory",
            "mode": "markdown",
            "backend": "regex",
            "count": len(file_items),
            "files": file_items,
        }, ensure_ascii=False), 0
    if not text_lines:
        return f"local-seek: {root.name}/ 未找到可大纲化的文档或源码文件", 0
    head = f"local-seek: {root.name}/ 文档大纲 {len(text_lines)} 篇（H1-H2）"
    return "\n".join([head] + text_lines), 0


def outline_dir(
    path: str | Path,
    *,
    items: str = "auto",
    scope: str = "all",
    max_files: int = 30,
    excludes: list[str] | None = None,
    dots: bool = False,
    as_json: bool = False,
) -> tuple[str, int]:
    """输出目录级结构大纲：代码目录走 ast-grep 导出/依赖面，文档目录汇总 Markdown 章节。"""
    root = Path(path)
    if not root.is_dir():
        msg = f"local-seek: {path} 不是目录"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    skip_names = set(_DEFAULT_SKIP_DIRS)
    for ex in excludes or []:
        cleaned = ex.strip().strip("/").replace("*", "")
        if cleaned:
            skip_names.add(cleaned)
    cap = max(1, int(max_files))

    if scope == "doc":
        return _outline_md_dir(root, max_files=cap, skip_names=skip_names, dots=dots, as_json=as_json)

    sg = _resolve_sg_outline()
    eff_items = "exports" if items == "auto" else items
    if eff_items not in ("structure", "exports", "imports", "all"):
        eff_items = "exports"

    if sg:
        try:
            proc = subprocess.run(
                [sg, "outline", "--items", eff_items, "--json=stream", str(root)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8.0,
            )
        except (OSError, subprocess.TimeoutExpired):
            proc = None
        if proc and proc.returncode == 0:
            files_out: list[dict[str, Any]] = []
            text_lines: list[str] = []
            for raw_ln in proc.stdout.splitlines():
                raw_ln = raw_ln.strip()
                if not raw_ln:
                    continue
                try:
                    obj = json.loads(raw_ln)
                except json.JSONDecodeError:
                    continue
                fpath = Path(obj.get("path", ""))
                try:
                    rel_path = fpath.relative_to(root)
                except ValueError:
                    rel_path = fpath
                if _is_excluded_path(rel_path.parts, skip_names, dots):
                    continue
                entries = _extract_ast_items(obj.get("items") or [], total_lines=0)
                if not entries:
                    continue
                files_out.append({
                    "path": str(rel_path),
                    "language": obj.get("language", ""),
                    "entries": [
                        {"start": s, "end": e, "span": sp, "signature": sig[:120]}
                        for s, e, sp, sig in entries[:20]
                    ],
                })
                if len(files_out) >= cap:
                    break
            files_out.sort(key=lambda x: x["path"])
            if files_out:
                if as_json:
                    return json.dumps({
                        "ok": True,
                        "path": str(root),
                        "kind": "directory",
                        "mode": eff_items,
                        "backend": "ast-grep",
                        "count": len(files_out),
                        "files": files_out,
                    }, ensure_ascii=False), 0
                for fitem in files_out:
                    ents = fitem["entries"]
                    summary = " | ".join(f"{e['start']}: {e['signature'][:45]}" for e in ents[:6])
                    more = f" (+{len(ents) - 6})" if len(ents) > 6 else ""
                    text_lines.append(f"{fitem['path']}: {summary}{more}")
                head = f"local-seek: {root.name}/ 代码大纲 {len(files_out)} 文件（items={eff_items}, ast-grep）"
                return "\n".join([head] + text_lines), 0

    return _outline_md_dir(root, max_files=cap, skip_names=skip_names, dots=dots, as_json=as_json)


def outline_file(
    path: str | Path,
    *,
    as_json: bool = False,
    items: str = "auto",
    scope: str = "all",
    max_files: int = 30,
    excludes: list[str] | None = None,
    dots: bool = False,
) -> tuple[str, int]:
    """输出代码/文档文件或目录结构（单文件含精确起止行跨度），替代整文件读取。返回 (输出文本, 退出码)。"""
    p = Path(path)
    if p.is_dir():
        return outline_dir(
            p, items=items, scope=scope, max_files=max_files,
            excludes=excludes, dots=dots, as_json=as_json,
        )
    if not p.is_file():
        msg = f"local-seek: {path} 不是文件"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        msg = f"local-seek: 读取失败 {e}"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    eff_items = "structure" if items == "auto" else items
    entries, backend = _get_file_entries(p, lines, items=eff_items)
    if entries is None:
        if as_json:
            return json.dumps({
                "ok": True, "path": str(p), "total_lines": len(lines),
                "entries": [], "note": f"{p.suffix or '无扩展名'} 暂无结构规则",
            }, ensure_ascii=False), 0
        return (f"local-seek: {p.name} 共 {len(lines)} 行"
                f"（{p.suffix or '无扩展名'} 暂无结构规则）"), 0
    if as_json:
        return json.dumps({
            "ok": True,
            "path": str(p),
            "total_lines": len(lines),
            "backend": backend,
            "count": len(entries),
            "entries": [
                {"start": s, "end": e, "span": span, "signature": txt[:120]}
                for s, e, span, txt in entries
            ],
        }, ensure_ascii=False), 0
    hits = [f"{s}-{e} ({span}L): {txt[:100]}" for s, e, span, txt in entries]
    head = f"local-seek: {p.name} 结构 {len(hits)} 处 / 共 {len(lines)} 行"
    return "\n".join([head] + hits), 0


def read_symbol_body(
    path: str | Path,
    symbol_name: str,
    max_lines: int = 200,
    *,
    as_json: bool = False,
) -> tuple[str, int]:
    """按符号名一跳读取定义区间源码（带真实行号，默认 ≤ 200 行封顶）。返回 (输出文本, 退出码)。"""
    symbol_name = (symbol_name or "").strip()
    if not symbol_name:
        msg = "local-seek: --symbol-body 需要指定符号名"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    p = Path(path)
    if not p.is_file():
        msg = f"local-seek: {path} 不是文件"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        msg = f"local-seek: 读取失败 {e}"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    entries, _backend = _get_file_entries(p, lines, items="structure")
    if entries is None:
        msg = f"local-seek: {p.name} 暂无结构规则（{p.suffix or '无扩展名'}），请改用 --lines"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    pat = re.compile(r"(?<!\w)" + re.escape(symbol_name) + r"(?!\w)")
    matched = [item for item in entries if pat.search(item[3])]
    if not matched:
        low = symbol_name.lower()
        matched = [item for item in entries if low in item[3].lower()]
    if not matched:
        msg = f"local-seek: {p.name} 中未找到符号 {symbol_name!r}（可先运行 --outline 查看结构）"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1

    start, end, span, sig = matched[0]
    cap = max(1, int(max_lines))
    shown_end = min(end, start + cap - 1)
    body = [f"{i}: {lines[i - 1]}" for i in range(start, shown_end + 1)]
    if as_json:
        payload: dict[str, Any] = {
            "ok": True,
            "path": str(p),
            "symbol": symbol_name,
            "signature": sig[:160],
            "start": start,
            "end": shown_end,
            "symbol_end": end,
            "span": span,
            "total_lines": len(lines),
            "truncated": shown_end < end,
            "content": "\n".join(body),
        }
        if shown_end < end:
            payload["next_range"] = f"{shown_end + 1}-{end}"
        return json.dumps(payload, ensure_ascii=False), 0

    extra = ""
    if len(matched) > 1:
        others = ", ".join(f"{s}-{e}" for s, e, _, _ in matched[1:5])
        extra = f"；另有 {len(matched) - 1} 处同名: {others}"
    head = (
        f"local-seek: {p.name} 符号 {symbol_name} 第 {start}-{shown_end} 行"
        f"（共 {span} 行 / 文件 {len(lines)} 行{extra}）"
    )
    if shown_end < end:
        body.append(
            f"... 已截断（上限 {cap} 行），继续读取：argo seek --lines {shown_end + 1}-{end} {path}"
        )
    return "\n".join([head] + body), 0


def read_lines(path: str | Path, spec: str, *, as_json: bool = False) -> tuple[str, int]:
    """按行读取文件（单遍流式，不加载全文）。返回 (输出文本, 退出码)。"""
    m = re.fullmatch(r"(\d+)-(\d+)", spec)
    if not m:
        msg = "local-seek: --lines 格式应为 N-M（如 10-20）"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    a, b = int(m.group(1)), int(m.group(2))
    if a < 1 or b < a:
        msg = f"local-seek: 行范围无效 {spec}"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    p = Path(path)
    if not p.is_file():
        msg = f"local-seek: {path} 不是文件"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    picked, total = [], 0
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for i, ln in enumerate(f, 1):
                total = i
                if a <= i <= b:
                    picked.append(f"{i}: {ln.rstrip()}")
    except OSError as e:
        msg = f"local-seek: 读取失败 {e}"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    if a > total:
        msg = f"local-seek: {p.name} 只有 {total} 行，请求从 {a} 行开始"
        return (json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else msg), 1
    end = min(b, total)
    if as_json:
        return json.dumps({
            "ok": True,
            "path": str(p),
            "start": a,
            "end": end,
            "total_lines": total,
            "content": "\n".join(picked),
        }, ensure_ascii=False), 0
    out = [f"local-seek: {p.name} 第 {a}-{end} 行 / 共 {total} 行"]
    return "\n".join(out + picked), 0


def resolve_enclosing_block(
    path: str | Path,
    line_no: int,
    *,
    cache: dict[str, list[tuple[int, int, int, str]]] | None = None,
) -> dict[str, Any] | None:
    """一跳定位命中行所属的最小语法块（函数/类/Markdown 章节）。

    返回 {"symbol": str, "start_line": int, "end_line": int, "span": int} 或 None。
    """
    if line_no <= 0:
        return None
    p = Path(path)
    key = str(p)
    entries = cache.get(key) if cache is not None else None
    if entries is None:
        if not p.is_file():
            if cache is not None:
                cache[key] = []
            return None
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None
        entries_opt, _ = _get_file_entries(p, lines, items="structure")
        if entries_opt is None:
            if cache is not None:
                cache[key] = []
            return None
        entries = entries_opt
        if cache is not None:
            cache[key] = entries
    best: tuple[int, int, int, str] | None = None
    for start, end, span, text in entries:
        if start <= line_no <= end:
            if best is None or span < best[2]:
                best = (start, end, span, text)
    if best is None:
        return None
    return {
        "symbol": best[3],
        "start_line": best[0],
        "end_line": best[1],
        "span": best[2],
    }
