#!/usr/bin/env python3
"""test_zero_dependency_discipline.py — local-seek 零依赖纪律门禁（2026-12-05）。

守的行为：seek_rank.py 自述「local-seek 不 import 兄弟子技能（零依赖纪律）」，
此前没有任何检查落到这条纪律上。seek_rank 曾用 parents[3] 反推主仓根、把主仓
scripts/ 塞进 sys.path 再 import concept_lookup：主仓检出里能跑，npm 分发副本里
被 except Exception 静默回落，同一份代码两种行为且都无观测。该分支连同词向量表
已删，本文件防回潮。

  1. scripts/ 下每个模块 import 的名字只允许标准库、兄弟模块与登记过的可选依赖
  2. 原由词向量表承担的领域词对齐由 _ZH_EN_ALIASES 承接（最终输出上实测：删表后
     领域词 15 条命中 10 → 3，并入后回到 10），并走通「中文查询命中英文文件名」
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import seek as s  # noqa: E402
import seek_rank as r  # noqa: E402

# 可选第三方依赖：缺席时对应功能关闭，不阻断主流程
_OPTIONAL_THIRDPARTY = {"pypinyin"}

DOMAIN_ALIASES = (
    ("天气", ("weather",)),
    ("音乐", ("music",)),
    ("电影", ("movie",)),
    ("法律", ("law",)),
    ("法规", ("law",)),
    ("论文", ("paper", "scholar")),
    ("新闻", ("news",)),
    ("行情", ("quote",)),
    ("地理", ("geo",)),
)


def _outside_imports() -> list[str]:
    """scripts/ 里 import 到标准库与兄弟模块之外的名字。"""
    siblings = {p.stem for p in SCRIPTS.glob("*.py")}
    stdlib = set(sys.stdlib_module_names)
    found = []
    for path in sorted(SCRIPTS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                root = name.split(".")[0]
                if root not in stdlib and root not in siblings and root != "__future__":
                    found.append(f"{path.name}:{node.lineno} import {name}")
    return found


@pytest.mark.skipif(not hasattr(sys, "stdlib_module_names"),
                    reason="需要 Python 3.10+ 的 sys.stdlib_module_names")
def test_scripts_import_only_stdlib_and_siblings():
    """import 面只允许标准库、兄弟模块与登记过的可选依赖。"""
    outside = [line for line in _outside_imports()
               if line.split(" import ", 1)[1].split(".")[0] not in _OPTIONAL_THIRDPARTY]
    assert not outside, "local-seek import 了标准库与兄弟模块以外的包:\n" + "\n".join(outside)


def test_domain_aliases_absorb_retired_vector_table():
    """原由主仓词向量表承担的领域词对齐由词表承接。"""
    for zh, ens in DOMAIN_ALIASES:
        assert r._ZH_EN_ALIASES.get(zh) == ens, f"词表缺/错: {zh}"


def test_domain_alias_ranks_english_filename_first(tmp_path: Path):
    """中文查询的池子里，文件名含对齐英文词的行排到前面。

    两个文件的命中行文本相同，字面分打平；靠 alpha 排序在前的 notes 文件
    本会凭路径次序占第一，对齐词元让 weather 文件反超。
    """
    (tmp_path / "alpha_notes.py").write_text("# 天气备注\n", encoding="utf-8")
    (tmp_path / "weather_api.py").write_text("# 天气备注\n", encoding="utf-8")
    text, rc = s.run_query(["天气", "--path", str(tmp_path), "--json"])
    assert rc == 0, f"查询被判失败: rc={rc}, out={text[:200]}"
    results = json.loads(text)["results"]
    assert results, "空结果"
    assert results[0]["path"].endswith("weather_api.py"), [
        item["path"].rsplit("/", 1)[-1] for item in results]
