#!/usr/bin/env python3
"""CI 工作流的形状门禁：锁住「为什么这样分作业」，而不是锁住每一行。

## 为什么需要

工作流是唯一一处「改错了没人报错」的配置：YAML 语法对、键名写错、作业被
误删、`paths-ignore` 把测试目录也忽略掉——都不影响本地任何测试，只在你推
上去之后才发现（或者更糟：一直静默不跑，你以为它在跑）。2026-10-22 第一次
上 CI 时，自己就在 smoke 步骤里写过一条根本不存在的子命令；这类错误本地跑
不出来，只能靠这道门。

## 只锁四件会被无声破坏的事

1. 文件能解析（YAML 语法错误 = 整条流水线消失，GitHub 不会红给你看）；
2. 作业还在（gates/unit/extras/smoke；nightly 三件 + notify）；
3. PR 不跑 live、不跑 nightly、`pull_request_target` 不出现（fork 提权的经典口子）；
4. 分片参数与耗时表还在（`--splits 4 --group`、`--durations-path tests/.test_durations`），
   否则「分片」退化成「四份全量」，分钟数悄悄乘四；耗时表条目指向现存的测试文件；
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def _load(name: str) -> dict:
    path = WORKFLOWS / name
    assert path.exists(), f"工作流不见了：{path}"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(doc, dict), f"{name} 不是映射"
    return doc


def _triggers(doc: dict) -> dict:
    # PyYAML 按 YAML 1.1 把裸 on 解析成布尔 True；GitHub 按 1.2 当字符串。
    trig = doc.get("on", doc.get(True))
    assert trig, "缺 on: 触发条件"
    return trig


def _steps_text(job: dict) -> str:
    return "\n".join(str(step.get("run", "")) + str(step.get("uses", ""))
                     for step in job.get("steps") or [])


def test_both_workflows_parse():
    for name in ("ci.yml", "nightly.yml"):
        assert _load(name)["jobs"], f"{name} 没有作业"


def test_ci_has_the_four_jobs():
    jobs = _load("ci.yml")["jobs"]
    assert {"gates", "unit", "extras", "smoke", "windows-fast"} <= set(jobs), sorted(jobs)
    # gates 必须复用本地那套，不能在 CI 里另写一套判断
    assert "scripts/pre-commit" in _steps_text(jobs["gates"])


def test_unit_is_sharded_with_durations():
    unit = _load("ci.yml")["jobs"]["unit"]
    assert (unit.get("strategy") or {}).get("matrix", {}).get("group") == [1, 2, 3, 4]
    text = _steps_text(unit)
    assert "--splits 4" in text and "--group" in text
    assert "--durations-path tests/.test_durations" in text
    # 耗时表必须真的在仓库里，否则切片会退化成按名字糊切
    assert (ROOT / "tests" / ".test_durations").exists()


def test_durations_entries_point_to_existing_files():
    """耗时表条目必须指向还在仓库里的测试文件。

    耗时表是查找表：被删测试的条目不参与分片，所以删测试不会红，条目只会
    累积（2026-12-05 实测 125 条陈旧，其中 39 条所在文件已删）。重新生成的
    命令长期不带 --clean-durations，这道门把「删文件」这一半拦在提交前；
    文件还在、节点已删的条目要收集整仓才能判，留给重新生成时清理。

    2026-12-18 起耗时表按平台分两张（见 test_local_runners_pick_platform_durations），两张都查。
    """
    for name in (".test_durations", ".test_durations.darwin"):
        path = ROOT / "tests" / name
        if not path.exists() and name.endswith(".darwin"):
            continue  # macOS 表可选：没有时本地脚本回落 Linux 表
        data = json.loads(path.read_text(encoding="utf-8"))
        gone = sorted(k for k in data if not (ROOT / k.split("::")[0]).exists())
        assert not gone, f"{name} 里有 {len(gone)} 条指向已删除的测试文件：{gone[:5]}"


def test_local_runners_pick_platform_durations():
    """本地脚本必须按平台选耗时表，CI 固定用 Linux 表。

    切片依据不可移植：5bd13d8d 记录过 macOS 实测的表让 Linux 四片差 2.1 倍；
    2026-12-17 整表在 macOS 上重灌后 CI 四片实测 95/131/61/224s（3.67 倍）。
    `tests/.test_durations` 只许从 CI JUnit 重建（tools/lint/durations_from_junit.py）。
    """
    for script in ("scripts/test-full", "scripts/pre-commit"):
        text = (ROOT / script).read_text(encoding="utf-8")
        assert 'DURATIONS=tests/.test_durations\n' in text, f"{script} 缺 Linux 表默认值"
        assert 'if [ "$(uname -s)" = "Darwin" ] && [ -f tests/.test_durations.darwin ]; then' in text, (
            f"{script} 没有按平台选表"
        )
        assert '--durations-path "$DURATIONS"' in text, f"{script} 分片命令没有使用选出的表"
        assert "--durations-path tests/.test_durations" not in text, f"{script} 仍在硬编码单一耗时表"


def test_durations_from_junit_maps_nodeids_and_reports_balance(tmp_path):
    """重建工具的对映规则：模块级、类级、带参数三种节点 ID 都要落到 JUnit 的
    `classname.name`；JUnit 没有的用例沿用 fallback，已删用例的条目不保留。"""
    sys.path.insert(0, str(ROOT / "tools" / "lint"))
    import durations_from_junit as dfj

    assert dfj.node_key("tests/test_a.py::test_x") == "tests.test_a.test_x"
    assert dfj.node_key("tests/sub/test_b.py::TestC::test_y[p-1]") == "tests.sub.test_b.TestC.test_y[p-1]"

    junit_dir = tmp_path / "junit"
    for g, cases in ((1, [("tests.test_a", "test_slow", 3.0), ("tests.test_a", "test_x", 0.5)]),
                     (2, [("tests.sub.test_b.TestC", "test_y[p-1]", 1.0), ("", "tests.test_skipped", 0.0)])):
        d = junit_dir / f"junit-{g}"; d.mkdir(parents=True)
        rows = "".join(f'<testcase classname="{c}" name="{n}" time="{t}"/>' for c, n, t in cases)
        (d / f"junit-{g}.xml").write_text(f"<testsuites><testsuite>{rows}</testsuite></testsuites>", encoding="utf-8")
    linux = dfj.load_junit(junit_dir, 2)
    assert linux == {"tests.test_a.test_slow": 3.0, "tests.test_a.test_x": 0.5, "tests.sub.test_b.TestC.test_y[p-1]": 1.0}

    nodeids = ["tests/test_a.py::test_slow", "tests/test_a.py::test_x",
               "tests/sub/test_b.py::TestC::test_y[p-1]", "tests/test_new.py::test_added", "tests/test_new.py::test_unknown"]
    fallback = {"tests/test_new.py::test_added": 0.2, "tests/test_gone.py::test_removed": 9.9}
    table, stats = dfj.build_table(nodeids, linux, fallback)
    assert table == {"tests/test_a.py::test_slow": 3.0, "tests/test_a.py::test_x": 0.5,
                     "tests/sub/test_b.py::TestC::test_y[p-1]": 1.0, "tests/test_new.py::test_added": 0.2}
    assert stats["junit"] == 3 and stats["fallback"] == 1 and stats["no_data"] == 1
    assert "tests/test_gone.py::test_removed" not in table, "已删用例的条目不得保留"

    sums = dfj.predict_groups(nodeids, table, 2)
    assert len(sums) == 2 and abs(sum(sums) - 4.7) < 1e-9, sums


def test_pr_does_not_run_live_or_nightly():
    ci = _load("ci.yml")
    trig = _triggers(ci)
    assert "pull_request" in trig
    assert "pull_request_target" not in trig, "pull_request_target 会拿到写权限的 token"
    text = "\n".join(_steps_text(j) for j in ci["jobs"].values())
    assert "replay_eval.py --record" not in text, "录制会联网，不能进 PR"
    assert "-m live" not in text


def test_nightly_is_scheduled_and_reports():
    doc = _load("nightly.yml")
    trig = _triggers(doc)
    assert "schedule" in trig and "workflow_dispatch" in trig
    jobs = doc["jobs"]
    assert {"replay", "drift", "ledger", "notify"} <= set(jobs), sorted(jobs)
    # 漂移要看基线，基线丢了就变成「只记录不判断」
    drift = _steps_text(jobs["drift"])
    assert "tests/golden/drift_baseline_report.json" in drift
    assert "scripts/ci_drift_gate.py" in drift
    assert (ROOT / "tests" / "golden" / "drift_baseline_report.json").exists()
    assert jobs["notify"].get("if") == "failure()"


def test_extras_stays_off_the_pr_path():
    """装全九件可选依赖实测 9 分钟，进 PR 就把 2 分钟反馈变成 9 分钟。

    可选依赖的漂移是周级别的，PR 上用 gates/unit/smoke 就够；extras 只在
    push main 与手动触发时跑。改回 PR 前先想清楚这条关键路径。
    """
    extras = _load("ci.yml")["jobs"]["extras"]
    assert "pull_request" in (extras.get("if") or ""), extras.get("if")


def test_requirements_files_exist_and_are_wired():
    dev = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "pytest-split" in dev, "分片插件不能只写在 workflow 里"
    for dep in ("curl_cffi", "beautifulsoup4", "lxml"):
        assert dep in dev, f"测试真正要用的 {dep} 不在 requirements-dev"
    opt = (ROOT / "requirements-optional.txt").read_text(encoding="utf-8")
    assert "curl_cffi" in opt and "rapidocr" in opt


def test_uv_is_the_install_path_not_pip():
    """依赖安装必须走 uv + uv.lock，不能退回 pip install -r。

    2026-11-09 收口前的形态：CI 全程 `pip install -r requirements-dev.txt`，
    而 requirements 里除 pytest 家族全是浮动版本，同一份代码在不同时间装出
    不同依赖集——「可复现解析」这个门禁前提根本不存在。
    """
    for name in ("ci.yml", "nightly.yml", "release.yml"):
        raw = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert "astral-sh/setup-uv" in raw, f"{name} 未使用 setup-uv"
        assert "uv sync --frozen" in raw, (
            f"{name} 未用 `uv sync --frozen`：--frozen 才保证「装的与 lock 一致」，"
            "不带它会按当前 pyproject 重新解析，lock 形同虚设"
        )
        assert "pip install -r requirements" not in raw, (
            f"{name} 仍在用 pip 装 requirements：依赖真源已收到 pyproject + uv.lock"
        )


def test_unit_installs_rg_for_local_seek():
    """local-seek 的 5 条用例依赖 rg；CI 镜像默认没有，实测一缺就红成
    「grep 执行失败」。装它只要 1 秒，比在用例里跳过更值。"""
    unit = _load("ci.yml")["jobs"]["unit"]
    assert "ripgrep" in _steps_text(unit)
    extras = _load("ci.yml")["jobs"]["extras"]
    assert "ripgrep" in _steps_text(extras)


def test_extras_is_sharded_like_unit():
    """装全依赖后的全量在 2 核 runner 上约 8 分钟：不切片就还是「8 分钟任务」。
    四片共用同一个 venv 缓存（key 相同），所以并行不增加安装成本。"""
    extras = _load("ci.yml")["jobs"]["extras"]
    assert (extras.get("strategy") or {}).get("matrix", {}).get("group") == [1, 2, 3, 4]
    text = _steps_text(extras)
    assert "--splits 4" in text and "--group" in text
    assert "--durations-path tests/.test_durations" in text


def test_repo_entrypoint_reaches_path():
    """一批用例 subprocess 跑 `argo …`：conftest 必须把 repo/bin 放上 PATH，
    否则在没装过 argo 的机器（CI）上红成 FileNotFoundError: 'argo'。"""
    import os
    import shutil
    found = shutil.which("argo")
    assert found, "repo/bin 没上 PATH"
    entrypoint = "argo.js" if os.name == "nt" else "argo"
    assert Path(found).resolve() == (ROOT / "bin" / entrypoint).resolve()


def test_extras_reuses_cached_venv_but_self_heals():
    """extras 的 9 件依赖约 5 分钟安装；缓存整个 venv 前提是 key 覆盖 uv.lock
    （依赖真源），且不能只信 cache-hit（镜像换 Python 补丁版后旧 venv 会失效，
    而 cache-hit 仍为 true）。这里锁这两个约束。"""
    raw = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "actions/cache@v6" in raw
    assert "hashFiles('uv.lock')" in raw, (
        "缓存 key 必须覆盖 uv.lock：lock 变了要重建，否则会装上旧依赖集"
    )
    extras = _load("ci.yml")["jobs"]["extras"]
    text = _steps_text(extras)
    assert ".venv/bin/python -c" in text, "缺依赖探针：缓存坏了会整轮红"
    assert "steps.deps.outputs.ready != 'true'" in raw, "探针结论没接到安装步骤的 if"
    assert "rm -rf .venv" in text, "旧 venv 失效时必须重建"


def test_release_uses_versioned_notes_when_present():
    """发布正文优先用 docs/RELEASE_NOTES_<tag>.md。

    为什么锁：`generate_release_notes: true` 只按 PR/commit 作者生成正文，
    issue 报告者的致谢不会出现；版本化发布说明里写了署名，必须让它进
    Release 正文，而不是只躺在仓库里。
    """
    doc = _load("release.yml")
    assert doc["jobs"]["publish-release"], "release.yml 解析后没有作业"
    raw = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    assert "docs/RELEASE_NOTES_${tag}.md" in raw
    assert "body_path: ${{ steps.notes.outputs.path }}" in raw
    assert "generate_release_notes: false" in raw


def test_workflows_referenced_python_scripts_exist():
    """workflow 中引用的仓库 Python 脚本必须存在，防脚本迁移至 tools/ 后漏改 CI（Issue #72）。"""
    import re
    missing = []
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        text = wf.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in re.finditer(r'(?:scripts|tools)/[A-Za-z0-9_./-]+\.py', line):
                rel = match.group(0)
                if not (ROOT / rel).is_file():
                    missing.append(f"{wf.name}:{lineno}: {rel}")
    assert not missing, f"workflow 引用了不存在的脚本: {missing}"


