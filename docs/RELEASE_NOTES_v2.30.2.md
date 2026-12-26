# Argo v2.30.2

## English

- **What's New**:
  - **DeepSeek Search API three-modality support**: Expanded DeepSeek search integration into three mutually exclusive capabilities—text search (`deepseek_search`) with native operators (`site:`, `-site:`, `-term`, `-"phrase"`, `lang:`, `after:`, `before:`), long model summaries, authority/rerank signals, and deep full-content delivery; text-to-image search (`deepseek_image`); and image-to-image visual search (`deepseek_visual`) via `--intent image-reverse` (respects paid-source policy), with clear error attribution for content-risk rejections and insufficient balance.
  - **Keenable cloud fetch & keyless search upgrade**: Added Keenable as a cloud L1 fetch lane (auto-switches between authenticated `ARGO_KEENABLE_API_KEY` / `KEENABLE_API_KEY` and keyless fallback) and switched keyless search to REST JSON. Reordered L1 fetch and keyless fallback tiers by real-world reliability and key availability, added automatic Keenable fallback when YouTube has no subtitles or fails metadata fetch, and added `keenable_free` to the general fallback pool.
  - **X Article reconstruction & Guest GraphQL fallback**: Rebuilt long-form X Article bodies (including inline links and code blocks), stopped empty-body false positives on tweet fetches (measured `0 -> 1,102` chars via `tweet` and `1,275` chars in `528.5 ms` via `fetch`), fixed chronological ordering and author self-reply classification in threads/conversations, added embedded forward-quote extraction with honest diagnostics, and added unauthenticated Guest GraphQL fallback when legacy syndication endpoints return HTTP 403.
- **Key Improvements**:
  - **Site, path & date-window precision**: Restored `site:`-scoped queries from zero hits to full hits, added multi-site `site:` handling (including comma-separated sites) without silently dropping domains, supported `site:` path and full-URL pushdown, anchored coarse `--until` dates (`YYYY` / `YYYY-MM`) to end-of-month/year with invalid-date rejection, and isolated date windows and pushdown operators in the engine cache key.
  - **Hot-path performance & write amplification**: Reduced repeated workspace fingerprinting overhead by `91.6%` (`15.9 ms -> 1.34 ms`), sped up fetch module cold import (`58.7 ms -> 47.5 ms`, `-19.1%`) and domain matching (`en`: `-7.5%`, `zh`: `-15.9%`), fanned out multi-source RSS concurrently with a single compact batched cache write (`-85.2%` write amplification), and tightened fast hedging.
  - **Security, concurrency & cache hygiene**: Added SSRF checks at the MCP entry point (blocking `file://` and loopback targets), enforced gzip decompression caps (`20 MB`) with proper header cleanup in the connection pool, fixed cross-thread accounting/warning leakage in local search, unified `ARGO_NO_CACHE=y` across read/write bypass paths, and ensured expired circuit-breaker cooldowns no longer report as `flapping` or trigger stale ledger alerts (`24 -> 2` active).
  - **CLI operators & data-source capability**: Preserved CLI short flags (`-m`, `--amend`) and cloud region identifiers (e.g. `region:us-east-1`) instead of stripping them, kept `country:XX` intact, improved mixed Chinese/English API routing and English RSS language detection, released existing `published_at`, `abstract`, multi-site `OR`, and freshness capabilities across multiple configured sources, and preserved `DeepSeek Search` panel labeling in DSH alongside AbortSignal forwarding and `[S1]` citation normalization.
  - **Release workflow reliability**: Isolated repository-location environment variables during release checks so worktree commits evaluate cleanly.
- **Breaking Changes**: None. Existing defaults and CLI/MCP contracts remain compatible.

---

## 中文

**版本**：2.30.2
**定位**：DeepSeek Search 三模态适配、Keenable 云端抓取与免 key 兜底重排、X Article 正文重建与长串修复、`site:`/时间窗/缓存隔离收口、热路径降耗与安全边界加固。

### 这次更新有什么

