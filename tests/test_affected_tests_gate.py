#!/usr/bin/env python3
"""test_affected_tests_gate.py — L2 变更感知选测与坏例自动提案门禁。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import affected_tests  # noqa: E402
import badcase_ledger  # noqa: E402


def _make_mini_repo(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts" / "core_a.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "scripts" / "mid_b.py").write_text("import core_a\nY = core_a.X + 1\n", encoding="utf-8")
    (tmp_path / "scripts" / "dyn_c.py").write_text("Z = 3\n", encoding="utf-8")

    # 直接依赖 core_a（未入册）
    (tmp_path / "tests" / "test_direct.py").write_text("import core_a\n", encoding="utf-8")
    # 经由 mid_b 间接依赖 core_a（未入册）
    (tmp_path / "tests" / "test_transitive.py").write_text("from mid_b import Y\n", encoding="utf-8")
    # 已在 L1 manifest 中（应去重不重复跑）
    (tmp_path / "tests" / "test_in_l1.py").write_text("import core_a\n", encoding="utf-8")
    # 慢测（超单文件阈值应跳过）
    (tmp_path / "tests" / "test_slow_one.py").write_text("import core_a\n", encoding="utf-8")
    # 动态加载（无静态 import，靠 stem 补召回）
    (tmp_path / "tests" / "test_dyn_c_extra.py").write_text("import importlib\n", encoding="utf-8")
    # 无关测试
    (tmp_path / "tests" / "test_unrelated.py").write_text("import json\n", encoding="utf-8")
    return tmp_path


def test_select_affected_tests_transitive_dedupe_and_budget(tmp_path: Path):
    repo = _make_mini_repo(tmp_path)
    plan = affected_tests.select_affected_tests(
        ["scripts/core_a.py"],
        root=repo,
        manifest_entries={"tests/test_in_l1.py"},
        file_durations={
            "tests/test_direct.py": 0.2,
            "tests/test_transitive.py": 0.4,
            "tests/test_slow_one.py": 5.5,
        },
        budget_seconds=2.0,
        max_single_seconds=3.0,
    )
    assert plan["selected"] == ["tests/test_direct.py", "tests/test_transitive.py"]
    assert all(item["file"] == "tests/test_slow_one.py" for item in plan["skipped"])
    assert "tests/test_in_l1.py" not in plan["selected"]
    assert "tests/test_unrelated.py" not in plan["selected"]


def test_select_affected_tests_stem_fallback_for_dynamic_imports(tmp_path: Path):
    repo = _make_mini_repo(tmp_path)
    plan = affected_tests.select_affected_tests(
        ["scripts/dyn_c.py"],
        root=repo,
        manifest_entries=set(),
        file_durations={},
    )
    assert plan["selected"] == ["tests/test_dyn_c_extra.py"]


def test_real_repo_affected_selection_is_fast_and_non_empty():
    """守的是扫描工作量没有膨胀，不是机器忙不忙。

    空载实测约 0.94s。改 8 片并行后同进程兄弟用例的 CPU 会记进本进程
    process_time（实测可顶到 4s+），该判据失效，故只测本进程外扫描
    不可达时退回墙钟宽上限：扫描真膨胀时墙钟必超 15s。
    """
    w0 = time.monotonic()
    plan = affected_tests.select_affected_tests(["scripts/fetch_v3.py"], budget_seconds=8.0)
    elapsed = time.monotonic() - w0
    assert elapsed < 15.0, f"L2 选测静态扫描挂起或膨胀: {elapsed:.2f}s（应 <15.0s）"
    assert plan["selected"] or plan["skipped"], "改动 fetch_v3.py 应至少命中一个未入册测试"


def _make_dense_repo(tmp_path: Path) -> Path:
    """只有 scripts/core_a.py 的最小仓：候选集完全由各用例自己追加的测试决定。"""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts" / "core_a.py").write_text("X = 1\n", encoding="utf-8")
    return tmp_path


def _add_direct_tests(repo: Path, names, per_file_tests: int = 1) -> None:
    for name in names:
        (repo / "tests" / f"test_{name}.py").write_text("import core_a\n", encoding="utf-8")


def test_l2_file_cap_gives_way_to_time_budget(tmp_path: Path):
    """max_files 不得先于时间预算生效。

    2026-12-25 实证：8485dbfc 改 26 个脚本，旧选测器只选 12 个文件、预估 0.11s
    （8s 预算用掉 1.4%），237 个受影响测试被标成 budget_exceeded 跳过，其中就有
    本可拦住 --video 回归的 test_video_capability.py。20 个各 0.1s 的直接依赖
    测试在 8s 预算内必须全选。
    """
    repo = _make_dense_repo(tmp_path)
    names = [f"cap_{i:02d}" for i in range(20)]
    _add_direct_tests(repo, names)
    durations = {f"tests/test_{n}.py": 0.1 for n in names}
    counts = {f"tests/test_{n}.py": 3 for n in names}
    plan = affected_tests.select_affected_tests(
        ["scripts/core_a.py"], root=repo, manifest_entries=set(),
        file_durations=durations, file_test_counts=counts, budget_seconds=8.0,
    )
    assert all(f"tests/test_{n}.py" in plan["selected"] for n in names), f"8s 预算内 20 个 0.1s 文件应全选：{len(plan['selected'])}"
    assert plan["skipped"] == [], f"预算未用完不应有任何跳过：{plan['skipped']}"


def test_l2_skip_reason_separates_file_cap_from_budget(tmp_path: Path):
    """跳过原因必须说真话：此前 max_files 触顶也被标成 budget_exceeded。"""
    repo = _make_dense_repo(tmp_path)
    names = ["r1", "r2", "r3"]
    _add_direct_tests(repo, names)
    durations = {f"tests/test_{n}.py": 0.1 for n in names}
    counts = {f"tests/test_{n}.py": 1 for n in names}

    capped = affected_tests.select_affected_tests(
        ["scripts/core_a.py"], root=repo, manifest_entries=set(),
        file_durations=durations, file_test_counts=counts, max_files=2,
    )
    assert len(capped["selected"]) == 2
    assert capped["skipped"] == [{"file": "tests/test_r3.py", "est_seconds": 0.1, "reason": "max_files_reached"}]

    over = affected_tests.select_affected_tests(
        ["scripts/core_a.py"], root=repo, manifest_entries=set(),
        file_durations=durations, file_test_counts=counts, budget_seconds=0.15,
    )
    assert len(over["selected"]) == 1
    assert over["skipped"] and all(s["reason"] == "budget_exceeded" for s in over["skipped"])


def test_l2_orders_by_coverage_density_not_fastest_first(tmp_path: Path):
    """同层内按「已登记用例数 / 预估秒」降序，不再按耗时升序。

    耗时升序会把预算让给零散的快文件：sparse 0.3s 只含 1 条用例、dense 0.4s 含
    20 条，0.6s 预算下旧序先选更快的 sparse 再把 dense 挤出，新序先选 dense。
    """
    repo = _make_dense_repo(tmp_path)
    _add_direct_tests(repo, ["dense", "sparse"])
    durations = {"tests/test_sparse.py": 0.3, "tests/test_dense.py": 0.4}
    counts = {"tests/test_sparse.py": 1, "tests/test_dense.py": 20}
    plan = affected_tests.select_affected_tests(
        ["scripts/core_a.py"], root=repo, manifest_entries=set(),
        file_durations=durations, file_test_counts=counts, budget_seconds=0.6,
    )
    assert plan["selected"] == ["tests/test_dense.py"]
    assert plan["skipped"] == [{"file": "tests/test_sparse.py", "est_seconds": 0.3, "reason": "budget_exceeded"}]
    assert plan["recorded_tests"] == 20


# 8485dbfc 实际改动的 26 个 scripts/*.py（2026-12-25）。写死清单而不 diff 历史，
# 避免 rebase 或浅检出让用例随 git 历史漂移。
_PLAN_B_CHANGED_SCRIPTS = (
    "scripts/cache.py", "scripts/conn_pool.py", "scripts/daemon.py",
    "scripts/engine_dispatch.py", "scripts/engine_failure.py", "scripts/engines.py",
    "scripts/engines_base.py", "scripts/engines_builders_batch10.py",
    "scripts/engines_builders_cn.py", "scripts/engines_builders_tech.py",
    "scripts/engines_parsers.py", "scripts/fetch_lane_planner.py", "scripts/fetch_v3.py",
    "scripts/fulltext_store.py", "scripts/http_client.py", "scripts/mcp_handlers.py",
    "scripts/mcp_local.py", "scripts/pipeline_stages.py", "scripts/query_operators.py",
    "scripts/recovery_runner.py", "scripts/route_domains.py", "scripts/search.py",
    "scripts/search_output.py", "scripts/search_pipeline.py", "scripts/search_rank.py",
    "scripts/tail_completion.py",
)


def test_real_repo_large_change_uses_the_time_budget():
    """大改动下预算必须真被用掉（真仓耗时表 + 真仓 import 图）。

    旧选测器对这批改动给出 12 个文件 / 预估 0.11s；判据取宽下限（>12 个文件且
    用掉至少 1/4 预算），不绑具体文件，耗时表与清单演进时不应误红。
    """
    plan = affected_tests.select_affected_tests(list(_PLAN_B_CHANGED_SCRIPTS), budget_seconds=12.0)
    assert len(plan["selected"]) > 12, f"文件数上限仍在先于预算生效：{len(plan['selected'])}"
    assert plan["estimated_seconds"] >= 3.0, f"12s 预算只用掉 {plan['estimated_seconds']}s"
    assert plan["estimated_seconds"] <= 12.0
    assert plan["recorded_tests"] > 0


def test_badcase_propose_actions_filters_by_threshold_and_explicit_only():
    sample_rows = [
        # 自动路由源 + 跨 3 天 6 次 rate_limited → 应建议 demote_to_explicit_only
        *[
            {"engine": "noisy_src", "root_cause": "rate_limited", "ts": f"2026-11-0{d}T10:00:00Z"}
            for d in (1, 1, 2, 2, 3, 3)
        ],
        # 自动路由源 + 跨 3 天 5 次 unattributed → 应建议 fix_attribution
        *[
            {"engine": "mystery_src", "root_cause": "unattributed", "ts": f"2026-11-0{d}T10:00:00Z"}
            for d in (1, 2, 3, 3, 3)
        ],
        # 已是 explicit_only → 不重复建议降级
        *[
            {"engine": "paid_only", "root_cause": "quota_exhausted", "ts": f"2026-11-0{d}T10:00:00Z"}
            for d in (1, 2, 3, 4, 5)
        ],
        # 仅 1 天集中失败 → 不触发多日门槛
        *[
            {"engine": "one_day_blip", "root_cause": "network", "ts": "2026-11-05T10:00:00Z"}
            for _ in range(8)
        ],
    ]
    engines_cfg = {
        "noisy_src": {"explicit_only": False},
        "mystery_src": {"explicit_only": False},
        "paid_only": {"explicit_only": True},
        "one_day_blip": {"explicit_only": False},
    }
    res = badcase_ledger.propose_actions(
        min_count=5, min_days=3, rows=sample_rows, engines_cfg=engines_cfg,
    )
    by_eng = {p["engine"]: p for p in res["proposals"]}
    assert set(by_eng.keys()) == {"noisy_src", "mystery_src"}
    assert by_eng["noisy_src"]["recommended_action"] == "demote_to_explicit_only"
    assert by_eng["mystery_src"]["recommended_action"] == "fix_attribution"


def test_plan_a_error_classification_and_http_status_fallback():
    import engine_states
    import output_transparency
    import retry_policy

    # 1. 瞬时网络/DNS/TLS/5xx 不再落入 OUTCOME_ERROR (unknown)
    for msg in (
        "HTTP 502 Bad Gateway",
        "503 Service Unavailable",
        "Connection reset by peer",
        "urlopen error [Errno 8] nodename nor servname provided",
        "SSL: CERTIFICATE_VERIFY_FAILED",
    ):
        assert retry_policy.classify_error_status(msg) == engine_states.OUTCOME_TIMEOUT, msg

    assert retry_policy.classify_error_status("Too Many Requests") == engine_states.OUTCOME_RATE_LIMITED
    assert retry_policy.classify_error_status("Please complete CAPTCHA") == engine_states.OUTCOME_BLOCKED
    assert retry_policy.classify_error_status("Unauthorized: invalid api key") == engine_states.OUTCOME_AUTH_FAILED

    # 2. output_transparency 对通用 error 携带 http_status 时兜底归因
    failures = output_transparency.build_failures({
        "engine_outcomes": [
            {"engine": "src_503", "status": engine_states.OUTCOME_ERROR, "http_status": 503},
            {"engine": "src_429", "status": engine_states.OUTCOME_ERROR, "http_status": 429},
            {"engine": "src_401", "status": engine_states.OUTCOME_ERROR, "http_status": 401},
        ]
    })
    by_eng = {f["engine"]: f["category"] for f in failures}
    assert by_eng == {"src_503": "transient", "src_429": "rate-limit", "src_401": "auth"}


def test_plan_a_recovery_log_keeps_unrecovered_and_skips_recovered(tmp_path: Path):
    import json

    log_file = tmp_path / "recovery.jsonl"
    log_file.write_text(
        "\n".join([
            json.dumps({"ts": "2026-11-24T01:01:00Z", "query": "B", "recovered": False,
                        "level_used": "L1", "strategy_used": "rewrite", "note": "空结果"}),
            json.dumps({"ts": "2026-11-24T01:02:00Z", "query": "C", "recovered": True,
                        "level_used": "L1", "strategy_used": "rewrite"}),
        ]),
        encoding="utf-8",
    )
    rows = badcase_ledger._rows_from_recovery_log(log_file)
    assert len(rows) == 1
    assert rows[0]["query"] == "B"
    assert "level=L1" in rows[0]["detail"]


def test_plan_b_auto_mode_skips_quota_exhausted(monkeypatch):
    import route_combo

    domain_cfg = {
        "name": "general",
        "engines_combo": ["bocha", "anysearch"],
        "primary": "bocha",
        "fallback": "anysearch",
    }

    class _FakeQuota:
        def __init__(self, blocked: set[str]):
            self._blocked = blocked

        def is_hard_down(self, _e: str) -> bool:
            return False

        def is_available(self, e: str, mode: str = "auto") -> bool:
            return e not in self._blocked

    # auto 模式下配额耗尽引擎被前置跳过，不进入下游打分与派发
    monkeypatch.setattr(route_combo, "get_quota_manager", lambda: _FakeQuota({"bocha"}))
    combo_partial = route_combo._get_engines_combo(
        domain_cfg, {"bocha", "anysearch"}, mode="auto", features={"language": "zh"},
    )
    assert "bocha" not in combo_partial
    assert "anysearch" in combo_partial

    # 全耗尽时集合收缩为 []，交由 route_query 尾部通用保底接管，不再强派已耗尽源
    monkeypatch.setattr(route_combo, "get_quota_manager", lambda: _FakeQuota({"bocha", "anysearch"}))
    combo_all_down = route_combo._get_engines_combo(
        domain_cfg, {"bocha", "anysearch"}, mode="auto", features={"language": "zh"},
    )
    assert combo_all_down == []
