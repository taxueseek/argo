# 行业研究多轨协议（Argo Wide Research Preset: `industry`）

仅在做行业全景、细分赛道或行业专项深度研究时读取。取证与引用核验统一走 `argo-wide-research`。CLI 用 `scripts/wide_research.py --preset industry`；DSH 宿主对 `wide_research` 传 `preset=industry`，需要离线 HTML 时再传 `write_html=true`。两边的四轨、证伪/口径门禁与 HTML 转义相同。

## 一、MECE 四轨标准拆法（对应 `--preset industry`）

| 轨道 ID | 覆盖维度 | 必查核心字段 | 优先一手信源 |
| --- | --- | --- | --- |
| `track-market-sizing` | 市场规模与增速 | 历史规模、增速、渗透率、测算口径（出厂价/终端价、地域与时间窗）、情景区间（悲观/基准/乐观） | 国家统计局、行业协会年报、龙头招股书/年报、权威咨询原始口径 |
| `track-value-chain` | 产业链与价值分配 | 上中下游环节、代表企业、成本结构与毛利率分布、关键产能/技术卡点、国产/技术替代进度 | 上下游上市公司年报、供应链拆解、招投标/海关/产能公告 |
| `track-competition-model` | 竞争格局与商业模式 | CR3/CR5 集中度、头部份额变化、定价权、单位经济（UE/LTV/CAC/回本周期）、壁垒与切换成本 | 龙头财报、市占率披露、行业白皮书、客户采购结构 |
| `track-drivers-trends` | 外部环境、痛点与趋势证伪 | PEST 政策/监管边界、供需核心驱动变量、行业真实痛点、技术扩散阶段、**可观察证伪条件** | 监管政策原文、标准文件、技术路线图、一线厂商资本开支指引 |

- 仅需单个专项（如只测市场规模或只画产业链）时，从上表取对应 1–2 轨，不强制铺开四轨。
- 涉及海外市场或全球龙头时，每轨补充英文检索词，避免中文二手转述失真。

## 二、量化与口径硬纪律

1. **事实与推算强分离**：一手披露数据标注来源 `[S1]` 与统计口径/时间窗；模型推算或类比估算必须显式标为 `[假设]`，写明公式与参数来源，不得混入一手事实。
2. **禁止裸数字结论**：任何市场规模、份额或增速必须附带「地域 + 年份 + 口径（GMV / 营收 / 出货量）」；缺口径的二手转述一律降级或写入 `## Unresolved`。
3. **情景而非单点预测**：市场空间测算优先给出「悲观 / 基准 / 乐观」三档区间与最敏感的 1–2 个核心变量。

## 三、趋势判断与证伪条件（必选门禁）

`merge --preset industry` 会核查报告是否包含以下约束，缺失时触发门禁告警并将 `conclusion_cap` 封顶至 `medium`：

- **量化口径说明**：存在规模/增速等定量结论时，需交代口径、时间窗或显式区分「事实」与「假设」。
- **证伪条件（Falsification）**：必须写明「若未来 6–18 个月出现哪 2–3 个可观察信号，则当前行业判断不成立」，避免不可证伪的宏观空话。

## 四、一键工作流

```bash
# 1. 自动生成行业研究 MECE 4 轨
python3 scripts/wide_research.py stage --preset industry --question "<目标行业与时间/地域范围>"

# 2. 各轨 worker 取证并写 <run-dir>/tracks/<track-id>.json 后，归并 + 引用核验 + 行研门禁 + 离线 HTML 研报
python3 scripts/wide_research.py merge \
  --run-dir <run-dir> \
  --question "<目标行业>" \
  --preset industry \
  --synthesis <run-dir>/synthesis.json \
  --cite-bind --write-report --write-html --pointer-only
```
