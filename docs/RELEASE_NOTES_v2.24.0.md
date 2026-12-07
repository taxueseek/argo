# Argo v2.24.0

## English

- Faster cached calls, quarantined sources stay out of auto-routing.
- **What's New**:
  - **Cached calls and cold start**: With the daemon already running, a cached search from the DSH plugin dropped from a median 91.48 ms to 0.37 ms, and clarify from 41.12 ms to 0.33 ms. Ten concurrent plugin calls finished in 7.3 ms, 10/10 ok. A fresh empty state directory's clarify dropped from 549.6 ms to 42.1 ms. One MCP stdio round trip (initialize, tools/list, tools/call) dropped from 72 ms to 34 ms. Loading the engine registry on a cold import dropped from 73.60 ms to 25.04 ms. The fast path falls back to a normal process when `ARGO_BIN` is set, stdin is a pipe, or `ARGO_NO_DAEMON=1`. An optional local client can be compiled with `cc -O2 -o bin/argo-fast bin/argo-fast.c`. Hot `list-engines` then dropped from 64.50 ms to 2.53 ms, clarify from 36.40 ms to 2.05 ms, paths from 38.10 ms to 2.33 ms, and a cached search to 2.60 ms. A dead socket falls back with no error. If you do not compile it, the command-line behavior stays the same.
  - **Quarantined sources leave automatic routing**: A source isolated after repeated contract failures used to keep a slot in the automatic combo and stretch the tail wait. It now stays out of the candidate pool, out of later fill-ins, and out of the empty-set fallback. The route cache key includes the isolation set, so a repeat query inside the cache window does not bring the isolated source back. After isolating one source in a measured route, the combo length stayed the same and another eligible source filled the slot. Restoring the source restored the previous order.
  - **Your own sources, outside the repo**: Drop YAML specs in the user engine directory (override with `ARGO_USER_ENGINES_DIR`). They outrank the shipped specs and participate in the config fingerprint, so a change takes effect without waiting out a stale cache. `argo engine add --from-mcp` and `argo engine add --from-curl` can draft a source from a live MCP endpoint or a curl command. Auth headers are turned into placeholders. A synthesized source stays explicit-only: call it with `--engine`, and it does not enter everyday automatic routing. The DSH plugin can add, remove, and probe these sources, and can list other MCP servers configured on the host without printing secret values. Antigravity is recognized as an MCP client.
  - **Locked runtime, with a safe fallback**: The command line and the MCP launcher prefer the bundled locked environment, then a persistent uv-managed environment, then the newest compatible Python, then `uv run`. A bare old interpreter is upgraded when a better one can be prepared. On an isolated machine this moved a simulated Python 3.9 up to Python 3.14 with the fast packages: first bootstrap 5.66 s, later resolve 26.39 ms, cache hit 0.11 ms. A second resolve with no project virtualenv dropped from 28.26 ms to 0.06 ms. Offline or incompatible wheels fall back to a compatible interpreter. Set `ARGO_NO_MANAGED_VENV=1` to skip creating the managed environment. `ARGO_PYTHON` still wins. GUI and non-interactive hosts now also see the usual tool prefixes on `PATH`. `argo runtime --json` prints the chosen interpreter. The npm package now ships `.python-version`, so an npm install aims at the same Python line as a git checkout.
  - **Routing and recovery**: Questions such as 「在哪方面」「在哪买」「在哪查」no longer land on the places combo, which had no general-web backup once it fired. Real place questions that name a geographic unit, such as 「北京在哪个省」, still route to places. When an early stop empties the merged results, the same-domain engines that were skipped in the combo run once before the longer recovery ladder. In a 30-day sample this situation was 5 of 472 recovery triggers.
  - **Local file search**: The unused concept-vector expansion is gone. Domain word pairs that actually moved the expected file into the top 8 (weather, music, film, law, statute, paper, news, quotes, geography) now live in the bilingual alias table. On the same corpus, engineering queries stayed at 16 hits and MRR rose from 0.4704 to 0.6014. Domain queries stayed at 10 hits and MRR 0.5667. Dropping the vectors without those pairs would have left 3 domain hits.
