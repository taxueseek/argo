"""Standalone unit tests for argo-rank (zero external runtime dependencies)."""
from __future__ import annotations

import tempfile
from pathlib import Path

from argo_rank.local import activate_bridge_terms, rank_files_by_pagerank
from argo_rank.primitives import (
    canonical_url,
    cjk_ngrams,
    hamming64,
    jaccard_similarity,
    normalize_query,
    query_similarity,
    signal_tokens,
    simhash64,
    tokenize_cjk_latin,
)
from argo_rank.rank import (
    caliber_of,
    consensus_prior,
    five_dim_greedy_rerank,
    merge_by_caliber,
    refine_relevance_scores,
)
from argo_rank.select import (
    SourceView,
    family_similarity,
    marginal_contribution,
    posterior_utility,
    quality_factor,
    select_order,
)
from argo_rank.verify import (
    EvidenceTier,
    assess_evidence_tier,
    check_ungrounded_numbers,
    cluster_sources,
    extract_anchored_context,
    normalize_magnitude_unit,
)


def test_primitives_fingerprint_and_url() -> None:
    toks = tokenize_cjk_latin("Argo 搜索算法 2026")
    assert toks == ["argo", "搜索", "索算", "算法", "2026"]
    assert hamming64(simhash64("python async io"), simhash64("python async io")) == 0
    assert jaccard_similarity("python async io", "python async web") > 0.4
    assert cjk_ngrams("搜索引擎") == ["搜索", "索引", "引擎"]
    assert signal_tokens("AI 搜索引擎评测") == ["ai", "搜索", "索引", "引擎", "擎评", "评测"]
    assert normalize_query("  Argo\u3000Search  ") == "argo search"
    assert query_similarity("python sqlite fts5 search", "python sqlite fts5 query") >= 0.5
    assert (
        canonical_url("http://www.example.com:80/a//b/?utm_source=x&z=2&a=1#frag")
        == "https://example.com/a/b?a=1&z=2"
    )


def test_select_algebra_family_mmr_and_ucb() -> None:
    views = [
        SourceView(engine="tavily", family="web_api", coverage=("web", "en"), prior=0.8, score=0.85, samples=20, p75_ms=500),
        SourceView(engine="exa", family="web_api", coverage=("web", "en"), prior=0.78, score=0.84, samples=20, p75_ms=520),
        SourceView(engine="arxiv", family="academic", coverage=("paper", "en"), prior=0.75, score=0.80, samples=15, p75_ms=600),
        SourceView(engine="cold_src", family="forum", coverage=("community",), prior=0.6, score=0.6, samples=0, p75_ms=400),
    ]
    assert family_similarity(views[0], views[1]) == 1.0
    assert family_similarity(views[0], views[2]) == 0.5 / 1.5
    assert posterior_utility(0.8, 0.8, 10, p75_ms=500) > posterior_utility(0.8, 0.8, 10, p75_ms=5000)

    res = select_order(views, seeds=("tavily",), mmr_lambda=0.25, ucb=0.0)
    assert res.order[0] == "tavily"
    # Family penalty must promote academic 'arxiv' ahead of same-family 'exa'
    assert res.order.index("arxiv") < res.order.index("exa")

    res_ucb = select_order(views, seeds=("tavily",), mmr_lambda=0.25, ucb=0.35)
    assert res_ucb.utility["cold_src"] > res.utility["cold_src"]


def test_select_marginal_contribution_and_quality_factor() -> None:
    assert quality_factor(1.0, 5) == 1.25
    assert quality_factor(0.0, 5) == 0.75
    assert quality_factor(0.5, 0) == 1.0
    merged = [
        {"url": "https://a.example", "consensus_engines": ["e1", "e2"]},
        {"url": "https://b.example", "consensus_engines": ["e1"]},
    ]
    contrib = marginal_contribution(merged, k=2, participants=["e1", "e2", "e3"])
    assert contrib["e1"] > contrib["e2"] > contrib["e3"]


