# 发版操作（scripts/release.py）

一条链：改号 → 校验 → 提交打标签 → 发 npm → 轮询核验。内容段落要人写，脚本负责卡口。

## 三步

```bash
# 1. 改号：要求工作区干净、在 main、目标版本大于当前、标签不存在
python3 scripts/release.py bump 2.10.1

# 2. 填内容（脚本会列出缺哪几块，`check` 全绿前不让发）
#    - bump 会从上一公开 tag 至今的 git log 自动生成归类草稿进 RELEASE_NOTES 骨架
#    - 填好 docs/RELEASE_NOTES_v<ver>.md（去掉 <!-- release-todo -->）后，可用单源派生补齐：
python3 scripts/release.py sync

# 3. 校验并发布（支持 --json 输出覆盖度与红线审计报告）
python3 scripts/release.py check --json
python3 scripts/release.py publish <新版本号> --yes

# 4. npm 传播完成后同步 Official MCP Registry（io.github.taxueseek/argo）
mcp-publisher validate && mcp-publisher publish
# 若提示 401 token expired，先执行一次交互登录：mcp-publisher login github
```

`bump --dry-run` 只打印将改的每一处，不落盘。`publish --dry-run` 只打印将要执行的步骤。

## 脚本管什么，不管什么

管（确定性）：

- 8 处机器声明：pyproject / package.json / dsh 插件包 / server.json（顶层 + packages）/ `__version__` / SKILL.md / `ARGO_MCP_VERSION`
- 五语 README 徽标、安装段「当前版本」散文、能力段标题
- 其余版本面：`uv.lock` 可编辑包版本、子技能 `SKILL.md` 版本与标题、`references/usage.md` / `references/architecture.md` 标题
- package.json 的 files 白名单补新发布说明；缺发布说明时生成带 `<!-- release-todo -->` 的骨架
- `check`：release_check（结构）+ 内容清单 + `gen_engine_catalog.py --check`（目录计数）+ `gen_readme_art.py --check`（对外证据图）
- `publish`：全量 pytest → commit → push main → 等该 commit 的 `ci` workflow 全绿 → tag → push tag → npm 发双包 → 轮询 registry 与 GitHub Release
- 手工推 tag 兜底：`release.yml` 在 `push` 触发时对 tag 指向 commit 强制校验「在 `origin/main` 上且最新一次 `ci` run 全绿」（`scripts/release.py ci-gate`），CI 红或未跑完不发 Release、不发 npm（`workflow_dispatch` 人工补发历史 tag 不拦）

不管（要判断）：

- 发布说明正文、五语「最近更新」、能力段新段落、发布记录表行——这些要写和翻，脚本只检查在不在
- `assets/readme/hero.svg`（生成器读取 package.json；改号后跑 `python3 tools/lint/gen_readme_art.py`，`check` 会拦住未刷新）
- `packages/dsh-plugin/README.md` 的版本兼容对照表（新增版本行由人补充）

## 安装文档与版本一致性

- 所有发行路径必须同源：Skill 目录、`install.sh` / git clone、npm `argo-search`、wheel/sdist 与 DSH 插件引用的根包都从同一版本发布。`argo-rank` 随根包分发，不单独发版，用户不需要另行执行 `pip install argo-rank`。
- Skill 安装（`npx skills add taxueseek/argo`）只复制 Skill 文件，不代替 CLI 与运行环境安装；DSH 插件默认通过 `npx -y github:taxueseek/argo` 拉起根包，发布插件时必须同步 GitHub `main` 或修改入口。
- 改号后按顺序运行 `python3 scripts/release.py sync`（从发布说明派生 CHANGELOG 与五语 README）、`python3 tools/lint/gen_readme_art.py`（刷新 hero 版本），再执行 `python3 scripts/release.py check`；发版说明中的安装边界、默认开关与 `argo-rank` 分发方式必须与 `README.md`、`AGENT_INSTALL_GUIDE.md`、`packages/dsh-plugin/README.md` 保持一致。

## Release 资产（scripts/build_release_assets.sh）

资产清单是 **wheel + sdist 两件套**，每项配一个独立 `.sha256`：

```
argo_search-<ver>-py3-none-any.whl      装好的包，pip / uvx 用
argo_search-<ver>.tar.gz                sdist，无 wheel 的平台或源码构建用
argo_search-<ver>-py3-none-any.whl.sha256
argo_search-<ver>.tar.gz.sha256
```

**为什么 wheel/sdist 内置 argo-rank**：`packages/argo-rank` 是排序、选源与
核验算子的单真源，主链路通过 `_argo_rank_bridge.py` 按相对路径导入。wheel 与
sdist 必须把 `packages/argo-rank/src`（连同 MPL-2.0 的 LICENSE 与 NOTICE）放进
运行树，安装后即可直接使用，不要求用户另行安装 `argo-rank`；npm 侧由
`package.json` 的 `files` 白名单携带同一组文件。

**为什么没有运行时源码包**：GitHub 每个 Release 页面自动生成 Source code
(tar.gz) 与 (zip)，那是完整仓库快照，「要源码」的需求已被平台覆盖。同类项目
（psf/requests、pandas、astral-sh/uv）的 Release 资产都是 wheel + sdist 两件
套，没有一个手动传运行时源码包。曾存在一个 `argo-v<ver>.tar.gz`（运行时子集，
不含 tests），2026-11-10 删除——它服务的需求没有安装路径能触达。

