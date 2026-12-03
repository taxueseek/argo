#!/usr/bin/env python3
"""边界契约门禁：结果错误分离、宿主契约文件与凭证读取边界。"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from search_outcome import normalize_engine_rows, validate_search_outcome


def test_normalize_engine_rows_separates_errors_from_items():
    rows = [
        {"title": "ok", "url": "https://example.com", "source": "demo"},
        {"error": "quota exhausted", "source": "demo"},
        {"title": "partial", "url": "https://example.org", "source": "demo"},
    ]
    out = normalize_engine_rows("demo", rows)
    assert [x["title"] for x in out["items"]] == ["ok", "partial"]
    assert out["errors"] == [{"engine": "demo", "error": "quota exhausted", "source": "demo"}]
    validate_search_outcome(out)


def test_validate_search_outcome_rejects_error_rows_in_items():
    out = {"items": [{"error": "bad"}], "errors": [], "warnings": []}
    with pytest.raises(ValueError, match="items.*error"):
        validate_search_outcome(out)


def test_contract_files_exist_and_are_valid_json():
    for name in ("search-outcome.schema.json", "dsh-message.schema.json", "host-slots.json"):
        data = json.loads((ROOT / "contracts" / name).read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert data.get("$schema") or data.get("version")


def test_dispatch_keeps_error_rows_out_of_raw_results():
    import time
    import engine_dispatch as dispatch
    from search_output import _collect_errors

    class Breaker:
        def allow(self, _engine):
            return True, ""

        def get_negative(self, _query, _engine):
            return None

        def record_success(self, _engine):
            pass

        def record_failure(self, _engine, kind="error", attribution=None):
            pass

        def record_note(self, _engine, _attr):
            pass

        def set_negative(self, _query, _engine, status=None):
            pass

        def clear_negative(self, _query, _engine):
            pass

    class QuotaBatch:
        def add(self, _engine, _contributed):
            pass

    good = {"title": "ok", "url": "https://example.com", "source": "demo"}

    def fake_engine_search(_query, engine, *_args, **_kwargs):
        return [good, {"error": "quota exhausted", "source": engine}]

    result = dispatch.run_dispatch(
        query="q", retrieval_query="q", engines=["demo"],
        decision={"domain": "general_search"}, parallel=False,
        domain="general_search", mode="auto", depth="fast",
        max_results=3, timeout=10, net_timeout=5.0, skip_cache=True,
        cache=None, breaker=Breaker(), since_iso=None, until_iso=None,
        t0=time.time(), engine_search=fake_engine_search,
        get_engines_fn=lambda: {}, get_execution_config_fn=lambda: {},
        missing_env_for=lambda _engine: [],
        classify_outcome=dispatch.classify_engine_outcome,
        quota_batch=QuotaBatch(), note_quota_exhausted=lambda *_args: None,
        per_engine_budget_s=10.0, fast_budget_s=10.0, auto_budget_s=10.0,
        primary_grace_s=5.0,
    )
    assert len(result.raw_results["demo"]) == 1
    assert result.raw_results["demo"][0]["title"] == "ok"
    assert "error" not in result.raw_results["demo"][0]
    assert result.engine_outcomes[0]["errors"] == [
        {"engine": "demo", "error": "quota exhausted", "source": "demo"}
    ]
    assert _collect_errors(result.raw_results, result.engine_outcomes) == ["demo: quota exhausted"]


def test_direct_credential_env_reads_stay_in_allowlist():
    allowed = {
        "scripts/fetch_render_tinyfish.py",
        "scripts/social_engines/zhihu_engine.py",
    }
    hits = []
    for base in (ROOT / "scripts", ROOT / "sub-skills"):
        for path in base.rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            for match in re.finditer(r"os\.(?:environ\.get|getenv)\(['\"]([A-Z][A-Z0-9_]+)", text):
                name = match.group(1)
                if any(token in name for token in ("KEY", "TOKEN", "SECRET", "PASSWORD", "COOKIE")):
                    hits.append((str(path.relative_to(ROOT)), name))
    assert {path for path, _ in hits} <= allowed, hits
