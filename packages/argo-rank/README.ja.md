# argo-rank

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh.md">中文</a> ·
  <strong>日本語</strong> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-0.2.0-informational">
  <img alt="license" src="https://img.shields.io/badge/license-MPL--2.0-blue">
</p>

依存関係ゼロ、純 Python 標準ライブラリのみで実装された情報検索アルゴリズムです。[Argo](https://github.com/taxueseek/argo) から抽出しました。

Argo リポジトリの `packages/argo-rank` から切り出して独立したライブラリとして公開しています。これにより、ランキング・情報源選択・検証の純粋な演算子を、Argo 検索 CLI 全体を導入せずに再利用・テストできます。

## モジュール

- **`argo_rank.primitives`** — CJK／ラテン文字のトークン化、64 ビット SimHash、ハミング距離、Jaccard 類似度、8 レーン MinHash クエリ類似度、URL 正規化。
- **`argo_rank.select`** — 決定的な情報源選択代数（`SourceView` → ハードゲート → レイテンシ割引付き Beta-Bernoulli 事後効用 ＋ 決定的 UCB → ファミリー対応 MMR）と top-k 限界寄与の帰属計算。
- **`argo_rank.rank`** — LLM 不要の 2 パス対照リランキング（`Loop-Rerank / LoopCD`）、口径（caliber）分離型の劣モジュラ冗長減衰 RRF と口径間共鳴、上限剪定付き 5 次元新規性リランキング。
- **`argo_rank.verify`** — 鳩の巣索引 MinHash による情報源独立性クラスタリング（通信社配信の区別と独立した裏付けの区別）、決定的な数値グラウンディングと数量単位正規化、エビデンスティア評価。
- **`argo_rank.local`** — 軽量なシンボル参照グラフ PageRank、BM25 長文フォーカス抽出、文レベルの共起ブリッジ活性化によるオフライン 2 ホップ検索。

## インストール

```bash
pip install -e . --no-build-isolation --no-deps
```

または Argo リポジトリのルートから：

```bash
pip install -e packages/argo-rank --no-build-isolation --no-deps
```

## クイックスタート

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

## オフライン評価とテスト

```bash
pytest tests -q
python3 benchmarks/run_benchmarks.py --gate --no-write-baseline
```

## ライセンス

[Mozilla Public License 2.0 (MPL-2.0)](LICENSE) でライセンスされています。[NOTICE](NOTICE) も参照してください。

- `argo-rank` は商業プロダクトや独自ライセンス、緩やかなライセンス（Apache-2.0 や MIT を含む）のプロジェクトの依存関係として利用できます。
- `argo-rank` のソースファイルへの変更は、配布時に MPL-2.0 のもとで開示する必要があります。
