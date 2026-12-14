#!/usr/bin/env python3
"""方案 A：选源代数、停止判据、缓存策略指纹与状态视图的回归门禁。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import cache_key_vdom
import router_select
import stop_control
from router_select import SelectionResult, SourceView


def _view(engine: str, **kw) -> SourceView:
    return SourceView(engine=engine, **kw)


class TestHardGate:
    def test_reasons_are_single_vocabulary(self):
        assert router_select.gate_reason(_view("x", enabled=False)) == "disabled"
        assert router_select.gate_reason(_view("x", missing_env=("K",))) == "missing_env"
        assert router_select.gate_reason(_view("x", missing_deps=("bin:x",))) == "missing_deps"
        assert router_select.gate_reason(_view("x", quota_exhausted=True)) == "quota_exhausted"
        assert router_select.gate_reason(_view("x", hard_down=True)) == "quota_exhausted"
        assert router_select.gate_reason(_view("x", quarantined=True)) == "not_routable"
        assert router_select.gate_reason(_view("x", breaker_routable=False)) == "not_routable"
        assert router_select.gate_reason(_view("x", lang_allowed=False), lang="ja") == "lang_mismatch"
        assert router_select.gate_reason(_view("x", explicit_only=True)) == "explicit_only"
        assert router_select.gate_reason(_view("x", cost_factor=0.5), mode="fast") == "paid_blocked"
        assert router_select.gate_reason(_view("x", score=0.1)) == "dead"
        assert router_select.gate_reason(_view("x")) is None

    def test_seed_bypasses_soft_blocks_only(self):
        assert router_select.gate_reason(_view("x", explicit_only=True), seeds=("x",)) is None
        assert router_select.gate_reason(_view("x", cost_factor=0.5), mode="fast", seeds=("x",)) is None
        assert router_select.gate_reason(_view("x", score=0.1), seeds=("x",)) is None
        # 硬门禁不因种子放行
        assert router_select.gate_reason(_view("x", enabled=False), seeds=("x",)) == "disabled"
        assert router_select.gate_reason(_view("x", quarantined=True), seeds=("x",)) == "not_routable"


class TestUtilityAndMMR:
    def test_latency_discount(self):
        fast = _view("fast", score=0.8, samples=10, p75_ms=300.0)
        slow = _view("slow", score=0.8, samples=10, p75_ms=5000.0)
        assert router_select.utility(fast) > router_select.utility(slow) > 0.0

    def test_mmr_prefers_family_diversity(self):
        views = [
            _view("a", family="web_general", coverage=("general",), score=0.9, samples=5),
            _view("b", family="web_general", coverage=("general",), score=0.85, samples=5),
            _view("c", family="academic", coverage=("academic",), score=0.8, samples=5),
        ]
        diverse = router_select.select_order(views, mmr_lambda=0.3, ucb=0)
        assert diverse.order[:2] == ("a", "c")
        utility_only = router_select.select_order(views, mmr_lambda=0.0, ucb=0)
        assert utility_only.order == ("a", "b", "c")

    def test_seed_stays_first_and_order_is_deterministic(self):
        views = [
            _view("a", family="web_general", score=0.9, samples=5),
            _view("b", family="web_general", score=0.85, samples=5),
            _view("c", family="academic", score=0.8, samples=5),
        ]
        result = router_select.select_order(views, seeds=("c",), mmr_lambda=0.0, ucb=0)
        assert result.order[0] == "c"
        again = router_select.select_order(views, seeds=("c",), mmr_lambda=0.0, ucb=0)
        assert result.order == again.order

    def test_low_sample_ucb_is_opt_in(self):
        views = [
            _view("new", score=0.5, samples=0),
            _view("proven", score=0.6, samples=10),
        ]
        assert router_select.select_order(views, ucb=0).order[0] == "proven"
        assert router_select.select_order(views, ucb=0.2).order[0] == "new"


class TestModeAndShadow:
    def test_router_mode_values(self, monkeypatch):
        for raw, expected in (("", "on"), ("on", "on"), ("1", "on"), ("true", "on"),
                              ("shadow", "shadow"), ("off", "off"), ("0", "off"), ("weird", "on")):
            if raw:
                monkeypatch.setenv("ARGO_ROUTER_V2", raw)
            else:
                monkeypatch.delenv("ARGO_ROUTER_V2", raising=False)
            assert router_select.router_mode() == expected

    def test_shadow_sampling_interval(self, monkeypatch):
        monkeypatch.setenv("ARGO_ROUTER_V2", "shadow")
        monkeypatch.setenv("ARGO_ROUTER_SHADOW_SAMPLE_RATE", "3")
        monkeypatch.setattr(router_select, "_shadow_counter", 0)
        assert [router_select.should_sample_shadow() for _ in range(3)] == [False, False, True]

    def test_shadow_record_has_no_query(self, monkeypatch):
        captured = {}

        def fake_emit(stream, record):
            captured["stream"] = stream
            captured["record"] = record
            return True

        import usage_log

        monkeypatch.setattr(usage_log, "emit", fake_emit)
        assert router_select.record_shadow(
            domain="news", legacy=["a", "b"], candidate=["b", "a"],
            mode="auto", lang="en",
        ) is True
        record = captured["record"]
        assert captured["stream"] == "router_shadow"
        assert "query" not in record
        assert record["same"] is False
        assert record["same_set"] is True
        assert record["lead_changed"] is True
        assert record["added"] == [] and record["removed"] == []

    def test_shadow_summary_rates_and_domains(self, monkeypatch):
        """对比记录只写不读就没有切换依据：汇总给出一致率、首位变化率与按领域分组。"""
        import usage_log

        rows = [
            {"domain": "news", "same": True, "same_set": True, "lead_changed": False},
            {"domain": "news", "same": False, "same_set": True, "lead_changed": True,
             "legacy": ["a", "b"], "candidate": ["b", "a"]},
            {"ts": "t3", "domain": "general_search", "same": False, "same_set": False, "lead_changed": True},
            {"unrelated": 1},
        ]
        monkeypatch.setattr(usage_log, "tail", lambda stream, n=10: rows if stream == "router_shadow" else [])
        monkeypatch.setenv("ARGO_ROUTER_V2", "shadow")
        monkeypatch.setenv("ARGO_ROUTER_SHADOW_SAMPLE_RATE", "4")
        out = router_select.shadow_summary(500)
        assert out["samples"] == 3
        assert out["sample_rate"] == 4
        assert out["mode"] == "shadow"
        assert out["same_rate"] == round(1 / 3, 3)
        assert out["lead_changed_rate"] == round(2 / 3, 3)
        assert out["by_domain"]["news"] == {"samples": 2, "same": 1, "lead_changed": 1, "same_rate": 0.5}
        assert list(out["by_domain"])[0] == "news"
        last = out["last_differences"][-1]
        assert set(last) == {"ts", "domain", "mode", "lang", "legacy", "candidate"}
        assert last["legacy"] is None and out["last_differences"][0]["legacy"] == ["a", "b"]

    def test_on_mode_keeps_legacy_order_when_a_state_layer_cannot_be_read(self, monkeypatch):
        """各状态层读不到时的兜底值都是放行；on 模式带着兜底值排序会把没过门禁的源排到前面。"""
        import circuit_breaker

        def broken_get_breaker():
            raise RuntimeError("breaker store unreadable")

        monkeypatch.setattr(circuit_breaker, "get_breaker", broken_get_breaker)
        monkeypatch.setenv("ARGO_ROUTER_V2", "on")
        try:
            router_select.final_order(["a", "b"], mode="auto", seeds=("a",))
        except router_select.StateReadError:
            pass
        else:
            raise AssertionError("on 模式下状态层读取失败仍给出了新顺序")
        decision = {"engines_combo": ["a", "b"], "engines": ["a", "b"], "engine": "a",
                    "features": {"primary_lang": "en"}, "domain": "general_search"}
        kept = router_select.maybe_reorder_final(decision, request_mode="auto", engine_override="auto")
        assert kept is decision and "engines_order_v2" not in kept
        # shadow 模式只做对比记录，读不到熔断状态时照常给出候选顺序
        monkeypatch.setenv("ARGO_ROUTER_V2", "shadow")
        assert router_select.final_order(["a", "b"], mode="auto", seeds=("a",)).order == ("a", "b")

    def test_on_mode_writes_order_and_shadow_does_not(self, monkeypatch):
        monkeypatch.setattr(
            router_select, "final_order",
            lambda names, **kw: SelectionResult(order=tuple(reversed(list(names)))),
        )
        decision = {"engines_combo": ["a", "b"], "engines": ["a", "b"], "engine": "a",
                    "features": {"primary_lang": "en"}, "domain": "general_search"}

        monkeypatch.setenv("ARGO_ROUTER_V2", "on")
        on = router_select.maybe_reorder_final(decision, request_mode="fast", engine_override="auto")
        assert on["engines_combo"] == ["b", "a"]
        assert on["engine"] == "b"
        assert on["engines_order_v2"] == {"legacy": ["a", "b"], "order": ["b", "a"]}

        recorded = {}
        monkeypatch.setenv("ARGO_ROUTER_V2", "shadow")
        monkeypatch.setattr(router_select, "should_sample_shadow", lambda: True)
        monkeypatch.setattr(router_select, "record_shadow",
                            lambda **kw: recorded.update(kw) or True)
        shadow = router_select.maybe_reorder_final(decision, request_mode="fast", engine_override="auto")
        assert shadow == decision
        assert recorded["legacy"] == ["a", "b"]
        assert recorded["candidate"] == ("b", "a")

    def test_off_mode_does_not_even_build_a_view(self, monkeypatch):
        def boom(*_a, **_k):
            raise AssertionError("off 模式不应调用 final_order")

        monkeypatch.setenv("ARGO_ROUTER_V2", "off")
        monkeypatch.setattr(router_select, "final_order", boom)
        decision = {"engines_combo": ["a", "b"], "engines": ["a", "b"], "engine": "a"}
        assert router_select.maybe_reorder_final(decision) is decision

    def test_explicit_engine_override_is_untouched(self, monkeypatch):
        monkeypatch.setenv("ARGO_ROUTER_V2", "on")
        monkeypatch.setattr(router_select, "final_order", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应调用")))
        decision = {"engines_combo": ["a", "b"], "engines": ["a", "b"], "engine": "a"}
        assert router_select.maybe_reorder_final(decision, engine_override="anysearch") is decision

    def test_research_context_keeps_boost_order(self, monkeypatch):
        monkeypatch.setenv("ARGO_ROUTER_V2", "on")
        monkeypatch.setattr(router_select, "final_order", lambda *a, **k: (_ for _ in ()).throw(AssertionError("研究档不应重排")))
        decision = {"engines_combo": ["arxiv", "openalex"], "engines": ["arxiv", "openalex"],
                    "engine": "arxiv", "context": "research"}
        assert router_select.maybe_reorder_final(decision) is decision

    def test_local_engines_keep_their_positions(self, monkeypatch):
        monkeypatch.setenv("ARGO_ROUTER_V2", "on")
        seen = {}

        def fake_final_order(names, **kw):
            seen["names"] = list(names)
            return SelectionResult(order=tuple(reversed(list(names))))

        monkeypatch.setattr(router_select, "final_order", fake_final_order)
        decision = {"engines_combo": ["a", "local_bing", "b"], "engines": ["a", "local_bing", "b"], "engine": "a", "reason": "命中域 [tech]"}
        out = router_select.maybe_reorder_final(decision)
        assert seen["names"] == ["a", "b"]
        assert out["engines_combo"] == ["b", "local_bing", "a"]
        assert out["engine"] == "b"
        assert out["reason"].endswith("[选源代数重排]")


class TestPolicyStamp:
    def test_generated_files_cover_route_and_decision_modules(self):
        files = cache_key_vdom.policy_stamp_files()
        assert "config.yaml" in files
        route_files = {f"scripts/{p.name}" for p in SCRIPTS.glob("route*.py")}
        assert route_files <= set(files)
        for rel in cache_key_vdom._POLICY_STAMP_DECISION_MODULES:
            assert rel in files
            assert (ROOT / rel).is_file(), f"策略指纹登记了不存在的模块: {rel}"

    def test_new_route_module_is_included_automatically(self, tmp_path):
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        (scripts / "route_new.py").write_text("x = 1\n", encoding="utf-8")
        (tmp_path / "config.yaml").write_text("domains: []\n", encoding="utf-8")
        assert "scripts/route_new.py" in cache_key_vdom.policy_stamp_files(str(tmp_path))

    def test_content_edit_with_same_mtime_changes_stamp(self, tmp_path):
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        (tmp_path / "config.yaml").write_text("domains: []\n", encoding="utf-8")
        target = scripts / "source_selection.py"
        target.write_text("A = 1\n", encoding="utf-8")
        st = target.stat()
        first = cache_key_vdom.combo_policy_stamp(str(tmp_path))
        target.write_text("A = 2\n", encoding="utf-8")
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
        second = cache_key_vdom.combo_policy_stamp(str(tmp_path))
        assert first and second and first != second

    def test_empty_root_has_no_dimension(self, tmp_path):
        assert cache_key_vdom.combo_policy_stamp(str(tmp_path)) == ""


class TestStopControl:
    def test_crawl_covered_no_gain_and_max_pages(self):
        covered = stop_control.crawl_decision(pages=1, max_pages=10, adaptive=True,
                                              covered_blocks=20, covered_goal=20)
        assert covered.action == "stop" and covered.reason == "covered"
        first = stop_control.crawl_decision(pages=1, max_pages=10, adaptive=True,
                                            gain=0, no_gain_streak=0, stall_limit=2)
        assert first.action == "continue" and first.streak == 1
        second = stop_control.crawl_decision(pages=1, max_pages=10, adaptive=True,
                                             gain=0, no_gain_streak=1, stall_limit=2)
        assert second.action == "stop" and second.reason == "no_gain" and second.streak == 2
        maxed = stop_control.crawl_decision(pages=10, max_pages=10, adaptive=True)
        assert maxed.action == "stop" and maxed.reason == "max_pages"
        reset = stop_control.crawl_decision(pages=1, max_pages=10, adaptive=True,
                                            gain=3, no_gain_streak=1)
        assert reset.action == "continue" and reset.streak == 0

    def test_research_decision_keeps_original_order_and_reasons(self):
        primaries = [
            {"url": "https://arxiv.org/abs/2401.00001", "source": "arxiv"},
            {"url": "https://www.sec.gov/Archives/edgar/data/1", "source": "sec"},
        ]
        assert stop_control.research_decision(primaries, []).reason == "two_primary_agree"
        assert stop_control.research_decision([], [{"exhausted": True, "has_primary": False}]).reason == "budget_exhausted"
        assert stop_control.research_decision([{"url": "https://zhihu.com/q/1", "source": "zhihu"}], []).reason == "only_retellings"
        assert stop_control.research_decision([], []).action == "continue"

    def test_research_control_delegates(self):
        import research_control
        assert research_control.decide_stop([], []) == ""
        assert research_control.decide_stop([], [{"exhausted": True, "has_primary": False}]) == "budget_exhausted"

    def test_search_decision_delegates_to_query_signals(self, monkeypatch):
        import query_signals
        monkeypatch.setattr(query_signals, "results_sufficient", lambda *a, **k: True)
        assert stop_control.search_decision([{"title": "x"}], query="q").reason == "sufficient"
        monkeypatch.setattr(query_signals, "results_sufficient", lambda *a, **k: False)
        assert stop_control.search_decision([{"title": "x"}], query="q").reason == "insufficient"


class TestEngineStateViewWiring:
    def test_state_view_uses_snapshot_and_gate_reason(self, monkeypatch):
        import engine_state_view
        import engine_status

        class Snap:
            admissible = True
            block_reason = ""
            reliability = 0.9
            score = 0.7
            samples = 4
            p75_ms = 300.0

        monkeypatch.setattr(engine_state_view, "snapshot_engine", lambda *a, **k: Snap())
        monkeypatch.setattr(router_select, "gate_reason_for", lambda *a, **k: "missing_env")
        view = engine_status._state_view("x", {"enabled": True}, True)
        assert view == {"admissible": True, "block_reason": "", "reliability": 0.9,
                        "score": 0.7, "samples": 4, "p75_ms": 300.0,
                        "gate_reason": "missing_env"}

    def test_engine_detail_includes_state_view_only_when_requested(self, monkeypatch):
        import engine_status
        monkeypatch.setattr(engine_status, "_state_view", lambda *a: {"admissible": True})
        monkeypatch.setattr(engine_status, "env_status_for", lambda *a: {"allowed_by_env": True, "env_ready": True, "required_env": [], "missing_env": []})
        monkeypatch.setattr(engine_status, "requires_status", lambda *a: {"dep_ready": True, "requires": [], "missing_deps": [], "dep_fixes": []})
        monkeypatch.setattr(engine_status, "load_admission", lambda *a: None)
        monkeypatch.setattr(engine_status, "is_blocked", lambda *a: False)
        monkeypatch.setattr(engine_status, "is_admitted", lambda *a: False)
        monkeypatch.setattr(engine_status, "_runtime_status", lambda *a: {})
        import source_lifecycle
        monkeypatch.setattr(source_lifecycle, "lifecycle_status", lambda *a: {"state": "active"})
        row = engine_status.engine_detail("x", spec={"enabled": True}, tiers={"free": ["x"]},
                                          quota_marks={}, include_state_view=True)
        assert row["state_view"] == {"admissible": True}
        plain = engine_status.engine_detail("x", spec={"enabled": True}, tiers={"free": ["x"]},
                                            quota_marks={}, include_state_view=False)
        assert "state_view" not in plain


class TestSessionAndFilterCandidates:
    def test_filter_candidates_drops_quota_and_breaker_blocked(self, monkeypatch):
        import circuit_breaker

        class _Quota:
            def __init__(self):
                self.hard_down_calls = 0
            def remote_exhausted_marks(self):
                return {}
            def hard_down_engines(self):
                self.hard_down_calls += 1
                return set()
            def is_available(self, engine, mode="auto"):
                return engine != "quota_down"

        class _Breaker:
            def status(self, engine):
                if engine == "open_cooling":
                    return {"state": "open", "cooldown_remain": 30}
                if engine == "open_probe":
                    return {"state": "open", "cooldown_remain": 0}
                return {"state": "closed", "cooldown_remain": 0}

        qm = _Quota()
        monkeypatch.setattr(circuit_breaker, "get_breaker", lambda: _Breaker())
        with router_select.selection_session() as sess:
            out = router_select.filter_candidates(
                ["a", "quota_down", "open_cooling", "open_probe", "b"],
                enabled={"a", "quota_down", "open_cooling", "open_probe", "b"},
                mode="auto", quota_manager=qm,
            )
            assert out == ["a", "open_probe", "b"]
            assert qm.hard_down_calls == 1
            # 同一会话第二次过滤不再读配额状态
            router_select.filter_candidates(["a", "b"], enabled={"a", "b"}, mode="auto", quota_manager=qm)
            assert qm.hard_down_calls == 1
            assert len(sess.views) >= 5

    def test_final_order_reuses_session_views(self, monkeypatch):
        """路由会话内 filter_candidates 建过的视图，收尾排序直接复用。"""
        import engine_state_view
        calls = {"n": 0}
        real = engine_state_view.latency_p75
        def spy(engine, *a, **kw):
            calls["n"] += 1
            return real(engine, *a, **kw)
        monkeypatch.setattr(engine_state_view, "latency_p75", spy)
        with router_select.selection_session():
            out = router_select.filter_candidates(
                ["a", "b"], enabled={"a", "b"}, mode="auto", lang="en", domain="general_search",
            )
            assert out == ["a", "b"]
            before = calls["n"]
            router_select.final_order(out, mode="auto", lang="en", domain="general_search", seeds=("a",))
            assert calls["n"] == before, "收尾排序不应重新读取引擎延迟状态"
