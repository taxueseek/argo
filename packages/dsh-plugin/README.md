# argo-dsh

DeepSeek Harness 插件：一行同时挂上 [Argo](https://github.com/taxueseek/argo) 搜索 MCP 和 `wide_research` 并行研究编排。

## 安装

版本号以仓库根 `package.json` 的 `version` 为准（与 `argo --version`、npm 上的 `argo-search` 同步），本文不复制版本号。

```bash
dsh plugin --profile web add @taxueseek/argo-dsh                              # npm 发布版
dsh plugin --profile web add "github:taxueseek/argo#main&path:packages/dsh-plugin"  # GitHub main
```

`@taxueseek/argo-dsh` 是 DSH 插件包，`argo-search` 是 CLI 包，两者不能互换。插件本身是 DSH 集成层，默认通过 `npx -y github:taxueseek/argo` 拉起根 `argo` 包（也可在配置中指向本地 `mcp_server.py`）；`argo-rank` 随根包分发，不需要单独 `pip install argo-rank`。发布插件时要确保对应的 GitHub `main` 或本地入口已更新到同一版本。运行需要 Node.js 18+、Python 3.9+ 与 PyYAML，API Key 可选。安装由官方 plugin manager 应用；RC2 profile HMR 可同 PID 重组 bundle，默认保持同一个 DSH PID，不需要也不应默认重启 Host。本机 `dsh` CLI 只有 `dsh plugin --profile <name> add|remove`，没有 `restart` 子命令；`activation-plan` / `restart-supervised` 属于外部工作台 `dshx`（需单独安装，本机当前未装），不要把它们写成官方命令。激活证据要分开报：`ARTIFACT_SYNCED`、`HOST_TREE_ACTIVE`、`CLIENT_LOADED`、`VISUAL_BEHAVIOR_VERIFIED`；只看到安装成功、配置行、HTTP 200 或 boot manifest 都不算插件已生效。见 `dsh-external-plugin-devkit/knowledge/contracts/live-activation.md`。

### 本地开发：改完源码直接生效（推荐 `link:` 直连）

若用 `dsh plugin --profile <name> add "link:<packages/dsh-plugin 的绝对目录>"` 安装，pnpm 会直接在 `node_modules/@taxueseek/argo-dsh` 建立直连源码的软链，改完源码立即生效，无需任何手动同步脚本（`web` 等 CLI 可管 profile 推荐优先用 `link:`）。

若部分 profile（例如由 Electron 应用独占管理的 `desktop`，或此前用 `file:` / `github:` 安装的旧环境）落成了目录副本，`dsh plugin add` 对同路径 `file:` 会打印 `Already up to date` 不重拷，见 `dsh-external-plugin-devkit/knowledge/pitfalls/file-copy-stale.md`。此时可用兜底脚本比对或同步：

```bash
packages/dsh-plugin/scripts/sync-local.sh --check    # 1. 比对源码与已安装 bundle（symlink 直连也会报 [ok]）
packages/dsh-plugin/scripts/sync-local.sh            # 2. 仅对目录副本做同步（到 ARTIFACT_SYNCED，symlink 自动跳过）
```

`sync-local.sh` 只同步产物，输出 `ARTIFACT_SYNCED; LIVE_ACTIVATION_UNPROVEN`，不是插件生效证明；它没有 `--restart` 参数，也不该有。官方明确禁止手改 profile `node_modules` 后直接串重启。激活要核对同 PID 的 Host 行与页面功能；本机没有 `activation-plan`，装了 `dshx` 工作台才可用，且它是外部工具，不是 `dsh` 的一部分（本机当前未装）。

**改完源码后，运行 `sync-local.sh --check` 确认全部相关 profile 输出 `[ok]` 即达标**（不适用 `--check` 的纯仓库文档改动可在交付说明里写明跳过）。目录副本模式下同步前会自动备份到 `~/.dsh/backups/argo-dsh-sync-<时间>-<profile>`；浏览器如仍显示旧面板，做一次硬刷新（Cmd+Shift+R）。

### 当前启用状态（web profile）

`wide_research` 编排、默认 6 个原生工具（`argo_search` / `argo_fetch` / `argo_code` / `argo_evidence` / `argo_clarify` / `argo_crawl`）、搜索分析工作台（`/argo`）与 DSH `v0.2.2-rc.5` 路由感知 `web_search` 装饰器均已默认启用：
- **DSH `v0.2.2-rc.5` 及以上**：`web` 服务行的 `searchProvider` 建议**留空**（自动选择）——DeepSeek 模型路由透传宿主原生 `deepseek-official` 免费搜索，其他模型路由由本插件的路由装饰器透明转交 `argo`；如希望所有模型一律走 `argo`，仍可在 `web` 行显式设置 `searchProvider: argo`。**DSH 0.3.0-rc.3 起 Chat 预设只开放 `web_search` 与 `web_fetch`**：希望 Chat 模式搜索也走 Argo，必须在 `web` 行显式 `searchProvider: argo`（未 pin 时 DeepSeek 路由走官方免费搜索，Chat 的 `web_search` 不会转交 Argo）。
- `mcp-argo` 段注释掉的「按需开启」只针对 MCP 完整工具面，不代表整个插件未启用。

本 bundle 的 `cordis.patch.yml` 在 `wide-research` 行显式设置 `fetchProviderEnabled: false`（主动关闭 fetch seam），因此默认 `web` 服务行不 pin `fetchProvider`，`web_fetch` 走宿主官方 HTTP；若改为启用 fetch seam，必须按本文「web seam 的 pin 必读」一节在 `web` 服务行加 `fetchProvider: argo`，否则多个可用 provider 会触发 `WEB_PROVIDER_AMBIGUOUS`。

**DSH 0.3.0-rc.3 的 Chat 模式**：内置 `chat` 预设通过 `tool-registry-native.allow` 只提供 `web_search` 与 `web_fetch`，`argo_search`、`argo_fetch`、`wide_research` 在 Chat 模式不可见（调用返回 `UNKNOWN_TOOL`），也不注入工作目录上下文。`web` 行 pin `searchProvider: argo` 时，Chat 的 `web_search` 由 Argo 接管，结果附带引擎与核验口径摘要（`content`）以及来源发布时间；深度研究、证据核验、本机搜索请切换到标准模式。

本 bundle 提供 **三形态接入**——同一套 argo 检索能力（同引擎、同压缩、同守卫），三种调用通道互为冗余，按宿主能力自动降级：

- **原生一等工具**（默认 6 个规范能力：`argo_search` / `argo_fetch` / `argo_code` / `argo_evidence` / `argo_clarify` / `argo_crawl`；全部 19 个规格为 MCP 20 个剔除 `argo_research`，其余 13 个通过设置页按需勾选）：`ctx.tools.register` 注册后，`argo_search` / `argo_fetch` / `argo_screenshot` 等核心工具优先经插件自持的常驻 MCP 连接池执行；其余工具在 `ARGO_MCP_TOOLS` 暴露时复用连接池，否则回退 CLI 单发（`--call`），与宿主 MCP 工具面共用同一套引擎与守卫；原生注册不挂载 MCP 工具面，具体上下文开销以 DSH 宿主实测为准；`nativeTools: []` 关闭
- **原生 web seam**（搜索默认开、抓取默认关）：注册 `argo` 搜索与抓取两个 provider，宿主内置 `web_search` 路由到 argo 引擎链（结果附带引擎/核验口径摘要与来源发布时间）、`web_fetch` 走 argo 抓取链（HTTP 优先，遇 Cloudflare/JS 渲染自动升级反检测浏览器）；`searchProviderEnabled: false` / `fetchProviderEnabled: false` 时对应 provider 注册但不可选
- **MCP 形态**（按需开）：20 个 `mcp__argo__*` 完整工具面（`argo_search` / `argo_local_search` / `argo_local_read` / `argo_recompute` / `argo_research` / `argo_evidence` / `argo_clarify` / `argo_fetch` / `argo_crawl` / `argo_screenshot` / `argo_pdf` / `argo_social_search` / `argo_article` / `argo_job` / `argo_extract` / `argo_preflight` / `argo_answer` / `argo_watch` / `argo_cite` / `argo_code`，与 CLI 能力面对齐）。工具定义每轮注入上下文且压缩清不掉（实测 20 工具 ≈3.9K token/轮），而搜索、抓取、代码、核验、消歧、爬站等高频路径已由默认原生工具与 web seam 覆盖，故默认不挂载；需要长尾取证能力（screenshot / pdf / social / article / job / extract / preflight / answer / watch / cite / local_*）时在 profile patch 中取消 `mcp-argo` 行注释

另有 1 个 `wide_research`：规划互补轨道（`depends_on` 依赖分阶段，默认并行）→ 有界并发子代理取证 → 来源账本（仅 http(s) URL 入账）→ 综合报告；输出自带 `quality_gate_results`（`conclusion_cap`：low/medium/high），`passed=false` 时降级表述、先核验账本来源再下结论。行业研究传 `preset=industry`（MECE 四轨，缺证伪条件或定量口径时封顶 `medium`），`write_html=true` 时在 Markdown 旁写离线 HTML，与 `wide_research.py --preset industry --write-html` 相同。worker 取证工具白名单默认双写 MCP 与原生工具名（allow 语义）——MCP 挂载与否两态自洽：MCP 在时用全量面，缺席时自动落到 `argo_search` / `argo_fetch` 与宿主 `web_search` / `web_fetch`。

日常一问用 `argo_search`；单代理取证用 `argo_research`；多视角对比、要引用账本用 `wide_research`。worker 默认只能调 argo 取证工具，不会再调 `argo_research`（硬保护，用户层放行也无效）。

### CUA（自动电脑操作）协同

模型侧的桌面操作由 DSH 内置「自动电脑操作」提供（DSH 0.3.0-rc.2+；0.3.0-rc.3 起在 macOS / Windows 默认开启，可在「插件 → 内置插件配置」关闭，并默认注册内置 `computer-use` skill）；本插件不重复实现桌面控制，只提供检索与核验工具。同一条任务里两者可并行调用（原生工具声明 `host: 'independent'` 与 `isConcurrencySafe`）。其他 MCP 客户端（Claude Code、Cursor、OpenCode 等）可用 `argo mcp inject --client <id> --cua` 一键接入 `dsh_cua`（`DSH_CUA_CONSENT` 默认 `elicit`），详见仓内 `references/cua.md`。

## 搜索与情报追踪工作台（`/argo`）

在浏览器端侧栏「Argo 搜索」或划词浮层打开，采用同进程轻量架构（零独立端口、零 iframe、静态资源 `ETag/304` 缓存、`requestAnimationFrame` 流式帧合并），把**即时核验**与**持续情报追踪**整合在同一个工作台：

- **双视图内嵌 DSH 原生会话**：结果页支持「证据摘要」与「DSH 原生会话」原地切换——左栏直接内嵌宿主 `conversation.content`（自动绑定 `Argo Research` 专用工作区并注入已核验来源账本），右栏「证据与原文出处」常驻对照；老版本宿主自动降级切入宿主对话页。
- **情报追踪中心（本地优先 Markdown 档案库，零飞书/微信强绑定）**：
  1. **主题追踪**：定制主题词、关注要求与周期，内置 URL 指纹增量去重，区分新增动态与历史背景，支持失败/待更主题一键重试与历史快报回溯；
  2. **日报汇总**：一键将全部已追踪主题的最新快报合并为结构化每日总览，支持自定义汇总 Prompt、历史汇总回溯与本地 Markdown 归档；
  3. **公司全量信息库**：按公司多源取证、增量合并维护独立档案（产品技术、商业化定价、客户生态、融资风险），自动落盘 `$ARGO_STATE_DIR/intel/reports/companies/<slug>.md`，可被 `argo_local_search` 直接二次检索；
  4. **友商横向对比**：勾选 ≥ 2 家已建档公司与自定义维度，基于实证档案一键生成结构化对比矩阵，并可一键带入 DSH 原生会话继续深挖。
- **桌面端本机检索增强**：在 DSH 桌面版 `local` 模式下复用宿主路径桥接直接点选本机文件；API 路由默认接入宿主 `auth: 'required'` 与 loopback 双层防线。

## 设置界面

插件自带浏览器端设置页，两个入口：

- 设置弹窗（Cmd+,）左侧一级菜单「Argo」
- 设置 > 插件 > 已安装 > Argo 搜索：插件自己的详情页，配置区在页面正文下方

六个分区：

- **接入**：`web_search` / `web_fetch` seam 开关；引擎入口命令与参数（npx 或本机 `mcp_server.py`）；搜索/抓取超时、正文上限、连接空闲回收、并发连接数
- **工具**：19 个原生一等工具的勾选（即 MCP 全量 20 个剔除长耗时编排 `argo_research`；默认开启 `argo_search` / `argo_fetch` / `argo_code` / `argo_evidence` / `argo_clarify` / `argo_crawl` 6 个规范工具，其余按需勾选）；单次调用超时与返回文本上限
- **引擎**：argo 本体的行为开关（原环境变量，curated 白名单 41 个，分九组：Grok / 缓存与排序 / 抓取层 / 语义与自适应 / 引擎启停 / 网络出口 / 本机检索 / **额度与预算** / 其他）。「缓存与排序」组第一项是**测试模式（关闭结果缓存）**，默认关、日常结果缓存 1 小时；只有改进 Skill/插件、需要实时结果时才打开。「额度与预算」组把免费与付费源放在同一套 QuotaManager 下：金额计费的源设月度预算（DeepSeek 元 / Exa 美元），按次数限额的源设日/月次数上限（AnySearch / 知乎按日，元宝默认 2000/月、Tavily 按月）；博查按量付费，不设固定次数上限，由服务商侧结算。额度或预算用尽后该源自动跳过并回落免费源。开关类即时生效，数字 / 文本 / 名单类分组保存；未配置行显示 argo 默认态并标注「默认」。授权类开关（可复算执行、内网 URL）刻意不进面板
- **密钥**：常用引擎 key 的填写、更新、清除；显示「已配置 / 未配置 + 来源层（凭证库 / 启动环境 / .env）+ 只读态」，明文不回显；每行可勾选「转发」，等价于把引用名加进 `keyRefs`
- **研究**：worker / 轨道 / 每轨信源 / token 上限与报告落盘目录
- **高级**：界面开关（划词浮层、侧栏「Argo 搜索」图标）与「打开搜索工作台」按钮、worker 工具 allow / deny 名单、凭证转发名单

保存即生效（全部为 volatile 配置）：原生工具集合按勾选增删注册，超时、并发、研究上限在下一次调用时读取；引擎开关写成 `argoEnv`（一行一个 `KEY=VALUE`）随 argo 子进程 env 进入，对下一次新建连接生效（池内旧连接按 `searchIdleMs` 回收，默认 60s）。结构性字段（`toolName`、`provider`、`searchProviderId`、`fetchProviderId`）不在设置页，仍走 profile patch；watched patch 由官方 watcher 同 PID 重组，改后核对 Host 行与功能即可，不默认重启 Host。

两个界面开关（`selectionPill` / `sidebarEntry`）写在插件配置里，与设置页同一份数据；工作台「设置」里的划词勾选读写的是同一项。关掉侧栏图标后，工作台仍可从「高级」页的「打开搜索工作台」按钮或划词浮层进入。

密钥写入 DSH 凭证库（与 Models 页同一处），不写进插件配置、不打日志。凭证服务优先级为**存储文件层 > 启动环境 > 项目 .env > 家目录 .env**：在面板（或 Models 页）保存即覆盖启动环境里的旧值，argo 子进程下一跳新连接用新 key；「清除」只删凭证库里的值，环境变量或 .env 提供的 key 会重新露出。设置页只是凭证域的写入口，读取仍由宿主在每次调用时完成。

## web seam 的 pin 必读（漏配会打挂 web_fetch）

宿主 `dsh-web` 的 provider 选择规则：配置 id 优先；都没有且恰好一个可用则选它；**多个可用直接报 `WEB_PROVIDER_AMBIGUOUS`**。web profile 默认挂着官方 http fetch provider（免 key、永远可用），本 bundle 再注册一个就是两个可用——**不 pin 的话 `web_fetch` 整个挂掉**（`web_search` 同理，若 profile 里另有搜索 provider）。故启用 web seam 的 profile 必须在 web 服务行显式指定：

```yaml
- id: web
  config:
    searchProvider: argo    # 已默认启用搜索 seam 时必配
    fetchProvider: argo     # 已默认启用抓取 seam 时必配
```

用户层 `cordis.patch.yml` 同 id 覆盖（同 id + name 匹配才是替换）。`searchProviderEnabled: false` / `fetchProviderEnabled: false` 可整体关掉对应 seam（provider 仍注册但不可选，不影响另一个）。DSH 0.3.0-rc.3 的 Chat 模式只开放 `web_search` / `web_fetch`，要让 Chat 搜索走 Argo 必须显式 pin `searchProvider: argo`。

搜索引擎侧，Firecrawl 等匿名可用引擎 **keyless 免配置即用**（免费层额度），配置了密钥的引擎自动升级为认证请求；缺密钥不阻断路由。

## DeepSeek 官方 key：DSH 凭证服务原生供给

argo 的 `deepseek_search` 引擎（官方 `api.deepseek.com/v1/tools/search`，结果自带 authority 权威分级 / rerank_score 排序分 / 发布时间）与 DSH 官方搜索后端**共用同一把 key**。插件经 DSH 原生凭证 seam 取用，不需要任何手工配置：

```yaml
- id: wide-research
  name: '@taxueseek/argo-dsh'
  config:
    # 默认即 ['DEEPSEEK_API_KEY']，一般无需写这一行
    keyRefs: ['DEEPSEEK_API_KEY']
```

- 解析路径：`ctx.get('credentials').resolve('DEEPSEEK_API_KEY')`，逐次解析——在 web Models 页轮换 key 后，下一跳新连接即生效，无需重启插件（池内连接最长存活 `searchIdleMs`，默认 60s）
- 层级语义与官方后端一致：**凭证服务管理的 `.credentials.yaml`（web Models 页或设置页写入的那把）> 启动环境变量 > 调用目录 `.env` > `$DSH_HOME/.env`**——存储值胜出，所以面板轮换 key 后 argo 子进程拿到的是新值，不是启动时的旧值
- 安全：插件不读 key 文件、不落盘、不打日志；key 值只经内存进入 argo 子进程 env，任何输出与错误信息都不含它
- 旧宿主无 credentials 服务时静默跳过：argo 侧该引擎按缺 key 停用，其余源不受影响
- `keyRefs: []` 可整体关闭转发；后续要转发别的宿主凭证（如 `ARGO_EXA_API_KEY`），把引用名加进数组即可，entry 必须是 POSIX 标识符（apply 期 loud fail）
- `argoEnv`（设置页「引擎」分区写入）：argo 行为开关，一行一个 `KEY=VALUE`，名字限 curated 白名单（specs.js 的 `ARGO_ENV_SPECS`，41 个；白名单外告警跳过，格式损坏 apply 期 loud fail）；授权位与路径 / 状态类变量刻意不收。与 `keyRefs` 的分工：`keyRefs` 管密钥（凭证库），`argoEnv` 管行为开关（插件配置），两者都不落明文

## 依赖

- Node.js ≥ 18（npx 拉取 argo 包）
- Python 3.9+，`pip install pyyaml`
- DSH 子代理 provider 需支持 `outputSchema`、`depthLimit`（标准 `spawn` 即可）；`toolFilter` 在 alpha.x 上可选，rc.2 已移除该启动期字段，改由插件内的 tool guard 阻止 worker 嵌套调用 `wide_research`
- 已在 DSH 0.2.1-alpha.1 与 0.2.1-rc.2 实测：rc.2 上 `wide_research`（planner → 2 worker → synthesis，passed=true / 14 sources）与原生 `argo_search`（count=3）均真跑通；`dsh web` 启动无 argo 报错。web seam 的 provider 注册随启动通过，headless 无 web 服务，未做实际调用。旧宿主 alpha.x 的 `start` 分支由单测覆盖

## Compatibility（DSH Harness 版本对照）

本机 `dsh --version` 与插件 `package.json` 的 `engines.dsh` / `dsh.compatibility` 是版本真源；下表只保留历史验证记录，不声明「当前」版本。

| argo-dsh | DSH Harness | 说明 |
|----------|-------------|------|
| 2.28.0（补登） | 0.3.0-rc.4 | 适配 DSH 0.3.0-rc.4：网页版实测 Argo 面板实时热点、快速搜索与会话内 `argo_search` 调用均正常；`package.json` 补登 `0.3.0-rc.4` 兼容准入（`engines.dsh` / `dsh.compatibility.dsh` / `dshReleases`） |
| 2.28.0 | 0.3.0-rc.3 | 原生工具默认收敛为 6 个规范能力（`argo_search` / `argo_fetch` / `argo_code` / `argo_evidence` / `argo_clarify` / `argo_crawl`），其余 13 个按需勾选；设置页新增「推荐默认」预设；`argo-rank` 随根包分发，无需单独安装 |
| 2.27.0 | 0.3.0-rc.3 | 适配 DSH 0.3.0-rc.3：宿主类型差分 0 破坏性变更、冒烟通过；`package.json` 补登 `0.3.0-rc.3` 兼容准入（`engines.dsh` / `dsh.compatibility.dsh` / `dshReleases`） |
| 2.26.0 | 0.3.0-rc.2 | 对齐 DSH 0.3.0-rc.2：原生工具与 `wide_research` 声明 `host: 'independent'`（远程执行主机 / PTC 下可用）与 `isConcurrencySafe`；`ARGO_MCP_TOOLS` 进面板白名单并修复 `argoEnv` 数组读取；新增 CUA 协同接入（`argo mcp --cua` + `references/cua.md`） |
| 2.16.0 | 0.2.2-rc.5 | 新增路由感知 `web_search` 装饰器（未 pin `searchProvider` 时 DeepSeek 路由透传官方免费搜索，其余路由自动转交 argo）；补齐 `WebSearchProvider` / `WebFetchProvider` 的 `title`/`description`/`ready` 契约；新增 `/argo` 搜索分析工作台（8 专题模式 + 左答右证 SSE + 多轮追问 + 定时监控） |
| 2.11.2 | 0.2.2-rc.1 | `package.json` 的 compatibility 已含该版本；`wide_research` 与原生工具走既有工具面，插件侧无需改动 |
| 2.9.9（上一版，兼容） | 0.2.1-rc.2 | 自带设置页（接入 / 工具 / API 密钥 / 研究 / 高级）新增路由观测卡片（getRouteHealth 只读本机 usage_log / route.jsonl 汇总最近路由决策，无日志不假装有数据）与工具推荐组合（按场景一键套用工具勾选，中英双语）；双栈入口 `startActivation({provider, label, request, signal, delivery})`；rc.2 移除 `toolFilter` 启动期字段后由插件内 tool guard 阻止 worker 嵌套调用 `wide_research`；`wide_research` 端到端实测通过（planner → 2 worker → synthesis，passed=true / 14 sources） |
| 2.9.7（上一版，兼容） | 0.2.1-alpha.1（实测，兼容） | 旧宿主走 `start(provider, request)` 分支，`toolFilter` 启动期字段仍认；该分支由插件单测覆盖，未在 alpha.x 上重跑端到端 |
| 2.9.2 | 0.2.1-alpha.1（实测） | 上一轮适配验证基线；rc.2 的新入口与 tool guard 自 2.9.4 起进入 |

低于 0.2.1 的 Harness 未做验证，不保证可用。

## 自定义（可选）

两行配置 id 分别为 `mcp-argo` 和 `wide-research`。用户层 `cordis.patch.yml` 同 id + name 才是替换：

```yaml
- id: mcp-argo
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: argo
    transport: stdio
    command: /usr/bin/python3
    args:
      - /path/to/argo/scripts/mcp_server.py

- id: wide-research
  name: '@taxueseek/argo-dsh'
  config:
    defaultWorkers: 6
    maxWorkers: 9
    maxTracks: 9
    # 原生一等工具（可选调整）：默认注册 6 个规范工具
    # argo_search / argo_fetch / argo_code / argo_evidence / argo_clarify / argo_crawl；
    # 全部 19 个规格（MCP 20 个剔除 argo_research）可按需追加，例如：
    # nativeTools: ['argo_search', 'argo_fetch', 'argo_code', 'argo_pdf', 'argo_article']
    # nativeTools: []                               # 空数组关闭
    # nativeTimeoutMs: 60000                        # 单次进程超时（ms）
    # nativeMaxChars: 24000                         # 返回文本上限（字符）
    # searchProviderEnabled: false                  # 关闭原生 web seam
    childToolAllow:
      - mcp__argo__argo_search
      - mcp__argo__argo_evidence
      - mcp__argo__argo_fetch
      - web_search
      - web_fetch
```

> 注意：`argo_research` 不提供原生单发形态——它是分钟级编排，默认 60s 进程超时会中断研究；深度研究请用 `wide_research`（本 bundle 已注册）或挂载 MCP 形态。

## 卸载

在 DSH 的 Settings → Plugins 管理面板中移除本 bundle，或用官方入口 `dsh plugin --profile web remove @taxueseek/argo-dsh`。从 profile `package.json` 的 `dsh.profile.bundles` 手删条目是失败卸载后的残留修复手段，不是正常卸载路径，见 `dsh-external-plugin-devkit/knowledge/pitfalls/leftover-bundles.md`。
