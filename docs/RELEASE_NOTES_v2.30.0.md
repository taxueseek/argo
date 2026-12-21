# Argo v2.30.0

## English

- **What's New**:
  - **Kaze v2 Playwright MCP support (`argo-search`)**: Updated the Kaze runtime adapter to the new 4-tool Playwright MCP surface (`browser_run_code`, `browser_snapshot`, `browser_tabs`, `browser_docs`), reducing per-query IPC round-trips from 6–8 calls to 1. Availability probing is now a zero-side-effect Unix socket check so an unopened Kaze browser is no longer misreported or silently launched (opt-in via `ARGO_SEARCH_KAZE_ALLOW_LAUNCH=1`).
  - **Site profiles & domain stats**: Added `argo site audit|revisit|list|show <url>` to archive site audits and re-check only changed items cheaply, plus `argo stats domains` to rank frequently visited domains and suggest profiling candidates.
  - **MCP handshake self-test & dry-run diff**: Added `argo mcp test` for real stdio handshake verification and `--dry-run` diff preview on `argo mcp inject`.
  - **Academic retrieval & verification upgrades**: Added strong-identifier resolution, field-level verification, title-exact channels, full-text reachability, venue tiers, citation velocity, version merging, and topic-gap summaries.
  - **Public QA benchmark baselines**: Added SimpleQA Verified and Chinese-SimpleQA smoke evaluation harnesses with restrained README reporting.
- **Key Improvements**:
  - **Paid source policy respect (`ARGO_PAID_SEARCH=off`)**: News intent now cleanly falls back to the news-priority free route (`engine=auto`, `domain=news`) with an explicit degradation reason instead of auto-selecting paid `deepseek_search` in `auto` and `deep` modes. Explicit `--engine deepseek_search` still takes priority.
  - **Xiaohongshu & Bilibili browser extraction fixes**: Fixed Xiaohongshu returning 0 results despite being logged in (previously matching empty cover anchors) and Bilibili titles capturing view count/duration strings instead of video titles.
  - **Routing accuracy & cold-start latency**: Upgraded daily/local/deep/wide-research routing with a zero-dependency semantic prototype classifier (blind-test score 46% → 75%), anchored narrow-pool contracts, and faster cold YAML parsing, routing, deduplication, and reranking.
  - **arXiv query compilation & reliability**: Compiled multi-word arXiv queries to remove noisy OR recall, widened nightly canary timeouts, hardened env fast-path change detection against same-size timestamp-preserving edits, and fixed four P0–P2 issues surfaced by LoHoSearch stress testing.
  - **Plainspoken CLI copy**: Renamed jargon-heavy user-facing labels (e.g., source-selection trace headers) to clearer wording.
- **Breaking Changes**: None. All existing defaults and CLI/MCP interfaces remain compatible.
- **Acknowledgments**: Thanks to @OMSociety for reporting and submitting fixes for PDF page/password support in `argo_fetch` (Issue #87 / PR #88) and the `ARGO_PAID_SEARCH=off` news-intent routing bug (Issue #91 / PR #92).

---

## 中文

**版本**：2.30.0
**定位**：Kaze v2 登录态适配与提取修复、付费策略严格遵守、学术检索与路由精度全面升级、站点档案与 MCP 实测自检。

### 这次更新有什么

- **Kaze v2 Playwright MCP 适配与零副作用探测**：`argo-search` 的 Kaze 适配器全面迁移至新版 4 工具 Playwright MCP，单次调用完成打开页面、等待就绪、提取与墙检，往返次数从 6–8 次降至 1 次；就绪探测改为零副作用 Unix socket 快检，未启动 Kaze 时不再谎报可用或静默冷启动浏览器（如需允许按需拉起，可设 `ARGO_SEARCH_KAZE_ALLOW_LAUNCH=1`）。
- **小红书与 B 站浏览器提取修复**：修复小红书已登录却因命中空文本封面链接导致 0 条结果的问题（`--runtime auto` 在 Helium 未登录时可无缝降级 Kaze 返回 5 条真实笔记）；修复 B 站浏览器搜索标题被抓成播放量/时长的问题。
- **关闭付费搜索时不再误选付费新闻源**：设置 `ARGO_PAID_SEARCH=off` 后，`--intent news`（含 CLI 与 MCP 入口、`auto` 与 `deep` 模式）正确回落至免费新闻优先路由并标明降级原因；用户显式指定 `--engine deepseek_search` 仍保持最高优先级。
- **学术检索管线全面升级**：补齐强标识解析、字段级核验、标题精确通道、正文直达与分项表，以及会议/期刊分级、引用速度、版本合并与专题缺口提示。
- **路由精度与冷启动提速**：引入零依赖语义原型分类与多特征本地评分（盲测总分 46% → 75%），收紧锚点与窄池契约；同步优化冷态配置解析、路由选源、去重与重排热路径。
- **站点档案与域名统计**：新增 `argo site audit|revisit|list|show <url>`（审计即存档、复访廉价探测、只重测变化条目）与 `argo stats domains`（按域名聚合常用站并建议建档）。
- **MCP 真实握手自检与预览**：新增 `argo mcp test` 验证真实 stdio 握手，并为 `argo mcp inject` 新增 `--dry-run` 差异预览。
- **公开评测基线与可靠性加固**：接入 SimpleQA Verified 与 Chinese-SimpleQA 冒烟评测并在 README 补充克制口径说明；修复 arXiv 多词查询 OR 垃圾召回、LoHoSearch 压测暴露的 4 项问题及环境缓存签名遗漏；用户可见文案进一步去黑话通俗化。

### 验证

- 目标测试与门禁：`py_compile` + `pytest sub-skills/argo-search/tests/ tests/test_silent_catch_gate.py -q`（29 passed）；真实端到端验证 `argo argo-search search "AI编程" --engine xiaohongshu --runtime auto --n 5`（Browse 空结果自动降级 Kaze 返回 5 条真笔记）；同题对照实测 Browse 与 Kaze v2 速度、正文量、snapshot 体量与 RSS 内存。
- 付费开关回归：`ARGO_PAID_SEARCH=off` 在 CLI 与 MCP 两条入口下均正确回落至免费新闻路由。
- 发版检查：将在 `publish` 阶段自动执行全量预检、打标、推仓与发包核验。

### 兼容性

- 无破坏性变更；所有既有默认开关、CLI 命令与 MCP 工具契约保持向后兼容。
- 外部贡献致谢：感谢 @OMSociety 反馈并提交 `argo_fetch` PDF 选页/密码参数（Issue #87 / PR #88）与 `ARGO_PAID_SEARCH=off` 新闻意图误选付费源修复（Issue #91 / PR #92）。
