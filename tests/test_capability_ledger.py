#!/usr/bin/env python3
"""test_capability_ledger.py — 能力台账、DSH 单真源与确定性接线门禁。"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import capability_ledger  # noqa: E402
import route_policy  # noqa: E402
import sync_backends  # noqa: E402

_PENDING_AND_VERIFY = (
    "obis", "cn_ai_news", "crossref", "dblp", "docker_hub", "europepmc",
    "parallel", "you", "zhihu_hot_app",
    "fxtwitter", "nasa_images", "vam", "wallhaven", "reddit", "twitter",
    "weibo", "xiaohongshu", "hatena_bookmark", "qiita",
)


def _reported() -> dict[str, dict]:
    return {row["engine"]: row for row in capability_ledger.build_report()["engines"]}


def test_lifecycle_partition_is_mec_and_ordered():
    report = capability_ledger.build_report()
    rows = report["engines"]
    assert rows, "能力台账为空"
    names = [row["engine"] for row in rows]
    assert names == sorted(names) and len(names) == len(set(names))
    assert all(row["lifecycle"] in capability_ledger.LIFECYCLE_STATES for row in rows)
    counts = report["summary"]["by_lifecycle"]
    assert set(counts) == set(capability_ledger.LIFECYCLE_STATES)
    assert sum(counts.values()) == len(rows) == report["summary"]["total"]


def test_explicit_only_is_orthogonal_to_lifecycle():
    """explicit_only 是默认候选池标记：50 个声明源必须拆成 explicit + pattern 且对账一致。"""
    report = capability_ledger.build_report()
    rows = report["engines"]
    eo = [r for r in rows if r["explicit_only"]]
    split = report["summary"]["explicit_only"]
    assert split["total"] == len(eo)
    assert split["explicit"] == sum(1 for r in eo if r["lifecycle"] == "explicit")
    assert split["pattern"] == sum(1 for r in eo if r["lifecycle"] == "pattern")
    assert split["retired"] == sum(1 for r in eo if r["lifecycle"] == "retired")
    assert split["explicit"] + split["pattern"] + split["retired"] == split["total"]
    assert set(r["lifecycle"] for r in eo) <= {"explicit", "pattern", "retired"}
    for r in eo:
        if r["lifecycle"] == "pattern":
            assert r["mechanisms"], f"{r['engine']} 标为 pattern 却无确定性机制"
            assert "确定性" in r["reason"]
        elif r["lifecycle"] == "explicit":
            assert "仅 --engine" in r["reason"]


def test_pattern_seed_reaches_explicit_only_engine(monkeypatch):
    import engine_env
    import source_lifecycle

    monkeypatch.setattr(engine_env, "missing_env_for", lambda *a, **k: [])
    monkeypatch.setattr(source_lifecycle, "is_quarantined", lambda *a, **k: False)
    seeded = route_policy.pattern_seed_engines("10.1038/s41586-020-2649-2", "academic")
    assert "doi" in seeded
    rows = {r["engine"]: r for r in capability_ledger.build_report()["engines"]}
    assert rows["doi"]["explicit_only"] is True
    assert rows["doi"]["lifecycle"] == "pattern"


def test_wired_sources_are_no_longer_quarantined_or_dormant():
    from dormant_ledger import DORMANT_ALLOWLIST
    rows = _reported()
    for engine in _PENDING_AND_VERIFY:
        assert engine in rows, f"能力台账缺引擎 {engine}"
        row = rows[engine]
        assert row["lifecycle"] in ("auto", "pattern"), (
            f"{engine} 仍无法自动到达：{row['lifecycle']} / {row['reason']}")
        assert engine not in DORMANT_ALLOWLIST, f"{engine} 已可达，不应留在休眠台账"


def test_dormant_ledger_accounts_for_effective_slot_budget():
    from dormant_ledger import dormant_engines
    dormant = dormant_engines()
    for engine in ("obis", "fxtwitter", "twitter"):
        assert engine not in dormant, f"{engine} 实际在自动组合预算内，不应判休眠"


def test_pattern_seed_rules_are_wired_and_match():
    import engine_env
    import source_lifecycle
    cases = [
        ("crossref 文献元数据", "academic", "crossref"),
        ("dblp 论文", "academic", "dblp"),
        ("europepmc 临床研究", "medical", "europepmc"),
        ("人工智能 新闻", "chinese_tech_deep", "cn_ai_news"),
        ("docker hub 镜像", "package_search", "docker_hub"),
        ("知乎热榜", "hot_trending", "zhihu_hot_app"),
        ("parallel 搜索", "chinese_tech_deep", "parallel"),
        ("you.com 搜索", "news_realtime", "you"),
        ("微博 舆情", "social", "weibo"),
        ("NASA 图片", "astro_space", "nasa_images"),
        ("V&A 藏品", "art_museum", "vam"),
        ("wallhaven 壁纸", "image_search", "wallhaven"),
    ]
    old_missing = engine_env.missing_env_for
    old_quarantined = source_lifecycle.is_quarantined
    engine_env.missing_env_for = lambda engine_id, spec=None: []
    source_lifecycle.is_quarantined = lambda engine_id: False
    try:
        for query, domain, engine in cases:
            seeded = route_policy.pattern_seed_engines(query, domain)
            assert engine in seeded, f"{query} 未触发 {engine}：{seeded}"
    finally:
        engine_env.missing_env_for = old_missing
        source_lifecycle.is_quarantined = old_quarantined


def test_pattern_seed_checks_required_binary(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    spec = {"requires": [{"bin": "xhs"}]}
    assert route_policy._required_bins_ready(spec) is False
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/xhs")
    assert route_policy._required_bins_ready(spec) is True
    optional = {"requires": [{"bin": "rdt", "optional": True}]}
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert route_policy._required_bins_ready(optional) is True


def test_xiaohongshu_seed_only_when_cli_ready(monkeypatch):
    monkeypatch.setattr(route_policy, "_required_bins_ready", lambda spec: True)
    import engine_env
    import source_lifecycle
    old_missing = engine_env.missing_env_for
    old_quarantined = source_lifecycle.is_quarantined
    engine_env.missing_env_for = lambda engine_id, spec=None: []
    source_lifecycle.is_quarantined = lambda engine_id: False
    try:
        seeded = route_policy.pattern_seed_engines("小红书 测评", "social")
    finally:
        engine_env.missing_env_for = old_missing
        source_lifecycle.is_quarantined = old_quarantined
    assert "xiaohongshu" in seeded


def test_dsh_capability_surfaces_share_one_manifest():
    specs = sync_backends.load_dsh_env_specs()
    assert len(specs) >= 40
    assert sync_backends.check_capability_surfaces() == []
    names = [row["name"] for row in specs]
    specs_block = sync_backends.read_dsh_env_specs_block()
    toggles_block = sync_backends.read_dsh_env_toggles_block()
    assert re.findall(r"name: '(ARGO_[A-Z0-9_]+)'", specs_block) == names
    assert re.findall(r"name: '(ARGO_[A-Z0-9_]+)'", toggles_block) == names
    assert len(names) == len(set(names))


def test_capability_cli_json_contract(capsys):
    rc = capability_ledger.main(["--json", "--engine", "crossref"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["total"] >= 300
    assert [row["engine"] for row in payload["engines"]] == ["crossref"]
    row = payload["engines"][0]
    assert row["lifecycle"] in ("auto", "pattern")
    assert {"reason", "mechanisms", "missing_env", "missing_bins", "ready"} <= set(row)
