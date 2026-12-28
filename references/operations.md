# Argo 操作参考（按需读取）

> 本页承接 SKILL.md 已下沉的低频**操作型**细节：工具清单、MCP/DSH 接入、配额、子技能、本地打通、工程纪律。
> 只在需要「配置 MCP / 接入 DSH 插件 / 用子技能 / 改引擎」时读，日常搜索/抓取/深度研究不必读。

## MCP 工具清单（CORE 4 个默认注入，全量 15 个）

`tools/list` 默认只注入 CORE 4 个正交集（`argo_search` / `argo_fetch` / `argo_research` / `argo_screenshot`，约 5KB/轮，含标注与严格 Schema 后约 6KB）。全量 15 个设 `ARGO_MCP_TOOLS=all`（或逗号名单）。`execute_tool` / `--call` 不受此限。URL 在 `results[].url`，默认不生成 `sources`。

工具面自明契约（2026-12-19 收口，见 `scripts/mcp_audit.py` 与 `tests/test_mcp_audit_gate.py`）：每个工具声明 `annotations`（`readOnlyHint` 必填，只有 `argo_watch` 带 `destructiveHint=true`）；根 `inputSchema` 无 `anyOf/oneOf` 且 `additionalProperties=false`；描述不超过 250 字符并写「不用时机」分句；未知参数在触达后端前以 `-32602` 拒绝（历史兼容键 `timeout`、`pretty`、`num`、`skip_cache` 与 CORE 隐藏字段仍放行）。改工具面后先跑 `python3 scripts/mcp_audit.py --all`，有问题退出码非零。原生工具面经 `scripts/gen_native_tools.py` 从同一真源派生，描述变更须重新生成。

下表为全量 15 个（含默认注入的 4 个与按需开启的 11 个）。

`argo_search` 的 `domain` 参数把旧工具名收进一个入口（`web` / `social` / `job` / `local`）；`argo_fetch` 的 `mode` 参数收进 `extract` / `article` / `pdf`。旧名 `argo_social_search` / `argo_job` / `argo_article` / `argo_pdf` / `argo_extract` 已退出模型可见工具面，仅在 `execute_tool` 层保留软别名转发（直接调用兼容，经 `tools/list` 不再发现）。

| 工具 | 用途 |
|------|------|
| `argo_search` | 统一网络搜索（多引擎融合、时间/域名过滤） |
| `argo_local_search` | 本机文件/记录搜索（非联网） |
| `argo_local_read` | 白名单本地文本预览（`ARGO_LOCAL_READ_DIRS`；没配置就不放行） |
| `argo_recompute` | 可复算执行器（受限子进程重算数值；没明确授权就不执行） |
| `argo_research` | 深度研究取证（含 social-sentiment） |
| `argo_evidence` | 来源可信度评估（Selection×Absorption） |
| `argo_clarify` | 意图消歧 |
| `argo_crawl` | 站点级爬取（sitemap/BFS） |
| `argo_fetch` | 智能抓取（mode=extract 结构化提取、mode=article 公众号全文、mode=pdf PDF 解析） |
| `argo_screenshot` | 网页截图 |
| `argo_preflight` | 批量 URL 预检（可用 / 登录墙 / 已失效） |
| `argo_answer` | 直答（带引用的合成答案） |
| `argo_watch` | 网页变化监控（add / check / list / remove） |
| `argo_cite` | DOI → 引用条目（GB/T 7714 / APA / BibTeX） |
| `argo_code` | 代码搜索门面（qa / doc / snippet；repo/lang/path/library/regex 过滤与 `full` 二跳） |

## MCP 服务

```bash
python3 scripts/mcp_server.py [--test]
```

多客户端 MCP 一键接入（自研，注入/诊断/还原/配置查看；客户端描述来源 `mcp/clients.yaml`）：

```bash
argo mcp status                 # 诊断各客户端（已安装/已配置）与统一配置真源状态
argo mcp config                 # 查看跨客户端共享的配置真源与凭证脱敏摘要
argo mcp config --path          # 仅输出配置文件绝对路径（方便编辑器快速打开）
argo mcp inject --all           # 注入所有已安装客户端（原子写 + 备份）
argo mcp inject --cursor        # 注入指定客户端（支持逗号分隔）
argo mcp undo --all             # 还原（精确移除 entry 或从备份回滚）
argo mcp inject --all --dry-run # 只预览不写
argo mcp inject --client claude-code --cua  # 注入 DSH 自动电脑操作 MCP（dsh_cua）
argo mcp status --cua           # 查看 dsh_cua 配置状态
argo mcp undo --client claude-code --cua    # 精确移除 dsh_cua
```

