"""badcase_ledger 单元测试：三源入账、幂等去重、门禁判定。"""
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pytest  # noqa: E402

import badcase_causes  # noqa: E402
import badcase_ledger  # noqa: E402

_NOW = datetime.now().astimezone().isoformat(timespec="seconds")


@pytest.fixture()
def ledger_env(tmp_path, monkeypatch):
    state = tmp_path / "state"
    logs = state / "usage_log"
    logs.mkdir(parents=True)
    monkeypatch.setenv("ARGO_STATE_DIR", str(state))
    monkeypatch.setenv("ARGO_USAGE_LOG_DIR", str(logs))
    return logs


def _seed_sources(logs: Path):
    (logs / "query.jsonl").write_text("\n".join([
        json.dumps({"ts": _NOW, "stream": "query", "query": "错误查询",
                    "engines_used": ["anysearch"], "count": 0,
                    "errors": ["anysearch: timeout"], "mode": "auto"}),
        json.dumps({"ts": _NOW, "stream": "query", "query": "空结果查询",
                    "engines_used": ["octen", "slow_primary"], "count": 0,
                    "errors": [], "mode": "auto"}),  # 混夹具但真引擎在 → 入账
        json.dumps({"ts": _NOW, "stream": "query", "query": "正常查询",
                    "engines_used": ["anysearch"], "count": 5,
                    "errors": [], "mode": "auto"}),  # 正常 → 不入账
        json.dumps({"ts": _NOW, "stream": "query", "query": "夹具查询",
                    "engines_used": ["slow_primary"], "count": 3,
                    "errors": [], "mode": "auto"}),  # 全表外名 → 不入账
    ]) + "\n", encoding="utf-8")
    # 未恢复的恢复尝试才是坏例；成功恢复不入账（2026-11-12 口径修正）。
    (logs / "recovery.jsonl").write_text(json.dumps(
        {"ts": _NOW, "stream": "recovery", "query": "恢复查询",
         "triggered": True, "recovered": False, "level_used": None,
         "strategy_used": None, "steps_tried": 0,
         "note": "无可用恢复策略"}) + "\n",
        encoding="utf-8")
    (logs.parent / "circuit_breaker.json").write_text(json.dumps(
        {"engines": {"wikipedia": {"state": "open", "failures": 5,
                                   "opens": 1},
                     "zhihu": {"state": "closed", "failures": 0,
                               "opens": 0}}}), encoding="utf-8")


def test_ingest_three_sources_and_idempotent(ledger_env):
    _seed_sources(ledger_env)
    first = badcase_ledger.ingest()
    assert first["sources"] == 4  # 错误/空结果/恢复/breaker，正常与夹具排除
    assert first["added"] == 4
    again = badcase_ledger.ingest()
    assert again["added"] == 0 and again["total"] == 4  # 幂等
    kinds = json.loads(json.dumps(badcase_ledger.stats()))["by_kind"]
    assert kinds == {"query_error": 1, "empty_result": 1,
                     "recovery": 1, "breaker": 1}


def test_breaker_snapshot_does_not_churn_across_ingests(ledger_env, monkeypatch):
    """breaker 快照跨「不同时刻」的两次入账也不得增行。

    回退测试：旧实现把秒级 `now()` 写进指纹，第二次 ingest 因为时刻不同
    必然插一条新行；配合按 (引擎,详情,日) 的去重，表现为「每轮插入 12~13
    条、下一轮又删掉」——条数看着稳定，`added` 却永远非零，真增量被掩盖。
    本用例用不同的当前时刻连跑三次，要求 added 恒 0。
    """
    (ledger_env / "query.jsonl").write_text("", encoding="utf-8")
    (ledger_env / "recovery.jsonl").write_text("", encoding="utf-8")
    (ledger_env.parent / "circuit_breaker.json").write_text(json.dumps(
        {"engines": {"wikipedia": {"state": "open", "failures": 5, "opens": 1}}}
    ), encoding="utf-8")

    import badcase_ledger as l
    real_now = l.datetime

    class _TickingClock(real_now):  # type: ignore[misc]
        _tick = {"n": 0}

        @classmethod
        def now(cls, tz=None):
            cls._tick["n"] += 1
            return real_now.now(tz) + timedelta(seconds=cls._tick["n"])

    monkeypatch.setattr(l, "datetime", _TickingClock)
    assert l.ingest()["added"] == 1
    assert l.ingest()["added"] == 0
    assert l.ingest()["added"] == 0
    assert l.ingest()["total"] == 1


