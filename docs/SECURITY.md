# Argo 安全与隐私保护说明

Argo 面向终端与 AI Agent 提供公网搜索、网页抓取、深度研究与自定义扩展接入。联网检索天生接触不可信的外部网页、第三方接口与本机凭证，因此 Argo 把「默认安全、故障安全（fail-closed）、高权限默认关闭」作为不可回退的设计底线。

本文先用通俗语言说明日常使用中 Argo 为你挡住了哪些风险，再给出各层技术细节、安全演进记录与责任边界。

---

## 一、普通用户一眼看懂：Argo 默认保护了你什么

1. **你的 API Key 不会到处乱存，也不会印进日志**：密钥统一放在 `~/.config/argo/env`（仅本人可读 `0600` 权限）；报错、日志与工具输出会自动擦除密钥和常见个人敏感信息；导入 `curl` 或外部配置时，认证头会自动替换成环境变量占位符，不落明文。
2. **不会替陌生网页探测你的内网**：无论搜索、抓取还是连接外部 MCP，所有 HTTP 出口默认拦截 `localhost`、局域网 IP 和云元数据地址，防止恶意链接诱导 Agent 访问你的本机或内网服务。
3. **挡住网页里藏着的「劫持指令」**：搜索标题、摘要和抓回来的网页正文都会先过内容安全检测；即使恶意指令藏在长网页的截断窗口之外，也不会进入正文存档或后续偏移回读。
4. **高风险能力全部默认关闭**：访问内网、自动执行可复算代码、继承你真实浏览器登录态的 `argo-search`、以及自动挂载第三方 MCP 全都默认关闭，只有你明确开启或点名调用才会生效。
5. **自定义私有源不污染仓库，也不会静默混进日常搜索**：你通过 `--from-mcp` / `--from-curl` 接入的私有源默认保存在仓库外的 `~/.config/argo/engines/`（升级不丢、不会误提交到 Git），且默认只接受 `--engine <id>` 点名调用，不会偷偷拖慢或干扰日常自动路由。

---

## 二、五道核心安全防线

### 1. 密钥与隐私保护（不落明文、不进日志）

| 机制 | 实现位置 | 保护效果 |
| --- | --- | --- |
| **故障安全脱敏** | `scripts/secret_guard.py` | 对日志、错误信息与工具输出执行密钥模式擦除，避免 API Key 随调试信息泄露给模型或写入磁盘 |
| **使用日志隐私擦除** | `scripts/usage_privacy.py` | 使用日志（schema v2）默认 fail-closed 擦除个人敏感信息（PII）并隔离评测流量；开启 `ARGO_USAGE_LOG_MASK=1` 后，原始查询词改存长度与哈希摘要 |
| **单一配置真源与权限收紧** | `scripts/engine_env.py`、`scripts/mcp_setup.py` | 密钥集中存放于 `~/.config/argo/env`（Windows 为 `%APPDATA%\argo\env`）；写入 MCP 配置或用户源 YAML 时采用同目录临时文件原子替换并设置 `0600` 权限 |
| **自定义接入自动脱敏** | `scripts/engine_probe_adapt.py` | `parse_curl` / `_scrub_headers` 自动识别 `Authorization`、`X-API-Key` 等认证头并改写为 `{ARGO_<ID>_API_KEY}`，明文绝不写入 YAML |
| **DSH 宿主凭证转发与只读发现** | `packages/dsh-plugin/dsh/index.js`、`custom-sources.js` | 密钥通过宿主 `credentials` 服务按需注入内存子进程，不落插件配置；发现宿主中其他外部 MCP Server 时仅提取环境变量键名，不读取也不回传明文值 |

### 2. 网络出口与 SSRF 防护

- **统一网络出口**：所有 HTTP 引擎、网页抓取、MCP Streamable HTTP 连接器统一经 `engines_base.http_open` 与 `scripts/url_safety.py` 发出请求。
- **默认拦截私网地址**：拒绝 `127.0.0.0/8`、`::1`、RFC 1918 内网段、链路本地与云元数据地址；`ARGO_ALLOW_PRIVATE_URLS` 默认关闭，属于不可回退安全边界。
- **DSH 本地接口回环围栏**：`packages/dsh-plugin/dsh/route-guard.js` 对 `/argo/api/*` 强制校验 TCP 对端回环地址与合法 `Origin`/`Host`，防御伪造 `X-Forwarded-For` 与跨站本地请求（CSRF / DNS Rebinding）。

### 3. 防提示词注入与内容安全（Prompt Injection 防护）

- **搜索结果门禁**：`scripts/content_security.py` 与 `scripts/content_security_rules.py` 对搜索标题、摘要与概要执行 fail-closed 检测，同时引入句级语境降级，避免把安全技术文章、防御教程或配置文档误判为攻击。
- **抓取全文评分与窗口外隔离（v2.23.0）**：长网页按完整抓取内容评分；落在交付窗口之后的疑似注入文本不会写入正文存档，后续按偏移回读也读不到；当检测器自身异常时默认改为隔离而非放行。
- **离线报告脚本转义**：`argo-wide-research --write-html` 输出的离线 HTML 页面自动转义脚本标签，防止恶意网页内容在本地打开报告时执行脚本。