跨客户端单一真源：所有注入客户端统一共用 `~/.config/argo/env`（`ARGO_ENV_FILE` 可覆盖），无需在各个客户端重复配置环境变量；底层支持文件指纹感知，配置修改免重启即时热生效。安全可逆：写入前备份到 `~/.argo/mcp-backup/`（带时间戳），atomic_write（同目录 temp+rename），含密钥配置 0600 权限；TOML 走行级 append section 不破坏手写注释。支持 Claude Code / Cursor / Windsurf / Codex / OpenCode / Cline / WorkBuddy 等。

CUA（自动电脑操作）协同见 `references/cua.md`：DSH 内置 CUA 在插件页开启；外部客户端用 `argo mcp --cua` 接 `dsh --profile cua-mcp`。细节见 `docs/MCP_SETUP.md`。

## DeepSeek Harness 插件接入

### DSH 原生工具优先（Skill 加载时也适用）

宿主已启用 `@taxueseek/argo-dsh` 并暴露原生工具时，按以下路由执行，避免同一任务走两套链路：

- **搜索**：用原生 `argo_search`，不要用 bash 执行 `argo search`（`intent`、`engine`、`depth`、`mode` 等参数与 CLI 对齐；`intent=academic` 自动 `depth=deep`）。
- **抓取**：用原生 `argo_fetch`；返回失败状态或 `next_step` 时按建议换来源或改用浏览器，不要对同一 URL 反复重试。
- **研究**：单次查资料用 `argo_search`；多来源对比、连续取证或研究报告用 `wide_research` 或工作台。输出带 `research_hint` 时按提示切换，不要连续多轮重复 `argo_search`。
- **仅用 CLI 的长尾能力**：`pdf`、`screenshot`、`tweet`、`watch`、`argo-search`、`local-image`、`note`、`--verify`，或宿主未挂载 Argo 插件时，才通过 bash 调 `argo`。

一键安装（14 个原生工具即 MCP 15 个剔除 `argo_research`，默认只开 6 个规范工具：`argo_search` / `argo_fetch` / `argo_code` / `argo_evidence` / `argo_clarify` / `argo_crawl`，其余 8 个按需在设置页勾选；同时启用 `web_search` seam 与 `wide_research` 调度；MCP 完整工具面默认不挂、按需在 profile patch 中开启——搜索与抓取等核心工具优先走插件自持的常驻 MCP 连接池，其余工具在 `ARGO_MCP_TOOLS` 暴露时复用连接池，否则回退 CLI 单发，共用同一引擎与守卫；原生注册不挂载 MCP 工具面，宿主侧上下文开销以实测为准）：

```bash
dsh plugin --profile web add "github:taxueseek/argo#main&path:packages/dsh-plugin"
```

`wide_research` 与 `argo_research` 共用同一套证据语义：规划互补轨道（可带 `depends_on` 依赖分阶段，默认并行）→ 取证 → 来源账本（仅 http(s) URL 入账）→ 综合报告，输出自带 `quality_gate_results`（`passed` / `conclusion_cap`：failures→low、warnings→medium、干净→high）。`passed=false` 或 `conclusion_cap=low` 时禁止把报告结论当事实表述，先 `argo_fetch` / `--verify` 核验账本来源再下判断。取证引擎按 `references/research-protocol.md`「广泛研究」表按宿主能力选一条：宿主挂了本插件走有界 LLM worker（工具白名单硬保护，不允许调用 `argo_research`，防研究套研究）；没有该工具的宿主走 `research.py --work-packages` 零子代理管道。不要在两种形态间混用 worker 纪律。

### DeepSeek 官方 key：DSH 凭证服务原生供给

argo 的 `deepseek_search` 引擎（默认开启，按次计费 5 元/千次成功请求）与 DSH 官方搜索后端共用同一把官方 key。DSH 插件侧经原生凭证 seam 取用，无需手工配置：

