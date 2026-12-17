# argo-rank

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh.md">中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <strong>한국어</strong> ·
  <a href="README.es.md">Español</a>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-0.2.0-informational">
  <img alt="license" src="https://img.shields.io/badge/license-MPL--2.0-blue">
</p>

의존성이 전혀 없는 순수 Python 표준 라이브러리 정보 검색 알고리즘입니다. [Argo](https://github.com/taxueseek/argo)에서 추출했습니다.

Argo 저장소의 `packages/argo-rank`에서 분리해 독립 라이브러리로 공개했으므로, 정렬·소스 선택·검증 순수 연산자를 Argo 검색 CLI 전체 없이 재사용하고 테스트할 수 있습니다.

## 모듈

- **`argo_rank.primitives`** — CJK/라틴 토큰화, 64비트 SimHash, 해밍 거리, Jaccard 유사도, 8레인 MinHash 쿼리 유사도 및 URL 정규화.
- **`argo_rank.select`** — 결정적 소스 선택 대수(`SourceView` -> 하드 게이트 -> 지연 할인 베타-베르누이 사후 효용 + 결정적 UCB -> 패밀리 인식 MMR) 및 top-k 한계 기여도 귀속.
- **`argo_rank.rank`** — LLM 없는 2패스 대비 리랭킹(`Loop-Rerank / LoopCD`), 구경(caliber) 격리 서브모듈러 중복 감쇠 RRF 및 교차 구경 공명, 상한 가지치기 5차원 신규성 리랭킹.
- **`argo_rank.verify`** — 비둘기집 인덱스 MinHash 소스 독립성 클러스터링(통신사 배포와 독립 교차 확인 구분), 결정적 수치 그라운딩 및 규모 단위 정규화, 증거 등급 평가.
- **`argo_rank.local`** — 경량 심볼 참조 그래프 PageRank, BM25 장문 초점 추출 및 문장 단위 동시출현 브리지 활성화를 통한 오프라인 2홉 검색.

## 설치

```bash
pip install -e . --no-build-isolation --no-deps
```

또는 Argo 저장소 루트에서:

```bash
pip install -e packages/argo-rank --no-build-isolation --no-deps
```

## 빠른 시작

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

## 오프라인 벤치마크 및 테스트

```bash
pytest tests -q
python3 benchmarks/run_benchmarks.py --gate --no-write-baseline
```

## 라이선스

[Mozilla Public License 2.0 (MPL-2.0)](LICENSE) 로 라이선스됩니다. [NOTICE](NOTICE)를 확인하세요.

- `argo-rank`는 상용·독점 또는 허용형 라이선스(Apache-2.0/MIT 포함) 프로젝트의 종속성으로 사용할 수 있습니다.
- `argo-rank` 소스 파일을 수정한 경우 배포 시 MPL-2.0 에 따라 공개해야 합니다.
