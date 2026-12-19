"""tests/test_release_p0_p1.py — 发版流程 P0/P1 增强单元测试（覆盖范围/红线/单源派生/JSON审计）。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import release  # noqa: E402
import release_audit  # noqa: E402


def test_leakage_scanner_blocks_paths_and_internal_details():
    bad_note = (
        "# Argo v2.19.0\n\n"
        "- 修复 /Users/alice/dev/argo 下的路径问题\n"
        "- 新增 scripts/seek_graph.py 与 `_expand_identifiers`\n"
        "- 优化 bm25(content, 5.0, 3.0, 1.0) 查询\n"
    )
    hits = release_audit.scan_text_leakage(bad_note, "docs/RELEASE_NOTES_v2.19.0.md")
    assert len(hits) == 4
    assert any("绝对路径" in h for h in hits)
    assert any("内部脚本路径" in h for h in hits)
    assert any("内部私有符号" in h for h in hits)
    assert any("底层实现参数" in h for h in hits)


def test_leakage_scanner_allows_clean_user_facing_notes():
    clean_note = (
        "<!-- 注释里的 scripts/foo.py 不应误报 -->\n"
        "# Argo v2.19.0\n\n"
        "## Highlights (English / TL;DR)\n\n"
        "- **What's New**: Added `--yaml` compact output (-40% size) and `--block` one-hop reads (-47.5% latency).\n"
    )
    hits = release_audit.scan_text_leakage(clean_note, "docs/RELEASE_NOTES_v2.19.0.md")
    assert hits == []


def test_leakage_gate_skips_legacy_v2_18_0():
    root = Path(__file__).resolve().parent.parent
    assert release_audit.scan_release_leakage(root, "2.18.0", release.README_LANGS) == []


def test_sync_from_release_notes_idempotent():
    with tempfile.TemporaryDirectory() as d:
        r = Path(d)
        (r / "docs").mkdir()
        (r / "docs/RELEASE_NOTES_v2.19.0.md").write_text(
            "# Argo v2.19.0\n\n"
            "## Highlights (English / TL;DR)\n\n"
            "- **What's New**: Compact YAML output and faster local code search.\n\n"
            "---\n\n"
            "# Argo v2.19.0 发布说明（中文）\n\n"
            "**版本**：2.19.0\n"
            "**定位**：本地搜索精度提速 + Agent 紧凑输出\n\n"
            "## 这次更新有什么（通俗版）\n\n"
            "- **本地搜索更快更准**：跨词符号检索 0.55 ms 命中\n"
            "- **紧凑 YAML**：输出体积减少 40%+\n",
            encoding="utf-8",
        )
        (r / "docs/CHANGELOG.md").write_text(
            "# Argo 变更日志\n\n## v2.18.0\n\n**定位**：旧版\n",
            encoding="utf-8",
        )
        (r / "README.md").write_text(
            "### v2.18.0: Old\n\n| **v2.18.0** | Old |\n",
            encoding="utf-8",
        )
        (r / "README.zh.md").write_text(
            "### v2.18.0：旧版\n\n| **v2.18.0** | 旧版 |\n",
            encoding="utf-8",
        )
        langs = ("README.md", "README.zh.md")
        acts1 = release_audit.sync_from_release_notes(r, "2.19.0", langs, dry=False)
        assert any("派生插入 ## v2.19.0" in a for a in acts1)
        assert "## v2.19.0" in (r / "docs/CHANGELOG.md").read_text(encoding="utf-8")
        readme_en = (r / "README.md").read_text(encoding="utf-8")
        readme_zh = (r / "README.zh.md").read_text(encoding="utf-8")
        assert "### v2.19.0:" in readme_en
        assert "| **v2.19.0** |" in readme_zh
        # 旧版 RELEASE_NOTES 会随发版移出 npm 包，历史摘要只链接始终入包的 CHANGELOG。
        assert "docs/RELEASE_NOTES_v2.19.0.md" not in readme_en
        assert "docs/RELEASE_NOTES_v2.19.0.md" not in readme_zh

        # 二次执行幂等跳过
        acts2 = release_audit.sync_from_release_notes(r, "2.19.0", langs, dry=False)
        assert all("跳过" in a for a in acts2)


def test_check_json_report_on_real_repo(capsys):
    rc = release.main(["check", "--json"])
    out = capsys.readouterr().out
    report = json.loads(out)
    assert report["version"] == release.current_version(release.ROOT)
    assert "coverage" in report
    assert isinstance(report["coverage"]["commits_since_tag"], int)
    assert report["coverage"]["commits_since_tag"] >= 0
    assert "gates" in report
    assert rc in (0, 1)


def test_external_credits_draft_and_release_notes_gate(tmp_path, monkeypatch):
    """外部贡献者（Co-authored-by/Thanks-to/Author）必须出现在草稿与发版门禁中。"""
    fake_credits = {
        "base_tag": "v2.19.0",
        "contributors": ["antonio-amore-akiki", "OMSociety"],
        "refs": ["PR #59", "PR #57"],
    }
    draft = release_audit.render_commit_draft({
        "base_tag": "v2.19.0",
        "commit_count": 2,
        "groups": {"公网搜索与 CLI": ["7fdacfb fix(research): ..."]},
        "external_credits": fake_credits,
    })
    assert "@antonio-amore-akiki" in draft
    assert "@OMSociety" in draft
    assert "PR #59" in draft

    # 仅写在 HTML 注释里不算致谢，正文缺失必须拦截
    (tmp_path / "docs").mkdir()
    notes_file = tmp_path / "docs/RELEASE_NOTES_v2.20.0.md"
    notes_file.write_text(
        "<!-- @antonio-amore-akiki @OMSociety -->\n# Argo v2.20.0\n\n## Highlights\n- Bug fixes\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(release_audit, "collect_external_credits", lambda _r: fake_credits)
    missing = release_audit.check_external_credits_in_notes(tmp_path, "2.20.0")
    assert len(missing) == 1
    assert "@antonio-amore-akiki" in missing[0] and "@OMSociety" in missing[0]

    # 正文补齐致谢后放行
    notes_file.write_text(
        "# Argo v2.20.0\n\n## Acknowledgments\n- Thanks to @antonio-amore-akiki (PR #59) and @OMSociety (PR #57).\n",
        encoding="utf-8",
    )
    assert release_audit.check_external_credits_in_notes(tmp_path, "2.20.0") == []

    # 历史版本 <= 2.19.0 不溯及既往
    assert release_audit.check_external_credits_in_notes(tmp_path, "2.19.0") == []


def test_external_credits_gate_catches_remote_only_author(tmp_path, monkeypatch):
    """远端才有的署名（Issue/PR 作者）也必须被门禁逮到——近两版同根因漏署名。

    本地扫描永远查不到：合入提交的作者是维护者本人，外部作者只存在于
    GitHub 的 Issue/PR。故门禁除了本地贡献者，还须对提交/草稿里引用的
    编号经 gh 反查作者；正文只写条目号、不写该登录名时必须拦截。
    本用例用假远端表驱动同一函数作回退验证：去掉远端层即应放行漏署名。
    """
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/RELEASE_NOTES_v2.30.0.md").write_text(
        "# Argo v2.30.0\n\n## English\n- Fixed per Issue #87 and PR #88 / PR #89.\n\n## 中文\n- 已按 Issue #87 与 PR #88、PR #89 落实。\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(release_audit, "collect_external_credits",
                        lambda _r: {"base_tag": "v2.29.0", "contributors": [], "refs": ["Issue #87"]})
    monkeypatch.setattr(release_audit, "_latest_tag", lambda _r: "v2.29.0")
    monkeypatch.setattr(release_audit, "_github_ref_authors",
                        lambda _r: {87: "OMSociety", 88: "OMSociety", 89: "OMSociety"})
    missing = release_audit.check_external_credits_in_notes(tmp_path, "2.30.0")
    assert len(missing) == 1 and "@OMSociety" in missing[0], missing
    # 正文补齐该登录名后放行
    p = tmp_path / "docs/RELEASE_NOTES_v2.30.0.md"
    p.write_text(p.read_text(encoding="utf-8") + "\n- Thanks to @OMSociety.\n", encoding="utf-8")
    assert release_audit.check_external_credits_in_notes(tmp_path, "2.30.0") == []


def test_external_credits_gate_skips_already_released_version(tmp_path, monkeypatch):
    """已发布版本不用发布后的贡献者倒查说明：发版后到下次 bump 之间门禁必须绿。

    bump 是发版链第一步（docs/RELEASING.md），所以上一版已发、下一版未 bump
    是常态窗口；若不按最新 tag 设闸，窗口内每来一位外部贡献者就会让已发布版本
    的说明「缺致谢」而常红。
    """
    fake_credits = {"base_tag": "v2.21.0", "contributors": ["Cursor"], "refs": []}
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/RELEASE_NOTES_v2.21.0.md").write_text(
        "# Argo v2.21.0\n\n## Acknowledgments\n- Thanks to @OMSociety.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(release_audit, "collect_external_credits", lambda _r: fake_credits)
    # 版本号等于最新 tag：已发布，跳过（不因发布后的 @Cursor 倒查）
    monkeypatch.setattr(release_audit, "_latest_tag", lambda _r: "v2.21.0")
    assert release_audit.check_external_credits_in_notes(tmp_path, "2.21.0") == []
    # 版本号高于最新 tag：未发布，照常核查
    monkeypatch.setattr(release_audit, "_latest_tag", lambda _r: "v2.20.0")
    missing = release_audit.check_external_credits_in_notes(tmp_path, "2.21.0")
    assert len(missing) == 1 and "@Cursor" in missing[0]


def _incomplete_history_reason(root: Path, base_tag: str) -> str | None:
    """返回历史不完整的原因；历史完整返回 None。

    仅靠 `git log tag..HEAD` 的退出码不够：浅检出里该命令可能成功但范围被截断，
    从而把「本地历史不完整」误报成「缺少外部贡献者」。
    """
    shallow = release_audit._git(root, "rev-parse", "--is-shallow-repository")
    if shallow.returncode == 0 and shallow.stdout.strip() == "true":
        return "浅检出（is-shallow-repository=true）"
    ancestor = release_audit._git(root, "merge-base", "--is-ancestor", base_tag, "HEAD")
    if ancestor.returncode != 0:
        return f"{base_tag} 不在 HEAD 祖先链上（浅检出或历史不完整）"
    return None


def test_real_repo_collect_external_credits_finds_pr59_coauthor():
    """真实仓库 v2.19.0..HEAD 应自动识别出 PR #59 的 Co-authored-by 贡献者。

    base_tag 显式钉住 v2.19.0：默认的「最新 tag..HEAD」在 tag 打出后塌缩为空，
    断言会随发版状态假红。浅检出（CI 默认 fetch-depth=1，无 tag）取不到跨 tag
    历史时跳过；正式发版工作流已在 checkout 打开 fetch-depth: 0，门禁在 CI 真跑。
    """
    reason = _incomplete_history_reason(release.ROOT, "v2.19.0")
    if reason:
        pytest.skip(f"git 跨 tag 历史不可达：{reason}")
    probe = release_audit._git(
        release.ROOT, "log", "v2.19.0..HEAD", "--oneline", "-1"
    )
    if probe.returncode != 0:
        pytest.skip("git 跨 tag 历史不可达：v2.19.0..HEAD")
    credits = release_audit.collect_external_credits(release.ROOT, base_tag="v2.19.0")
    assert "antonio-amore-akiki" in credits["contributors"]
    assert "PR #59" in credits["refs"]


def test_incomplete_history_detects_shallow_clone(tmp_path, monkeypatch):
    """浅检出即使 `git log tag..HEAD` 成功，也必须被识别为历史不完整。

    隔离外层 GIT_* 环境：调用方若以 `--git-dir/--work-tree` 跑测试，
    `git clone` 会继承它们并把目标仓的 core.worktree 写成外层临时目录，
    进而污染外层仓库配置（2026-12-19 实测主仓 .git/config 被写坏）。
    """
    import os
    import subprocess

    for _var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE"):
        monkeypatch.delenv(_var, raising=False)
    _clean_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    origin = tmp_path / "origin"
    origin.mkdir()

    def git(cwd, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=cwd, capture_output=True, text=True, check=True, env=_clean_env,
        )

    git(origin, "init", "-q")
    (origin / "a.txt").write_text("a\n", encoding="utf-8")
    git(origin, "add", "a.txt")
    git(origin, "commit", "-qm", "one")
    git(origin, "tag", "v2.19.0")
    (origin / "a.txt").write_text("b\n", encoding="utf-8")
    git(origin, "commit", "-qam", "two")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth=1", origin.as_uri(), str(shallow)],
        capture_output=True, text=True, check=True, env=_clean_env,
    )
    assert _incomplete_history_reason(shallow, "v2.19.0") is not None
    assert _incomplete_history_reason(origin, "v2.19.0") is None


def test_notes_template_conformance_blocks_old_structure():
    """v2.20.0 起发布说明只认双语新模板：旧结构标记（广播段/Highlights/中文 H1）必须拦截。"""
    assert release_audit.check_notes_template_conformance(release.ROOT, "2.20.0") == []

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        docs = root / "docs"
        docs.mkdir()
        notes = docs / "RELEASE_NOTES_v2.21.0.md"
        old_style = (
            "# Argo v2.21.0\n\n## Highlights (English / TL;DR)\n\n- x\n\n---\n\n"
            "# Argo v2.21.0 发布说明（中文）\n\n**版本**：2.21.0\n\n"
            "## 这次更新有什么（通俗版）\n\n- y\n\n"
            "## 社区广播模板（Broadcast Snippets）\n\n**X / Twitter (280 chars)**:\n"
        )
        notes.write_text(old_style, encoding="utf-8")
        hits = release_audit.check_notes_template_conformance(root, "2.21.0")
        assert any("Broadcast Snippets" in h for h in hits)
        assert any("社区广播模板" in h for h in hits)
        assert any("Highlights (English / TL;DR)" in h for h in hits)
        assert any("发布说明（中文）" in h for h in hits)
        assert any("缺「## English」分区" in h for h in hits)
        assert any("缺「## 中文」分区" in h for h in hits)

        notes.write_text(
            "# Argo v2.21.0\n\n## English\n\n- x\n\n---\n\n"
            "## 中文\n\n**版本**：2.21.0\n\n### 这次更新有什么\n\n- y\n",
            encoding="utf-8",
        )
        assert release_audit.check_notes_template_conformance(root, "2.21.0") == []

        notes.write_text("# Argo v2.21.0\n\n随便写的历史草稿，无任何模板分区\n", encoding="utf-8")
        assert len(release_audit.check_notes_template_conformance(root, "2.21.0")) == 2


def test_five_language_readmes_keep_agent_positioning_highlights(tmp_path):
    """五语 README 顶部必须保留小豆/Grok bot、本地+联网搜索与 Agent 友好定位，缺失即被发版门禁拦截。"""
    assert release_audit.check_readme_positioning_highlights(
        release.ROOT, "2.20.0", release.README_LANGS
    ) == []

    (tmp_path / "README.md").write_text("# Argo\nWeb search only.\n", encoding="utf-8")
    hits = release_audit.check_readme_positioning_highlights(tmp_path, "2.20.0", ("README.md",))
    assert len(hits) == 1
    assert "小豆/XiaoDou" in hits[0] and "Grok bot" in hits[0] and "local-seek" in hits[0]