- 解析路径：`ctx.get('credentials').resolve('DEEPSEEK_API_KEY')`，逐次解析——web Models 页轮换 key 后下一跳新连接即生效（池内连接最长存活 `searchIdleMs`，默认 60s）
- 层级：启动环境变量 > 调用目录 `.env` > `$DSH_HOME/.env` > 凭证服务管理的 `.credentials.yaml`
- 插件配置 `keyRefs`（默认 `['DEEPSEEK_API_KEY']`）控制转发哪些宿主凭证引用；空数组关闭；entry 须为 POSIX 标识符，apply 期 loud fail
- 安全：key 值只经内存进 argo 子进程 env，不读 key 文件、不落盘、不打日志
- 无 credentials 服务的旧宿主静默跳过，argo 侧该引擎按缺 key 停用
- 取用方式：默认遵循 `ARGO_PAID_SEARCH=auto`（新闻意图、付费对冲与通用候选池按密钥与预算自动选用，设 `ARGO_PAID_SEARCH=off` 可彻底禁自动路由，口径与 `references/switches.md` 一致）；也可经 `argo_search` 的 `engine` 参数显式指定 `deepseek_search`（结果带 authority 权威分级 / rerank_score / 发布时间）

### 新宿主 / 新模型适配清单（自明、可批量）

每次 DSH 或模型版本更新，按这道清单一次跑完（全部有机械门禁或命令，不靠记忆）：

1. `dsh --version` 与 `packages/dsh-plugin/package.json` 的 `engines.dsh` / `dsh.compatibility.dsh` / `dshReleases` 对齐；插件 README 对照表补一行。
2. `dsh --profile web --dump-config` 能展开 `@taxueseek/argo-dsh` 行；`dsh web` 启动日志无 `[argo-dsh]` 警告。
3. 工具契约：原生工具与 `wide_research` 保留 `isConcurrencySafe`（并行工具调用）与 `host: 'independent'`（远程执行主机 / PTC 可调用）。
4. 面板开关：`specs.js` 的 `ARGO_ENV_SPECS`、`client.js` 的 `ENGINE_TOGGLES`、`switches.md` 与 6 份 README 计数同步。
5. CUA：DSH 内置自动电脑操作开关与系统权限由用户授予；外部客户端 `argo mcp --cua` 可逆注入。
6. 验证：`node --test packages/dsh-plugin/test/*.test.js`、`pytest tests/test_dsh_plugin_env_gate.py tests/test_mcp_setup.py tests/test_mcp_transport_guard.py tests/test_context_budget.py`、`bash scripts/pre-commit`。

## 配额与引擎

```bash
python3 scripts/quota.py stats              # 配额状态
python3 scripts/search.py --list-engines    # 全量引擎清单（来源 engines/specs/*.yaml）
python3 scripts/search.py --list-engines --routable-only
```

TinyFish 搜索引擎（`tinyfish` / `tinyfish_news` / `tinyfish_paper`）与抓取渲染层（`_tinyfish_fetch`）**原生直连** `api.search/fetch.tinyfish.ai`，认证用 `X-API-Key`（官方标准）。配置：

```bash
export TINYFISH_API_KEY="sk-tinyfish-..."   # 去 agent.tinyfish.ai/api-keys 申请
```

未配置 `TINYFISH_API_KEY` 时，search 引擎不进路由（`env_ready=false`），抓取渲染层自动回退浏览器，不崩、不改变既有抓取行为。

## 子技能与内部模块

| 名称 | 类型 | 位置 | 入口 |
|------|------|------|------|
| local-seek（本机文件搜索） | 独立 Skill | `sub-skills/local-seek/` | `argo seek "查询" --path ~/notes --count`（MCP: `argo_local_search`） |
| argo-wide-research（多轨并行编排） | 独立 Skill | `sub-skills/argo-wide-research/` | 多视角并行取证编排（含来源账本与质量门） |
| local-search（本地零成本聚合） | 内部模块 | `sub-skills/local-search/` | `argo search "查询" --local-first` |
| argo-search（登录态专业搜索） | 主 Skill 子通道 | `sub-skills/argo-search/` | `argo argo-search search "AI 搜索" --runtime auto` |
| js-run（V8 算车道） | 内部模块 | `sub-skills/js-run/` | 无独立入口：fetch 降级链第一级 E 自动触发（`fetch_jsrun.py`），开关 `ARGO_FETCH_JSRUN`（默认开，=0 关闭） |
| local-image（本机图片多模态） | CLI 子命令 | `scripts/local_image.py` | `argo local-image search "查询"`（需 `ARGO_LOCAL_IMAGE=1`） |

