<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Argo: AI 에이전트를 위한 멀티 엔진 통합 검색 및 증거 검증 도구">
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh.md">中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <strong>한국어</strong> ·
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

> **taxueseek 스킬 시리즈** (검색·딥리서치): [plainspoken-writing](https://github.com/taxueseek/plainspoken-writing) 77★ · [session-digger](https://github.com/taxueseek/session-digger) 34★ · [taxue-invest](https://github.com/taxueseek/taxue-invest) 30★ · [taxueskills](https://github.com/taxueseek/taxueskills) 25★ · [taxue-creative-style](https://github.com/taxueseek/taxue-creative-style) 19★ · [ime-lexicon](https://github.com/taxueseek/ime-lexicon) 16★ | **DSH 플러그인**: [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt) 48★ · [dsh-files](https://github.com/taxueseek/dsh-files) 44★ · [taxue-dsh-artisan](https://github.com/taxueseek/taxue-dsh-artisan) 3★ · [dsh-plugin-guard](https://github.com/taxueseek/dsh-plugin-guard) 2★
>
> DSH 플러그인(`@taxueseek/argo-dsh`)은 [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt)를 통해 최신 DeepSeek Harness 업그레이드 호환성과 코드 품질을 지속적으로 최적화합니다. 또한 **Antigravity** 환경에서는 [agy-tune](https://github.com/taxueseek/agy-tune)(~4.5 ms `read_file` 가드·컨텍스트 팽창 방지 플러그인)과 함께 동작하여 검색부터 코드 읽기까지 일관되게 토큰을 절감합니다.

**Argo(아르고)**는 **AI 에이전트 검색 전용으로 설계된** 오픈소스 **로컬 검색 + 웹 검색**·본문 수집·증거 검증 도구입니다. **XiaoDou(小豆), Grok bot, Claude Code, Codex, Cursor, WorkBuddy, Antigravity, DeepSeek Harness(DSH)** 등 다양한 에이전트 환경에서 즉시 실행되며, **유료 API 키 없이도** 로컬 파일/코드 검색(`local-seek`)과 18개 언어 웹 1차 소스 검색·원문 검증을 하나의 인터페이스로 제공합니다. 랭킹과 증거 검증은 내장된 의존성 없는 알고리즘 라이브러리 [`argo-rank`](https://github.com/taxueseek/argo-rank)가 담당하며, 독립 패키지로도 재사용할 수 있습니다.

> **AI 에이전트용 빠른 요약 (사람과 에이전트 모두에게 읽기·호출·공유 친화적)**
> - **지원 환경**: XiaoDou(小豆), Grok bot, Claude Code, Codex, Cursor, WorkBuddy, Antigravity, DeepSeek Harness(DSH) 및 모든 CLI / MCP / Skill 호스트.
> - **로컬 + 웹 이중 검색**: 로컬 파일·노트·코드 검색(`local-seek`)과 18개 언어 실시간 웹 검색 및 `--verify` 원문 검증 통합.
> - **에이전트 컨텍스트 최적화**: 오프라인 자기 서술 `argo search --schema`, JSON 대비 40%+ 절감 `--yaml` / `--agent` 압축 출력, 15개 MCP 도구 제공.
> - **한 줄 설치 / 공유**: `npx skills add taxueseek/argo` (Skill) · `npx -y argo-search` (MCP)

---

## 빠른 시작

- **Claude Code (MCP)**:
  ```bash
  claude mcp add argo -- npx -y argo-search
  ```
- **Agent Skill (`skills.sh` — Claude Code / Cursor / Codex)**:
  ```bash
  npx skills add taxueseek/argo
  ```
- **Cursor / Windsurf (`mcpServers` JSON)**:
  ```json
  {
    "mcpServers": {
      "argo": { "command": "npx", "args": ["-y", "argo-search"] }
    }
  }
  ```
- **로컬 CLI**:
  ```bash
  curl -fsSL https://raw.githubusercontent.com/taxueseek/argo/main/scripts/install.sh | bash
  ```
- **DeepSeek Harness(DSH) 플러그인**:
  ```bash
  dsh plugin --profile web add "github:taxueseek/argo#main&path=packages/dsh-plugin"
  ```
- **내장 랭킹 엔진**: [`argo-rank`](https://github.com/taxueseek/argo-rank)는 저장소, Skill 디렉터리, npm 패키지, Python wheel/sdist에 함께 포함되며 기본 활성화(`ARGO_RANK_V2=1`)됩니다. 별도 `pip install argo-rank`는 필요 없습니다. Skill만 설치한 경우 CLI·실행 환경(Python 3.9+ / PyYAML, npx 사용 시 Node.js 18+)은 별도로 준비해야 합니다.

---

## 왜 Argo인가

| 비교 항목 | 내장 검색 | 상용 API (Tavily / Exa) | Argo |
| :--- | :--- | :--- | :--- |
| **비용 및 API 키** | 호스트 할당량 의존 | 종량제 과금 · API 키 필수 | **무키 무료 폴백** (키가 있으면 자동 품질 향상) |
| **다국어 · 도메인 라우팅** | 단일 범용 인덱스 | 일반 웹 인덱스 | **18개 언어 · 학술/코드/금융 1차 소스 자동 라우팅** |
| **사실 검증** | 스니펫만 반환 | 스니펫 중심 | **`--verify`로 원문 본문 수집 및 신뢰도 점수 산출** |
| **로컬 검색** | 없음 | 없음 | **로컬 파일 + 시맨틱 노트 검색 (`local-seek`)** |

```bash
# 실행 예시: 원문 검증 포함 에이전트용 압축 JSON 출력
argo search "LLM 에이전트 RAG 최신 아키텍처" --verify 2 --json --fields agent
```

---

## 주요 기능 및 문서

- **알고리즘 라이브러리 `argo-rank`**: caliber 가중 RRF, `LoopCD` 5차원 리랭킹, 출처 독립성 클러스터링, 수치 그라운딩을 순수 Python 연산자로 제공합니다. Argo에 기본 내장(`ARGO_RANK_V2=1`)되고 [독립 저장소](https://github.com/taxueseek/argo-rank)에서도 사용할 수 있습니다.
- **AI 검색 통합**: 무료 채널(`tavily_free`, `parallel_free`, `anysearch`)과 **DeepSeek Search**, **Tencent Yuanbao (혼원)**, **Metaso**, **Bocha**, **Tavily**, **Exa** 등 주요 AI 검색 엔진을 단일 라우터로 통합.
- **MCP 도구** (`argo_search`, `argo_fetch`, `argo_research`, `argo_evidence`, `argo_local_search`, `argo_code` 등), 3개 독립 스킬(`argo`, `argo-wide-research`, `local-seek`) 및 내부 파이프라인(`local-search`, `ego-search`, `js-run`) 제공.
- **DSH 플러그인** (`dsh plugin --profile web add @taxueseek/argo-dsh`): 19개 네이티브 도구(기본 6개), 41개 동작 스위치 및 병렬 리서치 오케스트레이션 지원 ([packages/dsh-plugin/README.md](packages/dsh-plugin/README.md)).
- **Antigravity + `agy-tune` 시너지**: 상류 Argo(`--yaml` 39.8%–46.7% 절감, `local-seek --outline` / `--block` 1홉 범위 조회)와 [agy-tune](https://github.com/taxueseek/agy-tune)의 ~4.5 ms 네이티브 C `read_file` 가드(피크 컨텍스트 **-44.8%**, 캐시 읽기 **-62.9%**)를 결합합니다. 설치: `npx -y agy-tune install` (또는 `agy plugin install https://github.com/taxueseek/agy-tune`).
- 전체 문서: [docs/ENGINE_CATALOG.md](docs/ENGINE_CATALOG.md) · [docs/MCP_SETUP.md](docs/MCP_SETUP.md) · [docs/CHANGELOG.md](docs/CHANGELOG.md)

| 버전 | 주요 업데이트 |
| :--- | :--- |
| **v2.32.0** | **What's New**: |
| **v2.31.0** | 채용 검색을 \`argo search\`의 1급 도메인으로(30+ 공식 무키 소스), WeChat 공식 계정 실제 기사, 애니메/화학/차량 공식 소스, 효과 샌드박스 정책, 결정적 증거 벤치마크. |
| **v2.30.3** | Markdown 문서 인덱스의 \`argo seek\` 통합, Blood 읽기 전용 브라우저, 익명 ChromeCDP 웜 풀, X/Firecrawl 추출 레인, 연구 작업 패키지 사전 점검, 시간 창·오류 귀속 강화 및 핫패스 최적화. |
| **v2.30.2** | DeepSeek Search 3모달 지원, Keenable 클라우드 추출 및 무키 폴백 재편, X Article 본문 복원 및 Guest GraphQL 예비 경로, `site:`/날짜창 캐시 분리, 핫패스 최적화 및 보안 강화. |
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
| **v2.18.0** | `--agent` 및 `--intent` 라우팅, 통합 `fetch_dispatch`, 모듈화된 `local-seek` `--symbol-body` 및 Workbench 연동, `@OMSociety` 커뮤니티 PR 4건 통합(Zhihu 지정 답변 수집, X 키워드 검증 및 단건 폴백, 이미지 메타데이터 유지, DSH 락 초기화 수정, 314개 소스) |
| **v2.17.0** | 쿼리 연산자 네이티브 푸시다운, 4상태 브라우저 인증 및 `ego-search` 프로세스 간 페이싱, 결정론적 근거 앵커링, Workbench 일일 핫토픽 및 TCP 루프백 가드(313개 소스) |
| **v2.16.0** | DSH Argo Workbench UI, CLI 4단계 검증 파이프라인, `linux.do` + Keenable 무료 채널(312개 소스), Jina 키리스 폴백, 동시성·캐시 상태 머신 강화 |
| **v2.15.0** | Zhihu 전체 체인, 증거 레이어 권위 전달, 키 없는 시맨틱 폴백, MCP 범용 커넥터(`type: mcp`), 라우팅 제로베이스 평가, 311개 소스 |
| **v2.14.1** | 아키텍처 슬리밍, MCP 3+1 도구 수렴 및 호환 별칭, 304개 소스, `secret_guard.py` 보안 마스킹 |
| **v2.14.0** | 파서 계층 통합, 300개 소스, 배드케이스 원장 루프 |
| **v2.13.0** | 문서 통합, 22개 상태 머신 SSOT, 디스패치 테일 유예 |

<details>
<summary>v2.32.0 릴리스 요약 및 기능 개요</summary>

### 현재 기능 개요 (v2.32.0)

v2.32.0에서는 HTTP 조건부 재검증(`ETag` / `Last-Modified` → `304`), `watch check` 증분 요약 및 모든 `fetch` 출력의 `token_estimate`를 추가하고 ORCID / Semantic Scholar / OpenAlex / arXiv를 아우르는 저자 단위 문헌 색인 `argo author`를 신설했습니다. 광역 리서치와 DSH 플러그인에 CliffordNet 기하 대수 멀티트랙 상호작용과 역할 기반 팀을 도입하고, 검색 연산자와 스코프 상속을 통합했으며, 쇼핑 의사결정·가격 이력 보완(28/40 → 40/40) 및 상점 주체 검증 라우팅을 강화하고 `monid` 서브스킬을 추가하며 캐시·정책·인용 검증·Cordis(#103) 결함을 일괄 정비했습니다.

v2.31.0에서는 채용 검색을 `argo search`의 1급 도메인으로 만들고(`--intent job` 또는 자동 감지, 30분 캐시, 다른 도메인과 동일한 전달 계약. 「AI工程师 上海 招聘」 공식 1차 정보와 구조화 필드 0/5 → 5/5, total 5 → 83) 30+ 공식 무키 채용 소스를 추가했습니다(「AI工程师 上海」 느슨한 모드 49 → 116건, +136.7%, 「护士 伦敦」 2.24 s → 1.39 s, −38%). WeChat 공식 계정 검색은 실제 기사를 반환하고(top5 실제 기사 0/5 → 4~5/5), 애니메·화학·차량에는 공식 무키 소스(AniList, ChEMBL, NHTSA)를 추가했으며, 엔진 효과 스탬프와 `read-only` / `staged` / `workspace` 샌드박스 정책(`ARGO_EFFECT_PRESET`, 기본 `staged`)을 도입하고 LLM 없는 결정적 증거 벤치마크를 추가했습니다(평균 0.663 → 0.8958). 30문항 6도메인 벤치마크의 deep 모드 Top-5 통과율은 26/30 → 29/30, p95 9,219 ms → 5,932 ms, 로컬 문서 인덱스는 −49.6%, 정상 기술 문서 오탐은 8/15 → 0/16입니다.

v2.30.3에서는 재구축 가능한 Markdown 문서 인덱스를 \`argo seek\`에 통합(중복 루트 전환 66–80 ms → 1.60 ms, 중국어 비연속어 재현율 20% → 100%, 중복 스캔 −29.5%), 선택형 Blood 읽기 전용 브라우저 추출 백엔드(\`ARGO_FETCH_BROWSER=blood\`), 익명 ChromeCDP 웜 풀과 선택형 렌더 캐시, X 브라우즈/배치 및 Firecrawl 추출 레인, 연구 작업 패키지 제로 I/O 사전 점검과 단계 간 중복 제거(물리 쿼리 7 → 4, −42.9%)를 추가했습니다. 날짜 연산자·시간 창·엔진 오류 귀속을 강화하고 \`argo seek\` 중앙값 193.9 ms → 105.7 ms(−45.5%), 데몬 단일 인스턴스 잠금, 16 MiB 응답 캐시 상한, 연결 풀 축출을 도입했습니다.
v2.30.2에서는 DeepSeek Search 3모달(텍스트·이미지 생성 검색·이미지 유사 검색)과 네이티브 연산자를 지원하고, Keenable 클라우드 L1 추출 및 REST JSON 무키 검색(신뢰도·키 유무 기반 폴백 재편 및 YouTube 폴백 포함)을 추가했습니다. X Article 본문 복원(`tweet` `0 → 1,102`자, `fetch` `528.5 ms` / `1,275`자), 스레드 순서 및 작성자 자기답글 분류 수정, Guest GraphQL 폴백, 다중 `site:`/경로 푸시다운 및 날짜창 캐시 분리, 핑거프린트 `91.6%` 단축·RSS 쓰기 증폭 `85.2%` 절감, MCP SSRF 방어와 `ARGO_NO_CACHE=y` 통합 우회를 반영했습니다.

v2.30.1에서는 HTTP·브라우저/클라우드·위챗 다단계 폴백(Sogou 포함)·조기 종료 채널까지 전체 예산을 일관 적용하고(실제 monotonic 시계에서 `1.0s`로 잘리던 회귀 수정), 빈 본문 거짓 성공과 과대 쿼리/로컬 예산 소진으로 인한 오작동 서킷 브레이크를 제거했습니다. 중국어/혼합 수식 정규화, 일본어 및 해외 날씨 라우팅, DSH `0.4.0-alpha.1` 호환, 오프라인 HTML 레이아웃 개선, UTF-8 파이프 처리 통일(@OMSociety 감사, #94/#95), 태그 전 Linux CI 검증을 추가했습니다.

v2.30.0에서는 Kaze v2 Playwright MCP 지원(단일 호출로 이동·대기·추출·차단 감지, 부작용 없는 socket 탐지)과 샤오홍슈/빌리빌리 브라우저 추출 오류를 수정하고, `ARGO_PAID_SEARCH=off` 시 뉴스 의도(CLI/MCP)가 무료 뉴스 우선 라우트로 폴백되도록 개선했습니다. 학술 검색(강식별자 해석·필드 검증·학회/저널 등급), 라우팅 정확도(46% → 75%), `argo site`, `argo stats domains`, `argo mcp test`, `argo mcp inject --dry-run`을 추가했습니다(@OMSociety 감사, #87/#88/#91/#92).

v2.29.0은 결과 품질과 도구 계약을 강화합니다. 노이즈 게이트는 판별 용어를 가중하고 영어와 중국어 질의도 커버합니다. `argo_fetch`는 PDF 페이지 범위와 비밀번호를 지원하고, MCP 도구에는 주석이 붙으며 엄격한 스키마가 알 수 없는 매개변수를 거부합니다. 가져오기는 표를 온전히 보존하고 오래된 아카이브는 다시 가져옵니다. 도서 랭킹에는 권위 하한이 추가되었고(18개 골든 세트 만점), 빠른 게이트는 8개 샤드 병렬이 되었습니다(실측 약 36.5초에서 19.8초로).

v2.28.0은 기본 활성화되는 `argo-rank` v2 랭킹 엔진(`ARGO_RANK_V2=1`)을 내장해 의도 기반 융합, 5차원 리랭킹, 통신사 중복 접기를 제공합니다. 코드 검색(`argo code qa|doc|snippet`), 5상태 기능 원장, 확장된 소스 카탈로그(`nbs_stats` 복구 및 `local_bing_news` 활성화), DSH `0.3.0-rc.3` 대응과 기본 6개 정규 네이티브 도구도 포함합니다.

v2.27.0 은 DSH 워크벤치를 대폭 업그레이드(범용·학술·산업/기업·기술/개발·스포츠 5대 도메인 팩, 일일 핫스팟·지속 관심 레이더, 네이티브 대화 내장, 즉시 첫 화면 표시, DSH `0.3.0-rc.2` 대응 및 `argo mcp inject|undo|status --cua` 연동)하고, `fast` 프로필에 `selectolax` 를 통합해 HTML SERP 파싱(16.6–17.3배)과 봇 방지 검사(22.9–34.5배)를 가속하며 깨진 HTML 용 `trafilatura` 폴백(`ARGO_TRAFILATURA_FALLBACK`)을 추가했습니다. 또한 `outcome`/`truncated` 정직 엔벨로프 계약, 명시적 Grok 네이티브 검색(`grok_x`/`grok_web`), `ego-search` Tier-0 직접 API 및 11개 AI 웹 플랫폼 병렬 검색(`--compact`), 5개 언어 설정 UI(`--lang`/`ARGO_UI_LANG`), 캐시 응답 2.95 ms 단축, 공유 월클록 예산, fail-closed 마스킹, Windows CI 및 MCP 서브프로세스 stdin 격리를 적용했습니다(@OMSociety, @Claude Code, PR #75–#79/#81 감사).

v2.26.0 은 통합 소스 선택을 기본 활성화(`ARGO_ROUTER_V2=on`, 콜드 스타트 탐색 `ARGO_SELECT_UCB=0.10`, `argo stats router-shadow`, 라우트 캐시 자동 무효화)하고, 로그인 없는 X/Twitter 검색 `x_nitter`, Crawl4AI 클라우드 렌더링(`CRAWL4AI_API_KEY`, `ARGO_FETCH_CRAWL4AI`)과 비용 기반 L1–L3 호스트 레인 기억(SPA 재수집 171.3 ms / 3회 → 64.6 ms / 1회), 본문 듀얼 트랙 `content_fit`(`ARGO_FETCH_DUAL_TRACK`), 정보 이득 기반 크롤링 적응형 중단, 호스트 캐시 스키마 추출(`argo extract --schema-file`/`--describe` 및 `fetch` 자동 첨부), 연구 보고서의 인용 재현율·정밀도 및 독립 1차 클러스터 커버리지 판정, 데몬 기본 자동 실행(`ARGO_DAEMON`)과 `argo runtime` 진단, `finance`/`legal` 장문 쿼리 BM25 관련도, DSH `0.3.0-rc.1` 호환을 추가했습니다.

v2.25.0 은 MCP `tools/call` 을 8스레드 병렬 멀티플렉싱으로 업그레이드하고(실측 6병렬 120 ms 호출 >=720 ms → 126.4 ms, 5.70x) 재시작 전 진행 중 요청 비우기 및 DSH 플러그인 단일 타임아웃 격리를 적용했습니다. 4종 프리셋(`industry`, `tech`, `academic`, `general`)을 지원하는 결정론적 병렬 `argo wide-research run`·MCP `argo_research(mode="wide")`·DSH `execution_mode="fast"`, 키 없는 Open-Meteo 대기질 실측 카드와 5건 구성 DOI 인용 그래프, 파일 신선도 검증과 ripgrep 자동 폴백을 갖춘 크로스플랫폼 희소 후보 로컬 인덱스, MCP `tools/call` 허용 목록 강제, 일괄 쿼터 라우팅 및 통화 단위 환산, Windows 크로스플랫폼 수정을 반영했습니다(Issue #64·#66·#67·#68, PR #65·#69·#70·#71; @OMSociety 께 감사드립니다).

v2.24.0 은 캐시된 플러그인 호출과 콜드 스타트를 더 빠르게 합니다. 플러그인 캐시 검색 중앙값은 91.48 ms 에서 0.37 ms, clarify 는 41.12 ms 에서 0.33 ms, 빈 상태 디렉터리의 clarify 는 549.6 ms 에서 42.1 ms, MCP 한 라운드는 72 ms 에서 34 ms 로 줄었습니다. 계약 실패가 반복되어 격리된 소스는 자동 라우팅에 들어가지 않습니다. 사용자 소스는 사용자 엔진 디렉터리(`ARGO_USER_ENGINES_DIR` 로 위치 변경)에 두거나 `argo engine add --from-mcp` / `--from-curl` 로 초안을 만듭니다. 합성 소스는 이름을 지정할 때만 호출됩니다. 명령줄은 잠긴 관리 환경을 우선하며, `ARGO_NO_MANAGED_VENV=1` 이면 자동 생성을 건너뜁니다. 선택적 가속 클라이언트는 `cc -O2 -o bin/argo-fast bin/argo-fast.c` 입니다. 컴파일하지 않으면 동작은 그대로입니다.

v2.23.0은 긴 본문을 그 번의 전체 캡처로 채점합니다. 80자 전달 창에서 0.91이던 통과 페이지가 0.28로 떨어져 실패로 표시되던 경로는 멈춥니다. 전달 창 밖의 주입은 본문 보관에 들어가지 않고, 검출기가 실패하면 격리합니다. `argo fetch --max-chars`의 양수는 최소 500자를 돌려줍니다. `0`은 상한 없음입니다. 산업 조사는 `argo-wide-research --preset industry`로, 명령줄과 DSH 플러그인이 같은 4개 트랙을 씁니다. 반증이나 수량 근거가 없으면 결론 상한은 medium, 갖추면 high를 유지합니다. `--write-html`은 스크립트를 이스케이프한 오프라인 페이지 한 장을 씁니다. fast는 `ARGO_STRAGGLER_GRACE_S`가 없을 때, 결과가 나온 뒤의 대기를 1.5초에서 0.5초로 바꿉니다. auto와 deep는 1.5초입니다. `argo search --yaml`은 실제 질의 8건에서 평균 3604바이트에서 2713바이트로 줄었습니다. 의미 증거는 `ARGO_SUBQ_API_KEY`로 SubQ Snap을 쓸 수 있습니다(기본은 gemini). 로컬 개요는 실제 outline 호출이 파싱되는 한 줄을 돌려줄 때만 문법 도구를 켭니다. DSH 이어 묻기는 호스트가 요구하는 메시지 출처를 붙입니다(Issue #63).

v2.22.0은 추가 네트워크 I/O 없는 인프로세스 2패스 대조 리랭킹(`ARGO_LOOP_RERANK`)을 기본 활성화하고(BEIR 285건 6/6 전 구간 양의 개선, 일반 검색 최대 +3.70 pts nDCG@10, 학술 BM25 대비 +2.08 pts 추가 상승, 지연 < 1 ms/query; `ARGO_LOOP_RERANK=0`으로 해제 가능, 구 `ARGO_ADAPTIVE_TAIL` 제거), 검색 결과 제목·스니펫·요약에 fail-closed 콘텐츠 보안 게이트와 문장 단위 문맥 하향을 적용해 보안 글·설정 가이드 오탐을 해소했습니다. 또한 `argo-wide-research`에 인용문 바인딩(`--cite-bind`)과 기본 활성화 출처 독립성 감사를 CLI·DSH 플러그인 공통 규칙으로 추가했으며, 반개방 서킷 브레이커 빈 결과 정체 수정, 스케줄 스킵과 실제 실패 귀속 분리, 로그 schema v2 기본 PII 마스킹(실패 시 기록 거부) 및 평가 트래픽 격리, 만료 캐시 갱신 실패 시 기존 캐시 폴백을 반영했습니다(@Cursor, @Claude Code 감사).

v2.21.0은 연결 계층과 서브프로세스까지 벽시계 예산 게이트를 일괄 적용하고(다중 리다이렉트·연결 풀·RSS·curl·JS 챌린지 재시도·로컬 폴백·MCP stdio 포함), 학술·의학 도메인에서 코퍼스 BM25(`ARGO_RELEVANCE_BM25`, SciFact +17.8% / NFCorpus +2.3%, 앵커·스터핑 가드 포함)를 기본 활성화했습니다. 질문 유형별 단계적 딥 리서치, 무키 소스 2종(`youtube` / `appstore`, 총 316개), CLI·MCP 통합 `content_trust`·`next_actions`·`grounding_delta`, 금융 도메인 지명 오인식 수정(1건 → 5–8건)과 정책 연동 캐시, DSH 플러그인 PR #61/#62(@OMSociety 감사) 및 Official MCP Registry용 `mcpName`을 반영했습니다.

v2.20.0에서는 새 소스 추가 없이 기능 확장에서 기반 가용성과 '정직한 보고'로 초점을 옮겼습니다: 결정적으로 실패한 엔진은 복구 계획에서 자동 생략(동일 조건 실측 32.7초 0건 → 0.6초 5건), 서킷 브레이크된 엔진은 일일 상한 프로브 사다리(5분 → 15분 → 1시간 → 6시간 → 매일)로 자동 복구(수정 전 최대 19일 정체 실측), 잔고 소진 엔진은 단계적 백오프 후 충전 시 자동 재개. 문서 페이지 본문 추출이 절반 이상을 조용히 버리는 문제를 수정(실제 페이지 23개에서 추출량 ×1.25–×2.96, 후퇴 없음), 검색 사용 로그를 전체 레코드 마스킹으로 강화, 딥 리서치에 정족수 스트래글러 컷오프와 명시적 Unresolved 섹션을 추가, 외부 PR #59를 채택하고 기여자 크레딧 릴리스 게이트를 신설(@antonio-amore-akiki, @OMSociety 감사).

v2.19.0에서는 Agent용 압축 YAML 출력(`argo search --yaml`, 크기 39.8%–46.7% 절감)과 오프라인 `--schema`를 추가하고, 로컬 코드 검색에 식별자 확장(`ARGO_LOCAL_FTS=1`, 0.55ms Top-1 매칭), 핵심 정의 우선 정렬, `--block` 원홉 블록 범위 반환(지연 -47.5%), 구문 기반 구조 검색(`ast-grep` 선택 지원)을 도입했습니다. 또한 `argo table` 읽기 전용 SQL 분석, 로컬 이미지 인덱싱(`ARGO_LOCAL_IMAGE=1`), 핫토픽 검색 수정 및 DSH 플러그인 안정화(`plugin-fast-adapt` 지속 최적화)를 반영했습니다.

v2.18.0에서는 Agent 우선 진입점, 전용 URL 수집 및 커뮤니티 소셜 검색 기능을 통합 강화했습니다. `--agent` 스위치와 `--intent` 라우팅(`intent_router.py`), WeChat·X·arXiv·PDF 통합 분기(`fetch_dispatch.py`), `local-seek`의 `--outline` 범위 및 `--symbol-body` 심볼 원문 직독과 Workbench 직결(`local-inspect`·`note-study`), L2 변경 감지 테스트 선택(`affected_tests.py`)을 도입했습니다. 또한 `@OMSociety`의 커뮤니티 PR 4건(#52/#53/#54/#55: Zhihu 지정 답변 본문 및 페이징 요약 수집, X 키워드 검증 라우팅과 단건 FxTwitter 폴백(313→314), agent 출력 이미지 메타데이터 유지, DSH 상태 락 디렉터리 초기화 수정)을 원작자 서명과 함께 반영했습니다.

### v2.32.0: **What's New**:

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.31.0: 채용 검색을 `argo search`의 1급 도메인으로(30+ 공식 무키 소스), WeChat 공식 계정 실제 기사 검색, 애니메/화학/차량 공식 직결 소스, 효과 샌드박스 정책, 증거 벤치마크

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.3: 문서 인덱스와 \`argo seek\` 통합, Blood 브라우저, X/Firecrawl 레인, 연구 사전 점검, 핫패스 최적화

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.2: DeepSeek Search 3모달 지원, Keenable 클라우드 추출, X Article 복원, 캐시 분리 및 성능 개선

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

### v2.18.0: Agent 진입점 + 통합 `fetch_dispatch` + 커뮤니티 PR (#52–#55)

자세한 내용은 [v2.18.0](docs/CHANGELOG.md)를 참고하세요.

### v2.17.0: 쿼리 네이티브 푸시다운 + 인증·근거 강화 + Workbench 일일 핫토픽

자세한 내용은 [v2.17.0](docs/CHANGELOG.md)를 참고하세요.

### v2.16.0: Argo Workbench UI + CLI 4단계 검증 + 소스·동시성 강화

자세한 내용은 [v2.16.0](docs/CHANGELOG.md)를 참고하세요.

### v2.15.0: Zhihu 전체 체인 + 증거 레이어 권위 전달 + MCP 커넥터

자세한 내용은 [v2.15.0](docs/CHANGELOG.md)를 참고하세요.

### v2.14.1: 아키텍처 슬리밍 + MCP 3+1 도구 + 보안 마스킹

자세한 내용은 [v2.14.1](docs/CHANGELOG.md)를 참고하세요.

</details>

---

> 좋은 검색은 더 많이 보는 것이 아니라, 자신 있게 결론 내리고, 아직 결론 내리면 안 될 때를 아는 것입니다.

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

Argo가 한 번이라도 더 확실한 결론을 내리는 데 도움이 되었다면, [Star](https://github.com/taxueseek/argo/stargazers)를 눌러 더 많은 사람에게 알려 주세요.
