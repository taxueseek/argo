#!/usr/bin/env python3
"""test_usage_doc_gates.py — 使用文档防漂移门禁。

「文档说的能力必须真存在，真存在的能力必须在文档里」：
  1. bin/argo 分发表每个命令都在 references/usage.md 有提及；
  2. usage.md 里 `argo <cmd>` 引用的命令必须真在分发表（防幻影命令）；
  3. usage.md 提到的 ARGO_* 开关必须代码实存（防幻影开关）。
命令的唯一事实=bin/argo 分发表；开关的唯一事实=源码扫描。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
USAGE = (REPO / "references" / "usage.md").read_text(encoding="utf-8")
_SWITCHES_PATH = REPO / "references" / "switches.md"
SWITCHES = _SWITCHES_PATH.read_text(encoding="utf-8") if _SWITCHES_PATH.is_file() else USAGE
BIN_ARGO = (REPO / "bin" / "argo").read_text(encoding="utf-8")


def _code_switches() -> set[str]:
    """扫描源码里实存的 ARGO_* 开关（开关的唯一事实）。

    历史 bug（2026-09-27 实测定位）：原实现是
        subprocess.run(["git", "grep", "-hoE", r'"ARGO_[A-Z_0-9]+"', ...])
    `git grep` **只搜索已跟踪文件**。新建的模块（当次改造拆出的
    scripts/rank_signals.py）在 `git add` 之前是 `??` 状态，门禁看不见它，
    于是把实存于代码的 ARGO_RELEVANCE_V2 / ARGO_COMPLETENESS_V2 /
    ARGO_DOMAIN_CONCENTRATION 判成「usage.md 写了代码里不存在的开关」——
    报错方向恰好与事实相反，把排查引向文档，实际病因在工作区暂存状态。

    换成 Python 自己的遍历：读的是**磁盘真实内容**，与 git 索引状态无关。
    附带两个好处：不必在跑测试前先 git add；`.pyc` 天然被排除（只认 .py）。
    遍历范围沿用原口径（scripts/ + bin/argo），`__pycache__` 显式跳过。

    2026-12-06 补两个漏网来源（原口径只扫 scripts/ 与 bin/argo，导致
    「双向锁定」实际是单向：引擎声明与子技能里的开关从不进表，文档漂移
    无人拦截）：
      - backends/env_passthrough.txt：由 sync_backends.py 从引擎声明派生的
        密钥/端点名单，是引擎侧 env key 的机器真源。用派生件而不是直接扫
        engines/specs/*.yaml，是因为 spec 注释里会出现历史拼写错误
        （unpaywall.yaml 的 `ARGO_ARGO_UNPAYWALL_EMAIL`），扫注释会把
        幻影开关塞进总表。
      - sub-skills/*/scripts/*.py：local-seek / ego-search 的开关实存处，
        只扫 scripts 不扫 tests，避免把测试专用变量算成产品开关。
    """
    out: set[str] = set()
    targets = [REPO / "scripts", REPO / "bin" / "argo", REPO / "bin" / "argo.js"]
    for target in targets:
        files = [target] if target.is_file() else sorted(target.rglob("*.py"))
        for f in files:
            if "__pycache__" in f.parts:
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            out.update(m.strip('"') for m in re.findall(r'"ARGO_[A-Z_0-9]+"', text))
            if f.suffix == ".js":
                out.update(re.findall(r'\benv\.(ARGO_[A-Z_0-9]+)\b', text))
    passthrough = REPO / "backends" / "env_passthrough.txt"
    if passthrough.is_file():
        for line in passthrough.read_text(encoding="utf-8").splitlines():
            name = line.strip()
            if name.startswith("ARGO_"):
                out.add(name)
    for f in sorted((REPO / "sub-skills").glob("*/scripts/*.py")):
        if "__pycache__" in f.parts:
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        out.update(m.strip('"') for m in re.findall(r'"ARGO_[A-Z_0-9]+"', text))
    return out


def _dispatch_commands() -> set[str]:
    """bin/argo 分发表（'命令': ("脚本", ...)）的唯一事实提取。

    命令名允许连字符（`local-image`）：提取正则不含 `-` 时，文档里的
    `argo local-image index` 会被截成 `local` 并报「幻影命令」——问题其实
    在提取规则比命名规则窄，不在文档。
    """
    return set(re.findall(r'"([a-z][a-z_-]*)":\s*\("', BIN_ARGO))


@pytest.mark.parametrize("name", ["argo.md", "argo-fetch.md"])
def test_installed_argo_slash_commands_do_not_reference_missing_scripts(name):
    """本机斜杠入口与 CLI 真源保持一致；未安装这些命令的环境跳过。"""
    path = Path.home() / ".claude" / "commands" / name
    if not path.is_file():
        pytest.skip("未安装 ~/.claude Argo 斜杠命令")
    text = path.read_text(encoding="utf-8")
    refs = re.findall(r"(?<![\w./])((?:\./)?scripts/[A-Za-z0-9_./-]+\.py)", text)
    missing = [ref for ref in refs if not (REPO / ref.removeprefix("./")).is_file()]
    assert missing == [], f"{path} 引用不存在的脚本：{missing}"
    if name == "argo-fetch.md":
        assert "scripts/fetch.py" not in text
        assert 'search.py "$ARGUMENTS"' not in text, "已知 URL 失败后不得降级为关键词热搜"


class TestUsageDocCommands(unittest.TestCase):
    def test_every_dispatch_command_is_documented(self):
        missing = {c for c in _dispatch_commands()
                   if c != "stats" and not re.search(rf"argo {c}\b", USAGE)}
        self.assertEqual(missing, set(),
                         f"分发表命令未在 usage.md 文档化（补命令节）：{missing}")

    def test_doc_commands_are_real(self):
        doc_cmds = set(re.findall(r"`?argo ([a-z][a-z_-]*)", USAGE))
        phantom = doc_cmds - _dispatch_commands()
        self.assertEqual(phantom, set(),
                         f"usage.md 引用了不存在的命令：{phantom}")


class TestUsageDocSwitches(unittest.TestCase):
    def test_doc_switches_exist_in_code(self):
        code_vars = _code_switches()
        doc_vars = set(re.findall(r"ARGO_[A-Z_0-9]+", USAGE + "\n" + SWITCHES))
        phantom = doc_vars - code_vars
        self.assertEqual(phantom, set(),
                         f"usage.md / switches.md 写了代码里不存在的开关：{phantom}")

    def test_switch_table_covers_code_vars(self):
        """代码新增开关必须入表（总表节双向锁定，防表外漂移）。"""
        code_vars = _code_switches()
        m = re.search(r"## 功能开关总表.*?(?=\n## |\Z)", SWITCHES, re.S)
        self.assertIsNotNone(m, "switches.md 缺「功能开关总表」节")
        table_vars = set(re.findall(r"ARGO_[A-Z_0-9]+", m.group(0)))
        self.assertEqual(code_vars - table_vars, set(),
                         f"代码有但总表未收录（表是唯一事实）：{code_vars - table_vars}")

    def test_switch_group_headers_match_row_counts(self):
        """分组标题的计数必须等于该组实际行数，总数行必须等于六组之和（2026-09-29）。

        实测漂移：「能力开关（30）」实际 33 行——新增开关只改了表格忘了
        标题，而标题数字不在双向锁定射程内（门禁只查集合成员）。计数是
        给人看的第一眼承诺，错它比少一行更难察觉（读者会以为自己看漏了）。
        总数行同理（2026-12-05 实测：写 140，六组之和 147，四笔增删开关的
        提交都沿用了旧基数）。
        """
        m = re.search(r"## 功能开关总表.*?(?=\n## |\Z)", SWITCHES, re.S)
        self.assertIsNotNone(m, "switches.md 缺「功能开关总表」节")
        bad = []
        header_total = 0
        for sec in re.split(r"\n### ", m.group(0))[1:]:
            title = sec.split("\n")[0]
            hm = re.match(r"(.+?)（(\d+)）", title)
            if not hm:
                continue
            rows = re.findall(r"^\| `ARGO_[A-Z_0-9]+`", sec, re.M)
            header_total += int(hm.group(2))
            if int(hm.group(2)) != len(rows):
                bad.append(f"{hm.group(1)}：标注 {hm.group(2)}，实际 {len(rows)}")
        self.assertEqual(bad, [], "分组标题计数与实际行数不符：\n  "
                         + "\n  ".join(bad))
        tm = re.search(r"(\d+)\s*个开关", m.group(0))
        if tm is not None:
            self.assertEqual(int(tm.group(1)), header_total,
                             f"总数行标注 {tm.group(1)} 个开关，六组标题之和 {header_total}")


class TestCommandOverviewGate(unittest.TestCase):
    """命令总览表与 bin/argo 分发表双向锁定（2026-10-12）。

    历史漂移：标题写 22、表内 23 行、分发表 24 个（`auth` 从未进总览表）——
    旧门禁只要求「命令在 usage.md 某处出现」，auth 有自己的命令节所以从没
    报红，标题计数与表行数则完全没人管（与开关组「标注 30、实际 33」同类，
    那次修了开关组、命令组照旧）。判据现在是：标题计数 = 表行数 = 分发表
    条目数，三者一致。
    """

    def _overview_rows(self) -> list[str]:
        m = re.search(r"## 命令总览（(\d+) 个.*?\n(.*?)(?=\n## |\Z)", USAGE, re.S)
        self.assertIsNotNone(m, "usage.md 缺「命令总览」节")
        return m, re.findall(r"^\| `argo ([a-z][a-z_-]*)`", m.group(2), re.M)

    def test_header_count_matches_rows(self):
        m, rows = self._overview_rows()
        self.assertEqual(int(m.group(1)), len(rows),
                         f"命令总览标注 {m.group(1)} 个，实际 {len(rows)} 行")

    def test_overview_covers_dispatch_exactly(self):
        _m, rows = self._overview_rows()
        self.assertEqual(set(rows), _dispatch_commands(),
                         "命令总览表与分发表不一致（多/少行都要修）")


if __name__ == "__main__":
    unittest.main()
