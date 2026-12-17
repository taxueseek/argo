#!/usr/bin/env python3
"""核心包与 DSH 插件的发布边界门禁（方案 B：边界拆分）。

旧口径：核心 npm 包的 files 写 `packages/dsh-plugin/` 整目录，连测试、类型与
构建脚本一起发，且与插件自己发布的白名单是两份各自维护的清单。
新口径：核心包对插件只发「插件自己发布的那一份」——白名单从插件 package.json
的 files 派生，核心 package.json 必须与之一致；插件入口声明的文件必须都在其中。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "packages" / "dsh-plugin"
PREFIX = "packages/dsh-plugin/"


def _core_entries() -> list[str]:
    files = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["files"]
    return [f for f in files if f.startswith(PREFIX)]


def _plugin_entries() -> list[str]:
    pj = json.loads((PLUGIN / "package.json").read_text(encoding="utf-8"))
    return [PREFIX + f for f in pj["files"]] + [PREFIX + "package.json"]  # package.json 恒随包发


def _shipped(entries: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in PLUGIN.rglob("*"):
        if not p.is_file() or "node_modules" in p.parts:
            continue
        rel = PREFIX + p.relative_to(PLUGIN).as_posix()
        for e in entries:
            if rel == e.rstrip("/") or (e.endswith("/") or (PLUGIN / e[len(PREFIX):]).is_dir()) and rel.startswith(e.rstrip("/") + "/"):
                out[rel] = p.stat().st_size
                break
    return out


def _norm(entries: list[str]) -> set[str]:
    return {e.rstrip("/") for e in entries}


def test_core_ships_exactly_what_plugin_publishes():
    assert _norm(_core_entries()) == _norm(_plugin_entries()), (
        "核心 package.json 的 packages/dsh-plugin/* 条目须与插件 package.json files 一致"
    )


def test_boundary_is_smaller_than_legacy_whole_dir():
    legacy = _shipped([PREFIX])
    new = _shipped(_core_entries())
    assert sum(new.values()) < sum(legacy.values())
    assert set(new) < set(legacy)
    leaked = [p for p in new if "/test/" in p or p.endswith(("tsconfig.json",)) or "/scripts/" in p or "/types/" in p]
    assert leaked == [], f"开发期文件不得随核心包发布: {leaked}"


def test_runtime_entrypoints_all_shipped():
    pj = json.loads((PLUGIN / "package.json").read_text(encoding="utf-8"))
    shipped = set(_shipped(_core_entries()))
    targets = [pj["main"]] + [v for v in pj["exports"].values() if isinstance(v, str)]
    targets.append(pj["dsh"]["bundle"]["patch"])
    missing = [t for t in targets if PREFIX + t.removeprefix("./") not in shipped]
    assert missing == [], f"入口文件未被核心包发布: {missing}"
    dsh_dir = PLUGIN / "dsh"
    for js in dsh_dir.glob("*.[jm]*s"):
        assert PREFIX + "dsh/" + js.name in shipped
