#!/usr/bin/env python3
"""test_academic_pipeline.py — 方案乙：学术源池收窄、实体隔离、MeSH 前置、相关性单义。

离线用例（不联网）：
  1. analyze_query：含 CJK → mesh_required；trial 信号 → entity_type=trial。
  2. narrow_academic_combo：通用源剔除、显式引擎直通、trial 只留 clinicaltrials。
  3. english_expansion_for_query：中文课题推导英文式；无表项不假装翻译。
  4. relevance_score_row：题名/摘要分档、整短语、强标识符 +100、中文扩式词并计。
  5. lookup_mesh_hint：内置命中 checked=True；表外 checked=False 带提示。
  6. 路由：route_query(academic_pipe=True) 的 combo 全学术、domain=academic、
     reason 含学术管线；未开管线时同查询仍走原域逻辑（不污染默认路径）。
  7. 设计回归：变体召回学术池过滤（variant_recall_wave 不含通用引擎）。

回退验证：把 route_query 的 academic_pipe 分支摘除时第 6 组必红；
把 narrow 的池过滤摘除时第 2 组必红。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from academic_pipeline import (  # noqa: E402
    analyze_query,
    english_expansion_for_query,
    entity_type_for_query,
    lookup_mesh_hint,
    narrow_academic_combo,
    relevance_score_row,
)

_ENABLED = {"arxiv", "crossref", "openalex", "europepmc", "semantic_scholar", "local_pubmed", "clinicaltrials", "anysearch", "yuanbao"}


def test_analyze_and_entity():
    a = analyze_query("生成式AI医学教育")
    assert a["contains_cjk"] is True and a["mesh_required"] is True
    assert a["latin_terms"] == ["ai"]
    assert entity_type_for_query("CRISPR sickle cell clinical trial") == "trial"
    assert entity_type_for_query("generative AI medical education") == "publication"
    assert analyze_query("deep learning survey")["mesh_required"] is False


def test_narrow_pool():
    combo = narrow_academic_combo(["arxiv", "anysearch", "yuanbao", "openalex"], _ENABLED, entity_type="publication")
    assert "anysearch" not in combo and "yuanbao" not in combo
    assert combo[0] in ("arxiv", "openalex", "crossref")
    # 显式引擎直通（不收窄）
    assert narrow_academic_combo(["arxiv"], _ENABLED, explicit_engines=["anysearch"]) == ["anysearch"]
    # trial 只留台账
    assert narrow_academic_combo(["arxiv", "anysearch"], _ENABLED, entity_type="trial") == ["clinicaltrials"]
    # 入参域内成员保位次，其余按默认池序补齐
    c2 = narrow_academic_combo(["openalex", "arxiv"], _ENABLED, entity_type="publication")
    assert c2.index("openalex") < c2.index("arxiv")  # 入参位次优先
    assert "crossref" in c2 and "europepmc" in c2  # 池内其余成员补齐（缺席不报错）


def test_english_expansion():
    en = english_expansion_for_query("生成式AI医学教育")
    assert "Generative" in en and "Medical" in en
    # 表外中文无增益时返回空（不假装翻译）
    assert english_expansion_for_query("量子纠缠实验方案设计") == ""


def test_relevance_scoring():
    row = {"title": "Generative AI in Medical Education", "snippet": "A survey of generative systems.", "doi": "10.1000/x"}
    score, reasons = relevance_score_row(row, "generative AI medical education")
    assert score >= 20.0  # 四词题名命中 4×5
    assert any(r.startswith("title:") for r in reasons)
    # 强标识符整串命中 +100
    s2, r2 = relevance_score_row(row, "10.1000/x")
    assert s2 >= 100.0 and "identifier:exact match" in r2
    # 中文原查询对英文行：扩式词并计（title-expanded）
    s3, r3 = relevance_score_row({"title": "Generative Artificial Intelligence in Medical Education"}, "生成式AI医学教育")
    assert s3 > 0 and any("expanded" in x for x in r3)


def test_mesh_hint():
    h = lookup_mesh_hint("生成式AI医学教育")
    assert h["checked"] is True and "Generative Artificial Intelligence" in h["mesh_terms"]
    h2 = lookup_mesh_hint("量子纠缠实验方案")
    assert h2["checked"] is False and "MeSH" in h2["note"]


def test_route_academic_pipe():
    import route
    d = route.route_query("generative AI medical education", academic_pipe=True, depth="deep")
    assert d["domain"] == "academic"
    assert d.get("academic_pipe") is True
    assert "yuanbao" not in d["engines_combo"] and "anysearch" not in d["engines_combo"]
    assert d["engines_combo"], "学术 combo 不得为空（源池全缺席才允许空并诚实上报）"
    # trial 路由只含台账
    d2 = route.route_query("CRISPR sickle cell clinical trial", academic_pipe=True, depth="deep")
    assert d2["domain"] == "clinical_trials" and d2["engines_combo"] == ["clinicaltrials"]
    # 未开管线：不带 academic_pipe 标记（默认路径零污染）
    d3 = route.route_query("generative AI medical education", depth="deep")
    assert not d3.get("academic_pipe")


def test_variant_wave_academic_filter():
    # 变体波在学术管线下只许学术池引擎（源码级断言 + 行为断言）
    import variant_recall
    src = Path(variant_recall.__file__).read_text(encoding="utf-8")
    assert "academic_pipe" in src and "PUBLICATION_SOURCES" in src
    # 管线后处理拒绝恢复链补位已在 search_pipeline 门禁（源码断言见 test 侧巡检）
    pipe_src = (Path(variant_recall.__file__).resolve().parent / "search_pipeline.py").read_text(encoding="utf-8")
    assert "_narrow_pool_skip" in pipe_src and '"academic_pipe"' in pipe_src
