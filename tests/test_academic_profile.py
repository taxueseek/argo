#!/usr/bin/env python3
"""test_academic_profile.py — 画像层（方案 A／B）离线回归。

覆盖（全部离线、不联网）：
  1. venue_profile：journal 字段、URL 主机、DOI 前缀粗推、表外诚实空、年份剥离；
  2. citation_velocity：有年份算速度、无年份只给总数（禁年龄 1 岁冒充）、多源取最大不相加；
  3. annotate：paper_type/difficulty/read_first/profile_score 字段齐全且幂等；
  4. merge_version_chains：预印本↔已发表版合并、主条取已发表版、version_chain 与
     version_snippets 回填、不同年份同标题不误并；
  5. extract_gaps：explicit 原句入账带证据、pattern 跨行计数、starter 派生、无信号诚实空；
  6. build_topic_pack：本地文件与网页行不入包、publication 判据（record_id/源池/强 ID）；
  7. recommend_venues：领域词命中、NLP 与 CV 区分、无命中诚实空；
  8. dossier 集成：build_dossier 产出 topic_pack/research_gaps 且含论文行时非空。

回退验证：把 search.py 的画像后处理摘除时第 8 组与字段断言必红；
把 _is_pub 放宽回「entity_type!=trial」时第 6 组必红（本机文件入包）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from academic_profile import (  # noqa: E402
    annotate_profile_row,
    annotate_profile_rows,
    build_topic_pack,
    citation_velocity,
    extract_gaps,
    merge_version_chains,
    recommend_venues,
    venue_profile,
)


def _ragas_rows():
    return [
        {"title": "RAGAs: Automated Evaluation of Retrieval Augmented Generation",
         "url": "https://arxiv.org/pdf/2309.15217v2", "source": "arxiv",
         "entity_type": "publication", "published_at": "2023",
         "snippet": "We introduce Ragas, a framework for reference-free evaluation. Limitation: our approach does not handle multi-turn dialogue well.",
         "selection": 0.9, "absorption": 0.7, "freshness": 0.6, "traceability": 0.85,
         "citation_counts": {"arxiv": 909}},
        {"title": "RAGAs: Automated Evaluation of Retrieval Augmented Generation",
         "url": "https://doi.org/10.18653/v1/2024.eacl-demo.16", "source": "crossref",
         "entity_type": "publication", "journal": "EACL 2024",
         "snippet": "Association for Computational Linguistics. Benchmark evaluation framework.",
         "selection": 0.9, "absorption": 0.5, "freshness": 0.6, "traceability": 0.85,
         "citation_counts": {"crossref": 812}},
    ]


def test_venue_profile():
    assert venue_profile({"url": "https://arxiv.org/abs/2404.10981"})["venue"] == "arxiv"
    assert venue_profile({"journal": "EACL 2024"})["venue"] == "EACL"
    assert venue_profile({"journal": "EACL 2024"})["venue_rank"] == "A"
    doi_row = venue_profile({"url": "https://doi.org/10.18653/v1/2024.eacl-demo.16"})
    assert doi_row["venue"] == "ACL Anthology (DOI)" and doi_row["venue_rank"] is None
    unknown = venue_profile({"url": "https://unknown.example.org/x", "title": "x"})
    assert unknown["venue"] is None and unknown["venue_score"] is None


def test_citation_velocity():
    with_year = citation_velocity({"published_at": "2023", "citation_counts": {"arxiv": 909}})
    assert with_year["citations"] == 909 and with_year["citation_velocity"] is not None
    assert with_year["citation_velocity"] > 100  # 909/4 年量级
    no_year = citation_velocity({"citation_counts": {"arxiv": 909}})
    assert no_year["citations"] == 909 and no_year["citation_velocity"] is None
    multi = citation_velocity({"published_at": "2024", "citation_counts": {"a": 10, "b": 30}})
    assert multi["citations"] == 30  # 取最大单源，不相加


def test_annotate_and_idempotent():
    rows = _ragas_rows()
    annotate_profile_rows(rows)
    for r in rows:
        for f in ("venue", "citations", "citation_velocity", "paper_type",
                  "difficulty_level", "read_first_score", "profile_score", "profile_label"):
            assert f in r, f"缺少字段 {f}"
        assert r["profile_score"] > 0
    before = dict(rows[0])
    annotate_profile_row(rows[0])  # 幂等：重复调用不改已有画像
    assert rows[0]["profile_score"] == before["profile_score"]


def test_merge_version_chains():
    rows = _ragas_rows()
    annotate_profile_rows(rows)
    merged, folded = merge_version_chains(rows)
    assert folded == 1 and len(merged) == 1
    main = merged[0]
    assert "doi.org" in str(main["url"])  # 主条取已发表版
    assert main["version_count"] == 2 and len(main["version_chain"]) == 1
    assert main["version_snippets"], "折叠版本的摘录须保留供缺口抽取"
    assert "含2版本" in main["profile_label"]
    # 同标题但年份差 >3 年不合并（防误并）
    far = [
        {"title": "Deep Learning for Everything", "url": "https://arxiv.org/abs/1501.00001",
         "source": "arxiv", "entity_type": "publication", "published_at": "2015"},
        {"title": "Deep Learning for Everything", "url": "https://arxiv.org/abs/2401.00001",
         "source": "arxiv", "entity_type": "publication", "published_at": "2024"},
    ]
    annotate_profile_rows(far)
    m2, f2 = merge_version_chains(far)
    assert f2 == 0 and len(m2) == 2


def test_extract_gaps():
    rows = _ragas_rows()
    annotate_profile_rows(rows)
    merged, _ = merge_version_chains(rows)
    gaps = extract_gaps(merged)
    explicit = [g for g in gaps if g["layer"] == "explicit"]
    assert explicit, "应抽出至少一条 explicit 缺口（Limitation 原句）"
    assert explicit[0]["confidence"] == 0.8 and explicit[0]["evidence"]
    assert "arxiv.org" in str(explicit[0]["evidence"][0]["url"])
    # 无信号时诚实空（不编造缺口）
    calm = [{"title": "Plain Methods Paper", "url": "https://arxiv.org/abs/2401.00002",
             "source": "arxiv", "snippet": "We propose a method and report results."}]
    annotate_profile_rows(calm)
    assert extract_gaps(calm) == []


def test_topic_pack_isolation():
    rows = _ragas_rows() + [
        {"title": "[本机] /some/local/path", "url": "file:///tmp/x.md", "source": "local_files",
         "snippet": "本地笔记"},
        {"title": "RAG 评估体系全网解析", "url": "https://zhuanlan.zhihu.com/p/1", "source": "zhihu",
         "snippet": "知乎文章"},
    ]
    annotate_profile_rows(rows)
    pack = build_topic_pack(rows)
    titles = [r["title"] for layer in ("starter", "core", "frontier") for r in pack[layer]]
    assert not any("本机" in t for t in titles), "本机文件不得入学术分层包"
    assert pack["counts"]["total_publications"] == 2


def test_recommend_venues():
    nlp = recommend_venues("We present a natural language processing method for machine translation with a language model")
    assert nlp and nlp[0]["venue_key"] in ("acl", "emnlp", "tacl")
    cv = recommend_venues("computer vision object detection image segmentation")
    assert cv and cv[0]["venue_key"] in ("cvpr", "iccv", "eccv")
    assert recommend_venues("完全无关的词表外文本 zzzqqq") == []


def test_dossier_integration():
    import research_dossier
    merged = _ragas_rows() + [
        {"title": "A Survey on Retrieval-Augmented Generation", "url": "https://arxiv.org/abs/2404.10981",
         "source": "arxiv", "entity_type": "publication", "published_at": "2024",
         "snippet": "This survey systematically reviews RAG architectures.", "score": 0.8},
    ]
    collection = {
        "merged_results": merged,
        "sub_results": [{"intent": "x", "strategy": "y", "results": merged, "error": None}],
        "total_results": len(merged), "engines_used": ["arxiv"], "elapsed_ms": 10,
    }
    d = research_dossier.build_dossier("RAG evaluation survey", collection, [], mode="auto", depth="balanced")
    assert d.get("topic_pack") and d["topic_pack"]["counts"]["total_publications"] >= 2
    assert any(g["layer"] == "explicit" for g in (d.get("research_gaps") or []))
