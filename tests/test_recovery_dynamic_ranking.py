#!/usr/bin/env python3
"""test_recovery_dynamic_ranking.py — 恢复链与兜底候选动态排序门禁。

验证：
1. 不同用户配置不同通用 API（如 tavily/exa/firecrawl/yuanbao/parallel_free）时，
   L3 恢复自动吸纳可用 web_general 源，并按自适应分动态排序，而非死守静态元组顺序。
2. fast/budget 模式绝不自动拉入付费 API。
3. 熔断器不可调度（open/cooldown/disabled）的源被跳过，suspected_stale 源沉底。
4. 保持垂直域防污染边界（pypi/npm/jin10 等仍不可进入通用恢复）。
5. search_pipeline._fallback_candidates 同步享受动态排序与 suspected_stale 沉底。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import recovery  # noqa: E402
import search_pipeline  # noqa: E402


class _FakeBreaker:
    def __init__(self, *, blocked: set[str] | None = None, stale: set[str] | None = None):
        self._blocked = blocked or set()
        self._stale = stale or set()

    def is_dispatchable(self, eng: str) -> bool:
        return eng not in self._blocked

    def allow(self, eng: str):
        return (eng not in self._blocked), ("closed" if eng not in self._blocked else "circuit_open:30s")

    def status(self, eng: str) -> dict:
        return {
            "state": "open" if eng in self._blocked else "closed",
            "suspected_stale": eng in self._stale,
        }


def test_recovery_adapts_to_user_configured_apis_and_adaptive_scores():
    """用户配了 exa/tavily 且本机自适应分高时，L3 恢复应优先选它们而非静态垫底源。"""
    scores = {
        "exa": (0.95, 10),
        "tavily": (0.92, 8),
        "anysearch": (0.20, 10),
        "local_bing": (0.10, 10),
        "octen": (0.05, 10),
    }

    def score_fn(eng, domain, lang, purpose):
        return scores.get(eng, (0.5, 0))

    enabled = {"exa", "tavily", "anysearch", "local_bing", "octen", "pypi", "jin10"}
    picks = recovery.pick_alternative_engines(
        tried=["brave"],
        engines_fallback=[],
        enabled=enabled,
        max_n=2,
        mode="auto",
        lang="en",
        score_fn=score_fn,
    )
    assert picks == ["exa", "tavily"], f"expected user high-score APIs first, got {picks}"


def test_recovery_fast_mode_skips_paid_general_apis():
    """fast 模式下不自动吸纳付费 API，仍按自适应分优先免费高分源。"""
    scores = {
        "exa": (0.99, 10),
        "parallel_free": (0.91, 10),
        "anysearch": (0.25, 10),
        "octen": (0.05, 10),
    }

    def score_fn(eng, domain, lang, purpose):
        return scores.get(eng, (0.5, 0))

    enabled = {"exa", "parallel_free", "anysearch", "octen"}
    picks = recovery.pick_alternative_engines(
        tried=["local_bing"],
        engines_fallback=[],
        enabled=enabled,
        max_n=2,
        mode="fast",
        lang="en",
        score_fn=score_fn,
    )
    assert "exa" not in picks, f"fast mode must not auto-pick paid API: {picks}"
    assert picks[0] == "parallel_free", f"expected highest-scoring free engine first, got {picks}"


def test_recovery_site_filter_blocks_offsite_false_success(monkeypatch):
    """恢复候选含站外结果时先按站点边界筛掉，不能把将被后过滤清零的结果算成恢复成功。"""
    from recovery_runner import run_pipeline_recovery

    monkeypatch.setattr(
        recovery, "pick_alternative_engines",
        lambda *a, **k: ["anysearch", "tavily"],
    )

    def _run(return_onsite: bool):
        def fake_search(q, eng, **kw):
            if eng == "tavily" and return_onsite:
                return [
                    {"title": f"kubernetes release notes {i}", "url": f"https://github.com/kubernetes/release/{i}", "snippet": "kubernetes release notes"}
                    for i in range(2)
                ]
            return [
                {"title": f"{eng} kubernetes release news {i}", "url": f"https://news-{eng}.example.com/{i}", "snippet": "kubernetes release general news"}
                for i in range(2)
            ]

        class _Quota:
            def add(self, eng, ok):
                pass

        return run_pipeline_recovery(
            query="kubernetes release", merged=[], raw_results={},
            decision={"domain": "general", "engines_fallback": []},
            engines=["keenable"], available_engines_fn=lambda routable_only=True: ["anysearch", "tavily"],
            max_results=5, max_rec_level=None, echo_triggered=False, primary_grace_s=0.0,
            timeout=5.0, depth="fast", mode="auto", since_iso=None, until_iso=None,
            skip_cache=True, quota_batch=_Quota(), engine_search_fn=fake_search,
            engine_domain_extra={"operators": {"sites": ["github.com"], "exclude_sites": []}},
        )

    merged, info = _run(return_onsite=True)
    assert merged and info and info.get("recovered") is True
    assert all(r["url"].startswith("https://github.com/") for r in merged)

    merged_empty, info_empty = _run(return_onsite=False)
    assert merged_empty == []
    assert info_empty and info_empty.get("recovered") is False, info_empty


def test_recovery_skips_breaker_blocked_and_demotes_suspected_stale():
    """不可调度源必须跳过，suspected_stale 源必须沉底让位给健康源。"""
    breaker = _FakeBreaker(blocked={"anysearch"}, stale={"local_bing", "octen"})
    enabled = {"anysearch", "local_bing", "octen", "parallel_free", "wikipedia"}

    def neutral_score(eng, domain, lang, purpose):
        return (0.5, 0)

    picks = recovery.pick_alternative_engines(
        tried=["yuanbao"],
        engines_fallback=[],
        enabled=enabled,
        max_n=2,
        mode="auto",
        lang="en",
        breaker=breaker,
        score_fn=neutral_score,
    )
    assert "anysearch" not in picks, f"blocked engine must be skipped: {picks}"
    assert picks[0] == "parallel_free", f"healthy engine must beat suspected_stale: {picks}"


def test_fallback_candidates_use_dynamic_order_and_demote_stale():
    """search_pipeline._fallback_candidates 应跳过熔断源、沉底 suspected_stale 并优先健康动态源。"""
    breaker = _FakeBreaker(blocked={"anysearch"}, stale={"local_bing", "octen"})
    available = {"anysearch", "local_bing", "octen", "parallel_free", "wikipedia"}

    cands = search_pipeline._fallback_candidates(
        already=set(),
        available=available,
        breaker=breaker,
        mode="auto",
        lang="en",
    )
    assert "anysearch" not in cands
    assert cands[0] == "parallel_free", f"expected healthy dynamic candidate first, got {cands}"


def test_l4_translate_uses_english_dynamic_pool_not_cn_domain_fallback():
    """中文为主的中英混合查询进入 L4 translate（英文抽词）时，应选英文适配源而非原中文域 fallback。"""
    plan = recovery.build_recovery_plan(
        "如何用 SQLite WAL 模式做并发优化",
        tried_engines=["octen", "yuanbao"],
        engines_fallback=["byted", "anysearch"],
        enabled={"octen", "yuanbao", "byted", "anysearch", "parallel_free", "exa"},
        mode="auto",
    )
    trans_steps = [s for s in plan if s.level == "L4" and s.strategy == "translate"]
    assert trans_steps, "expected L4 translate step for mixed query"
    assert "byted" not in trans_steps[0].engines, (
        f"L4 English translate step should not be hijacked by CN fallback: {trans_steps[0].engines}"
    )


def test_dynamic_pool_ranking_shape_errors_fail_open(monkeypatch):
    """排序器抛形状类异常（KeyError/IndexError）时 fail-open 返回池序，不穿透调用方。

    2026-11-29 探针实锤：调用点现编异常元组漏 KeyError，注入后直达
    search_pipeline 调用链。收窄改用 except_sets.STATE_BENIGN 具名集合后，
    形状类异常一律按「排序不可用」降级为池序（2026-11-29 修复回归锁）。
    """
    import source_selection

    def _boom(*args, **kwargs):
        raise KeyError("adaptive.db 形态异常注入")

    monkeypatch.setattr(source_selection, "rank_general_candidates", _boom)
    pool = recovery._dynamic_general_candidates(
        {"anysearch", "exa", "duckduckgo"}, mode="auto", lang="")
    assert pool, "形状异常必须 fail-open 返回池序，不得抛出"
    assert "anysearch" in pool

    def _boom2(*args, **kwargs):
        raise IndexError("画像数组越界注入")

    monkeypatch.setattr(source_selection, "rank_general_candidates", _boom2)
    pool2 = recovery._dynamic_general_candidates(
        {"anysearch", "exa"}, mode="auto", lang="")
    assert pool2, "IndexError 同样 fail-open"
