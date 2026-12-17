# argo-rank

<p align="center">
  <strong>English</strong> ·
  <a href="README.zh.md">中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-0.2.0-informational">
  <img alt="license" src="https://img.shields.io/badge/license-MPL--2.0-blue">
</p>

Zero-dependency, pure Python standard-library information retrieval algorithms extracted from [Argo](https://github.com/taxueseek/argo).

Extracted from `packages/argo-rank` in the Argo repository and published as a standalone library so the pure ranking, selection, and verification operators can be reused and tested without the full Argo search CLI.

## Modules

- **`argo_rank.primitives`** — CJK/Latin tokenization, 64-bit SimHash, Hamming distance, Jaccard similarity, 8-lane MinHash query similarity, and URL canonicalization.
- **`argo_rank.select`** — Deterministic source selection algebra (`SourceView` -> hard gates -> Beta-Bernoulli posterior utility with latency discount + deterministic UCB -> family-aware MMR) and top-k marginal contribution attribution.
- **`argo_rank.rank`** — Zero-LLM two-pass contrastive reranking (`Loop-Rerank / LoopCD`), caliber-isolated submodular redundancy-decay RRF with cross-caliber resonance, and upper-bound-pruned five-dimensional novelty reranking.
- **`argo_rank.verify`** — Pigeonhole-indexed MinHash source independence clustering (distinguishing wire syndication from independent corroboration), deterministic numeric grounding & magnitude unit normalization, and evidence tier assessment.
- **`argo_rank.local`** — Lightweight symbol reference graph PageRank, BM25 long-text focus extraction, and sentence-level co-occurrence bridge activation for offline two-hop retrieval.

## Install

```bash
pip install -e . --no-build-isolation --no-deps
```

Or from the repository root of Argo:

```bash
pip install -e packages/argo-rank --no-build-isolation --no-deps
```

## Quick start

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

## Offline Benchmarks & Tests

```bash
pytest tests -q
python3 benchmarks/run_benchmarks.py --gate --no-write-baseline
```

## License

Licensed under the **Mozilla Public License 2.0 (MPL-2.0)**. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

- You may use `argo-rank` as a dependency in commercial, proprietary, or permissively licensed projects (including Apache-2.0 / MIT).
- Modifications to `argo-rank` source files must be disclosed under MPL-2.0 when distributed.

