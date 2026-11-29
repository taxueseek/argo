#!/usr/bin/env python3
"""A sub-query that failed (timeout placeholder or raised search) is named as failed in the gaps,
with its error, never as a sub-query with no results."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import research  # noqa: E402


def test_a_timed_out_sub_query_is_a_failure_in_the_gaps():
    subs = [{"sub_query": "mcp gateway", "intent": "gateway", "strategy": "s", "results": [],
             "engines_used": [], "error": "timeout (>15s)", "elapsed_ms": 0},
            {"sub_query": "mcp proxy", "intent": "proxy", "strategy": "s", "results": [],
             "engines_used": [], "elapsed_ms": 0}]
    gaps = research.identify_gaps(subs, "mcp gateway")
    assert any("gateway" in g and "失败" in g and "timeout (>15s)" in g for g in gaps)
    assert any("proxy" in g and "无结果" in g for g in gaps)