细节见 `references/usage.md`（子技能章节）。

## 本地打通（三通道）

- **搜索体验**：`python3 scripts/search.py "查询" --include-local` —— 联网结果尾部并入本机文件命中（file:// 带行号，source=local_files，不参与融合评分）
- **本地分析**：MCP `argo_local_read`（白名单预览，`ARGO_LOCAL_READ_DIRS=~/data,~/notes` 配置；worker 侧在 wide_research 默认工具白名单）；数据计算走工作包 `recompute`（不授权就不执行）
- **插件 wide_research 接入**：`file_inputs`（本地一手数据，登记来源记录 sha256/路径，内容不入账）+ `recompute`（可复算契约，调度器侧受限执行，产出 `recomputed_values`）+ `include_local`（worker 搜索并入本机命中）；检查 `recompute_skipped` / `recompute_conflict` 保持一致核心，本地一手计入一手命中（防 no_source 假阴性）
- **成果复用**：`python3 scripts/research.py --search-archive "主题词" [--archive-since 日期] [--archive-until 日期]` —— 检索历史研究/搜索归档（`数据/argo-search-archive/runs/`），按主题词 + 时间窗列出历史 run 与来源统计；时间窗与主搜索 `--since/--until` 同源（`7d` / `2026-08-01` / `YYYY-MM` / `YYYYMMDD` / epoch 秒），非法值 rc=2 拒绝

## 改完之后怎么验证（都不联网）

| 想确认的事 | 跑什么 | 要多久 |
|---|---|---|
| 路由还选得对 | `python3 scripts/matrix_search_eval.py --offline` | 秒级 |
| 排序质量有没有退步 | `python3 -m pytest tests/test_ranking_golden.py -q` | 秒级 |
| 结果条数与输出体积有没有退步 | `python3 scripts/replay_eval.py --check` | 秒级 |
| 这次改动到底比上次好还是差 | 先 `--save-baseline 旧.json`，改完再 `--compare 旧.json` | 秒级 |
| 全面回归 | `bash scripts/test-full`（4 片并行）或 `python3 -m pytest tests/ -q` | 4 片 130~153s；串行约 7.5 分钟（6574 条，2026-12-19 本机实测 443s，桌面负载 5~10） |

## CI 流水线（与本地门禁同源）

线上跑的和本地跑的是同一批东西，不在 CI 里另写一套判断：

| 作业 | 触发 | 跑什么 | 实测（本机） |
|---|---|---|---|
| `gates` | push/PR | `bash scripts/pre-commit` 七道门（与本地完全一致） | 12s |
| `unit` | push/PR | 全量用例按历史耗时切 4 片（`tests/.test_durations`，取自 CI JUnit 实测） | 重建表前四片 95/131/61/224s；重建后预测约 128/129/136/119s，待下次 CI 运行核实 |
| `smoke` | push/PR | `node --check`、`npm pack --dry-run`、CLI/MCP 入口、状态目录可写 | 2s（runner 上含 npm 约 15s） |
| `extras` | push main / 手动 | 装全 `requirements-optional.txt` 全部可选依赖后再跑一遍（与 unit 同样切 4 片，共用 venv 缓存） | 缓存命中后四片各 ≤3min |
| `nightly:replay` | 每日 | `replay_eval --check`（离线，带下限） | 0s |
| `nightly:drift` | 每日 | 重录 `tests/golden/drift_queries.txt` 并比基线报告 | 8s |
| `nightly:ledger` | 每日 | `argo stats` 的时延/结果率落曲线 | <1s |

`extras` 不进 PR 的原因写在 workflow 注释里：它 9 分钟，一进 PR 就把「2 分钟反馈」
变成「9 分钟反馈」，而可选依赖的漂移是周级别的。

两个踩过的环境坑（第一次真实跑 CI 时踩到，已写进用例）：

