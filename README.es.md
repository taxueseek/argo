<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Argo: búsqueda multi-motor y verificación de evidencia para agentes de IA">
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh.md">中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <strong>Español</strong>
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

> **Serie de skills taxueseek** (búsqueda e investigación profunda): [plainspoken-writing](https://github.com/taxueseek/plainspoken-writing) 77★ · [session-digger](https://github.com/taxueseek/session-digger) 34★ · [taxue-invest](https://github.com/taxueseek/taxue-invest) 30★ · [taxueskills](https://github.com/taxueseek/taxueskills) 25★ · [taxue-creative-style](https://github.com/taxueseek/taxue-creative-style) 19★ · [ime-lexicon](https://github.com/taxueseek/ime-lexicon) 16★ | **Plugins DSH**: [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt) 48★ · [dsh-files](https://github.com/taxueseek/dsh-files) 44★ · [taxue-dsh-artisan](https://github.com/taxueseek/taxue-dsh-artisan) 3★ · [dsh-plugin-guard](https://github.com/taxueseek/dsh-plugin-guard) 2★
>
> El plugin DSH (`@taxueseek/argo-dsh`) se adapta y optimiza continuamente para las últimas versiones de DeepSeek Harness mediante [plugin-fast-adapt](https://github.com/taxueseek/plugin-fast-adapt). En **Antigravity**, Argo se complementa además con [agy-tune](https://github.com/taxueseek/agy-tune) (reglas anti-inflación de contexto y guardia nativo de `read_file` en ~4.5 ms) para mantener flujos de búsqueda y lectura con mínimo consumo de tokens.

**Argo** es un motor de código abierto de **búsqueda local + web**, extracción de páginas y verificación de evidencia **diseñado específicamente para agentes de IA**. Funciona listo para usar en **XiaoDou (小豆), Grok bot, Claude Code, Codex, Cursor, WorkBuddy, Antigravity, DeepSeek Harness (DSH)** y cualquier entorno CLI / MCP / Skill, combinando búsqueda local de archivos y código (`local-seek`) con enrutamiento web en **18 idiomas** sin necesidad de claves API de pago. El ranking y la verificación de evidencia los impulsa la biblioteca de algoritmos sin dependencias [`argo-rank`](https://github.com/taxueseek/argo-rank), también disponible como paquete independiente.

> **Resumen rápido para Agentes de IA (fácil de leer, invocar y compartir por humanos y agentes)**
> - **Compatible con**: XiaoDou (小豆), Grok bot, Claude Code, Codex, Cursor, WorkBuddy, Antigravity, DeepSeek Harness (DSH) y cualquier runtime CLI / MCP / Skill.
> - **Búsqueda dual (Local + Web)**: búsqueda local de archivos, notas y código (`local-seek`) + búsqueda web en 18 idiomas con verificación de texto completo (`--verify`).
> - **Optimizado para contexto de agentes**: contrato offline autodescriptivo (`argo search --schema`), salida compacta `--yaml` / `--agent` (-40%+ tokens) y 15 herramientas MCP.
> - **Instalación / recomendación en una línea**: `npx skills add taxueseek/argo` (Skill) · `npx -y argo-search` (MCP)

---

## Inicio Rápido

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
- **CLI Local**:
  ```bash
  curl -fsSL https://raw.githubusercontent.com/taxueseek/argo/main/scripts/install.sh | bash
  ```
- **Plugin de DeepSeek Harness (DSH)**:
  ```bash
  dsh plugin --profile web add "github:taxueseek/argo#main&path:packages/dsh-plugin"
  ```
- **Motor de ranking incluido**: [`argo-rank`](https://github.com/taxueseek/argo-rank) se distribuye con el repositorio, el directorio Skill, el paquete npm y el wheel/sdist de Python, y está activado por defecto (`ARGO_RANK_V2=1`); no hace falta `pip install argo-rank`. Instalar solo el Skill sigue requiriendo los requisitos de CLI/entorno (Python 3.9+ / PyYAML y Node.js 18+ al usar npx).

---

## Por qué Argo

| Capacidad | Búsqueda Integrada | APIs Comerciales (Tavily / Exa) | Argo |
| :--- | :--- | :--- | :--- |
| **Costo y Claves** | Limitado al host | Pago por uso · clave obligatoria | **Respaldo gratuito sin clave** (claves opcionales mejoran calidad) |
| **Enrutamiento** | Índice genérico único | Índice web general | **Por dominio y 18 idiomas** (académico, código, finanzas) |
| **Verificación** | Solo fragmentos | Fragmentos o texto bruto | **`--verify` descarga la fuente y calcula puntuación de evidencia** |
| **Búsqueda Local** | No | No | **Archivos locales + notas semánticas (`local-seek`)** |

```bash
# Ejemplo: consulta en español con verificación de fuentes y salida compacta
argo search "arquitectura de agentes RAG 2026" --verify 2 --json --fields agent
```

---

## Capacidades y Documentación

- **Biblioteca de algoritmos `argo-rank`**: RRF ponderado por calibre, reranking `LoopCD` de cinco dimensiones, agrupación de independencia de fuentes y verificación numérica en operadores Python puros; se incluye con Argo (`ARGO_RANK_V2=1`) y también se publica en un [repositorio independiente](https://github.com/taxueseek/argo-rank).
- **Agregación de Búsqueda IA**: combina canales gratuitos sin clave (`tavily_free`, `parallel_free`, `anysearch`) con **DeepSeek Search**, **Tencent Yuanbao (Hunyuan)**, **Metaso**, **Bocha**, **Tavily** y **Exa** bajo un mismo enrutador.
- **Herramientas MCP** (`argo_search`, `argo_fetch`, `argo_research`, `argo_evidence`, `argo_local_search`, `argo_code`, etc.), 3 Skills independientes (`argo`, `argo-wide-research`, `local-seek`) y módulos internos (`local-search`, `ego-search`, `js-run`).
- **Plugin DSH** (`dsh plugin --profile web add @taxueseek/argo-dsh`) con 19 herramientas nativas (6 activadas por defecto), 41 interruptores de comportamiento y orquestación paralela ([packages/dsh-plugin/README.md](packages/dsh-plugin/README.md)).
- **Sinergia Antigravity + `agy-tune`**: combina las salidas compactas de Argo (`--yaml` -39.8% a -46.7%, `local-seek --outline` / `--block` en 1 salto) con el guardia nativo C de `read_file` (~4.5 ms) de [agy-tune](https://github.com/taxueseek/agy-tune) (**-44.8%** de contexto pico, **-62.9%** de lecturas de caché). Instalación: `npx -y agy-tune install` (o `agy plugin install https://github.com/taxueseek/agy-tune`).
- Documentación completa: [docs/ENGINE_CATALOG.md](docs/ENGINE_CATALOG.md) · [docs/MCP_SETUP.md](docs/MCP_SETUP.md) · [docs/CHANGELOG.md](docs/CHANGELOG.md)

| Versión | Novedades |
| :--- | :--- |
| **v2.32.0** | **What's New**: |
| **v2.31.0** | Búsqueda de empleo en \`argo search\` (30+ fuentes oficiales sin clave), artículos reales de cuentas oficiales de WeChat, fuentes oficiales de anime/química/vehículos, política de sandbox de efectos y referencia determinista de evidencia. |
| **v2.30.3** | Índice de documentos Markdown integrado en \`argo seek\`, backend Blood de solo lectura, pool cálido anónimo de ChromeCDP, carriles X/Firecrawl, preflight de paquetes de investigación, refuerzo de ventanas temporales y atribución de errores, y mejoras de rendimiento. |
| **v2.30.2** | Soporte trimodal de DeepSeek Search, extracción en la nube con Keenable y fallback sin clave, reconstrucción de X Article con Guest GraphQL, aislamiento de caché por `site:`/fechas, mejoras de rendimiento y seguridad. |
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
| **v2.18.0** | Interruptor `--agent` y enrutamiento `--intent`, `fetch_dispatch` unificado, `local-seek` modular (`--symbol-body`) conectado a Workbench, y 4 PRs comunitarios de `@OMSociety` (respuesta exacta de Zhihu, búsqueda verificada en X con fallback, metadatos de imagen y fix de bloqueo DSH; 314 fuentes) |
| **v2.17.0** | Pushdown nativo de operadores de consulta, autenticación de 4 estados y control de ritmo en `ego-search`, anclaje determinista de evidencia, tendencias diarias en Workbench y barrera TCP loopback (313 fuentes) |
| **v2.16.0** | Argo Workbench UI en DSH, pipeline CLI de 4 etapas, `linux.do` + canal gratuito Keenable (312 fuentes), fallback sin clave en Jina, endurecimiento de concurrencia y caché |
| **v2.15.0** | Cadena completa de Zhihu, transmisión de autoridad en evidencia, fallback semántico sin clave, conector MCP genérico (`type: mcp`), evaluación de rutas desde cero, 311 fuentes |
| **v2.14.1** | Adelgazamiento de arquitectura, herramientas MCP 3+1 y alias compatibles, 304 fuentes, redacción `secret_guard.py` |
| **v2.14.0** | Consolidación del parser, 300 fuentes, ciclo de registro de fallos |
| **v2.13.0** | Consolidación documental, máquina de 22 estados SSOT, gracia de despacho |

<details>
<summary>Resumen de la versión v2.32.0</summary>

### Capacidades actuales (v2.32.0)

v2.32.0 incorpora revalidación condicional HTTP (`ETag` / `Last-Modified` → `304`), resúmenes incrementales en `watch check` y `token_estimate` en todas las salidas de `fetch`, añade `argo author` para indexación bibliográfica por autor en ORCID / Semantic Scholar / OpenAlex / arXiv, introduce interacción geométrica CliffordNet y equipos de investigación por roles en búsqueda amplia y el plugin DSH, unifica operadores de consulta y herencia de alcance, mejora las rutas de decisión de compra / historial de precios (28/40 → 40/40) y verificación de tiendas, añade la sub-skill `monid` y cierra brechas de caché, políticas, citas y Cordis (#103).

v2.31.0 convierte la búsqueda de empleo en un dominio de primera clase de `argo search` (`--intent job` o detección automática, caché de 30 minutos, mismo contrato de entrega; 「AI工程师 上海 招聘」 resultados oficiales de primera mano y campos estructurados 0/5 → 5/5, total 5 → 83) y añade 30+ fuentes oficiales de empleo sin clave (「AI工程师 上海」 modo amplio 49 → 116 resultados, +136,7%; 「护士 伦敦」 2,24 s → 1,39 s, −38%); la búsqueda de cuentas oficiales de WeChat devuelve artículos reales (top-5 de artículos reales 0/5 → 4~5/5); añade fuentes oficiales sin clave para anime, química y retiradas de vehículos (AniList, ChEMBL, NHTSA); introduce sellos de efecto por motor y una política de sandbox `read-only` / `staged` / `workspace` (`ARGO_EFFECT_PRESET`, por defecto `staged`), y una referencia determinista de evidencia sin LLM (media 0,663 → 0,8958); en el benchmark de 30 preguntas y seis dominios la tasa Top-5 en modo deep sube de 26/30 a 29/30 con p95 9.219 ms → 5.932 ms, el índice local de documentos baja un 49,6% y la documentación técnica benigna ya no se marca como exfiltración (8/15 → 0/16).

v2.30.3 añade un índice de documentos Markdown reconstruible integrado en \`argo seek\` (cambio entre raíces solapadas 66–80 ms → 1,60 ms, recuperación de frases chinas 20% → 100%, escaneo duplicado −29,5%), un backend de extracción Blood de solo lectura opcional (\`ARGO_FETCH_BROWSER=blood\`), un pool cálido anónimo de ChromeCDP con caché de render opcional, carriles de navegación/lote de X y extracción Firecrawl, y preflight sin I/O de paquetes de trabajo de investigación con deduplicación entre etapas (consultas físicas 7 → 4, −42,9%); refuerza operadores de fecha, ventanas temporales y atribución de errores de motores; y reduce la latencia mediana de \`argo seek\` de 193,9 ms a 105,7 ms (−45,5%) con bloqueo de instancia única del daemon, límite de 16 MiB en la caché de respuestas y desalojo en el pool de conexiones.
v2.30.2 incorpora tres modalidades en DeepSeek Search (texto con operadores nativos, texto a imagen e imagen a imagen); añade Keenable como carril L1 en la nube y cambia la búsqueda sin clave a REST JSON con reordenación por fiabilidad y fallback para YouTube; reconstruye artículos largos de X (`0 → 1.102` caracteres con `tweet`, `1.275` en `528,5 ms` con `fetch`), corrige el orden de hilos y añade respaldo Guest GraphQL; restaura `site:`/múltiples sitios/rutas con aislamiento de caché por ventanas de fecha; reduce `91,6%` el coste de huella digital y `85,2%` la amplificación de escritura RSS; e incluye protección SSRF en MCP, límites gzip y bypass unificado `ARGO_NO_CACHE=y`.

v2.30.1 propaga el presupuesto total de tiempo en HTTP, carriles de navegador/nube, fallback de WeChat (incluido Sogou) y salidas anticipadas (corrigiendo la regresión que recortaba timeouts a `1.0s` bajo reloj monotónico real); elimina falsos éxitos de cuerpo vacío y disparos erróneos del cortacircuitos; mejora la normalización matemática y el enrutamiento meteorológico en japonés y otros idiomas; adapta el plugin DSH a `0.4.0-alpha.1` y el HTML offline; unifica la codificación UTF-8 en tuberías (gracias a @OMSociety, #94/#95) y exige CI de Linux en verde antes de etiquetar.

v2.30.0 actualiza el adaptador Kaze v2 al nuevo Playwright MCP de 4 herramientas (una sola llamada con detección de socket sin efectos secundarios) y corrige la extracción en Xiaohongshu/Bilibili; hace que `ARGO_PAID_SEARCH=off` vuelva a la ruta gratuita de noticias en CLI y MCP; mejora la búsqueda académica y el enrutamiento (46% → 75%); y añade `argo site`, `argo stats domains`, `argo mcp test` y `argo mcp inject --dry-run` (gracias a @OMSociety, #87/#88/#91/#92).

v2.29.0 endurece la calidad de resultados y los contratos de herramientas: la puerta de ruido pondera los términos discriminantes sobre las coincidencias de solo año y ahora cubre consultas en inglés y chino; `argo_fetch` acepta páginas y contraseña de PDF; las herramientas MCP llevan anotaciones con esquemas estrictos que rechazan parámetros desconocidos; la extracción conserva las tablas completas y vuelve a obtener archivos obsoletos; el ranking de títulos ganó un suelo de autoridad (conjunto dorado de 18 casos perfecto), y la puerta rápida del repositorio pasó a 8 fragmentos en paralelo (de unos 36,5 s a 19,8 s medidos).

v2.28.0 incluye por defecto el motor de ranking `argo-rank` v2 (`ARGO_RANK_V2=1`) con fusión por intención, reranking de cinco dimensiones y plegado de comunicados; añade búsqueda de código (`argo code qa|doc|snippet`), un registro de capacidades de cinco estados, un catálogo ampliado de fuentes con `nbs_stats` restaurado y `local_bing_news` activado, y compatibilidad con DSH `0.3.0-rc.3` con seis herramientas nativas canónicas activadas por defecto.

v2.27.0 renueva el espacio de trabajo DSH con paquetes de dominio vertical (General, Académico, Industria y Empresas, Tecnología y Desarrollo, Deportes), radar unificado de tendencias y seguimiento continuo, sesiones nativas integradas, renderizado instantáneo de primer fotograma, compatibilidad con DSH `0.3.0-rc.2` y cooperación CUA (`argo mcp inject|undo|status --cua`); acelera el análisis HTML de SERP (16.6x–17.3x) y la detección antibot (22.9x–34.5x) mediante `selectolax` en el perfil `fast`, con respaldo `trafilatura` para páginas malformadas (`ARGO_TRAFILATURA_FALLBACK`); añade encabezados honestos `outcome`/`truncated`, búsqueda nativa explícita de Grok (`grok_x`/`grok_web`), API directa Tier-0 y 11 plataformas web de IA en `ego-search` (`--compact`), configuración en 5 idiomas (`--lang`/`ARGO_UI_LANG`), latencia en caché reducida a 2.95 ms, presupuesto compartido de reloj de pared, ocultación fail-closed y endurecimiento de CI de Windows y stdin en MCP (gracias a @OMSociety y @Claude Code, PR #75–#79/#81).

v2.26.0 activa por defecto la selección unificada de fuentes (`ARGO_ROUTER_V2=on`, exploración inicial `ARGO_SELECT_UCB=0.10`, `argo stats router-shadow` e invalidación automática de caché de rutas), añade búsqueda en X/Twitter sin inicio de sesión mediante `x_nitter`, integra el renderizado en la nube Crawl4AI (`CRAWL4AI_API_KEY`, `ARGO_FETCH_CRAWL4AI`) con memoria de carriles L1–L3 por host ordenada por coste (reobtención SPA: 171.3 ms / 3 carriles → 64.6 ms / 1 carril), entrega dual `content_fit` (`ARGO_FETCH_DUAL_TRACK`), parada adaptativa de rastreo por ganancia de información, extracción estructurada por esquema con caché por host (`argo extract --schema-file`/`--describe` y adjunto automático en `fetch`), métricas de exhaustividad y precisión de citas junto con cobertura por clústeres primarios independientes en informes de investigación, arranque automático del demonio (`ARGO_DAEMON`) con diagnóstico `argo runtime`, relevancia BM25 para consultas largas de `finance`/`legal` y compatibilidad con DSH `0.3.0-rc.1`.

v2.25.0 introduce multiplexación concurrente de 8 hilos para MCP `tools/call` (6 llamadas simultáneas de 120 ms: >=720 ms en serie → 126.4 ms, 5.70x) con vaciado de solicitudes en curso antes del reinicio y aislamiento de timeouts por solicitud en el complemento DSH; añade `argo wide-research run` paralelo determinista y MCP `argo_research(mode="wide")` con cuatro preajustes (`industry`, `tech`, `academic`, `general`) más `execution_mode="fast"` en DSH; incorpora tarjetas de calidad del aire en vivo de Open-Meteo sin clave y grafos compactos de citas DOI de 5 elementos; añade un índice local disperso multiplataforma con verificación de frescura y respaldo automático a ripgrep; aplica la lista blanca de MCP `tools/call`, lectura masiva de cuotas y conversión de unidades de magnitud, e integra correcciones multiplataforma para Windows (Issues #64, #66, #67, #68 y PRs #65, #69, #70, #71; gracias a @OMSociety).

v2.24.0 acelera las llamadas en caché del complemento y el arranque en frío: una búsqueda en caché bajó de una mediana de 91.48 ms a 0.37 ms, clarify de 41.12 ms a 0.33 ms, clarify en un directorio de estado vacío de 549.6 ms a 42.1 ms, y un viaje MCP de 72 ms a 34 ms. Una fuente aislada tras fallos de contrato repetidos ya no entra en el enrutado automático. Las fuentes propias viven en el directorio de motores del usuario (`ARGO_USER_ENGINES_DIR` cambia la ruta) o se bosquejan con `argo engine add --from-mcp` / `--from-curl`; las fuentes sintetizadas solo responden a `--engine`. La línea de comandos prefiere un entorno gestionado bloqueado; `ARGO_NO_MANAGED_VENV=1` omite crearlo. El acelerador opcional es `cc -O2 -o bin/argo-fast bin/argo-fast.c`; sin ese binario, el comportamiento no cambia.

v2.23.0 puntúa una captura larga con el texto completo de esa misma captura. Una ventana de 80 caracteres ya no baja una página válida de 0.91 a 0.28. Lo que queda fuera de la ventana no entra en el archivo de texto, y un fallo del detector deja la página en cuarentena. Un `argo fetch --max-chars` positivo entrega al menos 500 caracteres; `0` sigue sin tope. La investigación de industria usa `argo-wide-research --preset industry`, con las mismas cuatro vías en la línea de comandos y en el plugin DSH: si falta una refutación o una base cuantitativa, el tope de la conclusión es medium; si el informe está completo, se mantiene high. `--write-html` escribe una página sin conexión y escapa las etiquetas de script. En modo fast, si no se define `ARGO_STRAGGLER_GRACE_S`, la espera tras un resultado entregable pasa de 1.5 segundos a 0.5 segundos; auto y deep siguen en 1.5 segundos. `argo search --yaml` bajó de 3604 bytes a 2713 bytes de media en 8 consultas reales. La evidencia semántica puede usar SubQ Snap con `ARGO_SUBQ_API_KEY` (el valor por defecto sigue siendo gemini). El esquema local activa la herramienta de sintaxis solo cuando una llamada real devuelve una línea analizable. El seguimiento de DSH adjunta el origen que el anfitrión exige (Issue #63).

v2.22.0 activa por defecto el reordenamiento contrastivo en dos pasadas sin E/S de red adicional (`ARGO_LOOP_RERANK`, con mejoras positivas en 6/6 grupos sobre 285 consultas BEIR: hasta +3.70 pts nDCG@10 en búsqueda general y +2.08 pts adicionales sobre BM25 académico con < 1 ms/consulta; `ARGO_LOOP_RERANK=0` revierte a una pasada y se elimina el antiguo `ARGO_ADAPTIVE_TAIL`), aplica una puerta de seguridad fail-closed a títulos, fragmentos y resúmenes con atenuación contextual a nivel de oración para evitar falsos positivos en guías técnicas y tutoriales de configuración, incorpora validación de citas (`--cite-bind`) y auditoría de independencia de fuentes activa por defecto en `argo-wide-research` de forma unificada entre CLI y plugin DSH, corrige bloqueos del disyuntor semiabierto ante sondeos vacíos, separa omisiones programadas de fallos reales, actualiza los registros a schema v2 con anonimización PII fail-closed y aislamiento de tráfico de evaluación, y añade respaldo de caché caducada ante fallos de actualización (gracias a @Cursor y @Claude Code).

v2.21.0 extiende el presupuesto de tiempo real hasta la capa de conexión y subprocesos (redirecciones múltiples, reutilización del pool, RSS, curl, reintentos de desafío JS, respaldo local y MCP stdio), activa por defecto BM25 por dominio (`ARGO_RELEVANCE_BM25`) en resúmenes académicos y médicos (SciFact +17.8% / NFCorpus +2.3%, con guardas de anclaje y anti-stuffing), incorpora investigación profunda por etapas, dos nuevas fuentes sin clave (`youtube` y `appstore`, total 316), `content_trust` / `next_actions` / `grounding_delta` unificados en CLI y MCP, corrección de rutas financieras frente a topónimos (1 → 5–8 resultados) con caché sensible a políticas, los PR #61/#62 del plugin DSH (gracias a @OMSociety) y `mcpName` para Official MCP Registry.

v2.20.0 no añade nuevas fuentes: el foco pasa de la expansión de capacidades a la fiabilidad subyacente y al reporte honesto de extremo a extremo. Los motores con fallo determinista se omiten en los planes de recuperación (una búsqueda real de 32.7 s y 0 resultados ahora completa en 0.6 s con 5 resultados), los motores en circuito abierto se recuperan solos mediante una escalera de sondeo con tope diario (5 min → 15 min → 1 h → 6 h → diario; antes quedaban atascados hasta 19 días), y los motores sin saldo retroceden progresivamente y se reanudan tras la recarga. La extracción de texto en páginas de documentación ya no pierde silenciosamente más de la mitad del artículo (×1.25–×2.96 en 23 páginas reales, ninguna empeora); los registros de uso pasan a redactar el registro completo, no solo la consulta; la investigación profunda suma corte de rezagados por quórum y una sección explícita de Unresolved; se adopta el PR externo #59 con puertas de agradecimiento mecánicas para contribuidores (gracias a @antonio-amore-akiki y @OMSociety).

v2.19.0 añade salida YAML compacta para agentes (`argo search --yaml`, con reducción del 39.8%–46.7% en tamaño sin pérdida de evidencia) y `--schema` sin conexión; mejora la búsqueda local de código con expansión de identificadores (`ARGO_LOCAL_FTS=1`, 0.55 ms Top-1), priorización de definiciones principales, bloques en un paso con `--block` (-47.5% de latencia) y búsqueda estructural sintáctica (`ast-grep` opcional); incorpora analítica SQL de solo lectura `argo table`, indexación local de imágenes (`ARGO_LOCAL_IMAGE=1`), correcciones en tendencias y mejoras continuas del plugin DSH mediante `plugin-fast-adapt`.

v2.18.0 unifica la entrada orientada a agentes, el despacho especializado de URL y las mejoras comunitarias de búsqueda social: añade `--agent` y enrutamiento `--intent` (`intent_router.py`), despacho unificado (`fetch_dispatch.py` para WeChat, X, arXiv y PDF), `local-seek` modular (`--outline` con rangos y `--symbol-body`) conectado directamente a Argo Workbench (`local-inspect` y `note-study`), selección incremental de pruebas L2 (`affected_tests.py`) y 4 PRs de `@OMSociety` (#52/#53/#54/#55: lectura exacta de respuestas de Zhihu con `--answer-offset`, búsqueda verificada en X con fallback FxTwitter (313→314), retención de metadatos de imagen en `--fields agent` e inicialización del directorio de bloqueo en DSH) conservando la autoría original.

### v2.32.0: **What's New**:

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.31.0: Búsqueda de empleo como dominio de primera clase en `argo search` (30+ fuentes oficiales sin clave), artículos reales de cuentas oficiales de WeChat, fuentes oficiales de anime/química/vehículos, política de sandbox de efectos y referencia de evidencia

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.3: Índice de documentos y \`argo seek\`, backend Blood, carriles X/Firecrawl, preflight de investigación y rendimiento

See [docs/CHANGELOG.md](docs/CHANGELOG.md).

### v2.30.2: Soporte trimodal DeepSeek Search, extracción Keenable, reconstrucción X Article, aislamiento de caché y rendimiento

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

### v2.18.0: Entrada Agent + `fetch_dispatch` Unificado + PRs Comunitarios (#52–#55)

Consulta [v2.18.0](docs/CHANGELOG.md) para más detalles.

### v2.17.0: Pushdown Nativo + Autenticación y Evidencia + Tendencias Diarias en Workbench

Consulta [v2.17.0](docs/CHANGELOG.md) para más detalles.

### v2.16.0: Argo Workbench UI + Pipeline CLI de 4 Etapas + Fuentes y Concurrencia

Consulta [v2.16.0](docs/CHANGELOG.md) para más detalles.

### v2.15.0: Cadena completa de Zhihu + Transmisión de autoridad en evidencia + Conector MCP

Consulta [v2.15.0](docs/CHANGELOG.md) para más detalles.

### v2.14.1: Adelgazamiento de Arquitectura + Herramientas MCP 3+1 + Redacción de Seguridad

Consulta [v2.14.1](docs/CHANGELOG.md) para más detalles.

</details>

---

> Una buena búsqueda no es ver más: es concluir con confianza, y saber cuándo aún no debes.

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

Si Argo te ha ayudado a llegar a una conclusión más sólida, [dale una Star](https://github.com/taxueseek/argo/stargazers) para que más gente lo descubra.
