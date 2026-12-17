# Argo v2.28.0

## English

- Bundled `argo-rank` v2 ranking engine, 60-case MECE evaluation gate, code search, Context.dev search/fetch/crawl, capability ledger, 322-source catalog, and DSH plugin/native-tool hardening.

- **What's New**:
  - **Bundled `argo-rank` v2 ranking engine**: `argo-rank` v2 is now the default ranking path (`ARGO_RANK_V2=1`) with intent-based profiles, caliber-weighted fusion, five-dimension reranking, syndication-independence detection, and syndication folding to reduce duplicate results and token usage. It ships with the repository, Skill directory, npm package, and Python wheel/sdist, so users never need a separate `pip install argo-rank`; the default works without extra configuration.
  - **Code search and engine parameters**: Added `argo code qa|doc|snippet` and MCP `argo_code` for issue troubleshooting, documentation lookup, and real source snippets, with repo/language/path/regex filters, optional full-content second-hop reads, and `--engine-param` passthrough. Added 17 offline regression tests.
  - **Context.dev search, fetch, and site crawl/map**: Added the `contextdev` search source (optional key highlights), a Context.dev cloud fetch lane in the fallback chain, and `argo crawl --strategy contextdev|map|auto` with transparent local BFS fallback. Crawl and map results report `outcome`, `source`, `partial`, and credit usage, and can be written to disk with `--out-dir`. Sampled crawl on docs.python.org dropped from 11.2s to 1.3s for three pages; sampled cloud fetch of blocked pages dropped from 20.8s to 11.3s.
  - **Capability ledger and engine catalog**: Added `argo capabilities` with five-state visibility and reached/reason diagnostics, wired dormant sources and deterministic pattern seeds, restored `nbs_stats`, and enabled `local_bing_news` RSS. The catalog now contains 322 sources and the local-search sub-skill declares 28 enabled engines. Five dead entries (`ecosia`, `qwant`, `local_goodreads`, `jikan`, `soilgrids`) were removed. Catalog and ledger now distinguish explicit-only sources that are only called with `--engine` (30) from those automatically brought in by deterministic intent patterns (19 of 50), with one retired declaration.
  - **DSH plugin and native tools**: Adapted to DSH `0.3.0-rc.3` and `0.3.0-rc.4`; verified workbench first-frame/evidence caching and UI switch behavior; added evidence to the daemon and fixed workbench evidence mapping. Native tools now default to six canonical capabilities (`argo_search`, `argo_fetch`, `argo_code`, `argo_evidence`, `argo_clarify`, `argo_crawl`); the remaining 13 of the 19 native tools stay available as opt-in settings, and `argo_research` remains MCP/`wide_research` only.
  - **External feedback integration**: Added Grok membership OAuth reuse (`argo grok login|status|logout`), Epochal Live Search (`epochal`, explicit-only), and Doubao Global web/image/visual modes (`byted_global`, `byted_global_image`, `byted_global_visual`). Epochal Time Portal (`epochal_time_portal` with `--as-of`) is implemented with isolated cache and offline contract tests, but is parked (disabled) until key-backed live acceptance is completed. Unsupported `--as-of` combinations fail loudly; engine input kinds, time-point support, and disabled reasons are generated into `docs/ENGINE_CAPABILITIES.md`. Epochal keyless is registered but disabled because the service currently returns 403 outside the United States.
  - **Release and upgrade consistency**: Wheel/sdist and npm now bundle `argo-rank` with MPL-2.0 `LICENSE`/`NOTICE` and exclude local `egg-info`; release version checks cover sub-skill headers, reference titles, and `uv.lock`; installation docs consistently explain Skill versus CLI versus DSH plugin prerequisites.
- **Key Improvements**:
  - **Search and daemon performance**: Evidence evaluation fan-out runs concurrently (about 360 ms to 129 ms, -64.1%); daemon concurrent slots cut a four-call wall-clock from 411 ms to 110.7 ms (3.71x); incremental MMR caching and shared fusion paths reduce duplicate work. Full regression suite: 6,559 collected, 48 skipped, all 4 shards passed.
  - **Runtime reliability**: Environment-file cache invalidation now uses content hashing, so same-size/same-mtime rewrites are detected; DSH local/provider tests are isolated from host locale; `pypdfium2` was upgraded to a non-yanked release and lockfile version drift is checked.
  - **Documentation and installation clarity**: All five READMEs and the Agent install guide state that `argo-rank` is bundled, `ARGO_RANK_V2` is on by default, and installing a Skill alone still requires the CLI/runtime prerequisites. DSH plugin package names and install paths are corrected.
- **Breaking Changes**:
  - Five dead engine entries were removed from the catalog: `ecosia`, `qwant`, `local_goodreads`, `jikan`, and `soilgrids`. All other engines remain available.
  - DSH native tools now default to six canonical tools instead of all 19; no capability was removed (enable others in settings). Set `ARGO_RANK_V2=0` to return to the previous static ranking behavior.
- **Acknowledgments**:
  - Thanks to @LumePure for Issue #84, Issue #85, and PR #86 covering Epochal Live Search, Doubao Global web/image/visual modes, Grok membership OAuth reuse, and live validation.
  - Thanks to @OMSociety for Issue #82 and PR #83 covering the DSH overlay/sidebar entry switch fix and the Cordis context root-cause diagnosis.

---

## 中文

**版本**：2.28.0
**定位**：内置 `argo-rank` v2 排序与核验引擎、代码搜索、Context.dev 搜索与站点抓取、能力台账与引擎收口、DSH 插件与原生工具默认集优化，以及发布与版本一致性加固。

### 这次更新有什么