- **系统依赖 `ripgrep`**：local-seek 的 5 条用例依赖它，runner 默认没有，
  缺失会退回 grep 并红成「grep 执行失败」。`unit`/`extras` 作业显式装。
- **假域名的 DNS**：`docs.example.com` 这类地址在开发机可能被 ISP 劫持成公网 IP，
  在 CI 上是 NXDOMAIN，SSRF 防护 fail-closed 后整条 fetch 链返回 `blocked`。
  用假域名的用例声明 `allow_fake_hosts` fixture（`tests/conftest.py`），
  只放行可达性，SSRF 自身仍由 `test_tls_spoof.py` 覆盖。

本地复现某一片（与 CI 同参数；先 `pip install -r requirements-dev.txt`）：

```bash
python3 -m pytest --splits 4 --group 2 --durations-path tests/.test_durations --timeout=120
```

本地跑**全量回归**用 `bash scripts/test-full`：同一份 pytest-split，耗时表按平台选，
4 片并行（`ARGO_TEST_SPLITS` 可改），2026-12-19 本机实测 130~153s（桌面负载 5~10）；
串行 `pytest tests/ -q` 约 443s。
分片日志在 `$ARGO_TEST_LOG_DIR` 指定的目录（默认系统临时目录），任一分片失败整体非零。
耗时表不准分片就失衡：按四片同跑的逐条耗时累加，旧表四片 123/152/104/93s，
本机表 117/117/138/101s；把 CI 的 Linux 表直接用在 macOS 上是 187/152/83/50s。
所以用例增删较多后按下面一节重新生成。

`requirements-dev.txt` 里除 pytest 插件外还有三件**测试自身要用**的可选依赖
（`curl_cffi` / `bs4` / `lxml` / `selectolax`）：一批用例用 mock 替换 `curl_cffi.requests`，
补丁目标必须真实存在；HTML 引擎解析链缺 bs4 会让 keep 数归零、红成「解析坏了」。
缺这些件的环境里，相关用例会 skip 并写明原因（`tests/_deps.py`），而不是报 import 错误。

分片耗时表按平台分两张，切片依据不可移植——macOS 实测的表放到 Linux 上，路径相关用例的
相对耗时完全不同（5bd13d8d 记录过 2.1 倍偏斜；2026-12-17 整表在 macOS 上重灌后，CI
`unit` 四片逐条实测 95/131/61/224s，3.67 倍）：

- **`tests/.test_durations`（CI，Ubuntu）**：只从 CI 自己的逐条实测重建，不要在本机串行重灌。
  取最近一次 `ci` 运行的四份 JUnit 产物，交给重建工具；它会按节点 ID 回填、剔除已删用例的
  条目，并打印预测的四片负载：

  ```bash
  gh run download <run-id> -n junit-1 -n junit-2 -n junit-3 -n junit-4 -D <空目录>
  python3 tools/lint/durations_from_junit.py --junit-dir <空目录> --dry-run   # 先看预测
  python3 tools/lint/durations_from_junit.py --junit-dir <空目录>             # 再落盘
  ```

  那次 CI 之后新增的用例不在表里，pytest-split 按平均耗时估，下次重建补齐。
- **`tests/.test_durations.darwin`（macOS 本地）**：`scripts/test-full` 与 `scripts/pre-commit`
  在 macOS 上自动选它，其他平台回落上一张。用例增删较多后在本机串行重灌（约 11 分钟）：

  ```bash
  python3 -m pytest tests -q -p no:cacheprovider --store-durations --durations-path tests/.test_durations.darwin --clean-durations
  ```

`--clean-durations` 会同时删掉本次没有收集到的条目；不带它，被删测试的条目会一直留在表里
（`tests/test_ci_workflows.py` 的 `test_durations_entries_point_to_existing_files` 两张表都查）。

漂移基线（`tests/golden/drift_baseline*.json`）只在**确认变好**时重录，
不要因为某天红了就覆盖——那等于把回归擦掉：

```bash
python3 tools/eval/replay_eval.py --record --out tests/golden/drift_baseline.json \
  --queries "$(cat tests/golden/drift_queries.txt)"
python3 tools/eval/replay_eval.py --data tests/golden/drift_baseline.json \
  --save-baseline tests/golden/drift_baseline_report.json
```

