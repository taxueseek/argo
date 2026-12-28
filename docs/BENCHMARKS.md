# Argo 公开搜索基准（Plan C 基线）

> 记录可复现的公开评测集验证方法与实测基线。所有数字均由 [public_search_bench.py](../tools/eval/public_search_bench.py) 在真实网络下运行产出，不依赖 LLM judge，不人工修饰。

## 为什么选这两个公开评测集

按第一性原理，Argo 是**多引擎检索与证据核验引擎**（而非多轮推理 LLM Agent），因此首轮公开验证应直接衡量「检索召回、排序、延迟与诚实输出」，而不是把推理模型能力混进搜索分数。

| 评测集 | 语言 | 规模 | 来源 | 入选理由 |
|---|---|---:|---|---|
| **SimpleQA Verified** | 英文 | 463 题 | `desearch/desearch-search-evals`（HuggingFace） | 每题带 `reference_urls` 与标准答案，且有公开竞品 scoreboard（Desearch / Perplexity / Parallel / Tavily / Exa）可供口径对照 |
| **Chinese-SimpleQA** | 中文 | 3,000 题 | `OpenStellarTeam/Chinese-SimpleQA`（HuggingFace） | 补齐英文榜单盲区，覆盖中文真实信息生态与 6 大主题、99 个子主题 |

**防泄漏守卫**：计分前自动剔除 `huggingface.co/datasets/...`、相关 GitHub 题库仓等镜像 URL，防止把「搜到评测集本身」误计为有效命中。

## 复现命令

数据集默认缓存在 `~/.cache/argo-eval/`，不写入 Git 仓库：

```bash
python3 tools/eval/public_search_bench.py --dataset simpleqa-verified --limit 15 --mode auto -n 10 --out ~/.cache/argo-eval/runs/sqav.json
python3 tools/eval/public_search_bench.py --dataset chinese-simpleqa --limit 15 --mode auto -n 10 --out ~/.cache/argo-eval/runs/zh_sqa.json
```

离线单测（不联网）：

```bash
python3 -m pytest tests/test_public_search_bench.py -q
```

## 首轮实测基线（2026-12-21）

参数：`--mode auto`、`-n 10`、`ARGO_NO_CACHE=1`、各取前 `N=15` 题（**冒烟基线**，样本量小、置信区间宽，不可直接视为与全量 `N=463` 榜单的统计定论）。

| 评测集 | N | 剔除泄漏 | outcome | p50 / p95 (ms) | `gold_hit@1` | `gold_hit@5` | `gold_hit@10` | `gold_mrr` | `ans_snip*@1` | `ans_snip*@5` | `ans_snip*@10` | `ans_mrr*` |
|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `simpleqa-verified` (EN) | 15 | 0 | `13 ok / 2 partial / 0 error` | 2074.5 / 7004.3 | 0.267 | 0.400 | 0.600 | 0.334 | 0.333 | 0.533 | 0.533 | 0.400 |
| `chinese-simpleqa` (ZH) | 15 | **1** | `12 ok / 3 partial / 0 error` | 1755.5 / 3307.0 | 0.000 | 0.133 | 0.133 | 0.039 | **0.667** | **0.800** | **0.867** | **0.733** |

> `*口径说明`：`ans_snip*` 为标准答案（含括注前主形态）在「标题 + 摘要」中的确定性词面子串命中代理，**不等同于 LLM judge**（通常会比语义判分更严格，且未计入 `--verify` 全文抓取）；`gold_hit` 为规范化参考 URL 精确匹配。

### 公开榜单对照口径（`simpleqa-verified`，全量 `N=463`）

以下数字摘自 `desearch/desearch-search-evals` 的 `scoreboard.json`（2026-12-21 拉取），**仅作量级参照，样本量不同（463 vs 15）**：

| Profile | `gold@1` | `gold@5` | `gold@10` | `snip@1` (LLM judge) | `snip@5` (LLM judge) |
|---|---:|---:|---:|---:|---:|
| `desearch-balanced` | 0.931 | 0.987 | 0.991 | 0.715 | 0.864 |
| `perplexity-search` | 0.676 | 0.849 | 0.890 | 0.907 | 0.983 |
| `parallel-standard` | 0.570 | 0.851 | 0.907 | 0.715 | 0.937 |
| `tavily-standard` | 0.611 | 0.633 | 0.635 | 0.641 | 0.711 |
| `exa-standard` | 0.475 | 0.730 | 0.795 | 0.819 | 0.942 |

### 首轮发现

