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


def test_recovery_time_window_blocks_stale_false_success(monkeypatch):
    """恢复候选只回超窗条目时不能算恢复成功（与站点边界同理）；窗内或无日期的条目照常恢复。

    2026-12-26 实测：since=2026-12-01 时恢复链把 2024-03-01 的条目当作 recovered=True 返回。
    5a6bc4b0 只给恢复链补了站点过滤，时间窗这一维漏了。"""
    from recovery_runner import run_pipeline_recovery

    monkeypatch.setattr(recovery, "pick_alternative_engines", lambda *a, **k: ["anysearch"])

    def _run(published, *, window=("2026-12-01", "2026-12-26")):
        def fake_search(q, eng, **kw):
            row = {"title": "kubernetes release notes", "url": f"https://news-{eng}.example.com/1",
                   "snippet": "kubernetes release notes"}
            if published:
                row["published_at"] = published
            return [row]

        class _Quota:
            calls: list = []

            def add(self, eng, ok):
                self.calls.append((eng, ok))

        quota = _Quota()
        merged, info = run_pipeline_recovery(
            query="kubernetes release notes", merged=[], raw_results={},
            decision={"domain": "general", "engines_fallback": []},
            engines=["keenable"], available_engines_fn=lambda routable_only=True: ["anysearch"],
            max_results=5, max_rec_level=None, echo_triggered=False, primary_grace_s=0.0,
            timeout=5.0, depth="fast", mode="auto", since_iso=window[0], until_iso=window[1],
            skip_cache=True, quota_batch=quota, engine_search_fn=fake_search, engine_domain_extra={},
        )
        return merged, info, quota

    merged, info, quota = _run("2024-03-01")
    assert merged == [] and info and info.get("recovered") is False, (merged, info)
    assert quota.calls and not any(ok for _eng, ok in quota.calls), "超窗条目不应记成引擎成功"

    merged, info, _ = _run("2026-12-20")
    assert merged and info.get("recovered") is True

    merged, info, _ = _run(None)  # 无日期的行宽松保留，与 run_filter_chain 同口径
    assert merged and info.get("recovered") is True

    merged, info, _ = _run("2024-03-01", window=(None, None))  # 不带窗时旧条目照常恢复
    assert merged and info.get("recovered") is True


def test_recovery_l0_skipped_rerun_honors_time_window(monkeypatch):
    """L0 补跑（早停误判）召回的超窗条目同样要先过窗，不能直接当 L0 恢复成功返回。"""
    from recovery_runner import run_pipeline_recovery

    monkeypatch.setattr(recovery, "pick_alternative_engines", lambda *a, **k: [])
    stale = [{"title": "stale", "url": "https://news.example.com/old", "snippet": "kubernetes",
              "published_at": "2024-03-01"}]

    def run_one(eng):
        return eng, list(stale), {"engine": eng, "status": "ok", "results_count": 1, "latency_ms": 1}, 1

    class _Quota:
        def add(self, eng, ok):
            pass

    merged, info = run_pipeline_recovery(
        query="kubernetes release notes", merged=[], raw_results={},
        decision={"domain": "general", "engines_fallback": []},
        engines=["keenable", "anysearch"], available_engines_fn=lambda routable_only=True: ["anysearch"],
        max_results=5, max_rec_level=None, echo_triggered=False, primary_grace_s=0.0,
        timeout=5.0, depth="fast", mode="auto", since_iso="2026-12-01", until_iso="2026-12-26",
        skip_cache=True, quota_batch=_Quota(), engine_search_fn=lambda *a, **k: [], engine_domain_extra={},
        l0_early_stopped=True, l0_run_one=run_one, l0_ingest=lambda *a, **k: None,
    )
    assert merged == [] and info and info.get("recovered") is False, (merged, info)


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


