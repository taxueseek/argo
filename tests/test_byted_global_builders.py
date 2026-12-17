#!/usr/bin/env python3
"""豆包搜索 Global 图片档 builder：混合 Snippet 过滤、图片输入契约、错误处理。"""
from __future__ import annotations
import base64
from pathlib import Path
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engines_builders_byted_global as bg  # noqa: E402
from search_outcome import is_search_outcome  # noqa: E402


def _doc(url="https://example.com/page", title="山东大学"):
    return {
        "Rank": 0,
        "Url": url,
        "Title": title,
        "Snippet": [
            {"Type": "text", "Text": f"{title}简介"},
            {"Type": "image", "Image": {"Width": 800, "Height": 600, "ImageUrl": "https://img.example.com/a.jpg", "Alt": "校园"}},
            {"Type": "image", "Image": {"Width": 640, "Height": 480, "ImageUrl": "https://img.example.com/b.jpg", "Alt": ""}},
        ],
        "DocumentInfo": {"PublishTime": "2026-01-01"},
        "HostInfo": {"Hostname": "example.com"},
    }


def test_split_snippets_filters_by_type():
    text, images = bg._split_snippets(_doc())
    assert text == "山东大学简介"
    assert [i["image_url"] for i in images] == ["https://img.example.com/a.jpg", "https://img.example.com/b.jpg"]
    assert images[0]["width"] == 800


def test_image_builder_filters_and_limits(monkeypatch):
    captured = {}

    def fake_post(engine, body, timeout):
        captured["body"] = body
        return {"Documents": [_doc(), _doc(url="https://example.com/page2", title="其他")]}, ""

    monkeypatch.setattr(bg, "_post_global", fake_post)
    handler = bg._build_byted_global_image_engine({"_name": "byted_global_image", "timeout": 10})
    rows = handler("山东大学", n=3)
    assert captured["body"]["SearchType"] == "image"
    assert captured["body"]["DocCount"] == 3
    assert captured["body"]["MaxImageCountPerDoc"] == 3
    assert len(rows) == 3
    assert rows[0]["image_url"] == "https://img.example.com/a.jpg"
    assert rows[0]["url"] == "https://img.example.com/a.jpg"
    assert rows[0]["image_width"] == 800
    assert rows[0]["metadata"]["page_url"] == "https://example.com/page"
    assert rows[1]["image_url"] == "https://img.example.com/b.jpg"


def test_visual_builder_url_input(monkeypatch):
    captured = {}

    def fake_post(engine, body, timeout):
        captured["body"] = body
        return {"Documents": [_doc()]}, ""

    monkeypatch.setattr(bg, "_post_global", fake_post)
    handler = bg._build_byted_global_visual_engine({"_name": "byted_global_visual", "timeout": 10})
    rows = handler("https://example.com/query.jpg", n=2)
    assert captured["body"]["SearchType"] == "visual"
    assert captured["body"]["Query"] == ""
    assert captured["body"]["ImageQuery"] == {"Url": "https://example.com/query.jpg"}
    assert rows and rows[0]["url"] == "https://example.com/page"
    assert rows[0]["image_url"] == "https://img.example.com/a.jpg"
    assert rows[0]["image_width"] == 800


def test_visual_builder_local_base64_input(tmp_path, monkeypatch):
    image = tmp_path / "query.png"
    payload = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    image.write_bytes(payload)
    captured = {}

    def fake_post(engine, body, timeout):
        captured["body"] = body
        return {"Documents": []}, ""

    monkeypatch.setattr(bg, "_post_global", fake_post)
    handler = bg._build_byted_global_visual_engine({"_name": "byted_global_visual", "timeout": 10})
    rows = handler(str(image), n=2)
    assert rows == []
    b64 = captured["body"]["ImageQuery"]["ImageBase64"]
    assert not b64.startswith("data:")
    assert base64.b64decode(b64).startswith(b"\x89PNG")


def test_visual_builder_rejects_non_image_query():
    handler = bg._build_byted_global_visual_engine({"_name": "byted_global_visual", "timeout": 10})
    out = handler("这不是图片", n=2)
    assert is_search_outcome(out)
    assert out["errors"]


def test_extract_api_error_variants():
    assert "bad query" in bg._extract_api_error({
        "ResponseMetadata": {"Error": {"Code": "10400", "Message": "bad query"}},
    })
    assert "quota" in bg._extract_api_error({"Result": {"ErrorCode": 429, "ErrorMsg": "quota"}})
    assert bg._extract_api_error({"Result": {"ErrorCode": 0, "Documents": []}}) == ""


def test_post_global_reports_missing_key(monkeypatch):
    monkeypatch.delenv("ARGO_BYTED_API_KEY", raising=False)
    monkeypatch.delenv("ARGO_WEB_SEARCH_API_KEY", raising=False)
    monkeypatch.delenv("WEB_SEARCH_API_KEY", raising=False)
    result, error = bg._post_global("byted_global_image", {"Query": "x"}, 5)
    assert result is None and "缺 ARGO_BYTED_API_KEY" in error
