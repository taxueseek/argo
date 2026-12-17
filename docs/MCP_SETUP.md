# 设计：多客户端 MCP 一键注入（mcp/clients.yaml 声明式真源）

> 状态：已实施（2026-08-26）。目标：让 argo 的 MCP 工具（argo_search/argo_fetch/argo_research 等）能被
> 主流 AI 客户端一键接入，无需手动贴 JSON。客户端描述声明式化（改客户端不改代码），写入安全可逆。
> `tools/list` 默认 CORE 4 个正交集（search/fetch/research/screenshot）；全量 20 个设环境变量 `ARGO_MCP_TOOLS=all`。
> `argo-rank` 随仓库、Skill 目录、npm 包与 Python wheel/sdist 分发，按上述任一方式安装后无需单独 `pip install argo-rank`；默认 `ARGO_RANK_V2=1` 生效。

## 0. 背景与问题重定义

Argo 的 MCP server（`scripts/mcp_server.py`，stdio）此前只有两条分发路径：

- **DeepSeek Harness**（`packages/dsh-plugin`）—— 单一平台、硬件绑定。
- **install.sh 结尾**贴一段手写 `mcpServers` 示例 —— 只给 Claude Code，需用户手动复制。

缺口：没有「探测已装客户端 + 精细写对各客户端配置格式 + 可逆还原」的通用接入层。
用户想在 Cursor / Windsurf / Codex / OpenCode / Cline 等用 argo 搜索，只能各自手工配。

## 1. 设计原则（从第一性原理）

Keenable 的同款能力（`configure-mcp`）用 **Rust 结构体硬编码客户端**：加一个客户端 = 改 Rust 代码 + 重新编译发布。学它思路、规避它的三个短板：

1. **客户端描述硬编码** → 我们用**声明式真源** `mcp/clients.yaml`（对齐 Argo 已有的
   `config.yaml` / `engines/specs/*.yaml`「配置真源」哲学）。加客户端 = YAML 一行，零改代码。
2. **对 TOML 需要第三方库**（它将 TOML 用 `toml_edit` 全量重序列化，会重排注释）→ 我们用
   **行级 append section**（`[mcp_servers.argo]` block）：精确追加、删除，**已存在内容一字不动**，
   注释零破坏。纯 stdlib 可达，零新依赖。
3. **不可逆性** → 我们做 **备份 + undo 双通道**：写入前备份到 `~/.argo/mcp-backup/<ts>_<file>`，
   undo 精确移除 entry；无 entry 时从最近备份回滚。

## 2. 分层架构

| 层 | 职责 | 文件 |
|---|---|---|
| 真源 | 客户端描述（路径/servers_key/格式/detect/标准工具） | `mcp/clients.yaml` |
| 引擎 | 探测 / 注入 / 诊断 / 还原 | `scripts/mcp_setup.py` |
| 入口 | CLI 子命令 | `bin/argo mcp <sub>` |

`mcp_setup.py` 全 stdlib（`sys/json/yaml/os/shutil/tempfile/datetime/pathlib`），
不引入 `toml`/`tomlkit`，Windows/macOS/Linux 通吃。

## 3. 写入安全模型（核心）

### 3.1 原子写
`atomic_write`：**同目录**临时文件（`tempfile.mkstemp`）→ `os.replace`。并发读者只见旧或新，绝无半截。
见 `scripts/mcp_setup.py::atomic_write`。

### 3.2 备份（可回滚）
注入任何配置前 `backup_file` 原文件 COPY 到 `~/.argo/mcp-backup/<ts>_<name>`。
undo 时若 entry 已不存在（比如被手动删了），从最近备份 `copy2` 恢复——回到我们写入前的安全态。

### 3.3 权限收紧
含密钥的配置（`.claude.json` / `config.toml` 可能含 API key）以 `os.chmod(0600)` 写入，
避免其他用户可读。

### 3.4 fail-loud 不覆盖用户文件
- JSON 文件已存在但**非法** → 抛异常，**绝不**用空对象覆盖（避免毁掉用户 `~/.claude.json`）。
- TOML 已含 `[mcp_servers.argo]` → 报错提示先 undo，**不重复追加**。
- `read_config_for_write` 语义：读失败 = 提醒修复，不改文件。

## 4. 双格式处理

### JSON（Claude Code / Cursor / Windsurf / OpenCode / Cline）
`_inject_json`：`config[servers_key][ENTRY_NAME] = entry`，其余子树**原样保留**（兄弟 entry 不动）。
`_remove_json`：删 `ENTRY_NAME`，兄弟保留，无 entry 返回 None。

### TOML（Codex `~/.codex/config.toml`，手维护含注释）
`_inject_toml`：在文件尾**追加** `[mcp_servers.argo]` block（`command`/`args`/`env`）。
`_remove_toml`：按 section 帧边界（行首 `[x]`）**只删该 block**，其余（含注释）一字不动。
已有该 block 则报错不覆盖。

## 5. 客户端描述真源（mcp/clients.yaml）

关键字段：`id`（CLI 用）、`config_path`（相对 home）、`servers_key`（mcpServers/servers/mcp_servers/mcp）、
`format`（json/toml）、`url_key`、`transport`、`detect`（探测目录，存在即"已安装"）、`standard_tools`（未用，预留）。

当前支持：Claude Code、Cursor、Windsurf、Codex、OpenCode、Cline。

## 6. 执行流程