def test_rank_loop_rerank_promotes_contrastive_hit() -> None:
    query = "sqlite wal concurrency"
    docs = [
        ("SQLite WAL mode overview", "Write-Ahead Logging enables concurrent readers and checkpointing."),
        ("SQLite WAL checkpoint tuning", "WAL checkpointing with pragma wal_autocheckpoint reduces contention."),
        ("SQLite WAL concurrent readers", "Readers do not block writers under pragma wal_autocheckpoint."),
        ("Generic tuning note", "Tuning checkpointing and pragma wal_autocheckpoint avoids lock stalls."),
        ("Unrelated logging", "Application logging framework rotation and syslog output."),
        ("Unrelated logging 2", "Structured logging rotation and syslog alerts."),
    ]
    # Base scores intentionally put unrelated doc 4 ahead of doc 3; LoopCD must invert them
    base = [0.90, 0.85, 0.80, 0.30, 0.34, 0.25]
    q_units = set(tokenize_cjk_latin(query))
    refined = refine_relevance_scores(docs, base, q_units, tokenize_cjk_latin)
    assert base[3] < base[4]
    assert refined[3] > refined[4]


def test_rank_caliber_isolation_and_five_dim_rerank() -> None:
    assert caliber_of("arxiv") == "academic"
    assert caliber_of("twitter") == "social"
    assert caliber_of("unknown_src") == "general"

    lists = [
        [{"url": "https://arxiv.org/abs/1", "title": "Paper", "_engine": "arxiv"}],
        [{"url": "https://x.com/post/1", "title": "Tweet", "_engine": "twitter"}],
        [{"url": "https://arxiv.org/abs/1?utm_source=tw", "title": "Paper Shared", "_engine": "twitter"}],
    ]
    merged = merge_by_caliber(lists, weighted=True)
    # Cross-caliber duplicate merges into one entry with consensus from both engines
    assert len(merged) == 2
    paper = next(r for r in merged if "arxiv.org" in r["url"])
    assert set(paper["consensus_engines"]) == {"arxiv", "twitter"}

    priors = consensus_prior(merged)
    assert priors[0] > 0.5

    items = [
        {"title": "Alpha Beta Gamma", "relevance": 0.9, "authority": 0.8, "freshness": 0.7, "completeness": 0.8, "prior": 0.8},
        {"title": "Alpha Beta Gamma", "relevance": 0.89, "authority": 0.8, "freshness": 0.7, "completeness": 0.8, "prior": 0.8},
        {"title": "Delta Epsilon Zeta", "relevance": 0.88, "authority": 0.8, "freshness": 0.7, "completeness": 0.8, "prior": 0.8},
    ]
    reranked = five_dim_greedy_rerank(items, top_n=3)
    assert reranked[0]["title"] == "Alpha Beta Gamma"
    # Novelty penalty should rank distinct title ahead of duplicate title
    assert reranked[1]["title"] == "Delta Epsilon Zeta"
    assert reranked[1]["rerank_dims"]["novelty"] > reranked[2]["rerank_dims"]["novelty"]


