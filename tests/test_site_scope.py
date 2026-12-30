#!/usr/bin/env python3
"""site: 限定查询的引擎锁定契约（离线，纯路由，不联网）。

第一性原理：site: 是召回边界，不是排序偏好。剥离操作符后只有声明
site_filter 的引擎能在请求侧收住域名；其余引擎只能全域召回再后置过滤，
实测 5 个平台 0 命中。故路由必须在 site: 存在时锁定该引擎。

注意：测试环境的 ARGO_ENV_FILE 指向空文件（conftest 隔离真实密钥），
keyed 通道不可路由，只有 keyless 通道在列。断言因此不写死引擎名，
而是从「声明了 site_filter 的可路由引擎」里取期望值。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from config import get_engines  # noqa: E402
from route import route_query, route_query_cached  # noqa: E402
from route_domains import site_scoped_engine  # noqa: E402


def _expected() -> str:
    specs = get_engines(routable_only=True) or {}
    flagged = [
        (int((spec or {}).get("priority") or 999), name)
        for name, spec in specs.items()
        if isinstance(spec, dict) and spec.get("site_filter")
    ]
    assert flagged, "至少应有一个声明 site_filter 的可路由引擎"
    return sorted(flagged)[0][1]


def test_site_scope_detection():
    expected = _expected()
    assert site_scoped_engine("site:x.com OpenAI") == expected
    assert site_scoped_engine("OpenAI") is None
    # 剥离后的 query + 操作符结果：不能再靠正则
    assert site_scoped_engine("OpenAI", sites=["x.com"]) == expected
    assert site_scoped_engine("OpenAI", sites=[]) is None


def test_site_query_locks_single_engine():
    expected = _expected()
    for q in ("site:x.com OpenAI agents",
              "site:arxiv.org LLM agent",
              "site:reddit.com local LLM setup"):
        d = route_query(q, mode="auto", depth="fast", context="search")
        assert d.get("engine") == expected, q
        assert list(d.get("engines_combo") or []) == [expected], q
        assert d["route_trace"]["stage"] == "site_scope", q


def test_site_query_bypasses_route_cache():
    """缓存键未含 sites；带 sites 时必须旁路，否则不同站点会串味。"""
    expected = _expected()
    d = route_query_cached("site:x.com OpenAI", sites=["x.com"])
    assert d.get("engine") == expected
    assert "route_cached" not in d


def test_non_site_queries_unaffected():
    """没有 site: 时不得锁定 site_filter 引擎（防止新规则吞掉通用路由）。"""
    expected = _expected()
    for q in ("Kubernetes 1.35 release notes", "transformer attention paper", "OpenAI latest news"):
        d = route_query(q, mode="auto", depth="fast", context="search")
        assert d.get("engine") != expected, q
        assert d["route_trace"]["stage"] != "site_scope", q


def test_explicit_engine_wins_over_site_scope():
    """显式 --engine 必须压过 site: 锁定，否则用户选择被静默改写。"""
    d = route_query("site:x.com OpenAI", engine_override="anysearch", mode="auto",
                    depth="fast", context="search")
    assert d.get("engine") == "anysearch"
    assert d["route_trace"]["stage"] != "site_scope"


def test_site_route_keeps_native_fallbacks():
    """site: 主调度锁单源，但必须留下原生备选供恢复链切换。

    「原生」的判据 2026-12-30 起是能力表（query_operators.OPERATOR_PUSHDOWN 含
    site），不再只看 spec 的 site_filter：byted / firecrawl 编译层已下推站点，
    只是没标 site_filter——主源失败时它们比不能下推的通用池更能接住约束。
    """
    from query_operators import engine_operator_support
    d = route_query("OpenAI site:x.com", mode="auto", depth="fast", context="search")
    primary = d["engine"]
    fb = list(d.get("engines_fallback") or [])
    specs = get_engines(routable_only=True) or {}
    assert primary not in fb
    assert fb, "无 Key 测试环境下仍应有至少一个原生 site_filter 备选"
    assert all(isinstance(specs.get(e), dict) and (specs[e].get("site_filter") or "site" in engine_operator_support(e)) for e in fb)
    prios = [int((specs[e] or {}).get("priority") or 999) for e in fb]
    assert prios == sorted(prios), f"备选顺序应按 priority 确定，实际 {fb}"


def test_site_scope_cached_does_not_drop_academic_pipe():
    """缓存包装旁路 sites 时不得丢掉 academic_pipe（否则学术查询被锁去通用源）。"""
    for extra in ({}, {"lang_override": ["en"]}):
        d = route_query_cached("transformer", mode="auto", depth="fast",
                               academic_pipe=True, sites=["arxiv.org"], **extra)
        assert d.get("academic_pipe") is True, d.get("reason")
        assert d["route_trace"]["stage"] != "site_scope"


def test_site_scoped_engine_respects_enabled_subset():
    """高优先级 site_filter 源不可用（如额度耗尽）时应落到下一个可用原生站点源。"""
    specs = get_engines(routable_only=True) or {}
    flagged = sorted(
        (int((spec or {}).get("priority") or 999), name)
        for name, spec in specs.items()
        if isinstance(spec, dict) and spec.get("site_filter")
    )
    assert len(flagged) >= 2, "需要至少两个声明 site_filter 的可路由引擎"
    primary, secondary = flagged[0][1], flagged[1][1]
    assert site_scoped_engine("OpenAI", sites=["x.com"], enabled=[secondary]) == secondary
    assert site_scoped_engine("OpenAI", sites=["x.com"], enabled=["anysearch"]) is None
    assert site_scoped_engine("OpenAI", sites=["x.com"], enabled=[primary, secondary]) == primary
