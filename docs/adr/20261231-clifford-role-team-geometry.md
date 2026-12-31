# ADR: CliffordNet 对齐的几何交互 v2 与角色化子智能体研究团队

- 日期：2026-12-31
- 状态：已采纳

## 背景与问题

用户提供帖子 https://x.com/HowToPrompt__/status/2138507878361362814 （介绍 CliffordNet / CAN, arXiv:2601.06793v2《CliffordNet: All You Need is Geometric Algebra》），要求据此改进 Argo 项目、Skill 与插件，赋予单个 Agent 带领子智能体团队完成复杂搜索与研究的团队能力，保持自明并实测优于原效果、本地提交。

调研发现本仓在会话开始前刚有一笔初版提交 `da36e3fb` 做了第一版 Clifford 多轨交互。经原论文核对与实测，初版存在六类可复现缺陷：

1. **数学简化失真**：用余弦 `u·v` 与 `sqrt(1-coh²)` 充当外积模长，丢失了论文 Eq.11 反对称双向量 `W_s(c) = H_c·C_{(c+s)%D} - C_c·H_{(c+s)%D}` 的方向性与移位拓扑，也无 `SiLU(H⊙T_s(C))` 与 `S_dot/S_wedge` 解耦。
2. **数值冲突误报严重**：仅按「同单位族 + ±48字内共享2个 token」判定冲突。活网「固态电池」基线上 6 处张力**全部为误报**（把 500亿元投资、60亿元规模、200万元原料与「27年」截断年份互比；把毛利率 45% 与净利率 12% 互比），把结论永久封顶在 `medium`。
3. **真信号漏检**：美元与人民币 billion 单位未对齐、否定句「并未领先/未证实」极性漏判、同义异序改写同质漏检（coherence 仅 0.42）。
4. **补漏与门禁缺陷**：补漏查询由按字母排序的 2-gram 碎片拼接（如「收达 达到 延续」「锂是 是储」）；同质正交轨挤占离题/失败 gaps 预算；已解释的冲突永不消解，持续封顶；`merge` 路径完全未接 Clifford。
5. **GGR 死计算**：`ggr_source_scores` 计算后未参与任何选源或上下文排序。
6. **团队分工缺失**：Python/CLI 只是无角色并发检索；非 DSH 宿主的 `stage` 输出的 prompt 无角色职责，Python 版 `build_worker_context_packet` 从未在 CLI 路径被调用。

## 决策

1. **数学层严格对齐论文并支持消融**：实现固定维特征环 `Z_D` 上的稀疏移位几何积 `D_s = SiLU(H⊙T_s(C))` 与反对称 `W_s`，双尺度差分场 `C = ΔH + β·C_glo`，支持解耦 `S_dot/S_wedge` 与 `inner_only=True`（对应论文 Table 4）。GGR 用 `sigmoid` 门控（Eq.13）并真实驱动上下文包与综合简报的证据锚点排序。Python/JS 双实现保持同构。
2. **冲突判定升级为多维口径匹配，消解闭环**：冲突需同时满足单位/复合量纲族、指标、时间窗、测算性质（actual/forecast/target）、对象切面（化学体系/部件层级/理论-实际）与特定主体前缀相容；补漏核验轨不循环互比，找到口径说明后把冲突移入 `resolved_tensions` 解除 `medium` 封顶。
3. **六角色团队与全通道接入**：引入 `primary_retriever / deep_reader / quant_auditor / falsifier / cross_lingual / synthesizer` 六类角色（独立模块 `clifford_team.py` / `clifford-team.js`），在 Python `run/stage/followup/merge`、MCP `argo_research(mode=wide)` 与 DSH 原生 `wide_research` 子代理派发链路全部生效；非 DSH 宿主用 `stage --run-dir --stage-index` 四步循环驱动子智能体，每阶段自动注入上游证据交接与几何上下文包。
4. **模块拆小守住千行门禁与上下文预算**：拆分为 `clifford_claims.py`（口径抽取）、`clifford_team.py`（角色）、`wide_research_team_io.py`（宿主团队 I/O），JS 侧对称拆出 `clifford-claims.js`（与 Python 口径层对等）；`argo-wide-research/SKILL.md` 保持 ≤4000B 且 `lint_skill` ≥90 分。

## 后果与验证

- 正向：离线金标集（16 组数值正负例含活网回归样本 + 5 组同质样本）上 v2 冲突 F1=1.000（初版 0.571、Control 0.000），同质准确率 1.00（初版 0.80、Control 0.60）；Python 与 JS 在金标上结果一致。活网固态电池主题误报张力降为 0。
- 代价：特征映射与移位计算为 CPU 毫秒级零外部依赖运算；Stage 依赖与补漏增加子代理轮次时受原有 `max_tracks` 与步数预算约束（补漏默认仍限 2 条）。
- 验证门禁：`tests/test_clifford_interaction.py`、`packages/dsh-plugin/test/clifford-interaction.test.js`、`tools/eval/clifford_team_eval.py`（断言 v2 严格优于 v1 与 Control）。逃生开关：`ARGO_CLIFFORD_INTERACTION=0`、`ARGO_CLIFFORD_TEAM=0`。

## 事实更正备注

原帖宣称「ResNet-50/DenseNet-121 被超越且未提数据集规模」：论文 Table 2 中 CliffordNet-32（4.8M 参数）81.42% 与 CliffordNet-64（8.6M）82.46% 均为 **CIFAR-100 从零训练（200 epoch）** 结果，对比的 ResNet-50（23.7M）79.14%、DenseNet-121（7.0M）80.20% 同表口径一致；但论文仅在 CIFAR-100 验证（作者自述为 foundational proof-of-concept），尚未在 ImageNet-1K 证明可扩展性，且 CliffordNet 训练时间（Nano 79.9 min vs ShuffleNetV2 66.2 min）更长。研究报告引用该架构成绩时必须注明 CIFAR-100 口径与训练成本边界。
