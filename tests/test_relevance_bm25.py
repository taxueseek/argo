#!/usr/bin/env python3
"""test_relevance_bm25.py — 语料级 BM25 相关性算子与实测定案的回归锁。

## 锁什么

  1. 默认关：ARGO_RELEVANCE_BM25 未设置时 `relevance_bm25_enabled()` 必须为
     False。2026-11-30 实测（scripts/retrieval_isolation_eval.py，judged 口径）
     真实录制数据单次混合 ΔnDCG=−0.0042（轻微劣化），且默认开打红
     completeness_decides golden 地板——默认关是实测结论，不是保守癖好。
  2. 逃生门：weight=0 时 `apply_bm25_relevance` 逐位等价于 `score_relevance`。
  3. Fail-soft 契约：BM25 全零（切不出单元/全语料零命中）时混合结果必须
     逐位等于覆盖率分，不许静默把整维打 0.4 折。
  4. TF 判别力：同覆盖率下，查询词重复出现的文档 BM25 分必须更高
     （b=0 隔离长度归一，只看 TF 饱和曲线）。
  5. 实测定案锁：录制数据 + judged 标注上，BM25 所有 b 档的 nDCG 必须
     仍与纯覆盖率打平。算子改动让这条变红时，必须重跑实测、用新数字
     更新 rank_signals.py 的定案注释与 usage.md 总表备注，不许只改断言。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
for p in (str(SCRIPTS_DIR), str(ROOT / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import rank_signals as rs  # noqa: E402
import retrieval_isolation_eval as rie  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """开关与环境残留不外泄：每个用例拿到干净环境。"""
    monkeypatch.delenv("ARGO_RELEVANCE_BM25", raising=False)


# ── 1. 默认关 ─────────────────────────────────────────────────────────────────

def test_default_off_when_env_unset():
    assert rs.relevance_bm25_enabled() is False


def test_switch_on_and_off_explicit(monkeypatch):
    monkeypatch.setenv("ARGO_RELEVANCE_BM25", "1")
    assert rs.relevance_bm25_enabled() is True
    monkeypatch.setenv("ARGO_RELEVANCE_BM25", "0")
    assert rs.relevance_bm25_enabled() is False


# ── 2. 逃生门 ─────────────────────────────────────────────────────────────────

def test_weight_zero_equals_coverage_bitwise():
    q = "Python asyncio 事件循环 最佳实践"
    docs = [("asyncio 事件循环 指南", "python 异步 编程"),
            ("python asyncio", "事件循环 最佳实践 汇总"),
            ("无关文档", "没有查询词")]
    units = set(rs.relevance_units(q))
    expect = [rs.score_relevance(units, t, s) for t, s in docs]
    assert rs.apply_bm25_relevance(q, docs, query_units=units, weight=0) == expect
    assert rs.apply_bm25_relevance(q, docs, query_units=units, weight=-0.5) == expect


# ── 3. Fail-soft 契约 ────────────────────────────────────────────────────────

def test_failsoft_zero_corpus_returns_coverage_not_dampened():
    """BM25 全零时混合结果必须逐位等于覆盖率分（不许 0.4 折）。"""
    q = "python asyncio"
    docs = [("foo bar", "baz qux"), ("foo", "bar baz quux")]
    units = set(rs.relevance_units(q))
    cov = [rs.score_relevance(units, t, s) for t, s in docs]
    assert all(v == 0 for v in rs.bm25_relevance_scores(q, docs, query_units=units))
    assert rs.apply_bm25_relevance(q, docs, query_units=units) == cov


# ── 4. TF 判别力 ─────────────────────────────────────────────────────────────

def test_tf_saturation_prefers_repetition_at_equal_coverage(monkeypatch):
    """同覆盖率下重复词文档必须胜出（b=0 隔离长度归一）。"""
    monkeypatch.setattr(rs, "_BM25_B", 0.0)
    q = "python asyncio"
    docs = [("python asyncio", "asyncio python asyncio"),   # asyncio×3（含标题）
            ("python asyncio", "asyncio python")]            # asyncio×1
    units = set(rs.relevance_units(q))
    cov = [rs.score_relevance(units, t, s) for t, s in docs]
    assert cov[0] == cov[1], "前置条件破缺：覆盖率必须同分，对照不成立"
    bm = rs.bm25_relevance_scores(q, docs, query_units=units)
    assert bm[0] > bm[1], "TF 饱和曲线失效：重复出现未获得更高分"


# ── 5. 实测定案锁 ────────────────────────────────────────────────────────────

def test_measured_verdict_bm25_not_better_than_coverage_on_recorded_data():
    """录制数据 + judged 标注：BM25 任一 b 档 nDCG 不得超过纯覆盖率。

    2026-11-30 单次混合（weight=0.6）实测：全 b 档 0.8939 < 覆盖率 0.8981
    （Δ=−0.0042，轻微劣化），且各 b 档彼此打平（b 在该数据上无裁量空间）。
    本条红 = 算子出现真实增益或评测口径变了。此时必须重跑实测，用新数字
    更新 rank_signals.py 实测定案注释与 usage.md 总表备注后再改断言——
    默认开关的翻转只能由新证据驱动。
    """
    judge_file = ROOT / "tests" / "golden" / "retrieval_judged.json"
    assert judge_file.exists(), "judged 标注集缺失，实测不可复现"
    cases = rie._load(rie.DEFAULT_DATA)
    raw = __import__("json").loads(judge_file.read_text(encoding="utf-8"))
    by_query = {c["query"]: c for c in raw.get("cases") or []}
    judge = {c["id"]: hit for c in cases if (hit := by_query.get(c["query"]))}

    prev_b = rs._BM25_B
    try:
        report = rie.eval_reranker(cases, "judged", None, 10,
                                   [-1.0, 0.0, 0.3, 0.5, 0.75], judge)
    finally:
        rs._BM25_B = prev_b

    variants = {v["variant"]: v for v in report["variants"]}
    base = variants.get("coverage_only")
    assert base and base["n"] >= 5, f"有效案例数不足（n={base and base['n']}），标注集与录制数据失配"
    bm25 = {k: v for k, v in variants.items() if k != "coverage_only"}
    assert len(bm25) == 4, f"b 档缺失：{sorted(bm25)}"
    better = {k: v["ndcg"] for k, v in bm25.items() if v["ndcg"] > base["ndcg"]}
    assert not better, (
        f"BM25 出现超覆盖率档位（coverage_only={base['ndcg']}，超_baseline 档：{better}）。"
        "重跑实测并更新 rank_signals.py 定案注释、usage.md 总表备注后再改本断言")
