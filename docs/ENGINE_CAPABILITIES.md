# Argo 引擎能力支持矩阵（自动生成）

> 本文件由 `scripts/gen_capability_matrix.py` 从 `engines/specs/*.yaml` 生成，**勿手改**。
> 改声明后重新生成：`python3 scripts/gen_capability_matrix.py`；过期会被 `tests/test_capability_matrix.py` 拦下。

## 一、时间点检索（`--as-of`）

默认所有引擎只接受文本查询、不支持 `--as-of`；传入 `--as-of` 时必须显式指定下表中的引擎，
其它引擎会直接报错（不会静默忽略时间点）。

| 引擎 | 支持 as_of | 必须带 as_of | 状态 | 需自备密钥 | 说明 |
|---|---|---|---|---|---|
| `epochal_time_portal` | 是 | 是 | 已停用 | EPOCHAL_API_KEY | Epochal Time Portal（按 --as-of 时刻检索历史网页快照；需 EPOCHAL_API_KEY） |

共 1 个引擎声明支持 `--as-of`。

## 二、非纯文本输入（图片输入）

未列出的引擎默认 `input_kinds = [text]`（query 为关键词）。

| 引擎 | 输入类型 | 状态 | 需自备密钥 | 说明 |
|---|---|---|---|---|
| `animetrace` | image_url, image_local | 显式专用 | — | AnimeTrace 动漫角色识别（query 为图片 URL 或本地图片路径，免 key，给作品名与角色名，按 IP 限频） |
| `byted_global_visual` | image_url, image_local | 需密钥 + 显式专用 | ARGO_BYTED_API_KEY / ARGO_WEB_SEARCH_API_KEY / WEB_SEARCH_API_KEY | 豆包搜索 Global 图搜图（SearchType=visual；query 为图片 URL 或本地图片路径，返回相似商品/图片页与结果图） |
| `deepseek_visual` | image_url, image_local | 需密钥 + 显式专用 | DEEPSEEK_API_KEY | DeepSeek 官方以图搜图（type=image_to_image，支持公网 URL/本地 Base64、region 区域裁剪与辅助文本检索） |
| `google_lens` | image_url, image_local | 需密钥 + 显式专用 | ARGO_SERPAPI_API_KEY | Google Lens 通用视觉反查（query 为公网图片 URL 或本地图片路径，本地图经 SerpAPI Image API 上传，付费档 250 次/月免费额度，回精确匹配/视觉相似/相关网页三档）；cost_per_call ¥0.11 按 Developer 计划 $75/5000 次折算，仅面板估算，不代表实扣 |
| `saucenao` | image_url, image_local | 需密钥 + 显式专用 | ARGO_SAUCENAO_API_KEY | SauceNAO 二次元图源反查（query 为图片 URL 或本地图片路径，免费 key 150 次/日，给相似度与 Pixiv 等出处页） |
| `tracemoe` | image_url | 显式专用 | — | trace.moe 动画场景识别（query 为图片 URL，免 key，给作品名+集数+时间点，按出口 IP 限频） |

## 三、停用引擎与原因

| 引擎 | 原因 |
|---|---|
| `epochal_free` | 本机实测 403 url_not_allowed：Epochal 仅限美国地区访问，待地区限制放开后再启用 |
| `epochal_time_portal` | 未完成真实联网验收（本机缺 EPOCHAL_API_KEY）；补 key 验收后启用 |
| `realtime_index` | 运行时按 realtime-index CLI 是否存在翻转（config._validate_engine_paths）；未安装 CLI 时等效停用，装好后无需改代码自动启用 |

## 四、效果戳（`effect`）

每个引擎声明一个效果层（由 `type` + `cost_tier` 派生，不手工维护）；策略默认 `staged`：

| 效果层 | 含义 | 引擎数 |
|---|---|---|
| `:pure` | 本地计算，无外部效果（可并行、可缓存） | 0 |
| `:read-net` | 免费只读网络观测（幂等、可缓存、可并行） | 301 |
| `:paid` | 消耗配额/预算的只读观测（幂等、可并行，但计费） | 27 |
| `:write-local` | 写本地状态（note / ledger / archive） | 0 |
| `:world` | 不透明外部效果（recompute 执行、浏览器/CUA、登录态操作） | 0 |

非默认（非 `:read-net`）引擎清单：

