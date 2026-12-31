# AGENTS.md — Argo Agent 路由表

> 本文件**只写路由，不写规则**。它告诉 agent「干什么活之前先翻哪份文档、
> 什么决定不能改」。规则本身在各份被引用的文档里，此处不复制第二份真源。
>
> 维护要求：新增一份 `references/` 文档或新增一类「不可回退的决定」时，
> 同一次改动更新本文件对应行。漏更新的后果是 agent 按旧路由走，而路由错了
> 比没有路由更坏。

## 先读哪份

| 你要做的事 | 先读 | 然后跑什么 |
|-----------|------|-----------|
| 新增或改搜索源 | `engines/specs/*.yaml`（唯一真源）+ `docs/ADDING_NEW_ENGINE.md` | `python3 scripts/sync_backends.py && python3 scripts/sync_backends.py --check` → `python3 -m pytest tests/ -q` |
| 改路由（域/语言/引擎组合） | `references/engines.md` + `scripts/route_domains.py` 文件头 | `tools/eval/matrix_search_eval.py --offline` → `pytest tests/test_route_*.py` |
| 购物决策（选品对比/价格时机/真伪/门店/售后/口碑缺陷召回） | `references/shopping-decision.md`（七类 MECE 与实测问法） | `argo template shopping_pick_compare --add "<品类>"`；`shopping_price_timing` / `shopping_defect_recall` 同法；回归 `pytest tests/test_domain_pattern_precision.py tests/test_domain_rule_schema.py` |
| 核验企业/店铺运营主体、品牌授权链、店铺可靠性 | `references/entity-verification.md`（五角协议与查询形态） | `argo template store_operator_check --add "<店铺名>"`；回归 `pytest tests/test_domain_pattern_precision.py tests/test_domain_rule_schema.py` → `tools/eval/matrix_search_eval.py --offline` |
| 改选源（谁进组合/顺序） | `references/architecture.md` 的选源代数节 + `scripts/router_select.py` | `pytest tests/test_plan_a_selector_algebra.py tests/test_source_selection_1026.py` |
| 改排序或融合 | `references/architecture.md` 的量化公式节 | `tools/eval/replay_eval.py --check` → `pytest tests/test_ranking_*.py` |
| 改状态词表（25+ 台状态机） | `scripts/engine_states.py` 文件头 | `pytest tests/test_engine_states.py tests/test_state_registry.py tests/test_state_literal_drift.py` |
| 改 SKILL.md / 常驻文档 | `references/operations.md` 工程纪律节 | `pytest tests/test_context_budget.py tests/test_usage_doc_gates.py` |
| 研报配图 / 升级离线 HTML 呈现 | `references/research-visuals.md` + `scripts/wide_research_presets.py` | `pytest tests/test_wide_research.py` |
| 改 MCP 工具面 | `scripts/mcp_tools.py`（单一真源）+ `references/operations.md` | `pytest tests/test_mcp_*.py` |
| 改抓取链 | `references/usage.md` 的降级链节 | `pytest tests/test_fetch_*.py` |
| 改发版或依赖 | `docs/RELEASING.md` + `pyproject.toml`（真源） | `pytest tests/test_release_*.py tests/test_dependency_source_gate.py` |
| 写跨平台测试 | [临时目录](tests/test_fulltext_store.py) · [配置隔离](tests/test_hot_state.py) · [真实子进程](tests/test_cli_stdin_and_positional.py) | 单跑再合跑，结果一致，现场还原 |
| 写提交 | `docs/COMMIT_STANDARD.md` | `tools/lint/check_commit_report.py --last` |
| 查看或维护系统台账/棘轮 | `docs/LEDGERS.md` + `scripts/badcase_ledger.py` + `scripts/capability_ledger.py` | `python3 scripts/badcase_ledger.py stats` / `propose`；`argo capabilities --json` |
| 提交前自检 | — | `bash scripts/pre-commit`（快门禁清单由 `tests/gate_manifest.txt` + `tools/lint/gate_tests.py` 命名自动发现共同构成，8 片并行，运行时打印精确条数；外加 L2 变更感知增量选测 `tools/lint/affected_tests.py`（12s 预算、按覆盖密度排序，与分片同窗并行）+ `ego-search` 子技能测试 + `local-seek` 子技能测试（staged 改动触及时跑，与分片同窗并行）+ 全量 DSH 插件 Node 测试，实测墙钟约 20s，与 CI 同一份） |
| 全量回归 | — | `bash scripts/test-full`（同一份 pytest-split 4 片并行，耗时表按平台选：macOS 用 `tests/.test_durations.darwin`，其他平台用 `tests/.test_durations`；2026-12-19 本机实测 130~153s，四片同跑真值下最慢片由旧表的 152s 降到 138s；串行约 443s，不放进 hook） |
| 新增或改门禁测试 | `tools/lint/gate_tests.py` + `tests/gate_manifest.txt` + `tests/test_gate_manifest.py` | 命名含 `gate/consistency/drift/snapshot/registry/contract/sync/lint` 的测试由 `tools/lint/gate_tests.py` 自动纳入快门禁（免改清单防冲突）；其余快测试入 `tests/gate_manifest.txt`（禁 `# skip`）→ `bash scripts/pre-commit`；未登记总数受 `UNREGISTERED_TEST_BASELINE` 棘轮约束，只减不增 |
| 判断「某道门该不该本地跑」 | `scripts/pre-commit` 分片并行节 | 慢不是豁免理由——全量快门禁 8 片并行实测约 20s；「本地绿全量红」的根因是拦截点外推，不是门太慢 |
| 记录架构决策 / 并行合入策略 | `docs/adr/README.md` + `tools/lint/merge_queue_policy.py` | 长期决策按「一事一文件」写入 `docs/adr/*.md`（过程记录进 Issue/PR）；功能分支不改多语 `README*.md` 与 `docs/CHANGELOG.md`；合入前用 `tools/lint/merge_queue_policy.py` 判定 `batch` 或核心 `solo` |

