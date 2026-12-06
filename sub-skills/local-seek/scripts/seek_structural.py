#!/usr/bin/env python3
"""seek_structural.py — 结构搜索的规则表与 ast-grep 精确检索（AST 优先，rg 回落）。"""
from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
_SG_CANDIDATES = ("ast-grep", "sg")
_DEF_KEYWORDS = {
    "def", "class", "function", "func", "fn", "type",
    "except", "catch", "try", "return",
}
_DEF_MODIFIERS = {
    "async", "export", "pub", "public", "private", "protected", "static",
    "default", "final", "abstract", "open", "inline", "extern",
}
_EXT_TO_LANG = {
    "py": "py", "pyi": "py",
    "js": "js", "jsx": "js",
    "ts": "ts", "tsx": "tsx",
    "go": "go", "rs": "rs", "java": "java",
}

def truncate(text: str, n: int = 120) -> str:
    text = text.strip()
    return text if len(text) <= n else text[: n - 1] + "…"
_SG_VERIFIED: dict[tuple[str, int | None, int | None], bool] = {}

def _is_ast_grep(path: str) -> bool:
    """按 `--version` 验明正身，挡住同名的别的程序。"""
    try:
        st = os.stat(path); key = (path, st.st_mtime_ns, st.st_size)
    except OSError:
        key = (path, None, None)
    if key in _SG_VERIFIED:
        return _SG_VERIFIED[key]
    proc = _run([path, "--version"], timeout=5.0)
    ok = bool(
        proc is not None
        and proc.returncode == 0
        and "ast-grep" in (proc.stdout or "").lower()
    )
    _SG_VERIFIED[key] = ok; return ok

def _resolve_sg() -> str | None:
    for name in _SG_CANDIDATES:
        p = shutil.which(name)
        if p and _is_ast_grep(p):
            return p
    return None

def sg_available() -> bool:
    """本机是否装有 ast-grep（决定走 AST 还是 rg 回落）。"""
    return _resolve_sg() is not None
STRUCTURAL_RULES: dict[str, dict[str, Any]] = {
    "empty-catch": {
        "aliases": ("empty catch", "空catch", "空catch块", "空捕获", "空异常处理"),
        "patterns": [
            (("js", "jsx", "ts", "tsx"), r"catch\s*\([^)]*\)\s*\{\s*\}"),
        ],
        "ast_scope": "partial",
        "ast_patterns": [
            (("js", "jsx", "ts", "tsx"), "try { $$A } catch ($B) {}", "cst"),
        ],
        "why_rg": "AST 的字面空体不含「只有注释」的 catch；rg 补这一形态",
    },
    "bare-except": {
        "aliases": ("bare except", "裸except", "裸异常", "无类型except"),
        "patterns": [
            (("py",), r"except\s*:"),
        ],
        "ast_scope": "full",
        "ast_patterns": [
            (("py",), "except:\n  $$$BODY"),
        ],
    },
    "unwrapped-error": {
        "aliases": ("unwrapped error", "错误未包装", "裸错误返回", "裸return err"),
        "patterns": [
            (("go",), r"return\s+err\b"),
        ],
        "ast_scope": "full",
        "ast_patterns": [
            (("go",), "return $ERR", None, {"not_any_regex": ("Errorf", r"errors\.New")}),
        ],
    },
    "decorated-fn": {
        "aliases": ("decorated function", "装饰函数", "装饰器函数", "decorator"),
        "patterns": [
            (("py",), r"^\s*@\w[\w.]*\s*\n\s*(async\s+)?def\s+"),
        ],
        "ast_scope": "partial",
        "ast_patterns": [
            (("py",), "@$DECORATOR\nasync def $NAME($$$PARAMS):\n  $$$BODY"),
            (("py",), "@$DECORATOR\ndef $NAME($$$PARAMS):\n  $$$BODY"),
        ],
        "why_rg": "AST 要求装饰器紧贴函数定义；rg 补单装饰器写法与 async 变体",
    },
    "function-def": {
        "aliases": ("function definition", "函数定义", "找函数"),
        "patterns": [
            (("py", "pyi"), r"^\s*(async\s+)?def\s+\w+"),
            (("js", "jsx", "ts", "tsx"), r"^\s*(export\s+)?(async\s+)?function\s+\w+"),
            (("go",), r"^\s*func\s+\w+"),
            (("rs",), r"^\s*(pub\s+)?fn\s+\w+"),
        ],
        "ast_scope": "partial",
        "ast_patterns": [
            (("py", "pyi"), "def $NAME($$$PARAMS):\n  $$$BODY"),
            (("py", "pyi"), "async def $NAME($$$PARAMS):\n  $$$BODY"),
            (("js", "jsx", "ts", "tsx"), "function $NAME($$$PARAMS) { $$$BODY }"),
            (("js", "jsx", "ts", "tsx"), "async function $NAME($$$PARAMS) { $$$BODY }"),
            (("go",), "func $NAME($$$PARAMS) $RET { $$$BODY }"),
            (("rs",), "fn $NAME($$$PARAMS) $RET { $$$BODY }"),
        ],
        "why_rg": "AST 要求显式返回类型（rs）与标准形参；rg 补 pub/无返回类型/箭头函数",
    },
    "class-def": {
        "aliases": ("class definition", "类定义", "找类"),
        "patterns": [
            (("py", "pyi"), r"^\s*class\s+\w+"),
            (("js", "jsx", "ts", "tsx"), r"^\s*(export\s+)?class\s+\w+"),
            (("go",), r"^\s*type\s+\w+\s+struct\b"),
            (("java",), r"^\s*(public|private|protected)?\s*class\s+\w+"),
        ],
        "ast_scope": "partial",
        "ast_patterns": [
            (("py", "pyi"), "class $NAME($$$BASE):\n  $$$BODY"),
            (("js", "jsx", "ts", "tsx"), "class $NAME extends $BASE { $$$BODY }"),
            (("js", "jsx", "ts", "tsx"), "class $NAME { $$$BODY }"),
            (("go",), "type $NAME struct { $$$FIELDS }"),
            (("java",), "class $NAME { $$$BODY }"),
        ],
        "why_rg": "AST 不吞访问修饰符（java public class）与部分继承写法",
    },
}
_STRUCT_ALIAS: dict[str, str] = {}
for _key, _rule in STRUCTURAL_RULES.items():
    _STRUCT_ALIAS[_key] = _key
    for _a in _rule["aliases"]:
        _STRUCT_ALIAS[_a] = _key