def test_check_gate_threshold(ledger_env):
    _seed_sources(ledger_env)
    badcase_ledger.ingest()
    ok = badcase_ledger.check("1d", max_new=10)
    # 4 条全收，但量门只数可行动事件：network（timeout）与
    # recovery_no_strategy 是噪音，breaker 是快照；只有零结果那条
    # （parse_empty）算可行动。
    assert ok["ok"] is True
    assert ok["new_badcases"] == 4
    assert ok["actionable_badcases"] == 1
    assert ok["breaker_snapshots"] == 1
    assert ok["noise_badcases"] == 2
    strict = badcase_ledger.check("1d", max_new=0)
    assert strict["ok"] is False, "1 条可行动坏例，阈值 0 必须拦"


def test_volume_gate_counts_actionable_only(ledger_env):
    """回退测试：量门数可行动事件，不数源端噪音与 breaker 快照。

    旧实现数全部行，于是「19 个引擎处于 open」这一件事实按秒重复计入，
    量门永久红（本机实测 7 天 295 行 / 阈值 50）。把 noise 排除后应恢复
    可用；再补一条可行动坏例越过阈值时必须变红——门禁不能只是变绿。
    """
    _seed_sources(ledger_env)
    badcase_ledger.ingest()
    quiet = badcase_ledger.check("1d", max_new=1)
    assert quiet["volume_ok"] is True, "1 条可行动坏例刚好压线"
    assert quiet["breaker_snapshots"] == 1
    (ledger_env / "query.jsonl").write_text(json.dumps({
        "ts": _NOW, "stream": "query", "query": "解析坏例",
        "engines_used": ["anysearch"], "count": 0,
        "errors": ["anysearch: parse schema mismatch"], "mode": "auto",
    }) + "\n", encoding="utf-8")
    badcase_ledger.ingest()
    loud = badcase_ledger.check("1d", max_new=1)
    assert loud["actionable_badcases"] == 2
    assert loud["volume_ok"] is False


def test_list_filter_by_kind(ledger_env):
    _seed_sources(ledger_env)
    badcase_ledger.ingest()
    rows = badcase_ledger._fetch("breaker", None, 10)
    assert len(rows) == 1 and rows[0]["engine"] == "wikipedia"


def test_successful_recovery_is_not_a_badcase(ledger_env):
    """回退测试：成功恢复不算坏例，`recovered=True` 必须从账本消失。

    旧实现只筛 `triggered`，而 recovery.jsonl 每行都 triggered=True，
    于是 138/323 次成功恢复被记成 recovery_missed，把 seen_days 顶到 15 天。
    把旧判据（`if not triggered: continue`）放回来，本用例必须挂。
    """
    (ledger_env / "query.jsonl").write_text("", encoding="utf-8")
    (ledger_env / "recovery.jsonl").write_text("\n".join([
        json.dumps({"ts": _NOW, "stream": "recovery", "query": "成功恢复",
                    "triggered": True, "recovered": True, "level_used": "L3",
                    "strategy_used": "switch_engine"}),
        json.dumps({"ts": _NOW, "stream": "recovery", "query": "失败恢复",
                    "triggered": True, "recovered": False, "level_used": None,
                    "strategy_used": None, "note": "无可用恢复策略"}),
    ]) + "\n", encoding="utf-8")
    (ledger_env.parent / "circuit_breaker.json").write_text(
        json.dumps({"engines": {}}), encoding="utf-8")
    result = badcase_ledger.ingest()
    assert result["sources"] == 1, "只该收未恢复的那一条"
    rows = badcase_ledger._fetch("recovery", None, 10)
    # 2026-12-04 拆开：「没有策略可走」与「有策略但全失败」是两种根因。
    # 前者要修路由/源头（本机 251/457 条未恢复全是它），后者才催恢复链。
    assert len(rows) == 1 and rows[0]["root_cause"] == "recovery_no_strategy"
    assert "成功恢复" not in {r["query"] for r in rows}
    assert "note=无可用恢复策略" in rows[0]["detail"]