## 不可回退的决定

这些是**拍过板的产品决定**，不是实现细节。PR 不得改它们的默认值；确需改动，
先在 PR 描述里说明理由并等 owner 拍板。改动这些开关的默认值会让既有用户的
行为静默变化，而这类变化在搜索工具里表现为「结果莫名其妙变了」。

**能力开关的默认值**（口径唯一真源：`references/switches.md`）：

- `ARGO_USAGE_LOG_MASK`：使用日志原文掩码（query/final_query 落盘改存长度与哈希摘要）
- `ARGO_LOCAL_IMAGE`：本地图片检索。需要 macOS + swiftc + numpy
- `ARGO_RRF_WEIGHTED`：加权 RRF 融合。默认开；`=0` 作为逃生开关回退等权 RRF
- `ARGO_LOOP_RERANK`：进程内双遍对比重排（Loop-Rerank + LoopCD）。默认开；`=0` 作为逃生开关回退 1-pass
- `ARGO_ROUTER_V2`：选源代数模式。默认 `on`（应用选源代数排序）；`shadow` 只记录新旧顺序差异，`off` 关闭
- `ARGO_SELECT_UCB`：低样本源的确定性 UCB 奖励。默认 0.10（冷启动探索，=0 关闭）
- `ARGO_SEMANTIC_EVIDENCE`：可选语义证据层。需配置 key
- `ARGO_GENERAL_FALLBACK_LEAD`：通用兜底链领队覆盖。指向池内引擎时钉住池序，
  用于 A/B。STATIC/LEGACY 两门已删（2026-12-09），残留 env 被忽略
- `ARGO_DAEMON`：search 自动拉起 daemon。默认开（2026-12-09 方案 B 翻转，
  `ARGO_NO_DAEMON=1` 紧急关闭，60s 节流与空闲自退沿用）
- `ARGO_NO_CACHE`：跳过缓存读取。仅改动调试用（与 `ARGO_ROUTE_CACHE` 不同：
  后者默认开，只在测试环境默认关，不是产品决定）