def test_verify_independence_grounding_and_tier() -> None:
    sources = [
        {
            "key": "s1",
            "url": "https://site-a.example/news/1",
            "claim": "新华社北京电：2026年全国研发经费投入同比增长超过百分之十，基础研究占比持续提升。",
            "excerpt": "据新华社消息，统计局公布最新年度科技经费投入公报，企业研发主体地位进一步增强。",
        },
        {
            "key": "s2",
            "url": "https://site-b.example/repost/1",
            "claim": "转载自新华社北京电：2026年全国研发经费投入同比增长超过百分之十，基础研究占比持续提升。",
            "excerpt": "据新华社消息，统计局公布最新年度科技经费投入公报，企业研发主体地位进一步增强。",
        },
        {
            "key": "s3",
            "url": "https://independent.example/analysis/9",
            "claim": "独立研究机构发布芯片制造良率追踪报告，认为先进封装产能仍是主要瓶颈。",
            "excerpt": "通过对十二家晶圆代工厂的季度调研，报告指出设备交付周期已缩短至六个月。",
        },
    ]
    res = cluster_sources(sources)
    assert res["independent_cluster_count"] == 2
    assert res["assignments"]["s1"]["cluster"] == res["assignments"]["s2"]["cluster"]
    assert res["assignments"]["s1"]["cluster"] != res["assignments"]["s3"]["cluster"]

    page = "Company revenue reached 12.5 billion USD in Q4 2026, up from 9.8 billion."
    assert check_ungrounded_numbers(page, "2026") == []
    assert check_ungrounded_numbers(page, "9999") == ["9999"]
    anchor = extract_anchored_context(page, "12.5", entity="revenue", window=40)
    assert "12.5 billion" in anchor["excerpt"]
    assert anchor["excerpt_sha1"].startswith("sha1:")
    norm = normalize_magnitude_unit("12.5", anchor["excerpt"], "million")
    assert norm["changed"] is True
    assert norm["normalized"] == "12500"

    grade = assess_evidence_tier("https://docs.python.org/3/library/sqlite3.html")
    assert grade.tier == EvidenceTier.A
    assert grade.tier_weight == 1.0


def test_local_pagerank_and_multihop_bridge() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        core = root / "core_engine.py"
        worker_a = root / "worker_a.py"
        worker_b = root / "worker_b.py"
        core.write_text("class HyperPlanner:\n    pass\n", encoding="utf-8")
        worker_a.write_text("def alpha_step():\n    return HyperPlanner()\n", encoding="utf-8")
        worker_b.write_text("def beta_step():\n    return HyperPlanner()\n", encoding="utf-8")
        ranks = rank_files_by_pagerank([str(core), str(worker_a), str(worker_b)])
        assert ranks[str(core)] > ranks[str(worker_a)]
        assert ranks[str(core)] == 1.0

    seeds = [
        {
            "path": "doc1.md",
            "score": 4.2,
            "text": "Project Helios relies on KestrelDB for low-latency vector indexing. KestrelDB uses mmap segments.",
        },
        {
            "path": "doc2.md",
            "score": 2.1,
            "text": "General infrastructure overview and deployment checklist for staging.",
        },
    ]
    bridges = activate_bridge_terms("Project Helios indexing", seeds, max_terms=3)
    terms = [b["term"] for b in bridges]
    assert "KestrelDB" in terms


def test_mmr_novelty_does_not_decay_after_top5() -> None:
    """Max-pairwise MMR must still penalize a near-duplicate even after 5 diverse items are selected."""
    items = [
        {"url": f"https://d{i}.example/p", "title": f"Topic {i} unique report alpha{i} beta{i}",
         "snippet": f"Distinct content block {i}", "relevance": 0.9 - i * 0.01,
         "authority": 0.8, "freshness": 0.8, "completeness": 0.8}
        for i in range(6)
    ]
    # Exact duplicate of item 0 with site suffix appended
    dup_of_0 = {
        "url": "https://mirror.example/dup",
        "title": "Topic 0 unique report alpha0 beta0 - 知乎",
        "snippet": "Distinct content block 0",
        "relevance": 0.84,
        "authority": 0.8,
        "freshness": 0.8,
        "completeness": 0.8,
    }
    fresh_item = {
        "url": "https://fresh.example/unique",
        "title": "Completely orthogonal architecture benchmark gamma9",
        "snippet": "Independent measurement data",
        "relevance": 0.835,
        "authority": 0.8,
        "freshness": 0.8,
        "completeness": 0.8,
    }
    ranked = five_dim_greedy_rerank(items + [dup_of_0, fresh_item], top_n=8, explain=True)
    by_url = {r["url"]: r for r in ranked}
    # Duplicate must receive near-zero novelty (not ~0.85 as under union-set Jaccard)
    assert by_url["https://mirror.example/dup"]["rerank_dims"]["novelty"] < 0.15
    assert by_url["https://fresh.example/unique"]["rerank_dims"]["novelty"] > 0.85
    assert by_url["https://fresh.example/unique"]["score"] > by_url["https://mirror.example/dup"]["score"]
    assert by_url["https://mirror.example/dup"]["rank_explain"]["novelty_vs"] == "https://d0.example/p"


