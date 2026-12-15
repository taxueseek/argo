#!/usr/bin/env python3
"""argo-rank v2 回归门禁与 Argo 主链路接线契约测试。

覆盖：
1. packages/argo-rank 60 条 MECE 评测集门禁（nDCG@5 / MRR / unique_cluster@5 / profile_routing_acc / p95 延迟）
2. search_pipeline / mcp_compact 通稿折叠观测字段（syndication_folded / syndicated_count / also_seen_on）透传
3. research.py 多子查询合并启用 ARGO_RANK_V2 口径权重与跨子查询通稿折叠
4. local_five_dim_rerank 语义精排统一槽位（_semantic_score 融合与内部键清理）
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_argo_rank_mece_benchmark_gate():
    """60 条 MECE 评测集 CI 门禁必须在当前代码上全项通过。"""
    bench = ROOT / "packages" / "argo-rank" / "benchmarks" / "run_benchmarks.py"
    proc = subprocess.run(
        [sys.executable, str(bench), "--gate", "--no-write-baseline"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"argo-rank benchmark gate failed:\n{proc.stderr}\n{proc.stdout}"


def test_mcp_compact_preserves_syndication_fields():
    """MCP 紧凑输出必须保留通稿折叠计数与来源，避免折叠信息在压缩层丢失。"""
    from mcp_compact import _compact_search_result

    raw = {
        "query": "Fed rate decision",
        "engine": "auto",
        "engines_used": ["ddg", "bing"],
        "count": 2,
        "elapsed_ms": 120,
        "cached": False,
        "syndication_folded": 3,
        "results": [
            {
                "title": "Federal Reserve holds rates steady",
                "url": "https://reuters.com/markets/fed-rates",
                "snippet": "The Federal Reserve kept its benchmark interest rate unchanged.",
                "source": "bing",
                "score": 0.91,
                "syndicated_count": 3,
                "also_seen_on": ["yahoo.com", "msn.com", "marketwatch.com"],
            },
            {
                "title": "FOMC statement analysis",
                "url": "https://ft.com/content/fomc-analysis",
                "snippet": "Independent policy analysis of the latest FOMC statement.",
                "source": "ddg",
                "score": 0.84,
            },
        ],
    }
    compact = _compact_search_result(raw, summary=False)
    assert compact["syndication_folded"] == 3
    assert compact["results"][0]["syndicated_count"] == 3
    assert compact["results"][0]["also_seen_on"] == ["yahoo.com", "msn.com", "marketwatch.com"]
    assert "syndicated_count" not in compact["results"][1]


def test_research_merge_v2_folds_syndication_and_respects_flag(monkeypatch):
    """research 多子查询合并在 ARGO_RANK_V2=1 下折叠跨子查询通稿，=0 时回退不折叠。"""
    import research

    shared_title = "OpenAI releases GPT-5.2 technical report with benchmark gains"
    shared_snippet = (
        "OpenAI published the GPT-5.2 technical report today detailing reasoning "
        "improvements across coding, math, and long-context retrieval benchmarks."
    )
    list_a = [
        {"title": shared_title, "url": "https://reuters.com/tech/gpt52", "snippet": shared_snippet, "source": "bing", "score": 0.9},
        {"title": shared_title, "url": "https://finance.yahoo.com/news/gpt52", "snippet": shared_snippet, "source": "ddg", "score": 0.85},
        {"title": "Independent benchmark reproduction of GPT-5.2", "url": "https://arxiv.org/abs/2612.00001", "snippet": "Independent lab evaluation of GPT-5.2 reasoning.", "source": "arxiv", "score": 0.82},
    ]
    list_b = [
        {"title": shared_title, "url": "https://www.msn.com/en-us/tech/gpt52", "snippet": shared_snippet, "source": "brave", "score": 0.8},
        {"title": "Enterprise pricing breakdown for GPT-5.2 API", "url": "https://techcrunch.com/2026/gpt52-api", "snippet": "API token pricing and latency analysis.", "source": "tavily", "score": 0.78},
    ]

    monkeypatch.setenv("ARGO_RANK_V2", "1")
    monkeypatch.setenv("ARGO_SYNDICATION_FOLD", "1")
    merged_v2, folded_v2 = research._merge_research_results(
        [list_a, list_b], query="GPT-5.2 technical report", domain="tech_deep",
    )
    assert folded_v2 == 2
    assert len(merged_v2) == 3
    primary = next(r for r in merged_v2 if r.get("syndicated_count"))
    assert primary["syndicated_count"] == 3
    assert len(primary["also_seen_on"]) == 2

    monkeypatch.setenv("ARGO_RANK_V2", "0")
    merged_v1, folded_v1 = research._merge_research_results(
        [list_a, list_b], query="GPT-5.2 technical report", domain="tech_deep",
    )
    assert folded_v1 == 0
    assert len(merged_v1) == 5


def test_local_five_dim_rerank_consumes_and_cleans_semantic_score(monkeypatch):
    """语义精排统一槽位：_semantic_score 参与排序且不泄漏到对外结果字段。"""
    from search_rank import local_five_dim_rerank

    monkeypatch.setenv("ARGO_RANK_V2", "1")
    items = [
        {
            "title": "Python asyncio guide",
            "url": "https://docs.python.org/3/library/asyncio.html",
            "snippet": "Official asyncio concurrency documentation and task group examples.",
            "source": "bing",
            "score": 0.7,
            "_semantic_score": 0.95,
        },
        {
            "title": "Python asyncio guide blog",
            "url": "https://example.com/blog/asyncio",
            "snippet": "Short blog note about python asyncio loops.",
            "source": "ddg",
            "score": 0.7,
            "_semantic_score": 0.12,
        },
    ]
    ranked = local_five_dim_rerank("python asyncio task group", items, domain="tech_deep", top_n=2)
    assert len(ranked) == 2
    assert ranked[0]["url"] == "https://docs.python.org/3/library/asyncio.html"
    assert "semantic" in ranked[0]["rerank_dims"]
    assert ranked[0]["rerank_dims"]["semantic"] > ranked[1]["rerank_dims"]["semantic"]
    for item in ranked:
        assert "_semantic_score" not in item
        assert "semantic_score" not in item
