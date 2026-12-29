---
name: argo-wide-research
version: 2.30.3
description: 多轨并行深度研究与取证编排，含行业研究、赛道与产业链的 MECE 四轨预设。需要多视角对比、跨语言覆盖、引用来源账本、可核验综合报告时使用；产出带质量门的取证报告，结论按证据封顶。适用于 wide research、多轨研究、行业研究、投研、行研、赛道与产业链研究、事实核查、争议核证。单代理取证用 argo research，日常一问用 argo search。
---

# Argo Wide Research — 多轨编排取证

将复杂问题拆为互补轨道并行取证，汇总成带来源账本、未决区与质量门的综合报告。

## 通道分工

- 日常一问 → `argo search`
- 单代理取证 → `argo research`（扩词或工作包 → dossier）
- 多视角、跨语言、需引用账本 → 本技能（多轨编排）

## 五条核心护栏

1. **摸底定轨**：已命中确定性预设（`--preset industry|tech|academic|general`，含 `--write-html`）时直接拆轨，无需先跑前置 `argo search`；仅对无预设陌生题先 `argo search` 定边界再拆轨（依赖写 `depends_on`，细则见 `references/domain-industry.md`、`references/research-protocol.md`）。
2. **选对管道**：DSH 调 `wide_research`（`agent` 或零延迟 `fast`）；其余宿主用 `argo wide-research run` / MCP `argo_research(mode=wide)` 一步并行取证，或 `wide_research.py stage/merge`，禁套娃。
3. **一手核验与预算折返**：每轨优先一手来源，SERP 跳转链（`baidu/s`、`sogou/link`）须解析正文再入账，仅 `http(s)` URL 进账本。单轨逼近步数或时间预算时立即交回已核验部分结果与 `gaps`，禁止空转重试。
4. **门禁封顶与未决显式化**：收齐轨道后由门禁自动封顶结论强度（无来源或全轨失败 → `low`；存在警告、单源孤证、同稿转载或未解矛盾 → `medium`；不同独立出处交叉印证且无警告 → `high`）。`merge` 默认做来源独立性审计（明细落 `source-independence.json`）；定稿前用 `wide_research.py merge --cite-bind` 做确定性引用与数字/引号锚点核验（规则与 DSH 共用 `cite-rules.json`，详见 `references/research-protocol.md`）。所有冲突与缺失数据必须写入 `## Unresolved`，禁止强行弥合。
   - 相关性门禁：来源按问题算 BM25F 分 + 实体锚点（`ARGO_WIDE_RELEVANCE_MIN` 默认 0.35）；离题标 `off_topic`，半数离题 → `low_relevance_sources` 警告，全离题 → `no_relevant_sources` 失败。
   - 同质化：轨道来源平均 Jaccard ≥ `ARGO_WIDE_HOMOGENEITY_MAX`（默认 0.60）→ 短查询（主实体+轨道关键词）差异化重跑取并集，`track_homogenization` 记前后值。
   - 离题补漏：整轨离题写 `gaps`，`plan_followup` 短查询补一轮（`followupTracks`）。
5. **指针式交付**：顶部 `Executive summary` 限 2 句总纲加 `conclusion_cap`。报告落盘后优先指针回传（`wide_research.py merge --write-report --pointer-only` 或 DSH 默认 `delivery_mode=pointer`），主对话只输出文件路径、总纲与关键未决项，避免长报告挤占上下文。

## Worker 返回结构（逐轨收齐）

```
trackId / summary / findings[] / sources[{title,url,source_type,claim,excerpt,confidence,limitations}] / disagreements[] / gaps[]
```

综合报告按主题组织，结构固定：`Executive summary`（2 句 + cap）→ 主题正文（`[S1]` 行内引用）→ `Unresolved`（冲突与未答问题）→ `Evidence ledger` → `Execution warnings`。

需要为定稿研报配图并交付图文离线 HTML 时，按需读 `references/research-visuals.md`（`--write-html` 自动将 `visuals/` 相对路径图片 base64 内联至单文件 `report.html`）。