def resolve_rule(rule_name: str) -> str | None:
    """语义名/中文别名 → 规范规则键；未知返回 None。"""
    return _STRUCT_ALIAS.get(rule_name.strip().lower())

def _run(cmd: list[str], timeout: float | None = 30.0):
    """薄封装 subprocess.run：超时/不可执行返回 None（与 seek.run 同口径）。"""
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (subprocess.TimeoutExpired, FileNotFoundError, PermissionError, OSError):
        return None

def _parse_rg_lines(stdout: str, max_results: int) -> list[tuple[str, int, str]]:
    """解析 rg -U 输出为 (path, line, snippet)。"""
    out: list[tuple[str, int, str]] = []
    for line in stdout.splitlines():
        m = re.match(r"^(.*?):(\d+):(.*)$", line)
        if not m:
            continue
        fp, ln, txt = m.group(1), int(m.group(2)), truncate(m.group(3))
        if out and out[-1][0] == fp and ln == out[-1][1] + 1:
            continue  # 上一处结构的续行，不新增条目
        if not txt:
            continue  # 空片段无检索价值
        out.append((fp, ln, txt))
        if len(out) >= max_results:
            break
    return out

def structural_search_rg(rule: dict[str, Any], path, excludes, max_results,
                         dots=False, timeout=None, runner=None):
    """rg -U 多行正则路径：与 ast-grep 升级前逐字等价。"""
    run_impl = runner or _run
    results: list[tuple[str, int, str]] = []
    for exts, pat in rule["patterns"]:
        cmd = ["rg", "--line-number", "--no-heading", "-U", "-i", "--color", "never"]
        if dots:
            cmd += ["--hidden", "--follow"]
        for ex in excludes:
            cmd += ["-g", ex if ex.startswith("!") else f"!{ex}"]
        for e in exts:
            cmd += ["-g", f"*.{e}"]
        cmd += ["-e", pat, str(path)]; proc = run_impl(cmd, timeout=timeout)
        if proc is None:
            continue
        if proc.returncode == 1:
            continue  # 该语言无命中
        if proc.returncode not in (0, 2):
            continue
        results.extend(_parse_rg_lines(proc.stdout, max_results))
        if len(results) >= max_results:
            return results[:max_results]
    return results

