# Argo v2.26.0

## English

- Smarter default source routing with cold-start exploration, full-tier host-aware web fetching with Crawl4AI cloud rendering and schema-driven extraction, login-free X/Twitter search via Nitter, dual-rate citation quality metrics for deep research, default auto-start daemon, and DSH 0.3.0-rc.1 plugin compatibility.
- **What's New**:
  - **Login-free X / Twitter search (`x_nitter`)**: Added a zero-login Nitter search backend so X/Twitter queries work out of the box without browser cookies or API keys, with automatic instance fallback.
  - **Crawl4AI cloud rendering & full-tier host lane memory**: Added Crawl4AI cloud rendering (`CRAWL4AI_API_KEY`, enabled by default when configured via `ARGO_FETCH_CRAWL4AI`) to the fetch fallback chain alongside TinyFish and local browser rendering. Host-level lane memory now spans L1–L3 lanes and orders cloud renderers by cost, cutting repeated SPA/protected-host fetches from 3 fallback attempts down to 1 direct jump (simulated repeat fetch: 171.3 ms -> 64.6 ms, -62.3%).
  - **Dual-track content delivery & adaptive crawl stopping**: `fetch` now delivers a cleaned `content_fit` track alongside the main content (`ARGO_FETCH_DUAL_TRACK=1` by default, removing boilerplate and navigation without altering `--focus` query filtering). `crawl` with `--question`/`--query` now stops adaptively when sufficient distinct content blocks are covered or consecutive batches yield zero new information gain.
  - **Schema-driven structured extraction**: `argo extract` supports `--schema-file` and `--describe` for CSS-selector extraction with per-host caching and automatic disable-on-drift fallback; `fetch` also opportunistically attaches `structured` output at zero extra network cost when a host already has a validated cached schema.
  - **Citation recall/precision & primary-cluster coverage**: Deep and wide research reports now report sentence-level citation recall and citation precision, and upgrade topic coverage grading to count independent primary-source clusters so repeated secondary syndications no longer inflate coverage.
  - **`argo runtime` diagnostic command**: Added `argo runtime` to inspect the active Python interpreter and optional accelerator status (`numpy`, `rapidfuzz`, `curl_cffi`).
- **Key Improvements**:
  - **Source selection promoted to default `on`**: Unified source selection is now active by default (`ARGO_ROUTER_V2=on`, with `shadow` and `off` still available) together with lightweight cold-start exploration (`ARGO_SELECT_UCB=0.10`, `=0` to disable) and domain-primary protection. Added `argo stats router-shadow` for order-diff inspection and fail-safe fallback when runtime state cannot be read.
  - **Daemon default auto-start & runtime freshness**: `ARGO_DAEMON` now defaults to auto-start on search (`ARGO_NO_DAEMON=1` to opt out), reports per-request elapsed time accurately on cached replays, carries proxy settings safely on fast paths, and runs idle maintenance for quarantined-source recovery and quota sync. Interpreter selection now re-validates cached runtimes when a better managed environment becomes available, and the full dependency profile includes `numpy` and `rapidfuzz`.
  - **Routing & ranking accuracy**: Route decision caches automatically invalidate when routing code changes; city names and landmark terms no longer trap general Chinese queries into map-only routes; semantic-matched sources are promoted to lead even when already in the combo; finance and legal long queries now auto-enable field-weighted BM25 relevance; local search exposes `structural` and `multihop` modes through MCP.
  - **DSH plugin & compact skill budget**: Adapted the DSH plugin to DSH `0.3.0-rc.1` with a cleaner export surface and non-fatal warnings for unknown `argoEnv` keys. Trimmed `SKILL.md` into the 7.6 KB resident context budget.
- **Breaking Changes**:
  - `ARGO_ROUTER_V2` now defaults to `on` (previously `shadow`) and `ARGO_SELECT_UCB` defaults to `0.10` (previously `0`). Set `ARGO_ROUTER_V2=off` or `ARGO_SELECT_UCB=0` to restore legacy ordering.
  - `ARGO_DAEMON` now defaults to auto-start; set `ARGO_NO_DAEMON=1` or `ARGO_DAEMON=0` for cold per-process execution.

---

## 中文

**版本**：2.26.0
**定位**：选源代数默认转正与冷启动探索、全车道声明式抓取与 Crawl4AI 云渲染、正文双轨与自适应爬取停机、Schema 驱动抽取、免登录 X 搜索、研究引用双率与 Daemon 默认自启。