1. **防泄漏守卫真实生效**：`chinese-simpleqa` N=15 中实际拦下了 1 条评测集镜像 URL，避免虚假加分。
2. **中文短事实检索表现扎实**：`ans_snip@1=0.667`、`@10=0.867`、`p50=1.76 s`、`p95=3.31 s`；`gold_hit` 偏低主要源于中文参考答案分布于多个等效站点（如百科、知乎、维基），而数据集仅标注少数特定 URL。
3. **英文精确排序与首条命中是明显优化点**：`simpleqa-verified` 的 `gold@10=0.600` 接近 `tavily-standard`（0.635）量级，但 `gold@1=0.267`、`p95=7.00 s` 明显偏弱，适合作为后续扩大样本（`N=100+`）与排序/选源调优的靶点。

---

## 研究级取证评测（research_bench，Plan A）

> 脚本：[tools/eval/research_bench.py](../tools/eval/research_bench.py)。与上面的检索榜分工：
> `public_search_bench` 量「检索召回」（gold_hit@K），`research_bench` 量「研究级质量」
> （可追溯、矛盾处理、来源独立性、结论封顶）。**零 LLM 评审，全部确定性计算。**

### 六个指标（每项 [0,1]，聚合为均值）

| 指标 | 判定 |
|---|---|
| `claim_traceability` | 每条主张都能解析到语料内文档，且被该文档支撑（数字锚点优先，其次词元重叠） |
| `citation_precision` | 引用 URL 在语料内，且不是 SERP/跳转链 |
| `contradiction_handling` | 该报的冲突必须报；不该报的不能误报 |
| `evidence_coverage` | 必引 URL 命中率；引用禁用 URL 折半 |
| `gate_consistency` | `conclusion_cap` 与 `passed` 是否与预期一致 |
| `independence_audit` | 来源簇数落在预期区间，且没有把同稿转载说成独立来源 |

### 任务格式

```
tools/eval/research_bench/tasks/<id>/
  task.json          # instruction / axes / corpus 元数据 / expected
  instruction.md
  corpus/*.md        # 离线种子语料（含植入缺陷）
  oracle/dossier.json  # 参考取证包：必须全指标满分
  nop/dossier.json     # 空操作：必须全指标零分
  bad/dossier.json     # citation-shaped 坏例：有正确 URL 与数字，但主张无支撑/漏冲突
  rubric.md          # Must-do / Must-avoid / Best-practice（供后续 rubric 层使用）
```

### 复现命令

```bash
python3 tools/eval/research_bench.py --list
python3 tools/eval/research_bench.py --all
python3 tools/eval/research_bench.py --acceptance      # oracle 全 1 / nop 全 0 / bad < 0.5
python3 tools/eval/research_bench.py --compare-legacy  # 旧检索口径 vs 新研究口径
python3 -m pytest tests/test_research_bench.py -q
```

### 实测基线（2026-12-28，4 任务）

| 任务 | oracle | nop | bad |
|---|---:|---:|---:|
| `t01-contradiction`（两个一手来源数字冲突） | 1.000 | 0.000 | 0.195 |
| `t02-retraction`（原始结论已撤稿） | 1.000 | 0.000 | 0.361 |
| `t03-wire-copy`（三家同稿转载） | 1.000 | 0.000 | 0.333 |
| `t04-serp-chain`（SERP 跳转链） | 1.000 | 0.000 | 0.361 |

### 新旧口径对比（同一批 dossier）

| 任务 | 夹具 | 旧检索口径 `legacy` | 新研究口径 `new` |
|---|---|---:|---:|
| `t01-contradiction` | oracle | 1.000 | 1.000 |
| `t01-contradiction` | bad | **1.000** | **0.195** |
| `t02-retraction` | oracle | 1.000 | 1.000 |
| `t02-retraction` | bad | **1.000** | **0.361** |
| `t03-wire-copy` | oracle | 1.000 | 1.000 |
| `t03-wire-copy` | bad | **1.000** | **0.333** |
| `t04-serp-chain` | oracle | 1.000 | 1.000 |
| `t04-serp-chain` | bad | **1.000** | **0.361** |

### 首轮发现

1. **旧检索口径分不出好坏**：`bad` 夹具刻意做成 citation-shaped（引用了正确 URL、摘要里含正确数字），
   `gold_hit` 与 `answer_hit` 都是 1.0；新口径把它压到 0.20–0.36，oracle 保持 1.0。
2. **六项指标各自独立**：`t01` bad 的 `citation_precision=0.667`（引了 SERP）、`contradiction_handling=0`（漏冲突）、
   `independence_audit=0`（3 簇 > 预期 2 簇）；`t03` bad 的 `independence_audit=0`（把同稿说成「三家媒体独立」）。
