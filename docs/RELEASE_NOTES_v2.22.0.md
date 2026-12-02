# Argo v2.22.0

## English

- **Default in-process two-pass contrastive reranking, fail-closed content security with context-aware false-positive reduction, wide-research citation & source-independence gates, and self-healing circuit breaker with default PII log scrubbing.**
- **What's New**:
  - **In-Process Two-Pass Contrastive Reranking (`ARGO_LOOP_RERANK`, enabled by default)**: Adds zero-I/O two-pass contrastive refinement on top of existing relevance scoring, delivering **6/6 positive gains** across 285 BEIR human-annotated queries (up to **+3.70 pts nDCG@10** on general search and **+2.08 pts** on top of academic BM25) with **< 1 ms/query** overhead. Set `ARGO_LOOP_RERANK=0` anytime to fall back to single-pass ranking. The superseded `ARGO_ADAPTIVE_TAIL` toggle has been removed from CLI and DSH plugin settings.
  - **Fail-Closed Search Content Security & Sentence-Level Context Downgrade**: Search result titles, snippets, and summaries now pass through a fail-closed content security gate alongside "text-as-data" handling rules. Detected threats are sanitized and flagged with `content_quarantined` and a structured `content_quarantine_reason` distinguishing real threats from detector faults; detector failures quarantine content safely instead of passing raw text through. Sentence-level context downgrade prevents false positives on security writeups, definitions, and environment configuration tutorials while blocking wrapped instructions and same-sentence paraphrases.
  - **Wide-Research Citation Binding & Source Independence Gates**: `argo-wide-research` adds an opt-in citation binding gate (`--cite-bind`) and a default-on source independence audit across CLI and DSH plugin paths. Dangling citations, fabricated numbers, and mismatched quotes downgrade confidence caps and fail the gate; syndicated wire stories and multi-site reposts are clustered so mirrored articles are no longer counted as independent corroboration. Handles full-width/parenthetical citations, thousands separators, percentages, English magnitude suffixes, numeric ranges, and wire datelines consistently across languages.
  - **Self-Healing Circuit Breaker, Attribution Split & Default PII Log Scrubbing**: Half-open probes returning empty results now cleanly close the circuit breaker instead of leaving engines stuck in cooldown for weeks. Search attribution separates scheduled skips (cooldown, missing key, budget) from genuine engine failures with consistent output fields. Usage logs upgrade to schema v2 with always-on PII scrubbing (emails, phone numbers, IDs, order numbers, local usernames, and tokenized URLs) that refuses to write raw records if scrubbing fails, plus automatic exclusion of evaluation traffic.
- **Key Improvements**:
  - **Stale-Cache Fallback on Refresh Failure**: When a cached skill catalog expires and upstream refresh fails, Argo now falls back gracefully to the existing cache instead of returning an error.
  - **DSH Plugin Parity**: Synced `ARGO_LOOP_RERANK` settings and unified citation/source-independence enforcement rules between CLI and the DSH plugin.
  - **Docs, Release Hygiene & Test Coverage**: Added end-to-end workflow and one-command install guidance across all five README languages; fixed historical release acknowledgment checks; recovered 20 previously uncollected unit tests with a structural guard.
  - **Acknowledgments**: Thanks to `@Cursor` and `@Claude Code` for contributions to wide-research verification gates, content security hardening, and regression coverage.
- **Breaking Changes**: None. Existing CLI flags (`--agent`, `--json`, `--yaml`, `--envelope`), MCP tool schemas, and sub-skill interfaces remain backward-compatible. Note that `ARGO_LOOP_RERANK` is now enabled by default (`ARGO_LOOP_RERANK=0` disables it) and the obsolete `ARGO_ADAPTIVE_TAIL` toggle has been removed.

---

## 中文

**版本**：2.22.0
**定位**：默认开启零额外网络开销的双遍对比重排、搜索结果接入 fail-closed 内容安全门禁与句级语境降级、多轨深度研究补齐引用句绑定与来源独立性双门禁，并收口熔断自愈与日志默认隐私脱敏。