### 这次更新有什么

- **免登录 X / Twitter 搜索（`x_nitter`）**：新增免登录 Nitter 搜索通道，无需 Cookie 或密钥即可直接检索 X 公开内容，并支持多实例自动回退。
- **Crawl4AI 云渲染与全车道 Host 记忆**：抓取降级链接入 Crawl4AI 云端渲染（配置 `CRAWL4AI_API_KEY` 后默认开启，可用 `ARGO_FETCH_CRAWL4AI=0` 关闭）；Host 级车道记忆扩展至 L1–L3 全车道并按成本排序云渲染车道，强风控或 SPA 站点二次抓取由多级试探降至单次直跳（基准对比：171.3 ms / 3 次调用降至 64.6 ms / 1 次调用，耗时 -62.3%）。
- **正文双轨交付与爬取自适应停机**：网页抓取默认并行产出净化轨 `content_fit`（`ARGO_FETCH_DUAL_TRACK=1`，去目录与样板块，与 `--focus` 查询聚焦正交）；`argo crawl` 带 `--question`/`--query` 时按批信息增益自动停机，避免无效深爬。
- **Schema 驱动结构化抽取**：`argo extract` 新增 `--schema-file` 与 `--describe`，支持按 Host 缓存并在连续未命中时自动停用回退；普通 `fetch` 命中同 Host 已缓存 Schema 时自动零额外开销挂载 `structured` 字段。
- **研究引用双率与独立一手簇覆盖**：深度研究与广泛研究新增引用召回率与引用精确率双指标；主题覆盖度改为按独立一手来源聚类判定，避免多条同源转述虚高覆盖等级。
- **选源代数默认转正与路由精度修复**：`ARGO_ROUTER_V2` 默认切为 `on`（保留 `shadow`/`off`），`ARGO_SELECT_UCB` 默认开启 `0.10` 防止新源冷启动饿死，新增 `argo stats router-shadow` 查看新旧顺序差异，并保护领域主源不被挤出前二。路由决策缓存支持改后自动失效；修复城市名与「景点/名胜/地标」误锁地图路由、语义命中源未前置等问题；`finance` 与 `legal` 长查询自动启用字段加权 BM25 相关度。
- **Daemon 默认自启与 `argo runtime` 诊断**：`ARGO_DAEMON` 改为默认按需自启（可用 `ARGO_NO_DAEMON=1` 关闭），修复缓存回放耗时显示与快路径代理透传，空闲期自动执行隔离源半开复测与额度同步；新增 `argo runtime` 子命令，解释器择优自动校验缓存是否仍为最优环境，完整依赖档补齐 `numpy` 与 `rapidfuzz`。
- **DSH 插件与常驻上下文瘦身**：适配 DSH `0.3.0-rc.1` 并收敛导出面，未知 `argoEnv` 开关改为告警跳过不再阻断插件激活；`SKILL.md` 压回 7.6 KB 常驻预算；本地检索通过 MCP 透传 `structural` 与 `multihop` 模式。

### 验证

- 覆盖 v2.25.0 之后 24 笔提交，同步更新文档、开关表与评测基线。
- 本地快门禁（122 个测试文件 4 片并行 + 318 引擎派生件一致性校验 + DSH 插件 212 项 Node 单测）、离线回放（6/6）、排序金标（18/18，MRR@10=1.0000，nDCG@10=0.9908）与矩阵路由评测（213 PASS / 0 FAIL）全部通过。
- 发布流程在打标签前自动执行全量回归测试。
- 未在本版发布时真机重跑的项目：Windows 真机环境、付费云渲染与开放平台真实配额联网调用。

### 兼容性

- `ARGO_ROUTER_V2` 默认值由 `shadow` 升为 `on`，`ARGO_SELECT_UCB` 默认值由 `0` 升为 `0.10`；如需回退旧顺序，可显式设置 `ARGO_ROUTER_V2=off` 或 `ARGO_SELECT_UCB=0`。
- `ARGO_DAEMON` 改为默认自启；如需强制冷进程执行，可设置 `ARGO_NO_DAEMON=1` 或 `ARGO_DAEMON=0`。
- 既有 `--agent`、`--json`、`--yaml`、`--envelope` 与日常 CLI / MCP / DSH 插件用法保持向后兼容。
