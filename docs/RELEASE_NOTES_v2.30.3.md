# Argo v2.30.3

## English

- **What's New**:
  - **Local Markdown document index & `argo seek` integration**: Added a rebuildable full-text document index over Markdown sources with full-file hash change detection, fence-aware chunking and line location, safe incremental sync (incomplete scans never prune, single-file read errors never abort, symlink boundaries respected), automatic cleanup of expired/deleted roots with space reclamation, and a broad-root guard (`--allow-broad-root` to override). `argo seek` now merges document hits with code hits (documents first, deduplicated by real path, both filtered by the mtime window), and the search pipeline and MCP surface get the same merged results. Measured: switching between overlapping roots drops from 66–80 ms (full rewrite) to 1.60 ms (44.9× faster), Chinese non-contiguous phrase recall rises from 20% to 100%, and the duplicate full-text scan is gone (87.16 ms → 61.46 ms, −29.5%).
  - **Blood Browser read-only fetch backend (opt-in)**: `ARGO_FETCH_BROWSER=blood` adds a cookie-free, profile-free, read-only browser backend with SSRF guard and hard timeout, plus batch fetch and a loopback-only warm server; the browser result contract is now unified across backends. Measured: 1,156 ms vs 2,100 ms on Hacker News against the previous browser lane; 6 public URLs in 3.873 s.
  - **Anonymous ChromeCDP warm pool & opt-in render cache**: anonymous warm browser pool, opt-in render cache, block contract and `include_html` flag; dead warm instances are discarded and retried once with a fresh instance.
  - **X post reader browse/batch & Firecrawl scrape lane**: X timeline, user media, followers/following, trending and user search, vxtwitter fallback, concurrent batch fetch (`--batch`/`--workers`), parallel media downloads and browse modes with replies; Firecrawl `/v2/scrape` Markdown lane with optional-key/keyless mode and a 300 s circuit breaker. Firecrawl is now enabled by default only when an API key is configured (`ARGO_FETCH_FIRECRAWL=1` forces the anonymous free tier, `=0` disables it). `watch check` now runs concurrently across watched URLs and supports a zero-LLM `--goal` keyword filter.
  - **Research work-package preflight & cross-stage dedup**: zero-I/O effect preflight (net-free / net-paid / local-read / recompute / auth-required) catches cycles, missing dependencies, unauthorized recompute and auth-required steps before any network call, and identical normalized queries are folded within and across stages. Measured on a 6-package / 7-query benchmark: physical queries 7 → 4 (−42.9%), compile 0.244 ms.
- **Key Improvements**:
  - **Time windows & query operators**: date operators accept `YYYY` / `YYYY-MM` / `YYYY-MM-DD` / `YYYYMMDD` and reject invalid values at parse time without leaving residue; coarse `--until` anchors to end of month/year; hour-level relative windows keep second precision; compact dates share one rule on input and data sides; quoted phrases protect `-term` inside quotes; site filters pre-parse rules. `argo seek`, `argo-search`, `local-search`, archive search, X keyword routing, watch and the badcase ledger all share the same time-window semantics and reject invalid values with exit code 2.
  - **Engine reliability & attribution**: failing engines (parallel / seltz / you / exa / github / grep_app) now return explicit error attribution instead of empty lists; seltz full-text bodies are silently backfilled into the fetch cache so follow-up `argo fetch` / `--verify` need no second network round; Semantic Scholar results carry publication date, DOI, open-access full-text URL and citation count; Open-Meteo geocoding is cached in-process for 24 h and skipped for placeless questions; query length is clamped at word boundaries for MediaWiki/octen; HTTP 429 responses no longer leak body text; POST engines keep numeric and boolean queries intact; native time-window/site pushdown for byted / firecrawl / hackernews / arxiv / semantic_scholar; quota-exhaustion backoff capped at 7 days; TF-IDF source selection now respects circuit breakers; reverse-image engine set unified.
  - **Performance & process hygiene**: the daemon holds a POSIX file lock for its lifetime (no concurrent double-start); response cache capped at 16 MiB with expired-entry cleanup; idle maintenance re-arms after activity resumes; the connection pool evicts expired/coldest connections to keep hot ones; cache writes no longer truncate the WAL on every write; code fingerprint TTL 1 s → 5 s; startup lazy-loads subprocess and ego stacks; `argo seek` median latency 193.9 ms → 105.7 ms (−45.5%); the js-run shim supports a real `document.cookie` jar, `performance` fallback, a non-enumerable control object and cleanup of script-added globals on isolate reuse; the DSH plugin caps CLI output at 8 MiB with SIGTERM→SIGKILL fallback, truncates stderr, records timer diagnostics, shares the topic lock and dedupes status reads.
  - **Docs**: five-layer MECE dependency matrix, browser backends and login-state matrix across the READMEs and intro.