```
argo mcp status         # 逐客户端：已安装/已配置/未安装 + 统一配置真源路径
argo mcp config         # 查看当前跨客户端共享的配置真源与凭证脱敏摘要
argo mcp config --path  # 仅输出配置文件绝对路径（方便编辑器快速打开）
argo mcp inject --all   # 对已安装客户端：备份 → patch（JSON merge 或 TOML append）→ 原子写
argo mcp inject --cursor --dry-run  # 只预览
argo mcp undo --all     # 精确移除 entry；无 entry 从备份回滚
```

`--client` 支持逗号分隔（`--client codex,cursor`）。未知 id 忽略并提示。

## 7. 跨客户端配置共享（单一真源）

Argo 遵循 **Single Source of Truth** 设计哲学：
- **配置文件**：统一存放在 `~/.config/argo/env`（Windows: `%APPDATA%\argo\env`）。
- **共享生效**：所有通过 `argo mcp inject` 注入的 MCP 客户端（Cursor、Claude Code、Windsurf、Codex、Cline、WorkBuddy 等）均共用此文件。用户**无需**在每个客户端的配置文件中重复配置 `env`。
- **免重启热生效**：底层通过 `engine_env.py` 实现文件签名指纹感知，修改配置文件后**无需重启 MCP 进程或 Agent 客户端**，下一次调用即时热重读生效。
- **DSH 客户端形态区分**：
  - **主包**（`mcp-argo`，由根目录 patch 提供）：纯 MCP 客户端形态，默认注入 CORE 4 个工具（`argo_search` / `argo_fetch` / `argo_research` / `argo_screenshot`），全量 20 个按需开启，不带客户端设置页面；
  - **子包**（`@taxueseek/argo-dsh`，由 `packages/dsh-plugin` 提供）：DSH 深度集成形态，含 7 槽位 React 设置与仪表盘看板、原生工具与 `wide_research`。如需图形设置页，请安装子包。

## 7.1 CUA 自动电脑操作（dsh_cua）协同

DeepSeek Harness 0.3.0-rc.2+ 内置自动电脑操作（Computer Use）MCP，可被 Claude Code、Cursor、OpenCode 等 MCP 客户端复用。`argo mcp` 提供 opt-in 的第二 entry 注入（默认 `inject` 仍只写 `argo` entry，行为不变）：

```bash
argo mcp inject --client claude-code --cua  # 写入 dsh_cua：dsh 绝对路径 + --profile cua-mcp
argo mcp status --cua                       # 诊断 dsh_cua 配置状态
argo mcp undo --client claude-code --cua    # 只移除 dsh_cua，保留 argo 与兄弟 entry
```

- `DSH_CUA_CONSENT` 默认 `elicit`（逐应用询问）；仅用户明确同意无人值守放行时才在环境里设 `allow`。
- 缺少 `dsh` 可执行文件时 fail-loud，不写配置；写入同样走备份 + 原子写，JSON/TOML 均保留兄弟 entry。
- Codex / DSH 自身使用内置 CUA，不需要注入 `dsh_cua`；细节与任务纪律见 `references/cua.md`。

## 8. 明确不做 / 边界

- **不做 keyless / 认证管理**：本模块只写 MCP server entry，不涉及 API key 的登录/存储（那是
  `engine_env.py` 的职责）。entry 里的 `env` 只放运行必需项。
- **不做后台 daemon**：写入是同步原子操作，无需常驻进程。
- **不覆盖用户手写配置**：任何可能破坏既有内容的路径都 fail-loud 报错而非静默重写。
- **不引入第三方依赖**：TOML 用行级 append 而非 toml_edit 全量重序列化。

## 8. 验收清单

- [x] `status` 正确反映各客户端已安装/已配置。
- [x] `inject` JSON：兄弟 entry 保留，原子写，备份生成。
- [x] `inject` TOML：手写注释 + `model` 原样保留，仅追加 block。
- [x] `undo` TOML：只删 block，注释保留。
- [x] `undo` JSON：移除 entry，兄弟保留。
- [x] 无 entry undo：从备份回滚。
- [x] `atomic_write` 0600 权限。
- [x] `--dry-run` 不写盘。
- [x] 单测 `tests/test_mcp_setup.py`（15 例）全过。
- [x] 客户端矩阵补全：Claude Code、Claude Desktop、Cursor、Windsurf、Codex、Zed、Roo Code、Cline、OpenCode、WorkBuddy。
- [x] 跨平台声明支持：针对 macOS / Windows / Linux 支持 `config_path_*` 与 `detect_*` 平台适配。
- [x] `--cua`：`dsh_cua` entry 的注入 / 状态 / 精确移除（JSON 与 TOML；默认 `elicit`，缺 `dsh` 不写盘）。

## 9. 输出字段语义备忘（消费者注意）

宿主侧代理读 argo 工具的 JSON 输出时，两个字段的名字与语义**不直觉**，按字面读会读反（2026-11-17 外部审计实录）：

- `meta.uncertainty.level` 是**可信度**等级，不是不确定度：`high` = 可信（多源可交叉验证），`low` = 不可信（0/1 个来源、引擎失败）。具体原因在 `notes[]`（如「没有返回结果」「只有 1 个来源」）。
- `funnel.serp_dropped` 是**损耗**计数：SERP/跳转页守卫丢弃的条数，`0` 是正常；其余六格（routed/called/returned/deduped/filtered/kept）是存活数，`0` 才是塌陷。

升级相关（重启长驻进程、缓存库自动迁移）见 `docs/UPGRADE.md`。
