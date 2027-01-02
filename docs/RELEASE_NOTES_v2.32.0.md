# Argo v2.32.0

## English

- **What's New**:
  - **Conditional revalidation (`ETag` / `Last-Modified` → `304`) & watch incremental summaries**: `argo fetch` and `argo watch` now store HTTP validators and issue conditional GET requests so unchanged pages reuse cached content on `304` and refresh validators without full re-downloads; `watch check` outputs a compact `summary` block (including `quiet`, `changed_urls`, `revalidated`) and `--only-changed`, and all `fetch` outputs include `token_estimate` for context budgeting.
  - **Author-level bibliography indexing (`argo author`)**: new CLI command that lists candidate author IDs by name without merging homonyms, then collects deduplicated bibliographies by explicit ORCID or Semantic Scholar ID across ORCID, Semantic Scholar, OpenAlex and arXiv (with `.pdf` ID normalization and scan caps).
  - **CliffordNet multi-track interaction & role-based research teams**: wide research introduces shifted geometric product analysis (`coherence` / `wedge_norm` / `wedge_torque`), caliber-aware numeric/polarity tension reconciliation, and role-based subagent tracks across both CLI and DSH plugin.
  - **Shift-left query operators**: full `filetype:` / `ext:`, `intitle:`, `inurl:`, `lang:`, `country:`, `after:` / `before:` and `-term` support with native pushdown to capable engines, unified OR-chain folding, honest `operators` echo, and automatic scope inheritance into deep/wide research sub-queries.
  - **Shopping decision & entity verification routing**: MECE shopping review routing with 7 query protocols and templates, China market price-history completion (measured 28/40 → 40/40), and e-commerce store/brand authorization verification routed to `company_search`.
  - **Monid sub-skill & compact context budget**: adds the `monid` sub-skill aligned to v2.32.0 and tightens `AGENTS.md` / `SKILL.md` context footprint.
- **Key Improvements**:
  - **Citation binding & research quality**: citation binding is enabled by default across all presets with verbatim-match auto-pass, numeric-safe slicing, symmetric range-endpoint checking, accurate `unparsed` denominator accounting, and first-hand source shift-left for industry tracks.
  - **Recruitment search pushdown & policy enforcement**: overseas and domestic job queries push employer domain, region and body constraints upstream; lowercase multi-word city intents (`new york`, `hong kong`) are recognized reliably; `ARGO_NO_CACHE=1` and `ARGO_EFFECT_DENY=paid` (including `monid`) are strictly enforced.
  - **Alternating-repair consolidation**: unified cache/echo contracts across `fetch`, `watch`, `search`, `recovery`, `job_bridge`, `wide_research` and `clifford_interaction`, removed redundant patches/dead code, and fixed Cordis `apply()` return value in the DSH plugin (#103) plus CJK/script tokenization and `gov_policy` date window edge cases (#100/#101).
  - **Deterministic fast gates**: isolated offline DNS checks in unit tests and streamlined pre-commit / CI parallel execution.
- **Breaking Changes**: None. Existing defaults, CLI commands and MCP contracts remain backward compatible.
- **Acknowledgments**: Thanks to `@minzorty` for issue feedback and regression reports (#100, #101, #103).

---

## 中文

**版本**：2.32.0
**定位**：抓取条件再验证与 `watch` 增量摘要、作者级文献索引 `argo author`、CliffordNet 几何代数多轨角色团队、操作符全链路左移收口、购物决策与主体核验路由升级，以及跨模块交替修复统一收口。

### 这次更新有什么

- **抓取条件再验证（304）与 `watch` 增量摘要**：`argo fetch` 与 `argo watch` 记录 `ETag` / `Last-Modified` 校验头，源站未变时通过条件 GET 拿 `304` 续期复用正文并同步刷新校验头；`watch check` 新增面向宿主的紧凑 `summary` 摘要与 `--only-changed` 过滤，全部 `fetch` 交付统一附 `token_estimate` 便于上下文预算管理。
- **作者级文献索引（`argo author`）**：按姓名仅列候选作者避免同名误并，按显式 ORCID 或 Semantic Scholar 编号跨 ORCID、Semantic Scholar、OpenAlex 与 arXiv 归集三键去重书目，支持 arXiv `.pdf` 编号归一化与分页扫描上限保护。
- **CliffordNet 几何代数多轨与角色化研究团队**：广泛研究引入稀疏移位几何积分析、口径级数值与极性张力消解及角色化子智能体编排，Python 与 DSH 插件双端对齐并排除核验/补漏轨自激冲突。
- **操作符全链路左移收口**：补齐 `filetype:` / `intitle:` / `inurl:` / `lang:` / `country:` / `after:` / `before:` 与 `-term` 原生下推与结果回显，统一 OR 链折叠与作用域继承（覆盖类与交集类分离），深度与广泛研究在入口解析操作符并透传给所有子查询。
- **购物决策、比价与主体核验**：购物口碑与比价问法按 MECE 收口并新增协议与模板，价格历史/比价意图在最左入口补全中国行情口径（实测 28/40 → 40/40）；电商店铺与品牌授权核验收口至 `company_search`。
- **研究引用绑定、招聘约束与交替修复收口**：引用绑定默认全预设开启，支持逐字命中判通过、安全截断数字、对称拦截区间端点并将未解析引用计入分母；海内外招聘查询把雇主域与地区约束左移至上游，修复小写多词城市漏判、`ARGO_NO_CACHE=1` 绕过与 `monid` 付费策略门禁；修复 DSH 插件 Cordis `apply()` 返回值问题（#103）与全书写系统词元/点分日期时间窗（#100/#101）；精简 `AGENTS.md` / `SKILL.md` 常驻上下文并纳入 `monid` 子技能。

### 验证

- `bash scripts/pre-commit` 快门禁（203 个文件 8 片并行 + L2 变更感知 41 个文件 610 条用例 + DSH 插件 Node 测试）全绿；
- 离线评测 `matrix_search_eval.py --offline` 228 PASS / 0 FAIL / 1 WARN，`replay_eval.py --check` 6/6，`scope_bench.py` 11/11（`scope_coverage=1.0`，`bare_operator_queries=0`）；
- `release.py check` 覆盖版本一致性、发布说明结构、目录计数与脱敏红线。

### 兼容性

- 无破坏性变更；既有默认开关、CLI 命令与 MCP 契约保持向后兼容。新增开关 `ARGO_WATCH_REVALIDATE`（默认开启，设为 `0` 回退整页重抓）与新子命令 `argo author`。

### 致谢

- 感谢 `@minzorty` 提供问题反馈与复现线索（#100、#101、#103）。