def test_recovery_strategy_failed_keeps_recovery_missed(ledger_env):
    """有策略但全失败 → recovery_missed（与「无策略」分开，防同标签复发）。"""
    (ledger_env / "query.jsonl").write_text("", encoding="utf-8")
    (ledger_env / "recovery.jsonl").write_text(json.dumps(
        {"ts": _NOW, "stream": "recovery", "query": "策略失败",
         "triggered": True, "recovered": False, "level_used": "L3",
         "strategy_used": "switch_engine", "note": "所有恢复策略均无结果"}
    ) + "\n", encoding="utf-8")
    (ledger_env.parent / "circuit_breaker.json").write_text(
        json.dumps({"engines": {}}), encoding="utf-8")
    badcase_ledger.ingest()
    rows = badcase_ledger._fetch("recovery", None, 10)
    assert [r["root_cause"] for r in rows] == ["recovery_missed"]


# ── 归因层（2026-11-10 补）：root_cause + Seen N× ────────────────────────────
# 这一组测试锁住 badcase_ledger 的「归因」与「复发」两件事。
#
# 回退测试说明（照 magpie 的验收标准）：`test_seen_n_promotion_gate` 与
# `test_external_ranking_excluded_from_promotion` 在**没有 Seen N× 判定的旧
# 实现**上必须挂——旧 `check()` 只看条数，返回的 dict 里没有 `recurrence_ok`
# 字段，`report["recurrence_ok"]` 直接 KeyError。这是刻意的：不验证「测试真能
# 抓到退步」的测试，等于没有测试。


def _days_ago(*offsets: int) -> list[str]:
    """距今 N 天的日期串。写死日历日会随窗口推进失效——本文件的 check 用
    `--since 30d`，2026-11 的字面量到 12 月就落到窗口外，门禁测试会静默变绿。
    """
    today = datetime.now().astimezone().date()
    return [(today - timedelta(days=n)).isoformat() for n in offsets]


