#!/usr/bin/env python3
"""yaml_load.py — YAML 解析的唯一入口（决定用哪个 loader）。

有 libyaml `CSafeLoader` 时直走 C 解析；无 `CSafeLoader` 时对常见块状/简单流式
YAML 走严格纯 Python 快路，遇到任何复杂语法或异常立即回落 `yaml.SafeLoader`，
保证语义与 PyYAML SafeLoader 完全一致。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

__all__ = ["loads", "load", "safe_loader"]

_INT_RE = re.compile(r"^[+-]?(?:0|[1-9][0-9]*)$")
# 对齐 PyYAML 1.1 SafeLoader：支持 `1.` / `.5` / `1.0e+5`，但无符号指数 `1.0e5` 按字符串处理
_FLOAT_RE = re.compile(r"^[+-]?(?:[0-9]+\.[0-9]*(?:[eE][+-][0-9]+)?|\.[0-9]+(?:[eE][+-][0-9]+)?)$")
_DATE_LIKE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}(?:$|[Tt \t])")
_SURROGATE_ESC_RE = re.compile(r"\\u[dD][89abAB][0-9a-fA-F]{2}")
_FLOW_SCI_RE = re.compile(r"(?<![A-Za-z0-9_\"'])[0-9]+(?:\.[0-9]*)?[eE][+-]?[0-9]+")
_BOOL_TRUE = frozenset({"true", "True", "TRUE", "yes", "Yes", "YES", "on", "On", "ON"})
_BOOL_FALSE = frozenset({"false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF"})
_NULL_TOKENS = frozenset({"~", "null", "Null", "NULL"})
_UNSAFE_SCALAR_LEAD = frozenset("&*!%@`?>|,'\"[]{}")


class _FastYamlFallback(Exception):
    """遇到快路未覆盖的 YAML 语法时抛出，交由 PyYAML SafeLoader 兜底。"""


def _reject_json_constant(_val: str) -> Any:
    raise _FastYamlFallback()


def _strip_comment(s: str) -> tuple[str, bool]:
    """剥离引号外以空白（或行首）起始的 # 注释，返回 (内容, 是否剥过注释)。"""
    if "#" not in s:
        return s.rstrip(), False
    in_sq = False
    in_dq = False
    esc = False
    for idx, ch in enumerate(s):
        if esc:
            esc = False
            continue
        if in_dq:
            if ch == "\\":
                esc = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            if ch == "'":
                in_sq = False
        else:
            if ch == '"':
                if idx == 0 or s[idx - 1] in (" ", "[", "{", ",", ":"):
                    in_dq = True
                else:
                    raise _FastYamlFallback()
            elif ch == "'":
                if idx == 0 or s[idx - 1] in (" ", "[", "{", ",", ":"):
                    in_sq = True
                else:
                    raise _FastYamlFallback()
            elif ch == "#" and (idx == 0 or s[idx - 1] in (" ", "\t")):
                return s[:idx].rstrip(), True
    if in_sq or in_dq:
        raise _FastYamlFallback()
    return s.rstrip(), False


def _split_mapping_entry(content: str) -> tuple[str, str] | None:
    """若 content 是 `key: value` 或 `key:`，返回 `(raw_key, raw_val)`；否则 None。"""
    if not content or content[0] in ("-", "[", "{", "?", "&", "*", "!"):
        return None
    if content[0] in ('"', "'"):
        quote = content[0]
        idx = 1
        n = len(content)
        while idx < n:
            ch = content[idx]
            if quote == '"' and ch == "\\":
                idx += 2
                continue
            if ch == quote:
                if quote == "'" and idx + 1 < n and content[idx + 1] == "'":
                    idx += 2
                    continue
                break
            idx += 1
        else:
            raise _FastYamlFallback()
        rest = content[idx + 1 :]
        if not rest.startswith(":"):
            return None
        if len(rest) > 1 and rest[1] != " ":
            return None
        return content[: idx + 1], rest[1:].strip()
    colon = content.find(":")
    while colon != -1:
        if colon == len(content) - 1 or content[colon + 1] == " ":
            key = content[:colon].rstrip()
            if not key:
                raise _FastYamlFallback()
            return key, content[colon + 1 :].strip()
        colon = content.find(":", colon + 1)
    return None


def _split_flow_items(inner: str) -> list[str]:
    """按顶层逗号切分单行流式序列/映射，尊重引号与嵌套 []/{}。"""
    items: list[str] = []
    depth = 0
    in_sq = False
    in_dq = False
    esc = False
    start = 0
    for idx, ch in enumerate(inner):
        if esc:
            esc = False
            continue
        if in_dq:
            if ch == "\\":
                esc = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            if ch == "'":
                in_sq = False
        else:
            if ch == '"':
                if idx == start or inner[start:idx].strip() == "":
                    in_dq = True
                else:
                    raise _FastYamlFallback()
            elif ch == "'":
                if idx == start or inner[start:idx].strip() == "":
                    in_sq = True
                else:
                    raise _FastYamlFallback()
            elif ch in ("[", "{"):
                depth += 1
            elif ch in ("]", "}"):
                depth -= 1
                if depth < 0:
                    raise _FastYamlFallback()
            elif ch == "," and depth == 0:
                items.append(inner[start:idx].strip())
                start = idx + 1
    if depth != 0 or in_sq or in_dq:
        raise _FastYamlFallback()
    tail = inner[start:].strip()
    if tail:
        items.append(tail)
    elif items:
        # 尾随逗号如 [a, ] 允许（YAML 合法）
        pass
    return items


