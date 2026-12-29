#!/usr/bin/env python3
"""test_agents_routing.py — AGENTS.md 路由表的机械一致性门禁。

## 为什么要这道门

AGENTS.md 是 agent 每次启动读的路由表。路由错了比没有路由更坏：agent 会按
一条不存在的路径去找文档，或者更糟——按旧路径改代码，而真源早已搬家。

argo 有过这类事故：`config.yaml` 的引擎声明迁到 `engines/specs/*.yaml` 时，
文档里的旧路径没同步更新；`docs/engines/` 60 份文档删除时，引用它们的地方
留下死链。路由表的意义就在于「动手前一定读到」，所以它自己必须先是对的。

本文件锁三件事：
  1. AGENTS.md 引用的文件路径都真实存在（死链即红）
  2. 提到的默认关开关都在 `references/usage.md` 的开关总表里（口径不漂移）
  3. 「不可回退的决定」清单覆盖 usage.md 里全部默认关开关（漏登即红）

回退测试：`test_agents_md_exists_and_is_loaded` 在**删掉 AGENTS.md 的旧状态**上
必须挂——文件不存在，断言直接失败。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS_MD = ROOT / "AGENTS.md"
_SWITCHES_MD = ROOT / "references" / "switches.md"
USAGE_MD = _SWITCHES_MD if _SWITCHES_MD.is_file() else (ROOT / "references" / "usage.md")

# 这些前缀的不是文件路径，是命令或变量名。
_NON_PATH_PREFIXES = ("http", "ARGO_", "pytest ", "bash ", "python3 ",
                      "scripts/sync", "scripts/link", "scripts/replay",
                      "scripts/matrix", "scripts/check")


def _mentioned_paths(text: str) -> set[str]:
    """从文本里抽「像文件路径」的反引号片段。"""
    out = set()
    for raw in re.findall(r"`([^`]+)`", text):
        token = raw.split("(")[0].strip()
        if not re.search(r"\.(md|py|yaml|yml|json|toml|sh)$", token):
            continue
        if token.startswith(_NON_PATH_PREFIXES) or "*" in token:
            continue
        out.add(token)
    return out


# 「默认关」的两种含义要分开：
#   1. 布尔能力开关（默认关 = 需要显式打开）——这些是拍过板的产品决定
#   2. 数值参数的默认值（默认 0.5 / 默认 0.85）——这些是调参，不是产品决定
# 第 2 类不该进「不可回退」清单：把阈值调一下不等于改变用户可见行为的方向。
# 判据：描述里写「默认关」的算能力开关；写「默认 <数字>」的算参数。
_PARAM_DEFAULT_RE = re.compile(r"默认\s*\d")


def _default_off_switches(usage_text: str) -> set[str]:
    """从 usage.md 开关总表抽「默认关」的**能力开关**（排除数值参数与反向项）。

    三种情况要分开：
      1. 「默认关；=1 开启」        → 能力开关，**进**不可回退清单
      2. 「默认开；测试环境默认关」  → 反向项（默认开，只是测试时关），**不进**
      3. 「默认 0.5 / 默认 0.2s」   → 数值参数，**不进**

    把第 2、3 类算进来会让清单变成「所有非默认值」的大杂烩，反而看不出哪些
    是拍过板的产品决定。
    """
    out = set()
    for name, desc in re.findall(r"^\| `([A-Z_]+)` \|[^|]+\|([^|]+)\|$",
                                 usage_text, re.M):
        if "默认关" in desc and "默认开" not in desc:
            out.add(name)
        elif re.search(r"默认\s*0[；;，,（(]", desc) and "默认开" not in desc:
            # 「默认 0（阻止…）」形态：0 是开关的关态，不是数值
            out.add(name)
    return out


def test_agents_md_exists_and_is_loaded():
    """回退测试：AGENTS.md 不存在时这条挂——路由表没了，agent 无从路由。"""
    assert AGENTS_MD.exists(), "AGENTS.md 缺失：agent 启动时读不到路由表"
    text = AGENTS_MD.read_text(encoding="utf-8")
    assert len(text) > 500, "AGENTS.md 过短，像是占位文件"


def test_agents_md_paths_resolve():
    """AGENTS.md 引用的文件路径必须真实存在——死链即红。"""
    missing = sorted(p for p in _mentioned_paths(
        AGENTS_MD.read_text(encoding="utf-8"))
        if not (ROOT / p).exists())
    assert not missing, f"AGENTS.md 引用了不存在的路径: {missing}"


def test_agents_md_covers_core_docs():
    """路由表必须覆盖核心文档，漏一个方向 agent 就会走错。"""
    text = AGENTS_MD.read_text(encoding="utf-8")
    for doc in ("docs/COMMIT_STANDARD.md", "docs/ADDING_NEW_ENGINE.md",
                "references/operations.md", "references/engines.md",
                "references/architecture.md", "docs/RELEASING.md",
                "scripts/engine_states.py", "scripts/badcase_ledger.py",
                "docs/LEDGERS.md"):
        assert doc in text, f"AGENTS.md 缺路由: {doc}"


def test_agents_md_switches_are_real():
    """AGENTS.md 提到的开关必须在 usage.md 开关总表里——口径不漂移。"""
    ag = AGENTS_MD.read_text(encoding="utf-8")
    usage = USAGE_MD.read_text(encoding="utf-8")
    switches = set(re.findall(r"`(ARGO_[A-Z_]+)`", ag))
    assert switches, "该从 AGENTS.md 抽到开关名"
    missing = sorted(s for s in switches if s not in usage)
    assert not missing, f"AGENTS.md 提到 usage.md 里没有的开关: {missing}"


def test_all_default_off_switches_are_listed():
    """usage.md 里每个默认关开关都该在 AGENTS.md 的不可回退清单里。

    回退测试：把 AGENTS.md 里的开关清单删空，这条会挂。漏登的后果是 agent
    以为某个默认关的开关可以随便改，而它其实是拍过板的产品决定。
    """
    ag = AGENTS_MD.read_text(encoding="utf-8")
    off = _default_off_switches(USAGE_MD.read_text(encoding="utf-8"))
    assert off, "该从 usage.md 抽到默认关开关"
    missing = sorted(s for s in off if s not in ag)
    assert not missing, (
        f"这些默认关开关未登记进 AGENTS.md 的不可回退清单: {missing}")


def test_agents_md_points_to_commit_standard_not_inline_rules():
    """AGENTS.md 只写路由不写规则：提交规范必须指向 COMMIT_STANDARD.md。

    判据：AGENTS.md 里出现「跑了 / 在 commit / 未跑」三段式说明时，同一份文本
    里必须出现 COMMIT_STANDARD.md 的引用——否则就是把规则抄进了路由表，
    两份真源会各自漂移。
    """
    text = AGENTS_MD.read_text(encoding="utf-8")
    mentions_segments = all(s in text for s in ("跑了", "在 commit", "未跑"))
    if mentions_segments:
        assert "docs/COMMIT_STANDARD.md" in text, (
            "AGENTS.md 写了提交规范三段式，必须同时引用 docs/COMMIT_STANDARD.md，"
            "不要把规则抄进路由表"
        )


# ── AGENTS.md 禁止手写易漂移计数（去双真源 + 防并发撞车）────────────────────
#
# 2026-12-29 并发治理改造：此前 AGENTS.md 手写「N 个 pytest 文件」与「当前 N 个」
# 已停用引擎数，任何并行分支新增门禁测试或停用引擎时都会撞在 AGENTS.md 同一行。
# 现改为单真源原则：快门禁数由 pre-commit 运行时打印，已停用数由 ENGINE_CATALOG.md
# 唯一声明；本门禁反向禁止易漂移计数回流到 AGENTS.md。

_HOOK_PYTEST_FILE = re.compile(r"^(tests/test_[a-z_0-9]+\.py)$")
_AGENTS_COUNT = re.compile(r"(?:`bash scripts/pre-commit`（(\d+) 个 pytest 文件|(\d+)\s*条\s*8 片并行)")


def _listed_pytest_files(manifest_text: str) -> set[str]:
    """tests/gate_manifest.txt 文本里的 pytest 文件条目（去重）。

    忽略注释行与空行；skip 豁免是注释形态，天然不计入。
    口径只认 pytest：node 测试与 `scripts/sync_backends.py --check` 不算。
    """
    entries = set()
    for raw in manifest_text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            assert _HOOK_PYTEST_FILE.match(line), \
                f"manifest 条目形态漂移（整行必须是一个 tests/ 路径）: {line}"
            entries.add(line)
    return entries


def _hardcoded_pytest_counts(agents_text: str) -> list[int]:
    """提取 AGENTS.md 中残留的手写快门禁条数。"""
    return [int(g1 or g2) for g1, g2 in _AGENTS_COUNT.findall(agents_text)]


def test_agents_md_has_no_hardcoded_precommit_file_count():
    """AGENTS.md 不得手写快门禁文件数，避免多分支新增门禁测试时必撞同一行。"""
    manifest = ROOT / "tests" / "gate_manifest.txt"
    assert manifest.is_file(), "缺 tests/gate_manifest.txt——快门禁清单无真源"
    listed = _listed_pytest_files(manifest.read_text(encoding="utf-8"))
    assert listed, "gate_manifest 条目解析为空——manifest 形态漂移了"
    hardcoded = _hardcoded_pytest_counts(AGENTS_MD.read_text(encoding="utf-8"))
    assert not hardcoded, (
        f"AGENTS.md 残留手写快门禁计数 {hardcoded} —— 请移除数字，由 scripts/pre-commit 运行时打印"
    )


def test_precommit_count_gate_has_teeth():
    """自检：判据必须能抓出回流的手写计数，否则恒真等于没检查。"""
    sample = (
        "# gate_manifest.txt\n"
        "# skip tests/test_slow.py 性能基准，CI 兜底\n"
        "\n"
        "tests/test_a.py\n"
        "tests/test_b.py\n"
        "tests/test_a.py\n"
    )
    assert _listed_pytest_files(sample) == {"tests/test_a.py", "tests/test_b.py"}, \
        "清单解析把重复项、注释行或豁免行算错了"
    assert "tests/test_slow.py" not in _listed_pytest_files(sample)

    assert _hardcoded_pytest_counts("`bash scripts/pre-commit`（2 个 pytest 文件）") == [2]
    assert _hardcoded_pytest_counts("189 条 8 片并行") == [189]
    assert _hardcoded_pytest_counts("`bash scripts/pre-commit`（动态打印条数）") == []


# ── 已停用引擎数防回流检查 ──────────────────────────────────────────────────

_DISABLED_DECL = re.compile(r"已停用的引擎.*?当前\s*(\d+)\s*个")
_CATALOG_DISABLED = re.compile(r"已停用\s*(\d+)\s*个")


def _hardcoded_disabled_counts(agents_text: str) -> list[int]:
    return [int(c) for c in _DISABLED_DECL.findall(agents_text)]


def _catalog_disabled_count() -> int:
    """真源：docs/ENGINE_CATALOG.md 的「已停用 N 个」。"""
    text = (ROOT / "docs" / "ENGINE_CATALOG.md").read_text(encoding="utf-8")
    m = _CATALOG_DISABLED.search(text)
    assert m, "docs/ENGINE_CATALOG.md 里找不到「已停用 N 个」"
    return int(m.group(1))


def test_agents_md_has_no_hardcoded_disabled_engine_count():
    """AGENTS.md 只指向 docs/ENGINE_CATALOG.md，不再手抄「当前 N 个」。"""
    assert _catalog_disabled_count() > 0, "catalog 解析出的已停用数为 0，形态可能漂移"
    hardcoded = _hardcoded_disabled_counts(AGENTS_MD.read_text(encoding="utf-8"))
    assert not hardcoded, (
        f"AGENTS.md 残留手写已停用引擎数 {hardcoded} —— 真源在 docs/ENGINE_CATALOG.md，不要抄第二份"
    )


def test_disabled_count_gate_has_teeth():
    """自检：判据能识别回流的「当前 N 个」，否则恒真等于没检查。"""
    assert _hardcoded_disabled_counts("已停用的引擎（当前 12 个）") == [12]
    assert _hardcoded_disabled_counts("已停用的引擎：唯一真源见 docs/ENGINE_CATALOG.md") == []
    assert _catalog_disabled_count() > 0, "catalog 解析出的已停用数为 0，形态可能漂移"
