#!/usr/bin/env python3
"""test_anchor_fastpath.py — 方案乙：跨域锚点层与快路径门控（离线）。

覆盖：纯数字禁单义（600519 不再进学术快路径、无前缀 PMID 不判）、
算式本地安全求值、CVE/ISBN/专利强形态直达、坐标对象、
fastpath 门控（显式 engine/local_first 不拦截、查无诚实零结果）、
文中单锚抽取。锚真实解析回退验证：把 detect_anchor 置为恒 None 时
算术与强形态用例必红（由 test_anchor_* 断言 fastpath 非 None 锁定）。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import search as _search  # noqa: E402
from anchors import (  # noqa: E402
    detect_anchor,
    eval_calc_expression,
    find_strong_anchors,
    is_calc_expression,
)

_KW = dict(engine="auto", local_first=False, video_only=False, grok=False,
           force_search=False, input_kind="auto", n=5, mode="auto",
           depth="fast", tier="daily", kind="keyword", timing=None,
           envelope=False)


def test_pure_digits_not_single_meaning():
    assert detect_anchor("600519")["resolve_mode"] == "disambiguate"
    assert detect_anchor("600519", intent="academic")["kind"] == "pmid"
    assert detect_anchor("2024") is None  # 年份不进候选
    assert _search._identifier_fastpath("600519", **_KW, cache=None) is None


def test_calc_anchor_and_eval():
    a = detect_anchor("sqrt(2)+log(10)")
    assert a["kind"] == "calc" and a["resolve_mode"] == "compute"
    assert abs(eval_calc_expression("sqrt(2)+log(10)") - 2.41421356237) < 1e-9
    assert not is_calc_expression("1.2.3")  # 版本号不算式
    assert not is_calc_expression("1,2")  # 整数对不算式
    out = _search._anchor_fastpath("sqrt(2)+log(10)", **_KW)
    assert out is not None and out["count"] == 1 and "2.414213562" in out["results"][0]["title"]


def test_strong_forms_direct():
    assert detect_anchor("CVE-2024-3094")["kind"] == "cve"
    assert detect_anchor("9780132350884")["kind"] == "isbn"
    assert detect_anchor("US10498105B1")["kind"] == "patent"
    found = find_strong_anchors("请核查 CVE-2024-3094 与专利 US10498105B1")
    kinds = {f["kind"] for f in found}
    assert {"cve", "patent"} <= kinds


def test_fake_anchor_honest_not_found():
    out = _search._anchor_fastpath("CVE-2099-00001", **_KW)
    assert out is not None and out["count"] == 0 and out["outcome"] == "empty"
    assert out["anchor_resolve"]["status"] == "not_found"


def test_coordinate_object():
    a = detect_anchor("31.2304, 121.4737")
    assert a["kind"] == "coordinate" and a["resolve_mode"] == "object"
    out = _search._anchor_fastpath("31.2304, 121.4737", **_KW)
    assert out is not None and out["count"] == 1


def test_fastpath_gating():
    assert _search._anchor_fastpath("sqrt(2)+log(10)", **{**_KW, "engine": "wolframalpha"}) is None
    assert _search._anchor_fastpath("sqrt(2)+log(10)", **{**_KW, "local_first": True}) is None
    assert _search._anchor_fastpath("今天有什么新闻", **_KW) is None
    # 纯数字多义禁单义不变，但 ashare 候选现在先探行情一手源（2026-12-22）：
    # 探针未命中（打桩空返）回 None 交管线，命中则并列回显（见
    # test_anchor_disambiguate_and_calc 的探针用例）。此处断言门控不因探针放宽。
    with patch.object(_search, "engine_search", return_value=[]):
        assert _search._anchor_fastpath("600519", **_KW) is None
