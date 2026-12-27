"""Unit tests for Blood Browser optional fetch backend (Stage 1)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engine_states
import fetch_blood
import fetch_browser


def test_blood_enabled_requires_env_and_binary(monkeypatch):
    monkeypatch.delenv("ARGO_FETCH_BROWSER", raising=False)
    assert fetch_blood.blood_enabled() is False
    monkeypatch.setenv("ARGO_FETCH_BROWSER", "blood")
    with mock.patch.object(fetch_blood, "blood_bin", return_value="/usr/local/bin/blood-browser"):
        assert fetch_blood.blood_enabled() is True
    with mock.patch.object(fetch_blood, "blood_bin", return_value=None):
        assert fetch_blood.blood_enabled() is False


def test_blood_fetch_blocks_private_url():
    with (
        mock.patch.object(fetch_blood, "blood_bin", return_value="/usr/local/bin/blood-browser"),
        mock.patch("subprocess.run") as run_mock,
    ):
        res = fetch_blood.blood_fetch("http://127.0.0.1:8080/secret")
    assert res["success"] is False
    assert res["fetch_method"] == engine_states.FETCH_BLOOD
    assert "url_safety" in res["error"]
    run_mock.assert_not_called()


def test_blood_fetch_parses_markdown_and_title():
    payload = {
        "markdown": "# Demo\n\nClean content extracted by Blood Browser.",
        "html": "<html><head><title>Demo Page</title></head><body>Demo</body></html>",
    }
    fake_proc = subprocess.CompletedProcess(args=["blood-browser"], returncode=0, stdout=json.dumps(payload), stderr="")
    with (
        mock.patch.object(fetch_blood, "blood_bin", return_value="/usr/local/bin/blood-browser"),
        mock.patch.object(fetch_blood, "check_url", return_value=(True, "ok")),
        mock.patch("subprocess.run", return_value=fake_proc) as run_mock,
    ):
        res = fetch_blood.blood_fetch("https://example.com", max_chars=2000, timeout=10.0)
    assert res["success"] is True
    assert res["fetch_method"] == engine_states.FETCH_BLOOD
    assert res["title"] == "Demo Page"
    assert "Clean content extracted" in res["content"]
    cmd = run_mock.call_args.args[0]
    assert "--insecure" not in cmd
    assert "--cookie" not in cmd
    assert "--main-only" in cmd


def test_blood_fetch_handles_timeout():
    with (
        mock.patch.object(fetch_blood, "blood_bin", return_value="/usr/local/bin/blood-browser"),
        mock.patch.object(fetch_blood, "check_url", return_value=(True, "ok")),
        mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="blood-browser", timeout=5.0)),
    ):
        res = fetch_blood.blood_fetch("https://example.com", timeout=5.0, hard_deadline_s=4.0)
    assert res["success"] is False
    assert res["fetch_method"] == engine_states.FETCH_BLOOD
    assert "timeout" in res["error"]


def test_browser_fetch_routes_to_blood_only_without_auth_or_actions(monkeypatch):
    monkeypatch.setenv("ARGO_FETCH_BROWSER", "blood")
    expected = {"url": "https://example.com", "content": "ok", "html": "", "title": "t", "length": 2, "success": True, "error": None, "fetch_method": engine_states.FETCH_BLOOD}
    with (
        mock.patch.object(fetch_blood, "blood_enabled", return_value=True),
        mock.patch.object(fetch_blood, "blood_fetch", return_value=expected) as bf,
    ):
        assert fetch_browser.browser_fetch("https://example.com")["fetch_method"] == engine_states.FETCH_BLOOD
        bf.assert_called_once()


def test_blood_fetch_batch_blocks_unsafe_and_parses_jsonl_envelope():
    jsonl = "\n".join([
        json.dumps({"url": "https://a.example/", "status": 200, "title": "Alpha", "data": {"markdown": "Alpha body", "html": "<p>A</p>"}}),
        json.dumps({"url": "https://b.example/", "status": 200, "title": "Beta", "data": {"markdown": "Beta body", "html": "<p>B</p>"}}),
    ])
    fake_proc = subprocess.CompletedProcess(args=["blood-browser"], returncode=0, stdout=jsonl, stderr="")

    def fake_check(url):
        return (False, "loopback") if "127.0.0.1" in url else (True, "ok")

    with (
        mock.patch.object(fetch_blood, "blood_bin", return_value="/usr/local/bin/blood-browser"),
        mock.patch.object(fetch_blood, "check_url", side_effect=fake_check),
        mock.patch("subprocess.run", return_value=fake_proc) as run_mock,
    ):
        out = fetch_blood.blood_fetch_batch(["https://a.example", "http://127.0.0.1/secret", "https://b.example"], concurrency=4)
    assert [r["success"] for r in out] == [True, False, True]
    assert out[0]["title"] == "Alpha" and out[0]["url"] == "https://a.example/"
    assert "url_safety" in out[1]["error"]
    assert out[2]["title"] == "Beta" and out[2]["content"] == "Beta body"
    cmd = run_mock.call_args.args[0]
    assert "-j" in cmd and "http://127.0.0.1/secret" not in cmd


def test_browser_fetch_batch_routing_and_budget_kw():
    import fetch_ego
    sentinel = [{"url": "https://example.com", "success": True, "fetch_method": engine_states.FETCH_BLOOD}]
    with (
        mock.patch.object(fetch_blood, "blood_enabled", return_value=True),
        mock.patch.object(fetch_blood, "blood_fetch_batch", return_value=sentinel) as bf_batch,
    ):
        assert fetch_browser.browser_fetch_batch(["https://example.com"]) == sentinel
        bf_batch.assert_called_once()
    with (
        mock.patch.object(fetch_ego, "ego_enabled", return_value=False),
        mock.patch.object(fetch_blood, "blood_enabled", return_value=True),
    ):
        assert fetch_ego.browser_budget_kw(20.0, 5.0) == {"hard_deadline_s": 15.0}
