#!/usr/bin/env python3
"""test_identifier_verdict.py — 方案甲：强标识符识别/规范化、字段级核验、强 ID 去重。

离线用例（不联网）：violation 形态全部用内存 fixture 构造。
覆盖：
  1. detect_identifier：DOI/arXiv/显式 pmid:/PMCID/OpenAlex/NCT 纯串命中；无前缀
     纯数字（年份与 PMID 号段样）一律不命中（形态碰撞防线，防劫持普通查询）；
     含空格关键词、多标识符混排不命中（防绕过正常搜索）。
  2. canonical：DOI 去前缀小写、arXiv 去版本、PMCID/NCT/OpenAlex 大写。
  3. extract_identifiers_from_row：字段优先 + URL 补缺（PMC 页带 DOI 仍登记 pmcid）。
  4. verify_record 四态：verified / mismatch（张冠李戴） / not_found（actual=None）/
     manual_needed（期刊缺失与无期望字段）；作者 et al. 截断、单字母缩写、双序。
  5. deduplicate_by_url：强 ID 合并三页同篇、冲突不并、无年份不并、URL 重复仍并。
  6. search fastpath 门控：显式 engine、local_first、含空格混排均不拦截；
     纯标识符拦截时走 resolve（mock resolver），不进关键词管线。

回退验证（COMMIT_STANDARD 要求）：把 deduplicate_by_url 换回改前 URL-only 版本
时第 5 组用例必红；把 detect_identifier 置空时第 1、6 组必红。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import identifier as _id  # noqa: E402
from identifier import (  # noqa: E402
    canonical_arxiv,
    canonical_doi,
    canonical_identifier,
    detect_identifier,
    extract_identifiers_from_row,
)
from verdict import verify_record  # noqa: E402

_DEEP = {"title": "Deep learning", "authors": [{"family": "LeCun", "given": "Yann"}, {"family": "Bengio", "given": "Yoshua"}, {"family": "Hinton", "given": "Geoffrey"}], "year": "2015", "journal": "Nature", "doi": "10.1038/nature14539", "entity_type": "publication"}


def test_detect_pure_identifiers():
    assert detect_identifier("1706.03762")["type"] == "arxiv"
    assert detect_identifier("https://arxiv.org/abs/1706.03762v7")["canonical"] == "1706.03762"
    assert detect_identifier("10.1038/nature14539")["type"] == "doi"
    assert detect_identifier("10.1038/nature14539.")["canonical"] == "10.1038/nature14539"
    assert detect_identifier("doi:10.1038/nature14539")["type"] == "doi"
    assert detect_identifier("pmid:36812645")["type"] == "pmid"  # 显式前缀才判 PMID（纯数字禁单义）
    assert detect_identifier("PMC9931230")["type"] == "pmcid"
    assert detect_identifier("W4415849485")["type"] == "openalex"
    assert detect_identifier("NCT04443907")["type"] == "nct"
    assert detect_identifier("cs/0301012")["type"] == "arxiv"


def test_detect_rejects_non_identifiers():
    assert detect_identifier("2024") is None  # 年份不得当 PMID
    assert detect_identifier("36812645") is None  # 无前缀纯数字禁单义（PMID/A股同号段，防劫持）
    assert detect_identifier("600519") is None  # A 股代码不得被当 PMID 走学术快路径
    assert detect_identifier("generative AI medical education") is None
    assert detect_identifier("10.1038/nature14539 Large language models Smith 2024") is None  # 混排走检索管线
    assert detect_identifier("") is None
    assert detect_identifier("hello") is None


def test_canonical_forms():
    assert canonical_doi("https://doi.org/10.1038/NATURE14539.") == "10.1038/nature14539"
    assert canonical_arxiv("1706.03762v7") == "1706.03762"
    assert canonical_arxiv("arxiv:2405.19941") == "2405.19941"
    assert canonical_identifier("pmcid", "pmc9931230") == "PMC9931230"
    assert canonical_identifier("nct", "nct04443907") == "NCT04443907"
    assert canonical_identifier("openalex", "https://openalex.org/w4415849485") == "W4415849485"


def test_extract_identifiers_field_and_url():
    row = {"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9931230", "doi": "10.1371/journal.pdig.0000198"}
    ids = extract_identifiers_from_row(row)
    assert ids["doi"] == "10.1371/journal.pdig.0000198"
    assert ids["pmcid"] == "PMC9931230"  # 字段非空时 URL 补缺不得跳过
    assert extract_identifiers_from_row({"url": "https://pubmed.ncbi.nlm.nih.gov/36812645"})["pmid"] == "36812645"
    assert extract_identifiers_from_row({"url": "https://arxiv.org/abs/2405.19941"})["arxiv_id"] == "2405.19941"
    assert extract_identifiers_from_row({"url": "https://example.com/page"}) == {}


def test_verify_four_states():
    # 张冠李戴：DOI 真实存在但期望字段三项错 → mismatch（HTTP 200 也拦截）
    v = verify_record({"title": "Large language models for clinical diagnosis", "authors": ["Smith"], "year": 2024, "journal": "Nature"}, _DEEP)
    assert v["status"] == "mismatch"
    assert v["fields"]["title"]["status"] == "mismatch"
    assert v["fields"]["authors"]["status"] == "mismatch"
    assert v["fields"]["journal"]["status"] == "match"
    # 全对 → verified（姓氏期望 + et al. 截断不参与）
    v2 = verify_record({"title": "Deep learning", "authors": ["LeCun et al."], "year": 2015, "journal": "Nature"}, _DEEP)
    assert v2["status"] == "verified"
    # 查无 → not_found
    assert verify_record({"title": "X"}, None)["status"] == "not_found"
    # 预印本缺期刊 → manual_needed，不得 verified
    arxiv_rec = {"title": "Attention Is All You Need", "authors": [{"family": "Vaswani", "given": "Ashish"}], "year": "2017", "journal": "", "entity_type": "publication"}
    v3 = verify_record({"title": "Attention Is All You Need", "authors": ["Vaswani"], "year": 2017, "journal": "Nature"}, arxiv_rec)
    assert v3["status"] == "manual_needed"
    assert v3["fields"]["journal"]["status"] == "missing"
    # 无期望字段 → manual_needed
    assert verify_record({}, _DEEP)["status"] == "manual_needed"


def test_verify_author_forms():
    actual = {"title": "T", "authors": [{"family": "Hinton", "given": "Geoffrey"}], "year": "2012", "journal": "J", "entity_type": "publication"}
    assert verify_record({"authors": ["Hinton G."]}, actual)["fields"]["authors"]["status"] == "match"
    assert verify_record({"authors": ["Geoffrey Hinton"]}, actual)["fields"]["authors"]["status"] == "match"
    assert verify_record({"authors": ["Hinton, Geoffrey"]}, actual)["fields"]["authors"]["status"] == "match"
    assert verify_record({"authors": ["Smith"]}, actual)["fields"]["authors"]["status"] == "mismatch"


def test_dedupe_strong_id_three_pages():
    from search_rank import deduplicate_by_url
    title = "Performance of ChatGPT on USMLE"
    rows = [
        {"title": title, "url": "https://pubmed.ncbi.nlm.nih.gov/36812645", "source": "local_pubmed", "published_at": "2023-02-09"},
        {"title": title, "url": "https://pubmed.ncbi.nlm.nih.gov/36812645?dopt=Abstract", "source": "parallel_free", "published_at": "2023-02-09"},
        {"title": title, "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9931230", "source": "uapi", "doi": "10.1371/journal.pdig.0000198", "published_at": "2023-02-09"},
        {"title": "Other paper", "url": "https://example.com/a", "source": "x", "published_at": "2023-01-01"},
    ]
    out = deduplicate_by_url(rows)
    assert len(out) == 2
    assert out[0]["doi"] == "10.1371/journal.pdig.0000198"  # 合并时回填
    assert out[0]["pmid"] == "36812645"
    assert set(out[0]["sources"]) == {"local_pubmed", "parallel_free", "uapi"}


def test_dedupe_conflict_and_no_year_guards():
    from search_rank import deduplicate_by_url
    conflict = [
        {"title": "Same", "url": "https://a.example/1", "source": "x", "doi": "10.1000/a", "published_at": "2023-01-01"},
        {"title": "Same", "url": "https://b.example/2", "source": "y", "doi": "10.1000/b", "published_at": "2023-01-01"},
    ]
    assert len(deduplicate_by_url(conflict)) == 2  # DOI 不相交冲突不得误并
    no_year = [
        {"title": "Same Title", "url": "https://a.example/1", "source": "x"},
        {"title": "Same Title", "url": "https://b.example/2", "source": "y"},
    ]
    assert len(deduplicate_by_url(no_year)) == 2  # 无年份标题不得误并
    url_dup = [
        {"title": "One", "url": "https://example.com/x", "source": "x"},
        {"title": "One copy", "url": "https://example.com/x", "source": "y"},
    ]
    assert len(deduplicate_by_url(url_dup)) == 1  # 原 URL 去重行为保持


def test_fastpath_gating():
    import search as _search
    kw = dict(engine="auto", local_first=False, video_only=False, grok=False, force_search=False, input_kind="auto", n=5, mode="auto", depth="fast", tier="daily", kind="keyword", cache=None, timing=None, envelope=False)
    # 混排查询与年份不拦截
    assert _search._identifier_fastpath("10.1038/nature14539 Smith 2024", **kw) is None
    assert _search._identifier_fastpath("2024", **kw) is None
    # 显式 engine 与 local_first 不拦截（交给原管线）
    assert _search._identifier_fastpath("1706.03762", **{**kw, "engine": "arxiv"}) is None
    assert _search._identifier_fastpath("1706.03762", **{**kw, "local_first": True}) is None
    # 纯标识符拦截：mock resolver 返回权威记录，不触关键词管线
    fake = {"entity_type": "publication", "title": "Deep learning", "authors": [], "year": "2015", "journal": "Nature", "doi": "10.1038/nature14539", "url": "https://doi.org/10.1038/nature14539", "source": "crossref_or_openalex", "type": "journal-article"}
    with patch.object(_id, "resolve_identifier", return_value=fake):
        out = _search._identifier_fastpath("10.1038/nature14539", **kw)
    assert out is not None and out["count"] == 1 and out["results"][0]["title"] == "Deep learning"
    assert out["outcome"] == "ok" and out["identifier_resolve"]["status"] == "resolved"
    # 查无：诚实错误，不回退噪声
    with patch.object(_id, "resolve_identifier", side_effect=Exception("未查到")):
        out2 = _search._identifier_fastpath("10.1038/nature14539", **kw)
    assert out2 is not None and out2["count"] == 0 and out2["outcome"] == "error"
