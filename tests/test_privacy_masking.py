#!/usr/bin/env python3
"""test_secret_display_masking.py — 密钥明文的显示与落盘隐私契约。

锁两件事（2026-11-29 隐私面 MECE 核查产出）：

1. usage_log 全记录脱敏：engine_errors 等自由文本字段若被上游报错回显
   密钥明文，落盘前必须替换为 [REDACTED_API_KEY]——此前只有 query/
   final_query 两个字段单独脱敏，自由文本是漏口。
2. 显示掩码单一口径：任何回显只准出现键名与尾 4 位（env_store.mask 是
   唯一真源）；mcp_setup 曾自带头 4 位 + 尾 4 位的双口径（违反 env_store
   安全红线）。

隐私不变式：密钥明文只允许存在于 env 文件（0600）、进程内存、出站
API 调用三处；任何更低权限的磁盘产物、日志、报告、显示都不该出现。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import usage_log  # noqa: E402

FAKE_KEY = "tvly-secret-abcdef123456"


def test_engine_error_echo_redacted_before_disk(tmp_path, monkeypatch):
    """上游报错回显密钥明文 → 落盘前必须替换为占位符，文件零明文。"""
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(tmp_path / "usage_log"))
    monkeypatch.setenv("ARGO_USAGE_LOG", "1")  # conftest 默认关，emit 需显式开
    # get_active_secrets 从 os.environ 收集 *_KEY 长值（≥8 字符）
    monkeypatch.setenv("TAVILY_API_KEY", FAKE_KEY)
    rec = {
        "query": "测试查询",
        "engine_errors": {"tavily": f"auth: invalid key {FAKE_KEY} for account"},
        "errors": 1,
    }
    clean = usage_log._sanitize_record(rec)
    detail = clean["engine_errors"]["tavily"]
    assert FAKE_KEY not in detail, "engine_errors 明文未脱敏"
    assert "[REDACTED_API_KEY]" in detail

    assert usage_log.emit("query", rec), "emit 失败"
    line = (tmp_path / "usage_log" / "query.jsonl").read_text(encoding="utf-8")
    assert FAKE_KEY not in line, "明文落盘"
    rec2 = json.loads(line)
    assert "[REDACTED_API_KEY]" in rec2["engine_errors"]["tavily"]


def test_display_mask_tail4_only_single_source(tmp_path, monkeypatch):
    """显示掩码单一口径：头 4 位不得出现，且与 env_store.mask 逐字一致。"""
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from env_store import mask as canonical_mask
    from mcp_setup import _mask_secret

    val = FAKE_KEY
    m = _mask_secret(val)
    assert val[:4] not in m, "显示掩码泄露头 4 位"
    assert val[-4:] in m, "尾 4 位是既定口径"
    assert m == canonical_mask(val), "掩码口径分裂（mcp_setup 与 env_store 不一致）"


def test_mask_never_returns_plaintext_for_any_length(tmp_path, monkeypatch):
    """任意长度（含 <8 的短串）掩码都不得回显明文。"""
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from mcp_setup import _mask_secret
    for v in ("abc", "abcdefgh", FAKE_KEY):
        m = _mask_secret(v)
        assert v not in m, f"短值 {v!r} 被回显"
