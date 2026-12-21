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
