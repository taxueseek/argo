"""Exercise the Responses request path without live API calls or local credentials."""
import json
import os
from unittest.mock import Mock

import pytest

import budget
import engine_states as st
import engines_builders_grok as grok
import quota


def engine(name="grok_web"):
    return grok.build_grok_engine({"_name": name})


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("ARGO_GROK_", "ARGO_QUOTA_GROK_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("ARGO_ENV_FILE", str(tmp_path / "env"))
    monkeypatch.setenv("XAI_API_KEY", "test-official")
    monkeypatch.setenv("ARGO_PAID_SEARCH", "auto")
    monkeypatch.setattr(budget, "load_budgets", lambda: {})
    monkeypatch.setattr(quota, "_state_path", lambda: tmp_path / "quota.json")
    monkeypatch.setattr(quota, "_manager", None)


@pytest.fixture
def post(monkeypatch):
    response = {"status": "completed", "output": [],
                "citations": ["https://example.org/a", "https://other.example/a"],
                "usage": {"input_tokens": 17, "server_side_tool_usage_details": {"web_search_calls": 1}}}
    mock = Mock(return_value={"status": 200, "text": json.dumps(response)})
    monkeypatch.setattr(grok.HttpClient, "post", mock)
    return mock


def test_single_explicit_web_request(post):
    rows = engine()("query", grok_explicit=True, include_domains=["example.org"])
    assert [r["url"] for r in rows] == ["https://example.org/a"]
    assert rows[0]["grok_usage"] == {"input_tokens": 17, "web_search_calls": 1}
    post.assert_called_once()
    url, body = post.call_args.args
    assert url == "https://api.x.ai/v1/responses"
    assert body["tools"] == [{"type": "web_search", "filters": {"allowed_domains": ["example.org"]}}]
    assert body["max_turns"] == 2 and not body["store"]
    assert not post.call_args.kwargs["follow_redirects"]
    assert post.call_args.kwargs["extra_headers"]["Authorization"] == "Bearer test-official"
    assert quota.get_quota_manager().get_stats()["grok_web"]["used"] == 1


def test_x_window_author_and_media(post, monkeypatch):
    monkeypatch.setenv("ARGO_GROK_IMAGE_UNDERSTANDING", "1")
    monkeypatch.setenv("ARGO_GROK_VIDEO_UNDERSTANDING", "1")
    post.return_value["text"] = json.dumps({"status": "completed", "output": [], "created_at": 1_800_000_000,
        "usage": {"server_side_tool_usage_details": {"x_posts_fetched": 2}},
        "citations": ["https://x.com/Example/status/1975607901571199086",
                      "https://x.com/Other/status/1975607901571199087"]})
    rows = engine("grok_x")("from:Example query", since="2025-10-01", until="2025-11-01", grok_explicit=True)
    assert [r["author"] for r in rows] == ["Example"]
    assert post.call_args.args[1]["tools"] == [{"type": "x_search", "allowed_x_handles": ["Example"],
        "from_date": "2025-10-01", "to_date": "2025-11-01",
        "enable_image_understanding": True, "enable_video_understanding": True}]


def test_custom_endpoint_requires_exact_binding(post, monkeypatch):
    from engine_env import missing_env_for
    from engines import get_engine_spec

    spec = get_engine_spec("grok_web")
    assert not missing_env_for("grok_web", spec)
    base = "https://search.example/v1"
    monkeypatch.setenv("ARGO_GROK_BASE_URL", base + "/")
    monkeypatch.setenv("ARGO_GROK_API_KEY", "test-bound")
    monkeypatch.setenv("ARGO_GROK_KEY_BASE_URL", base + "/other")
    assert missing_env_for("grok_web", spec) == ["ARGO_GROK_KEY_BASE_URL"]
    search = engine()
    err = search("q", grok_explicit=True)
    assert err["items"] == [] and err["errors"] and "error" in err["errors"][0]
    post.assert_not_called()
    monkeypatch.setenv("ARGO_GROK_KEY_BASE_URL", base)
    assert not missing_env_for("grok_web", spec)
    monkeypatch.setenv("ARGO_GROK_MODEL", "test-model")
    search("q", grok_explicit=True)
    assert post.call_args.args[0] == base + "/responses"
    assert post.call_args.args[1]["model"] == "test-model"
    assert post.call_args.kwargs["extra_headers"]["Authorization"] == "Bearer test-bound"


@pytest.mark.parametrize("name,value", [
    ("ARGO_PAID_SEARCH", "off"), ("ARGO_GROK_TIMEOUT", "121"), ("ARGO_GROK_MAX_TURNS", "0"),
    ("XAI_API_KEY", ""), ("ARGO_GROK_BASE_URL", "http://example.org/v1"),
    ("ARGO_GROK_BASE_URL", "https://example.org/v1?query"),
])
def test_invalid_config_never_sends(post, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    monkeypatch.setenv("ARGO_GROK_KEY_BASE_URL", value)
    monkeypatch.setenv("ARGO_GROK_API_KEY", "test-bound")
    res = engine()("q", grok_explicit=True)
    assert res["items"] == [] and res["errors"] and "error" in res["errors"][0]
    post.assert_not_called()


def test_no_implicit_or_unsupported_requests(post):
    for name in ("grok_web", "grok_x"):
        assert engine(name)("q")["errors"][0]["error_kind"] == st.PLUGIN_UNAVAILABLE
    for kwargs in ({"since": "7d"}, {"include_domains": ["a.org"], "exclude_domains": ["b.org"]},
                   {"include_domains": ["example.org"] * 6}, {"timeout": 0}):
        res = engine()("q", grok_explicit=True, **kwargs)
        assert res["items"] == [] and res["errors"] and "error" in res["errors"][0]
    post.assert_not_called()


def test_variable_cost_budget_fails_closed(post, monkeypatch):
    monkeypatch.setattr(budget, "load_budgets", lambda: {"grok_web": {"amount": 1, "currency": "USD", "period": "month"}})
    assert engine()("q", grok_explicit=True)["errors"][0]["error_kind"] == st.OUTCOME_SKIPPED_BUDGET
    post.assert_not_called()


def test_attempt_limit_counts_http_errors_without_echo(post, monkeypatch):
    monkeypatch.setenv("ARGO_QUOTA_GROK_WEB_LIMIT", "1")
    post.return_value = {"status": 401, "text": "test-official"}
    first = engine()("q", grok_explicit=True)
    assert first["items"] == [] and "401" in first["errors"][0]["error"] and "test-official" not in str(first)
    assert engine()("q", grok_explicit=True)["errors"][0]["error_kind"] == st.OUTCOME_QUOTA_EXHAUSTED
    post.assert_called_once()


def test_stale_connection_does_not_replay_paid_post(monkeypatch):
    import conn_pool
    import http_client

    conn = Mock()
    conn.getresponse.side_effect = ConnectionResetError()
    monkeypatch.setattr(http_client, "check_url", lambda url: (True, ""))
    monkeypatch.setattr(conn_pool, "borrow_via_net_proxy", lambda *args: (conn, None, True))
    monkeypatch.setattr(conn_pool, "discard", lambda *args: None)
    res = engine()("q", grok_explicit=True)
    assert res["items"] == [] and res["errors"] and "error" in res["errors"][0]
    conn.request.assert_called_once()