def _invoke_sg(patterns: list[tuple[tuple[str, ...], str]], root, excludes,
               dots=False, timeout=None, runner=None) -> list[tuple[str, int, str]]:
    """跑 `ast-grep run -p ... --json=stream --lang ...`。"""
    sg = _resolve_sg()
    if not sg:
        return []
    run_impl = runner or _run
    rows: list[tuple[str, int, str]] = []
    for spec in patterns:
        exts, pat = spec[0], spec[1]; strictness = spec[2] if len(spec) > 2 else None; lang = _EXT_TO_LANG.get(exts[0])
        if not lang:
            continue
        cmd = [sg, "run", "-p", pat, "--json=stream", "--lang", lang]
        if strictness:
            cmd += ["--strictness", strictness]
        if dots:
            cmd += ["--no-ignore", "hidden", "--follow"]
        for ex in excludes:
            cmd += ["--globs", ex if ex.startswith("!") else f"!{ex}"]
        for e in exts:
            cmd += ["--globs", f"*.{e}"]
        cmd.append(str(root)); proc = run_impl(cmd, timeout=timeout)
        if proc is None:
            continue
        if proc.returncode != 0:
            continue
        rows.extend(_parse_stream(proc.stdout, exclude=spec[3] if len(spec) > 3 else None))
    return _dedup_rows(rows)

def _dedup_rows(rows: list[tuple[str, int, str]]) -> list[tuple[str, int, str]]:
    """跨 pattern 去重：同一文件、同一节点的命中只留第一条。"""
    seen: set = set()
    out: list[tuple[str, int, str]] = []
    for fp, ln, txt in rows:
        key = (os.path.abspath(os.path.expanduser(fp)), ln)
        if key in seen or not txt.strip():
            continue
        seen.add(key); out.append((fp, ln, txt))
    return out

def _parse_stream(stdout: str, exclude: dict | None = None) -> list[tuple[str, int, str]]:
    """解析 `--json=stream`：每行一个 match，取 (path, start_line, first_line_text)。"""
    pats = tuple(re.compile(r) for r in (exclude or {}).get("not_any_regex", ()))
    rows: list[tuple[str, int, str]] = []
    for chunk in stdout.splitlines():
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            obj = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        rng = obj.get("range"); st = rng.get("start") if isinstance(rng, dict) else None
        if not isinstance(st, dict):
            continue
        text = obj.get("text")
        if not isinstance(text, str):
            continue
        fp = obj.get("file")
        if not isinstance(fp, str) or not fp:
            continue
        if any(p.search(text) for p in pats):
            continue
        first_line = text.strip().splitlines()[0] if text.strip() else ""; rows.append((fp, int(st.get("line", 0)) + 1, truncate(first_line)))
    return rows

def _norm_sig(txt: str) -> str:
    """把一处结构的片段归一成可跨实现比对的签名。"""
    body = (txt or "").strip()
    if not body:
        return ""
    toks = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[^\sA-Za-z0-9_]+", body)
    if not toks:
        return ""
    i = 0
    while i < len(toks) and toks[i].lower() in _DEF_MODIFIERS:
        i += 1
    rest = toks[i:]
    if not rest:
        return ""
    head = rest[0]
    if head.lower() not in _DEF_KEYWORDS:
        if body.startswith("@") and len(rest) >= 2:
            return f"@{rest[1].lower()}"
        return ""
    tail = " ".join(rest[1:])[:80]
    return f"{head.lower()} {tail}"

def _dedup_key(fp: str, ln: int, txt: str):
    """跨路径统一去重键 = (绝对路径, 规范化签名)。"""
    sig = _norm_sig(txt)
    if not sig:
        return None
    return (os.path.abspath(os.path.expanduser(fp)), sig)

def structural_search_ast(rule: dict[str, Any], path, excludes, max_results,
                          dots=False, timeout=None, runner=None):
    """ast-grep 路径：AST 精确匹配 + rg 兜底去重合并。"""
    scope = rule.get("ast_scope", "none")
    if scope == "none":
        return [], scope
    ast_hits = [h for h in _invoke_sg(rule.get("ast_patterns", []), path, excludes,
                                      dots, timeout, runner=runner) if h[2]]
    if scope == "full":
        seen: set = set()
        out: list[tuple[str, int, str]] = []
        for fp, ln, txt in ast_hits:
            key = _dedup_key(fp, ln, txt) or (
                os.path.abspath(os.path.expanduser(fp)), ln, txt.strip()[:60]
            )
            if key not in seen:
                seen.add(key); out.append((fp, ln, txt))
            if len(out) >= max_results:
                break
        return out, scope
    rg_hits = structural_search_rg(rule, path, excludes, max_results, dots,
                                   timeout, runner=runner)
    seen = {_dedup_key(fp, ln, txt) for fp, ln, txt in ast_hits}; seen.discard(None); merged = list(ast_hits)
    for fp, ln, txt in rg_hits:
        key = _dedup_key(fp, ln, txt)
        if key is None:
            continue
        if key not in seen:
            seen.add(key); merged.append((fp, ln, txt))
        if len(merged) >= max_results:
            break
    return merged[:max_results], scope
