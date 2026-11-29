# Argo v2.20.0

<!-- release-todo -->
<!-- 发布前：以 `git log v2.19.0..HEAD --oneline` 逐条核对补入截止发版的后续提交，删除上方 release-todo 标记，再跑 `python3 scripts/release.py check` 与 `sync`。
结构说明：本文件是 CHANGELOG 与五语 README「最近更新」段的单源——sync 提取规则为：五语标题 = Highlights 首条 bullet 前 80 字符（四份非中文 README 均用英文摘要）；中文标题 = 「**定位**」行前 80 字符（须为完整句）；CHANGELOG 关键变更 = 「这次更新有什么」前 6 条顶级 bullet。改结构前先跑 release_audit._extract_notes_summary 验证提取效果。 -->

## Highlights (English / TL;DR)

- **Reliability over expansion: zero new sources, honest reporting end to end** — availability and recovery, quota economics, privacy hardening; truncation, failures, and empty results are now reported as such, never silently degraded.
- **What's New**:
  - **Reliability-First Release — Zero New Sources**: For the first time since v2.16, no new data sources were added. The focus shifted from capability expansion (new sources, new flags, new UI, measured in relative gains) to underlying availability and reliability: a real-world search that took **32.7 s and returned 0 results** now completes in **0.6 s with 5 results**, because engines that just failed deterministically are skipped instead of retried verbatim; circuit-broken engines recover automatically via a daily-capped probing ladder instead of staying stuck for days (engines stuck for up to 19 days were observed before this fix).
  - **Honest Reporting Across the Pipeline**: Document-page extraction no longer silently drops more than half the article while claiming `truncated:false` (coverage on document-heavy pages improved **×1.25–×2.96** across 23 real pages, none got worse); failed sub-queries in deep research are no longer misreported as "no results"; anti-bot empty shells are no longer disguised as "no results".
- **Key Improvements**:
  - **Search availability & auto-recovery**: recovery plans skip deterministically failed engines; broken engines recover through a daily-capped probing ladder (5 min → 15 min → 1 h → 6 h → daily) with no more hour-long recovery blind spots; fallback candidates are ranked dynamically by quota and recent health.
  - **Quota economics**: balance-exhausted engines back off progressively (hourly doubling capped at daily, auto-resume after recharge, immediate retry on key rotation); paid sources without keys fail closed instead of occupying attempts; per-key backoff isolation.
  - **Privacy hardening**: search usage logs upgraded from query-only redaction to full-record redaction (upstream error echoes no longer leak credentials to disk); on-disk failure attributions redacted; cross-platform secret-file reliability (UTF-8 BOM from Windows Notepad no longer silently kills the first key); local search hard-blocks sensitive files (keys/certificates) even with dotfile scanning enabled.
  - **Deep-research orchestration**: quorum straggler cutoff (slow sources no longer drag the whole run); pointer-first delivery with smaller payloads; an explicit Unresolved section (missing dimensions are stated, not disguised); stall detection fixed so re-renders no longer falsely report stalls.
  - **Community**: external PR #59 adopted with a same-type sweep (failed sub-queries vs genuinely empty results); release notes now mechanically enforce contributor credits (thanks @antonio-amore-akiki and @OMSociety); 5-language READMEs gained an Agent-friendly quick-start block.
- **Breaking Changes**: None. `--agent`, `--json`, `--yaml`, `--envelope`, MCP tools, and existing sub-skill contracts remain backward-compatible.

---

# Argo v2.20.0 发布说明（中文）

**版本**：2.20.0
**定位**：本版零新增数据源，重心从能力扩张转向底层的可用性与可靠性，并确立「如实上报」原则——截断、失败、空结果必须如实标注，不再静默降级。

---

## 这次更新有什么（通俗版）

- **搜索稳定可用**：必败引擎自动跳过，同口径实测 **32.7 秒 / 0 条结果 → 0.6 秒 / 5 条结果**；熔断引擎按每日封顶的阶梯自动恢复，不再有整小时级的恢复盲区（修复前实测有引擎卡死 19 天）。
- **配额更经济**：余额耗尽逐级退避（24 小时封顶），充值后自动恢复、换新 Key 立即生效；付费源无 Key 不再占用候选轮次。
- **隐私进一步收紧**：搜索用量日志由「只脱敏查询词」升级为「全记录脱敏」；密钥文件跨平台可靠读取（Windows 记事本 BOM 不再吞首键）；本地检索硬拦截密钥与证书类文件。
- **深度研报更快更诚实**：掉队源达到法定多数后截断，不再拖垮整体；交付更小；新增显式 Unresolved 章节，拿不到的维度明说；停滞误报修正。
- **正文提取完整性**：官方文档、PEP、教程类页面的开头小节与短节不再被当噪音丢弃（重点页实测提取量 **×1.25–×2.96**，全部对照页无一变少）；超 2000 字长文自动归档、断点续取。
- **如实上报与社区**：失败子查询与真无结果区分并透传脱敏错误（外部 PR #59）；发布说明新增外部贡献致谢门禁（感谢 @antonio-amore-akiki、@OMSociety）；五语 README 顶部新增面向 Agent 的多环境速览块。

