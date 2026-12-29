# ADR 20261229：并发开发防合并冲突与串行合并队列治理

- **日期**：2026-12-29
- **状态**：已采纳

## 背景与实测证据

对本仓库历史 26 次合并提交执行 `git merge-tree` 回放，发现 12 次存在合并冲突，其中 6 次为纯文档与配置冲突（集中在 `README*.md`、`SKILL.md`、`docs/ENGINE_CATALOG.md`、`backends/domain_profiles.json`、`AGENTS.md`）。

在最近 100 次提交中，高频变更热点集中在 `AGENTS.md`（30%）、`tests/gate_manifest.txt`（29%）与 `docs/CHANGELOG.md`（20%）。根因之一是 `tests/test_gate_manifest.py` 与 `tests/test_agents_routing.py` 强制校验 `AGENTS.md` 中手写的门禁文件数量，导致任意两个并行分支新增门禁测试时，必然同时修改 `tests/gate_manifest.txt` 与 `AGENTS.md` 同一行，100% 触发合并冲突或合入后计数门禁红灯。

## 决策

1. **去双真源计数**：`AGENTS.md` 不再手写易漂移的动态计数（快门禁条数、已停用引擎数），运行时由 `scripts/pre-commit` 与 `docs/ENGINE_CATALOG.md` 各自作为唯一真源呈现；测试反向拦截这些手写数字回流。
2. **门禁测试命名自动发现**：`tools/lint/gate_tests.py` 将 `tests/gate_manifest.txt` 与命名命中 `(gate|consistency|drift|snapshot|registry|contract|sync|lint)` 的 `tests/test_*.py` 自动合并去重。并行新增门禁测试不再需要修改 `tests/gate_manifest.txt` 或 `AGENTS.md`。
3. **长期决策一事一文件**：新增非开关类架构决策写入 `docs/adr/YYYYMMDD-<slug>.md`，过程记录写入 Issue 与 PR。
4. **功能分支文档隔离**：常规功能分支不修改多语 `README*.md` 与 `docs/CHANGELOG.md`，由发版 PR 统一收口。
5. **单写入者串行合并队列（Merge Queue）与路径分层**：`.github/workflows/ci.yml` 补齐 `merge_group` 触发器，在精确合入 SHA 上跑完整门禁；通过 `.github/CODEOWNERS` 与 `tools/lint/merge_queue_policy.py` 区分普通小批（`batch`，建议每次不超过 3 个）与核心高耦合 / 安全边界单走（`solo`）。

## 后果与验证

- **收益**：并行新增门禁测试与 ADR 的文本合并冲突从 100% 降至 0%；`merge_group` 堵住「PR 各自绿灯但合入 `main` 后语义报错」的窗口。
- **验证**：`tests/test_merge_queue_hygiene_gate.py`（通过自动发现纳入 `pre-commit`，不手改 `gate_manifest.txt`）与双分支 `git merge-tree` 对照实测。