def _seed_days(logs: Path, cause_detail: str, days: list[str],
               engine: str = "anysearch"):
    """按给定日期写 query.jsonl，每天一条同根因坏例。

    同一天多条时用不同小时——`ts` 进指纹，同秒同内容会被幂等去重掉。
    """
    lines = []
    for i, d in enumerate(days):
        hh = f"{(i % 23) + 1:02d}"
        lines.append(json.dumps({
            "ts": f"{d}T{hh}:00:00+08:00", "stream": "query",
            "query": "跨天坏例", "engines_used": [engine], "count": 0,
            "errors": [cause_detail], "mode": "auto"}))
    (logs / "query.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_classify_root_cause_by_evidence():
    """根因判定只吃自带证据，判不出返回 unattributed（不硬猜）。"""
    f = badcase_ledger.classify_root_cause
    assert f("query_error", "anysearch: timeout", "", "anysearch") == \
        "network"
    assert f("query_error", "401 unauthorized login required", "", "xhs") == \
        "auth_expired"
    assert f("query_error", "429 rate limit exceeded", "", "exa") == \
        "rate_limited"
    assert f("query_error", "404 not found: endpoint", "", "arxiv") == \
        "upstream_change"
    assert f("query_error", "count=0", "", "octen") == "unattributed"
    # kind 兜底：detail 无线索时按坏例类型给粗分类
    assert f("recovery", "level=L3 recovered=False", "", "") == \
        "recovery_missed"
    # 明确的「没有策略」证据优先于 kind 兜底（2026-12-04 拆分）
    assert f("recovery", "level=None strategy=None note=无可用恢复策略", "", "") == \
        "recovery_no_strategy"
    assert f("breaker", "state=open failures=5", "", "wikipedia") == \
        "engine_disabled"


def test_classify_root_cause_ignores_query_and_engine_text():
    """查询原文与引擎名不参与关键词匹配。

    回归（2026-11-30）：旧实现把 query / engine 拼进待匹配文本，用户查
    "VPN connection timeout" 就会被归为 network，查 "HTTP 429 是什么" 会被归为
    rate_limited。detail 无线索时应落 unattributed 或 kind 兜底。
    旧实现下本用例前两条断言失败。
    """
    f = badcase_ledger.classify_root_cause
    assert f("query_error", "count=0", "VPN connection timeout 怎么解决",
             "anysearch") == "unattributed"
    assert f("query_error", "count=0", "HTTP 429 是意思", "exa") == "unattributed"
    # detail 自带证据时照常裁决，不受 query 干扰
    assert f("query_error", "anysearch: timeout", "连接超时 timeout",
             "anysearch") == "network"


def test_classify_root_cause_from_failure_kinds():
    """failure_kinds 是当前日志的语义主来源，必须能归因。

    回归（2026-11-11 实测）：生产日志的 errors 字段已全是 int 计数（不含错误
    文本），原归因规则表匹配不到任何关键词，259 条坏例的 root_cause 全空。
    真正的语义类别在 failure_kinds（search_attribution 写入）。
    """
    f = badcase_ledger.classify_root_cause
    cases = [
        ("failure_kinds=quota | 1", "quota_exhausted"),
        ("failure_kinds=rate-limit,cooldown | 1", "rate_limited"),
        ("failure_kinds=auth | 1", "auth_expired"),
        ("failure_kinds=missing-key | 1", "auth_expired"),
        ("failure_kinds=bot-wall,transient,unknown | 1", "source_blocked"),
        ("failure_kinds=transient | 1", "network"),
        ("failure_kinds=unknown | 1", "unattributed"),
    ]
    for detail, expected in cases:
        got = f("query_error", detail, "", "")
        assert got == expected, f"{detail!r} → {got}（期望 {expected}）"
    # 无 kinds 也无文本时不得硬猜
    assert f("query_error", "1", "", "") == "unattributed"


def test_mask_query_hides_user_intent():
    """list 出口不得回显用户原始查询词——账本唯一含隐私的字段。

    账本存的是统计不是内容（无正文/结果/URL/凭据），归因证据
    （failure_kinds + engine）天然不含敏感信息；唯一例外是 query，它是
    用户真实搜索意图。掩码保留前 4 字与长度感，仍能看出坏例形态但还原
    不出原词。
    """
    m = badcase_ledger.mask_query
    # 长查询：保留前 4 字 + 长度标注，不泄露后半
    masked = m("不烧心盒饭 梗 起源 抖音 博主")
    assert masked.startswith("不烧心盒"), masked
    assert "抖音" not in masked and "博主" not in masked, masked
    assert "16 字" in masked, masked
    # 短查询：只留首字
    assert m("天气") == "天…"
    assert m("ab") == "a…"
    # 空值原样返回
    assert m("") == ""


def test_auth_not_misclassified_as_blocked():
    """带 auth 语义的 403 不得被判成被封锁——与 engine_failure 裁决顺序一致。"""
    f = badcase_ledger.classify_root_cause
    assert f("query_error", "403 members-only login required", "", "xhs") == \
        "auth_expired"
    assert f("query_error", "403 forbidden by WAF captcha", "", "exa") == \
        "source_blocked"


def test_ingest_records_root_cause(ledger_env):
    """入账的每条坏例都带 root_cause，且恒为词表成员。"""
    import engine_states
    _seed_sources(ledger_env)
    badcase_ledger.ingest()
    rows = badcase_ledger._fetch(None, None, 100)
    assert rows and all(r["root_cause"] for r in rows)
    assert {r["root_cause"] for r in rows} <= badcase_causes.ROOT_CAUSES


def test_seen_days_counts_distinct_days_not_rows(ledger_env):
    """seen_days 数的是不同日期数，不是条数——同一天 10 条只是余波。"""
    logs = ledger_env
    _seed_days(logs, "timeout", _days_ago(4, 4, 4, 3, 2))
    badcase_ledger.ingest()
    stat = next(s for s in badcase_ledger.root_cause_stats()
                if s["root_cause"] == "network")
    assert stat["count"] == 5
    assert stat["seen_days"] == 3, "同一天内的重复不该被算成复发"


def test_seen_n_promotion_gate(ledger_env):
    """同一**代码缺陷类**根因跨 3 天出现 → 该挪进硬规则（Seen 3× 转正）。

    回退测试：旧 `check()` 没有 `recurrence_ok` 字段，这条会 KeyError 挂掉。
    用 parse_empty 而非 timeout：网络类属环境噪音，不进转正判定（见下条）。
    """
    _seed_days(ledger_env, "parse schema mismatch", _days_ago(4, 3, 2))
    badcase_ledger.ingest()
    report = badcase_ledger.check("30d", max_new=1000)
    assert report["volume_ok"] is True, "条数没超阈值，量的门该是绿的"
    assert report["actionable_badcases"] == 3
    assert report["recurrence_ok"] is False, "跨 3 天复发，该拦"
    assert report["ok"] is False
    assert [c["root_cause"] for c in report["recurrence"]] == ["parse_empty"]
    assert report["recurrence"][0]["seen_days"] == 3


def test_environment_causes_never_promote(ledger_env):
    """源端噪音跨多日也不触发转正——它修不出测试或 lint。

    回退测试：旧实现只排除 external_ranking，network 连 3 天就会被要求
    「挪进硬规则」，而超时无法用代码规则消除（本机 7 天 network 31 条
    跨 18 个引擎，全是上游波动）。
    """
    _seed_days(ledger_env, "timeout", _days_ago(4, 3, 2))
    badcase_ledger.ingest()
    report = badcase_ledger.check("30d", max_new=1000)
    assert report["recurrence_ok"] is True, "network 不参与转正判定"
    assert report["recurrence"] == []
    assert report["actionable_badcases"] == 0, "network 也不进量门"
    assert report["ok"] is True


def test_seen_below_threshold_does_not_promote(ledger_env):
    """只有 2 天 → 还在观察期，不拦。"""
    _seed_days(ledger_env, "timeout", _days_ago(4, 3))
    badcase_ledger.ingest()
    report = badcase_ledger.check("30d", max_new=1000)
    assert report["recurrence_ok"] is True and report["ok"] is True


def test_external_ranking_excluded_from_promotion(ledger_env):
    """活网排名漂移不算 argo 的问题，不参与升级判定。

    回退测试：旧实现没有这个排除，任何根因都会被当成复发候选。
    """
    _seed_days(ledger_env, "ranking drift: results replaced by content farm",
               _days_ago(5, 4, 3, 2))
    badcase_ledger.ingest()
    stat = next(s for s in badcase_ledger.root_cause_stats()
                if s["root_cause"] == "external_ranking")
    assert stat["seen_days"] == 4
    report = badcase_ledger.check("30d", max_new=1000)
    assert report["recurrence"] == [], "外部漂移不该进升级候选"
    assert report["recurrence_ok"] is True


def test_promote_days_is_configurable(ledger_env):
    """阈值可调：把阈值抬到 5 天后，3 天的复发不该再拦。"""
    _seed_days(ledger_env, "timeout", _days_ago(4, 3, 2))
    badcase_ledger.ingest()
    report = badcase_ledger.check("30d", max_new=1000, promote_days=5)
    assert report["recurrence_ok"] is True


def test_lessons_render_marks_promotion(ledger_env):
    """lessons 导出要标出「该挪进硬规则」的条目。"""
    _seed_days(ledger_env, "timeout", _days_ago(4, 3, 2))
    badcase_ledger.ingest()
    text = badcase_ledger.render_lessons()
    assert "Seen 3×" in text
    assert "该挪进硬规则" in text
    assert "network" in text


def test_old_schema_migrates_without_losing_rows(ledger_env, tmp_path):
    """老库（无 root_cause 列）补列而不是重建——历史坏例是证据，不能丢。"""
    db = ledger_env.parent / "badcase.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE badcases (id INTEGER PRIMARY KEY,"
                " kind TEXT NOT NULL, ts TEXT NOT NULL,"
                " query TEXT NOT NULL DEFAULT '',"
                " engine TEXT NOT NULL DEFAULT '',"
                " detail TEXT NOT NULL DEFAULT '',"
                " fingerprint TEXT NOT NULL UNIQUE)")
    con.execute("INSERT INTO badcases(kind, ts, query, engine, detail,"
                " fingerprint) VALUES ('query_error', '2026-11-01T00:00:00',"
                " 'q', 'anysearch', 'timeout', 'fp-old')")
    con.commit()
    con.close()
    # 连接时自动补列
    con2 = badcase_ledger._connect()
    cols = {row[1] for row in con2.execute("PRAGMA table_info(badcases)")}
    n = con2.execute("SELECT COUNT(*) FROM badcases").fetchone()[0]
    con2.close()
    assert "root_cause" in cols, "老库该被补上 root_cause 列"
    assert n == 1, "补列不该丢历史坏例"