_OUTLINE_TYPES_BY_RULE: dict[str, str] = {
    "function-def": "function,method",
    "class-def": "class,struct,interface,enum",
}
_SG_OUTLINE_OK: dict[str, bool] = {}

def _sg_supports_outline(sg: str, runner=None) -> bool:
    if sg in _SG_OUTLINE_OK:
        return _SG_OUTLINE_OK[sg]
    r = (runner or _run)([sg, "outline", "--help"], timeout=3.0); ok = bool(r is not None and r.returncode == 0); _SG_OUTLINE_OK[sg] = ok; return ok

def _structural_search_outline(
    type_filter: str, path, excludes, max_results: int, dots: bool = False,
    timeout=None, runner=None,
) -> list[tuple[str, int, str]] | None:
    """用 ast-grep outline --type <T> --json=stream 精准扫描定义（支持全语言修饰符/receiver）。"""
    sg = _resolve_sg()
    if not sg or not _sg_supports_outline(sg, runner=runner):
        return None
    cmd = [sg, "outline", "--items", "structure", "--type", type_filter, "--json=stream", str(path)]; r = (runner or _run)(cmd, timeout=timeout)
    if r is None or r.returncode != 0:
        return None
    skip_names = {ex.strip().strip("/").replace("*", "") for ex in (excludes or []) if ex.strip()}
    rows: list[tuple[str, int, str]] = []
    root_p = Path(path)
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        fp = obj.get("path") or ""
        if not fp:
            continue
        try:
            rel_parts = Path(fp).relative_to(root_p).parts if root_p.is_dir() else (Path(fp).name,)
        except ValueError:
            rel_parts = Path(fp).parts
        if any(part in skip_names or (not dots and part.startswith(".")) for part in rel_parts):
            continue
        for item in obj.get("items") or []:
            rng = item.get("range") or {}; st = (rng.get("start") or {}).get("line")
            if not isinstance(st, int):
                continue
            sig = (item.get("signature") or item.get("name") or "").strip()
            if not sig:
                continue
            rows.append((fp, st + 1, truncate(sig)))
            if len(rows) >= max_results:
                return _dedup_rows(rows)[:max_results]
    return _dedup_rows(rows)[:max_results]

def structural_search(rule_name, path, excludes, max_results, dots=False,
                      timeout=None, runner=None):
    """结构搜索统一入口（供 seek.py re-export，签名与升级前一致）。"""
    key = resolve_rule(rule_name)
    if not key:
        avail = "、".join(sorted(STRUCTURAL_RULES)); return [], f"未知结构查询「{rule_name}」，可用：{avail}"
    rule = STRUCTURAL_RULES[key]; run_impl = runner or _run
    if not sg_available():
        return structural_search_rg(rule, path, excludes, max_results, dots,
                                    timeout, runner=run_impl), None
    outline_type = _OUTLINE_TYPES_BY_RULE.get(key)
    if outline_type and runner is None:
        ol_hits = _structural_search_outline(
            outline_type, path, excludes, max_results, dots=dots, timeout=timeout, runner=run_impl
        )
        if ol_hits is not None:
            return ol_hits, None
    hits, _scope = structural_search_ast(rule, path, excludes, max_results, dots,
                                         timeout, runner=run_impl)
    return hits, None

def describe_backend() -> dict[str, Any]:
    """可观测性：当前走哪条路、哪些规则是 AST 全量覆盖。"""
    sg = _resolve_sg()
    return {
        "ast_grep": sg,
        "backend": "ast-grep" if sg else "rg-fallback",
        "rules": {
            k: {"ast_scope": v.get("ast_scope", "none"),
                "rg_patterns": len(v.get("patterns", [])),
                "ast_patterns": len(v.get("ast_patterns", []))}
            for k, v in STRUCTURAL_RULES.items()
        },
    }
