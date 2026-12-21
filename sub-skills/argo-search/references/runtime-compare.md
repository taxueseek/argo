# 四运行时实测对比：ego lite vs Browse vs WebBridge vs Kaze（2026-12-18 / 2026-12-19 增补 Kaze）

> 本文档是 argo-search 四运行时选型（`auto` → browse → kaze → ego → webbridge）的实证依据。
> 数据来自本机同题实测：六场景（example / HN / Bing 搜索 / GitHub 仓库 / 知乎搜索 / 小红书搜索），
> 同一段提取 JS 三路执行；snapshot token 用 cl100k_base 真实计数（WebBridge 为字节/3 估算，已标注）。
> 版本基线：Ego 0.6.5.32（Chromium 158）、Browse 0.5.1、WebBridge daemon v2.0.43 + Kimi 扩展 v2.0.43。
> Kaze 增补（2026-12-19）：Kaze 0.46.0（dev.kite.browser，Electron）内置 BrowserMCP（16 工具，`bridge.mjs` stdio ⇄ `mcp.sock`），同题七场景（增 bilibili 搜索）双路对照 Browse 0.5.1+Helium，原始数据见项目 `.dim/bench-kaze/kaze_vs_browse2.json`。

## 架构与轻量

| 维度 | ego lite | Browse | WebBridge |
|---|---|---|---|
| 形态 | 独立 Chromium + Node 脚本 API（TaskSpace/Page） | 真实浏览器扩展 + Rust relay（CDP 经 `chrome.debugger`） | 真实浏览器扩展（Kimi）+ Go 本地 daemon（`127.0.0.1:10086`） |
| 磁盘 | app 831 MB + 数据 416 MB | 二进制 7.7 MB | daemon 9.3 MB（单文件 Go 二进制） |
| 常驻内存 | 28 进程约 2.2–2.9 GB | relay 15–17 MB（浏览器本体另计；增开标签边际 +62 MB） | daemon 约 19 MB（浏览器本体另计） |
| 登录态来源 | 独立 profile，需单独登录 | 用现有浏览器登录态，零额外配置 | 用现有浏览器登录态（本机连的是 Chrome，非 Helium） |
| 隐私 | 本地脚本，无外发遥测 | 本地-only：relay token + ECDH 配对密钥，README 安全章节 | **含遥测外发**：DataRangers SDK 向 `gator.volces.com` 发行为事件并带设备 ID（daemon.log 实证） |
| 安装 | app 安装（831 MB） | 一行脚本 + 扩展商店配对，自动更新（stable 渠道） | 扩展商店 + daemon 自启；**daemon 与扩展版本须对齐**，错位时行为不一致，升级后需手动重连 |

## 速度（同题：开页 → 取数，单位秒）

| 场景 | Browse navigate | Ego goto | WebBridge navigate |
|---|---|---|---|
| example | 0.45 | 0.44 | 0.30 |
| HN | 1.17 | 0.78 | 1.26 |
| Bing 搜索 | 1.18 | 0.97 | 1.10 |
| GitHub 仓库页 | 2.78 | 1.46 | **6.03** |
| 知乎搜索 | 1.44（复测；首次 30.07 为冷启动离群值） | 1.24 | 1.08 |
| 小红书搜索 | 1.29 | 1.50 | 1.61 |

- 墙钟：Ego 略快（goto 不等 settle），WebBridge 在 GitHub 页明显慢（6.0 秒），其余场景三家接近。
- **有效提取的胜负不在墙钟**：Ego/WebBridge 的 navigate 在 SPA 未渲染完时就返回
  （知乎分别取到 0 结果 / 导航页签级假结果），必须追加就绪等待；Browse 的 navigate 等 settle，代价是慢页偶发长等。

## Token（snapshot 喂给模型的观察体量，cl100k_base）

| 页面 | Browse | Ego | WebBridge（字节/3 估算） |
|---|---|---|---|
| HN（长列表） | 1160 | 6595 | ≈14900（44692 B） |
| GitHub 仓库页 | 1278 | 4045 | ≈18700（56198 B） |
| Bing 结果页 | 1677 | 1197 | ≈4200（12626 B） |
| 知乎搜索页 | 1451 | 1972 | ≈4200（12707 B） |