def _parse_flow(raw: str) -> Any:
    """解析单行流式列表 `[...]` 与映射 `{...}`；复杂情形抛出 `_FastYamlFallback`。"""
    c0 = raw[0]
    close = "]" if c0 == "[" else "}"
    if raw[-1] != close:
        raise _FastYamlFallback()
    if raw == "[]":
        return []
    if raw == "{}":
        return {}
    if not _FLOW_SCI_RE.search(raw) and not _SURROGATE_ESC_RE.search(raw):
        try:
            return json.loads(raw, parse_constant=_reject_json_constant)
        except ValueError:
            pass
    inner = raw[1:-1].strip()
    if not inner:
        return [] if c0 == "[" else {}
    parts = _split_flow_items(inner)
    if c0 == "[":
        out_list: list[Any] = []
        for part in parts:
            if not part:
                raise _FastYamlFallback()
            out_list.append(_parse_scalar(part))
        return out_list
    out_dict: dict[Any, Any] = {}
    for part in parts:
        kv = _split_mapping_entry(part)
        if kv is None:
            raise _FastYamlFallback()
        k = _parse_key(kv[0])
        if k in out_dict:
            raise _FastYamlFallback()
        out_dict[k] = _parse_scalar(kv[1]) if kv[1] else None
    return out_dict


def _parse_scalar(raw: str) -> Any:
    if not raw:
        return None
    c0 = raw[0]
    if c0 == '"':
        if len(raw) < 2 or raw[-1] != '"' or _SURROGATE_ESC_RE.search(raw):
            raise _FastYamlFallback()
        try:
            return json.loads(raw)
        except ValueError as e:
            raise _FastYamlFallback() from e
    if c0 == "'":
        if len(raw) < 2 or raw[-1] != "'":
            raise _FastYamlFallback()
        inner = raw[1:-1]
        # 单引号内不成对的单引号交回 PyYAML 校验
        if "'" in inner.replace("''", ""):
            raise _FastYamlFallback()
        return inner.replace("''", "'")
    if c0 in ("[", "{"):
        return _parse_flow(raw)
    if c0 in _UNSAFE_SCALAR_LEAD or raw == "-" or raw.startswith("- "):
        raise _FastYamlFallback()
    if raw in _NULL_TOKENS:
        return None
    if raw in _BOOL_TRUE:
        return True
    if raw in _BOOL_FALSE:
        return False
    if raw[0].isdigit() or raw[0] in ("+", "-", "."):
        if _INT_RE.match(raw):
            return int(raw)
        if _FLOAT_RE.match(raw):
            return float(raw)
        body = raw[1:] if raw[0] in ("+", "-") else raw
        if (
            _DATE_LIKE_RE.match(raw)
            or ":" in raw
            or "_" in raw
            or body.startswith(("0x", "0X", "0o", "0O", "0b", "0B"))
            or (len(body) > 1 and body[0] == "0" and body[1].isdigit())
        ):
            raise _FastYamlFallback()
    if raw.lower() in (".inf", "+.inf", "-.inf", ".nan"):
        raise _FastYamlFallback()
    if ": " in raw or raw.endswith(":"):
        raise _FastYamlFallback()
    return raw


def _parse_key(raw: str) -> Any:
    val = _parse_scalar(raw)
    if isinstance(val, (dict, list)):
        raise _FastYamlFallback()
    return val


