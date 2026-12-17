"""grok_auth 的离线契约：令牌解析、过期判断、存取、OAuth 回落与自动刷新。

全部不联网：刷新路径用 monkeypatch 顶掉 `grok_auth._post_form`。
"""

from __future__ import annotations

import base64
import json
import os
import time

import pytest

import grok_auth


def _jwt(exp: int | None) -> str:
    def b64(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    payload = {} if exp is None else {"exp": exp}
    return b64({"alg": "none"}) + "." + b64(payload) + ".sig"


def _store(**over) -> dict:
    base = {
        "access_token": _jwt(int(time.time()) + 3600),
        "refresh_token": "refresh-value",
        "id_token": "id-value",
        "token_endpoint": grok_auth.XAI_OAUTH_ISSUER + "/oauth2/token",
        "base_url": grok_auth.XAI_API_BASE,
        "last_refresh": str(int(time.time())),
    }
    base.update(over)
    return base


@pytest.fixture(autouse=True)
def _isolated_auth_file(tmp_path, monkeypatch):
    target = tmp_path / "grok-auth.json"
    monkeypatch.setenv(grok_auth.AUTH_ENV_OVERRIDE, str(target))
    yield target


def test_auth_file_path_honours_override(_isolated_auth_file):
    assert grok_auth.auth_file_path() == _isolated_auth_file


def test_jwt_exp_parses_and_tolerates_non_jwt():
    assert grok_auth.jwt_exp(_jwt(12345)) == 12345
    assert grok_auth.jwt_exp("not-a-jwt") is None
    assert grok_auth.jwt_exp(_jwt(None)) is None


def test_token_is_expiring_uses_skew():
    assert grok_auth.token_is_expiring(_jwt(1), 120)
    assert not grok_auth.token_is_expiring(_jwt(int(time.time()) + 10_000), 120)


def test_store_roundtrip_and_permissions(_isolated_auth_file):
    grok_auth.save_store(_store(), _isolated_auth_file)
    loaded = grok_auth.load_store(_isolated_auth_file)
    assert loaded and loaded["refresh_token"] == "refresh-value"
    if os.name != "nt":
        assert (os.stat(_isolated_auth_file).st_mode & 0o777) == 0o600


def test_has_credentials_requires_both_tokens(_isolated_auth_file):
    assert not grok_auth.has_credentials(_isolated_auth_file)
    grok_auth.save_store(_store(), _isolated_auth_file)
    assert grok_auth.has_credentials(_isolated_auth_file)
    grok_auth.save_store(_store(refresh_token=""), _isolated_auth_file)
    assert not grok_auth.has_credentials(_isolated_auth_file)


def test_access_token_returns_empty_without_store(_isolated_auth_file):
    assert grok_auth.access_token(_isolated_auth_file) == ""


def test_access_token_refreshes_when_expired(_isolated_auth_file, monkeypatch):
    grok_auth.save_store(_store(access_token=_jwt(1)), _isolated_auth_file)
    fresh = _jwt(int(time.time()) + 21_600)
    calls: list[tuple[str, dict]] = []

    def fake_post(url, fields):
        calls.append((url, dict(fields)))
        return {"access_token": fresh, "refresh_token": "rotated-refresh"}

    monkeypatch.setattr(grok_auth, "_post_form", fake_post)
    token = grok_auth.access_token(_isolated_auth_file)

    assert token == fresh
    assert calls and calls[0][1]["grant_type"] == "refresh_token"
    saved = grok_auth.load_store(_isolated_auth_file)
    assert saved["refresh_token"] == "rotated-refresh"


def test_access_token_keeps_old_token_when_refresh_fails(_isolated_auth_file, monkeypatch):
    stale = _jwt(1)
    grok_auth.save_store(_store(access_token=stale), _isolated_auth_file)

    def boom(url, fields):
        raise RuntimeError("oauth_refresh_failed: HTTP 400")

    monkeypatch.setattr(grok_auth, "_post_form", boom)
    # 交回旧令牌而不是空串：调用方拿到 401 才能如实上报，不被当成「0 结果」
    assert grok_auth.access_token(_isolated_auth_file) == stale


def test_refresh_rejects_non_xai_endpoint(_isolated_auth_file):
    grok_auth.save_store(_store(token_endpoint="https://evil.example/token"), _isolated_auth_file)
    with pytest.raises(RuntimeError) as err:
        grok_auth.refresh_store(grok_auth.load_store(_isolated_auth_file))
    assert "oauth_refresh_invalid_endpoint" in str(err.value)


def test_logout_removes_store(_isolated_auth_file):
    grok_auth.save_store(_store(), _isolated_auth_file)
    assert grok_auth.delete_store(_isolated_auth_file) is True
    assert grok_auth.delete_store(_isolated_auth_file) is False
    assert grok_auth.load_store(_isolated_auth_file) is None


def test_status_payload_reports_expiry(_isolated_auth_file, capsys):
    grok_auth.save_store(_store(), _isolated_auth_file)
    assert grok_auth.main(["status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["authenticated"] is True
    assert payload["refresh_token_present"] is True
    assert payload["access_expires_at"] > int(time.time())