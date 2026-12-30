#!/usr/bin/env python3
"""研究入口操作符作用域（shift-left）回归：site:/lang:/after: 在扩词、桥接、工作包与广泛研究轨道里不丢。

旧实现的三类漏（每类都有一条用例在旧实现上必挂）：
  1. english anchor 把 site: 当成唯一检索词，发出「纯操作符空查询」；
  2. 对比拆分 / 问句拆分把 site: 整条丢掉，子查询漂出域外；
  3. 广泛研究的实体锚点被操作符污染（anchor=site → 全部来源判离题）、自定义轨道不继承入口作用域。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parent / "scripts") not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent / "scripts"))

SEED_ROWS = [
    {"title": "数据出境安全评估办法 申报指南", "url": "https://www.gov.cn/doc/1",
     "snippet": "数据出境安全评估办法 明确 申报 材料 清单 与 时限 要求，数据出境 合规 审计 报告 模板", "score": 0.9},
    {"title": "数据出境 合规 审计 报告", "url": "https://www.gov.cn/doc/2",
     "snippet": "数据出境 合规 审计 报告 模板 与 填报 说明 数据出境安全评估办法", "score": 0.8},
]


def _collect_factory(captured, rows=None):
    def _collect(sub_queries, *a, **kw):
        captured.append([sq["query"] for sq in sub_queries])
        body = list(rows or [])
        return {
            "merged_results": list(body),
            "sub_results": [{"sub_query": sq["query"], "intent": sq.get("intent", ""), "strategy": sq.get("strategy", ""),
                             "results": list(body), "package_id": sq.get("package_id")} for sq in sub_queries],
            "engines_used": ["x"] if body else [], "total_results": len(body), "elapsed_ms": 1,
            "budget_exhausted": False, "budget_limit": None,
        }
    return _collect


def test_serialize_roundtrip_all_operator_kinds():
    from query_operators import parse_query_operators, serialize_query_operators
    raw = "数据出境 site:gov.cn -site:spam.example.com -广告 lang:zh after:2026-01-01 before:2026-12-31"
    clean, ops = parse_query_operators(raw)
    again = serialize_query_operators(ops)
    _clean2, ops2 = parse_query_operators(f"{clean} {again}")
    for key in ("sites", "exclude_sites", "exclude_terms", "langs", "after", "before"):
        assert ops2[key] == ops[key], key


def test_attach_scope_is_idempotent_and_never_emits_operator_only_query():
    from query_operators import attach_scope_to_query
    assert attach_scope_to_query("数据出境", "site:gov.cn") == "数据出境 site:gov.cn"
    assert attach_scope_to_query("数据出境 site:gov.cn", "site:gov.cn") == "数据出境 site:gov.cn"
    assert attach_scope_to_query("数据出境", "") == "数据出境"
    assert attach_scope_to_query("", "site:gov.cn") == ""


def test_deep_research_subqueries_inherit_site_scope():
    import research
    captured: list[list[str]] = []
    with mock.patch.object(research, "collect_sources", side_effect=_collect_factory(captured)):
        report = research.deep_research(
            "site:gov.cn 固态电池 vs 液态电池 对比", num_sub_queries=4, max_results=2,
            timeout=1, depth="fast", mode="fast", adaptive_hop=False,
        )
    issued = [q for call in captured for q in call]
    assert issued, "至少发出一个子查询"
    assert all("site:gov.cn" in q for q in issued), f"子查询漂出作用域: {issued}"
    assert all(q.replace("site:gov.cn", "").strip() for q in issued), f"纯操作符空查询: {issued}"
    assert report["query_scope"]["sites"] == ["gov.cn"]
    assert all("site:gov.cn" in sq["query"] for sq in report["sub_queries"])


def test_deep_research_without_operators_adds_no_scope():
    import research
    captured: list[list[str]] = []
    with mock.patch.object(research, "collect_sources", side_effect=_collect_factory(captured)):
        report = research.deep_research(
            "固态电池 界面阻抗", num_sub_queries=3, max_results=2,
            timeout=1, depth="fast", mode="fast", adaptive_hop=False,
        )
    assert "query_scope" not in report, "无操作符时不得凭空加 query_scope"
    issued = [q for call in captured for q in call]
    assert issued and not any("site:" in q for q in issued), issued


def test_work_packages_inherit_scope():
    import research
    captured: list[list[str]] = []
    with mock.patch.object(research, "collect_sources", side_effect=_collect_factory(captured)):
        research.deep_research(
            "site:gov.cn 数据出境 安全评估", max_results=2, timeout=1, depth="fast", mode="fast",
            work_packages=[{"id": "def", "question": "数据出境 安全评估 办法"},
                           {"id": "risk", "question": "数据出境 违规 处罚"}],
            adaptive_hop=False,
        )
    issued = [q for call in captured for q in call]
    assert issued and all("site:gov.cn" in q for q in issued), issued


def test_bridge_hop_inherits_scope():
    import research
    captured: list[list[str]] = []

    def _collect(sub_queries, *a, **kw):
        captured.append([sq["query"] for sq in sub_queries])
        rows = SEED_ROWS if len(captured) == 1 else []
        return {
            "merged_results": list(rows),
            "sub_results": [{"sub_query": sq["query"], "intent": sq.get("intent", ""), "strategy": sq.get("strategy", ""),
                             "results": list(rows), "package_id": sq.get("package_id")} for sq in sub_queries],
            "engines_used": ["x"] if rows else [], "total_results": len(rows), "elapsed_ms": 1,
            "budget_exhausted": False, "budget_limit": None,
        }

    with mock.patch.object(research, "collect_sources", side_effect=_collect):
        report = research.deep_research(
            "site:gov.cn 数据出境 安全评估", num_sub_queries=4, max_results=3,
            timeout=2, depth="fast", mode="fast", adaptive_hop=True,
        )
    bridge = (report.get("bridge_hop") or {}).get("sub_queries_added") or []
    assert bridge, "种子证据应触发第 2 跳桥接子查询"
    assert all("site:gov.cn" in q for q in bridge), bridge
    assert all("site:gov.cn" in q for call in captured for q in call)


def _wide_fake(seen):
    def fake_super_search(**kw):
        q = str(kw.get("query") or "")
        seen.append(q)
        return {"results": [{"title": "数据出境 安全评估 一手文件", "url": "https://www.gov.cn/a",
                             "snippet": "数据出境 安全评估 官方证据 2026", "source": "keenable_free", "score": 0.82}],
                "engines_used": ["keenable_free"]}
    return fake_super_search


def test_wide_research_tracks_inherit_scope_and_anchor_stays_clean():
    import wide_research as wr
    seen: list[str] = []
    wr.clear_wide_run_cache()
    with mock.patch("search.super_search", side_effect=_wide_fake(seen)):
        payload = wr.run_wide_research("site:gov.cn 数据出境 安全评估", preset="general", followup=False, use_cache=False)
    assert seen and all("site:gov.cn" in q for q in seen), seen
    assert payload["query_scope"]["sites"] == ["gov.cn"]
    assert payload["question"] == "site:gov.cn 数据出境 安全评估", "payload.question 保留用户原文"
    assert payload["relevance"]["anchor"] == "", "操作符不得被当成实体锚点（旧实现 anchor=site → 全部来源判离题）"
    assert payload["relevance"]["off_topic"] == 0
    wr.clear_wide_run_cache()


def test_wide_research_custom_tracks_inherit_scope():
    import wide_research as wr
    seen: list[str] = []
    wr.clear_wide_run_cache()
    tracks = [{"id": "t1", "title": "一手事实", "question": "数据出境 安全评估 办法"},
              {"id": "t2", "title": "处罚案例", "question": "数据出境 违规 处罚 案例"}]
    with mock.patch("search.super_search", side_effect=_wide_fake(seen)):
        wr.run_wide_research("site:gov.cn 数据出境 安全评估", tracks=tracks, followup=False, use_cache=False)
    assert seen and all("site:gov.cn" in q for q in seen), seen
    wr.clear_wide_run_cache()


def test_wide_research_without_operators_keeps_questions_untouched():
    import wide_research as wr
    seen: list[str] = []
    wr.clear_wide_run_cache()
    with mock.patch("search.super_search", side_effect=_wide_fake(seen)):
        payload = wr.run_wide_research("数据出境 安全评估", preset="general", followup=False, use_cache=False)
    assert "query_scope" not in payload
    assert seen and not any("site:" in q for q in seen), seen
    wr.clear_wide_run_cache()