### 1. 搜索稳定可用，不再白等
- **必败引擎收口**：此前刚确定失败的引擎会被原样重试，现在恢复计划自动跳过它们，直接落到健康源。
- **熔断引擎自动恢复**：故障引擎按「5 分钟 → 15 分钟 → 1 小时 → 6 小时 → 每日」的节奏自动轻探测恢复。
- **兜底更聪明**：恢复与兜底候选按配额余量与近期健康度动态排序，优先落到真正可用的源。

### 2. 配额更经济，充值后无需手动干预
- **余额耗尽逐级退避**：1 小时 → 2 小时 → … → 24 小时封顶，到期自动重试一次；充值后到期自动恢复，更换新 Key 立即按新档重试，也可以用既有命令手动重置。
- **付费门收紧**：付费源在未配置 Key 时不再进入候选，避免白白占用搜索轮次。

### 3. 隐私与密钥进一步收紧
- **用量日志全记录脱敏**：上游报错回显的凭据不再明文落盘；熔断归因记录同步脱敏。
- **密钥文件跨平台可靠**：Windows 记事本保存的 env 文件（自带 BOM）不再导致首个密钥静默失效；同名密钥双处配置时取值口径统一。
- **本地检索敏感文件硬拦截**：密钥、证书类文件不入本地索引，开启隐藏文件扫描也不会收录。

### 4. 深度研报更快、更诚实
- **掉队源截断**：达到法定多数的子任务完成后不再被个别慢源拖住整体时限。
- **指针优先交付**：研报正文以指针优先、载荷更小；新增显式 Unresolved 章节——拿不到的维度明说，不伪装完整。
- **停滞检测修正**：重渲染不再误报停滞，合法停滞如实保留。

### 5. 正文提取完整性
- **文档类页面正文补全**：文档页开头小节与短节不再被当噪音丢弃，重点对照页提取量 ×1.25–×2.96，全部 23 个对照页无一变少。
- **长文断点续取**：超过 2000 字的文章自动归档，后续请求从归档偏移续取，不再重复截断。

### 6. 检索质量与社区
- **桥接多跳检索**：新增零依赖的桥接多跳与本地索引多跳，提升跨概念命中。
- **社区协作**：采纳外部 PR #59 并做同型收口；发布说明新增外部贡献致谢门禁，防止采纳外部贡献后遗漏致谢。

## 验证

- `scripts/pre-commit`（91 项 Python 门禁 4 片并行 + 314 引擎派生件一致性 + DSH 插件 157 项 Node 测试与 TS 静态检查）全部通过；全量 pytest 0 红。
- 关键改进均带「旧实现回退红验」（在旧实现下新回归测试确实失败）：熔断恢复用隔离状态目录做修复前后对照；正文提取用 23 个真实页面做修复前后对照。

## 兼容性

- 无破坏性变更。`--agent`、`--json`、`--yaml`、`--envelope`、MCP 工具及既有子技能接口保持完全向后兼容。
- 无新增必配开关；故障引擎的自动恢复更快（此前最长 1 小时的恢复盲区由每日封顶的阶梯探测取代）。

## 社区广播模板（Broadcast Snippets）

**X / Twitter (280 chars)**:
Argo v2.20.0 is out!
- Reliability-first: zero new sources — a 32.7s / 0-result search now returns 5 results in 0.6s
- Broken engines auto-recover via a daily-capped probing ladder
- Honest reporting: no more silent truncation or fake "no results"
`npx skills add taxueseek/argo`

**开发者群广播**:
Argo v2.20.0 发布了：本版零新增源，重心从能力扩张转向可用性与如实上报——必败引擎自动跳过（同口径实测 32.7 秒 0 结果 → 0.6 秒 5 结果），熔断引擎按每日封顶的阶梯自动恢复（修复前实测最长卡死 19 天）；正文提取不再静默丢一半；用量日志升级全记录脱敏；深度研报新增显式 Unresolved 章节；感谢外部贡献者 @antonio-amore-akiki 与 @OMSociety。