- **同一提取 JS 的结果三家同量级**（六场景合计：Browse 3730 / Ego 2708 / WebBridge 3399 token）——
  argo-search 生产路径即此模式（`serp_spec` 的页面 JS），换运行时 token 基本不变。
- 差距只在 snapshot 交互浏览：Ego 全量无障碍树是 Browse 紧凑大纲的 3–6 倍；
  WebBridge 的全量树 JSON（HN 44.7 KB、GitHub 56.2 KB）比 Ego 还贵 2–5 倍。
- 操作型任务的总 token = 单次输出 × 往返轮数，轮数由 agent 策略决定，不由二进制决定。

## 准确性（登录态与结果）

- 知乎：三家浏览器都已登录（Helium/Chrome 均有登录态，标题均带「2 条消息」）；
  差异在等待语义——Browse 抽到 5 条真结果，Ego 0 条（SPA 未渲染），
  WebBridge 抽到导航页签级假结果（`textLen` 仅 590，须就绪等待）。
- 小红书：三家均未登录本体（Helium/Chrome/Ego profile 里都无小红书登录态），均撞登录墙。
- Bing：三家都拿到 5 条一致结果（同一提取 JS）。

## 操作与工程特性

| 特性 | ego lite | Browse | WebBridge |
|---|---|---|---|
| snapshot 形态 | 全量无障碍树 | 紧凑大纲（可 scope/find/diff/delta，自动限定 main） | 全量无障碍树 JSON（`@e` refs） |
| 等待语义 | goto 等 load（不等 settle） | navigate 等 settle；`wait_for` 多条件（文本/URL/选择器状态） | navigate 后须自加等待；无 press 键工具（靠 evaluate 派发键盘事件） |
| evaluate 约束 | 传函数；`console.log` 不进 stdout（进其日志文件） | 函数表达式须自调用；隔离世界默认（看不见页面全局） | 共享页面 JS 域，重声明 `const`/`let` 会 SyntaxError，须 IIFE |
| 标签回收 | TaskSpace finish 关页 | 空闲自动关（10/30/60 分钟或永不） | **跑完不自动回收**（实测 7 页留存，须手动 `close_tab`） |
| 版本管理 | 随 app 更新 | 自动更新（stable 渠道，可关） | daemon 与扩展版本须对齐，错位行为不一致 |
| 截图 | 有（示例页 73 KB） | 有（88 KB；含 `screenshot_diff` 对比） | 有（363 KB，返回文件路径而非 base64） |
| 独有能力 | 完整浏览器隔离（任务空间/多轮复用/归属权） | handoff 交接、demonstrate 示范录制、network/console 捕获、分组标签 | `find_tab` 接管用户当前页、CDP 直通（`cdp` action） |

## 选型结论（argo-search 语境）

1. **默认（auto）→ Browse**：轻量（7.7 MB / relay 15–17 MB）、登录态零配置、
   navigate 等 settle 对 SPA 最稳、snapshot 在长页面上有数量级 token 优势。
2. **兜底 → ego lite**：独立 profile 隔离、任务空间语义完整；磁盘与内存成本最高（831 MB + 约 2.4 GB），仅作 fallback。
3. **末级兜底 → WebBridge**：daemon 轻（9.3 MB / 约 19 MB），但 snapshot 最贵、SPA 等待须自理、
   版本对齐与遥测外发是额外负担；优势仅在 `find_tab` 接管当前页与 CDP 直通，argo-search 流程用不到这两项。
4. 四家共用 `serp_spec` 的 JS（纯 DOM 提取），切换成本只在驱动层；
   当前降级链（browse → kaze → ego → webbridge）与本表一致，代码见 `browse_adapter.py` / `kaze_adapter.py` / `search.py:run_with_fallback`。

## Kaze 增补实测（2026-12-19，双路对照 Browse+Helium）

