#!/usr/bin/env python3
"""extract_schema.py — schema 驱动的结构化抽取（方案二最小闭环）。

设计（奥卡姆剃刀收敛后的最小形态）：
  schema 只做一件事——用 CSS 选择器从页面里捞字段。字段定义三要素：
    {"name": "title", "selector": "h2.title", "attr": "text"}           单值
    {"name": "link",  "selector": "a.more",   "attr": "href"}           取属性
    {"name": "tags",  "selector": ".tag",     "type": "list"}           列表
    {"name": "item",  "selector": "div.card", "type": "object",
     "fields": [{"name": "h", "selector": "h3"}, {"name": "p", "selector": "p"}]}  对象
  schema 文件按 host 缓存在 ~/.config/argo/extractors/<host>.yaml（用户真源，
  与 engines 同级、升级不冲突），带 generated_at / fail_streak：
    - 套用成功 → fail_streak 清零；
    - 套用命中 0 → fail_streak +1，达阈值（默认 3）自动停用该 schema 并记失效日
      （auto_disabled_at），后续同域抓取回退硬编码解析 extract_tables/metadata。

生成路径：argo extract --describe "抽每篇文章的标题/日期/作者"（经本地三通道
LLM 生成选择器 schema；无通道可用时明确报错，不静默失败）。
手动模式：argo extract --schema-file PATH（不依赖 LLM，测试与离线场景用）。
"""
from __future__ import annotations
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

SCHEMA_VERSION = 1
_FAIL_LIMIT = 3
_TEXT_ATTRS = {"text", "innertext", "inner_text", ""}


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def extractors_dir(env: dict | None = None) -> Path:
    """用户级 schema 缓存目录（与 user engines 同级，仓库外真源）。"""
    import os
    explicit = str((env or os.environ).get("ARGO_EXTRACTORS_DIR") or "").strip()
    if explicit:
        return Path(os.path.expanduser(explicit))
    try:
        from engine_env import user_engines_dir
        return user_engines_dir(env) / "extractors"
    except Exception:
        return Path.home() / ".config" / "argo" / "engines" / "extractors"


def schema_path_for(url: str) -> Path:
    host = host_of(url)
    safe = re.sub(r"[^a-z0-9.-]", "_", host) or "unknown"
    return extractors_dir() / f"{safe}.yaml"


def load_schema(url: str) -> dict | None:
    path = schema_path_for(url)
    if not path.is_file():
        return None
    try:
        from yaml_load import load as yaml_load
        data = yaml_load(path) or {}
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("disabled"):
        return None
    fields = data.get("fields")
    if not isinstance(fields, list) or not fields:
        return None
    return data