def test_intent_profile_and_caliber_interleaving() -> None:
    from argo_rank.rank import (
        PROFILE_FACT_DATA,
        PROFILE_FRESH_NEWS,
        PROFILE_GENERAL,
        PROFILE_TECH_CODE,
        infer_rank_profile,
    )

    assert infer_rank_profile("今日美元汇率") == PROFILE_FRESH_NEWS
    assert infer_rank_profile("Rust borrow checker", domain="code_search") == PROFILE_TECH_CODE
    assert infer_rank_profile("NVIDIA Q4 earnings", domain="finance") == PROFILE_FACT_DATA
    assert infer_rank_profile("咖啡冲泡方法") == PROFILE_GENERAL

    # On tech_code profile, code caliber must outrank financial_data in interleaved fusion
    fin_list = [{"_engine": "eastmoney", "source": "eastmoney", "url": "https://fin.example/1", "title": "Fin 1"}]
    code_list = [{"_engine": "github", "source": "github", "url": "https://github.com/rust/1", "title": "Rust 1"}]
    merged = merge_by_caliber([fin_list, code_list], caliber_weights=PROFILE_TECH_CODE.caliber_weights)
    assert merged[0]["_engine"] == "github"
    assert merged[0]["_caliber"] == "code"


def test_syndication_folding_promotes_independent_sources() -> None:
    wire_text = (
        "新华社北京12月15日电 国家统计局今日发布最新工业增加值与高技术制造业运行数据，"
        "装备制造业和高技术制造业保持较快增长态势。"
    )
    items = [
        {"url": "https://portal1.example/a", "title": "高技术制造业保持较快增长", "snippet": wire_text,
         "relevance": 0.90, "authority": 0.80, "freshness": 0.80, "completeness": 0.80},
        {"url": "https://portal2.example/b", "title": "高技术制造业保持较快增长 - 网易", "snippet": wire_text,
         "relevance": 0.89, "authority": 0.80, "freshness": 0.80, "completeness": 0.80},
        {"url": "https://portal3.example/c", "title": "高技术制造业保持较快增长 - 搜狐", "snippet": wire_text,
         "relevance": 0.88, "authority": 0.80, "freshness": 0.80, "completeness": 0.80},
        {"url": "https://analyst.example/deep", "title": "独立拆解：装备制造业订单周期与资本开支拐点",
         "snippet": "基于上市公司季报样本统计，机器人与半导体设备订单环比回升 14%。",
         "relevance": 0.82, "authority": 0.78, "freshness": 0.80, "completeness": 0.80},
    ]
    ranked = five_dim_greedy_rerank(items, top_n=4, syndication_aware=True, explain=True)
    # Top-2 must include 1 wire lead + the independent analyst report (not 2 syndicated copies)
    top2_urls = [r["url"] for r in ranked[:2]]
    assert "https://portal1.example/a" in top2_urls
    assert "https://analyst.example/deep" in top2_urls
    # Repeated wire copies carry explicit self-evident syndication_repeat flag
    assert ranked[2]["rank_explain"]["syndication_repeat"] is True


def test_signals_bm25_length_norm_and_title_suffix() -> None:
    from argo_rank.primitives import normalize_title_suffix
    from argo_rank.rank import bm25_relevance_scores

    assert normalize_title_suffix("深入理解 Rust 异步 - 知乎") == "深入理解 Rust 异步"
    concise = ("Rust async", "Rust async runtime")
    bloated = ("Rust async", "Rust async " + " ".join(f"filler{i}" for i in range(60)))
    scores_b0 = bm25_relevance_scores("Rust async", [concise, bloated], b=0.0)
    scores_b4 = bm25_relevance_scores("Rust async", [concise, bloated], b=0.4)
    assert scores_b0[0] == scores_b0[1]
    assert scores_b4[0] > scores_b4[1]