- **Key Improvements**:
  - Ranking of 120 results got cheaper without changing stuffing scores or the delivered order: relevance scoring 3.041 ms to 1.211 ms, general five-dimension rerank 6.663 ms to 4.294 ms, academic 8.166 ms to 5.810 ms. A TF-IDF polish step that ran after the five-dimension score, and was then overwritten by that score, is gone. Ties keep the five-dimension order. `rank_method` no longer grows a `+tfidf` suffix.
  - Fifty route decisions dropped from 259.0 ms to 78.7 ms. Cross-result sameness trimming on 120 results dropped from 30.9 ms to about 2.2–3.5 ms. Content safety on a 28 KB mixed page dropped from 42.60 ms to 18.39 ms, and on a 141 KB page from 209.46 ms to 90.50 ms.
  - Source choice no longer jumps when a source reaches its third observation. With no observations the prior is unchanged. More observations pull the weight toward the measured mix of success, latency, cost, and quality.
  - A loopback origin written as `http://[::1]:port` is accepted as loopback. Names ending in `.localhost` are treated as local. See [docs/SECURITY.md](docs/SECURITY.md).
  - On macOS with `swiftc` and numpy, local image search turns on by itself. `ARGO_LOCAL_IMAGE=0` forces it off, `=1` forces it on. Semantic evidence stays on `auto`: it runs when any configured channel key is present, and stays quiet when none is. An already-running daemon, once idle, probes a slice of public sources at most once every 24 hours.
  - The shipped core (command line, library, runtime scripts, and the DSH plugin) went from 117,894 lines to 58,719 lines (−50.2%). Offline eval and lint scripts moved from `scripts/` to `tools/eval/` and `tools/lint/`. Everyday `argo` commands are unchanged. An offline 135-question routing matrix and 6 ranking replays matched byte for byte.
- **Breaking Changes**:
  - These environment variables are no longer read: `ARGO_CONCEPT_ROUTER` (it was off by default and had been measured to hurt routing), `ARGO_TFIDF_RERANK` (the polish never changed delivered order), `ARGO_RELEVANCE_V2`, and `ARGO_COMPLETENESS_V2` (the current rankers have been the only path since 2026-09-27).
  - `rank_method` no longer appends `+tfidf`. A common degraded path reports `local_five_dim`.
  - `execution.budget` and the top-level `output` block in the config file were unread since v2.0.0 and are removed. They already had no effect.
  - Direct calls to the moved offline scripts need the new `tools/eval/` or `tools/lint/` path.
  - If a semantic-channel key is already in the environment, semantic evidence turns on without a separate switch. Remove the key, or leave the channel unset, to keep it quiet.
  - On a Mac that has `swiftc` and numpy, local image search is on unless you set `ARGO_LOCAL_IMAGE=0`.
  - A running daemon probes public sources in the background at most once a day after it has been idle. Not starting the daemon skips that probe.

---

## 中文

**版本**：2.24.0
**定位**：缓存与冷启动更快，隔离源退出自动组合，可在仓库外接入自己的源。

### 这次更新有什么

