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


def test_secret_guard_does_not_corrupt_non_secret_argo_env(monkeypatch):
    """非密钥类的 ARGO_* 配置（如模式、目录）不得被当作密钥误脱敏正文。"""
    import secret_guard

    monkeypatch.setenv("ARGO_TEST_NONSECRET_MODE", "comprehensive")
    monkeypatch.setenv("ARGO_TEST_FAKE_API_KEY", FAKE_KEY)
    text = f"This comprehensive report leaked {FAKE_KEY} via http://alice:topsecret99@proxy.test:8080/a"
    redacted = secret_guard.redact_text(text)
    assert "comprehensive" in redacted, "普通 ARGO_* 配置误杀正文"
    assert FAKE_KEY not in redacted, "真实 ARGO_*_API_KEY 未脱敏"
    assert "topsecret99" not in redacted, "URL Basic Auth 密码未脱敏"
    assert "http://alice:[REDACTED]@proxy.test:8080/a" in redacted


def test_seek_multihop_skips_sensitive_files_and_sets_0600(tmp_path, monkeypatch):
    """seek_multihop 即使开启 dots=True 也必须硬拦截 .env / 私钥文件，且 DB 权限收敛为 0600。"""
    monkeypatch.syspath_prepend(str(ROOT / "sub-skills" / "local-seek" / "scripts"))
    import seek_multihop as smh

    (tmp_path / ".env").write_text(f"API_KEY={FAKE_KEY}\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("SECRET=should_never_index_12345\n", encoding="utf-8")
    (tmp_path / "id_rsa").write_text("dummy_ssh_key_material_do_not_index\n", encoding="utf-8")
    (tmp_path / "cert.pem").write_text("dummy_pem_cert_material_do_not_index\n", encoding="utf-8")
    (tmp_path / "doc.md").write_text("普通研究笔记，用于验证多跳索引正常工作。", encoding="utf-8")

    db_file = tmp_path / "cache" / "mh.db"
    meta = smh.sync_index(tmp_path, db_path=db_file, dots=True)
    assert meta["indexed_files"] == 1
    if os.name == "posix":
        assert (db_file.stat().st_mode & 0o777) == 0o600
        assert (db_file.parent.stat().st_mode & 0o777) == 0o700
    raw_db = db_file.read_bytes()
    assert FAKE_KEY.encode() not in raw_db
    assert b"should_never_index_12345" not in raw_db


def test_envfile_collection_only_secret_names(tmp_path, monkeypatch):
    """envfile 分支与进程 env 分支同口径：只收密钥类命名。

    此前宽松收集（仅排除 _DIR/_MODE 等配置后缀），非密钥名长值被当密钥
    误入集合，mailto= 正文里的联系邮箱被误杀成 [REDACTED_API_KEY]。
    """
    envfile = tmp_path / "env"
    envfile.write_text(
        "ARGO_CONTACT_EMAIL=researcher.taxue@example.org\n"
        f"BOCHA_API_KEY={FAKE_KEY}\n"
        "ARGO_NOTE=a very long free-form note value that is not a secret\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ARGO_ENV_FILE", str(envfile))
    import secret_guard

    secrets = secret_guard.get_active_secrets()
    assert FAKE_KEY in secrets, "真密钥未从 envfile 收集"
    assert "researcher.taxue@example.org" not in secrets, "联系邮箱误入密钥集合"
    assert "a very long free-form note value that is not a secret" not in secrets

    redacted = secret_guard.redact_text("请发邮件到 researcher.taxue@example.org 咨询")
    assert "researcher.taxue@example.org" in redacted, "正文邮箱被误脱敏"
