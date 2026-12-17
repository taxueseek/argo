#!/usr/bin/env python3
"""test_doc_truth_gates.py — 文档真值漂移门禁（方案 C，2026-12-13）。

共同根因：同一事实在文档与代码各写一份，改一处漏另一处。本门禁只锁本轮
实测漂移过的三处，从代码/配置真源取数，不写死数字：

1. 通用兜底池：references/engines.md 列出的配置池成员必须等于
   config.yaml 的 general_fallback.engines（顺序不是优先级，不比序）；
   代码常量 GENERAL_FREE_FALLBACK 若在文档出现，其成员必须与常量一致。
2. local_search 子引擎：references/engines.md 的「N 个子引擎声明」必须等于
   sub-skills/local-search/config.yaml 的声明条数。
3. 子技能版本号：sub-skills/*/SKILL.md 的 version 必须等于仓库主版本
   （pyproject.toml），且不允许再出现与主版本拼接的历史版本号字符串。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

ENGINES_MD = ROOT / "references" / "engines.md"


def _repo_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    assert m, "pyproject.toml 读不出 version"
    return m.group(1)


def test_general_pool_doc_matches_config():
    """engines.md 的配置池成员集合必须与 config.yaml 一致。"""
    from config import load_config

    pool = (load_config().get("general_fallback") or {}).get("engines") or []
    doc = ENGINES_MD.read_text(encoding="utf-8")
    m = re.search(r"通用路径实际读配置池.*?deepseek_search`", doc, re.S)
    assert m, "engines.md 未找到通用兜底配置池成员段（标题或成员改动后需同步本门禁）"
    mentioned = set(re.findall(r"`([a-z0-9_]+)`", m.group(0)))
    missing = set(pool) - mentioned
    assert not missing, f"engines.md 配置池缺成员（config.yaml 有、文档没写）：{sorted(missing)}"


def test_general_fallback_constant_doc_matches():
    """engines.md 若提及 GENERAL_FREE_FALLBACK 成员，须与代码常量一致。"""
    from engine_policy import GENERAL_FREE_FALLBACK

    doc = ENGINES_MD.read_text(encoding="utf-8")
    for member in GENERAL_FREE_FALLBACK:
        assert f"`{member}`" in doc, (
            f"GENERAL_FREE_FALLBACK 成员 {member} 未在 engines.md 出现："
            "常量增减成员时须同步该节"
        )


def test_local_search_count_doc_matches_subskill():
    """engines.md 的子引擎计数必须等于子技能配置声明条数。"""
    doc = ENGINES_MD.read_text(encoding="utf-8")
    m = re.search(r"`local_search` 聚合，(\d+) 个子引擎声明", doc)
    assert m, "engines.md 未找到 local_search 计数（标题改动后需同步本门禁）"
    claimed = int(m.group(1))

    from yaml_load import load as _yaml_load

    cfg = _yaml_load(ROOT / "sub-skills" / "local-search" / "config.yaml") or {}
    engines = cfg.get("engines") or {}
    actual = len(engines)
    assert claimed == actual, (
        f"engines.md 声称 {claimed} 个子引擎声明，"
        f"sub-skills/local-search/config.yaml 实际 {actual} 条"
    )


def test_subskill_versions_match_repo():
    """子技能 SKILL.md 版本必须等于主版本，不允许历史版本字符串残留。"""
    ver = _repo_version()
    for skill_md in sorted(ROOT.glob("sub-skills/*/SKILL.md")):
        text = skill_md.read_text(encoding="utf-8")
        m = re.search(r"(?m)^version:\s*(\S+)\s*$", text[:2000])
        assert m, f"{skill_md.relative_to(ROOT)} 缺 version 前置字段"
        assert m.group(1) == ver, (
            f"{skill_md.relative_to(ROOT)} 版本 {m.group(1)} ≠ 主版本 {ver}："
            "升版时须同步子技能版本"
        )
        stale = re.findall(r"v\d+\.\d+\.\d+", text)
        bad = [s for s in stale if s[1:] != ver]
        assert not bad, (
            f"{skill_md.relative_to(ROOT)} 正文残留历史版本字符串 {bad}，"
            f"应统一为 v{ver} 或删去版本号"
        )


def test_settings_ui_lang_resolution_and_render(monkeypatch, tmp_path):
    """设置页语言：优先级 env > 文件 > 系统 > zh，五语渲染无中文泄漏（2026-12-13）。"""
    import locale
    import os

    import settings_page as sp

    # 隔离宿主 locale 与状态目录中的 ui-lang.txt，测试结果只取决于被测优先级。
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(locale, "getlocale", lambda *a, **k: (None, None))

    # 归一化
    assert sp._normalize_lang("en_US.UTF-8") == "en"
    assert sp._normalize_lang("ja-JP") == "ja"
    assert sp._normalize_lang("C") is None
    assert sp._normalize_lang("fr_FR") is None

    data = sp.collect()
    for lang in ("en", "ja", "ko", "es"):
        d2 = dict(data)
        d2["lang"] = lang
        d2["strings"] = sp._strings(lang)
        page = sp.render_html(d2)
        assert f'lang="{sp._LANG_HTML[lang]}"' in page
        assert sp._strings(lang)["settings"] in page
        assert "本设置页" not in page
        assert "使用日志总账" not in page

    # 默认（本测试进程 LANG 未设为支持语言时）必须回落 zh，保持历史行为
    saved = {k: os.environ.pop(k, None) for k in ("ARGO_UI_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")}
    try:
        assert sp.resolve_ui_lang() == "zh"
        os.environ["ARGO_UI_LANG"] = "en-US"
        assert sp.resolve_ui_lang() == "en"
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