- **缓存调用与冷启动**：守护进程已经在跑时，DSH 插件里一次缓存搜索的中位数从 91.48 ms 降到 0.37 ms，clarify 从 41.12 ms 降到 0.33 ms。10 路并发插件调用总墙钟 7.3 ms，10/10 成功。空白状态目录上的 clarify 从 549.6 ms 降到 42.1 ms。MCP 标准输入输出走完初始化、工具列表和一次调用，从 72 ms 降到 34 ms。冷启动装载引擎从 73.60 ms 降到 25.04 ms。设置了 `ARGO_BIN`、标准输入是管道，或 `ARGO_NO_DAEMON=1` 时，自动退回普通进程。可选的本地客户端用 `cc -O2 -o bin/argo-fast bin/argo-fast.c` 编译。热态 `list-engines` 从 64.50 ms 降到 2.53 ms，clarify 从 36.40 ms 降到 2.05 ms，paths 从 38.10 ms 降到 2.33 ms，缓存搜索到 2.60 ms。套接字已死时无报错退回。不编译则命令行行为与原来一致。
- **隔离源退出自动组合**：连续契约失败、已被隔离的源，以前仍会占住自动组合里的一个位置，并把尾部等待拉长。现在它不进候选池，也不从后续补位或空结果回退里回来。路由缓存的指纹带上隔离集合，缓存窗口内的重复查询不会把隔离源取回来。实测隔离一个源之后，组合长度不变，空位由其他可用源补上；恢复该源后顺序回到隔离前。
- **自己的源放在仓库外面**：把 YAML 放到用户引擎目录（用 `ARGO_USER_ENGINES_DIR` 改位置）。它们优先于随包规格，并进入配置指纹，改完不用干等旧缓存。`argo engine add --from-mcp` 与 `argo engine add --from-curl` 可以从在线的 MCP 端点或一条 curl 命令起草源，认证头会换成占位符。合成源默认只接受 `--engine` 点名，不进日常自动路由。DSH 插件可以增删和试跑这些源，并能列出宿主上配置的其他 MCP 服务，且不打印密钥明文。Antigravity 会被识别为 MCP 客户端。
- **锁版运行环境，不支持就回落**：命令行和 MCP 启动优先用随包锁版环境，其次是持久的 uv 托管环境，再是最高的兼容 Python，最后才是 `uv run`。只有过旧的裸解释器、且能准备更好的环境时，会自动升档。隔离目录实测把模拟的 Python 3.9 升到带加速包的 Python 3.14：首次自举 5.66 秒，之后解析 26.39 ms，缓存命中 0.11 ms。没有项目虚拟环境时，第二次解析从 28.26 ms 降到 0.06 ms。离线或轮子不兼容时退回兼容解释器。设 `ARGO_NO_MANAGED_VENV=1` 则不自动建托管环境。`ARGO_PYTHON` 仍然优先。图形界面和非交互宿主现在也能在 `PATH` 里看到常见工具前缀。`argo runtime --json` 打印实际选中的解释器。npm 包带上 `.python-version`，安装后的目标 Python 与 git 检出一致。
- **路由与恢复**：「在哪方面」「在哪买」「在哪查」不再进入地点组合。这个组合一旦命中就没有通用网页保底。「北京在哪个省」这类写明地理单位的问法仍走地点。提前结束把合并结果清空时，会先补跑组合里被跳过的同域源，再进入更长的恢复阶梯。近 30 天的样本里，这种情况是 472 次恢复触发中的 5 次。
- **本机文件搜索**：不再做概念向量扩展。实测能把期望文件送进前 8 的领域词对（天气、音乐、电影、法律、法规、论文、新闻、行情、地理）并进中英对照表。同一语料上，工程词仍是 16 条命中，MRR 从 0.4704 升到 0.6014；领域词仍是 10 条命中、MRR 0.5667。只删向量、不并这些词对的话，领域词会只剩 3 条命中。
- **排序更快，交付顺序不变**：120 条结果上，相关性计分从 3.041 ms 降到 1.211 ms，通用五维精排从 6.663 ms 降到 4.294 ms，学术域从 8.166 ms 降到 5.810 ms。堆砌分逐位相同。原先排在五维分数之后、又会被五维分数盖住的抛光步骤已去掉。分数相同的并列项保留五维次序。`rank_method` 不再追加 `+tfidf`。
- **选源、安全与默认打开的本机能力**：没有观测时，选源仍完全看先验；观测变多以后，实测的成功率、延迟、成本与质量占得更重，不再在第 3 条观测处跳变。50 次路由决策从 259.0 ms 降到 78.7 ms。120 条结果的跨结果雷同修剪从 30.9 ms 降到大约 2.2–3.5 ms。内容安全在 28 KB 混合文本上从 42.60 ms 降到 18.39 ms，141 KB 上从 209.46 ms 降到 90.50 ms。写成 `http://[::1]:端口` 的来源视为本机回环，以 `.localhost` 结尾的名字视为本地。详见 [docs/SECURITY.md](docs/SECURITY.md)。macOS 上同时有 `swiftc` 与 numpy 时，本地图片检索自动打开，`ARGO_LOCAL_IMAGE=0` 强制关闭，`=1` 强制打开。语义证据保持 `auto`：环境里已有任一通道密钥就运行，没有密钥就保持安静。已经运行的守护进程在空闲后，最多每 24 小时探活一批公开源；不启动守护进程就不会探。
- **体积**：随包核心（命令行、库、运行脚本与 DSH 插件）从 117,894 行减到 58,719 行（−50.2%）。离线评测与静态检查脚本从 `scripts/` 迁到 `tools/eval/` 与 `tools/lint/`。日常 `argo` 命令不变。离线 135 题路由矩阵与 6 组排序重放逐字节一致。

### 验证

- 覆盖 v2.23.0 之后 29 个提交。提交作者都是维护者，没有外部拉取请求需要致谢。
- 行为提交记录了全量 pytest（453 个测试文件）通过，收口时快门禁 115 条与 202 项 DSH 插件测试通过，离线路由矩阵与排序重放逐字节一致。
- 发布前在本机重跑全量 pytest，退出码 0，墙钟 370 秒。发布命令在打标签前会再跑一遍。
- 未在本版发布时重跑的项目：Windows 真机、登录态浏览器与微信及 X 的垂直抓取、付费通道的真实联网、守护进程里的真实上游探活。隔离路由的证据用直接写入的隔离状态构造。

### 兼容性

- 这些环境变量不再被读取：`ARGO_CONCEPT_ROUTER`（默认关闭，且实测伤害路由）、`ARGO_TFIDF_RERANK`（该抛光到不了交付顺序）、`ARGO_RELEVANCE_V2` 与 `ARGO_COMPLETENESS_V2`（现行排序自 2026-09-27 起就是唯一路径）。
- `rank_method` 不再追加 `+tfidf`。常见降级路径报告 `local_five_dim`。
- 配置文件里的 `execution.budget` 和顶层 `output` 自 v2.0.0 起就没有读点，本版删除。它们原来也不生效。
- 直接调用已迁走的离线脚本时，改走 `tools/eval/` 或 `tools/lint/`。
- 环境里已经有语义通道密钥时，语义证据会自动运行。去掉密钥则保持安静。
- 装有 `swiftc` 与 numpy 的 Mac 上，本地图片检索默认打开，除非设置 `ARGO_LOCAL_IMAGE=0`。
- 已经运行的守护进程空闲后，最多每天探活一次公开源。不启动守护进程则没有这次探活。
- `--agent`、`--json`、`--yaml`、`--envelope` 与既有子技能入口保持可用。fast 档尾等待、抓取最少 500 字与行业研究预设与 v2.23.0 相同。