def test_fold_syndicated_results_reduces_duplicates_and_preserves_provenance() -> None:
    from argo_rank.rank import fold_syndicated_results

    wire = (
        "新华社北京12月15日电 国家统计局今日发布最新工业增加值与高技术制造业运行数据，"
        "装备制造业和高技术制造业保持较快增长态势。"
    )
    items = [
        {"url": "https://p1.example/a", "title": "高技术制造业保持较快增长", "snippet": wire, "score": 0.90},
        {"url": "https://p2.example/b", "title": "高技术制造业保持较快增长 - 网易", "snippet": wire, "score": 0.85},
        {"url": "https://p3.example/c", "title": "高技术制造业保持较快增长 - 搜狐", "snippet": wire, "score": 0.80},
        {"url": "https://ind.example/d", "title": "独立研报：装备制造业订单周期拐点",
         "snippet": "基于上市公司季报样本统计，机器人与半导体设备订单环比回升 14%。", "score": 0.82},
    ]
    kept, folded = fold_syndicated_results(items)
    assert folded == 2
    assert len(kept) == 2
    assert kept[0]["url"] == "https://p1.example/a"
    assert kept[0]["syndicated_count"] == 3
    assert kept[0]["also_seen_on"] == ["p2.example", "p3.example"]
    assert kept[1]["url"] == "https://ind.example/d"


def test_calibrate_semantic_scores_handles_probabilities_logits_and_nones() -> None:
    from argo_rank.rank import calibrate_semantic_scores

    # All-low probability batch must not inflate top item to 1.0
    low_batch = calibrate_semantic_scores([0.05, 0.15, None, float("nan")])
    assert low_batch[2] is None and low_batch[3] is None
    assert 0.0 <= low_batch[0] < low_batch[1] < 0.70

    # Unbounded cross-encoder logits are sigmoid-mapped and order-preserving
    logits = calibrate_semantic_scores([-4.0, 0.0, 4.0])
    assert 0.0 <= logits[0] < logits[1] < logits[2] <= 1.0
    assert logits[2] > 0.90

    # Zero-variance batch preserves raw clamped value
    assert calibrate_semantic_scores([0.42, 0.42]) == [0.42, 0.42]


def test_five_dim_semantic_slot_boosts_semantic_match_and_explains() -> None:
    items = [
        {
            "url": "https://a.example/lex",
            "title": "Lexical overlap only",
            "snippet": "Repeats keywords superficially without answering the question.",
            "relevance": 0.85,
            "authority": 0.75,
            "freshness": 0.80,
            "completeness": 0.80,
            "semantic_score": 0.15,
        },
        {
            "url": "https://b.example/sem",
            "title": "Conceptual direct answer",
            "snippet": "Explains the exact mechanism using domain synonyms.",
            "relevance": 0.55,
            "authority": 0.75,
            "freshness": 0.80,
            "completeness": 0.80,
            "semantic_score": 0.94,
        },
    ]
    ranked = five_dim_greedy_rerank(items, top_n=2, explain=True)
    assert ranked[0]["url"] == "https://b.example/sem"
    assert ranked[0]["rerank_dims"]["semantic"] > ranked[1]["rerank_dims"]["semantic"]
    assert ranked[0]["rank_explain"]["lexical_relevance"] == 0.55
    assert ranked[0]["rank_explain"]["semantic_calibrated"] > 0.90

    # Absence of semantic_score preserves exact lexical ranking without semantic field
    no_sem = [{k: v for k, v in it.items() if k != "semantic_score"} for it in items]
    ranked_lex = five_dim_greedy_rerank(no_sem, top_n=2, explain=True)
    assert ranked_lex[0]["url"] == "https://a.example/lex"
    assert "semantic" not in ranked_lex[0]["rerank_dims"]
    assert "semantic_calibrated" not in ranked_lex[0]["rank_explain"]


