# Argo v2.25.0

## English

- Faster concurrent MCP and daemon paths, deterministic parallel wide-research with built-in presets, live air-quality cards and DOI citation graphs, cross-platform local candidate indexing, and Windows compatibility fixes.
- **What's New**:
  - **Live air-quality cards & DOI citation graphs**: Air-quality queries (for example, 「北京空气质量」 or `air quality Beijing`) now route to a dedicated Open-Meteo Air Quality card reporting live PM2.5, PM10, US AQI, and European AQI without an API key, while weather queries stay on the weather route. DOI queries (for example, `10.1038/nature12373 被谁引用`) now expand into a compact 5-item citation card combining the citation count with recent citing and referenced papers, filling titles via OpenAlex and Crossref.
  - **Deterministic parallel wide-research & expanded presets**: `argo wide-research run` and MCP `argo_research` (`mode="wide"`) now execute multi-track research in parallel without LLM round-trip latency, supporting four built-in presets (`industry`, `tech`, `academic`, `general`), quorum straggler cutoffs, targeted follow-up tracks, inline report rendering, and optional Markdown/HTML persistence. The DSH plugin's `wide_research` tool supports `execution_mode="fast"` directly without requiring a subagent provider.
  - **Cross-platform local candidate index**: Local file search (`local-seek`) now builds a lightweight, zero-dependency sparse candidate index (storing only compact candidate references rather than full text) that accelerates repeated cold-keyword queries across macOS, Linux, and Windows while tracking directory and file freshness and falling back automatically to ripgrep on edits, single-file targets, or incomplete indices.