def save_schema(url: str, schema: dict) -> Path:
    path = schema_path_for(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    import yaml
    doc = dict(schema)
    doc.setdefault("version", SCHEMA_VERSION)
    doc.setdefault("host", host_of(url))
    doc.setdefault("fail_streak", 0)
    try:
        from argo_paths import atomic_write_text
        atomic_write_text(path, yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))
    except Exception:
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def record_outcome(url: str, hit: bool) -> None:
    """记录一次套用结果：命中清零失败计数；连续失败达阈值自动停用。"""
    path = schema_path_for(url)
    if not path.is_file():
        return
    try:
        from yaml_load import load as yaml_load
        import yaml
        data = yaml_load(path) or {}
        if not isinstance(data, dict):
            return
        if hit:
            data["fail_streak"] = 0
        else:
            streak = int(data.get("fail_streak") or 0) + 1
            data["fail_streak"] = streak
            if streak >= _FAIL_LIMIT:
                import datetime
                data["disabled"] = True
                data["auto_disabled_at"] = datetime.date.today().isoformat()
        from argo_paths import atomic_write_text
        atomic_write_text(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    except Exception:
        pass  # 记账失败不影响主链（缓存是增益，不是合同前置）


# ─── CSS 子集选择器（标签 / .class / #id / 后代组合，纯 stdlib） ────────────────

class _Node:
    __slots__ = ("tag", "attrs", "children", "text_parts", "parent")

    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children: list[_Node] = []
        self.text_parts: list[str] = []
        self.parent = parent


class _TreeBuilder(HTMLParser):
    _VOID = {"br", "hr", "img", "meta", "link", "input", "area", "base", "col", "embed", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("", {})
        self._stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag.lower(), attrs, self._stack[-1])
        self._stack[-1].children.append(node)
        if tag.lower() not in self._VOID:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._stack[-1].children.append(_Node(tag.lower(), attrs, self._stack[-1]))

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag:
                del self._stack[i:]
                break

    def handle_data(self, data):
        self._stack[-1].text_parts.append(data)


def _walk(node: _Node):
    yield node
    for child in node.children:
        yield from _walk(child)


def _parse_simple(token: str) -> tuple[str | None, set[str], str | None]:
    """'tag.cls1.cls2#id' → (tag, classes, id)。最后一个 * 为通配。"""
    m = re.match(r"^([a-zA-Z][\w-]*|\*)?(.*)$", token)
    tag = (m.group(1) or "").lower() if m else ""
    rest = m.group(2) if m else token
    classes = set(re.findall(r"\.([\w-]+)", rest))
    idm = re.search(r"#([\w-]+)", rest)
    return (None if tag in ("", "*") else tag, classes, idm.group(1) if idm else None)


def _matches(node: _Node, simple: tuple[str | None, set[str], str | None]) -> bool:
    tag, classes, idv = simple
    if tag and node.tag != tag:
        return False
    if idv and (node.attrs.get("id") or "") != idv:
        return False
    if classes:
        have = set((node.attrs.get("class") or "").split())
        if not classes <= have:
            return False
    return True


def _has_ancestor_chain(node: _Node, simples: list[tuple[str | None, set[str], str | None]], root: _Node) -> bool:
    """node 的祖先链（自下而上）是否依次命中 simples（已去掉 node 自身那段）。"""
    if not simples:
        return True
    target = simples[-1]
    p = node.parent
    while p is not None and p is not root:
        if _matches(p, target):
            return _has_ancestor_chain(p, simples[:-1], root)
        p = p.parent
    return False


def _select(root: _Node, selector: str) -> list[_Node]:
    """CSS 子集：空白分隔的后代组合（如 'div.card h3'）。不支持 > + ~ 与属性选择器。

    语义：最后一段匹配节点本身，前面的段必须命中其祖先链（自下而上依次）。
    """
    tokens = (selector or "").split()
    if not tokens:
        return []
    simples = [_parse_simple(t) for t in tokens]
    last, ancestors = simples[-1], simples[:-1]
    return [n for n in _walk(root) if _matches(n, last) and _has_ancestor_chain(n, ancestors, root)]


def _node_text(node: _Node) -> str:
    parts = list(node.text_parts)
    for child in node.children:
        parts.append(_node_text(child))
    return " ".join(" ".join(parts).split())


def _field_value(node: _Node, field: dict) -> str:
    attr = str(field.get("attr") or "text").lower()
    if attr in _TEXT_ATTRS:
        return _node_text(node)
    name = field.get("attr")
    raw = node.attrs.get(str(name), "") if name else ""
    return str(raw or "").strip()


def apply_schema(html: str, schema: dict) -> dict:
    """对整页套用 schema，返回 {字段: 值}。任何字段失败只影响该字段（置空/空表）。"""
    if not html or not isinstance(schema, dict):
        return {}
    fields = schema.get("fields") or []
    if not isinstance(fields, list) or not fields:
        return {}
    try:
        builder = _TreeBuilder()
        builder.feed(html)
        root = builder.root
    except Exception:
        return {}
    out: dict = {}
    for field in fields:
        if not isinstance(field, dict) or not field.get("name"):
            continue
        name = str(field["name"])
        selector = str(field.get("selector") or "")
        # [] 后缀只是列表标记（语义在 type 里），执行前剥掉，单值分支同样适用
        if selector.strip().endswith("[]"):
            selector = selector.strip()[:-2].strip()
        ftype = str(field.get("type") or "value").lower()
        if ftype == "object":
            sub_fields = field.get("fields") or []
            items = []
            for node in _select(root, selector):
                item: dict = {}
                for sub in sub_fields if isinstance(sub_fields, list) else []:
                    if not isinstance(sub, dict) or not sub.get("name"):
                        continue
                    sub_name = str(sub["name"])
                    sub_sel = str(sub.get("selector") or "")
                    sub_nodes = _select(node, sub_sel) if sub_sel else [node]
                    item[sub_name] = _field_value(sub_nodes[0], sub) if sub_nodes else None
                items.append(item)
            out[name] = items
        elif ftype == "list":
            sel = selector[:-2].strip() if selector.strip().endswith("[]") else selector
            out[name] = [_field_value(n, field) for n in _select(root, sel)]
        else:
            nodes = _select(root, selector)
            out[name] = _field_value(nodes[0], field) if nodes else None
    return out


def schema_hit(structured: dict | None) -> bool:
    """命中 = 至少一个顶层字段非空（单值非 None/空串，列表/对象非空表）。"""
    if not structured:
        return False
    for v in structured.values():
        if v is None or v == "" or v == [] or v == {}:
            continue
        return True
    return False


# ─── 选择器生成（可选增强：经本地三通道 LLM；无通道明确报错，不静默失败） ───────

def _looks_like_schema(data) -> bool:
    if not isinstance(data, dict):
        return False
    fields = data.get("fields")
    return isinstance(fields, list) and bool(fields) and all(
        isinstance(f, dict) and f.get("name") and f.get("selector") for f in fields)


def _extract_json_object(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        import json
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def generate_schema(html: str, description: str, *, timeout: float = 30.0) -> dict:
    """按自然语言描述生成 CSS 选择器 schema（经语义证据三通道的 LLM 凭据发送）。

    通道策略：优先 Gemini（标准 generateContent 形态），次 JEV/SubQ（同 endpoint
    约定）；三通道皆无 key 时抛错，由调用方报告——生成失败不落半成品 schema。
    """
    import semantic_evidence as _se
    prompt = (
        "你是网页抽取器。根据 HTML 与用户需求，输出一个 JSON schema（不要任何解释文字）："
        '{"fields":[{"name":"字段名","selector":"CSS选择器","attr":"text或href或src",'
        '"type":"value|list|object","fields":[...子字段...]}]}。'
        "选择器只用标签、.class、#id 与后代组合（空格）、列表用 [] 后缀。\n"
        f"需求：{description}\nHTML（截断）：\n{(html or '')[:12000]}"
    )
    errors: list[str] = []
    # Gemini 标准形态
    gkey = _se.gemini_api_key()
    if gkey:
        try:
            from http_client import HttpClient
            model = _se._gemini_model()
            url = f"{_se._gemini_endpoint().rsplit('/decisions', 1)[0]}/models/{model}:generateContent"
            body = {"contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json"}}
            client = HttpClient(timeout=timeout, max_retries=0, jitter=False)
            resp = client.post(url, body=body, extra_headers={
                "x-goog-api-key": gkey, "Content-Type": "application/json"})
            text = ""
            if resp.get("status") == 200 and resp.get("text"):
                import json as _json
                data = _json.loads(resp["text"])
                cands = data.get("candidates") or []
                if cands:
                    parts = ((cands[0].get("content") or {}).get("parts") or [])
                    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
            schema = _extract_json_object(text)
            if _looks_like_schema(schema):
                return schema
            errors.append("gemini: 未返回合法 schema")
        except Exception as e:
            errors.append(f"gemini: {str(e)[:120]}")
    # JEV / SubQ：复用同一 endpoint 约定的 chat 形态（各自 key 有则试）
    for tag, key_fn, ep_fn in (("jev", _se.jev_api_key, _se._jev_endpoint), ("subq", _se.subq_api_key, _se._subq_endpoint)):
        key = key_fn()
        if not key:
            continue
        try:
            from http_client import HttpClient
            client = HttpClient(timeout=timeout, max_retries=0, jitter=False)
            resp = client.post(ep_fn(), body={"input": prompt}, extra_headers={
                "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            schema = _extract_json_object(resp.get("text") or "")
            if _looks_like_schema(schema):
                return schema
            errors.append(f"{tag}: 未返回合法 schema")
        except Exception as e:
            errors.append(f"{tag}: {str(e)[:120]}")
    detail = "；".join(errors) if errors else "无可用 LLM 通道（未配 GEMINI/JEV/SubQ 密钥）"
    raise RuntimeError(f"选择器生成失败：{detail}")