def test_l0_deadline_capped_by_recovery_deadline_and_fast_stagger_tightened_20261225(monkeypatch):
    """L0 重试截止窗必须受总预算 recovery_deadline_s 封顶；fast 档默认串行对冲收紧至 0.35s。"""
    import time
    import recovery_l0
    from recovery_runner import run_pipeline_recovery
    from engine_dispatch import run_dispatch
    from cache import SearchCache

    # 1. L0 deadline 必须服从 recovery_deadline_s（如 fast 6s 剩余 0.4s，而非 timeout 15s 剩余 9.4s）
    captured = {}

    def _fake_l0(*args, **kwargs):
        captured["deadline"] = kwargs.get("deadline")
        return [{"title": "ok", "url": "https://example.com/1"}], {"level": "L0"}

    monkeypatch.setattr(recovery_l0, "maybe_retry_skipped", _fake_l0)
    t_before = time.monotonic()
    run_pipeline_recovery(
        query="q", merged=[], raw_results={}, engines=["a", "b"], decision={},
        max_results=5, max_rec_level="L1", echo_triggered=False, primary_grace_s=0.5,
        timeout=15, mode="fast", depth="fast", since_iso=None, until_iso=None,
        skip_cache=True, quota_batch=None,
        available_engines_fn=lambda **_: ["a", "b"],
        engine_search_fn=lambda *a, **k: [],
        emit_usage_fn=lambda *a, **k: None,
        l0_early_stopped=True, l0_stranded=(), l0_run_one=lambda e: (e, [], {}, 0),
        l0_ingest=lambda *a: None, l0_budget_used_ms=5600,
        recovery_deadline_s=0.4,
    )
    assert "deadline" in captured and captured["deadline"] is not None
    rem = captured["deadline"] - t_before
    assert rem <= 0.65, f"L0 重试未受 fast 剩余预算 0.4s 封顶，实际剩余 {rem:.2f}s"

    # 2. fast 档未设 ARGO_SERIAL_STAGGER_S 且传默认 0.8s 时，死首位应在 0.35s 附近触发次席
    monkeypatch.delenv("ARGO_SERIAL_STAGGER_S", raising=False)
    starts = {}

    def _fake_engine(q, eng, **_k):
        starts[eng] = time.monotonic()
        if eng == "slow_primary":
            time.sleep(1.5)
            return []
        return [{"title": f"{q} ok", "url": "https://example.com/bk", "snippet": q}]

    class _AllowBreaker:
        def allow(self, _e): return True, ""
        def get_negative(self, _q, _e): return None
        def record_success(self, _e): pass
        def clear_negative(self, _q, _e): pass
        def record_failure(self, *_a, **_k): pass
        def set_negative(self, *_a, **_k): pass
        def record_note(self, *_a, **_k): pass

    class _DummyQuota:
        def add(self, *_a, **_k): pass

    t0 = time.monotonic()
    run_dispatch(
        query="fast hedge query", retrieval_query="fast hedge query",
        engines=["slow_primary", "fast_backup"],
        decision={"domain": "general_search", "early_stop_min_results": 1},
        parallel=False, domain="general_search", mode="fast", depth="fast",
        max_results=5, timeout=5, net_timeout=5.0, skip_cache=True,
        cache=SearchCache(db_path=":memory:"), breaker=_AllowBreaker(),
        since_iso=None, until_iso=None, t0=time.time(), t0_mono=t0,
        engine_search=_fake_engine, get_engines_fn=lambda: {},
        get_execution_config_fn=lambda: {}, missing_env_for=lambda _e: [],
        classify_outcome=lambda e, r, lat, status_hint=None: {
            "engine": e, "status": status_hint or ("ok" if r else "no-results"),
            "results_count": len(r), "latency_ms": lat,
        },
        quota_batch=_DummyQuota(), note_quota_exhausted=lambda *_a: None,
        per_engine_budget_s=5.0, fast_budget_s=6.0, auto_budget_s=10.0,
        primary_grace_s=0.8, serial_stagger_s=0.8,
    )
    assert "fast_backup" in starts and "slow_primary" in starts
    gap = starts["fast_backup"] - starts["slow_primary"]
    assert gap < 0.6, f"fast 档默认串行对冲仍为 ~0.8s，未收紧（实测 gap={gap:.2f}s）"

