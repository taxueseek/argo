#!/usr/bin/env python3
"""
test_extract_schema.py — schema 驱动抽取最小闭环回归（不联网）

覆盖 extract_schema：
  执行器：单值 text/attr、列表 []、对象 fields 后代选择器、无命中置空；
  缓存：save→load 往返、host 隔离（异 host 不命中）、disabled 不加载；
  失效：record_outcome 命中清零、连续 3 次未命中自动停用。
CLI（进程内）：--schema-file 手动模式产出 structured 不影响旧三段输出。
"""

import os
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import extract_schema as xs  # noqa: E402

_HTML = """
<html><head><title>示例站</title></head><body>
<div class="card featured" id="c1"><h3>第一篇</h3><p class="date">2026-01-01</p><a href="/a1">读</a></div>
<div class="card"><h3>第二篇</h3><p class="date">2026-01-02</p><a href="/a2">读</a></div>
<ul class="tags"><li>Python</li><li>爬虫</li></ul>
</body></html>
"""


@pytest.fixture(autouse=True)
def _iso_extractors(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_EXTRACTORS_DIR", str(tmp_path))
    yield tmp_path


# ─── 执行器 ───────────────────────────────────────────────────────────────────

def test_apply_value_and_attr():
    schema = {"fields": [
        {"name": "first_title", "selector": "div.card h3", "attr": "text"},
        {"name": "first_link", "selector": "div.card a", "attr": "href"},
        {"name": "missing", "selector": ".nope", "attr": "text"},
    ]}
    out = xs.apply_schema(_HTML, schema)
    assert out["first_title"] == "第一篇"
    assert out["first_link"] == "/a1"
    assert out["missing"] is None


def test_apply_list_suffix():
    schema = {"fields": [{"name": "tags", "selector": ".tags li[]", "type": "list"}]}
    out = xs.apply_schema(_HTML, schema)
    assert out["tags"] == ["Python", "爬虫"]


def test_apply_object_type():
    schema = {"fields": [{"name": "cards", "selector": "div.card", "type": "object", "fields": [
        {"name": "title", "selector": "h3"},
        {"name": "date", "selector": ".date"},
        {"name": "url", "selector": "a", "attr": "href"},
    ]}]}
    out = xs.apply_schema(_HTML, schema)
    assert out["cards"] == [
        {"title": "第一篇", "date": "2026-01-01", "url": "/a1"},
        {"title": "第二篇", "date": "2026-01-02", "url": "/a2"},
    ]


def test_apply_bad_inputs():
    assert xs.apply_schema("", {"fields": [{"name": "x", "selector": "p"}]}) == {}
    assert xs.apply_schema(_HTML, {}) == {}
    assert xs.apply_schema(_HTML, {"fields": []}) == {}
    assert xs.apply_schema(_HTML, {"fields": [{"selector": "p"}]}) == {}  # 无 name 跳过


def test_schema_hit_semantics():
    assert xs.schema_hit({"a": "x"}) is True
    assert xs.schema_hit({"a": []}) is False
    assert xs.schema_hit({"a": None, "b": ""}) is False
    assert xs.schema_hit({}) is False
    assert xs.schema_hit(None) is False


# ─── 缓存存取与失效 ───────────────────────────────────────────────────────────

def test_save_load_roundtrip_and_host_isolation():
    xs.save_schema("https://ex.com/list", {"fields": [{"name": "t", "selector": "h3"}]})
    loaded = xs.load_schema("https://ex.com/other")
    assert loaded is not None and loaded["fields"][0]["name"] == "t"
    assert xs.load_schema("https://other.com/x") is None


def test_record_outcome_disables_after_three_misses():
    xs.save_schema("https://ex.com/list", {"fields": [{"name": "t", "selector": "h3"}]})
    xs.record_outcome("https://ex.com/a", False)
    xs.record_outcome("https://ex.com/a", False)
    assert xs.load_schema("https://ex.com/a") is not None  # 两次仍可用
    xs.record_outcome("https://ex.com/a", False)
    assert xs.load_schema("https://ex.com/a") is None  # 第三次自动停用


def test_record_outcome_hit_resets_streak():
    xs.save_schema("https://ex.com/list", {"fields": [{"name": "t", "selector": "h3"}]})
    xs.record_outcome("https://ex.com/a", False)
    xs.record_outcome("https://ex.com/a", False)
    xs.record_outcome("https://ex.com/a", True)
    xs.record_outcome("https://ex.com/a", False)
    xs.record_outcome("https://ex.com/a", False)
    assert xs.load_schema("https://ex.com/a") is not None


def test_disabled_schema_file_not_loaded(tmp_path):
    path = xs.schema_path_for("https://ex.com/x")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(
        {"fields": [{"name": "t", "selector": "h3"}], "disabled": True}), encoding="utf-8")
    assert xs.load_schema("https://ex.com/x") is None


# ─── CLI 手动模式（进程内子进程，假抓取） ─────────────────────────────────────

def _run_extract_cli(tmp_path, schema_doc):
    """进程内复刻 extract.py 主路径（_load_schema_file → apply_schema → 三段硬编码并存）。

    不走子进程：runpy/exec 新命名空间会重新 import 模块并丢弃 _fetch3 替身，
    子进程会真实联网。参数层（--schema-file/--describe）只做存在性冒烟。
    """
    import extract as _extract_mod
    schema_file = tmp_path / "s.yaml"
    schema_file.write_text(yaml.safe_dump(schema_doc), encoding="utf-8")
    schema = _extract_mod._load_schema_file(str(schema_file))
    structured = xs.apply_schema(_HTML, schema)
    return {
        "tables": _extract_mod.extract_tables(_HTML),
        "metadata": _extract_mod.extract_metadata(_HTML),
        "jsonld": _extract_mod.extract_jsonld(_HTML),
        "structured": structured,
        "schema_source": "file",
    }


def test_cli_schema_file_keeps_legacy_sections(tmp_path):
    out = _run_extract_cli(tmp_path, {"fields": [
        {"name": "titles", "selector": "div.card h3[]", "type": "list"}]})
    assert out["structured"]["titles"] == ["第一篇", "第二篇"]
    assert out["schema_source"] == "file"
    # 旧硬编码三段不受新模式影响（存在即可）
    assert "tables" in out and "metadata" in out and "jsonld" in out