def test_overview_aggregates_system_ledgers(ledger_env):
    """测试 overview 正确聚合四大系统台账状态。"""
    res = badcase_ledger.overview()
    assert "badcases" in res
    assert "dormant_sources" in res
    assert "ratchets" in res
    assert "sunset_stubs" in res
    # 棘轮基线断言引用单真源常量——手抄数字会随棘轮下调漂移（评审 2026-11-12）
    assert (res["ratchets"]["broad_silent_catch_baseline"]
            == badcase_ledger.BROAD_SILENT_CATCH_BASELINE)
    stubs = res["sunset_stubs"]["modules"]
    assert isinstance(stubs, list)
    assert res["sunset_stubs"]["count"] == len(stubs)


def test_overview_dormant_uses_derived_truth_not_missing_json(ledger_env, monkeypatch):
    """休眠概览走 dormant_engines() 派生真值，取不到显式 error 不假 0。

    首版读 data/dormant_ledger.json（不存在的文件）且 except 静默降级成
    空列表——输出恒 count=0 假健康，评审 2026-11-12 修正。本测试锁两条
    路径：派生成功映射进输出；派生失败输出 status=error。
    """
    import dormant_ledger

    def fake_engines():
        return {"some_engine": [("domain_a", 5)], "other_engine": [("domain_b", 4)]}

    monkeypatch.setattr(dormant_ledger, "dormant_engines", fake_engines)
    monkeypatch.setattr(dormant_ledger, "check_dormant_ledger", lambda: [])
    res = badcase_ledger.overview()
    assert res["dormant_sources"]["status"] == "ok"
    assert res["dormant_sources"]["count"] == 2
    assert res["dormant_sources"]["engines"] == ["other_engine", "some_engine"]
    assert res["dormant_sources"]["reconciliation_issues"] == []

    def boom():
        raise RuntimeError("route 不可用")

    monkeypatch.setattr(dormant_ledger, "dormant_engines", boom)
    res = badcase_ledger.overview()
    assert res["dormant_sources"]["status"] == "error"
    assert "RuntimeError" in res["dormant_sources"]["error"]