def _load_bench_module():
    import importlib.util
    from pathlib import Path

    bench_path = Path(__file__).resolve().parent.parent / "benchmarks" / "run_benchmarks.py"
    spec = importlib.util.spec_from_file_location("argo_rank_bench", bench_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_benchmark_ci_gate_passes_on_300_mece_suite() -> None:
    """300 条 MECE 评测集（90 条对抗/边缘）全项过关，v2−v1 提升的 95% CI 不跨 0。"""
    import json

    mod = _load_bench_module()
    data = json.loads(mod.DATASET_PATH.read_text(encoding="utf-8"))
    e2e = data["end_to_end_ranking"]
    assert len(e2e) == 300
    adv = [c for c in e2e if c.get("category") in mod.ADVERSARIAL_CATEGORIES]
    assert len(adv) == 90, len(adv)
    assert len({c["id"] for c in e2e}) == 300
    report = {"benchmarks": {"end_to_end_ranking": mod.bench_end_to_end(e2e)}}
    assert mod.check_gates(report) == []
    result = report["benchmarks"]["end_to_end_ranking"]
    for metric in mod.CI_METRICS:
        ci = result["delta_ci_vs_v1"][metric]
        assert ci["ci_low"] > 0 and ci["excludes_zero"] is True, (metric, ci)


def test_benchmark_dataset_matches_deterministic_builder() -> None:
    """离线评测集必须与生成器输出逐字节一致（防手改题目、防改模板忘记重建）。"""
    import subprocess
    import sys
    from pathlib import Path

    pkg = Path(__file__).resolve().parent.parent
    builder = pkg / "benchmarks" / "datasets" / "build_offline_suite.py"
    proc = subprocess.run(
        [sys.executable, str(builder), "--check"],
        cwd=str(pkg), capture_output=True, text=True, timeout=30,
        env={**__import__("os").environ, "PYTHONPATH": str(pkg / "src")},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout


def test_paired_bootstrap_ci_and_claim_gate_semantics() -> None:
    """成对重采样：同均值噪声跨 0、稳定正提升下界 > 0、跨 0 不得默认开启、缺数据不得放行。"""
    mod = _load_bench_module()
    base = [0.5] * 80
    noise = [0.52 if i % 2 else 0.48 for i in range(80)]
    ci_noise = mod.paired_bootstrap_ci(noise, base)
    assert ci_noise["ci_low"] <= 0 <= ci_noise["ci_high"]
    assert ci_noise["excludes_zero"] is False
    assert mod.claim_gate(ci_noise) is not None
    signal = [0.62 if i % 2 else 0.50 for i in range(80)]
    ci_signal = mod.paired_bootstrap_ci(signal, base)
    assert ci_signal["ci_low"] > 0 and ci_signal["excludes_zero"] is True
    assert mod.claim_gate(ci_signal) is None
    assert mod.claim_gate({"ci_low": 0.0, "ci_high": 0.1}) is not None
    assert mod.claim_gate(None) is not None
    # 同种子可复现；不同种子区间略有差异但判定一致
    assert mod.paired_bootstrap_ci(signal, base, trials=500, seed=7) == mod.paired_bootstrap_ci(signal, base, trials=500, seed=7)


def test_infer_rank_profile_workbench_domains_and_anti_hijack() -> None:
    """Router domains and academic/verification cues must not be hijacked by '最新'."""
    from argo_rank.rank import infer_rank_profile

    assert infer_rank_profile("推理时计算扩展方法最新研究综述与实验对比", "chinese_tech_deep").name == "tech_code"
    assert infer_rank_profile("开源 Agent 沙箱隔离方案架构与安全边界评测", "chinese_tech_deep").name == "tech_code"
    assert infer_rank_profile("AI 算力液冷赛道市场规模、毛利率与竞争格局", "stock_query").name == "fact_data"
    assert infer_rank_profile("美国商务部最新 AI 芯片出口管制规则 官方原文核验", "chinese_general").name == "fact_data"
    assert infer_rank_profile("Cursor vs Windsurf vs Claude Code 选型对比与踩坑", "shopping").name == "tech_code"
    assert infer_rank_profile("英超争冠与欧冠席位最新积分走势", "sports_search").name == "fresh_news"
    assert infer_rank_profile("今日科技与 AI 行业重要进展", "chinese_general").name == "fresh_news"


def test_five_dim_rerank_exports_reordered_syndication_clusters() -> None:
    """syndication_clusters_out enables fold_syndicated_results without recomputing clusters."""
    from argo_rank.rank import fold_syndicated_results

    shared_title = "Federal Reserve keeps benchmark interest rate unchanged"
    shared_snip = "The Federal Reserve held its benchmark rate steady amid inflation moderation."
    items = [
        {"url": "https://reuters.com/fed", "title": shared_title, "snippet": shared_snip, "relevance": 0.9, "authority": 0.95, "freshness": 0.9, "completeness": 0.8},
        {"url": "https://yahoo.com/fed", "title": shared_title, "snippet": shared_snip, "relevance": 0.9, "authority": 0.70, "freshness": 0.9, "completeness": 0.8},
        {"url": "https://msn.com/fed", "title": shared_title, "snippet": shared_snip, "relevance": 0.9, "authority": 0.65, "freshness": 0.9, "completeness": 0.8},
        {"url": "https://ft.com/analysis", "title": "Independent FOMC policy analysis", "snippet": "Deep analysis of bond market reaction.", "relevance": 0.85, "authority": 0.92, "freshness": 0.85, "completeness": 0.85},
    ]
    cl_out: dict[int, tuple[int, int]] = {}
    ranked = five_dim_greedy_rerank(items, top_n=4, syndication_aware=True, syndication_clusters_out=cl_out)
    assert len(cl_out) == 3
    folded_items, folded_n = fold_syndicated_results(ranked, clusters=cl_out)
    assert folded_n == 2
    assert len(folded_items) == 2
    assert folded_items[0]["syndicated_count"] == 3


def _wire(url: str, title: str, completeness: float, relevance: float = 1.0) -> dict:
    return {
        "url": url,
        "title": title,
        "snippet": "国家统计局公布最新月度 CPI 同比上涨 0.6%，核心 CPI 保持温和回升态势。",
        "relevance": relevance,
        "completeness": completeness,
    }


def test_fold_keeps_original_not_repost_copy():
    """Representative of a syndication cluster is the unmarked original, not the best-ranked repost."""
    from argo_rank.rank import fold_syndicated_results

    ranked = [
        _wire("https://wire-b.example/2", "转载：国家统计局公布最新月度 CPI 同比上涨 0.6%", 0.72),
        _wire("https://wire-a.example/1", "国家统计局公布最新月度 CPI 同比上涨 0.6%", 0.74),
        _wire("https://wire-c.example/3", "综合报道：国家统计局公布最新月度 CPI 同比上涨 0.6%", 0.70),
    ]
    kept, folded = fold_syndicated_results(ranked)
    assert folded == 2
    assert len(kept) == 1
    assert kept[0]["url"] == "https://wire-a.example/1"
    assert kept[0]["syndicated_count"] == 3
    assert set(kept[0]["also_seen_on"]) == {"wire-b.example", "wire-c.example"}


def test_fold_prefers_higher_quality_unmarked_member_only_beyond_margin():
    from argo_rank.rank import fold_syndicated_results

    near = [
        _wire("https://a.example/1", "国家统计局公布最新月度 CPI 同比上涨 0.6%", 0.75),
        _wire("https://b.example/2", "国家统计局公布最新月度 CPI 同比上涨 0.6%", 0.76),
        _wire("https://c.example/3", "国家统计局公布最新月度 CPI 同比上涨 0.6%", 0.74),
    ]
    assert fold_syndicated_results(near)[0][0]["url"] == "https://a.example/1"
    far = [dict(near[0], completeness=0.60), dict(near[1], completeness=0.90), near[2]]
    assert fold_syndicated_results(far)[0][0]["url"] == "https://b.example/2"