| 维度 | Kaze（0.46.0 Electron） | Browse+Helium（0.5.1） |
|---|---|---|
| 形态 | 独立 Electron 浏览器 + 内置 BrowserMCP（unix socket，bridge.mjs 代理） | 真实浏览器扩展 + Rust relay |
| 磁盘 | app 422 MB + 数据 735 MB | 二进制 7.7 MB |
| 常驻内存 | 约 3.0–3.9 GB（32–35 进程） | relay 14–15 MB（浏览器本体另计） |
| 登录态 | 独立 profile；已验证站点仅 github/zhihu（signins.json），但已从 Chrome/Helium/Ego 导入 Cookie（Helium 859 条） | 用 Helium 现有登录态（当日知乎已退出、小红书未登录） |
| 同题速度（开页→提取总时） | 1.7–5.2 秒，与 Browse 同量级（无显著优势） | 1.3–4.4 秒 |
| observe/token | tab_observe 全量 ARIA 树约 9.9 KB/页（≈Ego 量级，Browse 紧凑大纲的约 2–3 倍）；同段提取 JS 结果两边同量级 | snapshot 紧凑大纲 |
| 独有能力 | 内置站点适配器 7 站 149 命令（bilibili/discord/facebook/gmail/linkedin/reddit/twitter，含写操作）；`tab.read()` 一次取干净正文（官网同构）；`js` REPL 持久绑定跨轮复用；secret-capture preload | handoff 交接、demonstrate、network/console、screenshot_diff |

- **登录态实测胜负（决定性）**：当日 Helium 知乎已退出（Browse 搜知乎 `textLen 830`、正文为「未搜索到相关内容」，Argo 经 Browse 静默返回 0 条且无墙信号）；Kaze 知乎已登录（标题带「1 条消息」，同段 JS 取到 5 条真结果）。小红书：Kaze 已登录但搜索结果卡未渲染进首屏，两边均 0 条（Browse 侧在 Helium 撞登录墙，Kaze 侧无墙信号假阴性——墙检须靠正文头而非仅标记表）。
- **取信**：Kaze `tab.read()` 返回的正文与 Browse `eval` 取数同源干净（GitHub 页两边 `textLen ≈35630` 一致），无额外取信优势；其站点命令（site_run bilibili search）返回结构化行（标题/作者/播放量/BV 号），在 bilibili 等浅层通知场景省往返，但覆盖面（7 站）远小于 Argo 的 26+11 平台，不作主通道。
- **接入结论**：Kaze 不替代 Browse 作默认（体积/内存/observe token 均劣势），但作降级链中「空结果」一环显著正收益——各浏览器登录态互不互通，同一站点在 A 掉登录只是常态，B 仍登录即是真结果。已实现 `kaze_adapter.py`（复用 `serp_spec` 提取与墙检）并入 `search.py --runtime kaze`，`auto` 链为 browse → kaze → ego → webbridge（2026-12-19 二次实测：Ego 单路搜知乎 9 秒仍 0 条，故 Kaze 提至第二顺位），且搜索空结果不再判成功（见 `run_with_fallback._is_empty`）。后续若 Kaze 站点适配器扩展到知乎/小红书等深站，可再评估在 `dispatch` 层增 `site_run` 后端，不预先实现（奥卡姆剃刀）。