def _fast_loads(text: str) -> Any:
    """常见块状 YAML 的严格快路解析；任意复杂语法抛出 `_FastYamlFallback`。"""
    lines: list[tuple[int, int, str, bool]] = []
    for line_no, raw_line in enumerate(text.splitlines()):
        if not raw_line:
            continue
        if "\t" in raw_line:
            raise _FastYamlFallback()
        stripped_l = raw_line.lstrip(" ")
        if not stripped_l:
            continue
        if stripped_l[0] == "#":
            continue
        indent = len(raw_line) - len(stripped_l)
        if indent == 0 and (stripped_l == "---" or stripped_l.startswith("--- ") or stripped_l == "..." or stripped_l.startswith("%")):
            raise _FastYamlFallback()
        content, had_comment = _strip_comment(stripped_l)
        if not content:
            continue
        lines.append((line_no, indent, content, had_comment))
    if not lines:
        return None

    n = len(lines)

    def _consume_plain_scalar(first_raw: str, idx: int, base_indent: int, prev_line_no: int, prev_had_comment: bool) -> tuple[Any, int]:
        """解析标量；若后续紧邻行更深缩进且起首为纯标量，按 YAML 规则以单空格折叠。"""
        if idx < n and lines[idx][1] > base_indent:
            if prev_had_comment or not first_raw or first_raw[0] in _UNSAFE_SCALAR_LEAD:
                raise _FastYamlFallback()
            parts = [first_raw]
            last_ln = prev_line_no
            while idx < n and lines[idx][1] > base_indent:
                cur_ln, _, cur_c, cur_hc = lines[idx]
                if cur_ln != last_ln + 1:
                    raise _FastYamlFallback()
                parts.append(cur_c)
                last_ln = cur_ln
                idx += 1
                if cur_hc and idx < n and lines[idx][1] > base_indent:
                    raise _FastYamlFallback()
            return _parse_scalar(" ".join(parts)), idx
        return _parse_scalar(first_raw), idx

    def _parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        _, indent, content, _ = lines[idx]
        if indent < min_indent:
            return None, idx
        if content == "-" or content.startswith("- "):
            return _parse_seq(idx, indent)
        if _split_mapping_entry(content) is not None:
            return _parse_map(idx, indent)
        # 顶层单行标量或流式集合（多行续写交回 PyYAML）
        if idx + 1 < n and lines[idx + 1][1] >= indent:
            raise _FastYamlFallback()
        return _parse_scalar(content), idx + 1

    def _parse_value(v_raw: str, idx: int, base_indent: int, line_no: int, had_comment: bool) -> tuple[Any, int]:
        if v_raw:
            return _consume_plain_scalar(v_raw, idx, base_indent, line_no, had_comment)
        if idx < n and lines[idx][1] > base_indent:
            return _parse_block(idx, base_indent + 1)
        if idx < n and lines[idx][1] == base_indent and (lines[idx][2] == "-" or lines[idx][2].startswith("- ")):
            return _parse_seq(idx, base_indent)
        return None, idx

    def _parse_seq(idx: int, seq_indent: int) -> tuple[list[Any], int]:
        out: list[Any] = []
        while idx < n:
            line_no, indent, content, had_comment = lines[idx]
            if indent < seq_indent or (indent == seq_indent and not (content == "-" or content.startswith("- "))):
                break
            if indent > seq_indent:
                raise _FastYamlFallback()
            rest = content[1:].lstrip(" ")
            if not rest:
                idx += 1
                if idx < n and lines[idx][1] > seq_indent:
                    val, idx = _parse_block(idx, seq_indent + 1)
                    out.append(val)
                else:
                    out.append(None)
                continue
            if rest == "-" or rest.startswith("- "):
                raise _FastYamlFallback()
            item_indent = seq_indent + (len(content) - len(rest))
            kv = _split_mapping_entry(rest)
            if kv is not None:
                entry: dict[Any, Any] = {}
                k = _parse_key(kv[0])
                if k == "<<":
                    raise _FastYamlFallback()
                entry[k], idx = _parse_value(kv[1], idx + 1, item_indent, line_no, had_comment)
                if idx < n and lines[idx][1] == item_indent and _split_mapping_entry(lines[idx][2]) is not None:
                    more, idx = _parse_map(idx, item_indent)
                    entry.update(more)
                out.append(entry)
                continue
            val, idx = _consume_plain_scalar(rest, idx + 1, seq_indent, line_no, had_comment)
            out.append(val)
        return out, idx

    def _parse_map(idx: int, map_indent: int) -> tuple[dict[Any, Any], int]:
        out: dict[Any, Any] = {}
        while idx < n:
            line_no, indent, content, had_comment = lines[idx]
            if indent < map_indent:
                break
            if indent > map_indent:
                raise _FastYamlFallback()
            kv = _split_mapping_entry(content)
            if kv is None:
                raise _FastYamlFallback()
            k = _parse_key(kv[0])
            if k == "<<" or k in out:
                raise _FastYamlFallback()
            out[k], idx = _parse_value(kv[1], idx + 1, map_indent, line_no, had_comment)
        return out, idx

    result, end_idx = _parse_block(0, 0)
    if end_idx != n:
        raise _FastYamlFallback()
    return result


def _yaml():
    import yaml  # type: ignore
    return yaml


def safe_loader() -> Any:
    """返回可用的安全 loader 类：优先 libyaml C 版，不可用回落纯 Python。"""
    yaml = _yaml()
    return getattr(yaml, "CSafeLoader", None) or yaml.SafeLoader


def loads(text: str) -> Any:
    """解析 YAML 文本（安全 loader）。非 dict/list 的顶层结构按原样返回。"""
    yaml = _yaml()
    # UTF-16 代理对转义与裸制表符在 libyaml/PyYAML 不同版本与平台上抛错不一致，直走 SafeLoader 严格对拍。
    if _SURROGATE_ESC_RE.search(text) or "\t" in text:
        return yaml.load(text, Loader=yaml.SafeLoader)
    c_loader = getattr(yaml, "CSafeLoader", None)
    if c_loader is not None:
        return yaml.load(text, Loader=c_loader)
    try:
        return _fast_loads(text)
    except _FastYamlFallback:
        return yaml.load(text, Loader=yaml.SafeLoader)


def load(path: str | Path) -> Any:
    """读取并解析 YAML 文件（UTF-8）。"""
    text = Path(path).read_text(encoding="utf-8")
    return loads(text)