**为什么 sdist 不含 tests/**：sdist 服务「从源码构建」，tests/ 解包后约 4 MB、
占 sdist 三分之一；想跑测试的人用 `git clone`（能拿到完整仓库、测试依赖与
CI 配置）。`MANIFEST.in` 里 `recursive-exclude tests *` 负责排除。

**为什么逐资产一个 .sha256 而不是合并清单**：合并清单（`SHA256SUMS.txt`）是
单点——它损坏则所有校验都不可用；且校验时必须先下清单再逐项对。独立文件可以
边下边校，一个损坏不影响其余。格式照 astral-sh/uv：`<sha256>  <filename>`。

以上契约由 `tests/test_release_assets_contract.py` 机械锁住。

## 已知环境事实

- **npm 由本地脚本发**：CI 的 release 工作流里 npm 步骤因无 `NPM_TOKEN` 会跳过，GitHub Release 与资产照常。要改回 CI 发，配 `NPM_TOKEN` 即可。
- **npm CDN 传播 3-4 分钟**：`publish` 里已做轮询（默认 300s，`--wait` 可调），期间查不到新版本是正常现象，**不要重发**。
- **Official MCP Registry 双向校验**：`mcp-publisher publish` 会在服务端拉取 npm 上对应版本的 `argo-search` 包，校验其 `package.json` 必须包含 `"mcpName": "io.github.taxueseek/argo"` 且与 `server.json` 版本一致。因此必须等 npm 发包并传播可见后再执行 `mcp-publisher publish`。
- **`mcpName` 只能随新版本上 npm**（2026-11-30 实测）：npm 上已发布的 `argo-search@2.20.0` **没有** `mcpName` 字段（`npm view argo-search@2.20.0 mcpName` 为空）。本地给 2.20.0 补字段不会改变已发布包，直接 `mcp-publisher publish` 会因服务端拉到的旧包缺字段而失败。正确顺序是：先发一个带 `mcpName` 的新版本（如 2.20.1），等 CDN 传播完成，再 `mcp-publisher publish`；`server.json` 的 `version` 与 `packages[].version` 同步到该版本。
- **解释器**：用 `python3.14` 跑（3.15 没有 pytest 与 PyYAML）。脚本检测到缺 PyYAML 会提示。
- **build 模块**：`build_release_assets.sh` 打 wheel/sdist 需要 `.venv` 里有
  `build`（CI 的 release 工作流会 `uv pip install build`）。缺失时脚本会走
  setuptools 分支，可能打不出 wheel——本机要手跑一次构建时先装。

## 发到一半失败怎么办

- `bump` 中途失败：rules 的每处替换都先校验出现次数，失败即停；已改的文件可用 `git checkout -- <路径>` 回退（树是干净的，好回滚）。
- `check` 不过：按提示补内容，别绕过。
- `publish` 在 npm 之前失败：重跑同一条命令即可（已提交的会跳过 commit，已存在的 tag 会复用）。
- `publish` 在 npm 阶段失败：registry 已有该版本的包会自动跳过；单包失败时重跑只补没发出去的那个。

## 双语发布说明规范

GitHub Release 面向全球开发者，后续每次发版须遵循以下双语结构规范：

### 1. `docs/RELEASE_NOTES_v*.md` 结构规范

每个版本的发布说明直接作为 GitHub Release 的正文，只保留**英文版**与**中文版**两个核心分区（不附带内部社区广播模板）：

1. **英文版（`## English`）**
   - 供海外开发者与社区快速获知更新内容
   - 包含关键要点（What's New、Key Improvements、Breaking Changes）
2. **中文版（`## 中文`）**
   - 包含版本定位、更新内容（面向用户的实测收益）、验证说明与兼容性

### 2. 骨架自动生成

`python3 scripts/release.py bump <version>` 已自动集成该双语模板骨架。改号后只需填入英文版与中文版内容，去掉 `<!-- release-todo -->` 即可通过预检。

### 3. 发布说明写作与细节脱敏硬规范（避免遗漏与过度泄密）

每次编写 `docs/RELEASE_NOTES_v*.md`、`docs/CHANGELOG.md` 与五语 README 更新段时，必须执行以下三步：

1. **全量盘点不遗漏**：以 `git log <上一公开tag>..HEAD --oneline` 为唯一基线逐条核对自上一版以来的所有已落地、已验证改进（覆盖本地搜索、公网搜索、CLI 交互、插件与跨平台稳定性），确保对外完整呈现改进全貌，且只写已落地已验证项。
   致谢署名同理逐条核：`git log` 里出现的每个 Issue/PR 编号都要回远端确认作者登录名（`gh issue|pr view <n> --json author`），正文致谢必须写 `@登录名` 本人，只写条目号不算致谢。合入主线的提交作者是维护者本人，本地扫描查不到远端作者——此门槛已由 `release.py check` 的致谢门禁机械拦截（本地贡献者 + 远端反查双路），红了先补署名，不要绕过。
2. **只讲效果与实测收益，不泄露内部实现细节**：
   - **必须写清**：解决了什么用户痛点、新增了哪些命令/开关、默认关闭功能的开启方式（如环境变量或可选依赖）、直观的「以前 vs 现在」对比与实测收益（如体积降幅、耗时变化、调用轮次减少、准确率提升）。
   - **禁止泄露**：内部脚本/私有函数命名、核心排序算法的数学公式与权重常数、索引表结构与列名、AST 规则匹配细节等仅供内部维护的技术实现。
3. **本地路径脱敏**：发布前核验文案中不包含本机绝对路径或个人用户名。