- `ARGO_ALLOW_PRIVATE_URLS`：SSRF 防护放行。**安全边界，非必要不动**
- `ARGO_ALLOW_RECOMPUTE`：调度器执行子进程。**安全边界，非必要不动**
- `ARGO_PIXIV_ALLOW_R18`：pixiv 放行 R-18 作品
- `ARGO_GROK_IMAGE_UNDERSTANDING` / `ARGO_GROK_VIDEO_UNDERSTANDING`：Grok 图片与视频理解，默认关闭；视频仅限 X 搜索
- `ARGO_SEEK_SUBPROCESS`：强制 `local_seek_adapter` 优先走子进程隔离调用 `local-seek`（默认优先进程内降尾延迟）
- local-seek 的旧代码内容 FTS5 快路与频次排序已删（2026-12-09）：代码内容搜索走 Trigram → rg，
  排序契约恒定确定性（`seek_fts` 仅供多跳复用常量与 helper）；Markdown 文档索引走独立的 `scripts/local_doc_index.py`（`ARGO_LOCAL_DOC_INDEX`，默认开）
- `ARGO_SAUCENAO_API_KEY` / `ARGO_SERPAPI_API_KEY`：反搜图引擎，仅显式反搜时需要

**已停用的引擎**：唯一真源见 `docs/ENGINE_CATALOG.md` 的「已停用」清单（本文件不重复手抄动态计数）。
重新启用需走 `docs/ADDING_NEW_ENGINE.md` 的准入流程，不是把 `enabled` 改回 true。

**新增非开关类架构决策**：按「一事一文件」写入 `docs/adr/*.md`（命名见 `docs/adr/README.md`），不往本文件末尾追加。

**出口纪律**：SSRF 防护（`content_security` / `url_safety`）与 recompute
执行器的默认值不得放宽。这两处是安全边界，放宽需要 owner 明确拍板。

## 工程纪律（唯一来源）

以下每条都在 `references/operations.md` 末尾有完整说明，此处只列结论：

1. **代码看本仓库**，引擎声明看 `engines/specs/*.yaml`（外置 specs 优先覆盖
   `config.yaml` 同名引擎）
2. **宿主入口用 `scripts/link_source.py` 建 symlink 指回来源**，禁止 rsync 或
   多副本；禁止在产品代码里写死主机 skill 路径
3. **新增搜索源只改 spec**，然后 `scripts/sync_backends.py` 派生，不手改 `backends/*`
4. **状态值一律引用 `engine_states` 常量**，不写裸字面量（有机械门禁
   `tests/test_state_literal_drift.py` 拦）
5. **改完先跑秒级检查**，全量回归按需（`/hunt`、`/ui` 专项验收才跑）

## 提交纪律

高风险提交（新增引擎、改路由、改状态词表、动发版或依赖链）**必须**在提交信息
里写清「跑了什么、在 commit 上跑的、没跑什么」。三段固定为 `跑了` / `在 commit` /
`未跑`；确实没漏写 `未跑: 无`，不能整段省略。

口径与示例见 `docs/COMMIT_STANDARD.md`，机械检查是
`tools/lint/check_commit_report.py`。

**理由**：跑了的门禁全绿，没跑的那条门没人知道它该跑——省略不写是默认行为，
而默认行为正是这类事故的成因。

## 回退测试要求

新增测试必须验证它真能抓到退步：把旧实现放回去，新测试要挂。「测试存在」
不等于「测试有效」。做法与示例见 `docs/COMMIT_STANDARD.md` 的「回退测试要求」节。

## 坏例复发处理

`scripts/badcase_ledger.py` 从本机使用日志归集坏例，并按根因聚合出 `seen_days`
（在多少个不同日期出现过）。同一根因跨 **3 个不同日期**出现即触发升级判定
（`check --promote-days 3`），此时它该从错题本挪进硬规则——通常是补一条测试或
一条 lint。词表见 `scripts/engine_states.py` §27，导出格式见 `lessons` 子命令。

`external_ranking`（活网排名漂移）不参与升级判定：它不是 argo 的问题。
