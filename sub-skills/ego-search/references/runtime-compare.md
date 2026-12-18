# 三运行时实测对比：ego lite vs Browse vs WebBridge（2026-12-18）

> 本文档是 ego-search 三运行时选型（`auto` → browse → ego → webbridge）的实证依据。
> 数据来自本机同题实测：六场景（example / HN / Bing 搜索 / GitHub 仓库 / 知乎搜索 / 小红书搜索），
> 同一段提取 JS 三路执行；snapshot token 用 cl100k_base 真实计数（WebBridge 为字节/3 估算，已标注）。
> 版本基线：Ego 0.6.5.32（Chromium 158）、Browse 0.5.1、WebBridge daemon v2.0.43 + Kimi 扩展 v2.0.43。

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
  ego-search 生产路径即此模式（`serp_spec` 的页面 JS），换运行时 token 基本不变。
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

## 选型结论（ego-search 语境）

1. **默认（auto）→ Browse**：轻量（7.7 MB / relay 15–17 MB）、登录态零配置、
   navigate 等 settle 对 SPA 最稳、snapshot 在长页面上有数量级 token 优势。
2. **兜底 → ego lite**：独立 profile 隔离、任务空间语义完整；磁盘与内存成本最高（831 MB + 约 2.4 GB），仅作 fallback。
3. **末级兜底 → WebBridge**：daemon 轻（9.3 MB / 约 19 MB），但 snapshot 最贵、SPA 等待须自理、
   版本对齐与遥测外发是额外负担；优势仅在 `find_tab` 接管当前页与 CDP 直通，ego-search 流程用不到这两项。
4. 三家共用 `serp_spec` 的 JS（纯 DOM 提取），切换成本只在驱动层；
   当前降级链（browse → ego → webbridge）与本表一致，代码见 `browse_adapter.py` / `ego_search.py:run_with_fallback`。

## 已知适配坑（迁移/维护时注意）

- **browse eval 返回 JSON 字符串**（serp JS 返回 `JSON.stringify(...)`）：适配器须 `_parse_jsonish` 后再判类型，
  否则列表被丢成空数组（实测踩过）。
- **知乎等 SPA 无专属 READY_SELECTOR**：`serp_spec` 已为 zhihu 增补 `.ContentItem` 专属配置；
  其余平台走通用兜底分支时，须防导航页签被当假结果（browse 适配器有 `_looks_real` 过滤）。
- **ego 的 `goto` 返回时机**：SPA 未渲染完即返回，直接裸取数会得 0 结果；
  ego 通道靠轮询/等待兜底，平移时不可去掉等待点。
- **WebBridge 共享 JS 域**：evaluate 代码须 IIFE，且 daemon/扩展版本错位时命令行为可能不一致。