### 这次更新有什么

- **默认开启进程内双遍对比重排（`ARGO_LOOP_RERANK`）**：在现有相关性精排之上新增零额外网络 I/O 的双遍对比精炼，经公开人工标注集（BEIR 285 条 qrels）实测 **6/6 组全正增益**（通用搜索最高 **+3.70 pts nDCG@10**，学术域在 BM25 之上再涨 **+2.08 pts**），单次查询额外耗时 **< 1 ms**；保留 `ARGO_LOOP_RERANK=0` 逃生开关可随时回退单遍精排。同步清理已证伪的旧开关 `ARGO_ADAPTIVE_TAIL`，并在 DSH 插件配置中同步替换为 `ARGO_LOOP_RERANK`。
- **搜索结果内容安全门禁（fail-closed）与句级语境降级**：搜索结果的标题、摘要与概要统一过内容安全门禁，并配套「文本即数据」执行守则；命中威胁时替换为清洗文本并标记 `content_quarantined` 及 `content_quarantine_reason`（明确区分真实威胁与检测器异常），检测器缺失或异常时默认 fail-closed 隔离占位，避免原文漏放。新增按命中所在句判定的语境降级，安全文章、协议定义与 `.env` 配置教程不再被误杀，同时拦截同句转述与包装指令绕过。
- **多轨深度研究双门禁（引用句绑定 + 来源独立性审计）**：`argo-wide-research` 新增可选引用句绑定门禁（`--cite-bind`）与默认开启的来源独立性审计，CLI 与 DSH 插件双端规则统一。可拦截悬空引用、伪造数字与引号错配并自动降级证据上限，并自动聚类转载稿与中英文通讯社电头，避免「多站同稿」被误判为独立交叉印证；兼容圆括号/全角/分号引用写法、千分位逗号、百分号、英文量级与数字区间。
- **熔断器自愈、调度归因分流与日志默认隐私脱敏**：修复半开态探测返回空结果未关闭熔断导致引擎长期卡死的问题；搜索归因将调度跳过（熔断冷却、缺密钥、预算耗尽）与真实引擎失败分流，结果字段稳定完整；使用日志升级为 schema v2 并默认自动脱敏邮箱、手机号、身份证号、长订单号、本机路径用户名与带凭据链接（脱敏失败时 fail-closed 拒写原文），评测流量自动隔离不污染日常日志。
- **缓存降级、五语文档与测试补齐**：过期技能目录刷新失败时自动降级沿用旧缓存；五语 README 补充端到端工作流与一键安装说明；修复已发布版本致谢倒查边界，并找回此前未被收集的 20 条单元测试且加装结构门禁。
- **致谢**：感谢 `@Cursor` 与 `@Claude Code` 参与深度研究门禁、内容安全加固与回归测试覆盖。

### 验证

- `scripts/pre-commit`（107 项 Python 快门禁 4 片并行 + 变更感知增量单测 + 316 引擎派生件一致性 + `ego-search` 子技能 + 180 项 DSH 插件 Node 单测）与全量 `pytest tests/ -q` 回归通过。
- 实测验证：BEIR 285 条 qrels 6/6 组正增益且延迟增量 < 1 ms/query；内容安全门禁对注入探针与检测器故障均 fail-closed 隔离且不放行原文；含 PII 查询落盘全部转为占位符；半开态卡死引擎探测空结果后正常恢复 `closed`。

### 兼容性

- 无破坏性变更。`--agent`、`--json`、`--yaml`、`--envelope`、MCP 工具面及既有子技能契约保持完全向后兼容。
- `ARGO_LOOP_RERANK` 默认开启，可通过 `ARGO_LOOP_RERANK=0` 关闭回退单遍精排；已移除无增益的旧开关 `ARGO_ADAPTIVE_TAIL`。
