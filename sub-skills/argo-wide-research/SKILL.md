---
name: argo-wide-research
version: 2.22.0
description: 多轨并行深度研究与取证编排，含行业研究、赛道与产业链的 MECE 四轨预设。需要多视角对比、跨语言覆盖、引用来源账本、可核验综合报告时使用；产出带质量门的取证报告，结论按证据封顶。适用于 wide research、多轨研究、行业研究、投研、行研、赛道与产业链研究、事实核查、争议核证。单代理取证用 argo research，日常一问用 argo search。
---

# Argo Wide Research — 多轨编排取证

将复杂问题拆为互补轨道并行取证，汇总成带来源账本、未决区与质量门的综合报告。

## 通道分工

- 日常一问 → `argo search`
- 单代理取证 → `argo research`（扩词或工作包 → dossier）
- 多视角、跨语言、需引用账本 → 本技能（多轨编排）

## 五条核心护栏

1. **摸底定轨**：陌生题先 `argo search` 定边界再拆轨（依赖写 `depends_on`）。预设 `--preset industry|tech|academic|general` 与 `--write-html`（见 `references/domain-industry.md`、`references/research-protocol.md`）。
2. **选对管道**：DSH 调 `wide_research`（`agent` 或零延迟 `fast`）；其余宿主用 `argo wide-research run` / MCP `argo_research(mode=wide)` 一步并行取证，或 `wide_research.py stage/merge`，禁套娃。
3. **一手核验与预算折返**：每轨优先一手来源，SERP 跳转链（`baidu/s`、`sogou/link`）须解析正文再入账，仅 `http(s)` URL 进账本。单轨逼近步数或时间预算时立即交回已核验部分结果与 `gaps`，禁止空转重试。
4. **门禁封顶与未决显式化**：收齐轨道后由门禁自动封顶结论强度（无来源或全轨失败 → `low`；存在警告、单源孤证或未解矛盾 → `medium`；不同独立出处交叉印证且无警告 → `high`）。`merge` 默认审计来源独立性，同稿转载只算一个出处，去空白后逐字相同且不少于 8 字的短正文也算同一出处，单源与虚假共识都降 `medium`，明细落 `source-independence.json`。定稿前对带综合正文的报告加 `wide_research.py merge --cite-bind`，逐句核验每一个引用标记（`[S1]`、`[S1, S2]`、`(S1)`、`（S1）`、`【S1，S2】` 等括号组与范围 `[S1-S3]` 都按账本核验；纯数字方括号 `[1]`、`[^1]` 等无法映射账本键的写法记待复核，不静默跳过），数字与引号锚点对照该句已解析来源的并集（正负号与 %、亿、万、千、倍及 million/billion/bn/mn 等量级词属于数字串，千分位逗号与 percent/pct 按排版归一）；正文硬失败降 `low` 并非零退出，caveat 与未决项里的硬失败同样计入，无锚点叙述句只提示复核，附录里的纯叙述引用不单独降档。所有冲突与缺失数据必须写入 `## Unresolved`，禁止强行弥合。DSH 宿主的 `wide_research` 工具与 Python 共用同一份 `cite-rules.json` 规则核正文、摘要、caveat 与未决项：悬空标记、数字或引号对不上即 `low`，零标记或不支持的写法降 `medium`，单源或逐字相同的多条来源降 `medium`（字符 3-gram 模糊转载聚类仍仅在 Python `merge` 执行）。
5. **指针式交付**：顶部 `Executive summary` 限 2 句总纲加 `conclusion_cap`。报告落盘后优先指针回传（`wide_research.py merge --write-report --pointer-only` 或 DSH 默认 `delivery_mode=pointer`），主对话只输出文件路径、总纲与关键未决项，避免长报告挤占上下文。

## Worker 返回结构（逐轨收齐）

```
trackId / summary / findings[] / sources[{title,url,source_type,claim,excerpt,confidence,limitations}] / disagreements[] / gaps[]
```

综合报告按主题组织，结构固定：`Executive summary`（2 句 + cap）→ 主题正文（`[S1]` 行内引用）→ `Unresolved`（冲突与未答问题）→ `Evidence ledger` → `Execution warnings`。