- **Breaking Changes**: None. Existing defaults, CLI commands and MCP contracts remain compatible.
- **Acknowledgments**: Thanks to @Claude Code for co-authored assistance.

---

## 中文

**版本**：2.30.3
**定位**：本地 Markdown 文档索引与 `argo seek` 合并、Blood 只读浏览器抓取与匿名 ChromeCDP 暖池、X 浏览/批量与 Firecrawl 抓取车道、研究工包零 I/O 预检与跨阶段去重，以及时间窗/操作符、引擎归因与热路径降耗收口。

### 这次更新有什么

- **本地 Markdown 文档索引与 `argo seek` 合并**：新增可重建的 Markdown 全文文档索引，支持全文件哈希变更检测、代码围栏感知的分块与行号定位、安全增量同步（不完整遍历不误删、单文件读错不中断、符号链接边界受控）、过期/已删根目录自动清理与空间回收，以及宽泛根目录守卫（`--allow-broad-root` 放行）。`argo seek` 现在把文档命中与代码命中合并（文档在前、按真实路径去重、两类来源各自先过 mtime 窗），搜索管道与 MCP 同样拿到合并结果。实测：重叠根目录切换由 66–80 ms 全量重写降至 1.60 ms（44.9 倍提速），中文非连续词召回由 20% 提升至 100%，重复全文扫描消除（87.16 ms → 61.46 ms，−29.5%）。
- **Blood 只读浏览器抓取后端（可选开启）**：`ARGO_FETCH_BROWSER=blood` 新增无 cookie、无 profile、只读的浏览器后端，带 SSRF 防护与硬超时，并支持批量抓取与仅回环的暖服务；浏览器结果契约在各后端间统一。实测：Hacker News 上 1,156 ms 对比既有浏览器车道的 2,100 ms；6 个公网 URL 批量 3.873 s。
- **匿名 ChromeCDP 暖池与可选渲染缓存**：新增匿名暖浏览器池、可选渲染缓存、拦截契约与 `include_html` 开关；暖池实例空闲期死掉时丢弃并换新实例重试一次。
- **X 浏览/批量与 Firecrawl 抓取车道**：X 时间线、用户媒体、关注/粉丝、趋势与用户搜索，vxtwitter 兜底，并发批量抓取（`--batch`/`--workers`）、媒体并行下载与带回复的浏览模式；Firecrawl `/v2/scrape` Markdown 车道支持有 Key/免 Key 模式与 300 s 熔断。Firecrawl 默认仅在配置 API Key 时启用（`ARGO_FETCH_FIRECRAWL=1` 强开匿名免费层，`=0` 关闭）。`watch check` 改为并发检查多个监视 URL，并支持零 LLM 的 `--goal` 关键词过滤。
- **研究工包零 I/O 预检与跨阶段去重**：零网络 I/O 推导效应集合（免网/付费/本地读/重算/需登录），在发起任何网络调用前暴露循环依赖、缺失依赖、未授权重算与需登录步骤；同阶段与跨阶段的相同归一化查询自动折叠。6 包 7 查询基准实测：物理查询 7 → 4（−42.9%），编译 0.244 ms。

### 验证

- 各批改动均配回归用例并做旧实现回退验证（旧实现下必红）；`bash scripts/pre-commit` 快门禁 8 片并行全绿，多个批次跑过 `bash scripts/test-full` 全量回归；离线评测 `matrix_search_eval.py --offline` 216 PASS / 0 FAIL / 1 WARN。
- 实测收益：重叠根目录切换 66–80 ms → 1.60 ms（44.9×）；中文非连续词召回 20% → 100%；重复全文扫描 87.16 ms → 61.46 ms（−29.5%）；`argo seek` 中位延迟 193.9 ms → 105.7 ms（−45.5%）；研究工包物理查询 7 → 4（−42.9%）；Blood 浏览器 HN 1,156 ms vs 2,100 ms。
- 发版检查：将在 `publish` 阶段自动执行全量预检、提交推仓、等待 CI 全绿、打标与发包核验。

### 兼容性

- 无破坏性变更；既有默认开关、CLI 命令与 MCP 工具契约保持向后兼容。Firecrawl 默认改为仅在配置 API Key 时启用（显式 `ARGO_FETCH_FIRECRAWL=1` 可强开匿名免费层）。
