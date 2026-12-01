# Argo v2.21.0

## English

- **Budget-bounded execution, domain-aware BM25 relevance, staged deep research, and Official MCP Registry readiness** — wall-clock timeouts now hold across redirects, retries, fan-out engines, and MCP stdio; academic and medical search gain domain-default BM25 relevance; deep research executes in question-aware stages with evidence-first stopping; `argo-search` now ships with `mcpName` for Official MCP Registry publishing.
- **What's New**:
  - **Two New Keyless Sources (`youtube` & `appstore`)**: Zero-key search support added for YouTube video discovery and Apple App Store listings (bringing the catalog to **316 engines**), with domain routing protection so niche vertical sources are not crowded out.
  - **Domain-Default BM25 Relevance (`ARGO_RELEVANCE_BM25`)**: Corpus-level BM25 relevance is now enabled by default for `academic` and `medical` abstract pools (verified on BEIR human qrels: **SciFact +17.8%**, **NFCorpus +2.3%** nDCG@10), while general web search stays off by default to preserve web ranking stability. Override anytime with `ARGO_RELEVANCE_BM25=1` or `ARGO_RELEVANCE_BM25=0`. Built-in anti-stuffing and anchor guards apply across the blended score so keyword-stuffed pages cannot outrank genuine papers.
  - **Staged Deep Research & Evidence Stopping**: `argo research` now executes work packages in stages by question type, automatically appending counter-evidence packages for comparison queries and stopping early once independent primary sources agree or the package budget is reached (without skipping pending counter-evidence when primary sources are missing).
  - **Incremental Grounding Check, `next_actions`, and `content_trust`**: Search, fetch, and research outputs now carry uniform `content_trust: "untrusted"` tagging with boundary-marker sanitization across CLI and MCP paths, dynamic `next_actions` guidance for high-consequence queries and known-URL handoffs, and incremental `grounding_delta` checks to flag hollow retellings.
  - **Official MCP Registry Readiness**: `package.json` now includes `"mcpName": "io.github.taxueseek/argo"` aligned with `server.json` for Official MCP Registry verification.
- **Key Improvements**:
  - **End-to-End Wall-Clock Budget Enforcement**: Single-engine calls, multi-hop HTTP redirects, connection-pool reuse, RSS feeds, curl/reverse-image/redirect resolvers, JS-challenge retries, local search fallback, variant recall waves, and MCP stdio exchanges now share a strict, non-loosening wall-clock budget (preventing single slow or fan-out engines from stretching a call by 6× or occupying over half of search latency).
  - **Finance Routing & Policy-Aware Cache**: Company names containing city names (e.g., Ningde / Beijing / Shanghai) no longer trigger geographic POI overrides that crowd out financial news sources in finance domains (`stock_query`, `sec_filings`, etc.); real-world finance queries improved from **1 quote snapshot → 5–8 news & quote results**; combo caches now invalidate reliably on config, engine-spec, or ranking/routing flag changes.
  - **DSH Plugin & Cross-Platform Fixes**: Selection overlay moved to the official `shell.overlay` slot; plugin detail card migrated to `plugins.detail.section`; `selectionPill` and `sidebarEntry` toggles moved into host configuration with live sync; Windows `npx` spawn, `ego-search` error reporting, and TypeScript checks fixed.
  - **Acknowledgments**: Thanks to `@OMSociety` for Issue #60, PR #61, and PR #62 (DSH plugin overlay slot, settings-driven UI toggles, and Windows test portability), and `@Claude Code` for evidence-gate review and regression coverage.
- **Breaking Changes**: None. Existing CLI flags (`--agent`, `--json`, `--yaml`, `--envelope`), MCP tool schemas, and sub-skill contracts remain fully backward-compatible.

---

## 中文

**版本**：2.21.0
**定位**：预算闸全链路收口、学术与医学域默认开启语料级 BM25、研究包按问法分阶段早停，并补齐 Official MCP Registry 发布所需元数据与 DSH 插件跨平台稳定性。

### 这次更新有什么

- **预算闸从连接层到子进程全链路收口**：单次引擎调用、HTTP 多跳重定向、连接池复用、RSS 种子、curl 回退、解链与反搜图、JS 挑战重试、本地检索双段回退、变体召回波与 MCP stdio 交换统一共用同一份只收紧不放宽的墙钟预算，彻底消除扇出或超时引擎将单次搜索拖慢数倍的问题。
- **学术与医学域默认开启语料级 BM25（`ARGO_RELEVANCE_BM25`）**：在公开人工标注集（BEIR）上实测，学术摘要池 **SciFact +17.8%**、医学摘要池 **NFCorpus +2.3%**，通用网页域维持默认关闭以守住既有排序稳定性；支持通过 `ARGO_RELEVANCE_BM25=1/0` 显式覆盖。混合分同步受堆砌惩罚与核心锚点门禁保护，实测堆砌页不再反超正常论文，无锚点噪声页被压回低分段。
- **研究包按问法分阶段与早停**：`argo research` 支持按问法类型分阶段执行，比较类问题自动补充后置反证包，在两份独立一手源达成一致或预算耗尽时提前止损；当正题未拿到一手证据时，不再错误跳过后置反证阶段。
- **新增 2 个免 Key 数据源（`youtube` / `appstore`）**：引擎库增至 **316 个**，补齐视频检索与 App Store 检索免密覆盖。
- **增量差集验货、`next_actions` 与统一不可信边界**：搜索、正文抓取与研究包（CLI 与 MCP 路径）统一附加 `content_trust: "untrusted"` 并清洗边界标记；高后果查询与已知 URL 分流自动返回下一步 `argo fetch` 指令（`next_actions`）；新增增量差集验货（`grounding_delta`）识别空洞复读页。
- **财经路由免地名劫持与策略感知缓存**：含地名的公司名（如宁德时代、北京银行、上海机场）不再被地理 POI 源抢占财经组合位，实测「宁德时代 三季度 毛利率」由 **1 条行情快照 → 5–8 条行情与研报资讯**；组合缓存键升级为配置内容、外置引擎声明与关键开关的摘要指纹，改配置或切开关即刻生效。
- **DSH 插件与 Official MCP Registry**：吸纳社区 PR #61 / PR #62（划词浮层挂回官方 `shell.overlay` 槽位、插件详情区改挂、界面双开关纳入宿主配置并支持热同步），修复 Windows 启动与工作台错误透传，并为 npm 包补齐 `mcpName` 以支持 Official MCP Registry 双向校验。
- **致谢**：感谢 `@OMSociety` 提交 Issue #60、PR #61 与 PR #62，帮助修复 DSH 插件槽位、界面配置化开关与跨平台测试问题；感谢 `@Claude Code` 参与证据门禁复审与回归覆盖。

### 验证

- `scripts/pre-commit`（98 项 Python 快门禁 4 片并行 + 变更感知增量单测 + 316 引擎派生件一致性 + `ego-search` 子技能 + 165 项 DSH 插件 Node 单测）与 DSH 插件 `npm run typecheck` 全部通过。
- 实测验证：财经域含地名公司名查询 1 条 → 5–8 条；BM25 堆砌页与无锚点噪声页均被护栏稳定压制；预算耗尽路径不再触发多跳重定向放大或误报 SSRF 拦截。

### 兼容性

- 无破坏性变更。`--agent`、`--json`、`--yaml`、`--envelope`、MCP 工具面及既有子技能接口保持完全向后兼容。
- `ARGO_RELEVANCE_BM25` 在 `academic` 与 `medical` 域默认开启，其余域默认关闭；可通过环境变量 `ARGO_RELEVANCE_BM25=0/1` 显式覆盖。