- **内置 `argo-rank` v2 算法库**：默认启用新排序链路（`ARGO_RANK_V2=1`），支持意图画像、口径加权融合、五维重排、通稿独立性识别与通稿折叠，减少重复结果与 Token 消耗。`argo-rank` 随仓库、Skill 目录、npm 包与 Python wheel/sdist 分发，用户不需要单独执行 `pip install argo-rank`，默认无需额外配置。
- **代码搜索与引擎参数透传**：新增 `argo code qa|doc|snippet` 与 MCP `argo_code`，覆盖问题排障、文档查询与真实源码片段，支持仓库、语言、路径、正则过滤，可选全文二跳读取，以及 `--engine-param` 参数透传；新增 17 项离线回归测试。
- **Context.dev 搜索、抓取与站点爬取**：新增 `contextdev` 搜索源（可选 Key 高亮片段）、Context.dev 云端抓取车道与 `argo crawl --strategy contextdev|map|auto`（缺 Key 或失败时透明回退本地 BFS）；crawl 与 map 结果统一带 `outcome`、`source`、`partial` 与额度消耗，支持 `--out-dir` 落盘。docs.python.org 三页爬取实测 11.2s 降至 1.3s，被反爬页面的抓取实测 20.8s 降至 11.3s。
- **能力台账与引擎目录**：新增 `argo capabilities` 五态视图，输出可达原因与环境诊断；接入休眠源与确定性模式种子，恢复 `nbs_stats`，启用 `local_bing_news` RSS。引擎目录调整为 322 个源，本地搜索子技能声明 28 个已启用引擎；清理 5 个失效条目（`ecosia`、`qwant`、`local_goodreads`、`jikan`、`soilgrids`）。目录与台账现已区分「仅 `--engine` 显式调用」的 30 个源与「命中确定性模式可自动带入」的 19 个源，其余 1 个为已停用声明，合计 50 个显式声明源。
- **DSH 插件与原生工具**：适配 DSH `0.3.0-rc.3` 与 `0.3.0-rc.4`；补齐工作台首帧与证据缓存、划词浮层和侧栏界面开关、Daemon 证据接入与工作台证据映射。原生工具默认收敛为 6 个规范能力（`argo_search`、`argo_fetch`、`argo_code`、`argo_evidence`、`argo_clarify`、`argo_crawl`），其余 13 个原生工具仍可在设置页按需开启；`argo_research` 继续只通过 MCP 与 `wide_research` 使用。
- **外部反馈合入**：新增 Grok 会员 OAuth 登录态复用（`argo grok login|status|logout`）、Epochal Live Search（`epochal`，显式专用）与豆包搜索 Global 三档（`byted_global` 文搜文、`byted_global_image` 文搜图、`byted_global_visual` 图搜图）；Epochal Time Portal（`epochal_time_portal` + `--as-of`，缓存隔离）已完成离线契约测试，但因缺少 `EPOCHAL_API_KEY` 未完成真实联网验收，默认停用待验收后开放；不支持 `--as-of` 的引擎或 `auto` 直接报错，输入类型、时间点能力与停用原因由声明生成到 `docs/ENGINE_CAPABILITIES.md`；Epochal 免 key 通道已登记但默认停用（美国以外实测 403）。
- **发布与升级一致性**：wheel、sdist 与 npm 包随包携带 `argo-rank` 及 MPL-2.0 `LICENSE`、`NOTICE`，并排除本地 `egg-info`；发版版本校验覆盖子技能、引用文档与 `uv.lock`；安装文档统一说明 Skill、CLI 与 DSH 插件的前置条件。

### 验证

- 60 条 MECE 离线评测集与门禁、代码搜索离线回归、能力台账与引擎目录校验、发布与依赖一致性检查全部通过。
- 豆包搜索 Global 文搜文已完成真实联网验收；文搜图与图搜图已接通并完成抽样实测（图搜图对部分站点上游会返回 500，超时按失败上报）。Epochal Time Portal 因缺少 `EPOCHAL_API_KEY` 暂停启用，离线契约与缺钥报错已验证。
- 全量回归：收集 6,559 项、48 skipped，4 片并行全部通过；DSH 插件 Node 测试 250 passed；发布前快门禁与派生件校验通过。
- 已实测 wheel 随包导入 `argo_rank`、npm 包携带 `argo-rank` 文件且排除 `egg-info`，以及 DSH 默认原生工具注册为 6 个规范能力。

### 兼容性

- 现有 CLI、MCP 与 DSH 插件接口保持兼容；`ARGO_RANK_V2` 默认开启，可设为 `0` 回退。
- 移除 5 个已失效引擎（`ecosia`、`qwant`、`local_goodreads`、`jikan`、`soilgrids`）；依赖这些显式源的调用需要改用其他引擎。
- 原生工具默认集从 19 个收敛为 6 个，能力未删除；需要长尾工具时在 DSH 设置页开启，或挂载 MCP 完整工具面。
- 安装 Skill 仍需要按文档准备 Python 3.9+、PyYAML 与 CLI 入口；DSH 插件默认通过 `npx -y github:taxueseek/argo` 拉起根包，发布时应保持 GitHub `main` 与 npm 版本同步。

### 致谢

- 感谢 @LumePure 提交 Issue #84、Issue #85 与 PR #86，推动 Epochal Live Search、豆包搜索 Global 三档（文搜文、文搜图、图搜图）与 Grok 会员 OAuth 登录态复用接入并提供实测验证。
- 感谢 @OMSociety 提交 Issue #82 与 PR #83，定位并修复 DSH 划词浮层与侧栏图标不遵循界面开关的问题（Cordis 上下文读取）。