**已知边界**：录制只保留当时真正被调到的引擎；重放是瞬时完成，早停时机与
真跑不同，会去要一个当时没调过的引擎并报「没录到」。所以 nightly 的漂移门
只比结果条数与输出体积，`not_recorded` 当信息项，不当失败。

`tools/eval/replay_eval.py` 的用法：它把真实搜索里每个引擎返回的内容录在
`tests/golden/pipeline_golden.json`，之后不上网也能重跑整条流程。

```bash
python3 tools/eval/replay_eval.py                     # 重跑，看每条的结果条数与输出体积
python3 tools/eval/replay_eval.py --save-baseline 旧.json   # 改动前先存一份基准
python3 tools/eval/replay_eval.py --compare 旧.json   # 改动后列出差异：多了什么、少了什么、位次怎么动
python3 tools/eval/replay_eval.py --case <id>         # 看某一条的明细
python3 tools/eval/replay_eval.py --record            # 只有它需要联网：重新录一批真实返回
```

**切记**：录下来的引擎返回只属于录制那一天。重跑保证的是「我们的处理逻辑没有退步」，
不是「现在网上就是这个样子」——网页结构会变、配额会变、不同地区的可达性也不同。
外部环境的变化要靠 `--record` 重新录一次，不要用重跑的结果下结论。

## 工程纪律（唯一来源）

- **代码来源** = 本仓库；**引擎声明来源** = `engines/specs/*.yaml`（每引擎一文件，唯一声明源；2026-11-09 迁移后 config.yaml 不再放引擎声明）；注册表由 `scripts/sync_backends.py` 派生到 `backends/*`（含 `env_passthrough.txt`：`mcp_launch.sh` 的密钥透传名单，引擎声明了 `required_env` 或 `{KEY}` 占位符即自动进名单，不再手改启动器；非引擎通道的变量登记在 `sync_backends.EXTRA_PASSTHROUGH`）
- **提交门禁**：`scripts/install.sh` 把 `hooks/pre-commit` 装成调度器——原有 hook 改名 `pre-commit.user` 先跑，再直接执行仓内 `scripts/pre-commit`（不拷贝，始终是当前版本）。旧版「往既有 hook 末尾追一行」在既有 hook 以 `exit 0` 结尾时永远跑不到，重跑一次 install.sh 即迁移
- **宿主入口** 用 `scripts/link_source.py` symlink 指回来源（目标来自 `--to` / `ARGO_LINK_TARGETS` / 本机 `installs.local.yaml`）；禁止 rsync/多副本；禁止在产品代码写死主机 skill 路径
- **新增搜索源**：只改 `engines/specs/<name>.yaml`（必要时 `scripts/engines.py` 注册 builder）→ `python3 scripts/sync_backends.py && python3 scripts/sync_backends.py --check` → 回归 `python3 -m pytest tests/ -q`
- **提交信息**：高风险提交（新增引擎、改路由、改状态词表、动发版或依赖链）必须在提交信息里写「跑了 / 在 commit / 未跑」三段，口径与示例见 `docs/COMMIT_STANDARD.md`，机械检查是 `tools/lint/check_commit_report.py`。`未跑: 无` 合法，整段省略不合法
- **坏例复发**：`scripts/badcase_ledger.py stats` / `overview` / `check` 读之前自动入账（2026-12-02 起，不必再手动 `ingest`；调度跳过不算坏例）。`check --since <窗口>` 是发布门，两条独立判定：**量门**只数 `CODE_DEFECT_ROOT_CAUSES`（路由/解析/认证/拦截/上游改版/恢复链/引擎准入），**复发门**在同一窗口内判「同一代码缺陷根因跨 3 天」；源端噪音（network / quota / rate_limited / unattributed）与 breaker 快照分开报在 `noise_badcases` / `breaker_snapshots` 里——它们修不出测试或 lint，逐引擎处置走 `propose` 的降级建议。词表见 `scripts/badcase_causes.py`，导出清单用 `lessons` 子命令
- **Agent 路由**：仓库根 `AGENTS.md` 是 agent 动手前的路由表，只写路由不写规则；新增 `references/` 文档或新增「不可回退的决定」时同一次改动更新它
