<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Argo: unified search and evidence verification for AI agents across hundreds of sources and 18 languages">
</p>

<p align="center">
  <strong>English</strong> ·
  <a href="README.zh.md">中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> ·
  <a href="#why-argo">Why Argo</a> ·
  <a href="#query-shaped-routing">Routing Proof</a> ·
  <a href="#how-it-works">How It Works</a> ·
  <a href="#ai-search--sub-skills">AI Search &amp; Sub-skills</a> ·
  <a href="#dsh-plugin">DSH Plugin</a> ·
  <a href="#docs--changelog">Docs</a>
</p>

<p align="center">
  <a href="https://github.com/taxueseek/argo/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/taxueseek/argo?style=social"></a>
  <a href="https://www.npmjs.com/package/argo-search"><img alt="npm downloads" src="https://img.shields.io/npm/dm/argo-search?color=cb3837&label=npm%20downloads"></a>
  <a href="https://skills.sh/taxueseek/argo"><img alt="skills.sh" src="https://img.shields.io/badge/skills.sh-argo-black"></a>
  <a href="https://glama.ai/mcp/servers/taxueseek/argo"><img alt="taxueseek/argo MCP server" src="https://glama.ai/mcp/servers/taxueseek/argo/badges/score.svg"></a>
  <img alt="license" src="https://img.shields.io/badge/license-Apache_2.0-blue">
  <img alt="python" src="https://img.shields.io/badge/python-3.9+-green">
  <img alt="version" src="https://img.shields.io/badge/version-2.32.0-informational">
  <img alt="engines" src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Ftaxueseek%2Fargo%2Fmain%2Fassets%2Freadme%2Fcounts.json">
  <img alt="mcp" src="https://img.shields.io/badge/MCP-15%20tools-purple">
</p>

