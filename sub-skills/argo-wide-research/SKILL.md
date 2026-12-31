---
name: argo-wide-research
version: 2.31.0
description: 多轨并行深度研究与取证编排，含行业研究、赛道与产业链 MECE 四轨预设及 Clifford 几何交互协同。适用于 wide research、多轨研究、行业/投研/产业链研究、事实核查与争议核证；产出带质量门的取证报告，结论按证据封顶。不适用：日常一问（用 argo search）、单轨深挖（用 argo research）。
---

# Argo Wide Research — 多轨编排取证

将复杂问题拆为互补轨道并行取证，经 Clifford 几何交互层汇总成带来源账本、未决区与质量门的综合报告。

## 通道分工

- 日常一问 → `argo search`｜单轨取证 → `argo research`｜多视角/跨语言/引用账本 → 本技能

## 五条核心护栏

1. **摸底定轨**：命中确定性预设（`--preset industry|tech|academic|general`，含 `--write-html`）直接拆轨；无预设陌生题先 `argo search` 定边界再拆轨（依赖写 `depends_on`，详见 `references/domain-industry.md`、`references/research-protocol.md`）。
2. **选对管道**：DSH 调 `wide_research`（`agent` 或零延迟 `fast`）；其余宿主用 `argo wide-research run` / MCP `argo_research(mode=wide)`，或 `wide_research.py stage/merge`，禁套娃。
3. **一手核验与预算折返**：每轨优先一手来源，SERP 跳转链须解析正文再入账，仅 `http(s)` URL 进账本。单轨逼近步数或时间预算时立即交回已核验部分结果与 `gaps`，禁空转重试。
4. **门禁封顶、Clifford 几何交互与未决显式化**：收齐轨道后由门禁自动封顶结论强度（无来源或全轨失败 → `low`；存在警告、孤证、同稿转载或未解矛盾 → `medium`；独立交叉印证且无警告 → `high`）。`merge` 默认审计来源独立性（`source-independence.json`），定稿前 `--cite-bind` 核验引用与数字/引号锚点（共用 `cite-rules.json`）。冲突与缺失必须写入 `## Unresolved`，禁强行弥合。
   - 相关性门禁：来源按问题算 BM25F + 实体锚点（`ARGO_WIDE_RELEVANCE_MIN` 默认 0.35）；离题标 `off_topic`，半数离题警告、全离题失败。
   - Clifford 几何协同（`ARGO_CLIFFORD_INTERACTION`，默认开，`=0` 回退）：轨道在稀疏环 $\mathbb{Z}_K$ 上按 $uv = u \cdot v + u \wedge v$（$O(K \cdot |S|)$）交互——内积 $u \cdot v$ 捕获语义同质（$\ge$ `ARGO_CLIFFORD_COHERENCE_MAX` 默认 0.72 或 URL Jaccard $\ge$ 0.60 均触发差异化重跑），外积 $u \wedge v$ 检出跨轨数值/极性张力（`cross_track_wedge_tension` 写入 `Unresolved` 并封顶 `medium`）且驱动补漏子代理向正交盲区旋转；Stage 2+ 与补漏子代理只收 $O(1)$ 邻域上下文包。
   - 补漏路由：`plan_followup` 依次派生失败轨、外积张力核验轨、正交盲区轨与离题 `gaps` 轨（`followupTracks`）。
5. **指针式交付**：顶部 `Executive summary` 限 2 句总纲加 `conclusion_cap`。落盘后优先指针回传（`--write-report --pointer-only` 或 DSH `delivery_mode=pointer`），主对话只输出路径、总纲与未决项。

## Worker 返回结构

```
trackId / summary / findings[] / sources[{title,url,source_type,claim,excerpt,confidence,limitations}] / disagreements[] / gaps[]
```

综合报告固定结构：`Executive summary`（2 句 + cap）→ 主题正文（`[S1]` 行内引用）→ `Unresolved` → `Evidence ledger` → `Execution warnings`。配图与离线 HTML 按需读 `references/research-visuals.md`（`--write-html` 自动内联 `visuals/` 图片）。安全边界：默认只读检索与本地报告落盘，不执行外发或未授权 `recompute`。