- **Key Improvements**:
  - **Concurrent MCP multiplexing & faster cache/daemon paths**: MCP stdio `tools/call` now dispatches concurrently across an 8-worker pool (measured 6 concurrent 120 ms calls: >=720 ms serial -> 126.4 ms concurrent, 5.70x) and drains in-flight calls cleanly before hot reload. The DSH plugin removes serial head-of-line queuing on MCP connections, isolates single-request timeouts from healthy sibling requests, and adds process-local caching with safe cloning and abort isolation. Repeated hot cache lookups dropped from 0.804 ms to 0.0044 ms, repeated misses from 2.361 ms to 0.0040 ms (WAL-aware across processes), and `bin/argo-fast list-engines --json` from 38.99 ms to 2.76 ms.
  - **MCP security & search post-processing**: MCP `tools/call` now enforces the same tool allowlist as `tools/list`, blocking hidden tools unless explicitly enabled via `ARGO_MCP_TOOLS`. Search post-processing moves hard filters ahead of top-k truncation, reads quota state in bulk during routing, and supports equivalent magnitude-unit conversion (such as `10000万` vs `1亿`) during numeric verification.
  - **Windows cross-platform fixes**: Fixed Windows native backslash handling when parsing MCP stdio commands (Issue #68 / PR #71), shared bounded file locking for cooldown reads and writes (Issue #67 / PR #70), platform-aware path separators for `ARGO_LOCAL_SEEK_ROOTS` (Issue #66 / PR #69), and bounded MCP pipe shutdown plus UTF-8 custom source invocation in the DSH plugin (Issue #64 / PR #65).
  - **CI & reliability**: Fixed nightly workflow evaluation paths (Issue #72 / #73) and hardened citation alignment, JS runtime pool isolation, and top-level JSON extraction in the optional `argo-fast` client.
- **Acknowledgments**:
  - Thanks to @OMSociety for reporting and contributing Windows cross-platform fixes across Issues #64, #66, #67, #68 and PRs #65, #69, #70, #71.
- **Breaking Changes**:
  - MCP `tools/call` now rejects tools not exposed by `tools/list` under the default core profile. To invoke optional tools such as `argo_local_read`, `argo_recompute`, or `argo_crawl`, enable them explicitly via `ARGO_MCP_TOOLS`.

---

## 中文

**版本**：2.25.0
**定位**：并发 MCP 与缓存全链路提速、确定性并行广泛研究与多预设、空气质量实测卡片与 DOI 引用图谱、跨平台本地稀疏索引及 Windows 跨平台修复。

### 这次更新有什么

- **空气质量实测卡片与 DOI 引用图谱**：空气质量问法（如「北京空气质量」「air quality Beijing」）改走免认证 Open-Meteo 空气质量实测卡片，直接返回当前 PM2.5、PM10、美国 AQI 与欧洲 AQI，天气查询仍走原天气路由。带 DOI 的学术问法（如「10.1038/nature12373 被谁引用」）展开为 5 条紧凑卡片（总被引次数 + 最新施引与参考文献样本），并自动通过 OpenAlex 与 Crossref 并行补齐论文题名。
- **确定性并行广泛研究与四套预设**：新增 `argo wide-research run` 与 MCP `argo_research(mode="wide")` 确定性多轨并行模式，无需 LLM 往返即可并行完成多轨取证，内置 `industry`、`tech`、`academic`、`general` 四套预设，支持法定人数慢尾剪枝、自动补漏、inline 正文渲染及可选 Markdown / HTML 持久化。DSH 插件的 `wide_research` 工具支持 `execution_mode="fast"`，无需配置子代理即可直接运行。
- **跨平台本地稀疏候选索引**：本地检索（`local-seek`）引入纯标准库轻量稀疏候选索引（不存正文），覆盖 macOS、Linux 与 Windows，大幅加快全新冷词检索，同时追踪子目录与文件新鲜度，遇到文件修改、单文件目标或未全量覆盖时自动回退 ripgrep 保证零假阴性。
- **并发 MCP 多路复用与缓存 / 守护进程提速**：MCP stdio `tools/call` 升级为 8 线程并发派发（本机实测 6 路 120 ms 并发调用从 >=720 ms 串行降至 126.4 ms，5.70x），热重载前自动排空在途请求；DSH 插件移除串行队头阻塞，单请求超时不再连坐同连接健康并发请求，并为进程内 L1 缓存补齐深拷贝隔离与取消信号隔离。热态缓存命中从 0.804 ms 降至 0.0044 ms，重复未命中从 2.361 ms 降至 0.0040 ms（支持 WAL 跨进程失效感知），`bin/argo-fast list-engines --json` 从 38.99 ms 降至 2.76 ms。
- **MCP 权限收口与搜索后处理优化**：MCP `tools/call` 与 `tools/list` 保持同一白名单门禁，未通过 `ARGO_MCP_TOOLS` 显式开启的隐藏工具一律拒绝；搜索后处理将硬过滤前移至 top-k 截断之前、路由改为批量配额快照读取，数值印证支持带货币前缀的等价量级单位换算（如 `¥10000万` 与 `1亿元`）。
- **Windows 跨平台修复**：修复 Windows 原生路径反斜杠在 MCP CLI 命令解析中被吞（Issue #68 / PR #71）、冷却状态读写竞争（Issue #67 / PR #70）、`ARGO_LOCAL_SEEK_ROOTS` 盘符被错误拆分（Issue #66 / PR #69），以及 DSH 插件在 Windows 下的 MCP 管道有界关闭与 UTF-8 自定义源调用（Issue #64 / PR #65）。
- **致谢**：感谢 @OMSociety 在 Windows 跨平台兼容性方面的详细反馈与 PR 贡献（Issue #64、#66、#67、#68 与 PR #65、#69、#70、#71）。

### 验证

- 覆盖 v2.24.0 之后 12 笔提交，包含 4 笔外部反馈与 PR 合并修复。
- 本地快门禁（115 个测试文件 4 片并行 + 12 个 L2 变更增量单测）、317 引擎派生件一致性校验、`local-seek` 全量单测、210 项 DSH 插件 Node 单测与 TypeScript `typecheck` 全部通过；`bin/argo-fast.c` 在 `-O2 -Wall -Wextra` 下零告警编译通过。
- 发布命令在打标签前将自动重跑全量回归测试。
- 未在本版发布时真机重跑的项目：Windows 真机环境、付费通道真实联网与 `py_mini_racer` V8 真机运行。

### 兼容性

- MCP `tools/call` 默认仅放行 `tools/list` 暴露的核心工具；如需调用 `argo_local_read`、`argo_recompute`、`argo_crawl` 等可选工具，请通过 `ARGO_MCP_TOOLS` 显式开启。
- 既有 `--agent`、`--json`、`--yaml`、`--envelope` 与全部日常 CLI / MCP / DSH 插件用法保持向后兼容。