- **Kaze v2 升级与 2026-12-21 复测（重大变化）**：Kaze BrowserMCP 已从旧版 16 工具（`open_tab`/`js`/`doctor`/`close_tab`/`session_finish`）重构为 **4 工具 Playwright MCP**（`browser_run_code`/`browser_snapshot`/`browser_tabs`/`browser_docs`）。旧版 `kaze_adapter.py` 因此全线报 `-32602 Tool open_tab not found`，且 `runtime.kaze_available()` 原先只查 `bridge.mjs` 存在性导致未开主进程时谎报 `available: true` 并静默触发冷启动 Electron。本次已完成三项根因修复：
  1. `runtime.kaze_available()` 改为零副作用探测 `mcp.sock` Unix socket（绝不触发 `bridge.mjs` 冷启动 Electron；仅显式 `ARGO_SEARCH_KAZE_ALLOW_LAUNCH=1` 允许拉起）。
  2. `kaze_adapter.py` 适配新版 4 工具（465 → 335 行），单次 `browser_run_code` 内完成 `page.goto` + `waitForSelector` + 提取 + 墙检，把 IPC 往返从 6–8 次压至 1 次。
  3. `serp_spec.py` 修复两个提取真 bug：小红书 `link: 'a'` 命中空文本封面链接导致 22 条真笔记全部被丢弃（改为 `a.title, a[href*="/search_result/"]`）；Bilibili 标题抓成播放量/时长（增可选 `title` 选择器读 `.bili-video-card__info--tit`）。

  修复后同题实测对照（2026-12-21，Browse 0.5.1 + Helium vs Kaze v2 Playwright MCP）：

  | 场景 | Browse (Helium) | Kaze v2 (修复后) | 结论 |
  |---|---|---|---|
  | 知乎搜索 `Claude Code` | 2.29 s / 5 条 | 2.35 s / 5 条 | 持平（两边当日均已登录） |
  | 小红书搜索 `AI编程` | 1.16 s / 0 条（`wall=登录后查看`） | **3.27 s / 5 条（真笔记+`xsec_token`）** | **Kaze 登录态胜出**；`--runtime auto` 无缝降级出真结果 |
  | Bilibili `--no-direct` | 4.86 s / 5 条（修复后真标题） | **1.43 s / 5 条（修复后真标题）** | **Kaze 快 3.4×**（单次 Playwright REPL） |
  | Bing 搜索 `Anthropic Claude` | 1.62 s / 4 条 | **0.52 s / 5 条** | **Kaze 快 3.1×** |
  | GitHub 正文抓取 | **2.12 s / 4524 chars** | 2.75 s / 4653 chars | 正文一致，Browse 略快 |
  | Snapshot 体量（GitHub / Bilibili） | **4036 / 3385 chars** | 24063 / 36795 chars（6–11×） | **Browse 省 83–91% token** |
  | 边际常驻内存 RSS | **relay 14.8 MB**（复用 Helium 1202 MB） | **1765 MB（31 进程）** | **Browse 显著更轻** |

  结论不变：**默认仍为 Browse**（边际内存与 snapshot token 压倒性优势）；**Kaze v2 作第二顺位降级**（单次 Playwright 调用最快、多浏览器登录态互补，且未启动时零副作用跳过不拉起 Electron）。

## 已知适配坑（迁移/维护时注意）

- **browse eval 返回 JSON 字符串**（serp JS 返回 `JSON.stringify(...)`）：适配器须 `_parse_jsonish` 后再判类型，
  否则列表被丢成空数组（实测踩过）。
- **知乎等 SPA 无专属 READY_SELECTOR**：`serp_spec` 已为 zhihu 增补 `.ContentItem` 专属配置；
  其余平台走通用兜底分支时，须防导航页签被当假结果（browse 适配器有 `_looks_real` 过滤）。
- **ego 的 `goto` 返回时机**：SPA 未渲染完即返回，直接裸取数会得 0 结果；
  ego 通道靠轮询/等待兜底，平移时不可去掉等待点。
- **WebBridge 共享 JS 域**：evaluate 代码须 IIFE，且 daemon/扩展版本错位时命令行为可能不一致。
- **Kaze evaluate 须传字符串脚本**：`tab.evaluate(fn)` 在 Node REPL 侧求值会报 `document is not defined`；字符串脚本的结果若本身是 JSON 文本（serp 提取），经 `JSON.stringify` 落盘为引号转义行，须解外层引号再 `_parse_jsonish`（`kaze_adapter._js_value`，已有回归用例）。
- **空结果不判成功**：`ok=True` 但 `results` 为空且无 `answer` 的搜索信封继续降级（`run_with_fallback._is_empty`）；掉登录静默 0 条是常态，单浏览器 0 条不得作「无结果」结论。