- **DeepSeek Search 三模态能力适配**：按文本、以文搜图、以图搜图拆分为三个互斥引擎：`deepseek_search` 支持原生操作符（`site:`、`-site:`、`-词`、`-"短语"`、`lang:`、`after:`、`before:`）、模型长摘要、权威度与重排信号以及深度正文直达；`deepseek_image` 提供以文搜图与缩略图/来源页映射；`deepseek_visual` 接入 `--intent image-reverse`（遵循付费策略），支持公网图片 URL 与本地图片输入；同步补齐内容风控与余额不足的明确错误归因。
- **Keenable 云端抓取与免 key 兜底升级**：新增 Keenable 云端 L1 抓取车道（支持 `ARGO_KEENABLE_API_KEY` 或 `KEENABLE_API_KEY`，无 Key 自动走免 key 通道），免 key 搜索切换为 REST JSON；按有/无 Key 与实测可靠性重排 L1 抓取与免 key 兜底阶梯；YouTube 缺字幕或元数据失败时自动回退 Keenable，并将 `keenable_free` 纳入通用兜底池。
- **X Article 正文重建、长串时序与 Guest GraphQL 热备**：修复 X 长文章正文缺失与空正文假阳性（实测某篇长文 `tweet` 由 `0` 字恢复至 `1,102` 字，`fetch` `528.5 ms` 返回 `1,275` 字）；按时序升序排列长串与对话并准确区分作者自回主串与回复他人；新增内嵌正向引用提取与诚实诊断字段；在旧 syndication 端点返回 HTTP 403 时接入未认证 Guest GraphQL 热备降级。
- **`site:`、路径下推与时间窗缓存隔离**：修复 `site:` 限定查询零命中、多站点（含逗号分隔）静默丢站与学术参数丢失；支持 `site:` 路径与完整 URL 下推；粗粒度 `--until`（`YYYY` / `YYYY-MM`）自动锚定月末/年末并拒识非法年月；将日期窗与下推操作符纳入引擎缓存键，确保不同时间窗与站点条件彼此隔离。
- **热路径性能与写放大优化**：代码指纹轮询中位数由 `15.9 ms` 降至 `1.34 ms`（`-91.6%`）；抓取主入口子进程冷导入由 `58.7 ms` 降至 `47.5 ms`（`-19.1%`）；域匹配英文 `-7.5%`、中文 `-15.9%`；多源 RSS 改为并发扇出与单次紧凑批量落盘（写放大 `-85.2%`），并收紧 fast 对冲。
- **安全边界、并发隔离与告警降噪**：MCP 入口统一执行 SSRF 校验（拦截 `file://` 与回环地址）；连接池解压施加 `20 MB` 上限并剥离失效编码头防二次解压崩溃；修复本地检索跨线程记账与告警丢失；`ARGO_NO_CACHE=y` 收口到单入口同时跳过缓存读写；冷却已过的熔断不再误报 `flapping`，过期坏例告警由 `24` 条降至 `2` 条活跃（`-91.7%`）。
- **CLI 操作符、数据源能力释放与 DSH 收口**：放行 `-m`、`--amend` 等短开关与 `region:us-east-1` 等云区域标识免被误剔，且不阻断紧随的 `country:XX`；收口中英混合 API 路由与纯英文 RSS 源语言识别；释放多个既有数据源的发布时间、摘要、多站点 `OR` 与时效区间下推能力；DSH 插件保持 `DeepSeek Search` 面板标签，补齐 `AbortSignal` 透传、无缓存旁路与 `[S1]` 引用号归一化。
- **发版门禁可靠性**：隔离发版脚本的仓库定位环境变量，修复 worktree 提交时的 pre-commit 误判。

### 验证

- 目标测试与门禁：新增硬化回归用例并通过定向测试，324 个引擎派生件一致性校验通过，`pre-commit` 快门禁 8 片并行全绿。
- 实测收益：X Article `tweet` `0 → 1,102` 字、`fetch` `528.5 ms` / `1,275` 字；指纹轮询 `15.9 ms → 1.34 ms`（`-91.6%`）；RSS 缓存写放大 `-85.2%`；过期告警 `24 → 2` 条（`-91.7%`）。
- 发版检查：将在 `publish` 阶段自动执行全量预检、提交推仓、等待 CI 全绿、打标与发包核验。

### 兼容性

- 无破坏性变更；既有默认开关、CLI 命令与 MCP 工具契约保持向后兼容。
