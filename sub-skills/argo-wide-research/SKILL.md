---
name: argo-wide-research
version: 2.31.0
description: 多轨深度研究与取证编排，含 Clifford 几何协同与角色子智能体团队。触发：wide research、行业/产业链研究与事实核查；产出带质量门的报告。不适用日常一问（argo search）或单轨（argo research）。
---

# Argo Wide Research — 角色化多智能体取证

## 通道分工

多视角/跨语言/子智能体团队用本技能；快问用 `argo search`，单轨用 `argo research`。

## 核心护栏

1. **定轨与角色**：预设 `industry|tech|academic|general` 直接拆轨，陌生题先 `argo search`。角色：`primary_retriever`（一手检索）、`deep_reader`（全文精读）、`quant_auditor`（口径审计）、`falsifier`（反方证伪）、`cross_lingual`（跨语言）、`synthesizer`（综合）。`ARGO_CLIFFORD_TEAM=0` 关闭。
2. **选对管道**：DSH 用 `wide_research`（`execution_mode=agent` 子代理，`fast` 零 LLM）；MCP 用 `argo_research(mode="wide")`；无原生工具但有子智能体的宿主走**四步循环**。禁套娃。
3. **一手核验**：优先财报/监管/标准/arXiv 原文，SERP 跳转链解析真实 URL 再入账；轨道查询即带官方域名与官方引擎（如 `site:gov.cn`、`nbs_stats`），不靠下游补漏；`argo fetch` 读全文，数字带指标、时间窗、单位与实际/预测性质。逼近预算立即交回已核验部分与 `gaps`。
4. **Clifford 协同（`ARGO_CLIFFORD_INTERACTION=0` 回退）**：稀疏移位几何积 `W_s=H⊙T_s(C)-T_s(H)⊙C`（反对称）+ `C=ΔH+β·C_glo`：
   - 同质：URL 不同但信息重叠高触发差异化重跑并告警 `semantic_track_homogenization`。
   - 张力：须同指标、同币种/量纲、同时间窗、同实际/预测性质、同对象切面（全固态≠液态电池）才判 `numeric_conflict`。核验补漏解释口径后转 `resolved_tensions` **解除 `medium` 封顶**；未消解才以 `cross_track_wedge_tension` 封顶 `medium`。
   - 交接：GGR 密度挑选证据锚点；Stage 2+ 与补漏 worker 只收紧凑几何上下文包 + `depends_on` 上游摘要。
   - 补漏序：失败轨 > 离题/缺口（`ARGO_WIDE_RELEVANCE_MIN` 默认 0.35）> 张力核验（`quant_auditor`）> 同质正交补证（≤1 条）。
5. **门禁与未决**：无来源/全失败 → `low`；警告/孤证/离题/未解张力 → `medium`；独立交叉印证 → `high`。`merge` 跑来源独立性与 Clifford 门禁；定稿前 `--cite-bind`。冲突写 `Unresolved` 禁弥合。
6. **指针交付**：`Executive summary` 限 2 句 + `conclusion_cap`；落盘优先 `--write-report --pointer-only`（DSH `delivery_mode=pointer`）。

## 宿主团队四步循环（非 DSH 原生工具环境）

```bash
RUN_DIR=/tmp/argo-team-run
# ① 规划角色并取第 0 阶段 prompt（或 --preset general --question "..."）
argo wide-research stage --tracks '[{"id":"t1","title":"一手","question":"..."},{"id":"t2","title":"数据","question":"..."}]' --question "总问题" --run-dir "$RUN_DIR" --stage-index 0
# ② 把 current_stage.dispatch_tracks[i].worker_prompt 逐条作为并行子智能体任务派发，
#    返回 JSON 写入 $RUN_DIR/tracks/<track_id>.json（含 track_id）
# ③ all_stages_complete=false 时同参数递增 --stage-index 重调 stage（自动带几何上下文与上游交接）
# ④ 补漏 worker_prompt 派发后写入 tracks/<id>.json，再定稿
argo wide-research followup --run-dir "$RUN_DIR" --question "总问题" --max-tracks 2
argo wide-research merge --run-dir "$RUN_DIR" --summary "2句总纲" --answer "正文[S1]" --cite-bind --write-report --pointer-only
```

Worker 返回：`{"track_id","summary","findings":[],"sources":[{"title","url","source_type","claim","excerpt","confidence":"high|medium|low","limitations"}],"disagreements":[],"gaps":[]}`

细则读 `references/research-protocol.md` 与 `research-visuals.md`。只读检索、本地落盘，不外发或未授权 `recompute`。
