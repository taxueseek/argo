#!/usr/bin/env python3
"""test_merge_queue_hygiene_gate.py — 并发合并卫生与 Merge Queue 策略门禁。

本文件刻意不登记进 tests/gate_manifest.txt，而是以 `_gate.py` 命名由
tools/lint/gate_tests.py 自动发现纳入 pre-commit，直接验证「新增门禁测试
零共享清单修改」的并发防冲突设计真实生效。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TOOLS_LINT = ROOT / "tools" / "lint"
if str(TOOLS_LINT) not in sys.path:
    sys.path.insert(0, str(TOOLS_LINT))

import gate_tests  # noqa: E402
import merge_queue_policy as mqp  # noqa: E402

_ADR_NAME_RE = re.compile(r"^\d{8}-[a-z0-9][a-z0-9-]*\.md$")


def test_this_gate_is_auto_discovered_without_manifest_entry():
    """核心并发防冲突回归门：本测试不在 gate_manifest.txt，但必须自动进入生效集合。"""
    rel = "tests/test_merge_queue_hygiene_gate.py"
    manifest_entries = set(
        gate_tests.parse_manifest((ROOT / "tests" / "gate_manifest.txt").read_text(encoding="utf-8"))
    )
    assert rel not in manifest_entries, "本门禁应依赖命名自动发现，不该手写进 gate_manifest.txt"
    assert rel in set(gate_tests.resolve_gate_tests(ROOT)), (
        "tools/lint/gate_tests.py 未自动发现本门禁文件"
    )


def test_ci_enables_merge_group_without_paths_ignore():
    """CI 必须接通 merge_group 且不得配 paths-ignore（否则 Merge Queue 会永久挂起）。"""
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    trig = ci.get("on", ci.get(True))
    assert "merge_group" in trig, "ci.yml 缺少 merge_group 触发器，无法对 Merge Queue 精确 SHA 校验"
    mg = trig["merge_group"]
    if isinstance(mg, dict):
        assert "paths-ignore" not in mg and "paths" not in mg, (
            "merge_group 禁止配置 paths/paths-ignore，否则必需检查会被跳过导致队列卡死"
        )
    extras_if = (ci["jobs"]["extras"].get("if") or "")
    assert "merge_group" in extras_if, "extras 作业应排除 merge_group 以保持合并队列快路径"


def test_codeowners_covers_core_and_security_paths():
    """CODEOWNERS 必须覆盖核心高耦合路径与安全边界，防止绕过 solo 审查。"""
    co = ROOT / ".github" / "CODEOWNERS"
    assert co.is_file(), "缺少 .github/CODEOWNERS"
    text = co.read_text(encoding="utf-8")
    for required in (
        "/scripts/search_pipeline.py",
        "/scripts/route_domains.py",
        "/scripts/content_security.py",
        "/scripts/url_safety.py",
        "/scripts/recompute.py",
        "/.github/workflows/",
    ):
        assert required in text, f".github/CODEOWNERS 漏掉关键路径: {required}"


def test_adr_directory_follows_one_file_per_decision():
    """docs/adr/ 必须存在说明文档，且每份 ADR 按 YYYYMMDD-<slug>.md 独立落盘。"""
    adr_dir = ROOT / "docs" / "adr"
    assert (adr_dir / "README.md").is_file(), "缺少 docs/adr/README.md"
    adrs = [p.name for p in sorted(adr_dir.glob("*.md")) if p.name != "README.md"]
    assert adrs, "docs/adr/ 至少应包含一份已落地 ADR"
    bad = [name for name in adrs if not _ADR_NAME_RE.match(name)]
    assert not bad, f"ADR 文件名不符合 YYYYMMDD-<slug>.md 规范: {bad}"


def test_merge_queue_policy_classifies_solo_vs_batch_and_aggregate_docs():
    """反例 + 正例验证：普通隔离路径走 batch(<=3)，核心/安全边界强制 solo，聚合文档给告警。"""
    batch_dec = mqp.classify_paths([
        "engines/specs/new_source.yaml",
        "tests/test_new_source_gate.py",
        "docs/adr/20261230-new-engine.md",
    ])
    assert batch_dec.lane == "batch"
    assert batch_dec.max_batch_size == 3
    assert batch_dec.solo_triggers == []
    assert batch_dec.aggregate_doc_warnings == []

    solo_dec = mqp.classify_paths([
        "scripts/url_safety.py",
        "tests/test_url_safety_gate.py",
    ])
    assert solo_dec.lane == "solo"
    assert solo_dec.max_batch_size == 1
    assert solo_dec.solo_triggers == ["scripts/url_safety.py"]

    wf_solo = mqp.classify_paths([".github/workflows/ci.yml"])
    assert wf_solo.lane == "solo"

    doc_warn = mqp.classify_paths(["scripts/foo.py", "README.md", "docs/CHANGELOG.md"])
    assert doc_warn.lane == "batch"
    assert doc_warn.aggregate_doc_warnings == ["README.md", "docs/CHANGELOG.md"]
