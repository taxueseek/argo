<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Argo 阿尔戈：面向 AI Agent 的多引擎统一搜索与证据核验">
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <strong>中文</strong> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a>
</p>

<p align="center">
  <a href="#快速上手零配置可用">快速上手</a> ·
  <a href="#为什么选择-argo">对比评测</a> ·
  <a href="#按查询形态自动路由">路由实证</a> ·
  <a href="#工作原理与证据核验">工作原理</a> ·
  <a href="#ai-搜索与子技能矩阵">AI 搜索与子技能</a> ·
  <a href="#dsh-插件">DSH 插件</a> ·
  <a href="#文档与更新记录">文档</a>
</p>

<p align="center">
  <a href="https://github.com/taxueseek/argo/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/taxueseek/argo?style=social"></a>
  <a href="https://www.npmjs.com/package/argo-search"><img alt="npm downloads" src="https://img.shields.io/npm/dm/argo-search?color=cb3837&label=npm%20downloads"></a>
  <a href="https://skills.sh/taxueseek/argo"><img alt="skills.sh" src="https://img.shields.io/badge/skills.sh-argo-black"></a>
  <img alt="license" src="https://img.shields.io/badge/license-Apache_2.0-blue">
  <img alt="python" src="https://img.shields.io/badge/python-3.9+-green">
  <img alt="version" src="https://img.shields.io/badge/version-2.32.0-informational">
  <img alt="engines" src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Ftaxueseek%2Fargo%2Fmain%2Fassets%2Freadme%2Fcounts.json">
  <img alt="mcp" src="https://img.shields.io/badge/MCP-15%20tools-purple">
</p>

