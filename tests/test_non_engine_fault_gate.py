#!/usr/bin/env python3
"""test_non_engine_fault_gate.py — 非引擎健康故障不熔断与 ego 紧预算契约门（2026-12-23）。

本机熔断状态文件实证三类误伤：
- github：「The search is longer than 256 characters.」→ 2 次超长查询把引擎打进 open；
- local_openstreetmap：「Query is too long.」→ 同上；
- tvmaze：「414 Request-URI Too Large」→ 同上；
- thesportsdb：「BudgetExhausted: 引擎调用预算已用尽」→ 被当成 network/timeout 熔断。

以及抓取链预算穿透：fetch_v3 降级链给浏览器档的紧预算（5s）被 fetch_ego 抬成
30s goto + 50s 子进程超时，架空降级链总预算。

覆盖（全部打桩/临时路径，不访问网络、不碰用户真实状态文件）：
1. 四类真实误伤报文连续出现 2 次后，引擎仍 closed 且健康短查询能正常发出并拿到结果；
2. 归因自明：last_attribution 仍记录真实原因，outcome 标记 non_engine_fault；
3. 不写 query 负缓存、不写公共缓存、不进 adaptive 学习器失败降权；
4. 反例钉住不过度豁免：真 timeout / 真 HTTP 500 error / 普通 400 连续 2 次照常熔断；
5. classify 优先级：BudgetExhausted 先于 network，query_limit 先于 unknown，不误伤正常 500/401；
6. ego 紧预算（<15s）紧贴传入值、常规调用（15s/30s/默认）保留 ≥30s goto 加长；
7. _ego_script 带 try/finally 收尾且保持只读（goto 失败也关闭任务空间）。

回退验证：把 engine_dispatch / engine_failure / fetch_ego 恢复成 HEAD 版本，本文件必红。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import circuit_breaker as cb_mod  # noqa: E402
import engine_failure as ef  # noqa: E402
import engine_states as st  # noqa: E402
import engines_base  # noqa: E402
import fetch_ego  # noqa: E402
from engine_dispatch import classify_engine_outcome, run_dispatch  # noqa: E402

ENG = "fake_eng"


class _QuotaBatch:
    def add(self, *_a, **_k):
        pass


class _Cache:
    def __init__(self):
        self.writes = []

    def get_engine(self, *_a, **_k):
        return None

    def set_engine(self, *a, **k):
        self.writes.append((a, k))


def _run_once(search_fn, *, query="q", breaker, cache=None):
    return run_dispatch(
        query=query, retrieval_query=query, engines=[ENG],
        decision={"early_stop_min_results": 99}, parallel=False,
        domain="general", mode="balanced", depth="balanced",
        max_results=5, timeout=10, net_timeout=5.0,
        skip_cache=True, cache=cache or _Cache(), breaker=breaker,
        since_iso=None, until_iso=None, t0=time.time(), t0_mono=time.monotonic(),
        engine_search=search_fn, get_engines_fn=lambda: {},
        get_execution_config_fn=lambda: {"retry_count": 0},
        missing_env_for=lambda _e: [], classify_outcome=classify_engine_outcome,
        quota_batch=_QuotaBatch(), note_quota_exhausted=lambda *_a: None,
        per_engine_budget_s=8.0, fast_budget_s=4.0, auto_budget_s=6.0,
        primary_grace_s=5.0,
    )


@pytest.fixture()
def breaker(tmp_path):
    return cb_mod.CircuitBreaker(state_path=str(tmp_path / "cb.json"))


def _fail_with_note(http_status, body, msg=None):
    r = ef.classify(status_code=http_status, output=body)
    engines_base.note_failure(ENG, r["category"], r["reason"], r["evidence"], status=http_status)
    return [{"error": msg or f"HTTP {http_status}"}]


@pytest.mark.parametrize("http_status,body,msg", [
    (400, '{"message":"Validation Failed","errors":[{"message":"The search is longer than 256 characters.","field":"q"}]}', "HTTP 400"),
    (400, '{"error":{"code":400,"message":"Query is too long."}}', "HTTP 400"),
    (414, "<html><head><title>414 Request-URI Too Large</title></head></html>", "HTTP 414"),
])
def test_query_limit_failures_do_not_open_breaker(breaker, http_status, body, msg):
    calls = []

    def search(q, eng, **kw):
        calls.append(q)
        if len(q) > 50:
            return _fail_with_note(http_status, body, msg)
        return [{"title": "ok result", "url": "https://example.com", "snippet": "fine"}]

    for _ in range(3):
        res = _run_once(search, query="长查询" * 30, breaker=breaker)
        assert res.engine_outcomes[0]["status"] != st.OUTCOME_SKIPPED_CIRCUIT_OPEN
        assert res.engine_outcomes[0]["non_engine_fault"] == st.FAILURE_QUERY_LIMIT

    state = breaker.status(ENG)
    assert state["state"] == st.BREAKER_CLOSED
    assert state["failures"] == 0 and state.get("opens", 0) == 0
    # 自明性：归因仍写进去，且被识别为 query_limit
    attr = state.get("last_attribution") or {}
    assert attr.get("category") == st.FAILURE_QUERY_LIMIT
    # 健康短查询照常发出并拿到真实结果（改前此时已被 skipped-circuit-open 拦截）
    out = _run_once(search, query="healthy short query", breaker=breaker)
    assert out.raw_results[ENG][0]["title"] == "ok result"
    assert calls[-1] == "healthy short query"
    # 熔断记账段直接短路：不写 query 负缓存
    assert breaker.get_negative("长查询" * 30, ENG) is None


def test_local_budget_exhausted_does_not_open_breaker_or_cache(breaker):
    from engine_budget import BudgetExhausted

    def search(q, eng, **kw):
        raise BudgetExhausted(f"引擎调用预算已用尽（{eng}，剩余 0.00s）")

    for _ in range(4):
        out = _run_once(search, breaker=breaker)
        assert out.engine_outcomes[0]["non_engine_fault"] == st.FAILURE_LOCAL_BUDGET

    state = breaker.status(ENG)
    assert state["state"] == st.BREAKER_CLOSED and state["failures"] == 0
    assert (state.get("last_attribution") or {}).get("category") == st.FAILURE_LOCAL_BUDGET


def test_budget_exhausted_inside_http_note_does_not_trip_breaker_or_write_cache(breaker, monkeypatch):
    """引擎内部吞掉异常转 status=0/文本后，仅凭 error 文本也要豁免熔断与公共缓存写。"""
    monkeypatch.setattr("engine_dispatch.attempt_cache_write", lambda fn, **k: fn())

    def search(q, eng, **kw):
        from engines_base import note_failure
        note_failure(eng, st.FAILURE_NETWORK, "connection-failed", "未收到 HTTP 响应", status=0)
        return [{"error": "引擎调用预算已用尽（fake_eng，剩余 0.00s）"}]

    cache = _Cache()
    for _ in range(3):
        out = run_dispatch(
            query="q1", retrieval_query="q1", engines=[ENG], decision={}, parallel=False,
            domain="general", mode="balanced", depth="balanced", max_results=5,
            timeout=10, net_timeout=5.0, skip_cache=False, cache=cache, breaker=breaker,
            since_iso=None, until_iso=None, t0=time.time(), t0_mono=time.monotonic(),
            engine_search=search, get_engines_fn=lambda: {},
            get_execution_config_fn=lambda: {"retry_count": 0},
            missing_env_for=lambda _e: [], classify_outcome=classify_engine_outcome,
            quota_batch=_QuotaBatch(), note_quota_exhausted=lambda *_a: None,
            per_engine_budget_s=8.0, fast_budget_s=4.0, auto_budget_s=6.0, primary_grace_s=5.0,
        )
        assert out.engine_outcomes[0]["non_engine_fault"] == st.FAILURE_LOCAL_BUDGET
    assert breaker.status(ENG)["state"] == st.BREAKER_CLOSED
    assert breaker.get_negative("q1", ENG) is None
    assert cache.writes == []


def test_local_budget_not_recorded_into_adaptive_learner():
    from cache_guard import should_record_adaptive
    assert should_record_adaptive({"status": st.OUTCOME_TIMEOUT}, [{"error": "引擎调用预算已用尽"}]) is False
    assert should_record_adaptive({"status": st.OUTCOME_TIMEOUT}, [{"error": "read timed out"}]) is True


@pytest.mark.parametrize("http_status,body,st_expected", [
    (0, "", st.OUTCOME_TIMEOUT),
    (500, "upstream exploded", st.OUTCOME_TIMEOUT),
    (400, "Bad Request: invalid parameter foo", st.OUTCOME_ERROR),
])
def test_real_engine_faults_still_trip_breaker(breaker, http_status, body, st_expected):
    def search(q, eng, **kw):
        if http_status == 0:
            from engines_base import note_failure
            note_failure(eng, st.FAILURE_NETWORK, "connection-failed", "连接超时 timeout")
            return [{"error": "timeout"}]
        return _fail_with_note(http_status, body)

    # 不同 query：同 query 30s 内会被 query 负缓存挡在发起请求之前，测不到引擎真实重试失败
    for i in range(2):
        out = _run_once(search, query=f"query-{i}", breaker=breaker)
        assert out.engine_outcomes[0]["status"] == st_expected
        assert "non_engine_fault" not in out.engine_outcomes[0]
    state = breaker.status(ENG)
    assert state["state"] == st.BREAKER_OPEN and state["failures"] == 2


def test_classify_does_not_mislabel_normal_4xx_5xx():
    assert ef.classify(status_code=401, output="Unauthorized")["category"] == st.FAILURE_AUTH
    assert ef.classify(status_code=403, output="Forbidden")["category"] == st.FAILURE_AUTH
    assert ef.classify(status_code=429, output="too many requests")["category"] == st.FAILURE_RATE_LIMITED
    assert ef.classify(status_code=400, output="some other bad request")["category"] != st.FAILURE_QUERY_LIMIT
    assert ef.classify(status_code=413, output="Payload Too Large")["category"] == st.FAILURE_QUERY_LIMIT
    assert ef.classify(error=TimeoutError("read timed out"))["category"] == st.FAILURE_NETWORK
    assert "query_limit" not in ef.NOTE_STATUS and "local_budget" not in ef.NOTE_STATUS


def test_fetch_v3_style_budget_passthrough_honored():
    """模拟 fetch_v3 降级链剩余预算 5.0s 经 browser_fetch 透传到 ego_fetch。"""
    import fetch_browser

    captured = {}

    def fake_run(cmd, **kw):
        captured["timeout"] = kw["timeout"]
        captured["script"] = cmd[-1]

        class P:
            returncode = 0
            stdout = '{"title":"T","url":"https://example.com","text":"正文内容","html":"<p>x</p>"}'
            stderr = ""
        return P()

    with patch("fetch_ego.shutil.which", return_value="/usr/bin/ego-browser"), \
         patch("fetch_ego.subprocess.run", side_effect=fake_run), \
         patch.dict("os.environ", {"ARGO_FETCH_BROWSER": "ego"}), \
         patch("fetch_ego.ego_enabled", return_value=True):
        out = fetch_browser.browser_fetch("https://example.com", timeout=5.0)
    assert out["success"] is True
    assert "timeout: 5000" in captured["script"]
    assert captured["timeout"] == pytest.approx(8.0)
    assert captured["timeout"] < 15.0


@pytest.mark.parametrize("t,exp_goto_s,exp_proc_s", [
    (1.0, 2.0, 5.0), (5.0, 5.0, 8.0), (6.0, 6.0, 9.0), (12.0, 12.0, 18.0), (14.9, 14.9, 22.35),
    (15.0, 30.0, 50.0), (30.0, 30.0, 50.0), (None, 30.0, 50.0), (60.0, 60.0, 80.0),
])
def test_ego_timeouts_s_contract(t, exp_goto_s, exp_proc_s):
    goto_s, proc_s = fetch_ego._ego_timeouts_s(t)
    assert goto_s == pytest.approx(exp_goto_s)
    assert proc_s == pytest.approx(exp_proc_s, abs=1e-6)


def test_ego_script_has_finally_finish_and_stays_readonly():
    s = fetch_ego._ego_script("https://example.com/a?x=1", 30000, "space1")
    assert "try {" in s and "} finally {" in s
    assert "await task.finish" in s and s.index("finally") < s.index("await task.finish")
    assert s.count("goto(") == 1
    for forbidden in ("fill(", "click(", "screenshot", "handOff", "setInputFiles"):
        assert forbidden not in s
