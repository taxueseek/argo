# AGENTS.md — Argo Agent 路由表

> 本文件**只写路由与不可回退边界，不抄第二份规则真源**。新增 `references/` 文档或不可回退决定时同步更新对应行。

## 先读哪份

| 任务 | 先读 | 验证命令 |
|---|---|---|
| 新增或改搜索源 | `engines/specs/*.yaml` + `docs/ADDING_NEW_ENGINE.md` | `python3 scripts/sync_backends.py --check && pytest tests/ -q` |
| 改路由（域/语言/引擎组合） | `references/engines.md` + `scripts/route_domains.py` | `tools/eval/matrix_search_eval.py --offline && pytest tests/test_route_*.py` |
| 购物决策 / 主体与店铺核验 | `references/shopping-decision.md` / `references/entity-verification.md` | `argo template shopping_pick_compare\|store_operator_check --add "<目标>"`; `pytest tests/test_domain_pattern_precision.py tests/test_domain_rule_schema.py` |
| 改选源 / 排序与融合 | `references/architecture.md` + `scripts/router_select.py` | `pytest tests/test_plan_a_selector_algebra.py tests/test_source_selection_1026.py tests/test_ranking_*.py`；`tools/eval/replay_eval.py --check` |
| 改状态词表 | `scripts/engine_states.py` | `pytest tests/test_engine_states.py tests/test_state_registry.py tests/test_state_literal_drift.py` |
| 改 `SKILL.md` / 常驻文档 | `references/operations.md` | `pytest tests/test_context_budget.py tests/test_agents_routing.py tests/test_doc_truth_gates.py` |
| 研报配图 / HTML 呈现 | `references/research-visuals.md` + `scripts/wide_research_presets.py` | `pytest tests/test_wide_research.py` |
| 改 MCP 工具面 / 抓取链 | `scripts/mcp_tools.py` + `references/operations.md` / `references/usage.md` | `pytest tests/test_mcp_*.py tests/test_fetch_*.py` |
| 改发版或依赖 | `docs/RELEASING.md` + `pyproject.toml` | `pytest tests/test_release_*.py tests/test_dependency_source_gate.py` |
| 写跨平台测试 | `tests/test_fulltext_store.py` / `tests/test_hot_state.py` / `tests/test_cli_stdin_and_positional.py` | 单跑再合跑，隔离目录与配置，还原现场 |
| 写提交 / 台账与棘轮 | `docs/COMMIT_STANDARD.md` / `docs/LEDGERS.md` + `scripts/badcase_ledger.py` + `scripts/capability_ledger.py` | `tools/lint/check_commit_report.py --last`；`python3 scripts/badcase_ledger.py stats`；`argo capabilities --json` |
| 新增或改门禁测试 | `tools/lint/gate_tests.py` + `tests/gate_manifest.txt` + `tests/test_gate_manifest.py` | 含 `gate/consistency/drift/snapshot/registry/contract/sync/lint` 自动入快门禁，其余登 `tests/gate_manifest.txt`（禁 `# skip`） |
| 架构决策 / 并行合入策略 | `docs/adr/README.md` + `tools/lint/merge_queue_policy.py` | 长期决策「一事一文件」入 `docs/adr/*.md`；功能分支不改多语 `README*.md` 与 `docs/CHANGELOG.md` |
| 提交前自检 / 全量回归 | `scripts/pre-commit` / `scripts/test-full` | 快门禁 `bash scripts/pre-commit`（8 片并行 + L2 增量选测 + DSH 测试，与 CI 同源）；全量回归按需 `bash scripts/test-full` |

## 不可回退的决定

PR 不得静默修改以下默认值；确需改动须在 PR 说明理由并经 owner 拍板。完整口径唯一真源：`references/switches.md`。

- **安全边界（默认关，严禁放宽）**：`ARGO_ALLOW_PRIVATE_URLS`（SSRF 防护）、`ARGO_ALLOW_RECOMPUTE`（调度器子进程执行）
- **默认关能力开关**：`ARGO_USAGE_LOG_MASK`、`ARGO_GROK_IMAGE_UNDERSTANDING`、`ARGO_GROK_VIDEO_UNDERSTANDING`、`ARGO_NO_CACHE`、`ARGO_SEEK_SUBPROCESS`
- **默认开 / 核心策略开关**：`ARGO_RRF_WEIGHTED`、`ARGO_LOOP_RERANK`、`ARGO_ROUTER_V2`（`on`）、`ARGO_SELECT_UCB`（`0.10`）、`ARGO_DAEMON`（`ARGO_NO_DAEMON=1` 逃生）、`ARGO_LOCAL_DOC_INDEX`、`ARGO_GENERAL_FALLBACK_LEAD`
- **可选能力开关**：`ARGO_LOCAL_IMAGE`、`ARGO_SEMANTIC_EVIDENCE`、`ARGO_PIXIV_ALLOW_R18`、`ARGO_SAUCENAO_API_KEY`、`ARGO_SERPAPI_API_KEY`
- **已停用引擎**：唯一真源见 `docs/ENGINE_CATALOG.md`，重启用须走 `docs/ADDING_NEW_ENGINE.md` 准入流程。
- **非开关类架构决策**：按「一事一文件」写入 `docs/adr/*.md`，不追加到本文件末尾。

## 工程与提交红线

1. **单真源**：引擎改 `engines/specs/*.yaml` 后跑 `scripts/sync_backends.py` 派生（不手改 `backends/*`）；宿主入口用 `scripts/link_source.py` 建 symlink，禁 rsync 或硬编码主机 skill 路径。
2. **状态常量**：一律引用 `scripts/engine_states.py` 常量（`tests/test_state_literal_drift.py` 机械拦截裸字面量）。
3. **高风险提交汇报**：动引擎、路由、状态词表、发版或依赖链时，commit message 须含 `跑了` / `在 commit` / `未跑` 三段（无漏项写 `未跑: 无`），口径见 `docs/COMMIT_STANDARD.md`，检查用 `tools/lint/check_commit_report.py`。
4. **回退测试与坏例升级**：新测试须能抓出回退实现（见 `docs/COMMIT_STANDARD.md`）；同一根因跨 3 天复发（`scripts/badcase_ledger.py check --promote-days 3`，排除 `external_ranking`）即升级为测试或 lint。
