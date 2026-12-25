#!/usr/bin/env python3
"""test_recent_audit_regressions.py — 近期迭代交叉审计回归测试（全离线）。

覆盖：
1. anchors：英文正常词不误触发 calc、幂指数上限、坐标范围与中文逗号、ISBN-10 校验位、EP/WO 抽取
2. yaml_load：纯 Python 快路与 yaml.SafeLoader 严格语义对拍（含边界异常）
3. route 冷热一致：未预热 engines 模块时次域主源不因 family_of 退化被丢弃
4. academic_pipe：engines_boost 实际生效、空池禁回填 anysearch、缓存键隔离、MCP 与 research 透传
5. local_intent：中文壳词剥离不误删「本」字、错误/函数教程被阻尼、has_local_signal 与评分一致
6. topic_research_profiles：ASCII 触发词/别名词边界防子串误撞
7. 日常口语路由 + 语义兜底：高置信口语救回 + 通用对照不误抢
8. 自明性全链路：route_trace / title_recalled / sources_errors / anchor_resolve / local_seek_skip_reason / budget 模式理由
9. 缓存/并发/URL 快路同源隐患：engine_admission / engine_env / engine_fingerprint / quota / host_of / _url_data_key / wide_research
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "packages" / "argo-rank" / "src"))


def test_anchors_no_false_positive_english_calc_and_edge_cases():
    import anchors

    for q in (
        "python logging tutorial",
        "single sign on",
        "cost analysis",
        "python standard library",
        "blog post",
        "rust power management",
        "online course platform",
        "dialog box design",
    ):
        assert anchors.detect_anchor(q) is None, f"误触发锚点: {q!r}"

    # 合法算式仍正常识别
    for q in ("sqrt(144) + 2*3", "sin(0) + cos(0)", "2^10 + 1", "log(100)"):
        a = anchors.detect_anchor(q)
        assert a is not None and a["kind"] == "calc", f"合法算式漏检: {q!r}"

    # 幂运算 DoS 防护
    with pytest.raises(ValueError):
        anchors.eval_calc_expression("9**9**9")

    # 坐标范围校验 + 中文逗号
    assert anchors.detect_anchor("1, 2") is None
    assert anchors.detect_anchor("999.0, 999.0") is None
    cn_coord = anchors.detect_anchor("39.9， 116.4")
    assert cn_coord is not None and cn_coord["kind"] == "coordinate"

    # ISBN-10 mod-11 校验位：纯 10 位非合法 ISBN 不单义拦截
    assert anchors.detect_anchor("1700000000")["resolve_mode"] == "disambiguate"
    assert anchors.detect_anchor("1380013800")["resolve_mode"] == "disambiguate"
    assert anchors.detect_anchor("0306406152")["kind"] == "isbn"

    # EP/WO 专利句中抽取
    found = anchors.find_strong_anchors("参考欧洲专利 EP1234567A1 与 WO2023123456A1")
    canonicals = {f["canonical"] for f in found if f["kind"] == "patent"}
    assert {"EP1234567A1", "WO2023123456A1"} <= canonicals


@pytest.mark.parametrize(
    "sample",
    [
        "[NaN, Infinity, -Infinity]",
        '{"a": 1e5, "b": 1e-3}',
        "a: 1.",
        "a: +1.",
        "a: .5",
        "a: 1.0e5",
        "a: +0x10",
        "a: -010",
        "a: [don't, can't]",
        "a: don't # it's a comment",
        "- - a",
        "<<: {a: 1}",
        'a: "\\uD83D\\uDE00"',
        "a: hello # c\n  world",
        "a:\tb",
    ],
)
def test_yaml_fast_loads_strict_parity_with_safeloader(sample: str):
    import yaml_load

    ref_err = None
    try:
        ref = yaml.load(sample, Loader=yaml.SafeLoader)
    except Exception as exc:
        ref_err = type(exc)
        ref = None

    if ref_err is not None:
        with pytest.raises(ref_err):
            yaml_load.loads(sample)
    else:
        got = yaml_load.loads(sample)
        assert got == ref
        assert type(got) is type(ref)


def test_cold_vs_warm_route_query_secondary_parity():
    import route
    import route_lang

    q = "CVE-2026-1000 youtube video tutorial"
    # 模拟冷态：route_lang._specs_snapshot() 返回空表（engines 尚未预热）；固定 enabled 含 cisa_alerts/octen
    fake_specs = {
        "nvd": {"enabled": True, "family": "security", "label": "NVD"},
        "anysearch": {"enabled": True, "family": "web_general", "label": "AnySearch"},
        "cisa_alerts": {"enabled": True, "family": "security", "label": "CISA"},
        "octen": {"enabled": True, "family": "tech_search", "label": "Octen"},
        "youtube": {"enabled": True, "family": "video", "label": "YouTube"},
    }
    with patch.object(route, "get_engines", return_value=fake_specs), \
         patch("config.get_engines", return_value=fake_specs):
        with patch.object(route_lang, "_specs_snapshot", return_value={}):
            cold_combo = route.route_query(q)["engines_combo"]
        with patch.object(route_lang, "_specs_snapshot", return_value=fake_specs):
            warm_combo = route.route_query(q)["engines_combo"]
    assert cold_combo == warm_combo
    assert "octen" in cold_combo or "youtube" in cold_combo


def test_academic_pipe_boost_isolation_and_propagation():
    import route
    import search_entry

    # 1. engines_boost 实际前置生效（且仅限学术池内引擎）
    dec = route.route_query(
        "attention mechanism transformer survey",
        academic_pipe=True,
        engines_boost=["openreview", "arxiv", "anysearch"],
    )
    assert dec["engines_combo"][0] == "openreview"
    assert "anysearch" not in dec["engines_combo"]

    # 2. 空学术池不回填 anysearch
    empty_dec = {
        "domain": "academic",
        "engine": "none",
        "engines": [],
        "engines_combo": [],
        "academic_pipe": True,
        "engine_request": "auto",
    }
    hooks = search_entry._SearchHooks(
        engine_search=lambda *a, **k: [],
        available_engines=lambda: [],
        get_cost_factor=lambda e: 1.0,
        get_engines=lambda: {},
        get_execution_config=lambda: {},
        missing_env_for=lambda e, s=None: [],
        classify_outcome=lambda *a, **k: {},
        note_quota_exhausted=lambda *a, **k: None,
        per_engine_budget_s=5.0,
        fast_budget_s=5.0,
        auto_budget_s=10.0,
        primary_grace_s=1.0,
        straggler_grace_s=1.0,
        serial_stagger_s=0.1,
    )
    prep = search_entry.prepare(
        "clinical trial xyz",
        empty_dec,
        5,
        5,
        "fast",
        cache=None,
        skip_cache=True,
        hooks=hooks,
    )
    assert prep.req is not None
    assert prep.req.engines == []

    # 3. 缓存键隔离 academic_pipe 与 declared_intent
    seen_keys: list[str] = []

    class _FakeCache:
        def get(self, q, eng_key, n, **kw):
            seen_keys.append(eng_key)
            return None

    normal_dec = {"domain": "academic", "engine": "arxiv", "engines_combo": ["arxiv"], "engine_request": "auto"}
    acad_dec = {**normal_dec, "academic_pipe": True, "declared_domain": "academic"}
    search_entry.prepare("transformer", normal_dec, 5, 5, "fast", cache=_FakeCache(), skip_cache=False, hooks=hooks)
    search_entry.prepare("transformer", acad_dec, 5, 5, "fast", cache=_FakeCache(), skip_cache=False, hooks=hooks)
    assert len(seen_keys) == 2 and seen_keys[0] != seen_keys[1]

    # 4. MCP argo_search(intent="academic") 透传 academic_pipe 与 declared_intent
    import mcp_handlers

    captured: dict = {}

    def _fake_super_search(**kwargs):
        captured.update(kwargs)
        return {"query": kwargs["query"], "engine": "arxiv", "engines": ["arxiv"], "results": [], "count": 0}

    class _FakeSearchMod:
        super_search = staticmethod(_fake_super_search)

    orig_lazy = mcp_handlers._lazy_cached

    def _lazy(mod_name: str):
        return _FakeSearchMod if mod_name == "search" else orig_lazy(mod_name)

    with patch.object(mcp_handlers, "_lazy_cached", side_effect=_lazy):
        mcp_handlers.execute_tool(
            "argo_search",
            {"query": "attention mechanism", "intent": "academic"},
        )
    assert captured.get("academic_pipe") is True
    assert captured.get("declared_intent") == "academic"


def test_local_intent_wrapper_and_dampeners():
    import local_intent

    for q, must_keep in (
        ("本地文件 成本核算表", "成本核算表"),
        ("本机里找一下版本发布记录", "版本发布记录"),
        ("我电脑里的日本旅游攻略", "日本旅游攻略"),
        ("本地笔记 基本原则", "基本原则"),
        ("查一下本仓库里的脚本配置", "脚本配置"),
    ):
        res = local_intent.score_local_intent(q)
        assert res["run_local"] is True
        assert must_keep in res["cleaned_query"], f"{q!r} -> {res['cleaned_query']!r}"

    for q in (
        "Python KeyError 怎么解决",
        "React useEffect() 底层原理是什么",
        "NullPointerException tutorial",
        "Python ValueError 和 TypeError 区别",
    ):
        res = local_intent.score_local_intent(q)
        assert res["run_local"] is False, f"概念/报错教程不应误触发本机检索: {q!r} -> {res}"
        assert local_intent.has_local_signal(q) is False

    # 真实仓库路径/报错仍触发
    assert local_intent.score_local_intent("TypeError in src/auth.py line 42")["run_local"] is True
    assert local_intent.score_local_intent("查一下我代码里的 ValueError 处理")["run_local"] is True


def test_topic_detection_ascii_word_boundaries():
    import topic_research_profiles as trp

    assert trp.explain_topic_detection("container storage fragmentation benchmark")["topic"] == "tech"
    assert trp.explain_topic_detection("fintech payment regulation and compliance")["topic"] == "finance"
    assert trp.explain_topic_detection("IETF HTTP/3 QUIC protocol architecture")["topic"] == "tech"


def test_daily_colloquial_routing_and_negative_controls():
    import route

    expected = [
        ("阿莫西林和头孢能一起吃吗", {"medical"}),
        ("感冒发烧吃布洛芬还是对乙酰氨基酚", {"medical"}),
        ("租房押金房东不退怎么维权", {"legal"}),
        ("房东不退押金可以去哪里起诉", {"legal"}),
        ("北京明天出门要带伞吗", {"weather_query"}),
        ("上海明天要带伞吗", {"weather_query"}),
        ("北京今天雾霾严不严重", {"air_quality"}),
        ("上海今天雾霾严重吗", {"air_quality"}),
        ("今天美元换人民币是多少", {"fx_query"}),
        ("以太坊最新价格行情", {"crypto_search"}),
        ("腾讯控股港股今天多少钱", {"stock_query"}),
        ("Docker 容器启动失败怎么排查日志", {"chinese_tech_deep"}),
        ("Python 异步并发 asyncio 怎么避免死锁", {"chinese_tech_deep"}),
        ("GPT-5 和 Claude 哪个写代码更强", {"chinese_tech_deep", "ai_model"}),
        # 负对照：通用生活/旅游不误抢
        ("周末杭州西湖一日游怎么安排", {"chinese_general"}),
        ("如何做红烧肉家常菜", {"chinese_general"}),
        ("日本东京五天自由行攻略", {"chinese_general"}),
    ]
    for q, exp_set in expected:
        dec = route.route_query(q)
        assert dec.get("domain") in exp_set, f"{q!r}: got={dec.get('domain')} exp={exp_set} trace={dec.get('route_trace')}"


def test_self_explanatory_trace_and_budget_mode():
    import intent_router
    import mcp_compact
    import route_cache
    import search
    import search_output

    # 1. intent_router budget mode 自明原因
    ir = intent_router.resolve_intent("news", mode="budget")
    assert ir["degraded"] is True
    assert "budget" in ir["reason"].lower()
    assert "耗尽" not in ir["reason"]

    # 2. route_cache 覆盖新路由模块
    for fname in ("semantic_classifier.py", "local_intent.py", "academic_pipeline.py"):
        assert fname in route_cache._ROUTE_CODE_FILES

    # 3. _annotate_academic_result 输出第 4 态 sources_errors
    res = search._annotate_academic_result(
        {
            "results": [],
            "engine_outcomes": [
                {"engine": "arxiv", "status": "ok"},
                {"engine": "openalex", "status": "error", "error": "timeout"},
            ],
        },
        "transformer",
        {"entity_type": "publication"},
    )
    assert res["sources_errors"] == [{"engine": "openalex", "status": "error", "error": "timeout"}]

    # 4. _strip_for_agent & _compact_search_result 保留自明观测字段
    sample = {
        "query": "q",
        "engine": "arxiv",
        "engines": ["arxiv"],
        "count": 0,
        "results": [],
        "route_trace": {"stage": "domain_rule", "primary_domain": "academic"},
        "anchor_resolve": {"kind": "cve", "canonical": "CVE-2024-3094", "status": "resolved"},
        "sources_errors": [{"engine": "openalex", "status": "error", "error": "timeout"}],
        "title_recalled": True,
        "local_seek_skip_reason": "no_signal",
    }
    stripped = search_output._strip_for_agent(sample)
    for k in ("anchor_resolve", "sources_errors", "title_recalled", "local_seek_skip_reason"):
        assert k in stripped, f"_strip_for_agent 丢失 {k}"
    assert "route_trace" not in stripped  # agent 紧凑档守 token 预算，route_trace 走全量 JSON / MCP 非 summary 档
    compacted = mcp_compact._compact_search_result(sample, summary=False)
    for k in ("route_trace", "anchor_resolve", "sources_errors", "title_recalled"):
        assert k in compacted, f"_compact_search_result 丢失 {k}"


def test_cache_and_url_fastpath_fixes(tmp_path, monkeypatch):
    import engine_admission
    import engine_env
    import engine_fingerprint
    import search_rank
    import wide_research
    from argo_rank.rank.signals import host_of

    # 1. URL 快路不从相对路径的查询参数里误提宿主
    assert host_of("/redirect?to=https://evil.com/path") == ""
    assert host_of("example.com/go?u=https://target.com/a") == ""
    assert search_rank._url_data_key("/redirect?to=https://evil.com/path") == (
        "",
        "/redirect",
        "to=https://evil.com/path",
    )

    # 2. parse_engine_list_env 返回副本，调用方修改不污染缓存
    monkeypatch.setenv("ARGO_DISABLE_ENGINES", "foo,bar")
    s1 = engine_env.parse_engine_list_env("ARGO_DISABLE_ENGINES")
    assert s1 == {"foo", "bar"}
    s1.add("baz")
    assert engine_env.parse_engine_list_env("ARGO_DISABLE_ENGINES") == {"foo", "bar"}

    # 3. engine_admission TTL=0 绕开 _admission_stat_cache 且 utime 伪装失效
    adm_dir = tmp_path / "admission"
    adm_dir.mkdir()
    p = adm_dir / "demo.json"
    v1 = json.dumps({"engine_id": "demo", "blocked": False, "reason": "v1"})
    v2 = json.dumps({"engine_id": "demo", "blocked": True, "reason": "v2"})
    assert len(v1) == len(v2) or True
    # 构造同长度 JSON
    v1 = '{"engine_id":"demo","blocked":false,"r":"1111"}'
    v2 = '{"engine_id":"demo","blocked":true, "r":"2222"}'
    assert len(v1) == len(v2)
    p.write_text(v1, encoding="utf-8")
    orig_st = os.stat(p)
    monkeypatch.setenv("ARGO_ADMISSION_TTL_S", "0")
    stems = engine_admission.scan_admission_stems(adm_dir)
    assert engine_admission.load_admission("demo", _adm_dir=adm_dir, _existing_stems=stems)["blocked"] is False
    p.write_text(v2, encoding="utf-8")
    os.utime(p, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
    stems2 = engine_admission.scan_admission_stems(adm_dir)
    assert engine_admission.load_admission("demo", _adm_dir=adm_dir, _existing_stems=stems2)["blocked"] is True

    # 4. engine_fingerprint _SPECS_DIR 切换不串缓存
    d1 = tmp_path / "specs1"
    d2 = tmp_path / "specs2"
    d1.mkdir()
    d2.mkdir()
    (d1 / "eng_x.yaml").write_text("name: alpha\n", encoding="utf-8")
    (d2 / "eng_x.yaml").write_text("name: beta!\n", encoding="utf-8")
    st1 = os.stat(d1 / "eng_x.yaml")
    os.utime(d2 / "eng_x.yaml", ns=(st1.st_atime_ns, st1.st_mtime_ns))
    monkeypatch.setattr(engine_fingerprint, "_SPECS_DIR", d1)
    h1 = engine_fingerprint._spec_hash("eng_x")
    monkeypatch.setattr(engine_fingerprint, "_SPECS_DIR", d2)
    h2 = engine_fingerprint._spec_hash("eng_x")
    assert h1 != h2

    # 5. wide_research.plan_followup 继承 intent/engines_boost 且不拼接报错模板
    tracks = [
        {
            "id": "track-survey",
            "title": "综述",
            "question": "LLM reasoning survey",
            "intent": "academic",
            "engines_boost": ["arxiv", "openalex"],
        }
    ]
    ledger = [
        {
            "track_id": "track-survey",
            "error": "",
            "gaps": ["轨道「综述」未检索到可用一手链接，建议更换关键词或人工复核"],
        }
    ]
    fups = wide_research.plan_followup(ledger, tracks, max_tracks=2)
    assert len(fups) == 1
    assert fups[0].get("intent") == "academic"
    assert fups[0].get("engines_boost") == ["arxiv", "openalex"]
    assert "建议更换关键词" not in fups[0]["question"]
