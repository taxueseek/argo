#!/usr/bin/env python3
"""tests/test_job_bridge_contract.py — 招聘管线与 argo search 的统一桥契约门禁。

锁五件事：
1. 意图识别：中英招聘查询命中；研究/元问题、"Steve Jobs"、裸"招聘"不误判；
2. 查询拆分：职位词与地区词拆开交给 job.search；
3. 统一交付头：engine=job / domain=job / outcome / truncated / funnel / limitations，
   截断由 -n 决定，后端错误进 errors 且 outcome=partial/error；
4. 复用：SearchCache 命中不再调 job.search；--no-cache 强制重查；
5. 入口统一：CLI 自动路由与 --intent job 走桥、显式 --engine 不被抢路由；
   MCP domain=job 输出同一契约；agent 裁剪保留岗位结构化字段。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import intent_router  # noqa: E402
import job  # noqa: E402
import job_bridge  # noqa: E402
import search_cli  # noqa: E402


def _row(i: int) -> dict:
    return {
        "title": f"岗位{i}", "url": f"https://www.zhipin.com/job/{i}.html",
        "snippet": "上海 | 某公司 | 20-30K | 本科", "location": "上海", "date": "2026-12-20",
        "trusted": True, "official": True, "platform": "BOSS直聘", "backend": "a",
        "hit_level": 1, "hit_reason": "标题命中", "stale": False,
        "fields": {"company": "某公司", "salary": "20-30K", "education": "本科"},
        "fingerprint": f"fp{i}", "sources": ["BOSS直聘"], "source_count": 1, "official_confirmed": True,
    }


def _fake_job_raw(*, results=None, total=None, errors=None, stats=None, backends=None) -> dict:
    rows = [_row(i) for i in range(4)] if results is None else results
    return {
        "query": "AI工程师 上海", "backends": backends or ["a", "b"],
        "backend_stats": stats or {
            "a": {"status": "ok", "elapsed_ms": 100, "raw_count": 3, "cost_tier": "free", "reason": ""},
            "b": {"status": "ok", "elapsed_ms": 120, "raw_count": 2, "cost_tier": "free", "reason": ""},
        },
        "route_context": {"overseas": False, "non_tech": False},
        "total": len(rows) if total is None else total,
        "dropped_url": 0, "dropped_region": 1, "dropped_edu": 0, "dropped_irrelevant": 0, "dropped_noise": 0,
        "strict": True, "fetch_stats": {"attempted": 0, "enriched": 0, "local_only": False},
        "errors": list(errors or []), "skipped": [], "results": rows,
    }


def _stub_payload() -> dict:
    return {
        "query": "AI工程师 上海 招聘", "engine": "job", "engines": ["a"], "engines_used": ["a"],
        "domain": "job", "count": 1, "total": 1, "outcome": "ok", "truncated": False,
        "status": "completed", "errors": [], "limitations": [], "mode": "auto", "depth": "fast",
        "results": [{"title": "AI工程师", "url": "https://www.zhipin.com/job/1.html",
                     "snippet": "上海 | 某公司 | 20-30K", "source": "BOSS直聘",
                     "fields": {"company": "某公司", "salary": "20-30K"},
                     "official_confirmed": True, "hit_level": 1}],
    }


# ── 1. 意图识别 ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("query", ["AI工程师 上海 招聘", "成都 会计 招聘", "AI Engineer jobs London", "Python 招聘",
                                   # 2026-12-31：职位名内嵌「数据/分析/系统/平台/软件」不得判为元问题
                                   "软件工程师 上海 招聘", "数据分析师 北京 招聘",
                                   "系统工程师 深圳 招聘", "平台工程师 杭州 招聘"])
def test_detect_job_intent_hits(query):
    hit, why = job_bridge.detect_job_intent(query)
    assert hit is True
    assert "招聘意图" in why


@pytest.mark.parametrize("query", ["招聘行业 市场规模 报告", "Steve Jobs 传记", "rust borrow checker",
                                   "如何写招聘文案", "招聘", "上海 招聘"])
def test_detect_job_intent_rejects(query):
    hit, why = job_bridge.detect_job_intent(query)
    assert hit is False
    assert why == ""


# ── 2. 查询拆分 ─────────────────────────────────────────────────────────

def test_split_query_role_and_city():
    assert job_bridge.split_query("AI工程师 上海 招聘") == ("AI工程师", "上海")
    assert job_bridge.split_query("成都 会计 招聘") == ("会计", "成都")
    assert job_bridge.split_query("AI Engineer jobs London") == ("AI Engineer", "London")
    assert job_bridge.split_query("Python 招聘") == ("Python", "")


# ── 3. 统一交付头 ───────────────────────────────────────────────────────

def test_payload_unified_header_and_truncation(monkeypatch):
    monkeypatch.setattr(job, "search", lambda *a, **k: _fake_job_raw(total=9))
    out = job_bridge.search("AI工程师 上海 招聘", n=3, limit=3, intent_reason="招聘意图：测试")
    assert out["engine"] == "job" and out["domain"] == "job"
    assert out["query"] == "AI工程师 上海 招聘"
    assert out["job_query"] == "AI工程师" and out["city"] == "上海"
    assert out["count"] == 3 and out["total"] == 9
    assert out["outcome"] == "ok" and out["truncated"] is True
    assert out["funnel"]["kept"] == 3
    assert any("截断" in x for x in out["limitations"])
    assert out["results"][0]["source"] == "BOSS直聘"
    assert out["results"][0]["published_at"] == "2026-12-20"
    assert out["route_reason"] == "招聘意图：测试"
    assert out["engines_used"] == ["a", "b"]


def test_payload_partial_when_backend_errors(monkeypatch):
    raw = _fake_job_raw(errors=["b: boom"], stats={
        "a": {"status": "ok", "elapsed_ms": 1, "raw_count": 3, "cost_tier": "free", "reason": ""},
        "b": {"status": "error", "elapsed_ms": 1, "raw_count": 0, "cost_tier": "free", "reason": "boom"},
    })
    monkeypatch.setattr(job, "search", lambda *a, **k: raw)
    out = job_bridge.search("AI工程师 上海 招聘", limit=None)
    assert out["outcome"] == "partial"
    assert out["errors"] == ["b: boom"]
    assert out["count"] == 4 and out["truncated"] is False


def test_payload_empty_and_error_outcomes(monkeypatch):
    monkeypatch.setattr(job, "search", lambda *a, **k: _fake_job_raw(results=[], total=0))
    out = job_bridge.search("AI工程师 上海 招聘", limit=None)
    assert out["outcome"] == "empty" and out["truncated"] is False and out["count"] == 0

    monkeypatch.setattr(job, "search", lambda *a, **k: _fake_job_raw(results=[], total=0, errors=["a: boom"]))
    out2 = job_bridge.search("AI工程师 上海 招聘", limit=None)
    assert out2["outcome"] == "error" and out2["status"] == "error"


# ── 4. 缓存复用 ─────────────────────────────────────────────────────────

def test_search_cache_reused_across_calls(monkeypatch, tmp_path):
    from cache import SearchCache
    cache = SearchCache(db_path=str(tmp_path / "c.db"))
    calls = {"n": 0}

    def fake(*_a, **_k):
        calls["n"] += 1
        return _fake_job_raw(total=6)

    monkeypatch.setattr(job, "search", fake)
    first = job_bridge.search("AI工程师 上海 招聘", n=3, limit=3, cache=cache)
    assert calls["n"] == 1 and first.get("cached") is not True
    second = job_bridge.search("AI工程师 上海 招聘", n=3, limit=3, cache=cache)
    assert calls["n"] == 1, "第二次应命中缓存，不得再调 job.search"
    assert second["cached"] is True
    assert second["count"] == 3 and second["total"] == 6 and second["truncated"] is True
    assert [r["url"] for r in second["results"]] == [r["url"] for r in first["results"]]


def test_skip_cache_forces_refetch(monkeypatch, tmp_path):
    from cache import SearchCache
    cache = SearchCache(db_path=str(tmp_path / "c2.db"))
    calls = {"n": 0}

    def fake(*_a, **_k):
        calls["n"] += 1
        return _fake_job_raw()

    monkeypatch.setattr(job, "search", fake)
    job_bridge.search("AI工程师 上海 招聘", limit=3, cache=cache)
    job_bridge.search("AI工程师 上海 招聘", limit=3, cache=cache, skip_cache=True)
    assert calls["n"] == 2


def test_cache_key_isolates_recall_n_and_local_only_20270102(monkeypatch, tmp_path):
    """n 与 local_only 进缓存键：先 n=2 再 n=6 不得命中只有 2 条的旧包。"""
    from cache import SearchCache

    cache = SearchCache(db_path=str(tmp_path / "c3.db"))
    calls = []

    def fake(*_a, **k):
        n = k.get("num", 2); calls.append((n, k.get("local_only")))
        return _fake_job_raw(results=[_row(i) for i in range(n)], total=n)

    monkeypatch.setattr(job, "search", fake)
    small = job_bridge.search("AI工程师 上海 招聘", n=2, limit=None, cache=cache, mode="fast", depth="fast")
    big = job_bridge.search("AI工程师 上海 招聘", n=6, limit=None, cache=cache, mode="fast", depth="fast")
    assert len(small["results"]) == 2 and len(big["results"]) == 6, (small["count"], big["count"])
    assert calls == [(2, False), (6, False)], calls
    job_bridge.search("AI工程师 上海 招聘", n=6, limit=None, cache=cache, mode="fast", depth="fast", local_only=True)
    assert len(calls) == 3 and calls[-1] == (6, True), "local_only 变了不得复用缓存"


def test_job_search_respects_read_only_effect_policy(monkeypatch):
    """ARGO_EFFECT_PRESET=read-only 时招聘后端的付费源（exa）必须被策略拒绝且不发起调用。"""
    from effect_policy import EffectDenied

    called = []
    monkeypatch.setenv("ARGO_EFFECT_PRESET", "read-only")
    monkeypatch.setattr(job, "_post", lambda *a, **k: called.append(a[0]) or {})
    with pytest.raises(EffectDenied):
        job.search("python", city="", num=3, engine="exa")
    assert called == [], f"策略拒绝前仍发起了付费请求: {called}"


# ── 5. 入口统一 ─────────────────────────────────────────────────────────

def test_intent_router_job_intent():
    res = intent_router.resolve_intent("job")
    assert res["engine"] == "job" and res["domain"] == "job"
    assert res["degraded"] is False
    over = intent_router.resolve_intent("job", engine="anysearch")
    assert over["overridden_by_engine"] is True
    assert any("--engine anysearch" in w for w in over["warnings"])


def test_cli_search_auto_routes_job_intent(monkeypatch, capsys):
    def _must_not_run(**_kw):
        raise AssertionError("招聘意图不应进入通用 super_search")

    monkeypatch.setattr(search_cli, "super_search", _must_not_run)
    monkeypatch.setattr(job_bridge, "search", lambda *a, **k: _stub_payload())
    monkeypatch.setattr(sys, "argv", ["search.py", "AI工程师 上海 招聘", "--json", "-n", "3", "--no-timing"])
    search_cli.main()
    out = json.loads(capsys.readouterr().out)
    assert out["engine"] == "job" and out["domain"] == "job"
    assert out["intent_resolution"]["intent"] == "job"
    assert out["intent_resolution"]["auto_routed"] is True
    assert "招聘意图" in out["intent_resolution"]["reason"]
    # agent 档裁剪后仍保留岗位结构化字段与 total
    assert out["results"][0]["fields"]["salary"] == "20-30K"
    assert out["results"][0]["official_confirmed"] is True
    assert out["total"] == 1


def test_cli_search_explicit_intent_job(monkeypatch, capsys):
    def _must_not_run(**_kw):
        raise AssertionError("显式 --intent job 不应进入通用 super_search")

    monkeypatch.setattr(search_cli, "super_search", _must_not_run)
    monkeypatch.setattr(job_bridge, "search", lambda *a, **k: _stub_payload())
    monkeypatch.setattr(sys, "argv", ["search.py", "Nurse jobs", "--intent", "job", "--json", "--no-timing"])
    search_cli.main()
    out = json.loads(capsys.readouterr().out)
    assert out["intent_resolution"]["intent"] == "job"
    assert "auto_routed" not in out["intent_resolution"]


def test_cli_explicit_engine_overrides_job_intent(monkeypatch, capsys):
    called = {}

    def fake_super(**kw):
        called["engine"] = kw.get("engine")
        return {"query": "AI工程师 招聘", "engine": "anysearch", "engines_used": ["anysearch"],
                "domain": "general", "count": 0, "status": "completed", "outcome": "empty",
                "truncated": False, "results": [], "errors": [], "limitations": []}

    def _job_must_not_run(*_a, **_k):
        raise AssertionError("显式 --engine 不得被招聘路由抢走")

    monkeypatch.setattr(search_cli, "super_search", fake_super)
    monkeypatch.setattr(job_bridge, "search", _job_must_not_run)
    monkeypatch.setattr(sys, "argv", ["search.py", "AI工程师 招聘", "--intent", "job", "--engine", "anysearch", "--json", "--no-timing"])
    search_cli.main()
    out = json.loads(capsys.readouterr().out)
    assert called["engine"] == "anysearch"
    assert any("anysearch" in w for w in out.get("warnings") or [])


def test_mcp_domain_job_returns_unified_contract(monkeypatch):
    from mcp_handlers import execute_tool

    monkeypatch.setattr(job_bridge, "search", lambda *a, **k: _stub_payload())
    res = execute_tool("argo_search", {"query": "AI工程师 上海 招聘", "domain": "job"})
    payload = json.loads(res["content"][0]["text"])
    assert payload["engine"] == "job" and payload["domain"] == "job"
    assert payload["outcome"] == "ok"
    assert payload["results"][0]["fields"]["company"] == "某公司"


def test_schema_declares_job_intent():
    from agent_output import build_search_schema

    schema = build_search_schema()
    assert "job" in schema["key_flags"]["--intent"]
    assert "fields" in schema["job_pipeline"]["result_fields"]
    assert "official_confirmed" in schema["job_pipeline"]["result_fields"]

