# Argo v2.27.0

## English

- Major DSH plugin & workbench upgrade (domain packs, hotspot & watch radar, native embedded sessions, instant first-paint loading, DSH 0.3.0-rc.2 & CUA cooperation), `selectolax`-accelerated HTML parsing with `trafilatura` malformed-page fallback, honest minimal output contract, explicit Grok native search (`grok_x`/`grok_web`, 320 total sources), `ego-search` Tier-0 direct API + AI web search, 5-language settings UI, and Windows CI / MCP stability hardening.
- **What's New**:
  - **DSH Workbench, Domain Packs & Hotspot Radar**: Upgraded the DSH plugin workbench with orthogonal Quick Search / Deep Research / Wide Research modes, built-in vertical domain packs (General, Academic, Industry & Companies, Tech & Dev, Sports, customizable by users), 3-tier evidence badges, embedded native chat views with smoother streaming, and a unified Daily Hotspots & Continuous Watch radar with archive and comparison views. Legacy watches migrate automatically into unified topics, and settings are flattened into clear, jargon-free sections.
  - **DSH `0.3.0-rc.2` & CUA Cooperation**: Adapted to DSH `0.3.0-rc.2` and parallel tool calling; added `argo mcp inject|undo|status --cua` to register the DSH CUA companion MCP entry without altering existing `argo` entries.
  - **`selectolax` Fast HTML Parsing & `trafilatura` Fallback**: Added `selectolax` (Lexbor) to the `fast` acceleration profile and `argo runtime` probe for HTML SERP parsing (16.6x–17.3x faster on real SERP pages) and anti-bot link checks (22.9x–34.5x faster), with seamless fallback to BeautifulSoup when absent. Added `trafilatura` strictly as an empty-result fallback to rescue malformed HTML pages (`ARGO_TRAFILATURA_FALLBACK=0` to disable, zero overhead on normal pages).
  - **Explicit Grok Native Search (`grok_x` / `grok_web`)**: Added explicit-only Grok native X Search and Web Search backends (total catalog now 320 sources); default free auto-routing remains unchanged unless explicitly selected.
  - **Honest Output Contract**: Standardized `outcome` (`ok`/`empty`/`partial`/`error`) and `truncated` envelope headers across search outputs, removing error-placeholder rows and trimming `SKILL.md` by 10.5% (7,368 -> 6,591 chars).
  - **`ego-search` Tier-0 Direct API & AI Web Platforms**: Added browser-free Tier-0 structured API retrieval (GitHub, Wikipedia, npm, StackOverflow, HackerNews, HuggingFace) with automatic browser fallback, concurrent search across 26 search/vertical sites and 11 AI web platforms, multi-engine consensus ranking, and `--compact` output while cutting code volume by over 50%.
  - **5-Language Settings UI**: Localized both read-only and editable settings pages into Chinese, English, Japanese, Korean, and Spanish (`--lang` or `ARGO_UI_LANG`).
- **Key Improvements**:
  - **Instant First-Paint & Hot-Path Speedups**: DSH plugin registers sidebar and overlay slots immediately with lazy-loaded markdown/intel panels and zero blocking startup I/O. Native fast entry cuts steady-state cached search latency from 54.9–67.8 ms down to 2.95 ms; routing and source selection reuse per-session snapshots; `fetch` checks cache before `robots.txt` and adds `fetch --verify`.
  - **Budget, Security & Windows Reliability**: Shared wall-clock budgets propagate across worker threads; redaction failures now fail closed instead of leaking unredacted text; added Windows fast-gate CI, unified atomic writes with `WinError 5` retry, and isolated non-interactive subprocess `stdin` across engines to prevent persistent MCP hangs.
- **Breaking Changes**:
  - None. Existing CLI, MCP, and DSH plugin workflows remain backward compatible; `grok_x` / `grok_web` are explicit-only, and redaction fail-closed only affects error paths.
- **Acknowledgments**:
  - Thanks to @OMSociety (with @Claude Code) for PR #75, PR #76, PR #77, PR #78, PR #79, and PR #81 covering explicit Grok native search, Windows process-lock & cross-platform evaluation isolation, and persistent MCP subprocess stdin hardening.

---

## 中文

**版本**：2.27.0
**定位**：DSH 情报工作台与领域包大升级（适配 DSH 0.3.0-rc.2 与 CUA 协同）、`selectolax` 极速 HTML 解析与 `trafilatura` 畸形页兜底、诚实极简输出契约、显式 Grok 原生搜索（总源数达 320）、`ego-search` Tier-0 直取与 AI 网页并发检索、五语设置页及 Windows 跨平台加固。