### 4. 本机执行、子进程与登录态隔离

- **禁止 shell 拼接与最小环境变量**：CLI 引擎与 stdio MCP 连接器一律使用参数列表拉起子进程（`shell=False`），环境变量经 `build_child_env` 白名单过滤，不把宿主全部环境变量透传给第三方进程。
- **工具单一白名单**：每个 `type: mcp` 源只能调用声明的那一个 `tool`，远端 payload 不 `eval`，上游返回 `isError` 时直接 fail-visible 不伪造条目。
- **登录态检索硬隔离**：`argo argo-search` 默认关闭，且结果标记 `cache_eligible=false`，严禁写入公共 `SearchCache`，防止个人账号下的私密内容污染公共缓存。
- **高权限默认关闭**：`ARGO_ALLOW_RECOMPUTE`（子进程复算）、`ARGO_ALLOW_PRIVATE_URLS`（私网放行）均默认关闭。`ARGO_DAEMON`（后台守护加速进程）自 2026-12-09 方案 B 起默认开（`ARGO_NO_DAEMON=1` 紧急关闭），它只是常驻加速器不执行特权操作，失败一律回退冷路径。

### 5. 自定义外置源与跨客户端接入安全

- **仓库外用户真源**：用户自定义 API 与 MCP 源落盘在 `~/.config/argo/engines/*.yaml`（支持 `ARGO_USER_ENGINES_DIR` 隔离），与仓库源码分离，避免私有接口地址被误提交到公开 Git 仓库。
- **默认显式隔离**：经 `argo engine add --from-mcp` / `--from-curl` 合成的源一律标记 `explicit_only: true` 与 `synthesized: true`，需显式 `--engine <id>` 调用，不自动进入公共路由。
- **客户端注入可逆**：`argo mcp inject` 写入前自动备份原配置文件到 `~/.argo/mcp-backup/`，遇到损坏的 JSON 或已有冲突段时直接报错（fail-loud），不覆盖用户手写配置，随时可用 `argo mcp undo` 回滚。

---

## 三、默认关闭的高权限与隐私开关速查

| 开关 / 入口 | 默认态 | 作用说明 |
| --- | --- | --- |
| `ARGO_ALLOW_PRIVATE_URLS` | 关闭 | 放行本地回环与内网 URL（安全边界，非本地调试勿开） |
| `ARGO_ALLOW_RECOMPUTE` | 关闭 | 允许调度器执行可复算子进程（安全边界，默认禁止） |
| `ARGO_USAGE_LOG_MASK` | 关闭 | 使用日志中对查询原文做哈希掩码（已默认擦除 PII） |
| `argo argo-search` | 关闭 | 继承本机浏览器登录态的专业搜索（须用户显式开启） |
| DSH `mcp-argo` 20 工具全量面 | 关闭 | 原生默认只开 6 个规范工具；其余 13 个原生工具与 MCP 全量面按需开启，减少默认上下文与副作用暴露面 |

完整开关清单见 [references/switches.md](../references/switches.md)。

---

## 四、近期安全改进记录

- **v2.14.1**：引入 `secret_guard.py` 故障安全脱敏，收口 MCP 默认工具面为 3+1 核心集。
- **v2.20.0**：搜索用量日志升级为全记录脱敏，避免查询参数中夹带敏感信息落盘。
- **v2.22.0**：搜索标题、摘要与概要接入 fail-closed 内容安全门禁与句级语境降级；使用日志升级 schema v2 并默认 fail-closed 擦除 PII、隔离评测流量。
- **v2.23.0**：抓取长文改为全文评分并隔离交付窗口外的注入文本（不进存档、偏移回读不可见），检测器异常改为默认隔离；离线行业研究 HTML 转义脚本标签。
- **v2.24.0**：连续契约失败后被隔离的源不再进入自动组合；写成 `http://[::1]:端口` 的来源视为本机回环，以 `.localhost` 结尾的名字视为本地。
- **自定义外置源与跨宿主协作更新**：用户自定义源迁出仓库至 `~/.config/argo/engines/`（`0600` 权限）、curl/HTTP 接入自动脱敏认证头、合成源默认 `explicit_only: true` 隔离路由、DSH 外部 MCP 发现仅露环境变量键名并排除 `argo` 自身。

---

## 五、使用者的安全责任边界

Argo 会尽可能替你挡住配置泄露、内网探测、网页注入和误操作风险，但以下边界仍需使用者自己确认：

- **第三方自定义源与本地 MCP 命令**：当你主动使用 `--from-mcp` 或手工配置 `type: cli` / `type: mcp (stdio)` 接入第三方工具时，请确认该命令或远程端点来源可信。
- **开启高权限开关**：仅在明确可控的本地测试环境下临时开启 `ARGO_ALLOW_PRIVATE_URLS` 或 `ARGO_ALLOW_RECOMPUTE`，测试完毕及时关闭。
- **密钥轮换**：若不慎在终端历史或外部工具中暴露过 API Key，请及时在服务商后台轮换并更新 `~/.config/argo/env` 或 DSH 凭证库。
