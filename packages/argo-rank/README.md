# argo-rank

Zero-dependency, pure Python standard-library information retrieval algorithms extracted from Argo.

## Modules

- **`argo_rank.primitives`** — CJK/Latin tokenization, 64-bit SimHash, Hamming distance, Jaccard similarity, 8-lane MinHash query similarity, and URL canonicalization.
- **`argo_rank.select`** — Deterministic source selection algebra (`SourceView` -> hard gates -> Beta-Bernoulli posterior utility with latency discount + deterministic UCB -> family-aware MMR) and top-k marginal contribution attribution.
- **`argo_rank.rank`** — Zero-LLM two-pass contrastive reranking (`Loop-Rerank / LoopCD`), caliber-isolated submodular redundancy-decay RRF with cross-caliber resonance, and upper-bound-pruned five-dimensional novelty reranking.
- **`argo_rank.verify`** — Pigeonhole-indexed MinHash source independence clustering (distinguishing wire syndication from independent corroboration), deterministic numeric grounding & magnitude unit normalization, and evidence tier assessment.
- **`argo_rank.local`** — Lightweight symbol reference graph PageRank, BM25 long-text focus extraction, and sentence-level co-occurrence bridge activation for offline two-hop retrieval.

## Install (Local Editable)

```bash
pip install -e packages/argo-rank --no-build-isolation --no-deps
```

## Offline Benchmarks & Tests

```bash
pytest packages/argo-rank/tests
python3 packages/argo-rank/benchmarks/run_benchmarks.py
```

## License

Licensed under the **Mozilla Public License 2.0 (MPL-2.0)**. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

- You may use `argo-rank` as a dependency in commercial, proprietary, or permissively licensed projects (including Apache-2.0 / MIT).
- Modifications to `argo-rank` source files must be disclosed under MPL-2.0 when distributed.

