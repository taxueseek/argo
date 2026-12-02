#!/usr/bin/env python3
"""test_usage_privacy_gate — 使用日志默认擦个人信息、保留查询语义（2026-12-02）。

背景：usage_log 是本机长期明文流水，query 会带进邮箱 / 手机 / 身份证 / 订单号 /
家目录 / token 链接。此前只有「原文」或「整条哈希」两态，后者让坏例归因读不到
查询。usage_privacy 走中间路线：只擦可识别的个人标识。

门禁部分：
  1. usage_log 落盘必须过 usage_privacy（删掉那一行调用，test_emit_scrubs_pii 红）；
  2. 语义保留：擦除后查询词序与非敏感词原样，引擎错误文本结构不变。
回退要求：把 _RULES 清空，前三条红。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import usage_log  # noqa: E402
import usage_privacy  # noqa: E402


def test_scrub_contacts_and_ids():
    s = usage_privacy.scrub_text(
        "张三 13800138000 的快递 邮箱 zhangsan@example.com 身份 11010119900307123X")
    assert "13800138000" not in s and "<phone>" in s
    assert "zhangsan@example.com" not in s and "<email>" in s
    assert "11010119900307123X" not in s and "<id>" in s
    # 语义保留：非敏感词原样
    assert "张三" in s and "快递" in s and "邮箱" in s


def test_scrub_home_path_and_token_url_and_creds():
    s = usage_privacy.scrub_text(
        "打开 /Users/someone/Documents/x.md 和 https://a.io/p?token=abc123&sig=zz "
        "password=hunter2 请查")
    assert "someone" not in s and "/Users/<home>" in s
    assert "token=abc123" not in s and "?<urlq>" in s
    assert "hunter2" not in s and "password=<cred>" in s
    assert "请查" in s


def test_keeps_short_numbers_ips_masked():
    s = usage_privacy.scrub_text("CVE-2025-32463 与 2026 年 报告，订单 2026120212345678，主机 192.168.1.20")
    assert "CVE-2025-32463" in s and "2026 年" in s
    assert "2026120212345678" not in s and "<num>" in s
    assert "192.168.1.20" not in s and "<ip>" in s


def test_scrub_data_walks_nested_values_only():
    obj = {"query": "联系 me@example.com", "engine_errors": {"e": "x <num>"},
           "n": 5, "lst": ["13800138000", 7]}
    out = usage_privacy.scrub_data(obj)
    assert out["query"] == "联系 <email>" and out["n"] == 5 and out["lst"][1] == 7
    assert out["lst"][0] == "<phone>" and set(out) == set(obj)


def test_emit_scrubs_pii(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(tmp_path / "usage_log"))
    monkeypatch.setenv("ARGO_USAGE_LOG", "1")
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts" / "search_cli.py")])
    assert usage_log.emit("query", {"query": "订单 2026120212345678 到哪了",
                                    "engine_errors": {"e": "bad me@example.com"}})
    rec = json.loads((tmp_path / "usage_log" / "query.jsonl")
                     .read_text(encoding="utf-8").splitlines()[-1])
    assert rec["query"] == "订单 <num> 到哪了"
    assert rec["engine_errors"]["e"] == "bad <email>"


def test_mask_mode_still_available(tmp_path, monkeypatch):
    """ARGO_USAGE_LOG_MASK=1 是更严的选项：query 整条哈希。"""
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(tmp_path / "usage_log"))
    monkeypatch.setenv("ARGO_USAGE_LOG", "1")
    monkeypatch.setenv("ARGO_USAGE_LOG_MASK", "1")
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts" / "search_cli.py")])
    assert usage_log.emit("query", {"query": "北京未来3天天气"})
    rec = json.loads((tmp_path / "usage_log" / "query.jsonl")
                     .read_text(encoding="utf-8").splitlines()[-1])
    assert rec["query"].startswith("[masked:8:") and "北京" not in rec["query"]


def test_emit_sanitizer_failure_returns_false_without_writing(tmp_path, monkeypatch):
    """脱敏器运行时异常不得逃出 emit，也不得把原始记录落盘。"""
    log_dir = tmp_path / "usage_log"
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(log_dir))
    monkeypatch.setenv("ARGO_USAGE_LOG", "1")
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts" / "search_cli.py")])

    def _boom(_data):
        raise RuntimeError("scrubber down")

    monkeypatch.setattr(usage_privacy, "scrub_data", _boom)
    assert usage_log.emit("query", {"query": "敏感查询", "engines_used": []}) is False
    assert not (log_dir / "query.jsonl").exists()