> **属于 [taxueseek](https://github.com/taxueseek) 技能系列**：[plainspoken-writing](https://github.com/taxueseek/plainspoken-writing)（白描去 AI 味）· [session-digger](https://github.com/taxueseek/session-digger)（跨工具记忆库）· [taxue-invest](https://github.com/taxueseek/taxue-invest)（投资研究）· [taxueskills](https://github.com/taxueseek/taxueskills)（踏雪决策系统）· [taxue-creative-style](https://github.com/taxueseek/taxue-creative-style)（创意插画风格）· [ime-lexicon](https://github.com/taxueseek/ime-lexicon)（输入法词库工具）。
>
> **DeepSeek Harness（DSH）生态插件**：[plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt)（插件升级适配）· [dsh-files](https://github.com/taxueseek/dsh-files)（文件夹上传与文档解析）· [taxue-dsh-artisan](https://github.com/taxueseek/taxue-dsh-artisan)（一体化 AI 画师）· [dsh-plugin-guard](https://github.com/taxueseek/dsh-plugin-guard)（安装前安全体检）。
>
> **Antigravity 生态插件**：[agy-tune](https://github.com/taxueseek/agy-tune)（上下文防膨胀与约 4.5 ms 切片守卫，与 Argo 紧凑输出端到端协同）。

**Argo（阿尔戈）** 是**专为 AI Agent 搜索打造**的开源工具，同时具备**本地搜索与联网搜索**双能力。开箱即运行于 **小豆（XiaoDou）、Grok bot、Claude Code、Codex、Cursor、WorkBuddy、Antigravity、DeepSeek Harness（DSH）** 及任意支持 CLI / MCP / Skill 的 Agent 环境，把「**本地代码与文档检索（`local-seek`）、免费免 Key 兜底、主流 AI 搜索聚合、公众号/知乎/小红书直达检索，以及原文抓取与可信度核验**」融进同一套接口，覆盖 18 种语言与近百个常见领域。排序与证据核验由内置的零依赖算法库 [`argo-rank`](https://github.com/taxueseek/argo-rank) 驱动。

> **给 AI Agent 与开发者的速览（对人与 Agent 阅读、调用、传播友好）**
> - **多环境即装即用**：原生适配 **小豆（XiaoDou）**、**Grok bot**、Claude Code、Codex、Cursor、WorkBuddy、Antigravity、DeepSeek Harness（DSH）等 Agent 运行时。
> - **本地 + 联网双搜索**：同一套工具覆盖**本地文件/笔记/代码多跳检索（`local-seek`）**与**全网 18 语种实时搜索及 `--verify` 原文核验**，无 API Key 也能直接工作。
> - **专为 Agent 上下文优化**：提供离线自描述契约 `argo search --schema`、比 JSON 再省 40%+ 体积的 `--yaml` / `--agent` 紧凑输出与 15 个 MCP 工具，Agent 可零猜测自主发现与调用。
> - **一句话安装与分享**：`npx skills add taxueseek/argo`（Skill）· `npx -y argo-search`（MCP）

---

## 快速上手（零配置可用）

- **Claude Code（MCP）**：
  ```bash
  claude mcp add argo -- npx -y argo-search
  ```
- **Agent Skill（`skills.sh` — Claude Code / Cursor / Codex / Antigravity）**：
  ```bash
  npx skills add taxueseek/argo
  # 或一次安装全部 3 个独立 Skill（argo / argo-wide-research / local-seek）：
  npx skills add taxueseek/argo --full-depth --all
  ```
- **Cursor / Windsurf / LibreChat（`mcpServers` JSON）**：
  ```json
  {
    "mcpServers": {
      "argo": { "command": "npx", "args": ["-y", "argo-search"] }
    }
  }
  ```
- **本地 CLI（长期使用推荐）**：
  ```bash
  curl -fsSL https://raw.githubusercontent.com/taxueseek/argo/main/scripts/install.sh | bash
  # 或 npm install -g argo-search
  ```
- **内置算法库**：[`argo-rank`](https://github.com/taxueseek/argo-rank) 随仓库、Skill 目录、npm 包与 Python wheel/sdist 一起分发，默认启用（`ARGO_RANK_V2=1`），无需另行执行 `pip install argo-rank`。仅安装 Skill 仍需要下方 CLI 与运行环境前提。
- **DeepSeek Harness（DSH）插件**：
  ```bash
  dsh plugin --profile web add "github:taxueseek/argo#main&path:packages/dsh-plugin"
  ```

<details>
<summary>安装自检与可选 API Key 说明</summary>

```bash
argo search "贵州茅台最新财报核心指标" --verify 3 --json --fields agent
argo search --list-engines
```

- 运行要求：**Python 3.9+**（`pip install pyyaml`）与 **Node.js 18+**（使用 `npx` / MCP 入口时）。可选增强依赖见 `requirements-optional.txt`（真源 `pyproject.toml` `[project.optional-dependencies].full`）；浏览器后端与登录态能力见下方 MECE 总览。
- 所有 API Key 均为可选：有 Key 自动提质（如 `DEEPSEEK_API_KEY`、`ARGO_YUANBAO_API_KEY`、`ARGO_TAVILY_API_KEY`、`EXA_API_KEY`、`ARGO_METASO_API_KEY`、`ARGO_BOCHA_API_KEY`），无 Key 自动跳过并回落免密钥源与本地引擎。详见 [docs/MCP_SETUP.md](docs/MCP_SETUP.md)、[docs/ENGINE_CATALOG.md](docs/ENGINE_CATALOG.md) 与 [references/switches.md](references/switches.md)。

</details>

---

## 为什么选择 Argo

<p align="center">
  <img src="assets/readme/why-better.svg" width="100%" alt="Argo 与内置搜索、商业搜索 API、通用元搜索的对比">
</p>

| 对比维度 | 宿主内置搜索 | 单一商业 API（Tavily / Exa / Serper） | Argo |
| :--- | :--- | :--- | :--- |
| **费用与门槛** | 绑定宿主配额 | 需外币卡按次付费、强依赖 Key | **免密钥可用**，本地与免费源自动兜底，有 Key 自动增强 |
| **AI 搜索聚合** | 单一内置后端 | 仅自家单一索引 | **同时聚合免 Key AI 搜索（`tavily_free`、`parallel_free`、`anysearch`）与主流可选 Key AI 搜索（DeepSeek 官方搜索、腾讯元宝/混元、秘塔、博查、Tavily、Exa）** |
| **中文与垂直穿透** | 泛网页居多，SEO 噪音重 | 几乎无法穿透中文生态 | **原生覆盖公众号、知乎、小红书（`argo-search`）、A 股行情、学术论文与本地知识库** |
| **事实与数值核验** | 仅看摘要片段 | 摘要或原始切片 | **内置 `--verify` 与 `--numverify` 抓回正文并交叉印证数值，给出证据分** |
| **上下文体积** | 冗长 HTML/JSON | 原始文本块 | **`--fields agent` 极简输出（~4.3 KB）**，不撑爆 Agent 上下文 |

---

## 按查询形态自动路由

<p align="center">
  <img src="assets/readme/proof-routes.svg" width="100%" alt="Argo 按域与语言自动路由实证">
</p>

Argo 会在派发前识别查询的**域与语种**，直击一手垂直源并在达成共识后触发 **early-stop（早停）**：

- **AI 搜索聚合**：免 Key（`tavily_free`、`parallel_free`、`anysearch`）+ 可选 Key（**DeepSeek 官方搜索 `deepseek_search`**、**腾讯元宝/混元搜索 `yuanbao`**、**秘塔 `metaso`**、**博查 `bocha`/`bocha_ai`**、**Tavily**、**Exa**、**You.com**）
- **金融与宏观**：`sec_edgar`、`yahoo_finance`、`sina_quote`、`eastmoney`
- **学术与论文**：`arxiv`、`semantic_scholar`、`openalex`、`crossref`、`pubmed`（支持 `--academic-deep`）
- **代码与技术**：`stackoverflow`、`github`、`octen`、`context7`
- **深度研究取证包**：`python3 scripts/research.py "复杂问题" --depth deep --json` 产出带来源账本、覆盖缺口与质量门控的 **dossier（取证包）**

---

## 公开评测基准（冒烟基线）

Argo 内置零 LLM 评审、带镜像站防泄漏守卫的公开评测脚本（[`tools/eval/public_search_bench.py`](tools/eval/public_search_bench.py)），覆盖 **SimpleQA Verified**（英文）与 **Chinese-SimpleQA**（中文），完整口径与复现命令见 [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)：

| 评测集 | N | 剔除泄漏 | Outcome | p50 / p95 | `gold_hit@1` | `gold_hit@10` | `ans_snip*@1` | `ans_snip*@10` |
|---|---:|---:|---|---|---:|---:|---:|---:|
| `simpleqa-verified` (EN) | 15 | 0 | `13 ok / 2 partial / 0 error` | 2.07s / 7.00s | 0.267 | 0.600 | 0.333 | 0.533 |
| `chinese-simpleqa` (ZH) | 15 | 1 | `12 ok / 3 partial / 0 error` | 1.76s / 3.31s | 0.000 | 0.133 | 0.667 | 0.867 |

> **口径说明（2026-12-21，`--mode auto -n 10`）**：`N=15` 为小样本冒烟基线，不可直接等同于全量 `N=463` 榜单的统计排名；`ans_snip*` 为标题+摘要的确定性词面子串代理，不等同于 LLM judge；英文首条命中率（`gold_hit@1=0.267`）是明确待优化项。`LoHoSearch` 等多轮长程推理评测集仅用作长题鲁棒性探针（路由防劫持与漏斗单调性），不作单轮准确率宣传。

---

## 工作原理与证据核验

<p align="center">
  <img src="assets/readme/workflow.svg" width="100%" alt="Argo 检索、RRF 融合、抓取降级链与证据评分流水线">
</p>

排序与证据核验由内置的零依赖算法库 [`argo-rank`](https://github.com/taxueseek/argo-rank) 驱动：口径加权 RRF、`LoopCD` 五维重排、来源独立性聚类与数值落地校验都沉淀为可独立复用的纯 Python 算子；它随 Argo 一起分发并默认启用（`ARGO_RANK_V2=1`），也可单独安装使用。

### 证据评分（选拔 × 吸收两维）

搜索引擎按点击率排序，但 Agent 需要**可核验的事实**：
- **选拔分（Selection）**：域权威度、多引擎共识（`RRF`）、时效性，并主动拦截 `baidu/s`、`sogou/link` 等 SERP 跳转空壳。
- **吸收分（Absorption）**：通过 `--verify N` 抓回正文后计算真实可读信息密度，高后果财务/价格/指标支持 `--numverify N` 抓原文做数值交叉印证。

### 四档预算模式（`--mode`）

| 模式 | 策略说明 | 适用场景 |
| :--- | :--- | :--- |
| **`fast`** | 仅用免费源与本地 `local_*` 引擎，零 API 消耗 | 高频日常查询 |
| **`auto`** | 成本感知默认档：免费优先，必要时再升级付费源 | 日常编码与常规调研 |
| **`deep`** | 多源并行展开、禁用早停，配合 `--verify` 深抓正文 | 金融、医疗、法律、深度研究取证 |
| **`budget`** | 严格遵守日/月配额上限，超限自动回落本地源 | 定时任务与无人值守批处理 |

---

## 安全与隐私默认防护

联网检索会接触不可信网页与第三方接口，Argo 默认为你打开五层防护（无需额外配置）：

- **密钥与隐私不泄露**：API Key 集中存放在仅本人可读（`0600`）的 `~/.config/argo/env`，日志与报错自动脱敏并默认擦除个人敏感信息（PII）；导入 `curl` 或外部接口时自动把认证头转为环境变量占位符，不落明文。
- **防内网探测（SSRF）**：搜索、抓取与外部 MCP 的 HTTP 出口默认拦截 `localhost` 与内网地址，防止恶意链接探测本机服务。
- **防网页提示词注入**：搜索结果与抓取正文均经过 fail-closed 内容安全检测，长网页截断窗口之外的注入文本不会进入正文存档或后续回读。
- **高风险能力默认关闭**：私网放行、可复算子进程、登录态专业搜索（`argo-search`）均默认关闭；自定义 API 与 MCP 源独立保存在仓库外的 `~/.config/argo/engines/`（升级不丢、防误推 Git），且默认仅响应显式点名调用，不干扰日常路由。

完整防护机制、开关清单与安全演进记录见 [docs/SECURITY.md](docs/SECURITY.md)。

---

## 依赖、浏览器后端与登录态能力（MECE）

按「运行时必需 / 可选 Python 增强 / 浏览器渲染后端 / 登录态车道 / 可选 API Key」五维正交拆分，互不重叠且覆盖全部外部依赖与认证能力：

| 维度 | 组件 / 入口 | 依赖与前提 | 默认状态与缺失行为 | 适用场景与安全边界 |
| :--- | :--- | :--- | :--- | :--- |
| **运行时必需** | CLI / 核心管线 / MCP | Python 3.9+（`pyyaml`）；`argo-rank` 已内置（`ARGO_RANK_V2=1`）；Node.js 18+（仅 `npx`） | 必需 | 离线/免 Key 搜索、证据核验、本地检索 |
| **可选 Python 增强** | `requirements-optional.txt`（真源 `pyproject.toml` `full`） | `curl_cffi`、`brotli`、`beautifulsoup4`、`selectolax`、`trafilatura`、`pymupdf`、`pdfplumber`、`pypdfium2`、`openpyxl`、`duckdb`、`rapidocr`、`rapidfuzz`、`python-jobspy`、`numpy`（macOS） | 可选；缺失时函数内惰性回落 | TLS 指纹、高速 HTML 解析、PDF/OCR、表格 SQL、招聘聚合 |
| **浏览器后端：CDP** | 默认 `ChromeCDP`（`chrome_cdp.py`） | 本机 Chrome / Chromium | 默认后端；不可用时降级链继续 | 页面 `actions` 交互、`argo auth` 登录态抓取（恒走 CDP） |
| **浏览器后端：Blood** | `ARGO_FETCH_BROWSER=blood`（`fetch_blood.py`） | `blood-browser` 二进制（`PATH` 或 `ARGO_BLOOD_BIN`） | 可选；默认关闭 | 公开只读页轻量渲染、`-j N` 批量并发、loopback 暖池（引擎 ~0.5 ms）。**pre-alpha 未审计 TLS：禁登录态、禁 Cookie、禁 `--insecure`** |
| **浏览器后端：ego** | `ARGO_FETCH_BROWSER=ego`（`fetch_ego.py`） | `ego-browser` 二进制（`PATH`） | 可选；默认关闭 | 公开只读任务空间抓取；无登录态隔离与交互契约 |
| **登录态：单站抓取** | `argo auth login\|status\|logout` | 本机 Chrome + 域名隔离 Profile | `ARGO_AUTH_FETCH` 默认开启（`=0` 关闭） | 登录墙站点抓取自动带会话、**恒走 Chrome CDP**；四态检测防抖，失效应答标 `handoff_required=true` 且不重试、不入公共缓存 |
| **登录态：专业搜索** | `argo argo-search`（别名 `argo ego-search`） | 真实浏览器会话 | **默认关闭**（需显式开启） | 知乎、小红书、公众号等垂直平台登录态检索 |
| **可选云端 API Key** | `~/.config/argo/env`（`0600`） | `DEEPSEEK_API_KEY`、`ARGO_YUANBAO_API_KEY`、`ARGO_TAVILY_API_KEY`、`EXA_API_KEY`、`ARGO_METASO_API_KEY`、`ARGO_BOCHA_API_KEY`、`ARGO_FIRECRAWL_API_KEY` 等 | 可选；缺失自动跳过或回落 | 提高搜索与抓取召回质量（完整开关见 [references/switches.md](references/switches.md)） |

---

## AI 搜索与子技能矩阵

### Skill 入口与内部模块

Argo 对外只暴露 **3 个职责不重叠的 Skill**（`argo`、`argo-wide-research`、`local-seek`），其余能力收归 `sub-skills/` 内部管线或子命令：

| 模块 | 定位 | 核心能力 |
| :--- | :--- | :--- |
| **argo-wide-research** | 独立 Skill | 多轨并行深度研究与取证编排（引用来源账本与质量门） |
| **local-seek** | 独立 Skill | 本地笔记、Markdown 与代码的三层高效检索（`argo seek`） |
| **local-search** | 内部管线 | 30 个零成本本地聚合引擎（`--local-first`） |
| **argo-search** | 主技能子命令 | 基于真实浏览器的登录态垂直搜索（`argo argo-search`，默认关闭；兼容别名 `argo ego-search`） |
| **js-run** | 内部管线 | 无浏览器毫秒级沙箱跑网页 JS（环境探测与纯计算页面） |

### MCP 工具

`argo_search`、`argo_local_search`、`argo_local_read`、`argo_recompute`、`argo_research`、`argo_evidence`、`argo_clarify`、`argo_fetch`、`argo_crawl`、`argo_screenshot`、`argo_preflight`、`argo_answer`、`argo_watch`、`argo_cite`、`argo_code`。PDF、结构化提取、社交与招聘搜索分别是 `argo_fetch` 与 `argo_search` 的模式，不是独立工具。

---

## DSH 插件

Argo 提供完整的 **DeepSeek Harness（DSH）** 插件（`@taxueseek/argo-dsh`），通过 [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt) 持续完成最新版宿主升级适配、破坏性变更扫描与防御性代码审查优化，同一套能力支持三条调用通道：
1. **MCP 工具**（主包全量；MCP 默认暴露 4 个核心工具，设 `ARGO_MCP_TOOLS=all` 开启全量）。
2. **搜索工具 + `wide_research` 并行研究编排**（子包）。
3. **接管宿主 `web_search` / `web_fetch` 接缝**（在 web profile 中需显式指定 provider pin，避免 `WEB_PROVIDER_AMBIGUOUS`，详见 [packages/dsh-plugin/README.md](packages/dsh-plugin/README.md)）。

内置 **Argo 搜索与情报工作台** 提供浏览器端五大搜索模式（全网搜索、热点分析、深度研究、本机检索、定时搜索）、首页自适应推荐、「左文右证」核验视图、**零 iframe 双视图内嵌 DSH 原生会话**，以及**本地优先情报追踪中心**（主题增量去重追踪、自定义 Prompt 日报汇总、公司全量信息库与友商横向对比分析，自动归档为可检索 Markdown 档案，零飞书/微信强绑定）；图形设置中心采用 4 主 Tab 精简视图，覆盖 **19 个原生一级工具开关**、**41 个行为开关**，并与宿主原生共享 `DEEPSEEK_API_KEY` 凭据库（永不明文回显）：

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/workbench-home.webp" width="100%" alt="Argo 搜索工作台首页：五大模式、自适应推荐与特定主题卡片"><br>
      <sub><b>Argo 工作台 — 首页</b>：五大搜索模式、自适应推荐与特定主题卡片</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/workbench-evidence.webp" width="100%" alt="Argo 搜索工作台结果页：左文右证双栏与 local-seek 行号级出处核验"><br>
      <sub><b>Argo 工作台 — 核验视图</b>：结构化综述 + 左侧引用编号与右侧原文出处面板</sub>
    </td>
  </tr>
</table>

<table>
  <tr>
    <td align="center" width="33%">
      <img src="assets/readme/settings-tools.webp" width="100%" alt="DSH 工具开关面板"><br>
      <sub><b>设置中心 — 工具</b>（19 个原生工具）</sub>
    </td>
    <td align="center" width="33%">
      <img src="assets/readme/settings-engines.webp" width="100%" alt="DSH 引擎开关面板"><br>
      <sub><b>设置中心 — 引擎</b>（41 个开关与配额）</sub>
    </td>
    <td align="center" width="33%">
      <img src="assets/readme/settings-keys.webp" width="100%" alt="DSH 密钥管理面板"><br>
      <sub><b>设置中心 — 密钥</b>（共享宿主凭据库）</sub>
    </td>
  </tr>
</table>

### Antigravity 与 `agy-tune` 协同优化

在 **Antigravity**（CLI 与桌面端）中运行时，Argo 可与 [agy-tune](https://github.com/taxueseek/agy-tune) 形成「源头减负 + 运行期防膨胀」协同：
- **检索与输出源头减负（Argo）**：`argo search --yaml` 保留全部证据链接的同时将载荷再压缩 **39.8%–46.7%**，`local-seek --block` 一跳直达函数或章节边界（耗时降 **47.5%**），`--pointer-only` 将完整报告落盘仅回传紧凑指针。
- **文件读取与会话运行期守卫（`agy-tune`）**：通过先定位后切片规则与约 4.5 ms 原生 C/Python `read_file` 守卫（250 行 / 32 KB 双上限、自动钳位 200 行、60 秒去重、免重启 `pause`/`status`）拦截整文件误读，同题 A/B 实测峰值上下文降 **44.8%**、缓存读取降 **62.9%**。
- **端到端协作与一键安装**：上游用 `argo seek --outline` / `--block` 精准定位行号，中游由 `agy-tune` 守护每次 `read_file` 并用 `npx -y agy-tune audit` 追踪省流趋势。安装：`npx -y agy-tune install`（或 `agy plugin install https://github.com/taxueseek/agy-tune`）。

---

## 文档与更新记录

- [docs/ENGINE_CATALOG.md](docs/ENGINE_CATALOG.md) · [docs/MCP_SETUP.md](docs/MCP_SETUP.md) · [docs/为什么选择argo.md](docs/为什么选择argo.md) · [docs/ARGO_INTRO.md](docs/ARGO_INTRO.md) · [docs/CHANGELOG.md](docs/CHANGELOG.md)

| 版本 | 核心更新 |
| :--- | :--- |
| **v2.32.0** | 抓取条件再验证与 `watch` 增量摘要、作者级文献索引 `argo author`、CliffordNet 几何代数多轨角色团队、操 |
| **v2.31.0** | 招聘检索成为 `argo search` 一等域并接入 30+ 官方免密钥直连源、微信公众号搜索返回真实文章、动漫/化学/车辆三域补官方直连源、效果戳与代数沙箱策略、研究取证评测升级与检索质量收口。 |
| **v2.30.3** | 本地 Markdown 文档索引合并进 \`argo seek\`、Blood 只读浏览器后端、匿名 ChromeCDP 暖池、X 浏览/批量与 Firecrawl 抓取车道、研究工包预检、时间窗与引擎归因加固及热路径降耗。 |
| **v2.30.2** | DeepSeek Search 三模态适配、Keenable 云端抓取与免 key 兜底重排、X Article 正文重建与长串修复、` |
| **v2.30.1** | 抓取总预算全链路贯穿与早退回归修复、空正文假成功与误熔断收口、中文/混合算式与多语天气精度升级、DSH `0.4.0-alpha.1`  |
| **v2.30.0** | Kaze v2 登录态适配与提取修复、付费策略严格遵守、学术检索与路由精度全面升级、站点档案与 MCP 实测自检。 |
| **v2.29.0** | 噪声门加权相关度与基线语言覆盖、PDF 选页与密码参数、MCP 工具说明补齐与精简、抓取完整性、登录态搜索渠道化，以及仓库门禁提速。 |
| **v2.28.0** | 内置 `argo-rank` v2 排序与核验引擎、代码搜索、能力台账与引擎收口、DSH 插件与原生工具默认集优化，以及发布与版本一致性 |
| **v2.27.0** | DSH 情报工作台与领域包大升级（适配 DSH 0.3.0-rc.2 与 CUA 协同）、`selectolax` 极速 HTML 解析 |
| **v2.26.0** | 选源代数默认转正与冷启动探索、全车道声明式抓取与 Crawl4AI 云渲染、正文双轨与自适应爬取停机、Schema 驱动抽取、免登录 X |
| **v2.25.0** | 并发 MCP 与缓存全链路提速、确定性并行广泛研究与多预设、空气质量实测卡片与 DOI 引用图谱、跨平台本地稀疏索引及 Windows  |
| **v2.24.0** | 缓存与冷启动更快，隔离源退出自动组合，可在仓库外接入自己的源。 |
| **v2.23.0** | 抓取按全文评分并隔离窗口外注入，行业研究两端输出同一份离线报告，fast 档缩短尾等待。 |
| **v2.22.0** | 默认开启零额外网络开销的双遍对比重排、搜索结果接入 fail-closed 内容安全门禁与句级语境降级、多轨深度研究补齐引用句绑定与来源 |
| **v2.21.0** | 预算闸全链路收口、学术与医学域默认开启语料级 BM25、研究包按问法分阶段早停，并补齐 Official MCP Registry 发布 |
| **v2.20.0** | 本版零新增数据源，重心从能力扩张转向底层的可用性与可靠性，并确立「如实上报」原则——截断、失败、空结果必须如实标注，不再静默降级。 |
| **v2.19.0** | Agent 紧凑 YAML 输出（体积再降 40%+）+ 零依赖本地代码检索精度与一跳效率跃升 + 本地表格 SQL 分析 + 热榜与  |
| **v2.18.0** | `--agent` 与 `--intent` 路由、统一 `fetch_dispatch` 分发、`local-seek` 符号精读与工作台直连，合入 `@OMSociety` 社区 4 项 PR（知乎指定回答精确抓取、X 关键词核验与单帖补读、图片元数据保留、工作台锁目录修复；314 个源） |
| **v2.17.0** | 查询操作符原生下推、登录态四态防抖与 `ego-search` 跨进程节奏锁、确定性证据锚定、工作台每日热点与 TCP 回环围栏（313 个源） |
| **v2.16.0** | DSH 插件 Argo 搜索工作台、直调 CLI 四阶段查证管线、`linux.do` 与 Keenable 免费通道（312 个源）、Jina 无 Key 兜底、并发与缓存状态机收敛 |
| **v2.15.0** | 知乎全链、证据层权威透传、无 key 语义兜底、MCP 通用连接器（`type: mcp`）、路由零基域评分、311 个源 |
| **v2.14.1** | 信源架构精简、MCP 3+1 收敛与向后兼容别名、304 个源、`secret_guard.py` 故障安全脱敏 |
| **v2.14.0** | 解析层收敛、300 个源、坏例账本闭环 |
| **v2.13.0** | 文档收口、22 台状态机单一真源、派发尾宽宽限 |

<details>
<summary>v2.32.0 版本摘要与当前能力</summary>

### 当前大致能力（v2.32.0）

v2.32.0 新增抓取条件再验证（`ETag` / `Last-Modified` → `304`）、`watch check` 增量摘要与全链路 `token_estimate`，新增 `argo author` 作者级文献索引（跨 ORCID / Semantic Scholar / OpenAlex / arXiv 三键去重），为广泛研究与 DSH 插件引入 CliffordNet 几何代数多轨交互与角色化研究团队，全链路左移收口 `filetype:` / `intitle:` / `inurl:` / `lang:` / `country:` / `after:` / `before:` / `-term` 操作符与作用域继承，升级购物决策 / 中国行情比价补全（实测 28/40 → 40/40）与店铺主体核验路由，纳入 `monid` 子技能并精简常驻文档预算，同时统一收口跨模块缓存、策略、引用绑定与 Cordis（#103）缺口。

v2.31.0 把招聘做成 `argo search` 一等域（`--intent job` 或自动识别，30 分钟缓存，与其他域同一交付契约；「AI工程师 上海 招聘」官方一手与结构化字段 0/5 → 5/5、total 5 → 83），并接入 30+ 官方免密钥招聘源（「AI工程师 上海」宽松模式 49 → 116 条，+136.7%；「护士 伦敦」2.24 s → 1.39 s，−38%）；微信公众号搜索返回真实文章（top5 真实文章 0/5 → 4~5/5）；动漫、化学、车辆三域补官方免密钥直连源（AniList、ChEMBL、NHTSA）；新增引擎效果戳与 `read-only` / `staged` / `workspace` 代数沙箱策略（`ARGO_EFFECT_PRESET`，默认 `staged`）；新增零 LLM 确定性取证评测（均值 0.663 → 0.8958）。30 题六域基准 deep 模式 Top-5 通过率 26/30 → 29/30 且 p95 9,219 ms → 5,932 ms；本地文档索引体积 −49.6%；正常技术文档不再被判为数据外泄（误杀 8/15 → 0/16）。

v2.30.3 新增可重建的 Markdown 文档索引并合并进 `argo seek`（重叠根目录切换 66–80 ms → 1.60 ms，中文非连续词召回 20% → 100%，重复扫描 −29.5%），新增可选 Blood 只读浏览器抓取后端（`ARGO_FETCH_BROWSER=blood`）、匿名 ChromeCDP 暖池与可选渲染缓存、X 浏览/批量与 Firecrawl 抓取车道，以及研究工包零 I/O 预检与跨阶段去重（物理查询 7 → 4，−42.9%）；加固日期操作符、时间窗与引擎错误归因；`argo seek` 中位延迟 193.9 ms → 105.7 ms（−45.5%），并加入守护进程单实例锁、16 MiB 响应缓存上限与连接池淘汰。

v2.30.2 适配 DeepSeek Search 三模态（文本、以文搜图、以图搜图）及原生操作符与长摘要/正文直达；新增 Keenable 云端 L1 抓取车道并将免 key 搜索切换为 REST JSON，按有/无 Key 与实测可靠性重排兜底阶梯并接入 YouTube 缺字幕回退；重建 X Article 长文章正文（实测 `tweet` `0 → 1,102` 字，`fetch` `528.5 ms` / `1,275` 字），修复长串时序与作者链归类并接入 Guest GraphQL 热备；修复 `site:` 多站点与路径下推并把日期窗/操作符纳入缓存键隔离；指纹轮询耗时降 `91.6%`、RSS 写放大降 `85.2%`；补齐 MCP 入口 SSRF 校验、解压上限、跨线程记账隔离与 `ARGO_NO_CACHE=y` 统一旁路。

v2.30.1 将抓取总预算贯穿 HTTP、浏览器/云车道、公众号三级降级（含搜狗兜底与耗尽短路）和前置早退通道（修复拆分回归导致的 `1.0s` 超时截断），并保留主链 URL 规整；统一空正文失败守卫，避免查询超长与本机预算耗尽误熔断健康源；升级中文与混合算式归一及日语/外语天气领队；适配 DSH `0.4.0-alpha.1` 并升级离线 HTML 排版；统一 GBK 管道 UTF-8 编码与参数解析（感谢 @OMSociety，#94/#95），并在发版切 tag 前校验 Linux CI 全绿。

v2.30.0 完成 `argo-search` 的 Kaze v2 Playwright MCP 适配（单次调用完成导航/等待/提取/墙检，零副作用 socket 探测不静默拉起浏览器）并修复小红书与 B 站浏览器提取；`ARGO_PAID_SEARCH=off` 下新闻意图（CLI 与 MCP）正确回落免费新闻优先路由；学术检索补齐强标识解析、字段级核验、会议/期刊分级与引用速度，路由盲测总分 46% → 75%；新增 `argo site audit|revisit|list|show`、`argo stats domains`、`argo mcp test` 与 `argo mcp inject --dry-run`（感谢 @OMSociety，#87/#88/#91/#92）。

v2.29.0 收紧结果质量与工具契约：噪声门按判别词加权而不是被年份泛词带偏，并覆盖英文与中文查询；`argo_fetch` 支持 PDF 选页与密码；MCP 工具补齐标注并以严格 Schema 拒绝未知参数；抓取完整保留表格、旧存档自动失联重抓；书目排序补权威度保底（18 条金标全满分）；仓库快门禁改为 8 片并行（实测由约 36.5 秒降至 19.8 秒）。

v2.28.0 内置默认启用的 `argo-rank` v2 排序与核验引擎（`ARGO_RANK_V2=1`），支持意图口径融合、五维重排与通稿折叠；新增代码搜索（`argo code qa|doc|snippet`）、五态能力台账、扩展后的源目录（恢复 `nbs_stats`、启用 `local_bing_news`），以及 DSH `0.3.0-rc.3` 适配与默认 6 个规范原生工具。

v2.27.0 全面升级 DSH 情报工作台（内置通用、科研学术、行业与公司、科技与开发、体育赛事五套领域包、统一每日热点与持续关注雷达、双视图内嵌原生会话、首帧秒显与按需加载，适配 DSH `0.3.0-rc.2` 并新增 `argo mcp inject|undo|status --cua` 协同接入）；引入 `selectolax` 加速 HTML 搜索解析（16.6–17.3x）与反爬检测（22.9–34.5x）并纳入 `fast` 加速档，新增 `trafilatura` 畸形页空结果兜底（`ARGO_TRAFILATURA_FALLBACK`）；落地诚实 `outcome`/`truncated` 信封契约与显式 Grok 原生搜索（`grok_x`/`grok_web`）；`ego-search` 升级 Tier-0 结构化 API 直取与 11 个 AI 网页平台并发检索（`--compact`）；设置页支持五语本地化（`--lang`/`ARGO_UI_LANG`）；原生快入口稳态缓存命中降至 2.95 ms，墙钟预算跨线程共用，脱敏失败改为 fail-closed，并补齐 Windows 快门禁 CI 与常驻 MCP 子进程输入隔离（感谢 @OMSociety 与 @Claude Code，PR #75–#79/#81）。

v2.26.0 将统一选源代数默认转正（`ARGO_ROUTER_V2=on`、冷启动探索 `ARGO_SELECT_UCB=0.10`，新增 `argo stats router-shadow` 与路由缓存自动失效）；新增免登录 X/Twitter 搜索通道 `x_nitter`；抓取链集成 Crawl4AI 云渲染（`CRAWL4AI_API_KEY`、`ARGO_FETCH_CRAWL4AI`）与按成本排序的 L1–L3 全车道 Host 记忆（SPA 二次抓取由 171.3 ms / 3 次调用降至 64.6 ms / 1 次直跳）；新增正文双轨净化交付 `content_fit`（`ARGO_FETCH_DUAL_TRACK`）、爬取按批信息增益自适应停机、Host 缓存的 Schema 驱动抽取（`argo extract --schema-file`/`--describe` 且 `fetch` 命中缓存自动挂载 `structured`）；研究报告接入引用召回率与精确率双指标及独立一手簇覆盖判定；Daemon 默认自启（`ARGO_DAEMON`）并新增 `argo runtime` 诊断与空闲自愈，`finance`/`legal` 长查询自启 BM25 相关度，并适配 DSH `0.3.0-rc.1`。

v2.25.0 将 MCP `tools/call` 升级为 8 线程并发多路复用（实测 6 路 120 ms 并发从 >=720 ms 降至 126.4 ms，5.70x），热重载前排空在途请求并在 DSH 插件隔离单请求超时；新增确定性并行 `argo wide-research run` 与 MCP `argo_research(mode="wide")` 及四套预设（`industry`、`tech`、`academic`、`general`），DSH 插件支持 `execution_mode="fast"` 零子代理直跑；新增免认证 Open-Meteo 空气质量实测卡片与 5 条紧凑 DOI 引用图谱卡片；本地检索新增跨平台轻量稀疏候选索引（带文件新鲜度检测与自动回退 ripgrep）；收口 MCP `tools/call` 白名单、批量配额路由与货币量级单位换算，并吸纳 Windows 跨平台修复（Issue #64、#66、#67、#68 与 PR #65、#69、#70、#71；感谢 @OMSociety）。

v2.24.0 缓存命中的插件调用与冷启动更快：插件侧缓存搜索中位数从 91.48 ms 降到 0.37 ms，clarify 从 41.12 ms 降到 0.33 ms；空白环境的 clarify 从 549.6 ms 降到 42.1 ms；MCP 一次往返从 72 ms 降到 34 ms。连续契约失败的源不再进入自动组合。自己的源放在用户引擎目录（`ARGO_USER_ENGINES_DIR` 可改位置），也可以用 `argo engine add --from-mcp` 或 `--from-curl` 接入，合成源默认只接受点名。命令行优先使用锁版托管环境，设 `ARGO_NO_MANAGED_VENV=1` 可关闭自动建环境。可选加速客户端用 `cc -O2 -o bin/argo-fast bin/argo-fast.c` 编译，不编译则行为不变。

v2.23.0 抓取长文时按同一次抓到的全文评分，短交付窗口不再把 0.91 的合格页打成 0.28；窗口外的注入不会进入正文存档，检测失败时改为隔离。`argo fetch --max-chars` 的正数最小交付 500 字，`0` 仍表示不截断。行业研究使用 `argo-wide-research --preset industry`，命令行与 DSH 插件走出同一套四条轨道，缺证伪或口径时结论上限为 medium，写全则为 high，`--write-html` 写出转义过脚本标签的离线页面。fast 档在未设置 `ARGO_STRAGGLER_GRACE_S` 时，已有结果后的尾等待由 1.5 秒改为 0.5 秒（auto 与 deep 不变）。`argo search --yaml` 在 8 条真实查询上平均由 3604 字节降到 2713 字节。语义证据可改走 SubQ Snap（`ARGO_SUBQ_API_KEY`，默认仍是 gemini）。本地大纲只在语法工具真能返回结构时启用。DSH 追问补上宿主要求的消息来源（Issue #63）。

v2.22.0 默认开启零额外网络开销的进程内双遍对比重排（`ARGO_LOOP_RERANK`，BEIR 285 条人工标注集 6/6 组全正增益，通用搜索最高 +3.70 pts nDCG@10、学术域在 BM25 之上再涨 +2.08 pts，额外延迟 < 1 ms/query；支持 `ARGO_LOOP_RERANK=0` 回退，移除旧开关 `ARGO_ADAPTIVE_TAIL`），为搜索结果标题、摘要与概要接入 fail-closed 内容安全门禁与句级语境降级（避免安全文章与配置教程误报），在 `argo-wide-research` 中补齐引用句绑定（`--cite-bind`）与默认开启的来源独立性双门禁并统一 CLI 与 DSH 插件规则，修复半开态空结果探测导致的熔断卡死，搜索归因分流调度跳过与真实失败，使用日志升级 schema v2 并默认 fail-closed 擦除个人敏感信息与隔离评测流量，过期缓存刷新失败时降级沿用旧缓存（感谢 @Cursor 与 @Claude Code）。

v2.21.0 将墙钟预算闸下沉到连接层与子进程原语（覆盖多跳重定向、连接池复用、RSS、curl/解链/反搜图、JS 挑战重试、本地双段回退、变体召回波与 MCP stdio），在学术与医学摘要池默认开启语料级 BM25（`ARGO_RELEVANCE_BM25`，SciFact +17.8% / NFCorpus +2.3%，并受堆砌惩罚与锚点门禁保护），新增研究包按问法分阶段与早停机制、2 个免 Key 源（`youtube` / `appstore`，引擎库达 316 个）、全出口统一的 `content_trust` / `next_actions` / `grounding_delta`；修复财经域含地名公司名被地理源劫持（实测 1 条 → 5–8 条）与策略缓存失效；吸纳社区 DSH 插件 PR #61/#62（感谢 @OMSociety）并补齐 Official MCP Registry 所需的 `mcpName`。

v2.20.0 零新增数据源，重心从能力扩张转向底层可用性与「如实上报」：恢复计划自动跳过必败引擎（同口径实测 32.7 秒 0 结果 → 0.6 秒 5 结果），熔断引擎按每日封顶阶梯（5 分钟 → 15 分钟 → 1 小时 → 6 小时 → 每日）自动恢复（修复前实测最长卡死 19 天），余额耗尽逐级退避并在充值后自动恢复；文档类页面正文提取不再静默丢一半（23 个真实对照页提取量 ×1.25–×2.96，无一变少）；搜索用量日志升级为全记录脱敏；深度研报新增法定多数掉队截断与显式 Unresolved 章节；采纳外部 PR #59 并新增贡献致谢门禁（感谢 @antonio-amore-akiki 与 @OMSociety）。

v2.19.0 新增 Agent 紧凑 YAML 输出（`argo search --yaml`，实测体积再降 39.8%–46.7% 且证据无损）与离线 `--schema` 自描述；升级本地代码检索，支持跨词搜连写符号（`ARGO_LOCAL_FTS=1`，0.55 ms Top-1 命中）、核心定义置顶、`--block` 一跳获取函数/章节边界（耗时降 47.5%）与语法级结构搜索（可选 `ast-grep`）；新增 `argo table` 只读 SQL 分析与 PDF 抽表联动及本地图片检索（`ARGO_LOCAL_IMAGE=1`）；修复全网热榜早停与霸屏问题，优化 DSH 插件细节并补充 `plugin-fast-adapt` 持续适配说明，同时升级跨平台启动与发版单源校验流程。

v2.18.0 完成 Agent 入口收口、统一 URL 分发与社区社媒检索增强：新增 `--agent` 单开关与 `--intent` 高层意图路由（`intent_router.py`）、统一专用抓取分发层（`fetch_dispatch.py` 覆盖微信、推文、arXiv 论文与 PDF）、`local-seek` 模块化精读（`--outline` 行跨度与 `--symbol-body` 符号直读）并直连 DSH 工作台（`local-inspect` 路径沙箱与 `note-study` 管道）、L2 变更感知增量选测（`affected_tests.py`）；完整吸纳社区贡献者 `@OMSociety` 4 项 PR（#52/#53/#54/#55：知乎指定回答精确抓取与 `--answer-offset` 续查、X 关键词核验选路与单帖 FxTwitter 补读、agent 档图片元数据保留、工作台状态锁目录修复；源 313→314）。

### v2.32.0: 抓取条件再验证与 `watch` 增量摘要、作者级文献索引 `argo author`、CliffordNet 几何代数多轨角色团队、操作符全链路左移收口、购物

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.31.0: 招聘检索成为 `argo search` 一等域、微信公众号搜索返回真实文章、三域官方免密钥直连源、效果沙箱策略与研究取证评测

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.30.3: 本地文档索引与 \`argo seek\` 合并、Blood 浏览器后端、X/Firecrawl 车道、研究工包预检与热路径降耗

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.30.2: DeepSeek Search 三模态适配、Keenable 云端抓取与免 key 兜底重排、X Article 正文重建与长串修复、`site:`/时间窗/缓

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.30.1: 抓取总预算全链路贯穿与早退回归修复、空正文假成功与误熔断收口、中文/混合算式与多语天气精度升级、DSH `0.4.0-alpha.1` 适配及跨平台 CI 加固

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.30.0: Kaze v2 登录态适配与提取修复、付费策略严格遵守、学术检索与路由精度全面升级、站点档案与 MCP 实测自检。

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.29.0: 噪声门加权相关度与基线语言覆盖、PDF 选页与密码参数、MCP 工具说明补齐与精简、抓取完整性、登录态搜索渠道化，以及仓库门禁提速。

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.28.0: 内置 `argo-rank` v2 排序与核验引擎、代码搜索、能力台账与引擎收口、DSH 插件与原生工具默认集优化，以及发布与版本一致性加固。

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.27.0: DSH 情报工作台与领域包大升级（适配 DSH 0.3.0-rc.2 与 CUA 协同）、`selectolax` 极速 HTML 解析与 `trafilatu

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.26.0: 选源代数默认转正与冷启动探索、全车道声明式抓取与 Crawl4AI 云渲染、正文双轨与自适应爬取停机、Schema 驱动抽取、免登录 X 搜索、研究引用双率与 

详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.25.0: 并发 MCP 与缓存全链路提速、确定性并行广泛研究与多预设、空气质量实测卡片与 DOI 引用图谱、跨平台本地稀疏索引及 Windows 跨平台修复。

详见 [docs/RELEASE_NOTES_v2.25.0.md](docs/RELEASE_NOTES_v2.25.0.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.24.0: 缓存与冷启动更快，隔离源退出自动组合，可在仓库外接入自己的源。

详见 [v2.24.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.23.0: 抓取按全文评分并隔离窗口外注入，行业研究两端输出同一份离线报告，fast 档缩短尾等待。

详见 [v2.23.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.22.0: 默认开启零额外网络开销的双遍对比重排、搜索结果接入 fail-closed 内容安全门禁与句级语境降级、多轨深度研究补齐引用句绑定与来源独立性双门禁，并收口熔断

详见 [v2.22.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.21.0: 预算闸全链路收口、学术与医学域默认开启语料级 BM25、研究包按问法分阶段早停，并补齐 Official MCP Registry 发布所需元数据与 DSH 插

详见 [v2.21.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.20.0: 本版零新增数据源，重心从能力扩张转向底层的可用性与可靠性，并确立「如实上报」原则——截断、失败、空结果必须如实标注，不再静默降级。

详见 [v2.20.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.19.0: Agent 紧凑 YAML 输出（体积再降 40%+）+ 零依赖本地代码检索精度与一跳效率跃升 + 本地表格 SQL 分析 + 热榜与 DSH 插件稳定性加固。

详见 [v2.19.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.18.0：Agent 入口与统一抓取分发 + 社区 4 项 PR（#52–#55）

详见 [v2.18.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.17.0：查询原生下推 + 登录态与证据锚定 + 工作台每日热榜与门禁收口

详见 [v2.17.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.16.0：DSH 搜索工作台 + 直调四阶段管线 + 信源与并发收敛

详见 [v2.16.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.15.0：知乎全链 + 证据层权威透传 + MCP 连接器

详见 [v2.15.0](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

### v2.14.1：信源架构精简 + MCP 3+1 收敛 + 安全脱敏

详见 [v2.14.1](docs/CHANGELOG.md) 与 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

</details>

---

> 好的搜索不仅仅让你看得更多更广，能够消除信息差，找出你最关心的地方。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)"
      srcset="https://api.star-history.com/svg?repos=taxueseek/argo&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)"
      srcset="https://api.star-history.com/svg?repos=taxueseek/argo&type=Date" />
    <img alt="Star History Chart" width="560"
      src="https://api.star-history.com/svg?repos=taxueseek/argo&type=Date" />
  </picture>
</p>

如果 Argo 帮你下过一次更踏实的结论，[点个 Star](https://github.com/taxueseek/argo/stargazers) 让更多人看到它。

## 参与贡献与开源协议

欢迎提交 Issue 与 PR（新增搜索源请见 [docs/ADDING_NEW_ENGINE.md](docs/ADDING_NEW_ENGINE.md)）。项目采用 [Apache-2.0](LICENSE) 协议开源。
