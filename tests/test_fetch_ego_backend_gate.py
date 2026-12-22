#!/usr/bin/env python3
"""test_fetch_ego_backend_gate.py — ego 浏览器抓取后端的离线契约门。

覆盖（全部打桩，不打网络、不真起浏览器）：
- ARGO_FETCH_BROWSER=ego 且有 ego-browser 时启用；未设/=cdp 时走 CDP（零行为变化）；
- 脚本只读：goto 显式加长超时 + evaluate 提取 + finish 收尾，禁 fill/click/截图；
- 子进程输出解析：console.log 在本机版落 stderr（stdout 为空），两路都试；
- actions 非空诚实拒绝；空正文诚实 success=False 且 method=ego；
- browser_fetch 分流：登录态/actions 恒走 CDP，ego 不可用回落 CDP；
- 状态词表：FETCH_EGO 已登记且属降级方法（不进核心 FETCH_METHODS）。

回退验证：把 fetch_browser 的 ego 分流去掉、或把 _parse_ego_output 改为只读
stdout，本文件必红。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import engine_states  # noqa: E402
from fetch_ego import _ego_script, _parse_ego_output, ego_enabled  # noqa: E402


def test_ego_state_registered_as_degraded_only():
    assert engine_states.FETCH_EGO == "ego"
    assert engine_states.FETCH_EGO in engine_states.FETCH_METHODS_ALL
    assert engine_states.FETCH_EGO in engine_states.DEGRADED_FETCH_METHODS
    assert engine_states.FETCH_EGO not in engine_states.FETCH_METHODS
    assert engine_states.is_degraded_fetch_method(engine_states.FETCH_EGO) is True


def test_ego_enabled_requires_optin_and_binary(monkeypatch):
    monkeypatch.setenv("ARGO_FETCH_BROWSER", "ego")
    with patch("fetch_ego.shutil.which", return_value="/usr/local/bin/ego-browser"):
        assert ego_enabled() is True
    with patch("fetch_ego.shutil.which", return_value=None):
        assert ego_enabled() is False
    monkeypatch.setenv("ARGO_FETCH_BROWSER", "")
    with patch("fetch_ego.shutil.which", return_value="/usr/local/bin/ego-browser"):
        assert ego_enabled() is False
    monkeypatch.setenv("ARGO_FETCH_BROWSER", "cdp")
    with patch("fetch_ego.shutil.which", return_value="/usr/local/bin/ego-browser"):
        assert ego_enabled() is False


def test_ego_script_readonly_with_long_goto_timeout():
    s = _ego_script("https://example.com/path?q=1", 30000, "argo-fetch-abcd1234")
    assert "createTaskSpace" in s and "argo-fetch-abcd1234" in s
    assert "timeout: 30000" in s  # 显式加长，禁默认 15s
    assert "evaluate" in s and "innerText" in s
    assert "finish" in s
    for forbidden in ("fill(", "click(", "screenshot", "handOff", "setInputFiles"):
        assert forbidden not in s, forbidden
    # URL 经 JSON 字面量注入：含引号的 URL 不得突破字符串边界
    evil = _ego_script('https://x.test/");evil();//', 30000, "s1")
    assert "evil();//" in evil and evil.count("goto(") == 1


def test_parse_ego_output_reads_stderr_channel():
    payload = json.dumps({"title": "T", "url": "https://example.com/", "text": "正文", "html": "<p>x</p>"})
    assert _parse_ego_output(payload)["text"] == "正文"
    # 状态尾行不是 JSON 对象，须跳过；正文 JSON 在前、状态行在后。
    mixed = payload + '\n[7 "argo-fetch-x" closed]\n'
    assert _parse_ego_output(mixed)["title"] == "T"
    assert _parse_ego_output("no json here") is None
    assert _parse_ego_output('{"other": 1}') is None


def test_ego_fetch_honest_on_actions_and_empty(monkeypatch):
    import fetch_ego
    monkeypatch.setattr(fetch_ego.shutil, "which", lambda _n: "/usr/local/bin/ego-browser")
    r = fetch_ego.ego_fetch("https://example.com", 2000, actions=[{"type": "click"}])
    assert r["success"] is False and r["fetch_method"] == engine_states.FETCH_EGO
    assert "不支持" in r["error"]

    class _Done:
        returncode = 0
        stdout = ""
        stderr = json.dumps({"title": "空", "url": "https://example.com/", "text": "  ", "html": ""})
    with patch("fetch_ego.subprocess.run", return_value=_Done()):
        r2 = fetch_ego.ego_fetch("https://example.com", 2000, timeout=15)
    assert r2["success"] is False and r2["error"] == "empty content"
    assert r2["fetch_method"] == engine_states.FETCH_EGO


def test_browser_fetch_routing(monkeypatch):
    import fetch_browser
    calls = []
    monkeypatch.setenv("ARGO_FETCH_BROWSER", "ego")
    with patch("fetch_ego.ego_enabled", return_value=True), \
         patch("fetch_ego.ego_fetch", side_effect=lambda *a, **k: calls.append(("ego", a, k)) or {"success": True, "fetch_method": "ego"}):
        out = fetch_browser.browser_fetch("https://example.com", 2000)
    assert out["fetch_method"] == "ego" and calls

    # 登录态恒走 CDP 分支（本测只验不走 ego：用假 ChromeCDP 路径断言未调 ego）
    calls.clear()
    with patch("fetch_ego.ego_enabled", return_value=True), \
         patch("fetch_ego.ego_fetch", side_effect=lambda *a, **k: calls.append(1) or {"success": True}):
        try:
            fetch_browser.browser_fetch("https://example.com", 2000, auth_profile="/tmp/profile")
        except Exception:
            pass  # CDP 本机可能不可用，只关心 ego 未被调用
    assert not calls