def test_overview_cli_exits_nonzero_on_dormant_error(ledger_env, monkeypatch, capsys):
    """overview 子命令在 dormant 取数失败时打印 JSON 并以非零退出码上报。"""
    import dormant_ledger

    def boom():
        raise RuntimeError("route 不可用")

    monkeypatch.setattr(dormant_ledger, "dormant_engines", boom)
    rc = badcase_ledger.main(["overview"])
    assert rc == 1
    assert "dormant_sources 取数失败" in capsys.readouterr().err


def test_attribution_engine_errors_fixes_unattributed_badcase(ledger_env):
    """search_attribution.engine_errors 写入按引擎失效语义，badcase_ledger 可精确归因。"""
    from search_attribution import usage_log_attribution
    attr = usage_log_attribution(
        {"semantic_scholar": 420.0, "bing": 180.0},
        engine_outcomes=[
            {"engine": "semantic_scholar", "status": "rate-limited", "count": 0,
             "detail": "429 too many requests"},
            {"engine": "bing", "status": "error", "count": 0,
             "detail": "404 endpoint not found"},
        ],
    )
    assert "engine_errors" in attr
    assert "rate-limit" in attr["engine_errors"]["semantic_scholar"]
    assert "404" in attr["engine_errors"]["bing"]

    (ledger_env / "query.jsonl").write_text(json.dumps({
        "ts": _NOW,
        "stream": "query",
        "query": "attention mechanism",
        "count": 0,
        "errors": 2,
        "engines_used": ["arxiv", "semantic_scholar", "bing"],
        "mode": "auto",
        **attr,
    }) + "\n", encoding="utf-8")
    badcase_ledger.ingest()
    rows = badcase_ledger._fetch(None, None, 20)
    assert len(rows) == 1
    assert rows[0]["engine"] == "semantic_scholar,bing"
    assert rows[0]["root_cause"] in {"rate_limited", "upstream_change"}


def test_recovery_all_strategies_failed_not_counted_as_no_strategy(ledger_env):
    """level=None strategy=None 但 note=所有恢复策略均无结果 必须归为 strategy_failed/recovery_missed。"""
    (ledger_env / "recovery.jsonl").write_text(
        json.dumps({
            "ts": _NOW, "stream": "recovery", "query": "q1",
            "triggered": True, "recovered": False,
            "level_used": None, "strategy_used": None,
            "note": "所有恢复策略均无结果",
        }) + "\n"
        + json.dumps({
            "ts": _NOW, "stream": "recovery", "query": "q2",
            "triggered": True, "recovered": False,
            "level_used": None, "strategy_used": None,
            "note": "无可用恢复策略",
        }) + "\n",
        encoding="utf-8",
    )
    badcase_ledger.ingest()
    st = badcase_ledger.stats()
    assert st["recovery_breakdown"]["no_strategy"] == 1
    assert st["recovery_breakdown"]["strategy_failed"] == 1
    rows = {r["query"]: r["root_cause"] for r in badcase_ledger._fetch(None, None, 20)}
    assert rows["q1"] == "recovery_missed"
    assert rows["q2"] == "recovery_no_strategy"

