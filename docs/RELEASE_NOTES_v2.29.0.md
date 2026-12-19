# Argo v2.29.0

## English

- Noise-gate relevance weighting and baseline-language coverage, PDF page/password options for `argo_fetch`, MCP tool-surface hardening (annotations, strict schemas, unknown-parameter rejection), fetch table completeness, logged-in search channels, and repository gate performance.

- **What's New**:
  - **Noise gate now scores what matters**: Relevance scoring weights discriminating query terms above year-only and generic terms, and a page where most sampled results score low is dropped as noise even when the average barely passes. The gate now also covers English and Chinese queries, which were previously skipped entirely, so an academic query returning competition-paper noise is no longer passed through whole. Offline replay now isolates the fallback paths that would otherwise call unrecorded engines, so replay measures processing logic rather than live routing drift.
  - **PDF options on `argo_fetch`**: `argo_fetch` now accepts `pages` and `password` (e.g. `pages="2-4"`), including for auto-detected PDFs, and `argo_pdf` forwards to the same mode. Password-bearing requests never fall back to passing the password on the command line after a connection failure. Citation ordering (`style=numeric`), job-platform filtering, and the local-search `path` parameter were aligned at the same time.
  - **MCP tool surface**: Every tool now carries annotations (for example read-only hints, so clients can auto-allow read-only calls), schemas reject unknown parameters with a named error instead of silently ignoring them, and tool descriptions state when not to use each tool. A read-only audit command and gate lock the surface.
  - **Fetch completeness**: Tables no longer lose whole rows to header-sticking or normalization, long tables are preserved intact in full-text mode, and stale archived pages from an older extraction generation are re-fetched instead of silently replayed. Affected pages recovered from partial text (7,542 to 16,291 bytes in the measured case, with all endpoint rows retained).
  - **Ranking and evaluation**: Book primary sources gained an authority floor so answer-type results are not buried by list pages (18-case golden set now perfect), the offline ranking suite expanded to 300 cases including adversarial ones with a paired bootstrap gate, syndication folding now picks the original representative, and relevance evaluation uses a hybrid measure.
  - **Logged-in search channels**: The renamed Argo Search sub-skill unifies multiple browser runtimes behind one CLI with honest empty/failure reporting, and the legacy alias remains available.

- **Key Improvements**:
  - **Repository gates**: The fast pre-commit gate moved from 4 to 8 parallel shards (measured wall clock about 36.5s to 19.8s on the reference machine), two tests that secretly hit the live network were isolated, shard duration tables are now platform-specific, and three wall-clock false alarms under parallel load now assert invariants instead.
  - **Routing and dispatch reliability**: Balance-exhausted quota is shared by key so sibling engines no longer repeat 403s, slow-source latency is capped, and empty-plan and recovery paths no longer re-query or silently fall back.
  - **Engine catalog**: Sixty high-call sources gained probes; the catalog now means configured plus recently verified, pruned dead declarations were removed, and the display-name cache no longer caches failed builds.

- **Breaking Changes**:
  - MCP calls with unknown parameters are now rejected with an error instead of being silently ignored (historical compatibility keys remain allowed).
  - Two recorded replay cases whose recorded results were entirely noise now have a zero kept-count floor; recorded data itself is unchanged and will be re-recorded on refresh.
  - No CLI flags, engine names, or environment variables were removed in this release.

- **Acknowledgments**:
  - Thanks to @OMSociety for Issue #87 and PR #88 / PR #89 covering the PDF page/password options, citation ordering, job-platform filtering, and local-search path contract that landed in this release.

---

## 中文

**版本**：2.29.0
**定位**：噪声门加权相关度与基线语言覆盖、PDF 选页与密码参数、MCP 工具面自明收口、抓取完整性、登录态搜索渠道化，以及仓库门禁提速。

### 这次更新有什么

- **噪声门只认题眼词**：相关度按判别词加权计分，年份等泛词单独命中不再计满分；抽样中多数条目低相关时整页判为噪声丢弃，不再以平均分恰过线逃逸。英文与中文查询现也过噪声门（此前整段跳过），学术查询返回竞赛论文噪声时整页不再放行。离线重放隔离了会调用未录制引擎的补搜路径，重放只测加工逻辑本身。
- **PDF 选页与密码**：`argo_fetch` 新增 `pages` 与 `password` 参数（如 `pages="2-4"`），自动识别的 PDF 同样生效；`argo_pdf` 转发到同一模式。带密码的请求连接失败后不再回退到命令行传参。引用顺序编号、招聘平台筛选与本机检索目录参数同批对齐。
- **MCP 工具面**：每个工具补齐标注（如只读提示，客户端可自动放行只读调用）；Schema 拒绝未知参数并点名报错，不再静默忽略照常执行；工具描述写明不用时机。新增只读审计命令与门禁锁定工具面。
- **抓取完整性**：表格不再整表丢失或表头黏连，长表在全文模式下整表保留；旧提取代次的存档自动失联重抓，不再静默回放旧页。实测受影响页面由部分文本恢复为完整文本、端点行完整保留。
- **排序与评测**：书目主源补权威度保底，答案型结果不再被列表页碾压（18 条金标全满分）；离线评测集扩至 300 条并含对抗题与配对统计门禁；通稿折叠优先保留原文代表；相关性评测改混合口径。
- **登录态搜索渠道化**：登录态子技能更名为 Argo Search，多运行时统一到一个命令行入口，空结果与失败如实上报；旧别名入口保留兼容。

### 验证

- 快门禁 143 条 8 片并行全绿（实测墙钟由约 36.5 秒降至 19.8 秒）；两个真打网络的假单测已隔离，为最慢项的主要来源。
- 排序金标 18 条满分、路由矩阵 213 项零失败、离线回放 6 条全过；噪声门新用例钉住题眼加权、整页噪声与英文基线覆盖。
- 抓取表格修复经真实页面实测：端点表完整保留、全文字数近乎翻倍；旧存档回放有回归用例锁定。

### 兼容性

- 现有命令行、环境变量与引擎名称不变；MCP 未知参数由静默忽略改为明确拒绝，历史兼容键继续放行。
- 两条录制数据的保留条数下限改为 0（录制数据本身未改，后续刷新录制时再按真实返回重设）；其余录制用例不变。
- Epochal Time Portal 与免 key 通道维持停用状态（缺密钥联网验收、地区限制），与上一版口径一致，未新增变化。

### 致谢

- 感谢 @OMSociety 提交 Issue #87 与 PR #88、PR #89，推动 PDF 选页与密码、引用顺序、招聘平台筛选与本机目录参数契约在本版落实。
