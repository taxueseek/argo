#!/usr/bin/env python3
"""tests/test_route_accuracy_upgrade.py — 路由准确性与自明性全场景回归门（离线确定性）。

覆盖六大场景：
  1. 锚点索引零漏检（全量 1400+ 锚点与暴力子串扫描逐一对拍，杜绝贪心截断遮蔽）
  2. match_domains 严格去重 + 意图门先于主域顺位（杜绝重复域浪费槽位与低优抢主）
  3. 日常搜索对抗集（模型/基金/期货/包版本/热点新闻/视频/FRED/GitHub trending/geo 守卫）
  4. 本地搜索双语意图识别 + 自然语言壳词剥离 + 本地检索精准命中
  5. 深度研究专题识别（含 industry）+ 非对比连词保护 + 子查询意图透传
  6. 广泛研究预设自动推断 + 轨道路由提示透传 + route_trace 自明契约
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import local_intent  # noqa: E402
import local_seek  # noqa: E402
import query_understanding as qu  # noqa: E402
import research  # noqa: E402
import research_expand  # noqa: E402
import route  # noqa: E402
import route_domains as rd  # noqa: E402
import topic_research_profiles as trp  # noqa: E402
import wide_research  # noqa: E402
import wide_research_presets as wrp  # noqa: E402
from config import get_domains  # noqa: E402


# ── 1. 锚点索引零漏检 + match_domains 去重与顺位 ────────────────────────────────


def test_anchor_index_has_zero_shadowing_false_negatives():
    """全量锚点扫描不得因贪心最长匹配或跳步遮蔽真子串锚点对应的其他域。"""
    doms = get_domains()
    compiled = rd._get_compiled_domains(doms)
    a2d = rd._anchor_to_domains
    unconstrained = rd._unconstrained_domains
    assert len(a2d) >= 500

    shadowed = []
    for long_a in a2d:
        cands = rd._get_candidate_domain_indices(long_a)
        assert cands is not None
        true_doms = set(unconstrained)
        for a, ds in a2d.items():
            if a in long_a:
                true_doms.update(ds)
        missed = true_doms - cands
        if missed:
            shadowed.append((long_a, [compiled[i]["name"] for i in sorted(missed)]))
    assert shadowed == [], f"锚点索引存在子串遮蔽漏检（前 10 条）：{shadowed[:10]}"


def test_match_domains_never_returns_duplicates():
    """多域命中时主域与次域不得重复，每个槽位都是独立候选域。"""
    doms = get_domains()
    queries = [
        "深度学习论文",
        "人工智能行业报告",
        "大模型论文综述",
        "苹果股价最新行情",
        "Transformer 论文",
        "比特币价格走势",
        "Python asyncio 源码",
        "github copilot 评测",
        "CVE-2024-3094 漏洞分析",
        "茅台财报 2025",
        "苹果 10-K SEC",
        "小红书 露营 舆情",
        "reddit best rust web framework",
    ]
    for q in queries:
        hits = rd.match_domains(q, doms, max_n=3)
        names = [h["name"] for h in hits]
        assert len(names) == len(set(names)), f"{q!r} 返回了重复域: {names}"


def test_inline_unless_macro_expands_cleanly():
    """内联 `@macro` 与列表 `@macro` 均正确展开，不会退化为字面量匹配。"""
    _, unless = rd._split_pattern_entry({
        "match": "(?i)模型.{0,10}定价",
        "unless": "(?i)(综述|论文)|@compare_or_award",
    })
    assert unless is not None
    assert "@compare_or_award" not in unless
    assert "对比" in unless


# ── 2. 日常搜索对抗集 + 地域误触守卫 ───────────────────────────────────────────


@pytest.mark.parametrize("query,expected_domains,expected_primary", [
    ("OpenAI o3 定价 上下文窗口", {"ai_model"}, None),
    ("Claude 3.5 Sonnet 价格 token", {"ai_model"}, None),
    ("易方达蓝筹精选 基金 净值", {"fund_query"}, None),
    ("黄金 期货 价格 行情", {"futures_market"}, None),
    ("PyPI pydantic latest version", {"package_intel", "package_search"}, None),
    ("npm axios latest version", {"package_intel", "package_search"}, None),
    ("GitHub trending rust projects", {"code_search"}, None),
    ("今天有什么热点新闻", {"news_realtime", "hot_trending"}, None),
    ("bilibili python 入门教程", {"video"}, None),
    ("美国 CPI 通胀 2025 FRED", {"macro_data"}, "fred"),
    ("小红书 杭州 旅游 攻略", {"chinese_general"}, None),
    ("小红书 大家对 iPhone 17 的评价", {"social"}, None),
    ("推特上大家对 Gemini 的讨论", {"social"}, "fxtwitter"),
    ("reddit local llama recommendations", {"social"}, "reddit"),
    ("CVE-2025-12345 vulnerability", {"security_search"}, None),
    ("climate change dataset csv download", {"dataset_search"}, None),
])
def test_daily_search_adversarial_routing(query, expected_domains, expected_primary):
    dec = route.route_query(query, mode="auto", depth="fast")
    assert dec.get("domain") in expected_domains, (
        f"{query!r}: got domain={dec.get('domain')!r}, want one of {expected_domains}, combo={dec.get('engines_combo')}"
    )
    if expected_primary is not None:
        assert dec.get("engine") == expected_primary, (
            f"{query!r}: got primary={dec.get('engine')!r}, want {expected_primary!r}"
        )


@pytest.mark.parametrize("query", [
    "本地搜索 argo 路由代码",
    "查找我的本地笔记 投资复盘",
    "本地部署 DeepSeek 模型",
    "本地文件检索",
    "本地代码库报错",
    "本地缓存清理",
    "本地运行 llama.cpp",
    "本地数据库迁移",
])
def test_local_computing_queries_do_not_trigger_geo(query):
    """「本地文件/本地代码/本地部署」等计算语义不得触发地理地图源 local_openstreetmap。"""
    assert qu.parse_geo(query) is None, f"{query!r} 误触发 geo: {qu.parse_geo(query)}"
    dec = route.route_query(query, mode="auto", depth="fast")
    assert "local_openstreetmap" not in (dec.get("engines_combo") or []), (
        f"{query!r} 路由组合被 local_openstreetmap 污染: {dec.get('engines_combo')}"
    )


def test_real_geo_queries_still_trigger_geo():
    """真实地理位置查询仍正常识别地域意图。"""
    for q in ("附近的咖啡店", "同城配送", "北京故宫 坐标", "长江发源地"):
        assert qu.parse_geo(q) is not None, f"真实地理查询 {q!r} 未命中 geo"


# ── 3. 本地搜索：双语意图 + 壳词剥离 + 端到端精准命中 ───────────────────────────


@pytest.mark.parametrize("query,expected", [
    ("find route_query in this repo", True),
    ("search local files for routing", True),
    ("my local notes about investment", True),
    ("where is class SemanticRouter defined", True),
    ("check my workspace for TODO", True),
    ("in this codebase where is cache handled", True),
    ("grep for def match_domains", True),
    ("查看本地文档里的会议纪要", True),
    ("我电脑里的年度总结在哪", True),
    ("搜一下本地的 markdown 笔记", True),
    ("当前项目的路由逻辑怎么写的", True),
    ("帮我查本地代码里的超时配置", True),
    ("search my notes for docker compose", True),
    ("local repo tests failing", True),
    ("where is handle_request implemented in this project", True),
    ("Python class inheritance tutorial", False),
    ("what is a function in javascript", False),
    ("北京今天天气怎么样", False),
    ("贵州茅台最新股价", False),
    ("React useEffect best practices", False),
    ("local restaurant near Tokyo Station", False),
    ("local news Shanghai today", False),
    ("local weather forecast", False),
    ("how to use local storage in browser", False),
    ("Python def syntax explanation", False),
])
def test_local_intent_bilingual_precision_and_recall(query, expected):
    got = local_seek.resolve_include_local(None, "auto", query, None)
    assert got is expected, f"{query!r}: got={got}, want={expected}"


@pytest.mark.parametrize("raw,expected", [
    ("where is route_query defined in this repo", "route_query"),
    ("where is class SemanticRouter defined", "SemanticRouter"),
    ("search my local notes for docker compose", "docker compose"),
    ("check my workspace for TODO", "TODO"),
    ("grep for def match_domains", "match_domains"),
    ("帮我查本地代码里的超时配置", "超时配置"),
    ("查看本地文档里的会议纪要", "会议纪要"),
    ("我电脑里的年度总结在哪", "年度总结"),
    ("当前项目的路由逻辑怎么写的", "路由逻辑"),
    ("~/projects/app/notes.md", "~/projects/app/notes.md"),
])
def test_extract_local_search_query_strips_wrappers(raw, expected):
    assert local_intent.extract_local_search_query(raw) == expected


def test_local_seek_end_to_end_cleaned_query_hits_definition():
    """真实本机检索：自然语言问题经壳词剥离后应直接命中 route.py 并在账目中可见。"""
    local_seek._LOCAL_SEEK_CACHE.clear()
    hits = local_seek._run_local_seek(
        "where is route_query defined in this repo",
        max_n=3,
        search_dir=str(SCRIPTS),
        warn=False,
        echo=False,
    )
    assert hits, "未命中任何本机代码文件"
    assert any("route.py" in str(h.get("url") or "") for h in hits), (
        f"剥离壳词后应命中 route.py，实际命中: {[h.get('url') for h in hits]}"
    )
    assert local_seek.local_seek_last_query() == "route_query"


# ── 4. 深度研究：专题识别 + 扩词准确性 + 意图透传 ─────────────────────────────


@pytest.mark.parametrize("query,expected_topics", [
    ("DeepSeek R1 vs OpenAI o3 推理能力深度对比", {"ai"}),
    ("2026年人形机器人产业链市场规模与竞争格局深度研究", {"industry"}),
    ("Transformer 长上下文注意力机制最新论文综述", {"academic"}),
    ("贵州茅台 2025 财报点评与估值分析", {"finance"}),
    ("Cursor vs Windsurf 开发者口碑与吐槽", {"social"}),
    ("Rust async runtime tokio vs smol benchmark", {"tech"}),
    ("PostgreSQL vs MySQL 16 事务隔离级别实现原理", {"tech"}),
    ("新冠疫苗 mRNA 最新临床试验荟萃分析", {"academic"}),
    ("美联储降息周期对黄金和美债的影响", {"investment", "finance"}),
    ("A股高股息策略回测与红利ETF配置", {"investment"}),
])
def test_deep_research_topic_detection_and_explain(query, expected_topics):
    info = trp.explain_topic_detection(query)
    assert info["topic"] in expected_topics, f"{query!r}: got={info}, want={expected_topics}"
    assert info["matched_triggers"], f"{query!r} 应返回命中触发词以保持自明性"
    assert info["reason"]


def test_research_expand_does_not_shatter_conjunction_topics():
    """非对比语境的「与/和」不得拆成无主语碎片（如「竞争格局深度研究」「美债的影响」）。"""
    q1 = "2026年人形机器人产业链市场规模与竞争格局深度研究"
    subs1 = research_expand.expand_query(q1, num_sub=4)
    assert all(s["strategy"] != "split_compare" for s in subs1), f"非对比查询被误拆: {subs1}"
    assert any(s["strategy"] == "industry" for s in subs1), f"行研查询应补 industry 扩词: {subs1}"

    q2 = "美联储降息周期对黄金和美债的影响"
    subs2 = research_expand.expand_query(q2, num_sub=4)
    assert all(s["strategy"] != "split_compare" for s in subs2), f"非对比查询被误拆: {subs2}"
    assert any(s["strategy"] == "finance" for s in subs2)


def test_research_collect_sources_forwards_social_intent_and_route_reason():
    calls = []

    def fake_super_search(query, **kw):
        calls.append(kw)
        return {
            "results": [{"title": "t", "url": "https://example.com/1", "snippet": "s", "source": "zhihu"}],
            "engines_used": ["zhihu"],
            "elapsed_ms": 1,
            "cached": False,
            "domain": "social",
            "route_reason": "命中域 [social] → 知乎",
        }

    prof = trp.get_profile("social")
    with patch("research.super_search", side_effect=fake_super_search):
        coll = research.collect_sources(
            [{"query": "Cursor 口碑 吐槽", "intent": "舆情", "strategy": "profile_social"}],
            profile=prof,
        )
    assert calls and calls[0].get("declared_intent") == "social"
    assert coll["sub_results"][0]["declared_intent"] == "social"
    assert coll["sub_results"][0]["route_reason"] == "命中域 [social] → 知乎"


# ── 5. 广泛研究：预设自动推断 + 轨道路由提示透传 ─────────────────────────────


@pytest.mark.parametrize("query,expected_preset", [
    ("2026年人形机器人产业链市场规模与竞争格局", "industry"),
    ("低空经济 eVTOL 商业化与产业链上下游分析", "industry"),
    ("Transformer 长上下文注意力机制综述与复现争议", "academic"),
    ("mRNA 疫苗临床试验荟萃分析与局限", "academic"),
    ("PostgreSQL vs MySQL 架构原理与性能基准对比", "tech"),
    ("Rust tokio vs smol 异步运行时生产实践与局限", "tech"),
    ("2026年全球能源转型政策对比", "general"),
    ("日本老龄化社会应对措施与争议", "general"),
])
def test_wide_research_preset_auto_detection(query, expected_preset):
    info = wrp.explain_preset_detection(query)
    assert info["preset"] == expected_preset, f"{query!r}: got={info}, want={expected_preset!r}"
    assert wrp.detect_preset(query) == expected_preset
    assert info["reason"]


def test_wide_research_run_auto_preset_and_forwards_track_routing():
    calls = []
    topic_words = ["flashattention tiling", "longcontext rope scaling", "mixture sparsity gating", "quantization awq kernels"]

    def fake_super_search(**kw):
        calls.append(kw)
        return {
            "results": [
                {"title": f"Paper {len(calls)} topic {topic_words[(len(calls) - 1) % 4]}", "url": f"https://arxiv.org/abs/2601.{len(calls):05d}", "snippet": f"Novel finding on {topic_words[(len(calls) - 1) % 4]} measured in experiments {len(calls)}", "source": "arxiv", "score": 0.85},
            ],
            "engines_used": ["arxiv", "openalex"],
            "domain": "academic",
            "route_reason": "学术专用管线 → arXiv",
        }

    with patch("search.super_search", side_effect=fake_super_search):
        out = wide_research.run_wide_research(
            "Transformer 长上下文注意力机制综述与复现争议",
            preset="",
            followup=False,
            use_cache=False,
        )
    assert out["preset"] == "academic"
    assert out["routing"]["preset"] == "academic"
    assert out["routing"]["preset_auto_detected"] is True
    assert out["routing"]["preset_signals"]
    assert len(calls) == 4
    assert all(c.get("declared_intent") == "academic" for c in calls)
    assert all(c.get("academic_pipe") is True for c in calls)
    assert all(c.get("engines_boost") for c in calls)
    assert len(out["routing"]["track_routes"]) == 4


def test_wide_research_respects_explicit_general_preset():
    def fake_super_search(**kw):
        return {
            "results": [{"title": "Doc", "url": "https://example.org/doc", "snippet": "body", "source": "anysearch", "score": 0.7}],
            "engines_used": ["anysearch"],
            "domain": "chinese_general",
            "route_reason": "命中域 [chinese_general]",
        }

    with patch("search.super_search", side_effect=fake_super_search):
        out = wide_research.run_wide_research(
            "Transformer 长上下文注意力机制综述与复现争议",
            preset="general",
            followup=False,
            use_cache=False,
        )
    assert out["preset"] == "general"
    assert out["routing"]["preset_auto_detected"] is False


# ── 6. 自明性契约：route_trace 全分支一致输出 ─────────────────────────────────


def test_route_trace_self_evidence_across_branches():
    d_dom = route.route_query("where is route_query defined in this repo", mode="auto", depth="fast")
    t_dom = d_dom.get("route_trace")
    assert isinstance(t_dom, dict)
    assert t_dom["stage"] == "domain_rule"
    assert t_dom["primary_domain"] == d_dom["domain"]
    assert len(t_dom["candidate_domains"]) == len(set(t_dom["candidate_domains"]))
    assert t_dom["local_intent"]["run_local"] is True
    assert t_dom["local_intent"]["cleaned_query"] == "route_query"

    d_exp = route.route_query("hello world", engine_override="anysearch")
    assert d_exp["route_trace"]["stage"] == "explicit"

    d_acad = route.route_query("attention is all you need", academic_pipe=True)
    assert d_acad["route_trace"]["stage"] == "academic_pipe"

    d_fb = route.route_query("zzz qqx unrelated tokens 2026")
    assert d_fb["route_trace"]["stage"] in ("tfidf", "fallback")
    assert d_fb["route_trace"]["local_intent"]["run_local"] is False


# ── 7. 语义原型分类器与多特征本地评分器直测（第二轮架构升级）─────────────────────


def test_semantic_classifier_margin_gate_and_self_evidence():
    import semantic_classifier as sc

    # 口语化医学/法律查询无精确正则命中时，语义兜底可给出高置信归因与贡献词
    med = sc.classify_daily_domain("发烧吃退烧药和抗生素可以一起服用吗")
    assert med["passed_gate"] is True
    assert med["label"] == "medical"
    assert len(med["matched_terms"]) >= 2
    assert med["margin"] > 0

    law = sc.classify_daily_domain("公司无故辞退员工怎么申请劳动仲裁索赔")
    assert law["passed_gate"] is True
    assert law["label"] == "legal"
    assert len(law["matched_terms"]) >= 2

    # 通用/乱码查询必须被阈值与边际门拦截，不得强行归入垂直域
    gen = sc.classify_daily_domain("完全无关的随机字符串 xyzabc123")
    assert gen["passed_gate"] is False
    assert gen["label"] is None


def test_package_intel_semantic_rescue_requires_package_context():
    """产品发布事件不是包情报；包名/registry/版本历史等强信号不得回退。"""
    import semantic_classifier as sc

    ambiguous = [
        "DeepSeek V4 发布时间",
        "OpenAI 最新发布时间",
        "某软件最新发布时间",
        "Kubernetes 1.35 release notes",
        "python 3.13 release notes",
        "DeepSeek V4 发布日期",
        "软件发布日期",
    ]
    for query in ambiguous:
        result = sc.classify_daily_domain(query)
        assert result["label"] != "package_intel", (query, result)
        decision = route.route_query(query, mode="fast", depth="fast")
        assert decision.get("domain") != "package_intel", (query, decision.get("reason"))

    package_queries = [
        "pydantic 最新版本",
        "npm axios latest version",
        "PyPI pydantic latest version",
        "Cargo serde 版本历史",
        "pydantic 版本发布时间",
        "axios latest version release date",
        "npm axios 发布时间",
    ]
    for query in package_queries:
        result = sc.classify_daily_domain(query)
        assert result["label"] == "package_intel", (query, result)
        decision = route.route_query(query, mode="fast", depth="fast")
        assert decision.get("domain") == "package_intel", (query, decision.get("reason"))


def test_route_semantic_rescue_respects_domain_vetoes():
    """被域规则 unless/intent_required 显式否决的域不得被语义兜底复活。"""
    dec = route.route_query("空气净化器 怎么选", mode="auto", depth="fast")
    assert dec.get("domain") == "chinese_general"

    dec2 = route.route_query("Claude 4 和 GPT-5 哪个写代码更强", mode="auto", depth="fast")
    assert dec2.get("domain") != "academic"

    dec3 = route.route_query("Diffusion model CFG guidance paper", mode="auto", depth="fast")
    assert dec3.get("domain") == "academic"

    # ASCII 边界防线：IETF 不得被 stock_query 的 ETF 子串误吸
    dec4 = route.route_query("HTTP 429 Retry-After IETF spec", mode="auto", depth="fast")
    assert dec4.get("domain") != "stock_query"


def test_local_intent_multi_feature_personal_and_concept_dampener():
    # 第一人称近期产物 / 本地目录应稳定触发
    for q in (
        "我刚才改的那个脚本在哪",
        "盘一下桌面和下载目录里的 PDF",
        "repo 里的测试为什么挂了",
        "how is retry_count configured in our service",
        "which file handles auth middleware here",
    ):
        res = local_intent.score_local_intent(q)
        assert res["run_local"] is True, f"{q!r} 应触发本机搜索: {res}"
        assert res["score"] >= 2.5

    # 编程语言概念/系统教学/本地生活强负例不得误触发
    for q in (
        "Python 的 import 机制底层是怎么实现的",
        "本地人去成都都吃什么苍蝇馆子",
        "本地生活赛道美团和抖音谁赢了",
        "GitHub 上怎么建一个新 repository",
    ):
        res = local_intent.score_local_intent(q)
        assert res["run_local"] is False, f"{q!r} 不应误触发本机搜索: {res}"


def test_deep_and_wide_semantic_fallback_with_general_defense():
    # 无字面触发词的真实专题与预设也能由语义层识别，同时公共政策保持 general
    t1 = trp.explain_topic_detection("固态电池装车与上下游供应链国产化良率瓶颈")
    assert t1["topic"] == "industry"
    assert t1["method"] in ("trigger", "semantic")

    w_ind = wrp.explain_preset_detection("新能源汽车出海关税壁垒与海外产能布局")
    assert w_ind["preset"] == "industry"

    w_gen = wrp.explain_preset_detection("欧洲四天工作制试点国家的真实效果与反对声音")
    assert w_gen["preset"] == "general"


def test_foreign_weather_lead_engine_20261224():
    """外语天气领队对齐（2026-12-24）：俄/阿拉伯/韩语查询 combo 首位须为 open_meteo。

    此前域触发词已认 погода/الطقس/날씨，但领队规则名单未跟，combo[0] 是中文源
    byted/weather_cn。中文天气保持既有顺序不受影响。
    """
    import route as route_mod

    for q in ("погода в Москве", "الطقس في القاهرة", "서울 날씨"):
        r = route_mod.route_query(q)
        assert r is not None and r.get("domain") == "weather_query", (q, r)
        assert r["engines_combo"] and r["engines_combo"][0] == "open_meteo", (q, r["engines_combo"])
    r_zh = route_mod.route_query("北京今天天气怎么样")
    assert r_zh is not None and r_zh["engines_combo"][0] == "open_meteo"


def test_japanese_weather_lead_engine_20261224():
    """日语天气领队（2026-12-24 二次收口）：日语查询同样须由 open_meteo 领队。

    上一版把韩文 Hangul 移出 CJK 判据，但日语天气（「東京の天気は？」「天気 大阪」）
    几乎都含汉字，仍被 _has_cjk 挡住、combo[0] 是中文源 byted——与韩语被挡同根。
    判据改为「是不是中文」（lang_detect primary_lang == zh），中文天气不受影响。
    """
    import route as route_mod

    for q in ("東京の天気は？", "天気 大阪", "きょうの天気"):
        r = route_mod.route_query(q)
        assert r is not None and r.get("domain") == "weather_query", (q, r)
        assert r["engines_combo"] and r["engines_combo"][0] == "open_meteo", (q, r["engines_combo"])
    # 中文天气保持既有组合顺序（open_meteo 在中文路由本就前置，本规则不动中文）：
    # 用声明的 byted 领队组合验证规则不会把中文查询误判成外语。
    from route_policy import apply_domain_combo_rules
    _dom = {"name": "weather_query", "engines_combo": ["byted", "weather", "weather_cn", "open_meteo"]}
    _en = {"byted", "weather", "weather_cn", "open_meteo"}
    _sp = {e: {} for e in _en}
    assert apply_domain_combo_rules(_dom, list(_dom["engines_combo"]), "上海今天气温多少度", _en, _sp)[0] == "byted"


def test_single_paragraph_multi_condition_long_query_20261224():
    """单段多条件长查询（2026-12-24）：无编号的单段多条件题不再被窄域劫持。

    此前守卫只认编号列表与三句末标点，英文长句落 media_search、中文长问落 stock_query。
    短的纯垂直查询（电影评分/股票代码）保持垂直域不变。
    """
    import route as route_mod

    en_q = ("Find albums released between 1990 and 1999 that satisfy all of the "
            "following conditions: the artist is a solo musician, the album sold "
            "over one million copies worldwide, and the album was recorded in a "
            "professional studio.")
    r = route_mod.route_query(en_q)
    assert r is not None and r.get("domain") == "general_search", (r or {}).get("domain")

    zh_q = "找出同时满足以下三个条件的公司：主营业务为新能源汽车零部件，近三年营收增长率超过百分之二十，且市值排名进入行业前十。"
    r2 = route_mod.route_query(zh_q)
    assert r2 is not None and r2.get("domain") == "chinese_general", (r2 or {}).get("domain")

    # 短垂直查询不受守卫影响
    assert route_mod.route_query("Inception 2010 imdb rating")["domain"] == "film_search"
    assert route_mod.route_query("茅台 股票代码")["domain"] == "stock_query"


def test_zh_mixed_api_compare_and_eng_blogs_lang_guard_20261225():
    """中英混合 API 对比查询不误入 english_tech / eng_blogs（2026-12-25）。

    此前：
      1. 「Tavily Exa 博查 搜索 API 延迟 对比」被 english_tech 的 \\bAPI\\b 截胡；
      2. english_tech 未声明 zh_filter_en_only，且 _apply_policy_with_new_source_slots
         从声明组合而非已过滤活组合取 _VERTICAL_NEW_SOURCE，导致含中文查询仍把
         纯英文 RSS 源 eng_blogs 拉进组合（冷拉 6 个英文 RSS 耗时 5-11s 且必出 0 条）。
    """
    import route as route_mod
    from route_policy import _apply_policy_with_new_source_slots

    for q in (
        "Tavily Exa 博查 搜索 API 延迟 对比",
        "国内大模型 API 价格 对比",
        "Stripe 支付 SDK 接入 报错 排查",
    ):
        for mode in ("fast", "auto", "deep"):
            r = route_mod.route_query(q, mode=mode)
            assert r is not None
            assert r.get("domain") == "chinese_tech_deep", (q, mode, r.get("domain"))
            assert "eng_blogs" not in (r.get("engines_combo") or []), (q, mode, r.get("engines_combo"))

    # 含中文但合法落入 english_tech 的查询，因 zh_filter_en_only 不得带入纯英文源 eng_blogs
    for q in ("Python asyncio 事件循环 最佳实践", "微信支付 API 文档"):
        for mode in ("fast", "auto", "deep"):
            r = route_mod.route_query(q, mode=mode)
            assert r is not None
            assert "eng_blogs" not in (r.get("engines_combo") or []), (q, mode, r.get("engines_combo"))
    assert route_mod.route_query("Python asyncio 事件循环 最佳实践")["domain"] == "english_tech"

    # _apply_policy_with_new_source_slots 不得把被语言门控排除的源从 declared 复活，
    # 且冷启动未加载 engines 模块（specs 为空表）时也必须按真实 spec 识别纯英文源
    from route_policy import domain_lang_excluded
    dom = {"name": "english_tech", "zh_filter_en_only": True, "engines_combo": ["octen", "anysearch", "keenable", "exa", "eng_blogs"]}
    assert domain_lang_excluded(dom, "微信支付 API 文档", {}) == {"eng_blogs"}
    excl = domain_lang_excluded(dom, "微信支付 API 文档", {"octen": {}, "anysearch": {}, "keenable": {}, "exa": {}, "eng_blogs": {"langs": ["en"]}})
    assert excl == {"eng_blogs"}
    out = _apply_policy_with_new_source_slots(
        dom, ["octen", "anysearch", "keenable", "exa"], mode="auto", depth="balanced", context="search",
        enabled={"octen", "anysearch", "keenable", "exa", "eng_blogs"}, excluded=excl,
    )
    assert "eng_blogs" not in out, out

    # 纯英文技术 / 工程博客查询保持原路由与 eng_blogs 可达
    r_en = route_mod.route_query("engineering blog architecture", mode="auto")
    assert r_en is not None and r_en.get("domain") == "english_tech"
    assert "eng_blogs" in (r_en.get("engines_combo") or []), r_en.get("engines_combo")
    r_py_en = route_mod.route_query("python asyncio tutorial", mode="auto")
    assert r_py_en is not None and r_py_en.get("domain") == "english_tech"


def test_cold_start_route_specs_does_not_degrade_or_import_engines_20261225():
    """冷启动未导入 engines 模块时，路由语言/家族过滤不得退化且不得导入 engines（2026-12-25）。"""
    import subprocess
    import sys
    import textwrap
    from pathlib import Path

    scripts_dir = str(Path(__file__).resolve().parent.parent / "scripts")
    code = textwrap.dedent(f"""
        import sys
        sys.path.insert(0, {scripts_dir!r})
        import route, route_lang
        # _specs_snapshot() 仍保持不导入 engines 的旧契约
        assert route._specs_snapshot() == {{}}
        assert "engines" not in sys.modules
        # _route_specs() 提供轻量只读 spec 表，同样不导入 engines
        specs = route_lang._route_specs()
        assert isinstance(specs, dict) and "eng_blogs" in specs
        assert "engines" not in sys.modules
        # 冷启动下英文查询走 lang_aware_combo_order 必须把仅中文/俄文源降权到末尾
        ordered = route_lang._lang_aware_combo_order(
            ["linux_do", "anysearch"],
            {{"primary_lang": "en", "chinese_ratio": 0.0}},
            "general_search",
            {{"linux_do", "anysearch"}},
            "linux kernel scheduler",
        )
        assert ordered == ["anysearch", "linux_do"], ordered
        assert "engines" not in sys.modules
        print("OK")
    """)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and "OK" in p.stdout, f"stdout={p.stdout!r} stderr={p.stderr!r}"



