#!/usr/bin/env python3
"""测试方案一（两跳桥接扩词）、方案二（上下文条件化聚焦与本地精排）、
方案三（local-seek SQLite FTS5 离线两跳检索），并验证相对原版的指标提升。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ARGO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ARGO_ROOT / "scripts"
SEEK_DIR = ARGO_ROOT / "sub-skills" / "local-seek" / "scripts"
for p in (str(SCRIPTS_DIR), str(SEEK_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import focus_extract  # noqa: E402
import research  # noqa: E402
import research_expand  # noqa: E402
import search_rank  # noqa: E402
import seek  # noqa: E402
import seek_multihop  # noqa: E402


# ── 方案一：证据驱动两跳桥接扩词 ──────────────────────────────────────────

def test_activate_bridge_terms_extracts_multihop_entity_and_skips_serp():
    query = "SK 海力士 HBM3 底层填充胶水 独家供应商"
    seeds = [
        {
            "title": "百度搜索结果",
            "url": "https://www.baidu.com/s?wd=HBM3",
            "snippet": "点击查看更多 HBM3 相关垃圾广告聚合页",
            "score": 0.99,
        },
        {
            "title": "HBM3 MR-MUF 封装供应链深度拆解",
            "url": "https://semianalysis.example.com/hbm3-muf",
            "snippet": "SK 海力士在 HBM3 显存采用 MR-MUF 封装工艺，其核心底层填充胶水由日本企业 Namics 独家供应。",
            "score": 0.92,
        },
        {
            "title": "先进封装材料市场概览",
            "url": "https://market.example.com/packaging",
            "snippet": "环氧塑封料用于常规芯片封装，与普通消费电子主板组装相关。",
            "score": 0.45,
        },
    ]

    activated = research_expand.activate_bridge_terms(query, seeds, max_terms=4)
    terms = [a["term"] for a in activated]
    assert activated, "应至少激活 1 个桥接词"
    # 高置信种子中与 query 同句共现的核心实体（Namics / MR-MUF）应优先激活
    assert any(t.lower() in ("namics", "mr-muf") for t in terms[:2]), f"未优先激活核心桥接实体: {terms}"
    # SERP URL 必须被过滤
    assert all("baidu.com/s" not in a["seed_url"] for a in activated)


def test_build_bridge_sub_queries_avoids_single_word_drift_and_duplicates():
    query = "收购了蓝海科技的企业 CTO 去了哪个项目"
    seeds = [
        {
            "title": "并购公告",
            "url": "https://news.example.com/mna-1",
            "snippet": "2026年3月，星辰集团宣布全资收购了蓝海科技，交易金额达 12 亿元。",
            "score": 0.95,
        },
    ]
    subs, used = research_expand.build_bridge_sub_queries(
        query, seeds, max_sub=2, existing_queries={query},
    )
    assert subs and used
    assert all(sq["strategy"] == "bridge_hop" for sq in subs)
    # 必须带原查询锚点，不能裸发单飞词
    assert all(" " in sq["query"] for sq in subs)
    assert any("星辰集团" in sq["query"] for sq in subs)


def test_deep_research_adaptive_hop_improves_multihop_recall(monkeypatch):
    """离线确定性 A/B 对比：adaptive_hop=False（原版） vs adaptive_hop=True（方案一）。"""
    corpus = [
        {
            "title": "星辰集团全资收购蓝海科技",
            "url": "https://example.com/doc1",
            "snippet": "星辰集团完成对蓝海科技的全资收购，整合其云计算业务。",
            "score": 0.90,
            "source": "mock_engine",
        },
        {
            "title": "星辰集团高管变动与新项目",
            "url": "https://example.com/doc2",
            "snippet": "原星辰集团 CTO 张明远正式离职，加盟开源框架 QuantumMesh 核心研发。",
            "score": 0.88,
            "source": "mock_engine",
        },
        {
            "title": "蓝海科技年度回顾",
            "url": "https://example.com/doc3",
            "snippet": "蓝海科技在 2025 年发布多款边缘网关硬件产品。",
            "score": 0.60,
            "source": "mock_engine",
        },
    ]

    def fake_collect_sources(sub_queries, max_results=5, *args, **kwargs):
        sub_results = []
        merged = []
        seen = set()
        for sq in sub_queries:
            q = sq["query"]
            hits = []
            for doc in corpus:
                blob = doc["title"] + " " + doc["snippet"]
                # 简单词面匹配模拟搜索引擎：doc2 只有搜「星辰集团」才能命中
                if ("蓝海科技" in q and "蓝海科技" in blob) or ("星辰集团" in q and "星辰集团" in blob):
                    hits.append(dict(doc))
                    if doc["url"] not in seen:
                        seen.add(doc["url"])
                        merged.append(dict(doc))
            sub_results.append({
                "sub_query": q,
                "intent": sq["intent"],
                "strategy": sq["strategy"],
                "results": hits,
                "engines_used": ["mock_engine"],
                "elapsed_ms": 5,
                "domain": "general",
            })
        return {
            "merged_results": merged[:max_results * 3],
            "sub_results": sub_results,
            "engines_used": ["mock_engine"],
            "total_results": len(merged),
            "elapsed_ms": 10,
        }

    monkeypatch.setattr(research, "collect_sources", fake_collect_sources)

    query = "收购蓝海科技的企业 CTO 加入了什么项目"
    baseline = research.deep_research(query, num_sub_queries=2, max_results=5, adaptive_hop=False)
    enhanced = research.deep_research(query, num_sub_queries=2, max_results=5, adaptive_hop=True)

    base_urls = {s["url"] for s in baseline.get("sources", [])}
    enh_urls = {s["url"] for s in enhanced.get("sources", [])}

    assert "https://example.com/doc2" not in base_urls, "原版单跳不应命中不含『蓝海科技』的 doc2"
    assert "https://example.com/doc2" in enh_urls, "方案一两跳应通过『星辰集团』召回 doc2"
    assert enhanced["bridge_hop"]["triggered"] is True


# ── 方案二：零外部依赖的上下文条件化聚焦与精排 ─────────────────────────────

def test_focus_extract_context_terms_backward_compat_and_multihop_gain():
    filler = "\n\n".join(
        f"## 常规章节 {i}\n\n这是关于日常企业运营流程、财务报销规范与办公守则的背景说明文字。" * 4
        for i in range(18)
    )
    doc = (
        "# 半导体供应链长篇报告\n\n"
        + filler
        + "\n\n## 关键封装材料\n\n"
        "在先进封装工艺中，HBM3 显存采用了特殊的 MR-MUF 热压回流方案。\n\n"
        "## 独家供应商清单\n\n"
        "该方案所需的核心底层填充环氧胶水由日本企业 Namics 独家供货，良率达 99.4%。\n\n"
        + filler
    )
    query = "HBM3 封装方案"

    # 1. 无 context_terms 时与原版完全一致
    base = focus_extract.focus_extract(doc, query, top_k=2, budget=600)
    base_none = focus_extract.focus_extract(doc, query, top_k=2, budget=600, context_terms=None)
    assert base == base_none

    # 2. 注入上一跳桥接词 Namics 后，原版遗漏的供应商段落被召回
    with_ctx = focus_extract.focus_extract(
        doc, query, top_k=2, budget=600, context_terms=["Namics", "独家供货"],
    )
    assert "Namics" not in base
    assert "Namics" in with_ctx

    # 3. apply_focus 透传契约
    res = {"content": doc, "length": len(doc)}
    out = focus_extract.apply_focus(res, query, top_k=2, max_chars=700, context_terms=["Namics"])
    assert out["focus_applied"] is True
    assert "Namics" in out["content"]


def test_local_five_dim_rerank_context_terms_compat_and_boost():
    query = "收购蓝海科技的企业 CTO 去向"
    items = [
        {
            "title": "蓝海科技官网简介",
            "url": "https://a.example.com/1",
            "snippet": "蓝海科技成立于 2018 年，主营企业级路由器与交换机。",
            "source": "bing",
        },
        {
            "title": "行业并购周报汇总",
            "url": "https://b.example.com/2",
            "snippet": "本周科技行业共发生多起并购交易，涉及云计算与物联网赛道。",
            "source": "bing",
        },
        {
            "title": "张明远加盟 QuantumMesh 项目",
            "url": "https://c.example.com/3",
            "snippet": "前星辰集团技术负责人张明远本周宣布加入 QuantumMesh 开源基础设施团队。",
            "source": "bing",
        },
    ]

    # 无 context_terms 逐位等价
    r0 = search_rank.local_five_dim_rerank(query, [dict(x) for x in items], top_n=3)
    r0_none = search_rank.local_five_dim_rerank(query, [dict(x) for x in items], top_n=3, context_terms=None)
    assert [x["url"] for x in r0] == [x["url"] for x in r0_none]
    assert [x["rerank_dims"] for x in r0] == [x["rerank_dims"] for x in r0_none]

    # 传入桥接词后，第 2 跳证据文档 c.example.com/3 相关性提升
    r1 = search_rank.local_five_dim_rerank(
        query, [dict(x) for x in items], top_n=3, context_terms=["星辰集团", "张明远"],
    )
    base_rel = {x["url"]: x["rerank_dims"]["relevance"] for x in r0}
    enh_rel = {x["url"]: x["rerank_dims"]["relevance"] for x in r1}
    assert enh_rel["https://c.example.com/3"] > base_rel["https://c.example.com/3"]


# ── 方案三：local-seek SQLite FTS5 离线两跳检索 ───────────────────────────

def test_seek_multihop_recall_incremental_sync_and_cli(tmp_path: Path):
    # 构造 4 份本地跨文档线索语料（模拟真实项目文档库）
    (tmp_path / "mna.md").write_text(
        "# 并购备忘录\n\n2026年5月，星辰集团正式全资收购了蓝海科技。\n",
        encoding="utf-8",
    )
    (tmp_path / "exec.md").write_text(
        "# 高管动态\n\n星辰集团原首席技术官张明远于7月离职，加入了盘古算子项目组。\n",
        encoding="utf-8",
    )
    (tmp_path / "noise.md").write_text(
        "# 行政通知\n\n本季度茶水间咖啡豆采购清单与会议室预约制度说明。\n",
        encoding="utf-8",
    )
    db_file = tmp_path / "test_mh.db"

    # 对比：单跳（hops=1） vs 两跳（hops=2）
    hop1_only = seek_multihop.multihop_search(
        "收购蓝海科技", tmp_path, max_results=10, hops=1, db_path=db_file,
    )
    hop2 = seek_multihop.multihop_search(
        "收购蓝海科技", tmp_path, max_results=10, hops=2, db_path=db_file,
    )

    h1_files = {Path(r["path"]).name for r in hop1_only["results"]}
    h2_files = {Path(r["path"]).name for r in hop2["results"]}

    assert "mna.md" in h1_files
    assert "exec.md" not in h1_files, "单跳不应直接命中不含『蓝海科技』的 exec.md"
    assert "exec.md" in h2_files, "两跳应通过桥接词『星辰集团』命中 exec.md"
    assert any(r["hop"] == 2 and "星辰集团" in r["via_term"] for r in hop2["results"])

    # 增量更新：修改 exec.md 并新增文件，索引应自动刷新
    (tmp_path / "exec.md").write_text(
        "# 高管动态更新\n\n星辰集团原首席技术官张明远现已转任极光内核总架构师。\n",
        encoding="utf-8",
    )
    hop2_updated = seek_multihop.multihop_search(
        "收购蓝海科技", tmp_path, max_results=10, hops=2, db_path=db_file,
    )
    assert any("极光内核" in r["snippet"] for r in hop2_updated["results"])

    # CLI 端到端测试：seek.py --multihop --json
    out_text, rc = seek.run_query(["收购蓝海科技", "--path", str(tmp_path), "--multihop", "--json"])
    assert rc == 0
    payload = json.loads(out_text)
    assert payload["engine"] == "fts5+multihop"
    assert any(Path(r["path"]).name == "exec.md" for r in payload["results"])


def test_seek_rank_graph_error_warns_once_and_clears_on_recovery(monkeypatch, capsys):
    """PageRank 失败时同类错误只告警一次，后续恢复成功时必须清零 last_graph_error。"""
    import seek_graph
    import seek_rank

    seek_rank.last_graph_error = None
    seek_rank._graph_error_warned.clear()
    rows = [
        ("/tmp/a.py", 1, "def alpha(): pass"),
        ("/tmp/b.py", 1, "def beta(): alpha()"),
    ]

    def _boom(_files):
        raise RuntimeError("graph boom")

    monkeypatch.setattr(seek_graph, "rank_files_by_pagerank", _boom)
    seek_rank.rank_rows(rows, "alpha", use_rrf=True)
    seek_rank.rank_rows(rows, "alpha", use_rrf=True)
    err_out = capsys.readouterr().err
    assert err_out.count("graph boom") == 1
    assert seek_rank.last_graph_error == "RuntimeError: graph boom"

    # 恢复成功后清零残留错误
    monkeypatch.setattr(seek_graph, "rank_files_by_pagerank", lambda files: {f: 0.5 for f in files})
    seek_rank.rank_rows(rows, "alpha", use_rrf=True)
    assert seek_rank.last_graph_error is None


def test_bridge_sub_queries_used_terms_aligned_after_dedup(monkeypatch):
    """去重剔除中间候选时，返回的 used_terms 必须与保留的 sub_queries 精确对齐。"""
    import research_expand as rexp

    monkeypatch.setattr(
        rexp,
        "activate_bridge_terms",
        lambda q, s, max_terms=4: [
            {"term": "TermA", "priority": 3.0},
            {"term": "TermB", "priority": 2.0},
            {"term": "TermC", "priority": 1.0},
        ],
    )
    monkeypatch.setattr(rexp, "_deduplicate_sub_queries", lambda cands: [cands[0], cands[2]])
    subs, used = rexp.build_bridge_sub_queries("anchor query", [{"title": "x", "snippet": "y"}], max_sub=3)
    assert [s["query"] for s in subs] == ["anchor query TermA", "anchor query TermC"]
    assert [u["term"] for u in used] == ["TermA", "TermC"]
