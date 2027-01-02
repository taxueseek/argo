<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Argo: AIエージェント向けの統合検索・エビデンス検証ツール">
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh.md">中文</a> ·
  <strong>日本語</strong> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a>
</p>

<p align="center">
  <a href="https://github.com/taxueseek/argo/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/taxueseek/argo?style=social"></a>
  <a href="https://www.npmjs.com/package/argo-search"><img alt="npm downloads" src="https://img.shields.io/npm/dm/argo-search?color=cb3837&label=npm%20downloads"></a>
  <a href="https://skills.sh/taxueseek/argo"><img alt="skills.sh" src="https://img.shields.io/badge/skills.sh-argo-black"></a>
  <img alt="license" src="https://img.shields.io/badge/license-Apache_2.0-blue">
  <img alt="python" src="https://img.shields.io/badge/python-3.9+-green">
  <img alt="version" src="https://img.shields.io/badge/version-2.32.0-informational">
  <img alt="engines" src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Ftaxueseek%2Fargo%2Fmain%2Fassets%2Freadme%2Fcounts.json">
  <img alt="mcp" src="https://img.shields.io/badge/MCP-15%20tools-purple">
</p>

> **taxueseek スキルシリーズ**（検索・ディープリサーチ担当）：[plainspoken-writing](https://github.com/taxueseek/plainspoken-writing) 77★ · [session-digger](https://github.com/taxueseek/session-digger) 34★ · [taxue-invest](https://github.com/taxueseek/taxue-invest) 30★ · [taxueskills](https://github.com/taxueseek/taxueskills) 25★ · [taxue-creative-style](https://github.com/taxueseek/taxue-creative-style) 19★ · [ime-lexicon](https://github.com/taxueseek/ime-lexicon) 16★ | **DSH プラグイン**：[plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt) 48★ · [dsh-files](https://github.com/taxueseek/dsh-files) 44★ · [taxue-dsh-artisan](https://github.com/taxueseek/taxue-dsh-artisan) 3★ · [dsh-plugin-guard](https://github.com/taxueseek/dsh-plugin-guard) 2★
>
> DSH プラグイン（`@taxueseek/argo-dsh`）は [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt) により最新の DeepSeek Harness 互換性と防御的コード品質を継続的に最適化しています。また **Antigravity** 環境では [agy-tune](https://github.com/taxueseek/agy-tune)（約 4.5 ms の `read_file` ガード・コンテキスト膨張防止プラグイン）と連携し、検索からファイル参照まで一貫して低トークン・高速に動作します。

**Argo（アルゴ）** は **AI エージェント検索に特化して設計された**オープンソースの**ローカル検索＋Web 検索**・本文取得・エビデンス検証ツールです。**XiaoDou（小豆）・Grok bot・Claude Code・Codex・Cursor・WorkBuddy・Antigravity・DeepSeek Harness（DSH）** などのエージェント環境ですぐに動作し、**有料 API キー不要**でローカルファイル／コード検索（`local-seek`）と 18 言語の Web 一次ソース検索を単一インターフェースで提供します。ランキングとエビデンス検証は、同梱の依存ゼロ・アルゴリズムライブラリ [`argo-rank`](https://github.com/taxueseek/argo-rank) が担い、独立パッケージとしても再利用できます。

> **AI エージェント向けクイック概要（人にも Agent にも読みやすく共有しやすい設計）**
> - **対応環境**：XiaoDou（小豆）、Grok bot、Claude Code、Codex、Cursor、WorkBuddy、Antigravity、DeepSeek Harness（DSH）ほか CLI / MCP / Skill 対応ホスト。
> - **ローカル＋Web の二重検索**：ローカルのファイル・メモ・コード検索（`local-seek`）と 18 言語 Web 検索・`--verify` 本文検証を一本化。
> - **Agent 専用出力**：オフライン自己記述 `argo search --schema`、JSON 比 40%+ 削減の `--yaml` / `--agent` 圧縮出力、15 個の MCP ツールを搭載。
> - **1 行インストール／共有**：`npx skills add taxueseek/argo`（Skill）· `npx -y argo-search`（MCP）

---

## クイックスタート

- **Claude Code（MCP）**：
  ```bash
  claude mcp add argo -- npx -y argo-search
  ```
- **Agent Skill（`skills.sh` — Claude Code / Cursor / Codex）**：
  ```bash
  npx skills add taxueseek/argo
  ```
- **Cursor / Windsurf（`mcpServers` JSON）**：
  ```json
  {
    "mcpServers": {
      "argo": { "command": "npx", "args": ["-y", "argo-search"] }
    }
  }
  ```
- **ローカル CLI**：
  ```bash
  curl -fsSL https://raw.githubusercontent.com/taxueseek/argo/main/scripts/install.sh | bash
  ```
- **DeepSeek Harness（DSH）プラグイン**：
  ```bash
  dsh plugin --profile web add "github:taxueseek/argo#main&path=packages/dsh-plugin"
  ```
- **同梱ランキングエンジン**：[`argo-rank`](https://github.com/taxueseek/argo-rank) はリポジトリ、Skill ディレクトリ、npm パッケージ、Python wheel/sdist に同梱され、既定で有効（`ARGO_RANK_V2=1`）です。別途 `pip install argo-rank` は不要です。Skill のみのインストールでは CLI・実行環境（Python 3.9+ / PyYAML、npx 使用時は Node.js 18+）が別途必要です。

---

## なぜ Argo なのか

| 比較項目 | 標準 Web 検索 | 商用検索 API（Tavily / Exa） | Argo |
| :--- | :--- | :--- | :--- |
| **コスト・API キー** | ホスト枠に依存 | 従量課金・API キー必須 | **キー不要の無料フォールバック**（キーがあれば自動強化） |
| **日本語・多言語対応** | 英語中心になりがち | 汎用インデックスのみ | **18 言語対応・ドメイン別ルーティング**（学術 / 技術 / 金融） |
| **根拠検証** | スニペットのみ | スニペット中心 | **`--verify` で本文を取得し信頼性スコアを算出** |
| **ローカル検索** | なし | なし | **ローカルファイル + セマンティックノート検索（`local-seek`）** |

```bash
# 実行例：日本語技術クエリを検証付きで取得（コンテキスト節約の agent 出力）
argo search "Rust async tokio エラーハンドリング" --verify 2 --json --fields agent
```

---

## 主な機能・ドキュメント

- **アルゴリズムライブラリ `argo-rank`**：口径加重 RRF、`LoopCD` 五次元リランキング、情報源独立性クラスタリング、数値グラウンディングを純 Python で実装し、Argo に同梱（`ARGO_RANK_V2=1`）されつつ [独立リポジトリ](https://github.com/taxueseek/argo-rank) でも利用できます。
- **AI 検索統合**：キー不要チャネル（`tavily_free`、`parallel_free`、`anysearch`）に加え、**DeepSeek Search**・**Tencent Yuanbao (混元)**・**Metaso**・**Bocha**・**Tavily**・**Exa** などの主要 AI 検索を単一インターフェースで統合ルーティング。
- **15 個の MCP ツール**（`argo_search`、`argo_fetch`、`argo_research`、`argo_evidence`、`argo_local_search` など）、3 つの独立 Skill（`argo`、`argo-wide-research`、`local-seek`）および内部パイプライン（`local-search`、`ego-search`、`js-run`）を搭載。
- **DSH プラグイン**（`dsh plugin --profile web add @taxueseek/argo-dsh`）は 19 個のネイティブツール（既定 6 個）・41 個の挙動スイッチ・並列リサーチを提供（詳細は [packages/dsh-plugin/README.md](packages/dsh-plugin/README.md)）。
- **Antigravity + `agy-tune` 連携**：上流の Argo（`--yaml` で 39.8%–46.7% 削減、`local-seek --outline` / `--block` で 1 ホップ行範囲特定）と [agy-tune](https://github.com/taxueseek/agy-tune) の約 4.5 ms ネイティブ C `read_file` ガード（ピークコンテキスト **-44.8%**・キャッシュ読み込み **-62.9%**）を連携。導入：`npx -y agy-tune install`（または `agy plugin install https://github.com/taxueseek/agy-tune`）。
- 詳細ドキュメント：[docs/ENGINE_CATALOG.md](docs/ENGINE_CATALOG.md) · [docs/MCP_SETUP.md](docs/MCP_SETUP.md) · [docs/CHANGELOG.md](docs/CHANGELOG.md)

| バージョン | 主な変更点 |
| :--- | :--- |
| **v2.32.0** | **What's New**: |
| **v2.31.0** | 採用検索を \`argo search\` の一級ドメイン化（30+ 公式キー不要ソース）、WeChat 公式アカウント実記事、アニメ/化学/車両の公式ソース、効果サンドボックス方針、決定的な証拠ベンチマーク。 |
| **v2.30.3** | Markdown 文書インデックスの \`argo seek\` 統合、Blood 読み取り専用ブラウザ、匿名 ChromeCDP ウォームプール、X/Firecrawl 取得レーン、研究ワークパッケージ事前検査、時間窓・エラー帰属の強化とホットパス高速化。 |
| **v2.30.2** | DeepSeek Search 3モダリティ対応、Keenable クラウド取得・キーレスフォールバック再編、X Article 本文復元と Guest GraphQL 予備経路、`site:`/日付窓キャッシュ分離、ホットパス高速化とセキュリティ強化。 |
| **v2.30.1** | **What's New**: |
| **v2.30.0** | **What's New**: |
| **v2.29.0** | Noise-gate relevance weighting and baseline-language coverage, PDF p |
| **v2.28.0** | Bundled `argo-rank` v2 ranking engine, 60-case MECE evaluation gate, |
| **v2.27.0** | Major DSH plugin & workbench upgrade (domain packs, hotspot & watch  |
| **v2.26.0** | Smarter default source routing with cold-start exploration, full-tie |
| **v2.25.0** | Faster concurrent MCP and daemon paths, deterministic parallel wide- |
| **v2.24.0** | Faster cached calls, quarantined sources stay out of auto-routing. |
| **v2.23.0** | Fetch scores the full page, and industry research shares one offline |
| **v2.22.0** | **Default in-process two-pass contrastive reranking, fail-closed con |
| **v2.21.0** | **Budget-bounded execution, domain-aware BM25 relevance, staged deep |
| **v2.20.0** | **Reliability over expansion: zero new sources, honest reporting end |
| **v2.19.0** | **What's New**: |
| **v2.18.0** | `--agent`・`--intent` ルーティング、統一 `fetch_dispatch`、`local-seek` シンボル精読と Workbench 連携、`@OMSociety` コミュニティ PR 4件統合（Zhihu 指定回答取得・X キーワード検証とフォールバック・画像メタデータ保持・ロック初期化修正、314ソース） |
| **v2.17.0** | クエリ演算子ネイティブプッシュダウン、4状態認証と `ego-search` ペーシング制御、決定論的根拠アンカー、Workbench デイリーホットトピックと TCP ループバック保護（313ソース） |
| **v2.16.0** | DSH Argo Workbench UI、CLI 4段階検証パイプライン、`linux.do` + Keenable 無料チャネル（312ソース）、Jina キー不要フォールバック、並行・キャッシュ制御強化 |
| **v2.15.0** | Zhihu フルチェーン、証拠レイヤー権威透過、キー不要セマンティックフォールバック、MCP 汎用コネクタ（`type: mcp`）、ルーティング ゼロベース評価、311 ソース |
| **v2.14.1** | ソースアーキテクチャのスリム化、MCP 3+1 ツール統合と互換エイリアス、304 ソース対応、`secret_guard.py` 機密マスキング |
| **v2.14.0** | パーサー層統合、300 ソース到達、バッドケース台帳ループ |
| **v2.13.0** | ドキュメント統合、22 ステートマシン SSOT、ディスパッチ待機改善 |

<details>
<summary>v2.32.0 リリース概要・機能サマリー</summary>

### 現時点の能力概要（v2.32.0）

v2.32.0 では HTTP 条件付き再検証（`ETag` / `Last-Modified` → `304`）、`watch check` の差分サマリーおよび全 `fetch` 出力への `token_estimate` を追加し、ORCID / Semantic Scholar / OpenAlex / arXiv を横断する著者別文献インデックス `argo author` を新設しました。広域リサーチと DSH プラグインに CliffordNet 幾何代数マルチトラック相互作用と役割分担チームを導入し、検索演算子とスコープ継承を左シフト統合、購買意思決定・価格履歴補完（28/40 → 40/40）と店舗主体検証ルーティングを強化、`monid` サブスキルを追加し、キャッシュ・ポリシー・引用検証・Cordis（#103）の不整合を一括修正しました。

v2.31.0 では採用検索を `argo search` の一級ドメインにし（`--intent job` または自動判定、30 分キャッシュ、他ドメインと同じ納品契約。「AI工程师 上海 招聘」の公式一次情報と構造化項目 0/5 → 5/5、total 5 → 83）、30+ のキー不要な公式採用ソースを追加しました（「AI工程师 上海」ルーズモード 49 → 116 件、+136.7%、「护士 伦敦」2.24 s → 1.39 s、−38%）。WeChat 公式アカウント検索は実記事を返し（top5 の実記事 0/5 → 4~5/5）、アニメ・化学・車両には公式キー不要ソース（AniList、ChEMBL、NHTSA）を追加、エンジン効果スタンプと `read-only` / `staged` / `workspace` のサンドボックス方針（`ARGO_EFFECT_PRESET`、既定 `staged`）を導入し、LLM 不要の決定的な証拠ベンチマークを追加しました（平均 0.663 → 0.8958）。30 問六ドメインベンチマークの deep モード Top-5 通過率は 26/30 → 29/30、p95 9,219 ms → 5,932 ms、ローカル文書インデックスは −49.6%、正常な技術文書の誤検出は 8/15 → 0/16 です。

v2.30.3 では再構築可能な Markdown 文書インデックスを `argo seek` に統合（重複ルート切替 66–80 ms → 1.60 ms、中国語非連続語の再現率 20% → 100%、重複スキャン −29.5%）、任意有効の Blood 読み取り専用ブラウザ取得バックエンド（`ARGO_FETCH_BROWSER=blood`）、匿名 ChromeCDP ウォームプールと任意レンダーキャッシュ、X 閲覧/バッチと Firecrawl 取得レーン、研究ワークパッケージのゼロ I/O 事前検査と段階間重複排除（物理クエリ 7 → 4、−42.9%）を追加しました。日付演算子・時間窓・エンジンエラー帰属を強化し、`argo seek` 中央値 193.9 ms → 105.7 ms（−45.5%）、デーモン単一インスタンスロック、16 MiB レスポンスキャッシュ上限、接続プール淘汰も導入しています。

v2.30.2 では DeepSeek Search の 3 モダリティ（テキスト・テキストから画像・画像から画像）とネイティブ演算子に対応し、Keenable クラウド L1 取得と REST JSON キーレス検索（信頼性・キー有無に基づく段階再編と YouTube フォールバック含む）を追加しました。X Article 本文の復元（`tweet` で `0 → 1,102` 文字、`fetch` で `528.5 ms` / `1,275` 文字）、スレッド順序と自己返信分類の修正、Guest GraphQL フォールバック、複数 `site:`/パス下押しと日付窓キャッシュ分離、フィンガープリント `91.6%` 高速化・RSS 書き込み増幅 `85.2%` 削減、MCP SSRF 防御と `ARGO_NO_CACHE=y` 統一バイパスも実施しています。

v2.30.1 では、HTTP・ブラウザ/クラウド経路・WeChat 多段フォールバック（Sogou 含む）・早期終了チャネルへ総予算を一貫適用（モノトニック時計下で `1.0s` に丸められていた回帰も修正）し、空本文の偽成功やクエリ過長/ローカル予算切れによる誤サーキットブレークを防止しました。中国語/混在数式の正規化と日本語を含む海外天気ルーティング、DSH `0.4.0-alpha.1` 対応、オフライン HTML レイアウト刷新、UTF-8 パイプ処理統一（@OMSociety に感謝、#94/#95）、タグ前 Linux CI 検証を追加しています。

v2.30.0 では Kaze v2 Playwright MCP への対応（1 回の呼び出しで遷移・待機・抽出・壁検知、副作用ゼロの socket 検出）と Xiaohongshu/Bilibili 抽出の修正を実施し、`ARGO_PAID_SEARCH=off` 時にニュース意図（CLI/MCP）が無料ニュース優先ルートへフォールバックするよう修正しました。学術検索の強化（強識別子解決・フィールド検証・会場ランク）、ルーティング精度改善（46% → 75%）、`argo site`・`argo stats domains`・`argo mcp test`・`argo mcp inject --dry-run` を追加（@OMSociety に感謝、#87/#88/#91/#92）。

v2.29.0 は結果品質とツール契約を締めます。ノイズゲートは判別語を重視し、英語と中国語のクエリも対象になりました。`argo_fetch` は PDF のページ範囲とパスワードに対応し、MCP ツールにはアノテーションが付き、厳格な Schema が未知パラメータを拒否します。取得は表を完全に保持し、古いアーカイブは再取得されます。書籍ランキングには権威度の下限が追加され（18 件のゴールデンセットは満点）、高速ゲートは 8 分割並行になりました（実測約 36.5 秒から 19.8 秒へ）。

v2.28.0 は既定で有効な `argo-rank` v2 ランキングエンジン（`ARGO_RANK_V2=1`）を同梱し、意図口径の融合・五次要因リランキング・通稿折りたたみに対応しました。コード検索（`argo code qa|doc|snippet`）、五状態の機能台帳、拡充したソースカタログ（`nbs_stats` 復旧と `local_bing_news` 有効化）、DSH `0.3.0-rc.3` 対応、既定 6 個の正規ネイティブツールも追加しています。

v2.27.0 では DSH ワークベンチを大幅刷新し（汎用・学術・業界/企業・技術/開発・スポーツの 5 領域パック、デイリー注目・継続ウォッチレーダー、ネイティブ会話埋め込み、即時初回描画、DSH `0.3.0-rc.2` 対応と `argo mcp inject|undo|status --cua` 連携）、`selectolax` による HTML SERP 解析（16.6〜17.3 倍高速化）とアンチボット判定（22.9〜34.5 倍）を `fast` プロファイルへ統合し、破損 HTML 向け `trafilatura` フォールバック（`ARGO_TRAFILATURA_FALLBACK`）を追加しました。さらに `outcome`/`truncated` 誠実エンベロープ契約、明示的 Grok ネイティブ検索（`grok_x`/`grok_web`）、`ego-search` の Tier-0 直接 API と 11 AI ウェブ基盤並列検索（`--compact`）、5 言語設定 UI（`--lang`/`ARGO_UI_LANG`）、キャッシュ応答 2.95 ms 化、共通ウォールクロック予算、フェイルクローズ伏字化、Windows CI と MCP 子プロセス stdin 隔離を実装しました（@OMSociety・@Claude Code、PR #75〜#79/#81 に感謝）。

v2.26.0 では統合ソース選択をデフォルト有効化し（`ARGO_ROUTER_V2=on`・コールドスタート探索 `ARGO_SELECT_UCB=0.10`・`argo stats router-shadow`・ルートキャッシュ自動失効）、ログイン不要の X/Twitter 検索 `x_nitter`、Crawl4AI クラウドレンダリング（`CRAWL4AI_API_KEY`・`ARGO_FETCH_CRAWL4AI`）とコスト順 L1–L3 ホスト記憶（SPA 再取得 171.3 ms / 3 回 → 64.6 ms / 1 回）、本文 2 系統配信 `content_fit`（`ARGO_FETCH_DUAL_TRACK`）、情報利得によるクロール適応停止、ホストキャッシュ付きスキーマ駆動抽出（`argo extract --schema-file`/`--describe` および `fetch` 自動付与）、研究レポートの引用再現率・適合率と独立一次クラスタ被覆判定、デーモン標準自動起動（`ARGO_DAEMON`）と `argo runtime` 診断、`finance`/`legal` 長文クエリ向け BM25 関連度、DSH `0.3.0-rc.1` 対応を追加しました。

v2.25.0 では MCP `tools/call` を 8 スレッド並列多重化に刷新し（実測 6 並列 120 ms が >=720 ms 直列から 126.4 ms へ 5.70x）、リロード前の進行中リクエスト排空と DSH プラグインでの単一タイムアウト分離を実装しました。さらに 4 プリセット（`industry`、`tech`、`academic`、`general`）対応の決定論的並列 `argo wide-research run`・MCP `argo_research(mode="wide")`・DSH `execution_mode="fast"`、キー不要の Open-Meteo 大気質実測カードと 5 件構成の DOI 引用グラフ、鮮度検証と ripgrep 自動フォールバック付きのクロスプラットフォーム疎候補ローカル索引、MCP `tools/call` 許可リスト強制、一括クォータ判定と通貨付き量級単位換算、および Windows クロスプラットフォーム修正を取り込みました（Issue #64・#66・#67・#68、PR #65・#69・#70・#71；@OMSociety に感謝）。

v2.24.0 はキャッシュ済みのプラグイン呼び出しとコールドスタートを速くします。プラグインのキャッシュ検索は中央値 91.48 ms から 0.37 ms、clarify は 41.12 ms から 0.33 ms、空の状態ディレクトリでの clarify は 549.6 ms から 42.1 ms、MCP 1 往復は 72 ms から 34 ms になりました。契約失敗が続いて隔離されたソースは自動ルーティングに入りません。独自ソースはユーザーエンジンディレクトリ（`ARGO_USER_ENGINES_DIR` で変更可）に置くか、`argo engine add --from-mcp` / `--from-curl` で下書きします。合成ソースは明示指定だけです。コマンドラインはロック済みの管理環境を優先し、`ARGO_NO_MANAGED_VENV=1` で自動作成を止めます。任意の加速クライアントは `cc -O2 -o bin/argo-fast bin/argo-fast.c` です。未コンパイルなら動作は変わりません。

v2.23.0 は長い取得をその回の全文で採点します。80 字の交付窓で 0.91 の合格ページが 0.28 になって失敗扱いになった経路は止まります。交付窓の外の注入は本文アーカイブに入らず、検出器が失敗したときは隔離します。`argo fetch --max-chars` の正の値は最低 500 字を返します。`0` は上限なしのままです。業界調査は `argo-wide-research --preset industry` で、コマンドラインと DSH プラグインが同じ 4 トラックを使います。反証または数量の根拠が欠けると結論の上限は medium、揃っていれば high のままです。`--write-html` はスクリプトをエスケープした単一のオフラインページを書きます。fast は `ARGO_STRAGGLER_GRACE_S` 未設定時、結果が出た後の待ちを 1.5 秒から 0.5 秒に変えます。auto と deep は 1.5 秒のままです。`argo search --yaml` は実クエリ 8 件で平均 3604 バイトから 2713 バイトになりました。意味証拠は `ARGO_SUBQ_API_KEY` で SubQ Snap に切り替えできます（既定は gemini）。ローカルのアウトラインは、実際の outline 呼び出しが解析できる行を返したときだけ構文ツールを有効にします。DSH の追問履歴はホストが求める出典を付けます（Issue #63）。

v2.22.0 では追加ネットワーク I/O なしのプロセス内 2 パス対照リランキング（`ARGO_LOOP_RERANK`）を既定有効化（BEIR 285 件で 6/6 全グループ正の利得、一般検索最大 +3.70 pts nDCG@10、学術 BM25 上でさらに +2.08 pts、オーバーヘッド < 1 ms/query；`ARGO_LOOP_RERANK=0` で解除可、旧 `ARGO_ADAPTIVE_TAIL` を廃止）、検索結果のタイトル・スニペット・要約に fail-closed コンテンツ安全ゲートと文単位の文脈ダウングレードを導入し技術解説・設定記事の誤検知を解消しました。さらに `argo-wide-research` に引用文バインディング（`--cite-bind`）と既定オンのソース独立性監査を CLI・DSH プラグイン共通で追加し、半開状態サーキットブレーカーの空結果スタック修正、スキップと実失敗の帰属分離、ログ schema v2 既定 PII 脱敏（失敗時拒否書き込み）と評価トラフィック隔離、期限切れキャッシュ更新失敗時の旧キャッシュフォールバックを反映しています（@Cursor・@Claude Code に感謝）。

v2.21.0 ではウォールクロック予算ゲートを接続層とサブプロセス層まで徹底（多段リダイレクト・接続プール再利用・RSS・curl・リダイレクト解決・JS チャレンジ再試行・ローカル検索フォールバック・MCP stdio を網羅）、学術・医学ドメインでコーパス級 BM25（`ARGO_RELEVANCE_BM25`、SciFact +17.8% / NFCorpus +2.3%、アンカー保護付き）を既定有効化し、質問種別ごとの段階的ディープリサーチ、キー不要ソース 2 件（`youtube` / `appstore`、計 316 ソース）、CLI・MCP 共通の `content_trust`・`next_actions`・`grounding_delta` を追加しました。さらに金融ドメインの地名誤判定修正（1 件 → 5–8 件）、ポリシー連動キャッシュ、DSH プラグイン PR #61/#62（@OMSociety に感謝）、Official MCP Registry 向け `mcpName` を反映しています。

v2.20.0 は新規ソースを追加せず、能力拡張から基盤の可用性と「正直な報告」へ重心を移しました：確定的に失敗したエンジンはリカバリ計画で自動スキップ（同一条件の実測で 32.7 秒 0 件 → 0.6 秒 5 件）、サーキットブレーク中のエンジンは日次上限付きプローブ階段（5 分 → 15 分 → 1 時間 → 6 時間 → 毎日）で自動復旧（修正前は最大 19 日間停滞の実測あり）、残高枯渇エンジンは段階的バックオフしチャージ後に自動再開。ドキュメントページの本文抽出が半分以上を黙って落とす問題を修正（実ページ 23 件で抽出量 ×1.25–×2.96、後退なし）、検索使用ログを全レコード脱敏に強化、深層リサーチに定足数ストラグラー打ち切りと明示的な Unresolved セクションを追加、外部 PR #59 を取り込み貢献者クレジットのリリースゲートを新設（@antonio-amore-akiki と @OMSociety に感謝）。

v2.19.0 では Agent 向けコンパクト YAML 出力（`argo search --yaml`、サイズ 39.8%–46.7% 削減）とオフライン `--schema` を追加し、ローカルコード検索で識別子展開（`ARGO_LOCAL_FTS=1`、0.55ms ヒット）、コア定義優先順位付け、`--block` ワンホップ範囲取得（所要時間 -47.5%）、構文ベース構造検索（`ast-grep` 任意対応）を実現しました。さらに `argo table` 読み取り専用 SQL 分析・ローカル画像検索（`ARGO_LOCAL_IMAGE=1`）・ホットトピック検索修正・DSH プラグインの安定化（`plugin-fast-adapt` 継続最適化）を反映しています。

v2.18.0 では Agent 向けエントリーポイント・専用 URL 取得・コミュニティ由来の SNS 検索を統合強化しました。`--agent` と `--intent` ルーティング（`intent_router.py`）、WeChat・X・arXiv・PDF を自動振り分けする `fetch_dispatch.py`、`local-seek` の `--outline` 範囲表示と `--symbol-body` 直読および Workbench 直結（`local-inspect`・`note-study`）、L2 変更検知テスト選択（`affected_tests.py`）を追加。さらに `@OMSociety` 氏による 4 件のコミュニティ PR（#52/#53/#54/#55：Zhihu 指定回答の本文・ページング要約取得、X キーワード検索検証と単体ポスト補完（313→314）、agent 出力での画像メタデータ保持、DSH 状態ロックディレクトリ初期化修正）を原作者署名付きで取り込みました。

### v2.32.0: **What's New**:

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.31.0: 採用検索を `argo search` の一級ドメイン化（30+ の公式キー不要ソース）、WeChat 公式アカウントの実記事検索、アニメ/化学/車両の公式直結ソース、効果サンドボックス方針、証拠ベンチマーク

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.3: 文書インデックスと \`argo seek\` 統合、Blood ブラウザ、X/Firecrawl レーン、研究事前検査、ホットパス高速化

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.2: DeepSeek Search 3モダリティ対応、Keenable クラウド取得、X Article 本文復元、キャッシュ分離と高速化

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.1: **What's New**:

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.0: **What's New**:

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.29.0: Noise-gate relevance weighting and baseline-language coverage, PDF page/password

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.28.0: Bundled `argo-rank` v2 ranking engine, 60-case MECE evaluation gate, code search

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.27.0: Major DSH plugin & workbench upgrade (domain packs, hotspot & watch radar, nativ

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.26.0: Smarter default source routing with cold-start exploration, full-tier host-aware

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.25.0: Faster concurrent MCP and daemon paths, deterministic parallel wide-research wit

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.24.0: Faster cached calls, quarantined sources stay out of auto-routing.

See [v2.24.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.23.0: Fetch scores the full page, and industry research shares one offline report.

See [v2.23.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.22.0: **Default in-process two-pass contrastive reranking, fail-closed content securit

See [v2.22.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.21.0: **Budget-bounded execution, domain-aware BM25 relevance, staged deep research, a

See [v2.21.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.20.0: **Reliability over expansion: zero new sources, honest reporting end to end** — 

See [v2.20.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.19.0: **What's New**:

See [v2.19.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.18.0：Agent エントリー統一 + `fetch_dispatch` + コミュニティ PR（#52–#55）

詳細は [v2.18.0](docs/CHANGELOG.md) をご参照ください。

### v2.17.0：クエリネイティブ下押し + 認証・根拠強化 + Workbench デイリーホットトピック

詳細は [v2.17.0](docs/CHANGELOG.md) をご参照ください。

### v2.16.0：Argo Workbench UI + CLI 4段階検証 + ソース・並行制御強化

詳細は [v2.16.0](docs/CHANGELOG.md) をご参照ください。

### v2.15.0：Zhihu フルチェーン + 証拠レイヤー権威透過 + MCP コネクタ

詳細は [v2.15.0](docs/CHANGELOG.md) をご参照ください。

### v2.14.1：アーキテクチャのスリム化 + MCP 3+1 ツール + セキュリティ編集

詳細は [v2.14.1](docs/CHANGELOG.md) をご参照ください。

</details>

---

> 良い検索は、もっと多く見せることではない。自信を持って結論できること——そしてまだ結論してはいけないときを知ることだ。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)"
      srcset="https://api.star-history.com/svg?repos=taxueseek/argo&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)"
      srcset="https://api.star-history.com/svg?repos=taxueseek/argo&type=Date" />
    <img alt="Star History Chart" width="560"
      src="https://api.star-history.com/svg?repos=taxueseek/argo&type=Date" />
  </picture>
</p>

Argo がより確かな結論を下す助けになったなら、[Star](https://github.com/taxueseek/argo/stargazers) を押して、より多くの人に届けてください。