def test_ci_runs_full_dsh_plugin_tests_and_typecheck():
    """CI 必须无条件跑全量 DSH 插件 Node 测试与钉版 checkJs 类型检查。

    根因（2026-12-22）：gates 复用 scripts/pre-commit，而后者靠 `git diff --cached`
    条件触发 Node 测试——在 CI 里暂存区恒为空，导致 Ubuntu CI 对 250+ 条插件用例
    覆盖率为 0（仅 windows-fast 抽跑 3 个文件）。fe41f3d8 升级 Python 侧离线 HTML
    排版后，packages/dsh-plugin/test/wide-research-industry.test.js 在 HEAD 上已红
    却被本地与 CI 全部绿灯放行。
    """
    import re
    smoke = _load("ci.yml")["jobs"]["smoke"]
    text = _steps_text(smoke)
    assert "actions/setup-node" in text, "smoke 必须配置 Node 环境"
    assert "node --test packages/dsh-plugin/test/*.test.js" in text, (
        "CI smoke 必须显式运行全量 DSH 插件 Node 测试，不能依赖 pre-commit 的 staged 条件分支"
    )
    assert re.search(
        r"typescript@\d+\.\d+\.\d+\s+tsc\s+-p\s+packages/dsh-plugin/tsconfig\.json\s+--noEmit",
        text,
    ), "CI smoke 必须用钉死版本的 TypeScript 运行 packages/dsh-plugin 的 checkJs 类型检查"


def test_precommit_triggers_dsh_tests_on_shared_protocol_changes():
    """本地 pre-commit 的 DSH 触发路径必须覆盖跨端共享协议源并联动 checkJs 检查。"""
    text = (ROOT / "scripts" / "pre-commit").read_text(encoding="utf-8")
    for path_token in (
        "packages/dsh-plugin",
        "bin/argo.js",
        "contracts/host-slots.json",
        "scripts/wide_research_presets.py",
    ):
        assert path_token in text, f"scripts/pre-commit 缺少跨端触发路径：{path_token}"
    assert "tsc -p packages/dsh-plugin/tsconfig.json --noEmit" in text, (
        "scripts/pre-commit 触发 DSH 检查时应联动 checkJs 类型检查"
    )
