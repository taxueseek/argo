#!/usr/bin/env python3
"""Kaze v2 Playwright MCP 适配、零副作用 socket 探测与 serp_spec 提取修复回归测试。"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import kaze_adapter as ka  # noqa: E402
import runtime as rt  # noqa: E402
import serp_spec  # noqa: E402


def test_kaze_available_false_when_socket_missing(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text("// stub", encoding="utf-8")
    monkeypatch.setattr(rt, "KAZE_BRIDGE", str(bridge))
    monkeypatch.setattr(rt, "KAZE_SOCKET", str(tmp_path / "mcp.sock"))
    res = rt.kaze_available()
    assert res["available"] is False
    assert res["error"] == "kaze_not_running"


def test_kaze_available_true_when_unix_socket_accepts(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text("// stub", encoding="utf-8")
    sock_path = Path(tempfile.gettempdir()) / f"kaze-test-{os.getpid()}.sock"
    if sock_path.exists():
        sock_path.unlink()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(str(sock_path))
        srv.listen(1)
        monkeypatch.setattr(rt, "KAZE_BRIDGE", str(bridge))
        monkeypatch.setattr(rt, "KAZE_SOCKET", str(sock_path))
        res = rt.kaze_available()
        assert res["available"] is True
        assert res["error"] is None
    finally:
        srv.close()
        if sock_path.exists():
            sock_path.unlink()


def test_extract_result_json_parses_kaze_v2_sections():
    raw = (
        "### Result\n"
        '{"url":"https://www.zhihu.com/","title":"知乎","results":[{"title":"A","url":"https://a.example"}],"wall":""}\n\n'
        "### Page\n"
        "- URL: https://www.zhihu.com/\n"
    )
    data = ka._extract_result_json(raw)
    assert isinstance(data, dict)
    assert data["title"] == "知乎"
    assert len(data["results"]) == 1


def test_extract_result_json_handles_double_encoded_status():
    raw = '### Result\n{"ok":true,"backend":"electron","browser":{"connected":true}}\n'
    data = ka._extract_result_json(raw)
    assert data["ok"] is True and data["browser"]["connected"] is True


def test_serp_spec_fixes_xhs_and_bilibili_selectors():
    xhs_js = serp_spec.build_serp_js("xiaohongshu", 5)
    assert 'a.title, a[href*="/search_result/"]' in xhs_js
    bili_js = serp_spec.build_serp_js("bilibili", 5)
    assert ".bili-video-card__info--tit" in bili_js
    assert "tEl.getAttribute('title')" in bili_js


def test_kaze_open_mcp_refuses_launch_when_socket_down(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text("// stub", encoding="utf-8")
    monkeypatch.setattr(rt, "KAZE_BRIDGE", str(bridge))
    monkeypatch.setattr(rt, "KAZE_SOCKET", str(tmp_path / "missing.sock"))
    monkeypatch.setattr(ka, "KAZE_ALLOW_LAUNCH", False)
    mcp, err = ka._open_mcp(10)
    assert mcp is None
    assert err is not None and "kaze_unavailable" in err
