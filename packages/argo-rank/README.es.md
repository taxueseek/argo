# argo-rank

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh.md">中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <strong>Español</strong>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-0.2.0-informational">
  <img alt="license" src="https://img.shields.io/badge/license-MPL--2.0-blue">
</p>

Algoritmos de recuperación de información con cero dependencias, implementados solo con la biblioteca estándar de Python, extraídos de [Argo](https://github.com/taxueseek/argo).

Extraído de `packages/argo-rank` del repositorio de Argo y publicado como librería independiente para que los operadores puros de clasificación, selección de fuentes y verificación puedan reutilizarse y probarse sin el CLI completo de búsqueda de Argo.

## Módulos

- **`argo_rank.primitives`** — Tokenización CJK/latina, SimHash de 64 bits, distancia de Hamming, similitud de Jaccard, similitud de consultas MinHash de 8 carriles y canonicalización de URL.
- **`argo_rank.select`** — Álgebra determinista de selección de fuentes (`SourceView` -> puertas duras -> utilidad posterior Beta-Bernoulli con descuento por latencia + UCB determinista -> MMR consciente de familia) y atribución de contribución marginal top-k.
- **`argo_rank.rank`** — Reclasificación contrastiva en dos pasadas sin LLM (`Loop-Rerank / LoopCD`), RRF submodular con decaimiento por redundancia y aislamiento por calibre con resonancia entre calibres, y reclasificación de novedad en cinco dimensiones con poda por cota superior.
- **`argo_rank.verify`** — Clustering de independencia de fuentes MinHash indexado por principio del palomar (distinguiendo sindicación por cable de corroboración independiente), grounding numérico determinista y normalización de unidades de magnitud, y evaluación de niveles de evidencia.
- **`argo_rank.local`** — PageRank ligero sobre grafo de referencias de símbolos, extracción de foco en textos largos con BM25 y activación de puentes por coocurrencia a nivel de frase para recuperación offline de dos saltos.

## Instalación

```bash
pip install -e . --no-build-isolation --no-deps
```

O desde la raíz del repositorio de Argo:

```bash
pip install -e packages/argo-rank --no-build-isolation --no-deps
```

## Inicio rápido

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

## Benchmarks offline y pruebas

```bash
pytest tests -q
python3 benchmarks/run_benchmarks.py --gate --no-write-baseline
```

## Licencia

Licenciado bajo la [Mozilla Public License 2.0 (MPL-2.0)](LICENSE). Consulta [NOTICE](NOTICE).

- Puedes usar `argo-rank` como dependencia en proyectos comerciales, propietarios o con licencias permisivas (incluidos Apache-2.0 y MIT).
- Las modificaciones a los archivos fuente de `argo-rank` deben divulgarse bajo MPL-2.0 al distribuirlos.