> **Part of the [taxueseek](https://github.com/taxueseek) skill suite**: [plainspoken-writing](https://github.com/taxueseek/plainspoken-writing) (AI-tone removal) · [session-digger](https://github.com/taxueseek/session-digger) (cross-agent memory) · [taxue-invest](https://github.com/taxueseek/taxue-invest) (investment research) · [taxueskills](https://github.com/taxueseek/taxueskills) (decision framework) · [taxue-creative-style](https://github.com/taxueseek/taxue-creative-style) (illustration styles) · [ime-lexicon](https://github.com/taxueseek/ime-lexicon) (IME lexicon toolkit).
>
> **DeepSeek Harness (DSH) plugins**: [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt) (plugin upgrade checker) · [dsh-files](https://github.com/taxueseek/dsh-files) (folder upload &amp; document parsing) · [taxue-dsh-artisan](https://github.com/taxueseek/taxue-dsh-artisan) (visual creation) · [dsh-plugin-guard](https://github.com/taxueseek/dsh-plugin-guard) (pre-install audit).
>
> **Antigravity plugin**: [agy-tune](https://github.com/taxueseek/agy-tune) (anti-context-bloat &amp; ~4.5 ms slice guard; pairs with Argo's compact outputs).

**Argo** is an open-source **local + web search**, web-fetch, and evidence-verification engine **purpose-built for AI agents**. It runs out of the box inside **XiaoDou (小豆), Grok bot, Claude Code, Codex, Cursor, WorkBuddy, Antigravity, DeepSeek Harness (DSH)**, and any CLI / MCP / Skill host—routing across **hundreds of web sources** in **18 languages** plus **local files &amp; code (`local-seek`)**, falling back to keyless engines when API keys are absent, and verifying facts from full page text.

> **For AI Agents &amp; Quick Sharing (Agent-First Search)**
> - **Runs in**: XiaoDou (小豆), Grok bot, Claude Code, Codex, Cursor, WorkBuddy, Antigravity, DeepSeek Harness (DSH), and any MCP / CLI agent runtime.
> - **Dual Search**: Unified **local search** (`local-seek` for local files, notes, and code) + **web search** (18 languages, domain routing, full-page `--verify`).
> - **Built for Agent Context**: Self-describing offline flags (`argo search --schema`), lossless compact `--yaml` / `--agent` output (40%+ fewer tokens), and 15 MCP tools for zero-guesswork discovery and invocation.
> - **One-line install / share**: `npx skills add taxueseek/argo` (Skill) · `npx -y argo-search` (MCP)

---

## Quick Start

Zero-config works out of the box (API keys are optional). Pick your client:

- **Claude Code (MCP)**:
  ```bash
  claude mcp add argo -- npx -y argo-search
  ```
- **Agent Skill (`skills.sh` — Claude Code, Cursor, Codex, Antigravity)**:
  ```bash
  npx skills add taxueseek/argo
  # Or install all 3 standalone Skills (argo, argo-wide-research, local-seek):
  npx skills add taxueseek/argo --full-depth --all
  ```
- **Cursor / Windsurf / LibreChat (`mcpServers` JSON)**:
  ```json
  {
    "mcpServers": {
      "argo": { "command": "npx", "args": ["-y", "argo-search"] }
    }
  }
  ```
- **Local CLI (recommended for long-term local use)**:
  ```bash
  curl -fsSL https://raw.githubusercontent.com/taxueseek/argo/main/scripts/install.sh | bash
  # Windows (PowerShell): irm https://raw.githubusercontent.com/taxueseek/argo/main/scripts/install.ps1 | iex
  # or via npm: npm install -g argo-search
  ```
- **DeepSeek Harness (DSH) Plugin**:
  ```bash
  dsh plugin --profile web add "github:taxueseek/argo#main&path:packages/dsh-plugin"
  ```
- **Bundled ranking engine**: [`argo-rank`](https://github.com/taxueseek/argo-rank) ships with Argo (repository, Skill directory, npm package, and Python wheel/sdist) and is enabled by default (`ARGO_RANK_V2=1`); no separate `pip install argo-rank` is needed. Installing only the Skill still requires the CLI/runtime prerequisites below.

<details>
<summary>Verify installation, requirements &amp; optional API keys</summary>

```bash
argo search "python asyncio error handling" --verify 2 --json --fields agent
argo search --list-engines
```

- Requires **Python 3.9+** (`pip install pyyaml`) and **Node.js 18+** (for `npx` / MCP entry). Optional extras live in `requirements-optional.txt` (source of truth: `pyproject.toml` `[project.optional-dependencies].full`); see the MECE matrix below for browser backends and login-state capabilities.
- Optional keys (`DEEPSEEK_API_KEY`, `ARGO_YUANBAO_API_KEY`, `ARGO_TAVILY_API_KEY`, `EXA_API_KEY`, `ARGO_METASO_API_KEY`, `ARGO_BOCHA_API_KEY`) improve quality when present and are skipped automatically when missing. See [docs/MCP_SETUP.md](docs/MCP_SETUP.md), [docs/ENGINE_CATALOG.md](docs/ENGINE_CATALOG.md), and [references/switches.md](references/switches.md).

</details>

---

## Why Argo

<p align="center">
  <img src="assets/readme/why-better.svg" width="100%" alt="Why Argo outperforms built-in search, single AI search APIs, and generic metasearch">
</p>

| Capability | Built-in Web Search | Commercial Search APIs (Tavily / Exa / Serper) | Argo |
| :--- | :--- | :--- | :--- |
| **Pricing &amp; Keys** | Tied to host quota | Paid per call; API key required | **Free &amp; keyless fallback** (optional keys boost quality) |
| **AI Search Aggregation** | Single host backend | Single vendor index | **Unifies keyless (`tavily_free`, `parallel_free`, `anysearch`) + BYOK (DeepSeek Search, Tencent Yuanbao/Hunyuan, Metaso, Bocha, Tavily, Exa)** |
| **Source Routing** | Single generic index | Generic web index | **Domain + 18-language routing** across academic, finance, code, news &amp; local files |
| **Fact Verification** | Snippet only | Snippet or raw chunks | **Built-in `--verify` &amp; `--numverify`** (fetches source &amp; scores credibility) |
| **Context Efficiency** | Verbose HTML/JSON | Raw chunks | **Agent-compact output** (`--fields agent` ~4.3 KB) |

---

## Query-Shaped Routing

<p align="center">
  <img src="assets/readme/proof-routes.svg" width="100%" alt="Argo query-shaped routing across finance, academic, code, and general domains">
</p>

Argo classifies each query by **domain and language** before dispatching, hitting first-party sources directly and triggering **early-stop** once consensus is reached:

- **Academic** → `arxiv`, `semantic_scholar`, `openalex`, `crossref`, `pubmed` (`--academic-deep`)
- **Finance &amp; Macro** → `sec_edgar`, `yahoo_finance`, `sina_quote`, `eastmoney`
- **Code &amp; Tech** → `stackoverflow`, `github`, `octen`, `context7`
- **AI Search** → `tavily_free`, `parallel_free`, `anysearch`, `deepseek_search`, `yuanbao`, `metaso`, `bocha`, `exa`, `tavily`, `you`
- **Deep Research** → `python3 scripts/research.py "topic" --depth deep --json` outputs a structured **dossier** (sources, coverage gaps, quality gates)

---

## Public Benchmarks (Smoke Baseline)

Argo includes a zero-LLM-judge, leak-guarded evaluator ([`tools/eval/public_search_bench.py`](tools/eval/public_search_bench.py)) covering **SimpleQA Verified** (EN) and **Chinese-SimpleQA** (ZH), with a live baseline recorded in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md):

| Benchmark | N | Leaks Dropped | Outcome | p50 / p95 | `gold_hit@1` | `gold_hit@10` | `ans_snip*@1` | `ans_snip*@10` |
|---|---:|---:|---|---|---:|---:|---:|---:|
| `simpleqa-verified` (EN) | 15 | 0 | `13 ok / 2 partial / 0 error` | 2.07s / 7.00s | 0.267 | 0.600 | 0.333 | 0.533 |
| `chinese-simpleqa` (ZH) | 15 | 1 | `12 ok / 3 partial / 0 error` | 1.76s / 3.31s | 0.000 | 0.133 | 0.667 | 0.867 |

> **Scope note (2026-12-21, `--mode auto -n 10`)**: `N=15` is a small smoke baseline, not a statistically significant ranking against full `N=463` leaderboards. `ans_snip*` is a strict lexical substring proxy (title + snippet), not an LLM judge. English top-1 precision (`gold_hit@1=0.267`) is a known optimization target. Multi-turn benchmarks such as `LoHoSearch` are used only as long-query robustness probes (routing & funnel invariants), not single-shot accuracy scores.

---

## How It Works

<p align="center">
  <img src="assets/readme/workflow.svg" width="100%" alt="Argo retrieval, RRF fusion, fetch degradation chain, and evidence scoring pipeline">
</p>

Ranking and evidence verification are powered by the bundled zero-dependency [`argo-rank`](https://github.com/taxueseek/argo-rank) library: caliber-weighted RRF, `LoopCD` five-dimensional reranking, source-independence clustering, and numeric grounding live as reusable pure-Python operators. It ships with Argo and is enabled by default (`ARGO_RANK_V2=1`), and can also be used standalone.

### Evidence Scoring (Selection × Absorption)

Search engines optimize for clicks; agents need **verifiable facts**. Argo scores every candidate along two orthogonal axes:
- **Selection**: domain authority, consensus across engines (`RRF`), freshness, and SERP-shell rejection (blocks `baidu/s` and `sogou/link` redirect stubs from posing as primary sources).
- **Absorption**: actual readable density after fetching the full page (`--verify N`) and numerical cross-checking (`--numverify N` for prices, financials, and dates).

### Budget Modes (`--mode`)

| Mode | Behavior | Best for |
| :--- | :--- | :--- |
| **`fast`** | Free + local `local_*` engines only, zero API spend | High-frequency agent lookups |
| **`auto`** | Cost-aware default: free first, escalates to keyed sources when needed | Daily coding &amp; general research |
| **`deep`** | Broad multi-source fan-out, disables early-stop, pairs with `--verify` | High-stakes finance, legal, academic dossiers |
| **`budget`** | Strict daily/monthly quota caps with local fallback | Unattended batch &amp; cron workflows |

---

## Security &amp; Privacy by Default

Web retrieval touches untrusted pages and third-party endpoints. Argo enables five practical safeguards out of the box:

- **No plaintext secrets or PII leaks**: API keys live in `~/.config/argo/env` (`0600`), logs and errors automatically scrub secrets and PII, and `--from-curl` / custom HTTP probes convert auth headers into `{ARGO_*_API_KEY}` placeholders instead of storing raw tokens.
- **SSRF protection**: All HTTP search, fetch, and Streamable HTTP MCP calls block `localhost`, private networks, and cloud metadata endpoints by default.
- **Prompt-injection isolation**: Search snippets and fetched pages run through fail-closed content-security checks; text outside the delivery window is never archived or exposed to offset reads.
- **Safe defaults for high-privilege &amp; custom extensions**: Private URL access, recompute execution, and login-session `argo-search` are off by default; custom API/MCP specs live outside the repo in `~/.config/argo/engines/` (`0600`, `explicit_only: true`) so upgrades stay clean and unverified sources never enter automatic routing.

See [docs/SECURITY.md](docs/SECURITY.md) for the full security model, controls, and history.

---

## Dependencies, Browser Backends &amp; Login-State Capabilities (MECE)

Five mutually exclusive, collectively exhaustive layers cover every runtime dependency, browser backend, and authentication lane:

| Layer | Component / Entry | Prerequisite | Default &amp; Missing Behavior | Best For &amp; Safety Boundary |
| :--- | :--- | :--- | :--- | :--- |
| **Runtime Core** | CLI / pipeline / MCP | Python 3.9+ (`pyyaml`); `argo-rank` bundled (`ARGO_RANK_V2=1`); Node.js 18+ (`npx` only) | Required | Zero-key search, evidence verification, local retrieval |
| **Optional Python** | `requirements-optional.txt` (SoT: `pyproject.toml` `full`) | `curl_cffi`, `brotli`, `beautifulsoup4`, `selectolax`, `trafilatura`, `pymupdf`, `pdfplumber`, `pypdfium2`, `openpyxl`, `duckdb`, `rapidocr`, `rapidfuzz`, `python-jobspy`, `numpy` (macOS) | Optional; lazy fallback per function | TLS fingerprinting, fast HTML parsing, PDF/OCR, table SQL, job search |
| **Browser: CDP** | Default `ChromeCDP` (`chrome_cdp.py`) | Local Chrome / Chromium | Default backend; chain continues on failure | Interactive `actions` and `argo auth` logged-in fetch (always routes to CDP) |
| **Browser: Blood** | `ARGO_FETCH_BROWSER=blood` (`fetch_blood.py`) | `blood-browser` binary (`PATH` or `ARGO_BLOOD_BIN`) | Optional; off by default | Public read-only rendering, `-j N` batch, loopback warm pool (~0.5 ms engine latency). **Pre-alpha unaudited TLS: no login, no cookies, no `--insecure`** |
| **Browser: ego** | `ARGO_FETCH_BROWSER=ego` (`fetch_ego.py`) | `ego-browser` binary (`PATH`) | Optional; off by default | Public read-only task-space fetch; no profile isolation or actions contract |
| **Login-State: Fetch** | `argo auth login\|status\|logout` | Local Chrome + per-host isolated profile | `ARGO_AUTH_FETCH` on by default (`=0` disables) | Authenticated page fetch **always via Chrome CDP**; 4-state wall detection (`handoff_required=true`, non-retryable, uncached) |
| **Login-State: Search** | `argo argo-search` (alias `argo ego-search`) | Real browser session | **Off by default** (explicit enable required) | Logged-in vertical search (Zhihu, Xiaohongshu, WeChat Official Accounts) |
| **Optional API Keys** | `~/.config/argo/env` (`0600`) | `DEEPSEEK_API_KEY`, `ARGO_YUANBAO_API_KEY`, `ARGO_TAVILY_API_KEY`, `EXA_API_KEY`, `ARGO_METASO_API_KEY`, `ARGO_BOCHA_API_KEY`, `ARGO_FIRECRAWL_API_KEY`, etc. | Optional; skipped automatically when absent | Higher search/fetch recall (full switch reference: [references/switches.md](references/switches.md)) |

---

## AI Search &amp; Sub-skills

### Skills &amp; Internal Modules

Argo exposes **3 orthogonal Skills** (`argo`, `argo-wide-research`, `local-seek`) and bundles **3 internal pipelines** under `sub-skills/` driven via CLI flags or fallbacks:

| Module | Type | Capability |
| :--- | :--- | :--- |
| **argo-wide-research** | Standalone Skill | Multi-track parallel deep research &amp; forensics orchestration with citation ledger and quality gates |
| **local-seek** | Standalone Skill | Hybrid BM25F rerank + FTS5 + fzf search for local notes, markdown, and code (`argo seek`) |
| **local-search** | Internal Pipeline | 30 zero-cost local aggregation engines (`--local-first`) |
| **argo-search** | Subcommand (`argo argo-search`; legacy alias `argo ego-search`) | Real-browser logged-in search for Zhihu, Xiaohongshu, WeChat Official Accounts (off by default) |
| **js-run** | Internal Pipeline | Sub-millisecond headless JS execution for environment probes and pure-compute pages |

### MCP Tools

`argo_search`, `argo_local_search`, `argo_local_read`, `argo_recompute`, `argo_research`, `argo_evidence`, `argo_clarify`, `argo_fetch`, `argo_crawl`, `argo_screenshot`, `argo_preflight`, `argo_answer`, `argo_watch`, `argo_cite`, `argo_code`. PDF, structured extraction, social and job search are modes of `argo_fetch` / `argo_search`, not separate tools.

---

## DSH Plugin

Argo ships a first-class **DeepSeek Harness (DSH)** plugin (`@taxueseek/argo-dsh`)—continuously adapted and audited against the latest DSH host releases via [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt) (upgrade scanning, breaking-change checks, and defensive code review)—with three invocation channels from one capability set:
1. **MCP tools** (full bundle; default MCP surface exposes 4 core tools, set `ARGO_MCP_TOOLS=all` for the full set).
2. **Search + `wide_research` parallel orchestration** (subpackage).
3. **Host `web_search` / `web_fetch` seam replacement** (requires explicit provider pin in the web profile; see [packages/dsh-plugin/README.md](packages/dsh-plugin/README.md)).

The built-in **Argo Search & Intelligence Workbench** provides a browser UI with 5 search modes (Web Search, Hot Topics, Deep Research, Local Search, Scheduled Search), adaptive home suggestions, a side-by-side verified evidence panel, **zero-iframe embedded DSH native sessions**, and a **local-first Intelligence Hub** (incremental URL-deduped topic tracking, customizable daily digest synthesis, company dossier vault, and multi-company peer comparison—all archived as searchable local Markdown with zero external platform lock-in). The streamlined settings UI exposes **19 native first-class tools**, **41 behaviour switches**, and shares DSH's native `DEEPSEEK_API_KEY` credential store with zero plaintext echoing:

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/workbench-home.webp" width="100%" alt="Argo Workbench home with 5 modes, adaptive suggestions, and theme cards"><br>
      <sub><b>Argo Workbench — Home</b>: 5 search modes, adaptive suggestions &amp; specialized theme cards</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/workbench-evidence.webp" width="100%" alt="Argo Workbench results with side-by-side verified evidence and local-seek line citations"><br>
      <sub><b>Argo Workbench — Evidence View</b>: structured synthesis + verified source &amp; line-level citations</sub>
    </td>
  </tr>
</table>

<table>
  <tr>
    <td align="center" width="33%">
      <img src="assets/readme/settings-tools.webp" width="100%" alt="DSH Tools settings tab"><br>
      <sub><b>Settings — Tools</b> (19 native tools)</sub>
    </td>
    <td align="center" width="33%">
      <img src="assets/readme/settings-engines.webp" width="100%" alt="DSH Engines settings tab"><br>
      <sub><b>Settings — Engines</b> (40 switches &amp; quotas)</sub>
    </td>
    <td align="center" width="33%">
      <img src="assets/readme/settings-keys.webp" width="100%" alt="DSH Keys settings tab"><br>
      <sub><b>Settings — Keys</b> (shared DSH store)</sub>
    </td>
  </tr>
</table>

### Antigravity + `agy-tune` Synergy

When running inside **Antigravity** (CLI &amp; Desktop), Argo pairs natively with [agy-tune](https://github.com/taxueseek/agy-tune) to keep long research and coding sessions fast and token-lean from both ends:
- **Upstream compression (Argo)**: `argo search --yaml` trims web payloads by **39.8%–46.7%** with lossless citations, `local-seek --block` returns exact function/section line ranges in one hop (**-47.5% latency**), and `--pointer-only` keeps full dossiers on disk.
- **Runtime guard (`agy-tune`)**: enforces targeted slice reads via a ~4.5 ms native C/Python `read_file` guard hook (250 lines / 32 KB cap, auto-clamp to 200 lines, 60 s dedup, instant `pause`/`status`) and Desktop allowlist routing, cutting peak multi-file investigation context by **44.8%** and cache reads by **62.9%** in A/B benchmarks.
- **End-to-end workflow & install**: use `argo seek --outline` / `--block` to locate exact lines upstream, let `agy-tune` guard every `read_file` call in runtime, and track session savings with `npx -y agy-tune audit`. Install: `npx -y agy-tune install` (or `agy plugin install https://github.com/taxueseek/agy-tune`).

---

## Docs &amp; Changelog

- [docs/ENGINE_CATALOG.md](docs/ENGINE_CATALOG.md) · [docs/MCP_SETUP.md](docs/MCP_SETUP.md) · [docs/ARGO_INTRO.md](docs/ARGO_INTRO.md) · [docs/为什么选择argo.md](docs/为什么选择argo.md) · [docs/CHANGELOG.md](docs/CHANGELOG.md)

| Version | Highlights |
| :--- | :--- |
| **v2.32.0** | **What's New**: |
| **v2.31.0** | Recruitment search in argo search with 30+ official key-free sources, real WeChat Official Account articles, anime/chemistry/vehicle direct sources, effect sandbox policy, and a deterministic evidence benchmark. |
| **v2.30.3** | Local Markdown document index merged into \`argo seek\`, Blood read-only browser backend, anonymous ChromeCDP warm pool, X browse/batch and Firecrawl lanes, research work-package preflight, time-window and engine-attribution hardening, and hot-path speedups. |
| **v2.30.2** | DeepSeek Search three-modality support, Keenable cloud fetch and keyless fallback tiering, X Article reconstruction and Guest GraphQL fallback, `site:`/date-window cache isolation, hot-path speedups, and security hardening. |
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
| **v2.18.0** | `--agent` switch &amp; `--intent` routing, unified `fetch_dispatch`, modular `local-seek` `--symbol-body`, plus 4 community PRs from `@OMSociety` (exact Zhihu answer fetch, verified X search &amp; fallback, agent image metadata, DSH lock fix; 314 sources) |
| **v2.17.0** | Native query operator pushdown, 4-state browser auth &amp; `ego-search` OS-locked pacing, deterministic evidence grounding, Workbench daily hotspots &amp; TCP loopback fence (313 sources) |
| **v2.16.0** | DSH Argo Workbench UI, direct 4-stage CLI verification, `linux.do` + Keenable free channel (312 sources), Jina keyless fallback, concurrency &amp; cache hardening |
| **v2.15.0** | Zhihu full chain, evidence-layer authority passthrough, keyless 3-tier semantic fallback, MCP generic connector (`type: mcp`), route zero-based domain scoring, 311 sources |
| **v2.14.1** | Architecture slimming, MCP 3+1 orthogonal tools + backward-compat aliases, 304 sources, fail-closed `secret_guard.py` redaction |
| **v2.14.0** | Parser layer consolidation, 300 sources, badcase ledger loop |
| **v2.13.0** | Documentation consolidation, 22-state-machine SSOT, dispatch tail grace |

<details>
<summary>v2.32.0 Release Summary &amp; Capability Snapshot</summary>

### Capabilities (v2.32.0)

v2.32.0 adds HTTP conditional revalidation (`ETag` / `Last-Modified` → `304`) with `watch check` incremental summaries and `token_estimate` across all `fetch` outputs, introduces `argo author` for author-level bibliography indexing across ORCID / Semantic Scholar / OpenAlex / arXiv, brings CliffordNet shifted geometric product interaction and role-based research teams to wide research and the DSH plugin, consolidates shift-left query operators (`filetype:`, `intitle:`, `inurl:`, `lang:`, `country:`, `after:`/`before:`, `-term`) with scope inheritance, upgrades shopping decision / China price-history completion (28/40 → 40/40) and store entity verification routing, adds the `monid` sub-skill, and closes cross-module cache, policy, citation-binding and Cordis (#103) gaps.

v2.31.0 makes recruitment a first-class domain in `argo search` (`--intent job` or auto-detection, 30-minute cache, same delivery contract; 「AI工程师 上海 招聘」 official first-hand and structured fields 0/5 → 5/5, total 5 → 83) and adds 30+ key-free official recruitment sources (「AI工程师 上海」 loose mode 49 → 116 results, +136.7%; 「护士 伦敦」 2.24 s → 1.39 s, −38%); WeChat Official Account search now returns real articles (top-5 real articles 0/5 → 4~5/5); anime, chemistry and vehicle recalls get official key-free sources (AniList, ChEMBL, NHTSA); every engine carries an effect stamp with a `read-only` / `staged` / `workspace` sandbox policy (`ARGO_EFFECT_PRESET`, default `staged`); and a deterministic LLM-free evidence benchmark lands (mean 0.663 → 0.8958). On a 30-question six-domain benchmark deep mode top-5 pass rate rises 26/30 → 29/30 with p95 9,219 ms → 5,932 ms; the local document index shrinks 49.6%; benign technical documentation is no longer flagged as data exfiltration (8/15 → 0/16).

v2.30.3 adds a rebuildable Markdown document index merged into `argo seek` (overlapping-root switching 66–80 ms → 1.60 ms, Chinese phrase recall 20% → 100%, duplicate scan −29.5%), an opt-in Blood Browser read-only fetch backend (`ARGO_FETCH_BROWSER=blood`), an anonymous ChromeCDP warm pool with opt-in render cache, X browse/batch and Firecrawl scrape lanes, and zero-I/O research work-package preflight with cross-stage dedup (physical queries 7 → 4, −42.9%); hardens date operators, time windows and engine error attribution; and cuts `argo seek` median latency 193.9 ms → 105.7 ms (−45.5%) with daemon single-instance locking, a 16 MiB response-cache cap and connection-pool eviction.

v2.30.2 expands DeepSeek Search into three mutually exclusive modalities (text with native operators, text-to-image, and image-to-image visual search); adds Keenable as a cloud L1 fetch lane and switches keyless search to REST JSON with reliability-based fallback tiering and YouTube fallback; reconstructs X Article bodies (e.g. `0 → 1,102` chars via `tweet`, `1,275` chars in `528.5 ms` via `fetch`), fixes thread ordering and author self-reply classification, and adds Guest GraphQL fallback; restores `site:`/multi-site/path pushdown and date-window cache-key isolation; cuts workspace fingerprinting overhead by `91.6%` and RSS cache write amplification by `85.2%`; and adds MCP SSRF guards, gzip decompression caps, cross-thread accounting isolation, and unified `ARGO_NO_CACHE=y` bypass.

v2.30.1 enforces the total fetch wall-clock budget across HTTP, browser/cloud lanes, WeChat fallback (including Sogou fallback and exhausted-budget short-circuiting), and early-exit channels (fixing a splitting regression that clipped timeouts to `1.0s` under real monotonic clocks); eliminates empty-body false successes and false circuit-breaker trips on oversized queries or local budget exhaustion; upgrades Chinese and mixed math normalization plus Japanese/foreign weather routing; adapts the DSH plugin to `0.4.0-alpha.1` and refines offline report HTML; unifies UTF-8 pipe handling (`#94`/`#95`, thanks to @OMSociety) and adds Linux CI gating before tagging.

v2.30.0 updates the Kaze logged-in adapter to the 4-tool Playwright MCP (1 round-trip per query, zero-side-effect socket probe) and fixes Xiaohongshu/Bilibili browser extraction; enforces `ARGO_PAID_SEARCH=off` on news intent across CLI and MCP; upgrades academic retrieval (strong IDs, field-level verification, venue tiers, citation velocity) and routing accuracy (blind test 46% → 75%); adds `argo site audit|revisit|list|show`, `argo stats domains`, `argo mcp test`, and `argo mcp inject --dry-run` (thanks to @OMSociety, #87/#88/#91/#92).

v2.29.0 tightens result quality and tool contracts: the noise gate weights discriminating query terms over year-only matches and now covers English and Chinese queries; `argo_fetch` accepts PDF `pages`/`password`; MCP tools carry annotations with strict schemas that reject unknown parameters; fetch preserves complete tables and re-fetches stale archives; book ranking gained an authority floor (18-case golden set perfect); and the repository fast gate moved to 8 parallel shards (about 36.5s to 19.8s measured).

v2.28.0 bundles the `argo-rank` v2 ranking engine by default (`ARGO_RANK_V2=1`) with intent-caliber fusion, five-dimension reranking, and syndication folding; adds code search (`argo code qa|doc|snippet`), a five-state capability ledger, an expanded source catalog with restored `nbs_stats` and enabled `local_bing_news`, and DSH `0.3.0-rc.3` support with six canonical native tools enabled by default.

v2.27.0 upgrades the DSH workbench with vertical domain packs (General, Academic, Industry & Companies, Tech & Dev, Sports), a unified Daily Hotspots & Continuous Watch radar with archive/comparison views, embedded native chat streaming, instant first-paint slot registration, DSH `0.3.0-rc.2` compatibility, and CUA cooperation (`argo mcp inject|undo|status --cua`); accelerates HTML SERP parsing (16.6x–17.3x) and anti-bot checks (22.9x–34.5x) via `selectolax` in the `fast` profile with `trafilatura` malformed-page fallback (`ARGO_TRAFILATURA_FALLBACK`); introduces honest `outcome`/`truncated` envelopes, explicit Grok native search (`grok_x`/`grok_web`), `ego-search` Tier-0 direct API + 11 AI web platforms (`--compact`), 5-language settings UI (`--lang`/`ARGO_UI_LANG`), native fast-entry cached latency down to 2.95 ms, shared wall-clock budgets, fail-closed redaction, and Windows CI / MCP stdin hardening (thanks @OMSociety & @Claude Code, PR #75–#79/#81).

v2.26.0 promotes unified source selection to default `on` (`ARGO_ROUTER_V2=on`, `ARGO_SELECT_UCB=0.10` for cold-start exploration, plus `argo stats router-shadow` and route-cache auto-invalidation), adds login-free X/Twitter search via `x_nitter`, integrates Crawl4AI cloud rendering (`CRAWL4AI_API_KEY`, `ARGO_FETCH_CRAWL4AI`) with cost-ordered L1–L3 host lane memory (repeat SPA fetch: 171.3 ms / 3 lanes -> 64.6 ms / 1 lane), introduces dual-track `content_fit` delivery (`ARGO_FETCH_DUAL_TRACK`), adaptive information-gain crawl stopping, host-cached schema-driven extraction (`argo extract --schema-file`/`--describe` and automatic `structured` attachment on `fetch`), sentence-level citation recall/precision and independent primary-cluster coverage in research reports, default daemon auto-start (`ARGO_DAEMON`) with `argo runtime` diagnostics and idle self-healing, `finance`/`legal` long-query BM25 relevance, and DSH `0.3.0-rc.1` compatibility.

v2.25.0 adds concurrent 8-worker MCP `tools/call` multiplexing (6 concurrent 120 ms calls: >=720 ms serial -> 126.4 ms, 5.70x) with in-flight draining on reload and isolated per-request timeouts in the DSH plugin, deterministic parallel `argo wide-research run` and MCP `argo_research(mode="wide")` across four built-in presets (`industry`, `tech`, `academic`, `general`) with DSH `execution_mode="fast"`, live keyless Open-Meteo air-quality cards and 5-item DOI citation graphs, a zero-dependency cross-platform local candidate index with directory/file freshness checks and automatic ripgrep fallback, MCP `tools/call` allowlist enforcement, bulk quota routing with magnitude-unit numeric verification, and Windows cross-platform fixes (Issues #64, #66, #67, #68 and PRs #65, #69, #70, #71; thanks @OMSociety).

v2.24.0 makes cached plugin calls and cold start faster: a cached plugin search dropped from a median 91.48 ms to 0.37 ms, clarify from 41.12 ms to 0.33 ms, clarify on an empty state directory from 549.6 ms to 42.1 ms, and one MCP round trip from 72 ms to 34 ms. A source isolated after repeated contract failures no longer enters automatic routing. Your own specs live in the user engine directory (`ARGO_USER_ENGINES_DIR` overrides the location) or can be drafted with `argo engine add --from-mcp` / `--from-curl`; synthesized sources stay explicit-only. The command line prefers a locked managed environment; set `ARGO_NO_MANAGED_VENV=1` to skip creating one. An optional accelerator is `cc -O2 -o bin/argo-fast bin/argo-fast.c`; without that binary, behavior is unchanged.

v2.23.0 scores a long fetch from the full capture of that fetch, so an 80-character window no longer drops a passing page from 0.91 to 0.28. Text past the delivery window stays out of the text archive, and a detector error quarantines the page. Positive `argo fetch --max-chars` values deliver at least 500 characters; `0` still means no cap. Industry research uses `argo-wide-research --preset industry` with the same four tracks on the command line and in the DSH plugin: a missing falsification or quantitative basis caps the conclusion at medium, a complete report stays high, and `--write-html` writes one offline page with script tags escaped. Fast mode's default tail wait after a deliverable result changes from 1.5 seconds to 0.5 seconds when `ARGO_STRAGGLER_GRACE_S` is unset; auto and deep stay at 1.5 seconds. `argo search --yaml` averaged 3604 bytes to 2713 bytes across 8 real queries. Semantic evidence can use SubQ Snap via `ARGO_SUBQ_API_KEY` (default remains gemini). Local outline enables the syntax tool only after a real outline call returns a parseable line. DSH follow-up history carries the source the host expects (Issue #63).

v2.22.0 enables in-process two-pass contrastive reranking (`ARGO_LOOP_RERANK`) by default (6/6 positive gains across 285 BEIR queries, up to +3.70 pts nDCG@10 on general search and +2.08 pts on top of academic BM25 with < 1 ms/query overhead; set `ARGO_LOOP_RERANK=0` to fall back, obsolete `ARGO_ADAPTIVE_TAIL` removed), enforces fail-closed content security across search titles, snippets, and summaries with sentence-level context downgrade to eliminate false positives on security writeups and configuration tutorials, adds citation-binding (`--cite-bind`) and default-on source-independence gates to `argo-wide-research` across CLI and DSH plugin paths, fixes half-open circuit breaker stalls on empty probes, splits scheduled skips from engine failures in search attribution, upgrades usage logs to schema v2 with fail-closed PII scrubbing and eval-traffic isolation, and adds stale-cache fallback on refresh failure (thanks @Cursor and @Claude Code).

v2.21.0 enforces end-to-end wall-clock budgets down to the connection and subprocess layers (covering multi-hop redirects, connection-pool reuse, RSS feeds, curl/reverse-image/redirect resolvers, JS-challenge retries, local-search fallback, variant recall waves, and MCP stdio), enables domain-default BM25 relevance (`ARGO_RELEVANCE_BM25`) on academic and medical pools (SciFact +17.8% / NFCorpus +2.3% nDCG@10, with anti-stuffing and anchor guards), adds staged deep research with counter-evidence protection, ships two new keyless sources (`youtube` and `appstore`, total 316), standardizes `content_trust: "untrusted"`, `next_actions`, and `grounding_delta` across CLI and MCP, fixes finance routing against city-name geo hijacks (1 quote → 5–8 results) with policy-aware combo cache invalidation, adopts DSH plugin PR #61/#62 (thanks @OMSociety), and adds `mcpName` for Official MCP Registry verification.

v2.20.0 shifts the focus from capability expansion to underlying reliability — zero new sources, honest reporting end to end: deterministically failed engines are skipped in recovery plans (a real-world search that took 32.7 s and returned 0 results now completes in 0.6 s with 5 results), circuit-broken engines auto-recover through a daily-capped probing ladder (5 min → 15 min → 1 h → 6 h → daily) instead of staying stuck for up to 19 days, balance-exhausted engines back off progressively with auto-resume after recharge, document-page extraction no longer silently drops over half the article (×1.25–×2.96 coverage across 23 real pages, none got worse), search usage logs upgrade from query-only to full-record redaction, deep research gains quorum straggler cutoff with an explicit Unresolved section, and external PR #59 is adopted with mechanical contributor-credit release gates (thanks @antonio-amore-akiki and @OMSociety).

v2.19.0 delivers Agent-native compact YAML output (`argo search --yaml`, reducing payload size by 39.8%–46.7% with lossless evidence) and offline `--schema` self-description; upgrades local code search with identifier-aware full-text indexing (`ARGO_LOCAL_FTS=1`, 0.55 ms Top-1 symbol hits), core-definition ranking, `--block` one-hop enclosing boundaries (-47.5% latency), and syntax-aware structural matching (`ast-grep` optional); adds `argo table` read-only SQL analytics with PDF table extraction and local image indexing (`ARGO_LOCAL_IMAGE=1`); fixes hot-topic aggregation issues, polishes the DSH plugin (`plugin-fast-adapt` continuous adaptation), and strengthens cross-platform launching and release preflight.

v2.18.0 unifies Agent-first entrypoints, specialized URL fetching, and community social-retrieval upgrades: adds `--agent` and `--intent` routing (`intent_router.py`), unified URL dispatch (`fetch_dispatch.py` for WeChat, X tweets, arXiv papers, and PDFs), modular `local-seek` (`--outline` spans and `--symbol-body` one-hop reads) wired directly into Argo Workbench (`/argo/api/local-inspect` and `/argo/api/note-study`), L2 change-aware test selection (`affected_tests.py`), and four community PRs from `@OMSociety` (#52/#53/#54/#55: exact Zhihu answer fetch with `--answer-offset`, verified X keyword routing &amp; single-tweet FxTwitter fallback bringing total sources to 314, agent-tier image metadata retention, and DSH lock directory initialization).

### v2.32.0: **What's New**:

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.31.0: Recruitment search as a first-class domain with 30+ official key-free sources, real WeChat Official Account articles, anime/chemistry/vehicle direct sources, effect sandbox policy, and an evidence benchmark

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.3: Local document index & \`argo seek\` merge, Blood browser backend, X/Firecrawl lanes, research preflight, and hot-path speedups

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.2: DeepSeek Search three-modality support, Keenable cloud fetch & keyless fallback, X Article reconstruction, cache isolation, and hot-path hardening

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

See [v2.26.0](docs/CHANGELOG.md).

### v2.25.0: Faster concurrent MCP and daemon paths, deterministic parallel wide-research wit

See [docs/RELEASE_NOTES_v2.25.0.md](docs/RELEASE_NOTES_v2.25.0.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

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

### v2.18.0: Agent Entrypoints + Unified Fetch Dispatch + Community PRs (#52–#55)

See [v2.18.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.17.0: Native Query Pushdown + Auth &amp; Evidence Hardening + Workbench Daily Hotspots

See [v2.17.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.16.0: Argo Workbench UI + Direct 4-Stage Pipeline + Sources &amp; Concurrency Hardening

See [v2.16.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.15.0: Zhihu Full Chain + Evidence Authority Passthrough + MCP Connector

See [v2.15.0](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.14.1: Architecture Slimming + MCP 3+1 Tools + Security Redaction

See [v2.14.1](docs/CHANGELOG.md) and [docs/CHANGELOG.md](docs/CHANGELOG.md).

</details>

---

> Good search is not about seeing more—it is about concluding with confidence, and knowing when you still should not.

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

If Argo has ever helped you reach a more confident conclusion, [give it a Star](https://github.com/taxueseek/argo/stargazers) to help more people find it.

## Contributing &amp; License

Issues and PRs are welcome (see [docs/ADDING_NEW_ENGINE.md](docs/ADDING_NEW_ENGINE.md) to add a source). Licensed under [Apache-2.0](LICENSE).
