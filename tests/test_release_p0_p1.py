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


def test_ci_gate_waits_for_pending_then_returns_on_success(monkeypatch):
    """先 queued 后 success：轮询等待直至该 commit 最新一次 CI 成功。"""
    seq = [
        [{"databaseId": 10, "status": "in_progress", "conclusion": ""}],
        [{"databaseId": 10, "status": "completed", "conclusion": "success"}],
    ]
    monkeypatch.setattr(release, "_ci_runs_for_sha", lambda root, sha, workflow="ci.yml": seq.pop(0))
    release.wait_ci_green(Path("."), "a" * 40, timeout=10, interval=0.1, sleeper=lambda _s: None)


def test_ci_gate_rejects_failed_ci():
    """复现 v2.30.0 形态：commit 的 main CI 为 failure 时直接拒绝，不依赖本地 macOS 测试。"""
    run = [{"databaseId": 50827367842, "status": "completed", "conclusion": "failure"}]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(release, "_ci_runs_for_sha", lambda root, sha, workflow="ci.yml": run)
        with pytest.raises(release.ReleaseError, match="拒绝切 tag 发版"):
            release.wait_ci_green(Path("."), "f3ae2140", timeout=10, sleeper=lambda _s: None)


def test_ci_gate_uses_latest_run_and_fails_closed_on_timeout_or_gh_error(monkeypatch):
    """重跑取 databaseId 最大一条（旧绿新红不放过）；无 run 超时与 gh 失败均 fail-closed。"""
    orig_query = release._ci_runs_for_sha
    runs = [
        {"databaseId": 20, "status": "completed", "conclusion": "success"},
        {"databaseId": 21, "status": "completed", "conclusion": "failure"},
    ]
    monkeypatch.setattr(release, "_ci_runs_for_sha", lambda root, sha, workflow="ci.yml": runs)
    with pytest.raises(release.ReleaseError):
        release.wait_ci_green(Path("."), "b" * 40, timeout=1, sleeper=lambda _s: None)

    clock = [0.0]
    def _sleep(s):
        clock[0] += s
    monkeypatch.setattr(release, "_ci_runs_for_sha", lambda root, sha, workflow="ci.yml": [])
    monkeypatch.setattr(release.time, "monotonic", lambda: clock[0])
    with pytest.raises(release.ReleaseError, match="超时"):
        release.wait_ci_green(Path("."), "c" * 40, timeout=5, interval=2, sleeper=_sleep)

    import subprocess as sp
    monkeypatch.setattr(release, "_ci_runs_for_sha", orig_query)
    monkeypatch.setattr(release.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(release.subprocess, "run",
                        lambda *a, **k: sp.CompletedProcess(a[0], 1, "", "HTTP 401"))
    with pytest.raises(release.ReleaseError, match="gh run list"):
        release.wait_ci_green(Path("."), "d" * 40, timeout=1, sleeper=lambda _s: None)


def test_publish_pushes_tag_only_after_ci_green(tmp_path, monkeypatch):
    """publish 调用顺序必须是 push main → wait_ci_green(HEAD) → tag → push tag；CI 红时无 tag。"""
    import subprocess as sp

    def _run_publish(fail_ci=False):
        calls = []

        def fake_run(cmd, **kw):
            args = list(cmd)
            if args[0] == "gh":
                run_obj = "failure" if fail_ci else "success"
                out = json.dumps([{"databaseId": 99, "status": "completed", "conclusion": run_obj}])
                return sp.CompletedProcess(cmd, 0, out, "")
            key = " ".join(args[:3]) if args[:1] == ["git"] else " ".join(args[:1])
            if args[:1] == ["git"]:
                calls.append(args[1:])
            if args[1:3] == ["rev-parse", "HEAD"]:
                return sp.CompletedProcess(cmd, 0, "f" * 40 + "\n", "")
            if args[1:3] == ["rev-parse", "-q"]:
                return sp.CompletedProcess(cmd, 1, "", "")  # tag 不存在
            return sp.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(release, "check", lambda root: [])
        monkeypatch.setattr(release, "_is_git_repo", lambda root: True)
        monkeypatch.setattr(release.subprocess, "run", fake_run)
        monkeypatch.setattr(release, "_npm_publish", lambda *a, **k: None)
        monkeypatch.setattr(release, "_wait_npm", lambda *a, **k: True)
        monkeypatch.setattr(release, "_wait_release", lambda *a, **k: "https://example.com")
        err = None
        try:
            release.publish(tmp_path, "2.31.0", yes=True, skip_tests=True, skip_npm=True, dry=False, ci_wait=10)
        except release.ReleaseError as exc:
            err = str(exc)
        return calls, err

    monkeypatch.setattr(release, "current_version", lambda root: "2.31.0")
    calls, err = _run_publish(fail_ci=True)
    assert err and "拒绝切 tag 发版" in err
    assert ["push", "origin", "main"] in calls
    assert not any(c[:2] == ["tag"] or c[:3] == ["push", "origin", "v2.31.0"] for c in calls)

    calls, err = _run_publish(fail_ci=False)
    assert err is None
    push_main_idx = calls.index(["push", "origin", "main"])
    tag_idx = calls.index(["tag", "v2.31.0"])
    push_tag_idx = calls.index(["push", "origin", "v2.31.0"])
    assert push_main_idx < tag_idx < push_tag_idx


def test_git_helpers_ignore_ambient_repo_env_vars(tmp_path, monkeypatch):
    """外层 git hook（尤其是 linked worktree 的绝对路径 GIT_DIR）不得劫持指定 root 的 _git 调用。

    2026-12-26 实测：在 git worktree 执行 git commit 时，Git 向 pre-commit 注入绝对路径
    GIT_DIR；release_audit._latest_tag(tmp_path) 继承后读到主仓 v2.30.1，令
    check_external_credits_in_notes(tmp_path, "2.20.0") 误判为历史版本并跳过门禁。
    同时须保留非定位类变量（如 GIT_AUTHOR_NAME / GIT_SSH_COMMAND），不影响发版提交与推送。
    """
    import subprocess as sp

    host_git_dir = str(release.ROOT / ".git")
    monkeypatch.setenv("GIT_DIR", host_git_dir)
    monkeypatch.setenv("GIT_WORK_TREE", str(release.ROOT))
    monkeypatch.setenv("GIT_INDEX_FILE", str(release.ROOT / ".git" / "index"))
    monkeypatch.setenv("GIT_COMMON_DIR", host_git_dir)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "keep-author-env")

    # 1. 非 git 临时目录：不能被外层 GIT_DIR 骗成主仓
    assert release_audit._latest_tag(tmp_path) == ""
    assert release._is_git_repo(tmp_path) is False

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/RELEASE_NOTES_v2.20.0.md").write_text(
        "# Argo v2.20.0\n\n## Highlights\n- Bug fixes\n", encoding="utf-8",
    )
    monkeypatch.setattr(
        release_audit, "collect_external_credits",
        lambda _r: {"base_tag": "v2.19.0", "contributors": ["ext-dev"], "refs": ["PR #99"]},
    )
    monkeypatch.setattr(release_audit, "_github_ref_authors", lambda _r: {})
    missing = release_audit.check_external_credits_in_notes(tmp_path, "2.20.0")
    assert len(missing) == 1 and "@ext-dev" in missing[0]

    # 2. 独立子仓库：即使外层挂着宿主 GIT_DIR，也必须读到子仓库自己的 tag
    subrepo = tmp_path / "subrepo"
    subrepo.mkdir()
    clean_env = release_audit._clean_git_env()
    assert "GIT_DIR" not in clean_env and "GIT_WORK_TREE" not in clean_env
    assert "GIT_INDEX_FILE" not in clean_env and "GIT_COMMON_DIR" not in clean_env
    assert clean_env.get("GIT_AUTHOR_NAME") == "keep-author-env"
    for cmd in (
        ["git", "init", "-q"],
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--allow-empty", "-qm", "init"],
        ["git", "tag", "v9.0.0"],
    ):
        sp.run(cmd, cwd=subrepo, check=True, capture_output=True, text=True, env=clean_env)
    assert release._is_git_repo(subrepo) is True
    assert release_audit._latest_tag(subrepo) == "v9.0.0"


def test_release_workflow_gates_tag_push_on_green_ci():
    import yaml_load

    wf = yaml_load.loads((release.ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["publish-release"]["steps"]
    names = [s.get("name", "") for s in steps]
    gate_idx = names.index("Gate tag on green main CI")
    build_idx = names.index("Build release assets")
    assert gate_idx < build_idx
    step = steps[gate_idx]
    assert "ci-gate" in step["run"] and "GITHUB_SHA" in step["run"]
    assert wf["permissions"]["actions"] == "read"