### 这次更新有什么

- **DSH 情报工作台、领域包与热点关注雷达**：工作台升级为「快速搜索 / 深度研究 / 广泛研究」正交检索，内置通用、科研学术、行业与公司、科技与开发、体育赛事五套垂直领域包（支持用户自定义覆盖），结果卡片展示三级证据口径徽章；新增双视图内嵌原生会话与前端流式渲染优化；整合每日热点、持续关注雷达、资料档案库与对比分析，原有定时关注自动迁移收敛为统一主题调度，设置页压平为清晰分区并全面去黑话。
- **DSH `0.3.0-rc.2` 适配与 CUA 协同**：完成 DSH `0.3.0-rc.2` 兼容与并行工具调用适配；新增 `argo mcp inject|undo|status --cua`，支持在不改动既有 `argo` 配置的前提下接入 DSH 自动电脑操作（CUA）伴随服务。
- **`selectolax` 极速解析与 `trafilatura` 畸形页兜底**：HTML 搜索结果解析与反爬检测优先使用 `selectolax`（Lexbor），实测 SERP 解析提速 16.6–17.3 倍、大页链接检测提速 22.9–34.5 倍，随 `fast` 加速档分发并纳入 `argo runtime` 探针，未安装时自动回退 BeautifulSoup；新增 `trafilatura` 仅在主路抽取为空时兜底救回畸形 HTML 正文（可用 `ARGO_TRAFILATURA_FALLBACK=0` 关闭），正常页面零额外开销。
- **诚实极简契约与显式 Grok 原生搜索**：全链路清零错误占位返回，统一输出 `outcome`（`ok`/`empty`/`partial`/`error`）与 `truncated` 信封头；`SKILL.md` 进一步瘦身 10.5%（7368 → 6591 字符）。合入社区 PR 新增显式 `grok_x` 与 `grok_web` 原生搜索（总搜索源达 320 个），仅显式指定时调用，不影响默认免费自动路由。
- **核心热路径提速、预算与安全加固**：DSH 插件首帧秒显并按需加载附属模块，启动零阻塞 I/O；原生快入口将稳态缓存命中耗时从 54.9–67.8 ms 降至 2.95 ms；路由与选源热路径会话级缓存收口；网页抓取缓存前置并补齐 `fetch --verify`；总墙钟预算跨线程共用不再超支；脱敏失败改为 fail-closed 拒绝输出未脱敏原文。
- **`ego-search` Tier-0 直取与 AI 网页并发检索**：新增 GitHub / Wikipedia / npm / StackOverflow / HackerNews / HuggingFace 免浏览器 Tier-0 结构化直取（失败自动降级浏览器），支持 26 个搜索/垂直站与 11 个 AI 网页平台并发检索、多端共识排序与 `--compact` 紧凑输出，同时代码量精简超 50%。
- **五语设置页与 Windows 跨平台加固**：只读与编辑设置页全面支持中/英/日/韩/西五语本地化（`--lang` 或 `ARGO_UI_LANG` 切换）；Windows 快门禁接入 CI，原子写与 `WinError 5` 重试全链路收敛，非交互子进程全面隔离标准输入避免常驻 MCP 阻塞。

### 验证

- 覆盖 v2.26.0 之后 26 笔提交，同步更新文档、开关表、320 源目录与对外证据图。
- 本地快门禁（127 个测试文件 4 片并行 + 320 引擎派生件一致性校验 + DSH 插件 238 项 Node 单测）、离线回放（6/6）、发版与依赖契约测试（72/72）及矩阵路由离线评测全部通过。
- 发布流程在打标签前自动执行全量回归测试。
- 未在本版发布时真机重跑的项目：Windows 真机环境、付费 Grok / 云渲染与开放平台真实配额联网调用。

### 兼容性

- 既有 `--agent`、`--json`、`--yaml`、`--envelope` 与日常 CLI / MCP / DSH 插件用法保持向后兼容。
- `grok_x` / `grok_web` 为显式专用引擎，不改变默认自动路由；`trafilatura` 兜底默认仅在空结果时生效，可通过 `ARGO_TRAFILATURA_FALLBACK=0` 关闭；旧版 DSH 定时关注数据首次启动自动无损迁移。

### 致谢

- 感谢 @OMSociety（协同 @Claude Code）贡献 PR #75、PR #76、PR #77、PR #78、PR #79 与 PR #81，完善显式 Grok 原生搜索、Windows 进程锁探测、跨平台评测隔离与常驻 MCP 子进程标准输入加固。