| 引擎 | 效果 | 说明 |
|---|---|---|
| `bocha` | `:paid` | 博查搜索 API（中文，freshness 按查询时效动态化） |
| `bocha_ai` | `:paid` | 博查 AI 搜索（ai-search 端点网页结果直连） |
| `deepseek_image` | `:paid` | DeepSeek 官方以文搜图（type=text_to_image，返回 7 天临时图片直链、缩略图、来源页、长摘要与权威等级） |
| `deepseek_search` | `:paid` | DeepSeek 官方文本搜索（type=text，支持操作符编译、长摘要 summary、ori_question、localization 与 need_content 正文直达） |
| `deepseek_visual` | `:paid` | DeepSeek 官方以图搜图（type=image_to_image，支持公网 URL/本地 Base64、region 区域裁剪与辅助文本检索） |
| `epochal` | `:paid` | Epochal Live Search（自建索引，返回正文摘要 + published_at；垂类参数未启用） |
| `epochal_time_portal` | `:paid` | Epochal Time Portal（按 --as-of 时刻检索历史网页快照；需 EPOCHAL_API_KEY） |
| `exa` | `:paid` | Exa 语义搜索（embedding 匹配 + 内容摘要，新户 $20 赠金 + 每月 $10 赠金） |
| `felo` | `:paid` | Felo AI 搜索 API（需自备 API key，显式指定 --engine felo 时生效） |
| `firecrawl` | `:paid` | Firecrawl 云搜索（search+全文markdown，JS渲染/学术/PDF垂直，keyless 免费层 1000 credits/月） |
| `google_lens` | `:paid` | Google Lens 通用视觉反查（query 为公网图片 URL 或本地图片路径，本地图经 SerpAPI Image API 上传，付费档 250 次/月免费额度，回精确匹配/视觉相似/相关网页三档）；cost_per_call ¥0.11 按 Developer 计划 $75/5000 次折算，仅面板估算，不代表实扣 |
| `grok_web` | `:paid` | Grok 服务端网页检索，返回引用和生成摘要，按工具调用和模型用量计费。 |
| `grok_x` | `:paid` | Grok 服务端检索 X 帖子，返回引用和生成摘要，按获取量和模型用量计费。 |
| `helve` | `:paid` | Helve web search API (/v1/search，按次付费，仅 --engine helve 显式调用) |
| `metaso_doc` | `:paid` | — |
| `metaso_image` | `:paid` | — |
| `metaso_podcast` | `:paid` | — |
| `metaso_scholar` | `:paid` | — |
| `metaso_video` | `:paid` | — |
| `octen` | `:paid` | Octen AI 高速搜索（需 OCTEN_API_KEY；支持 broad-search） |
| `parallel` | `:paid` | Parallel AI 批量搜索（excerpts 长文摘录，结果自带正文省 fetch） |
| `sciverse` | `:paid` | — |
| `seltz` | `:paid` | Seltz 搜索（英文主力，news 语料；结果带发布日期与正文摘录；中文无召回价值已用 langs 排除） |
| `tavily` | `:paid` | Tavily AI 搜索 API（免费层 1000 次/月，超出按美元计费；与 exa 同为 api 档） |
| `you` | `:paid` | You.com 网页+新闻搜索（时效性强，官方一手源，web/news 合并） |
| `yuanbao` | `:paid` | — |
| `zhihu_global` | `:paid` | 知乎开放平台全网搜索（SearchDB=all 全网索引 + Filter host== 站点限定；需 ZHIHU_ACCESS_SECRET） |

策略预设（`effect_policy.PRESETS`，default-deny / fail-closed；`ARGO_EFFECT_PRESET` 切换）：

| 预设 | 允许的效果 |
|---|---|
| `read-only` | `:pure`, `:read-net` |
| `staged` | `:pure`, `:read-net`, `:paid`, `:write-local` |
| `workspace` | `:pure`, `:read-net`, `:paid`, `:write-local`, `:world` |

## 五、查询操作符下推矩阵（派生自 `query_operators.OPERATOR_PUSHDOWN`）

查询里的操作符（`site:` / `-site:` / `-词` / `lang:` / `after:` / `before:` / `country:`）由
`scripts/query_operators.py` 在入口解析并结构化，再按引擎编译成原生请求参数；下表由
`OPERATOR_PUSHDOWN` 派生，与 `compile_provider_params` 的实际产出双向对拍
（`tests/test_operator_contract.py`）。未列出的引擎一律只能全域召回 + 结果侧过滤；
结果里的 `operators.pushed_down` 记录本次真正原生收住约束的引擎。

| 操作符种类 | 原生下推的引擎 |
|---|---|
| `site` | `brave`, `byted`, `byted_global`, `contextdev`, `deepseek_search`, `exa`, `firecrawl`, `fourget`, `keenable`, `keenable_free`, `local_bing`, `mojeek`, `parallel`, `shenma`, `so`, `tavily`, `tavily_free`, `zhihu_global` |
| `exclude_site` | `brave`, `byted`, `byted_global`, `contextdev`, `deepseek_search`, `exa`, `firecrawl`, `fourget`, `keenable`, `keenable_free`, `local_bing`, `mojeek`, `parallel`, `shenma`, `so`, `tavily`, `tavily_free` |
| `exclude_term` | `brave`, `deepseek_search`, `exa`, `firecrawl`, `fourget`, `keenable`, `keenable_free`, `local_bing`, `mojeek`, `shenma`, `so` |
| `filetype` | `brave`, `byted_global`, `deepseek_search`, `firecrawl`, `fourget`, `keenable`, `keenable_free`, `local_bing`, `shenma`, `so` |
| `intitle` | `brave`, `deepseek_search`, `exa`, `firecrawl`, `fourget`, `keenable`, `keenable_free`, `local_bing`, `mojeek`, `shenma`, `so` |
| `inurl` | `brave`, `deepseek_search`, `firecrawl`, `fourget`, `keenable`, `keenable_free`, `local_bing`, `mojeek`, `shenma`, `so` |
| `lang` | `brave`, `contextdev`, `deepseek_search`, `firecrawl`, `tavily`, `tavily_free`, `you` |
| `date` | `arxiv`, `bocha`, `bocha_ai`, `brave`, `byted`, `byted_global`, `contextdev`, `crossref`, `deepseek_search`, `exa`, `firecrawl`, `hackernews`, `keenable`, `keenable_free`, `local_arxiv`, `openalex`, `parallel`, `semantic_scholar`, `tavily`, `tavily_free`, `you` |
| `country` | `brave`, `exa`, `firecrawl`, `tavily`, `tavily_free`, `you` |

共 27 个引擎声明了至少一类操作符原生下推。

统计：共 328 个引擎声明；支持 as_of 1 个；非纯文本输入 6 个；停用 3 个。
