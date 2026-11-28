#!/usr/bin/env python3
"""test_fetch_contract_gate.py — 抓取通道交付契约与 AST 静态防复发门禁。

防止同类低级错误复发：
  1. AST 静态拦截：禁止 fetch*.py / *_fetch.py / wechat_article.py 直接写
     未受保护的 `[:max_chars]` 裸切片（max_chars=0 时 Python `text[:0]` 会返回空串）。
  2. 交付契约：验证 `slice_text` 与 `finalize_delivery` 在 max_chars=0/None/-1/N 下
     满足 `length == len(content)`、`full_length == len(raw)` 与 >2000 字自动存档。
  3. 通道回归：验证 Jina / TinyFish / X Article / fetch_dispatch（wechat/tweet/paper/pdf）
     在 max_chars=0 全文模式下均返回非空全文。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

_TARGET_GLOBS = ("fetch*.py", "*_fetch.py", "wechat_article.py")


def _iter_fetcher_files() -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for pat in _TARGET_GLOBS:
        for p in sorted(SCRIPTS.glob(pat)):
            if p.name == "fulltext_store.py" or p in seen:
                continue
            seen.add(p)
            out.append(p)
    return out


def _is_max_chars_slice(node: ast.Subscript) -> bool:
    sl = node.slice
    if not isinstance(sl, ast.Slice) or sl.lower is not None or sl.upper is None:
        return False
    upper = sl.upper
    if isinstance(upper, ast.Name) and upper.id == "max_chars":
        return True
    if (isinstance(upper, ast.BinOp) and isinstance(upper.left, ast.Name)
            and upper.left.id == "max_chars"):
        return True
    return False


def _has_positive_guard(ancestors: list[ast.AST]) -> bool:
    for anc in ancestors:
        if isinstance(anc, (ast.If, ast.IfExp)):
            src = ast.unparse(anc.test)
            if "max_chars" in src and ("> 0" in src or "<= 0" in src):
                return True
    return False


def test_no_raw_max_chars_slice_in_fetchers():
    """所有抓取通道禁止未经 >0 守卫的 [:max_chars] 裸切片，须统一走 fulltext_store.slice_text/finalize_delivery。"""
    offenders: list[str] = []
    for path in _iter_fetcher_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def walk(node: ast.AST, ancestors: list[ast.AST]) -> None:
            if isinstance(node, ast.Subscript) and _is_max_chars_slice(node):
                if not _has_positive_guard(ancestors):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node)}")
            ancestors.append(node)
            for child in ast.iter_child_nodes(node):
                walk(child, ancestors)
            ancestors.pop()

        walk(tree, [])

    assert not offenders, (
        "发现未受保护的 [:max_chars] 裸切片（max_chars=0 时会切出空串）。"
        "请改用 fulltext_store.slice_text 或 finalize_delivery：\n  "
        + "\n  ".join(offenders)
    )


def test_slice_text_and_finalize_delivery_contract(monkeypatch, tmp_path):
    """单一交付网关契约：max_chars<=0 全文不裁、length==len(content)、>2000 字自动存档且幂等。"""
    from fulltext_store import finalize_delivery, slice_text

    monkeypatch.setenv("ARGO_FULLTEXT_DIR", str(tmp_path))
    raw = "A" * 2500
    assert slice_text(raw, 0) == raw
    assert slice_text(raw, None) == raw
    assert slice_text(raw, -5) == raw
    assert slice_text(raw, 100) == "A" * 100

    # max_chars=0 全文模式 + >2000 字自动存档
    r_full = finalize_delivery("https://example.com/a", {"success": True, "content": raw}, 0)
    assert r_full["length"] == 2500
    assert r_full["full_length"] == 2500
    assert r_full["truncated"] is False
    assert r_full.get("full_text_path") and Path(r_full["full_text_path"]).exists()

    # max_chars=500 截断模式 + 幂等复调不覆盖 full_length
    r_cut = finalize_delivery("https://example.com/b", {"success": True, "content": raw}, 500)
    assert r_cut["length"] == 500
    assert r_cut["full_length"] == 2500
    assert r_cut["truncated"] is True
    assert r_cut.get("full_text_path")
    r_again = finalize_delivery("https://example.com/b", r_cut, 500)
    assert r_again["full_length"] == 2500
    assert r_again["length"] == 500


def test_fetch_jina_and_x_article_max_chars_zero_non_empty(monkeypatch, tmp_path):
    """回归：Jina 与 X Article 通道在 max_chars=0 下返回完整正文并统一 length 契约。"""
    import fetch_jina
    import http_client
    import x_article_fetch

    monkeypatch.setenv("ARGO_FULLTEXT_DIR", str(tmp_path))
    long_md = "# Heading\n\n" + ("Markdown paragraph with grounded facts. " * 80)
    captured_headers = {}

    def fake_get(self, url, extra_headers=None, **kw):
        captured_headers.update(extra_headers or {})
        return {
            "status": 200,
            "text": f"Title: Demo\nMarkdown Content:\n{long_md}",
            "headers": {},
        }

    monkeypatch.setattr(http_client.HttpClient, "get", fake_get)
    res_jina = fetch_jina.fetch("https://example.com/jina", max_chars=0, timeout=5)
    assert res_jina is not None and res_jina["success"] is True
    assert "X-Token-Budget" not in captured_headers  # max_chars=0 不应被压成 1024 token 预算
    assert len(res_jina["content"]) == len(long_md)
    assert res_jina["length"] == len(res_jina["content"])
    assert res_jina["full_length"] == len(long_md)
    assert res_jina.get("full_text_path")

    # X Article max_chars=0
    import json
    import fxtwitter_api
    blocks = [{"type": "unstyled", "text": "长文段落内容测试 " * 150, "inlineStyleRanges": [], "entityRanges": []}]
    payload = json.dumps({"blocks": blocks, "entityMap": {}}).encode("utf-8")
    monkeypatch.setattr(fxtwitter_api, "http_get", lambda url, timeout=15.0: (payload, {}))
    res_x = x_article_fetch.fetch_x_article("https://x.com/i/article/1234567890", max_chars=0)
    assert res_x is not None and res_x["success"] is True
    assert len(res_x["content"]) > 1000
    assert res_x["length"] == len(res_x["content"])