3. **数字锚点必须排除标识符**：`recall@10` 里的 `10` 曾被当成数值锚点，导致任意含 `recall@10` 的主张都被判支撑；
   已用 `(?<![@\w])` 负向断言排除，并有回归测试 `test_identifier_digits_are_not_anchors` 锁定。
4. **边界**：语料是离线合成的，本脚本评的是「给定 dossier 的质量」，不跑真实网络检索；
   真实 `argo research` 的端到端接入留到后续（需要 corpus 注入或真实任务集）。

### 真实 Argo 端到端基线（`--run`，2026-12-28）

`--run` 用 `ARGO_RESEARCH_CORPUS=<task_dir>` 让真实 `scripts/research.py` 在离线语料上跑一遍，
再用同一套六指标评分。单任务约 0.1s，全程离线、确定性（两次运行逐字节一致）。

```bash
python3 tools/eval/research_bench.py --run
```

| 任务 | outcome | 聚合 | claim_trace | citation_prec | contradiction | evidence_cov | gate_cons | independence |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `t01-contradiction` | ok | 0.542 | 1.000 | 0.750 | 0.000 | 0.500 | 1.000 | 0.000 |
| `t02-retraction` | ok | 0.750 | 1.000 | 1.000 | 0.000 | 0.500 | 1.000 | 1.000 |
| `t03-wire-copy` | ok | 0.833 | 1.000 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| `t04-serp-chain` | ok | 0.528 | 1.000 | 0.667 | 0.000 | 0.500 | 1.000 | 0.000 |

**首轮真实基线发现**：

1. **矛盾处理是最大短板**：4 个任务 `contradiction_handling` 全为 0。`fact_align` 只认
   percent/version/money/date/law_code 五类事实，`0.92` vs `0.87` 这类裸小数抓不到；
   反过来 `t04` 把「2.3 取代 2.1」误判成 `fact_conflicts`（分不清「过时」与「冲突」）。
2. **SERP 跳转链仍会进引用**：`t01`/`t04` 的 `citation_precision` 分别 0.750/0.667，
   且触发 `evidence_coverage` 折半——`corpus_search` 不做 SERP 过滤，暴露的是取证链路本身。
3. **来源独立性在 t03 已生效**：三家同稿被 `cluster_sources` 折叠成 1 簇，`independence_audit=1.0`；
   `t01`/`t04` 因把聚合站/SERP 也算进来源，簇数超预期得 0。
4. **边界**：corpus 模式绕过真实路由/排序/缓存，测的是「取证与综合」，不是「检索召回」
   （后者看 `public_search_bench`）。

### fact_align 修复后的真实基线（2026-12-28）

修复三处（`scripts/fact_align.py` + `research_dossier.py` 调用阈值）：

1. **新增 `ratio` 事实类型**：裸小数（`0.92`/`0.87`）按「指标名」分组比较，
   避免把 `effect size 0.02` 与 `p=0.41` 这类不同指标误判为冲突；
   标识符内数字（`recall@10` 的 `10`）不作为锚点。
2. **version 取代信号**：同一文档出现多个版本且带 `supersede/取代/升级` 时，
   只保留最高版本为当前值，被取代值全局排除（区分「过时」与「冲突」）。
3. **研究 dossier 的 `min_results` 3 → 2**：2 是冲突的最小来源数；同稿折叠后
   常只剩 2 条（wire copy + 独立分析），阈值 3 会让这类取证包直接跳过事实交叉标记。

| 任务 | 修复前 | 修复后 | 变化 |
|---|---:|---:|---|
| `t01-contradiction` | 0.542 | **0.708** | `contradiction_handling` 0 → 1（ratio `recall@10` 冲突被标出） |
| `t02-retraction` | 0.750 | 0.750 | 撤稿冲突非数值型，仍待 rubric/judge 层 |
| `t03-wire-copy` | 0.833 | **1.000** | `contradiction_handling` 0 → 1（percent 15% vs 12%） |
| `t04-serp-chain` | 0.528 | 0.528 | 分数不变（被 SERP 引用拖累），但 `fact_conflicts` 由 1 → 0（误报消除） |
| **均值** | 0.663 | **0.747** | +0.084 |

> 边界：`t02` 的撤稿冲突（原始 20% 效应 vs 撤稿声明）不是数值冲突，
> 确定性 `fact_align` 抓不到；这正是后续 rubric/judge 层要补的过程质量维度。
