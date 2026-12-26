#!/usr/bin/env python3
"""test_zero_dependency_discipline.py — local-seek 零依赖纪律门禁（2026-12-05）。"""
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
_OPTIONAL_THIRDPARTY = {"pypinyin", "argo_rank"}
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
    # 2026-12-26 起 seek.py 的 FTS5 文档索引合并复用主仓 scripts/local_doc_index
    # （与 scripts/local_seek.py 同一真源），跨子技能目录的受信依赖登记在此；
    # 未登记的跨目录 import 仍会被这道门拦下。
    trusted_root_modules = {"local_doc_index"}
    # 2026-12-27 起 seek_time 复用主仓 scripts/time_utils 的时间窗判据（同一真源），
    # 避免 seek 子技能另写一套与主搜索漂移的日期解析。
    trusted_root_modules.add("time_utils")
    stdlib = set(sys.stdlib_module_names); found = []
    for path in sorted(SCRIPTS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import): names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module: names = [node.module]
            for name in names:
                root = name.split(".")[0]
                if root not in stdlib and root not in siblings and root not in trusted_root_modules and root != "__future__":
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
    """中文查询的池子里，文件名含对齐英文词的行排到前面。"""
    (tmp_path / "alpha_notes.py").write_text("# 天气备注\n", encoding="utf-8")
    (tmp_path / "weather_api.py").write_text("# 天气备注\n", encoding="utf-8")
    text, rc = s.run_query(["天气", "--path", str(tmp_path), "--json"])
    assert rc == 0, f"查询被判失败: rc={rc}, out={text[:200]}"
    results = json.loads(text)["results"]
    assert results, "空结果"
    assert results[0]["path"].endswith("weather_api.py"), [item["path"].rsplit("/", 1)[-1] for item in results]
