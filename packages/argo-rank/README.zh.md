# argo-rank

<p align="center">
  <a href="README.md">English</a> ·
  <strong>中文</strong> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-0.2.0-informational">
  <img alt="license" src="https://img.shields.io/badge/license-MPL--2.0-blue">
</p>

零依赖、纯 Python 标准库实现的信息检索算法，从 [Argo](https://github.com/taxueseek/argo) 中抽取。

从 Argo 仓库的 `packages/argo-rank` 目录抽取为独立库发布，使纯粹的排序、选源与核验算子无需完整的 Argo 搜索 CLI 即可复用与测试。

## 模块

- **`argo_rank.primitives`** — 中日韩与拉丁分词、64 位 SimHash、汉明距离、Jaccard 相似度、8 路 MinHash 查询相似度与 URL 规范化。
- **`argo_rank.select`** — 确定性选源代数（`SourceView` -> 硬门控 -> 带延迟折扣的 Beta-Bernoulli 后验效用 + 确定性 UCB -> 族感知 MMR）与 top-k 边际贡献归因。
- **`argo_rank.rank`** — 零 LLM 两趟对比精排（`Loop-Rerank / LoopCD`）、口径隔离的次模冗余衰减 RRF 与跨口径共振、上界剪枝的五维新颖度精排。
- **`argo_rank.verify`** — 鸽笼索引 MinHash 来源独立性聚类（区分通稿转载与独立佐证）、确定性数值落地校验与量级单位归一、证据分级评估。
- **`argo_rank.local`** — 轻量符号引用图 PageRank、BM25 长文焦点提取与句级共现桥接激活，用于离线两跳检索。

## 安装

```bash
pip install -e . --no-build-isolation --no-deps
```

或在 Argo 仓库根目录执行：

```bash
pip install -e packages/argo-rank --no-build-isolation --no-deps
```

## 快速上手

```python
from argo_rank.primitives import tokenize_cjk_latin, simhash64, hamming64
from argo_rank.rank import five_dim_greedy_rerank

print(tokenize_cjk_latin("Argo 搜索算法 2026"))
print(hamming64(simhash64("python async io"), simhash64("python async web")))

items = [
    {"title": "Alpha Beta Gamma", "relevance": 0.9, "authority": 0.8,
     "freshness": 0.7, "completeness": 0.8, "prior": 0.8},
    {"title": "Delta Epsilon Zeta", "relevance": 0.88, "authority": 0.8,
     "freshness": 0.7, "completeness": 0.8, "prior": 0.8},
]
print([r["title"] for r in five_dim_greedy_rerank(items, top_n=2)])
```

## 离线基准与测试

```bash
pytest tests -q
python3 benchmarks/run_benchmarks.py --gate --no-write-baseline
```

## 许可证

采用 [Mozilla Public License 2.0 (MPL-2.0)](LICENSE)，详见 [NOTICE](NOTICE)。

- 可以将 `argo-rank` 作为依赖用于商业、专有或宽松许可项目（包括 Apache-2.0 与 MIT）。
- 分发时对 `argo-rank` 源文件的修改须按 MPL-2.0 公开。
