# Argo 搜索源使用文档（自动生成）

> 本文件由 `scripts/gen_engine_catalog.py` 生成，**勿手改**。
> 改引擎声明后重新生成：`python3 scripts/gen_engine_catalog.py`；
> 过期会被 `tests/test_engine_catalog.py` 拦下。

## 一、总量与口径

- **收录 328 个源**（`engines/specs/*.yaml` 声明总数）
- **配置就绪 271 个**：不需要你配任何密钥或装额外工具（其中显式专用源默认按 `--engine` 调用，命中确定性模式时可自动带入，见下方「显式专用」清单）
- **最近 24 小时实测通过 187 个**（快照 2026-12-17：共测 237 个，通过 187、失败 36、跳过 14；其余 91 个未测）：配置就绪只说明不需要配密钥或装工具，不等于此刻真能出结果。实测是对每个带探针的源真发一次请求，按 `canary_expect` 验收（最少条数、结果域名命中）。换台机器或密钥失效结果会不同，重跑 `python3 scripts/source_canary.py --all --write-report` 刷新快照
- **需自备密钥 48 个**：`bocha`、`bocha_ai`、`brave`、`byted`、`byted_global`、`byted_global_image`、`byted_global_visual`、`deepseek_image`、`deepseek_search`、`deepseek_visual`、`em_miaoxiang`、`epochal`、`felo`、`fourget`、`google_lens`、`grok_web`、`grok_x`、`helve`、`keenable`、`metaso`、`metaso_doc`、`metaso_image`、`metaso_podcast`、`metaso_scholar`、`metaso_video`、`octen`、`opencorporates`、`parallel`、`qweather`、`saucenao`、`sciverse`、`searxng`、`seltz`、`tavily`、`tinyfish`、`tinyfish_news`、`tinyfish_paper`、`unpaywall`、`weread`、`wolframalpha`、`you`、`yuanbao`、`zhihu`、`zhihu_global`、`zhihu_hot`、`zhihu_kb`、`zhihu_questions`、`zhihu_user`（没配也不影响搜索，路由会跳过）
- **需装后端工具 6 个**：`digup`、`reddit`、`twitter`、`twitter_cli`、`xiaohongshu`、`youtube`（装好并登录后即可用）
- **已停用 3 个**：`epochal_free`、`epochal_time_portal`、`realtime_index`
- **显式专用 52 个**（默认不进自动路由候选池）：`ai_labs`、`animetrace`、`appstore`、`bing_rss`、`brave`、`byted_global`、`byted_global_image`、`byted_global_visual`、`datagov_uk`、`deepseek_image`、`deepseek_search`、`deepseek_visual`、`digup`、`doi`、`epochal`、`epochal_time_portal`、`europeana`、`feed`、`felo`、`fourget`、`gdelt`、`google_lens`、`grepapp_mcp`、`grok_web`、`grok_x`、`helve`、`local_baidu`、`local_npm`、`local_seek`、`local_yandex`、`metaso_doc`、`metaso_image`、`metaso_podcast`、`metaso_scholar`、`metaso_video`、`ncpssd`、`pixiv`、`saucenao`、`sciverse`、`searxng`、`tinyfish`、`tinyfish_news`、`tinyfish_paper`、`tracemoe`、`twitter_cli`、`twitter_syndication`、`unpaywall`、`wolframalpha`、`x_trending`、`zbmath`、`zhihu_kb`、`zhihu_questions`
  - 仅 `--engine` 显式调用 32 个：`animetrace`、`bing_rss`、`brave`、`byted_global`、`byted_global_image`、`byted_global_visual`、`datagov_uk`、`deepseek_image`、`deepseek_search`、`deepseek_visual`、`digup`、`epochal`、`feed`、`fourget`、`gdelt`、`google_lens`、`grepapp_mcp`、`grok_web`、`grok_x`、`helve`、`pixiv`、`saucenao`、`sciverse`、`searxng`、`tinyfish`、`tinyfish_news`、`tinyfish_paper`、`tracemoe`、`twitter_cli`、`twitter_syndication`、`wolframalpha`、`x_trending`
  - 命中确定性模式可自动带入 19 个：`ai_labs`、`appstore`、`doi`、`europeana`、`felo`、`local_baidu`、`local_npm`、`local_seek`、`local_yandex`、`metaso_doc`、`metaso_image`、`metaso_podcast`、`metaso_scholar`、`metaso_video`、`ncpssd`、`unpaywall`、`zbmath`、`zhihu_kb`、`zhihu_questions`
  - 已停用 1 个：`epochal_time_portal`

自己核一遍（口径不同，别混用）：

```bash
argo search --list-engines | wc -l                  # 有实现的源（可实例化）
argo search --list-engines --detail | wc -l         # 收录总数（含已停用）
argo search --list-engines --routable-only | wc -l  # 本机此刻真能路由的
argo search --list-engines --detail                 # 逐源状态/密钥/依赖
```

「收录 / 配置就绪 / 需自备密钥 / 需装后端工具 / 已停用 / 显式专用」是**声明口径**（照引擎自己的声明算，换台机器也一样）；「最近 24 小时实测通过」来自 `contracts/engine_canary_report.json` 快照，是某台机器某时刻对带探针源真发请求的结果，带日期、会过期；命令行里的 `--routable-only` 是**本机口径**——它把已配好密钥、已装好后端工具的源也算进来，再扣掉当前被熔断/封锁的源。数字不相等是正常的；想知道本机此刻到底哪些就绪，看 `--detail` 里的 `missing_env`（空 = 已配）。

## 二、费用与密钥：哪些白用、哪些要钱

- **免费档 296 个**（含已停用）：无需密钥，或只需免费注册的密钥；其中 18 个要自备密钥（免费额度）：em_miaoxiang、fourget、keenable、opencorporates、qweather、saucenao、searxng、tinyfish、tinyfish_news、tinyfish_paper、unpaywall、weread、wolframalpha、zhihu、zhihu_hot、zhihu_kb、zhihu_questions、zhihu_user
- **计费档 32 个**（下表逐个列出，档位取自各源自己的 `cost_tier` 声明）

| 引擎 | 档位 | 是否进自动路由 | 需自备密钥 |
|---|---|---|---|
| `deepseek_image` | 付费 | 否，仅显式调用 | DEEPSEEK_API_KEY |
| `deepseek_search` | 付费 | 否，仅显式调用 | DEEPSEEK_API_KEY |
| `deepseek_visual` | 付费 | 否，仅显式调用 | DEEPSEEK_API_KEY |
| `felo` | 付费 | 是 | ARGO_FELO_API_KEY |
| `google_lens` | 付费 | 否，仅显式调用 | ARGO_SERPAPI_API_KEY |
| `grok_web` | 付费 | 否，仅显式调用 | XAI_API_KEY、ARGO_GROK_API_KEY |
| `grok_x` | 付费 | 否，仅显式调用 | XAI_API_KEY、ARGO_GROK_API_KEY |
| `helve` | 付费 | 否，仅显式调用 | HELVE_API_KEY |
| `bocha` | 低价计费 | 是 | ARGO_BOCHA_API_KEY |
| `bocha_ai` | 低价计费 | 是 | ARGO_BOCHA_API_KEY |
| `brave` | 低价计费 | 否，仅显式调用 | ARGO_BRAVE_API_KEY |
| `byted` | 低价计费 | 是 | ARGO_BYTED_API_KEY |
| `byted_global` | 低价计费 | 否，仅显式调用 | ARGO_BYTED_API_KEY |
| `byted_global_image` | 低价计费 | 否，仅显式调用 | ARGO_BYTED_API_KEY |
| `byted_global_visual` | 低价计费 | 否，仅显式调用 | ARGO_BYTED_API_KEY |
| `metaso` | 低价计费 | 是 | ARGO_METASO_API_KEY |
| `metaso_doc` | 低价计费 | 是 | ARGO_METASO_API_KEY |
| `metaso_image` | 低价计费 | 是 | ARGO_METASO_API_KEY |
| `metaso_podcast` | 低价计费 | 是 | ARGO_METASO_API_KEY |
| `metaso_scholar` | 低价计费 | 是 | ARGO_METASO_API_KEY |
| `metaso_video` | 低价计费 | 是 | ARGO_METASO_API_KEY |
| `epochal` | 按调用计费 | 否，仅显式调用 | EPOCHAL_API_KEY |
| `epochal_time_portal` | 按调用计费 | 否，已停用 | EPOCHAL_API_KEY |
| `exa` | 按调用计费 | 是 | — |
| `octen` | 按调用计费 | 是 | ARGO_OCTEN_API_KEY |
| `parallel` | 按调用计费 | 是 | PARALLEL_API_KEY |
| `sciverse` | 按调用计费 | 否，仅显式调用 | ARGO_SCIVERSE_API_TOKEN |
| `seltz` | 按调用计费 | 是 | SELTZ_API_KEY |
| `tavily` | 按调用计费 | 是 | ARGO_TAVILY_API_KEY |
| `you` | 按调用计费 | 是 | YDC_API_KEY |
| `yuanbao` | 按调用计费 | 是 | ARGO_YUANBAO_API_KEY |
| `zhihu_global` | 按调用计费 | 是 | ARGO_ZHIHU_ACCESS_SECRET |

**结论**：付费档里有 1 个进了自动路由（felo），用之前先确认额度；低价/按量计费的源有 17 个在自动路由路径上，多数带免费额度或已配密钥。额度记在本地配额表（`backends/quota_profiles.json` 的 limit / period，用量存在本机状态库），用尽后该源在语义路由里被降权；本地表统计的是 argo 自己的调用，若同一密钥还被别的工具用，实际额度以服务商侧为准。想彻底避开计费源，用 `--engine` 显式指定免费源，或走 `--mode budget`。

## 三、特别能力（不是普通网页搜索）

| 能力 | 怎么用 | 说明 |
|---|---|---|
| 垂直结构化卡 | 直接问「北京到上海高铁」「今天油价」「黄金价格」「2026 年历」「上海车牌摇号」等 | 火车票 / 油价 / 贵金属 / 万年历 / 星座 / 手机 / 汽车 / 挂号等有标准答案的问题，直接给答案而不是一堆链接 |
| 抽取型取证 | `argo search "<推文URL或ID>" --engine twitter_syndication` | 按 URL 取单条推文，免登录、零密钥；关键词查询会诚实返回空（该通道没有搜索端点） |
| 学术与数据集 | 问「XX 论文」走学术域（arXiv/OpenAlex/Crossref/EuropePMC/DBLP/Semantic Scholar）；问「数据集/开放数据」走数据集域（DataCite/Zenodo） | 论文与数据集分开走，互不串味 |
| 美股申报原文 | 问「苹果 10-K」「SEC filing」「招股书」 | SEC EDGAR 官方全文检索（免密钥），直出申报文件 |
| 深度研究 | `argo research "问题"` | 问题分解 → 多源采集 → 综合报告；注意它不套娃，worker 里不会再用研究工具 |
| 证据核验 | `argo evidence "query"`（或管道喂搜索结果） | 对结果打分、标注事实/推断/未知 |
| 公众号全文 | `argo article "<链接>"` | 标题 / 正文 / 图片全量抽取 |
| 招聘聚合 | `argo job "岗位"` | BOSS / 猎聘 / 智联 / 前程无忧 / 597 / 今日招聘；免 key 通用搜索 keenable_free / firecrawl 按平台 site: 下推，直连 workable / jobspresso / wellfound / chinajob |
| 抓取与爬站 | `argo fetch "<url>"` / `argo crawl "<url>"` / `argo extract "<url>"` | 四级降级抓取（md 变体 → HTTP → TLS 指纹 → 浏览器）；crawl 走 sitemap/BFS；extract 取表格/Meta/JSON-LD |
| 批量预检 | `argo preflight "url1" "url2" …` | 开工前判定哪些能拿、哪些要登录、哪些已死，三档结论 go / go_with_skips / stop |
| 本地文件搜索 | `argo search "词" --include-local` | 并入本机文件/笔记命中（source=local_files，不参与融合评分） |
| 可复算 | MCP `argo_recompute` / `--allow-recompute` | 数值重算，默认关闭，需要显式授权 |
| 网页截图 / PDF | `argo screenshot` / `argo pdf` 或 MCP `argo_screenshot` / `argo_fetch(mode=pdf)` | 长尾取证能力，按需在 DSH 设置页开启原生工具或挂载 MCP |

## 四、默认关闭的能力怎么打开

- **MCP 工具面**（`ARGO_MCP_TOOLS=all` 开全量，计数以 `mcp_tools.TOOLS` 为准）：默认关（工具定义会常驻注入上下文）。DSH 用户在 profile patch 里取消 `mcp-argo` 段注释后重启；其他客户端见 README「MCP 接入」。
- **原生工具**：默认注册 6 个规范工具（`argo_search` / `argo_fetch` / `argo_code` / `argo_evidence` / `argo_clarify` / `argo_crawl`），其余规格（`argo_research` 除外）可按需在设置页勾选或通过 `nativeTools` 配置开启；`nativeTools: []` 关闭。
- **需密钥的源**：把密钥写进 `~/.config/argo/env`（600 权限）或环境变量，下表中「需自备密钥」一列即变量名。
- **显式专用源**：默认不进自动路由候选池；无确定性通道的用 `argo search "词" --engine <引擎名>` 调用，命中确定性模式（如 DOI、应用商店等明确形态）时自动带入。

## 五、逐源清单（按能力族）

状态含义：**可直接用** = 自动路由会用上；**需自配密钥 / 需装后端工具** = 配好后即可用；**被上游封锁** = 源站当前拒绝；**已停用** = 配置层面关闭。

### 全网搜索（46）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `anysearch` | 可直接用 | 免费 | 1000/天 | — | 域 ai_model、域 book_search、域 chinese_general、域 claim_check、域 code_search、域 crypto_search、域 dataset_search、域 dsh_plugin_search、域 earth_science、域 energy_grid、域 english_tech、域 fact_check、域 financial_news、域 fund_query、域 futures_market、域 fx_query、域 game_search、域 hackernews_search、域 hk_filings、域 image_search、域 japan_law、域 kor_law、域 law_text、域 legal、域 lifecycle_search、域 local_code、域 local_general、域 macro_data、域 medical、域 meme_slang、域 outbreak_health、域 package_intel、域 prediction_market、域 redskill_search、域 rfc_search、域 sec_filings、域 security_search、域 semantic_discovery、域 shopping、域 skill_search、域 soil_agri、域 sports_search、域 stackoverflow_search、域 stock_query、域 ths_hot_search、域 trade_stats、域 transport_rt、域 us_fundamentals、域 us_legal、域 us_stock、域 v2ex_search、域 vehicle_data、域 video、域 wechat_search、域 wenshu_query、域 world_news、域 zhihu_content、深度研究 boost、语义画像命中、通用兜底链 | 通用搜索主力，进程内 JSON-RPC（HttpClient），零 token |
| `contextdev` | 可直接用 | 免费 | 1000/月 | — | 语义画像命中、通用兜底链 | Context.dev 搜索（免 Key 可返回 web 10 条；配 Key 自动用 highlights 相关段落增强 snippet，1000 credits/月） |
| `exa` | 可直接用 | 按调用计费 | 1000/月 | — | 域 english_tech、域 semantic_discovery、域 us_stock、深度研究 boost | Exa 语义搜索（embedding 匹配 + 内容摘要，新户 $20 赠金 + 每月 $10 赠金） |
| `firecrawl` | 可直接用 | 免费 | 1000/月 | — | 域 semantic_discovery、通用兜底链 | Firecrawl 云搜索（search+全文markdown，JS渲染/学术/PDF垂直，keyless 免费层 1000 credits/月） |
| `keenable_free` | 可直接用 | 免费 | 不限 | — | 语义画像命中、通用兜底链 | Keenable 官方免 key 匿名通道（通用网页搜索，无需注册） |
| `lieu` | 可直接用 | 免费 | 不限 | — | 域 semantic_discovery、语义画像命中 | webring 专用搜索（只索引加入 webring 的小众站点，HTML 解析） |
| `local_bing` | 可直接用 | 免费 | 不限 | — | 深度研究 boost、通用兜底链 | Bing本地 |
| `local_search` | 可直接用 | 免费 | 不限 | — | 域 chinese_general、域 local_academic、域 local_chinese、域 local_code、域 local_general、域 local_news、域 local_reference、语义画像命中 | Local Search 聚合 |
| `local_sogou` | 可直接用 | 免费 | 不限 | — | 语义画像命中 | 搜狗本地 |
| `marginalia` | 可直接用 | 免费 | 不限 | — | 域 semantic_discovery、语义画像命中 | Marginalia 独立爬虫索引（非大厂代理，专挖长尾非商业页面；old-search 两步 sst 流程） |
| `mojeek` | 可直接用 | 免费 | 不限 | — | 域 semantic_discovery | Mojeek 独立爬虫搜索引擎（百亿级自主索引，非大厂代理，零用户画像） |
| `mwmbl` | 可直接用 | 免费 | 不限 | — | 域 semantic_discovery | Mwmbl 开源非盈利独立搜索引擎（免 key，JSON API，零用户画像，标题与摘要结构化返回） |
| `parallel_free` | 可直接用 | 免费 | 不限 | — | 域 semantic_discovery、域 video、通用兜底链 | Parallel 免费搜索（官方免费 MCP 端点 search.parallel.ai，无账号无 key；excerpts 长文摘录省 fetch；与按量计费的 parallel REST 通道分立，作其缺位时的补位） |
| `searchmysite` | 可直接用 | 免费 | 不限 | — | 域 semantic_discovery、语义画像命中 | 人工审核准入的个人独立站索引（非商业博客，HTML 解析） |
| `shenma` | 可直接用 | 免费 | 不限 | — | 域 chinese_general | 神马搜索（m.sm.cn/s 移动端 HTML 解析），中文通用网页 |
| `so` | 可直接用 | 免费 | 不限 | — | 域 chinese_general | 360 搜索（so.com/s HTML 解析），中文通用网页 |
| `sogou_weixin_browser` | 可直接用 | 免费 | 不限 | — | 域 wechat_search | 搜狗微信搜索·浏览器兜底通道（ego-browser 真实会话，HTTP 车道被反爬时保底；中间链会话内解析为微信真实链接） |
| `tavily_free` | 可直接用 | 免费 | 不限 | — | 语义画像命中、通用兜底链 | Tavily 官方免 key 匿名通道（通用网页搜索，无需注册） |
| `uapi` | 可直接用 | 免费 | 不限 | — | 域 fact_check、域 semantic_discovery、语义画像命中、通用兜底链 | UAPI 聚合搜索 |
| `wechat_sogou` | 可直接用 | 免费 | 不限 | — | 域 chinese_general、域 wechat_search | 搜狗微信搜索引擎（公众号文章，免登录，中间链自动解析为微信真实链接可引用；fast 跳过解析） |
| `wiby` | 可直接用 | 免费 | 不限 | — | 域 semantic_discovery、语义画像命中 | Wiby 老式手工网页索引（专收非商业化页面，JSON 免认证） |
| `bing_rss` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | Bing 网页搜索 RSS 出口（免 key 免 HTML 解析；local_bing 改版/风控时的稳定备胎） |
| `bocha` | 需自备密钥 | 低价计费 | 不限 | ARGO_BOCHA_API_KEY | 域 chinese_general、域 local_chinese、域 modal_card、域 shopping、语义画像命中 | 博查搜索 API（中文，freshness 按查询时效动态化） |
| `brave` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_BRAVE_API_KEY | 显式调用（--engine） | Brave Search API（需自备 API key，显式指定 --engine brave 时生效） |
| `byted` | 需自备密钥 | 低价计费 | 不限 | ARGO_BYTED_API_KEY | 域 chinese_general、域 chinese_tech_deep、域 fact_check、域 financial_news、域 legal、域 local_news、域 news_realtime、域 weather_query、语义画像命中 | 字节搜索 API，中文通用/news |
| `byted_global` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_BYTED_API_KEY | 显式调用（--engine） | 豆包搜索 Global 版（global_search，SearchType=web，支持 site/filetype/recency 语法） |
| `deepseek_search` | 需自备密钥 + 显式专用 | 付费 | 不限 | DEEPSEEK_API_KEY | 显式调用（--engine） | DeepSeek 官方文本搜索（type=text，支持操作符编译、长摘要 summary、ori_question、localization 与 need_content 正文直达） |
| `epochal` | 需自备密钥 + 显式专用 | 按调用计费 | 不限 | EPOCHAL_API_KEY | 显式调用（--engine） | Epochal Live Search（自建索引，返回正文摘要 + published_at；垂类参数未启用） |
| `epochal_free` | 已停用 | 免费 | 不限 | — | 已停用 | Epochal Live Search 免 key 通道（按 IP 限流，最多 10 条） |
| `epochal_time_portal` | 已停用 | 按调用计费 | 不限 | EPOCHAL_API_KEY | 已停用 | Epochal Time Portal（按 --as-of 时刻检索历史网页快照；需 EPOCHAL_API_KEY） |
| `felo` | 需自备密钥 + 显式专用 | 付费 | 不限 | ARGO_FELO_API_KEY | 语义画像命中；命中模式可自动带入 | Felo AI 搜索 API（需自备 API key，显式指定 --engine felo 时生效） |
| `fourget` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_FOURGET_URL | 显式调用（--engine） | 4get 极简无状态隐私元搜索引擎（支持自建节点，替代重型 SearXNG） |
| `grok_web` | 需自备密钥 + 显式专用 | 付费 | 不限 | XAI_API_KEY、ARGO_GROK_API_KEY | 显式调用（--engine） | Grok 服务端网页检索，返回引用和生成摘要，按工具调用和模型用量计费。 |
| `helve` | 需自备密钥 + 显式专用 | 付费 | 不限 | HELVE_API_KEY | 显式调用（--engine） | Helve web search API (/v1/search，按次付费，仅 --engine helve 显式调用) |
| `keenable` | 需自备密钥 | 免费 | 100000/月 | ARGO_KEENABLE_API_KEY | 域 english_tech、语义画像命中 | Keenable 通用网页搜索（ranked results，含 published_at，按 credits 计费） |
| `local_baidu` | 显式专用 | 免费 | 不限 | — | 语义画像命中；命中模式可自动带入 | 百度本地 |
| `local_yandex` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | Yandex 本地通道（local-search 实测最稳后端，多语言兜底） |
| `metaso` | 需自备密钥 | 低价计费 | 不限 | ARGO_METASO_API_KEY | 域 chinese_general、语义画像命中 | 秘塔搜索 API（中文 AI 搜索） |
| `octen` | 需自备密钥 | 按调用计费 | 不限 | ARGO_OCTEN_API_KEY | 域 chinese_general、域 chinese_tech_deep、域 english_tech、域 fact_check、域 news_realtime、深度研究 boost、通用兜底链 | Octen AI 高速搜索（需 OCTEN_API_KEY；支持 broad-search） |
| `parallel` | 需自备密钥 | 按调用计费 | 不限 | PARALLEL_API_KEY | 域 chinese_tech_deep | Parallel AI 批量搜索（excerpts 长文摘录，结果自带正文省 fetch） |
| `searxng` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_SEARXNG_URL | 显式调用（--engine） | SearXNG 直连（已废弃，由 T3 替代） |
| `tavily` | 需自备密钥 | 按调用计费 | 1000/月 | ARGO_TAVILY_API_KEY | 域 fact_check、域 semantic_discovery、语义画像命中 | Tavily AI 搜索 API（免费层 1000 次/月，超出按美元计费；与 exa 同为 api 档） |
| `tinyfish` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_TINYFISH_API_KEY | 显式调用（--engine） | TinyFish 实时网页搜索（免费，浏览器渲染，结果含原文摘要，X-API-Key 认证） |
| `you` | 需自备密钥 | 按调用计费 | 不限 | YDC_API_KEY | 域 news_realtime | You.com 网页+新闻搜索（时效性强，官方一手源，web/news 合并） |
| `yuanbao` | 需自备密钥 | 按调用计费 | 2000/月 | ARGO_YUANBAO_API_KEY | 域 chinese_general、域 company_search、域 shopping、域 wechat_search | 腾讯元宝搜索 |
| `zhihu_global` | 需自备密钥 | 按调用计费 | 5000/天 | ARGO_ZHIHU_ACCESS_SECRET | 域 chinese_general、域 news_realtime、域 zhihu_content | 知乎开放平台全网搜索（SearchDB=all 全网索引 + Filter host== 站点限定；需 ZHIHU_ACCESS_SECRET） |

### 其他垂直（45）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `aviation_weather` | 可直接用 | 免费 | 不限 | — | 域 aviation_weather | 航空气象（METAR 实时例行天气报告，按 ICAO 机场代码查询） |
| `clawhub` | 可直接用 | 免费 | 不限 | — | 域 skill_search | ClawHub 技能生态聚合（OpenClaw + skills.sh 条目，免认证，带生态下载量与官方标记） |
| `coingecko` | 可直接用 | 免费 | 不限 | — | 域 crypto_search、语义画像命中 | CoinGecko 币种搜索（免认证；上游 429 限流较严，qps 压到 1 避免连发被封） |
| `ddgs_images` | 可直接用 | 免费 | 不限 | — | 域 image_search | 通用图片搜索（免 Key，覆盖全网图片；无版权标注，发布前须自行核对） |
| `deepseek1024` | 可直接用 | 免费 | 不限 | — | 域 dsh_plugin_search、语义画像命中 | DSH 插件目录（13855 条，免认证，带安装命令与安装量/星数/增长口径） |
| `dsh_hub` | 可直接用 | 免费 | 不限 | — | 域 dsh_plugin_search | DSH 插件市场（18933 条，免认证，带社区评分与可安装性判定） |
| `dshopen` | 可直接用 | 免费 | 不限 | — | 域 dsh_plugin_search | DSH 插件精选目录（894 条，免认证，本地匹配，带分类与 DSH 版本约束） |
| `electricity_maps` | 可直接用 | 免费 | 不限 | — | 域 energy_grid、语义画像命中 | 全球电网分区目录（zones 免 key） |
| `eu_opendata` | 可直接用 | 免费 | 不限 | — | 域 law_text、语义画像命中 | 欧盟开放数据目录（24 语言元数据） |
| `explainx` | 可直接用 | 免费 | 不限 | — | 域 skill_search、语义画像命中 | explainx 技能目录（12075 条，免认证，带安装量/分类/官方标记） |
| `fr_opendata` | 可直接用 | 免费 | 不限 | — | 域 law_text、语义画像命中 | 法国政府开放数据目录（data.gouv.fr） |
| `gbfs_nyc` | 可直接用 | 免费 | 不限 | — | 域 transport_rt | GBFS 共享单车站点（NYC Citi Bike，通用规范，免认证） |
| `google_patents` | 可直接用 | 免费 | 不限 | — | 域 patent_search | Google Patents 专利搜索（技术尽调/竞品分析，免认证） |
| `itotii` | 可直接用 | 免费 | 不限 | — | 域 meme_slang、语义画像命中 | itotii 梗百科（中文流行语/网络梗溯源，WordPress REST，免认证） |
| `know_your_meme` | 可直接用 | 免费 | 不限 | — | 域 meme_slang、语义画像命中 | Know Your Meme（英文 meme 词条溯源，HTML 解析） |
| `models_dev` | 可直接用 | 免费 | 不限 | — | 域 ai_model | models.dev AI 模型目录（全量缓存，免认证） |
| `openfoodfacts` | 可直接用 | 免费 | 不限 | — | 域 soil_agri | Open Food Facts 全球食品成分库（200+ 国家，多语言，免 key） |
| `polymarket` | 可直接用 | 免费 | 不限 | — | 域 prediction_market、语义画像命中 | Polymarket 预测市场搜索（叙事源，非事实真值） |
| `rfc_editor` | 可直接用 | 免费 | 不限 | — | 域 rfc_search | RFC/互联网标准文档检索（datatracker.ietf.org 免认证） |
| `skills_sh` | 可直接用 | 免费 | 不限 | — | 域 skill_search | skills.sh 技能目录（57k+，免认证，Vercel 官方安装遥测） |
| `skillsmp` | 可直接用 | 免费 | 不限 | — | 域 skill_search | SkillsMP Agent 技能聚合目录（200万+ 开源技能独立索引，免认证，带仓库星数与可安装的 GitHub 目录） |
| `steam` | 可直接用 | 免费 | 不限 | — | 域 game_search、语义画像命中 | Steam 商店搜索（免认证） |
| `train` | 可直接用 | 免费 | 不限 | — | 域 modal_card、域 transport_rt | 火车余票/中转/经停查询（免 Key：12306 官方接口） |
| `urban_dictionary` | 可直接用 | 免费 | 不限 | — | 域 meme_slang、语义画像命中 | Urban Dictionary（英文俚语定义与例句，官方 API） |
| `wallhaven` | 可直接用 | 免费 | 不限 | — | 域 image_search | Wallhaven 壁纸图库（免 key，匿名仅 SFW，45 req/min；原图直链+分辨率，无许可标注） |
| `weather` | 可直接用 | 免费 | 不限 | — | 域 weather_query | 天气查询（免 Key：wttr.in 主用 + Open-Meteo 兜底，当前+未来预报） |
| `weather_cn` | 可直接用 | 免费 | 不限 | — | 域 weather_query | 中国天气网城市实况（城市联想取 cityid → sk JSON，免认证，两步） |
| `wikimedia_commons` | 可直接用 | 免费 | 不限 | — | 域 image_search | Wikimedia Commons 通用图库（免 key，CC 素材，原图直链+许可+宽高） |
| `animetrace` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | AnimeTrace 动漫角色识别（query 为图片 URL 或本地图片路径，免 key，给作品名与角色名，按 IP 限频） |
| `appstore` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | Apple App Store 应用搜索（iTunes Search API，免 Key，带版本更新时间、评分与分类） |
| `byted_global_image` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_BYTED_API_KEY | 显式调用（--engine） | 豆包搜索 Global 文搜图（SearchType=image，按 Type=image 过滤 Snippet 图片项，最多返回 n 张） |
| `byted_global_visual` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_BYTED_API_KEY | 显式调用（--engine） | 豆包搜索 Global 图搜图（SearchType=visual；query 为图片 URL 或本地图片路径，返回相似商品/图片页与结果图） |
| `datagov_uk` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | data.gov.uk 英国政府开放数据目录（CKAN，免 key） |
| `deepseek_image` | 需自备密钥 + 显式专用 | 付费 | 不限 | DEEPSEEK_API_KEY | 显式调用（--engine） | DeepSeek 官方以文搜图（type=text_to_image，返回 7 天临时图片直链、缩略图、来源页、长摘要与权威等级） |
| `deepseek_visual` | 需自备密钥 + 显式专用 | 付费 | 不限 | DEEPSEEK_API_KEY | 显式调用（--engine） | DeepSeek 官方以图搜图（type=image_to_image，支持公网 URL/本地 Base64、region 区域裁剪与辅助文本检索） |
| `feed` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | RSS 种子注册表（美联储新闻稿、Nature 期刊新闻、Lobsters、Solidot；固定窗口本地过滤，显式调用） |
| `google_lens` | 需自备密钥 + 显式专用 | 付费 | 不限 | ARGO_SERPAPI_API_KEY | 显式调用（--engine） | Google Lens 通用视觉反查（query 为公网图片 URL 或本地图片路径，本地图经 SerpAPI Image API 上传，付费档 250 次/月免费额度，回精确匹配/视觉相似/相关网页三档）；cost_per_call ¥0.11 按 Developer 计划 $75/5000 次折算，仅面板估算，不代表实扣 |
| `metaso_image` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_METASO_API_KEY | 语义画像命中；命中模式可自动带入 | 秘塔搜索（图片） |
| `metaso_podcast` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_METASO_API_KEY | 语义画像命中；命中模式可自动带入 | 秘塔搜索（播客） |
| `metaso_video` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_METASO_API_KEY | 语义画像命中；命中模式可自动带入 | 秘塔搜索（视频） |
| `pixiv` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | Pixiv 作品检索：关键词搜图或按画师（user:<id>、画师主页链接、画师:<名>）列作品；结果标通道，默认过滤 R-18 |
| `qweather` | 需自备密钥 | 免费 | 不限 | ARGO_QWEATHER_KEY | 域 weather_query | 和风天气实时天气（需 QWEATHER_KEY） |
| `realtime_index` | 已停用 | 免费 | 不限 | — | 已停用 | 实时索引数据源（免 Key，结构化输出，带发布时间维度与时间窗过滤） |
| `saucenao` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_SAUCENAO_API_KEY | 显式调用（--engine） | SauceNAO 二次元图源反查（query 为图片 URL 或本地图片路径，免费 key 150 次/日，给相似度与 Pixiv 等出处页） |
| `tracemoe` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | trace.moe 动画场景识别（query 为图片 URL，免 key，给作品名+集数+时间点，按出口 IP 限频） |

### 学术文献（32）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `arxiv` | 可直接用 | 免费 | 不限 | — | 域 academic、域 local_academic、域 scholar_search、域 tech_deep、深度研究 boost、语义画像命中 | arXiv 论文搜索 |
| `biorxiv` | 可直接用 | 免费 | 不限 | — | 域 academic、深度研究 boost | bioRxiv/medRxiv 预印本（DOI 单篇详情 / 最近 3 天列表） |
| `cnii` | 可直接用 | 免费 | 不限 | — | 域 academic、语义画像命中 | 日本国立情报学研究所学术总库（论文/博士论文/科研项目，JSON-LD） |
| `core` | 可直接用 | 免费 | 不限 | — | 域 academic | CORE 开放获取全文（含 PDF 直链，覆盖机构仓储灰色文献） |
| `crossref` | 可直接用 | 免费 | 不限 | — | 域 academic、深度研究 boost | Crossref DOI 元数据 API（免认证，礼貌池 mailto） |
| `datacite` | 可直接用 | 免费 | 不限 | — | 域 dataset_search | DataCite 科研数据集搜索（Dryad/Figshare/Dataverse/OSF 等仓储，免认证） |
| `dblp` | 可直接用 | 免费 | 不限 | — | 域 academic、语义画像命中 | DBLP 计算机科学文献（免认证，偶发 SSL 抖动） |
| `doaj` | 可直接用 | 免费 | 不限 | — | 域 academic、语义画像命中 | 开放获取期刊全球总库（80+ 语种，元数据统一英文） |
| `europepmc` | 可直接用 | 免费 | 不限 | — | 域 academic | Europe PMC 生物医学文献（免认证，SS 429 后备） |
| `figshare` | 可直接用 | 免费 | 不限 | — | 域 academic、语义画像命中 | 科研数据集检索（论文/数据/图表） |
| `google_scholar` | 可直接用 | 免费 | 不限 | — | 域 scholar_search、深度研究 boost、语义画像命中 | Google Scholar（学术论文搜索，HTTP 页面解析） |
| `hal` | 可直接用 | 免费 | 不限 | — | 域 academic、语义画像命中 | 法国全国科研机构开放仓储（Solr JSON） |
| `hf_papers` | 可直接用 | 免费 | 不限 | — | 域 academic | Hugging Face Papers 论文检索（免认证，含 upvotes/作者/发布日期，arXiv 与 OpenAlex 无的社交信号） |
| `k10plus` | 可直接用 | 免费 | 不限 | — | 域 book_search | K10plus 联合目录（德国最大图书馆联合目录，SRU，免认证） |
| `local_arxiv` | 可直接用 | 免费 | 不限 | — | 域 patent_search、语义画像命中 | arXiv本地 |
| `local_crossref` | 可直接用 | 免费 | 不限 | — | 经 local_search 展开 | Crossref本地 |
| `local_pubmed` | 可直接用 | 免费 | 不限 | — | 域 academic、域 medical | PubMed本地 |
| `local_semantic_scholar` | 可直接用 | 免费 | 不限 | — | 经 local_search 展开 | Semantic Scholar本地 |
| `openaire` | 可直接用 | 免费 | 不限 | — | 域 academic、深度研究 boost | OpenAIRE 学术聚合（EU 资助项目维度，免 key，DOI 入口） |
| `openalex` | 可直接用 | 免费 | 不限 | — | 域 academic、域 chem_search、域 tech_deep、深度研究 boost | OpenAlex 2.5亿+论文索引（免认证，礼貌池 mailto） |
| `opencitations` | 可直接用 | 免费 | 不限 | — | 域 citation_graph、语义画像命中 | OpenCitations 引用图谱（DOI → 被引次数 + 施引/参考文献样本，题名由 OpenAlex 或 Crossref 补齐，免 key） |
| `openreview` | 可直接用 | 免费 | 不限 | — | 域 academic、深度研究 boost | OpenReview 顶会论文（含评审可见性与 PDF，AI/ML 研究为主） |
| `semantic_scholar` | 可直接用 | 免费 | 不限 | — | 域 academic、域 local_academic、域 patent_search、域 tech_deep、深度研究 boost、语义画像命中 | Semantic Scholar API（备选） |
| `zenodo` | 可直接用 | 免费 | 不限 | — | 域 dataset_search | Zenodo 科研数据集搜索（CERN 托管，免认证，DOI 可引用） |
| `doi` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | DOI 内容协商（doi.org 官方解析器，Accept 头直出 CSL JSON 结构化元数据，keyless 免 key 免限次，查询词传裸 DOI） |
| `metaso_doc` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_METASO_API_KEY | 语义画像命中；命中模式可自动带入 | 秘塔文档（原文） |
| `metaso_scholar` | 需自备密钥 + 显式专用 | 低价计费 | 不限 | ARGO_METASO_API_KEY | 语义画像命中；命中模式可自动带入 | 秘塔学术（题录） |
| `ncpssd` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | NCPSSD（国家哲学社会科学文献中心）——中文期刊/集刊题录与摘要，命中常带全文 PDF 直链（表单 POST 经 CLI 桥） |
| `sciverse` | 需自备密钥 + 显式专用 | 按调用计费 | 不限 | ARGO_SCIVERSE_API_TOKEN | 显式调用（--engine） | Sciverse（题录） |
| `tinyfish_paper` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_TINYFISH_API_KEY | 显式调用（--engine） | TinyFish 学术论文搜索（免费，含作者/发表处/年份/被引/pdf_url） |
| `unpaywall` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_UNPAYWALL_EMAIL | 显式调用；命中确定性模式可自动带入 | Unpaywall 开放获取定位（DOI → 是否有合法免费全文及链接；需 ARGO_UNPAYWALL_EMAIL） |
| `zbmath` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | zbMATH Open 数学文献索引（含 MSC 分类号，免 key） |

### 媒体 / 图书（23）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `anilist` | 可直接用 | 免费 | 不限 | — | 域 anime_encyclopedia、语义画像命中 | AniList 动漫条目直连（免密钥 GraphQL：集数/评分/年份/简介/封面） |
| `artic` | 可直接用 | 免费 | 不限 | — | 域 art_museum | 芝加哥艺术博物馆馆藏（免认证，含 IIIF 图像） |
| `bangumi` | 可直接用 | 免费 | 不限 | — | 域 anime_encyclopedia | Bangumi 番剧仓库（动画/漫画/游戏条目元数据，官方开放 API，免认证） |
| `cleveland` | 可直接用 | 免费 | 不限 | — | 域 art_museum | 克利夫兰艺术博物馆（CC0 开放图像，免认证） |
| `deezer` | 可直接用 | 免费 | 不限 | — | 域 media_search | 音乐艺人/专辑（Deezer，免认证） |
| `douban_book` | 可直接用 | 免费 | 不限 | — | 域 book_search | 豆瓣读书搜索（评分/出版社/年份/价格，免认证） |
| `douban_movie` | 可直接用 | 免费 | 不限 | — | 域 film_search | 豆瓣电影搜索（中文片名/年份/类型，免认证，suggest 接口） |
| `gutenberg` | 可直接用 | 免费 | 不限 | — | 域 book_search | Project Gutenberg 公版书全文检索（gutendex.com 免认证） |
| `imdb` | 可直接用 | 免费 | 不限 | — | 域 film_search、语义画像命中 | IMDb suggestion API（电影/剧集/人物，免认证） |
| `itunes` | 可直接用 | 免费 | 不限 | — | 域 film_search、域 media_search、语义画像命中 | iTunes Search API（音乐/专辑、播客节目与单集（含集数/时长/发布日期）；中文 country=cn，免认证） |
| `listenbrainz` | 可直接用 | 免费 | 不限 | — | 域 media_search | 音乐收听趋势榜（ListenBrainz，免认证） |
| `local_imdb` | 可直接用 | 免费 | 不限 | — | 域 film_search、语义画像命中 | IMDb suggestion API（local-search 垂直别名，与 imdb 同源） |
| `met_museum` | 可直接用 | 免费 | 不限 | — | 域 art_museum | Met Museum 藏品库（艺术/博物馆藏品，两跳搜索，免认证；公版件带高清直链与许可） |
| `musicbrainz` | 可直接用 | 免费 | 不限 | — | 域 media_search、语义画像命中 | MusicBrainz 音乐人/作品元数据（免认证，限速 1rps） |
| `nasa_images` | 可直接用 | 免费 | 不限 | — | 域 astro_space、域 earth_science | NASA 图像视频库（公开航天影像，免认证，匿名约 30 req/h） |
| `netease_music` | 可直接用 | 免费 | 不限 | — | 域 media_search | 网易云音乐搜索（中文曲库/专辑元数据，免认证，非官方接口） |
| `open_library` | 可直接用 | 免费 | 不限 | — | 域 book_search、语义画像命中 | Open Library 图书搜索（免认证） |
| `openverse` | 可直接用 | 免费 | 不限 | — | 域 image_search、语义画像命中 | Openverse 开放版权图库（免认证，CC 素材） |
| `qq_music` | 可直接用 | 免费 | 不限 | — | 域 media_search、语义画像命中 | QQ 音乐曲库搜索（歌手/歌曲/专辑） |
| `tvmaze` | 可直接用 | 免费 | 不限 | — | 域 film_search | 电视剧元数据（TVMaze，免认证，含首播/语言/评分） |
| `vam` | 可直接用 | 免费 | 不限 | — | 域 art_museum | V&A 博物馆馆藏（免 key，装饰艺术/设计，IIIF 直链 800px；images_exist=1 只回有图件） |
| `wechat_mp` | 可直接用 | 免费 | 不限 | — | 域 wechat_search、语义画像命中 | 微信公众号文章直连（免密钥 site 下推 + 文章页首元数据富化：标题/摘要/公众号名） |
| `weread` | 需自备密钥 | 免费 | 不限 | ARGO_WEREAD_API_KEY | 域 book_search | 微信读书图书搜索（中文书目/评分/在读，需 WEREAD_API_KEY） |

### 社区 UGC（23）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `bilibili` | 可直接用 | 免费 | 不限 | — | 域 social、域 video、语义画像命中 | B站 |
| `csdn` | 可直接用 | 免费 | 不限 | — | 域 cn_tech_community | CSDN 搜索（so.csdn.net v3 JSON，免认证；标题与摘要的高亮标签、URL 追踪参数在引擎内清洗） |
| `fxtwitter` | 可直接用 | 免费 | 不限 | — | 域 social | FxTwitter 公开 API：X/Twitter 推文搜索（零认证，含互动元数据；免登录稳定通道） |
| `hackernews` | 可直接用 | 免费 | 不限 | — | 域 hackernews_search、域 social | Hacker News（Algolia API，科技新闻+讨论） |
| `hatena_bookmark` | 可直接用 | 免费 | 不限 | — | 域 social、语义画像命中 | 日本技术圈书签搜索（RDF RSS，带收藏日期） |
| `juejin` | 可直接用 | 免费 | 不限 | — | 域 chinese_tech_deep、域 cn_tech_community | 掘金技术文章搜索（免认证） |
| `linux_do` | 可直接用 | 免费 | 不限 | — | 语义画像命中 | linux.do 中文技术社区（Discourse 热帖池 + 本地相关性过滤，RSS 免人机门） |
| `lobsters` | 可直接用 | 免费 | 不限 | — | 域 hackernews_search | Lobste.rs 极客社区（高质量底层系统、语言与架构一手讨论实时流，免 key） |
| `qiita` | 可直接用 | 免费 | 不限 | — | 域 social、语义画像命中 | Qiita 日本最大技术社区（匿名 60 req/h） |
| `redskill` | 可直接用 | 免费 | 不限 | — | 域 redskill_search | 小红书 REDSkill 排行榜与全量技能检索（47650 技能，data.json 本地缓存，免认证） |
| `sspai` | 可直接用 | 免费 | 不限 | — | 域 cn_tech_community | 少数派搜索（中文效率/数码/软件文章，免认证） |
| `v2ex` | 可直接用 | 免费 | 不限 | — | 域 cn_tech_community、域 social、域 v2ex_search | V2EX（中文技术社区，官方 API 候选池 + 本地相关性过滤） |
| `weibo` | 可直接用 | 免费 | 不限 | — | 域 social、语义画像命中 | 微博 |
| `x_nitter` | 可直接用 | 免费 | 不限 | — | 域 social、语义画像命中 | X/Twitter 关键词搜索（轮换使用公开 Nitter 站点，免登录、不用密钥；会检查站点可用性、拆分多词查询并分页返回） |
| `grok_x` | 需自备密钥 + 显式专用 | 付费 | 不限 | XAI_API_KEY、ARGO_GROK_API_KEY | 显式调用（--engine） | Grok 服务端检索 X 帖子，返回引用和生成摘要，按获取量和模型用量计费。 |
| `reddit` | 需装后端工具 | 免费 | 不限 | — | 域 social、语义画像命中 | Reddit |
| `twitter` | 需装后端工具 | 免费 | 不限 | — | 域 social、语义画像命中 | X/Twitter 关键词搜索（ego-browser 通道，原生布尔语法 from:/-is:retweet/lang:） |
| `twitter_cli` | 需装后端工具 + 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | X 关键词只读搜索，按返回的作者及发布时间核验简单约束。 |
| `twitter_syndication` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | X/Twitter 单条推文（syndication 通道，免登录零 key，含正文/作者/时间/媒体计数） |
| `xiaohongshu` | 需装后端工具 | 免费 | 不限 | — | 域 social、语义画像命中 | 小红书 |
| `youtube` | 需装后端工具 | 免费 | 不限 | — | 域 video、语义画像命中 | YouTube 视频搜索（rsrc CLI 桥接，yt-dlp 后端，免 Key，带发布时间维度与频道名） |
| `zhihu` | 需自备密钥 | 免费 | 5000/天 | ARGO_ZHIHU_ACCESS_SECRET | 域 shopping、域 social、域 zhihu_content、域 zhihu_hot_list、语义画像命中 | 知乎站内搜索（结构化 AuthorityLevel/赞同数/时间 + 纯问题自动下钻精选回答；需 ZHIHU_ACCESS_SECRET） |
| `zhihu_questions` | 需自备密钥 + 显式专用 | 免费 | 100/天 | ARGO_ZHIHU_ACCESS_SECRET | 显式调用；命中确定性模式可自动带入 | 知乎主题荐题（question_recommendations，按关键词）与问题下回答摘要（question_answers，传 q:<id> 或 answers <问题URL>）；显式按需调用（需 ZHIHU_ACCESS_SECRET） |

### 代码 / 包 / 文档（22）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `crates` | 可直接用 | 免费 | 不限 | — | 域 package_search、语义画像命中 | crates.io Rust 包搜索（免认证，需 UA） |
| `deps_dev` | 可直接用 | 免费 | 不限 | — | 域 package_intel | deps.dev 包依赖（npm/pypi/go/maven/cargo；版本/弃用/发布时间） |
| `devto` | 可直接用 | 免费 | 不限 | — | 域 cn_tech_community、语义画像命中 | DEV.to 技术文章搜索（免认证） |
| `docker_hub` | 可直接用 | 免费 | 不限 | — | 域 package_search、语义画像命中 | Docker Hub 镜像搜索（免认证） |
| `endoflife` | 可直接用 | 免费 | 不限 | — | 域 lifecycle_search | 产品生命周期（版本/最新/支持期/EOL，endoflife.date 200+ 产品） |
| `eng_blogs` | 可直接用 | 免费 | 不限 | — | 域 english_tech | 全球顶尖工程团队博客聚合（Cloudflare/Netflix/GitHub/Fly.io/AWS/Dropbox 架构与系统实践一手源，免 key） |
| `github` | 可直接用 | 免费 | 1000/天 | — | 域 code_search、域 local_code、域 ml_models、域 package_search、域 tech_deep、深度研究 boost、语义画像命中 | GitHub 代码搜索 API |
| `grep_app` | 可直接用 | 免费 | 不限 | — | 域 code_search | Grep.app 全球百万 GitHub 核心代码正则检索（官方 MCP 传输免认证） |
| `huggingface` | 可直接用 | 免费 | 不限 | — | 域 ai_model、域 code_search、域 ml_models | Hugging Face 模型搜索（免认证） |
| `local_github` | 可直接用 | 免费 | 1000/天 | — | 语义画像命中 | GitHub本地 |
| `local_gitlab` | 可直接用 | 免费 | 不限 | — | 经 local_search 展开 | GitLab本地 |
| `local_stackoverflow` | 可直接用 | 免费 | 不限 | — | 语义画像命中 | StackOverflow本地 |
| `maven` | 可直接用 | 免费 | 不限 | — | 域 package_search | Maven Central 包搜索（Java/JVM，官方权威，含最新版本/版本数/发布时间） |
| `mdn` | 可直接用 | 免费 | 不限 | — | 域 code_search、域 web_docs | MDN Web Docs 搜索（en/官方 API，免认证） |
| `npm` | 可直接用 | 免费 | 不限 | — | 域 package_search、语义画像命中 | npm 包搜索（registry.npmjs.org，免认证，支持 keywords: 等限定符按生态收窄） |
| `nuget` | 可直接用 | 免费 | 不限 | — | 域 package_search | NuGet 包搜索（.NET，官方权威，含版本/下载量/认证/漏洞标记） |
| `pypi` | 可直接用 | 免费 | 不限 | — | 域 package_search | PyPI 包查询（/pypi/{name}/json 精确解析，免认证） |
| `repology` | 可直接用 | 免费 | 不限 | — | 域 package_intel | Repology 全网 Linux/UNIX 跨包管理器生态版本真相（Debian/Arch/Nix/Homebrew 等，免认证） |
| `stackoverflow` | 可直接用 | 免费 | 300/天 | — | 域 stackoverflow_search、域 web_docs、语义画像命中 | Stack Overflow（Stack Exchange API，编程问答） |
| `grepapp_mcp` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | GitHub 全网代码字面模式搜索，经 MCP 通用连接器接入 mcp.grep.app（免 key 匿名可用） |
| `local_npm` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | NPM本地 |
| `local_seek` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | 本机技能与文件检索（seek.py，rg/fd/Spotlight，毫秒级免网络） |

### 百科 / 实体（20）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `baidu_baike` | 可直接用 | 免费 | 不限 | — | 域 cn_encyclopedia、域 company_search、域 entity_search、域 org_entity | 百度百科词条（suggest + OpenAPI 卡片，免认证） |
| `dbpedia` | 可直接用 | 免费 | 不限 | — | 域 entity_search | DBpedia 维基百科结构化知识图谱与实体消歧（JSON 免认证） |
| `dnb` | 可直接用 | 免费 | 不限 | — | 域 book_search、语义画像命中 | 德语出版物最全书目（SRU/RDF XML） |
| `free_dictionary` | 可直接用 | 免费 | 不限 | — | 域 dictionary_search、语义画像命中 | dictionaryapi.dev 英英词典（免认证，响应为数组） |
| `gleif` | 可直接用 | 免费 | 不限 | — | 域 company_search、域 org_entity | GLEIF 全球法人 LEI 注册库（法定名称/注册地/状态/母公司，免 key） |
| `local_wikipedia` | 可直接用 | 免费 | 不限 | — | 经 local_search 展开 | Wikipedia本地 |
| `local_wikiquote` | 可直接用 | 免费 | 不限 | — | 经 local_search 展开 | Wikiquote本地 |
| `local_wiktionary` | 可直接用 | 免费 | 不限 | — | 经 local_search 展开 | Wiktionary本地 |
| `moegirl` | 可直接用 | 免费 | 不限 | — | 域 anime_encyclopedia、语义画像命中 | 萌娘百科（zh.moegirl.org.cn 搜索页 HTML 解析，免认证） |
| `ndl` | 可直接用 | 免费 | 不限 | — | 域 book_search、语义画像命中 | 全日本出版物书目总汇（OpenSearch RSS） |
| `ror` | 可直接用 | 免费 | 不限 | — | 域 org_entity | ROR 研究机构标识（含域名映射，免认证） |
| `stackexchange` | 可直接用 | 免费 | 300/天 | — | 域 stackoverflow_search | StackExchange API 族（StackOverflow 等 180+ 问答站结构化检索，匿名 300/天/IP，免费 key 可提额 10000/天） |
| `tatoeba` | 可直接用 | 免费 | 不限 | — | 域 dictionary_search、语义画像命中 | 400+ 语言对真实句子语料（翻译/语言学习） |
| `wikidata` | 可直接用 | 免费 | 不限 | — | 域 cn_encyclopedia、域 entity_search、域 film_search、域 geo_places、域 org_entity、域 sports_search、语义画像命中 | Wikidata 实体搜索（wbsearchentities，免认证，限流较严） |
| `wikipedia` | 可直接用 | 免费 | 不限 | — | 域 art_museum、域 astro_space、域 dictionary_search、域 entity_search、域 fact_check、域 film_search、域 geo_places、域 local_reference、域 medical、域 org_entity、域 species_search、域 sports_search、域 web_archive、语义画像命中、通用兜底链 | Wikipedia API（T2 替代） |
| `wikisource` | 可直接用 | 免费 | 不限 | — | 域 local_reference | 维基文库（古文/公版文献全文检索，中文引文溯源，免认证） |
| `zdic` | 可直接用 | 免费 | 不限 | — | 域 dictionary_search | 汉典（中文字词典：字义/音韵/字源，HTML 解析，免认证） |
| `zh_wikipedia` | 可直接用 | 免费 | 不限 | — | 域 anime_encyclopedia、域 cn_encyclopedia、域 entity_search、域 geo_places、域 org_entity、域 sports_search | 中文维基百科（MediaWiki API，与 en.wikipedia 同构） |
| `europeana` | 显式专用 | 免费 | 不限 | — | 语义画像命中；命中模式可自动带入 | 欧洲 27 国文化遗产聚合（官方公共 demo key，共享限额，故显式调用） |
| `opencorporates` | 需自备密钥 | 免费 | 不限 | OPENCORPORATES_API_TOKEN | 域 company_search | OpenCorporates 全球公司注册（尽调/反欺诈，需 api_token） |

### 本地新闻流（17）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `aljazeera` | 可直接用 | 免费 | 不限 | — | 域 world_news | 半岛电视台阿语（半岛阿语版，阿拉伯世界一手视角，免 key） |
| `antara` | 可直接用 | 免费 | 不限 | — | 域 world_news | 安塔拉通讯社（印尼国家通讯社（ANTARA），免 key） |
| `ct24` | 可直接用 | 免费 | 不限 | — | 域 world_news | 捷克电视台24（ČT24，捷克公共电视新闻，免 key） |
| `dw_news` | 可直接用 | 免费 | 不限 | — | 域 intl_news_flash | 德国之声英语版 RSS（德语区/欧洲公共广播视角，条目数最多的一档） |
| `elpais` | 可直接用 | 免费 | 不限 | — | 域 world_news | 西班牙国家报（El País，西语世界发行量最大的日报，免 key） |
| `faz` | 可直接用 | 免费 | 不限 | — | 域 world_news | 法兰克福汇报（FAZ，德国全国性日报，免 key） |
| `folha` | 可直接用 | 免费 | 不限 | — | 域 world_news | 巴西页报（Folha de S.Paulo，巴西最大日报，免 key） |
| `france24` | 可直接用 | 免费 | 不限 | — | 域 intl_news_flash | France 24 英语版 RSS（法语区一手的国际新闻实时流，免 key） |
| `guardian_rss` | 可直接用 | 免费 | 不限 | — | 域 intl_news_flash | 卫报世界版 RSS（一手国际新闻实时流；摘要密度最高的一档，免 key） |
| `hurriyet` | 可直接用 | 免费 | 不限 | — | 域 world_news | 自由报（Hürriyet，土耳其主流日报，免 key） |
| `lefigaro` | 可直接用 | 免费 | 不限 | — | 域 world_news | 费加罗报（Le Figaro，法国主流日报，免 key） |
| `matichon` | 可直接用 | 免费 | 不限 | — | 域 world_news | 泰国民族报（Matichon，泰国主流日报，免 key） |
| `nhk` | 可直接用 | 免费 | 不限 | — | 域 world_news | NHK 新闻（日本放送协会主要新闻，公共广播一手源，免 key） |
| `tass` | 可直接用 | 免费 | 不限 | — | 域 world_news | 塔斯社（俄罗斯国家通讯社（ТАСС），俄语一手新闻，免 key） |
| `vnpress` | 可直接用 | 免费 | 不限 | — | 域 world_news | VnExpress（越南最大网络新闻，免 key） |
| `yna` | 可直接用 | 免费 | 不限 | — | 域 world_news | 韩联社（韩国国家通讯社（연합뉴스），韩半岛一手新闻，免 key） |
| `ynet` | 可直接用 | 免费 | 不限 | — | 域 world_news | Ynet 新闻（以色列最大新闻站，希伯来语一手源，免 key） |

### 行情 / 资金（15）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `cninfo` | 可直接用 | 免费 | 不限 | — | 域 company_search、域 financial_news | 巨潮资讯网官方公告（A股公告第一官方源，免认证） |
| `defillama` | 可直接用 | 免费 | 不限 | — | 域 crypto_search | DeFiLlama 协议 TVL（8700+ 协议资金规模/24h 与 7d 变化，免 key） |
| `eastmoney` | 可直接用 | 免费 | 不限 | — | 域 financial_news、域 fund_query、域 fx_query、域 stock_query、域 us_stock、语义画像命中 | 东方财富，金融数据首选 |
| `em_flow` | 可直接用 | 免费 | 不限 | — | 域 stock_query | 东财资金流向（个股主力/北向/板块，push2.eastmoney.com 免认证） |
| `finviz` | 可直接用 | 免费 | 不限 | — | 域 us_stock | Finviz 美股快照（HTML，免认证） |
| `frankfurter` | 可直接用 | 免费 | 不限 | — | 域 fx_query、域 macro_data | Frankfurter ECB 官方参考汇率（免认证，2026-10-06 接入） |
| `hkex` | 可直接用 | 免费 | 不限 | — | 域 hk_filings | 港交所披露易公告检索（港股一手公告 PDF，代码/公司名/标题关键词，免 key） |
| `sec_companyfacts` | 可直接用 | 免费 | 不限 | — | 域 us_fundamentals | SEC XBRL companyfacts 年度结构化财务（营收/净利/资产/EPS，免认证） |
| `sec_edgar` | 可直接用 | 免费 | 不限 | — | 域 sec_filings | SEC EDGAR 美国证监会官方全文检索（公司/财报/申报，免认证） |
| `seeking_alpha` | 可直接用 | 免费 | 不限 | — | 域 us_stock | Seeking Alpha 美股分析（HTML，反爬较强） |
| `shfe` | 可直接用 | 免费 | 不限 | — | 域 futures_market | 上海期货交易所日行情（铜/铝/黄金/螺纹钢等品种，官方一手，免 key） |
| `sina_quote` | 可直接用 | 免费 | 不限 | — | 域 stock_query | 新浪实时行情快照（现价/涨跌/成交量，免认证） |
| `tencent_kline` | 可直接用 | 免费 | 不限 | — | 域 us_stock、语义画像命中 | 腾讯财经前复权日 K 线（A股+港股+美股） |
| `tencent_quote` | 可直接用 | 免费 | 不限 | — | 域 stock_query | 腾讯实时行情（qt.gtimg.cn 免认证，含换手率/市盈率/五档） |
| `yahoo_finance` | 可直接用 | 免费 | 不限 | — | 域 us_stock、语义画像命中 | Yahoo Finance 美股代码解析+实时行情（search/chart 免认证，2026-10-06 接入） |

### 快讯 / 电报（13）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `cls_telegraph` | 可直接用 | 免费 | 不限 | — | 域 cls_telegraph_search、域 em_news_search、域 global_event、域 jin10_flash | 财联社电报（全市场实时快讯，v1 API+本地签名零key） |
| `cn_ai_news` | 可直接用 | 免费 | 不限 | — | 域 chinese_tech_deep | 中文 AI 垂直资讯检索（模型/产品/行业/论文，含发布时间与上游来源） |
| `em_global_news` | 可直接用 | 免费 | 不限 | — | 域 em_news_search、域 global_event | 东财全球资讯（7×24 财经快讯） |
| `google_news` | 可直接用 | 免费 | 不限 | — | 域 global_event、域 news_realtime | Google News RSS（多语言新闻，免认证，支持时间窗与 site: 限定） |
| `jin10` | 可直接用 | 免费 | 不限 | — | 域 cls_telegraph_search、域 jin10_flash | 金十数据财经快讯（免认证） |
| `local_bing_news` | 可直接用 | 免费 | 不限 | — | 语义画像命中 | Bing News本地 |
| `local_google_news` | 可直接用 | 免费 | 不限 | — | 经 local_search 展开 | Google News本地 |
| `people_daily` | 可直接用 | 免费 | 不限 | — | 域 news_realtime | 人民网搜索（权威综合中文新闻，官方接口，免认证） |
| `wallstreetcn` | 可直接用 | 免费 | 不限 | — | 域 financial_news | 华尔街见闻快讯（lives 直播流 JSON，免认证；全量流 + 本地关键词过滤） |
| `em_miaoxiang` | 需自备密钥 | 免费 | 不限 | ARGO_EASTMONEY_APIKEY | 域 financial_news | 东财妙想搜索（官方研报/公告/政策，需 EASTMONEY_APIKEY） |
| `gdelt` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | GDELT 全球新闻事件流（75+ 语言跨国媒体扫描，带域名/语言/国家标注） |
| `seltz` | 需自备密钥 | 按调用计费 | 20000/月 | SELTZ_API_KEY | 域 world_news、语义画像命中 | Seltz 搜索（英文主力，news 语料；结果带发布日期与正文摘录；中文无召回价值已用 langs 排除） |
| `tinyfish_news` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_TINYFISH_API_KEY | 显式调用（--engine） | TinyFish 实时新闻搜索（免费，含 publisher 与发布日期） |

### 法律判例（12）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `courtlistener` | 可直接用 | 免费 | 不限 | — | 域 us_legal | CourtListener 美国判例全文检索（匿名可用，2026-05 起约 5 次/分限额） |
| `egov_law` | 可直接用 | 免费 | 不限 | — | 域 japan_law | 日本法令检索（e-Gov 官方全文，免认证） |
| `federal_register` | 可直接用 | 免费 | 不限 | — | 域 us_legal | 美国联邦公报全文检索（行政法规/提案/通告原文，免 key；一手法规源） |
| `flk_law` | 可直接用 | 免费 | 不限 | — | 域 law_text、域 legal | 国家法律法规数据库（法律/行政法规/司法解释全文，权威法条源，免认证） |
| `gov_policy` | 可直接用 | 免费 | 不限 | — | 域 law_text、语义画像命中 | 中国政府网政策文件库（国务院文件，带发布日期） |
| `gov_regulations` | 可直接用 | 免费 | 不限 | — | 域 law_text、域 legal | 中国政府网规章库（部门规章/地方政府规章，免认证） |
| `kor_law` | 可直接用 | 免费 | 不限 | — | 域 kor_law、语义画像命中 | 韩国国家法令信息中心判例全文检索（官方公开 demo 账号，韩文 XML） |
| `nhtsa_recalls` | 可直接用 | 免费 | 不限 | — | 域 vehicle_data、语义画像命中 | NHTSA 官方车辆召回直连（免密钥：按车型/年款查召回公告/缺陷/补救措施） |
| `nhtsa_vpic` | 可直接用 | 免费 | 不限 | — | 域 vehicle_data | 车辆厂商/车型本体（NHTSA vPIC，免认证） |
| `openstd` | 可直接用 | 免费 | 不限 | — | 域 standards | 国家标准全文公开系统（GB 全文预览入口，HTML 解析，免认证） |
| `std_samr` | 可直接用 | 免费 | 不限 | — | 域 standards | 全国标准信息公共服务平台（国标检索，标准号/状态/日期，免认证） |
| `wenshu` | 可直接用 | 免费 | 不限 | — | 域 law_text、域 legal、域 wenshu_query | 中国裁判文书网（反爬较强，尽力而为） |

### 地球 / 空间（9）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `carbon_intensity` | 可直接用 | 免费 | 不限 | — | 域 energy_grid | 英国电网碳强度与发电结构（国家电网官方，免认证） |
| `energy_charts` | 可直接用 | 免费 | 不限 | — | 域 energy_grid | Energy-Charts 欧洲发电结构/可再生占比（Fraunhofer ISE，免认证） |
| `gdacs` | 可直接用 | 免费 | 不限 | — | 域 earth_science | GDACS 全球多灾种预警（洪水/台风/野火/地震，EU JRC 官方，免认证） |
| `local_openstreetmap` | 可直接用 | 免费 | 不限 | — | 域 geo_places、语义画像命中 | Nominatim 地理编码/地点搜索（OSM，免认证，须带 User-Agent） |
| `nasa_cmr` | 可直接用 | 免费 | 不限 | — | 域 earth_science | NASA CMR 地球科学数据目录（MODIS/遥感，cmr.earthdata.nasa.gov 免认证） |
| `noaa_swpc` | 可直接用 | 免费 | 不限 | — | 域 astro_space | 空间天气（NOAA SWPC，Kp 指数/太阳活动区，官方免认证） |
| `satnogs` | 可直接用 | 免费 | 不限 | — | 域 astro_space | 卫星目录（SatNOGS DB，NORAD ID 精确查/默认列表，免认证；上游搜索过滤已失效） |
| `tle_mirror` | 可直接用 | 免费 | 不限 | — | 域 astro_space | TLE 轨道根数镜像（第三方，Celestrak 不可达时替代，免认证） |
| `usgs` | 可直接用 | 免费 | 不限 | — | 域 earth_science | USGS 地震目录（最近 30 天 M2.5+，earthquake.usgs.gov 免认证） |

### 热榜（9）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `baidu_hot` | 可直接用 | 免费 | 不限 | — | 域 hot_trending | 百度热搜（实时热搜榜，HTML 解析，免认证） |
| `bilibili_hot` | 可直接用 | 免费 | 不限 | — | 域 hot_trending | B站热搜（search/square 热搜词，免认证） |
| `douyin_hot` | 可直接用 | 免费 | 不限 | — | 域 hot_trending | 抖音热榜（iesdouyin word_list JSON，免认证） |
| `ths_hot` | 可直接用 | 免费 | 不限 | — | 域 hot_trending、域 ths_hot_search | 同花顺热点（当日强势股+题材归因，独家能力） |
| `toutiao_hot` | 可直接用 | 免费 | 不限 | — | 域 hot_trending | 今日头条热榜（hot-board JSON，免认证） |
| `weibo_hot` | 可直接用 | 免费 | 不限 | — | 域 hot_trending | 微博热搜榜（side/hotSearch JSON，免登录，需 Referer） |
| `zhihu_hot_app` | 可直接用 | 免费 | 不限 | — | 域 hot_trending | 知乎热榜匿名通道（App JSON，免密钥；开放平台 hot_list 的免费替代） |
| `x_trending` | 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | X (Twitter) Trending 全球热榜（ego-browser 浏览器通道，带分类与排名；显式调用） |
| `zhihu_hot` | 需自备密钥 | 免费 | 100/天 | ARGO_ZHIHU_ACCESS_SECRET | 域 hot_trending、域 zhihu_hot_list | 知乎开放平台热榜 hot_list（日配额约 100；需 ZHIHU_ACCESS_SECRET；原 zhihu skill 迁入） |

### 生物 / 蛋白（9）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `gbif` | 可直接用 | 免费 | 不限 | — | 域 species_search | 全球生物多样性物种检索（学名/俗名，api.gbif.org 免认证） |
| `iplant` | 可直接用 | 免费 | 不限 | — | 域 species_search | iPlant 植物智（中文植物名/俗名 → 学名 + 分类，中科院植物所，免认证） |
| `obis` | 可直接用 | 免费 | 不限 | — | 域 species_search | OBIS 海洋物种观测（IOC/UNESCO 官方，2.29 亿条记录，免认证） |
| `rcsb_pdb` | 可直接用 | 免费 | 不限 | — | 域 protein_search | RCSB PDB 蛋白质结构检索（search.rcsb.org v2 免认证） |
| `uniprot` | 可直接用 | 免费 | 不限 | — | 域 protein_search | UniProt 蛋白质/基因组检索（rest.uniprot.org 免认证） |
| `usda` | 可直接用 | 免费 | 不限 | — | 域 soil_agri、语义画像命中 | 美国农业部食品营养成分（官方 DEMO_KEY） |
| `who_don` | 可直接用 | 免费 | 不限 | — | 域 medical、域 outbreak_health | WHO 疫情暴发通报（世卫官方公共卫生事件，免认证 OData） |
| `who_gho` | 可直接用 | 免费 | 不限 | — | 域 medical、域 outbreak_health | WHO GHO 全球卫生指标（世卫官方统计目录，免认证） |
| `worms` | 可直接用 | 免费 | 不限 | — | 域 species_search | WoRMS 海洋物种权威命名（分类学标准，免认证） |

### 宏观数据（7）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `cfets` | 可直接用 | 免费 | 不限 | — | 域 fx_query | 中国外汇交易中心人民币中间价（25 个币种，官方授权口径，免 key） |
| `eurostat` | 可直接用 | 免费 | 不限 | — | 域 macro_data、语义画像命中 | 欧盟统计局宏观数据（EU 国家 GDP/人均GDP/失业率/人口，ec.europa.eu SDMX 免认证） |
| `fred` | 可直接用 | 免费 | 不限 | — | 域 macro_data | FRED 宏观时序数据（CPI/失业率/国债收益率/GDP/M2，免认证） |
| `fx_rate` | 可直接用 | 免费 | 不限 | — | 域 fx_query、域 macro_data | 实时汇率（open.er-api.com 免认证） |
| `nbs_stats` | 可直接用 | 免费 | 不限 | — | 域 macro_data、语义画像命中 | 国家统计局分省/全国宏观数据（GDP/CPI/PPI/人口，data.stats.gov.cn V2 免认证） |
| `un_comtrade` | 可直接用 | 免费 | 不限 | — | 域 trade_stats | UN Comtrade 双边贸易（国家+HS 码+年份+流向；preview 免 key） |
| `worldbank` | 可直接用 | 免费 | 不限 | — | 域 macro_data | 世界银行宏观指标（GDP/通胀/失业/人口，api.worldbank.org 免认证） |

### 垂直结构化卡（5）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `open_meteo` | 可直接用 | 免费 | 不限 | — | 域 weather_query、语义画像命中 | 全球天气（城市/地名 → 坐标 → 当前天气 + 逐日预报，免认证；预报天数取查询跨度词，默认 3 天） |
| `open_meteo_aq` | 可直接用 | 免费 | 不限 | — | 域 air_quality、语义画像命中 | 全球空气质量（城市/地名 → 坐标 → PM2.5、PM10、美国 AQI、欧洲 AQI，免认证） |
| `opensky` | 可直接用 | 免费 | 不限 | — | 域 transport_rt、语义画像命中 | 全球 ADS-B 实时航班（主要都会区 bbox，免 key） |
| `bocha_ai` | 需自备密钥 | 低价计费 | 不限 | ARGO_BOCHA_API_KEY | 域 modal_card | 博查 AI 搜索（ai-search 端点网页结果直连） |
| `wolframalpha` | 需自备密钥 + 显式专用 | 免费 | 不限 | ARGO_WOLFRAM_APPID | 显式调用（--engine） | WolframAlpha 计算知识引擎（需自备 APPID，显式指定 --engine wolframalpha 时生效） |

### 体育（4）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `jolpica` | 可直接用 | 免费 | 不限 | — | 域 sports_search | F1 车手积分榜/赛程（Jolpica，Ergast 继任，免认证） |
| `openf1` | 可直接用 | 免费 | 不限 | — | 域 sports_search | F1 车手/车队/赛程数据（OpenF1，免认证，社区维护） |
| `openligadb` | 可直接用 | 免费 | 不限 | — | 域 sports_search | 德甲/欧洲联赛赛程比分（OpenLigaDB，免认证） |
| `thesportsdb` | 可直接用 | 免费 | 不限 | — | 域 sports_search、语义画像命中 | TheSportsDB 球员/球队/赛事（公开 test key，免认证） |

### 化学 / 药学（4）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `chembl` | 可直接用 | 免费 | 不限 | — | 域 chem_search、语义画像命中 | ChEMBL 药物分子库（EMBL-EBI 官方，免密钥：药物类型/最大临床阶段/首次批准） |
| `clinicaltrials` | 可直接用 | 免费 | 不限 | — | 域 medical | ClinicalTrials.gov v2 临床试验（免认证） |
| `openfda` | 可直接用 | 免费 | 不限 | — | 域 medical | openFDA 药品标签（免认证） |
| `pubchem` | 可直接用 | 免费 | 不限 | — | 域 chem_search、语义画像命中 | 化学/药学化合物检索（分子式/分子量/IUPAC/SMILES，pubchem.ncbi.nlm.nih.gov 免认证） |

### security（3）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `cisa_alerts` | 可直接用 | 免费 | 不限 | — | 域 security_search | CISA 官方网络安全警报（正在被实际利用的已知漏洞、工控安全与国家级安全公告，一手权威，免 key） |
| `crt_sh` | 可直接用 | 免费 | 不限 | — | 域 security_search | crt.sh 证书透明度日志（子域名/证书情报，免认证，响应较慢） |
| `nvd` | 可直接用 | 免费 | 不限 | — | 域 security_search | NVD 漏洞情报（CVE 编号/描述/CVSS 与 KEV 标记；免认证 5 请求/30 秒） |

### 个人数据（3）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `digup` | 需装后端工具 + 显式专用 | 免费 | 不限 | — | 显式调用（--engine） | DigUp（EmbeddingGemma 2 本地多模态嵌入，全程离线）——照片/截图/PDF/文档/音视频按内容检索 |
| `zhihu_kb` | 需自备密钥 + 显式专用 | 免费 | 500/天 | ARGO_ZHIHU_ACCESS_SECRET | 显式调用；命中确定性模式可自动带入 | 知乎知识库只读 RAG 检索与列库（knowledge/search 与 knowledge/bases；支持 scope/kb 过滤与 bases 列库）；显式按需调用（需 ZHIHU_ACCESS_SECRET） |
| `zhihu_user` | 需自备密钥 | 免费 | 10000/天 | ARGO_ZHIHU_ACCESS_SECRET | 域 zhihu_user_data | 知乎个人数据（本人创作内容/收藏/关注；Access Secret 直查本人无需 OAuth，user_data 池 10000/天） |

### dataset（2）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `hf_datasets` | 可直接用 | 免费 | 不限 | — | 域 dataset_search | Hugging Face 数据集搜索（免认证，含 likes/作者/更新时间） |
| `kaggle` | 可直接用 | 免费 | 不限 | — | 域 dataset_search | Kaggle 数据集搜索（免认证，含许可证/大小/版本/URL 结构化元数据） |

### verification（2）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `factcheck_org` | 可直接用 | 免费 | 不限 | — | 域 claim_check | FactCheck.org（美国事实核查：声明级真伪判定，摘要密度仅次于卫报） |
| `full_fact` | 可直接用 | 免费 | 不限 | — | 域 claim_check | Full Fact（英国事实核查：与 FactCheck.org 分属英美两法域口径） |

### 归档 / 历史（2）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `archive_org` | 可直接用 | 免费 | 不限 | — | 域 web_archive、语义画像命中 | Internet Archive 高级搜索（免认证） |
| `wayback_cdx` | 可直接用 | 免费 | 不限 | — | 域 web_archive、语义画像命中 | Wayback Machine CDX 历史快照检索（web.archive.org 免认证） |

### ai_labs（1）

| 引擎 | 状态 | 费用 | 频率上限 | 需自备密钥 | 什么时候用到 | 说明 |
|---|---|---|---|---|---|---|
| `ai_labs` | 显式专用 | 免费 | 不限 | — | 显式调用；命中确定性模式可自动带入 | AI 实验室与研究者一手博客聚合（OpenAI/DeepMind/Apple ML/HF 官方公告与研究原文，免 key） |

## 六、分发域清单（自动生成）

共 101 个业务域；命中即按域内的组合取源（多意图时按配置顺序取，窄意图域排在宽泛域之前）。自己看某个域为什么选这些源，看 `config.yaml` 的 `domains` 段。

| 域 | 主源 | 组合 |
|---|---|---|
| `redskill_search` | `redskill` | `redskill`、`anysearch` |
| `skill_search` | `skillsmp` | `skillsmp`、`clawhub`、`explainx`、`skills_sh`、`anysearch` |
| `dsh_plugin_search` | `dshopen` | `dshopen`、`deepseek1024`、`dsh_hub`、`anysearch` |
| `wechat_search` | `wechat_sogou` | `wechat_sogou`、`wechat_mp`、`yuanbao`、`sogou_weixin_browser`、`anysearch` |
| `hackernews_search` | `hackernews` | `hackernews`、`lobsters`、`anysearch` |
| `stackoverflow_search` | `stackoverflow` | `stackoverflow`、`stackexchange`、`anysearch` |
| `scholar_search` | `google_scholar` | `google_scholar`、`arxiv` |
| `v2ex_search` | `v2ex` | `v2ex`、`anysearch` |
| `ths_hot_search` | `ths_hot` | `ths_hot`、`anysearch` |
| `cls_telegraph_search` | `cls_telegraph` | `cls_telegraph`、`jin10` |
| `em_news_search` | `em_global_news` | `em_global_news`、`cls_telegraph` |
| `fund_query` | `eastmoney` | `eastmoney`、`anysearch` |
| `sec_filings` | `sec_edgar` | `sec_edgar`、`anysearch` |
| `hk_filings` | `hkex` | `hkex`、`anysearch` |
| `futures_market` | `shfe` | `shfe`、`anysearch` |
| `us_fundamentals` | `sec_companyfacts` | `sec_companyfacts`、`anysearch` |
| `us_stock` | `finviz` | `finviz`、`exa`、`yahoo_finance`、`seeking_alpha`、`anysearch`、`eastmoney`、`tencent_kline` |
| `stock_query` | `sina_quote` | `sina_quote`、`eastmoney`、`em_flow`、`tencent_quote`、`anysearch` |
| `fx_query` | `fx_rate` | `fx_rate`、`cfets`、`eastmoney`、`frankfurter`、`anysearch` |
| `macro_data` | `fred` | `fred`、`worldbank`、`nbs_stats`、`eurostat`、`fx_rate`、`frankfurter`、`anysearch` |
| `chem_search` | `pubchem` | `pubchem`、`openalex`、`chembl` |
| `species_search` | `gbif` | `gbif`、`iplant`、`wikipedia`、`obis`、`worms` |
| `rfc_search` | `rfc_editor` | `rfc_editor`、`anysearch` |
| `protein_search` | `uniprot` | `uniprot`、`rcsb_pdb` |
| `us_legal` | `courtlistener` | `courtlistener`、`federal_register`、`anysearch` |
| `earth_science` | `usgs` | `usgs`、`gdacs`、`anysearch`、`nasa_cmr`、`nasa_images` |
| `security_search` | `nvd` | `nvd`、`anysearch`、`crt_sh`、`cisa_alerts` |
| `lifecycle_search` | `endoflife` | `endoflife`、`anysearch` |
| `package_intel` | `deps_dev` | `deps_dev`、`repology`、`anysearch` |
| `trade_stats` | `un_comtrade` | `un_comtrade`、`anysearch` |
| `astro_space` | `noaa_swpc` | `noaa_swpc`、`satnogs`、`tle_mirror`、`nasa_images`、`wikipedia` |
| `energy_grid` | `energy_charts` | `energy_charts`、`carbon_intensity`、`anysearch`、`electricity_maps` |
| `transport_rt` | `gbfs_nyc` | `gbfs_nyc`、`train`、`anysearch`、`opensky` |
| `vehicle_data` | `nhtsa_vpic` | `nhtsa_vpic`、`anysearch`、`nhtsa_recalls` |
| `japan_law` | `egov_law` | `egov_law`、`anysearch` |
| `kor_law` | `kor_law` | `kor_law`、`anysearch` |
| `soil_agri` | `usda` | `usda`、`openfoodfacts`、`anysearch` |
| `standards` | `std_samr` | `std_samr`、`openstd` |
| `law_text` | `flk_law` | `flk_law`、`anysearch`、`gov_regulations`、`wenshu`、`eu_opendata`、`fr_opendata`、`gov_policy` |
| `art_museum` | `met_museum` | `met_museum`、`wikipedia`、`artic`、`cleveland`、`vam` |
| `dataset_search` | `datacite` | `datacite`、`zenodo`、`kaggle`、`hf_datasets`、`anysearch` |
| `financial_news` | `em_miaoxiang` | `em_miaoxiang`、`cninfo`、`wallstreetcn`、`byted`、`eastmoney`、`anysearch` |
| `aviation_weather` | `—` | `aviation_weather` |
| `air_quality` | `open_meteo_aq` | `open_meteo_aq` |
| `weather_query` | `qweather` | `qweather`、`byted`、`weather_cn`、`weather`、`open_meteo` |
| `modal_card` | `bocha_ai` | `bocha_ai`、`bocha`、`train` |
| `jin10_flash` | `jin10` | `jin10`、`cls_telegraph` |
| `zhihu_hot_list` | `zhihu_hot` | `zhihu_hot`、`zhihu` |
| `hot_trending` | `baidu_hot` | `baidu_hot`、`toutiao_hot`、`bilibili_hot`、`weibo_hot`、`douyin_hot`、`zhihu_hot_app`、`ths_hot`、`zhihu_hot` |
| `patent_search` | `google_patents` | `google_patents`、`semantic_scholar`、`local_arxiv` |
| `crypto_search` | `coingecko` | `coingecko`、`defillama`、`anysearch` |
| `package_search` | `pypi` | `pypi`、`npm`、`crates`、`maven`、`nuget`、`docker_hub`、`github` |
| `web_docs` | `mdn` | `mdn`、`stackoverflow` |
| `ml_models` | `huggingface` | `huggingface`、`github` |
| `ai_model` | `models_dev` | `models_dev`、`anysearch`、`huggingface` |
| `cn_tech_community` | `juejin` | `juejin`、`v2ex`、`sspai`、`csdn`、`devto` |
| `legal` | `anysearch` | `anysearch`、`byted`、`flk_law`、`gov_regulations`、`wenshu` |
| `wenshu_query` | `wenshu` | `wenshu`、`anysearch` |
| `outbreak_health` | `who_don` | `who_don`、`who_gho`、`anysearch` |
| `medical` | `clinicaltrials` | `clinicaltrials`、`anysearch`、`openfda`、`local_pubmed`、`wikipedia`、`who_don`、`who_gho` |
| `game_search` | `steam` | `steam`、`anysearch` |
| `prediction_market` | `polymarket` | `polymarket`、`anysearch` |
| `web_archive` | `archive_org` | `archive_org`、`wayback_cdx`、`wikipedia` |
| `cn_encyclopedia` | `baidu_baike` | `baidu_baike`、`zh_wikipedia`、`wikidata` |
| `dictionary_search` | `free_dictionary` | `free_dictionary`、`wikipedia`、`zdic`、`tatoeba` |
| `anime_encyclopedia` | `moegirl` | `moegirl`、`bangumi`、`zh_wikipedia`、`anilist` |
| `book_search` | `weread` | `weread`、`douban_book`、`open_library`、`gutenberg`、`anysearch`、`k10plus`、`dnb`、`ndl` |
| `film_search` | `imdb` | `imdb`、`douban_movie`、`itunes`、`wikipedia`、`wikidata`、`tvmaze`、`local_imdb` |
| `sports_search` | `thesportsdb` | `thesportsdb`、`jolpica`、`anysearch`、`openf1`、`openligadb`、`wikipedia`、`wikidata`、`zh_wikipedia` |
| `geo_places` | `local_openstreetmap` | `local_openstreetmap`、`wikipedia`、`wikidata`、`zh_wikipedia` |
| `org_entity` | `wikidata` | `wikidata`、`wikipedia`、`baidu_baike`、`zh_wikipedia`、`ror`、`gleif` |
| `media_search` | `itunes` | `itunes`、`musicbrainz`、`netease_music`、`deezer`、`listenbrainz`、`qq_music` |
| `image_search` | `openverse` | `openverse`、`wikimedia_commons`、`ddgs_images`、`wallhaven`、`anysearch` |
| `entity_search` | `wikidata` | `baidu_baike`、`wikidata`、`wikipedia`、`zh_wikipedia`、`dbpedia` |
| `zhihu_user_data` | `zhihu_user` | `zhihu_user` |
| `zhihu_content` | `zhihu` | `zhihu`、`zhihu_global`、`anysearch` |
| `citation_graph` | `opencitations` | `opencitations` |
| `academic` | `arxiv` | `arxiv`、`openreview`、`biorxiv`、`openalex`、`hf_papers`、`local_pubmed`、`cnii`、`core`、`crossref`、`europepmc`、`dblp`、`semantic_scholar`、`doaj`、`figshare`、`hal`、`openaire` |
| `tech_deep` | `openalex` | `openalex`、`arxiv`、`semantic_scholar`、`github` |
| `shopping` | `yuanbao` | `yuanbao`、`bocha`、`zhihu`、`anysearch` |
| `semantic_discovery` | `exa` | `exa`、`mwmbl`、`mojeek`、`anysearch`、`lieu`、`marginalia`、`searchmysite`、`wiby`、`uapi`、`parallel_free`、`tavily`、`firecrawl` |
| `code_search` | `github` | `github`、`anysearch`、`grep_app`、`mdn`、`huggingface` |
| `meme_slang` | `itotii` | `itotii`、`urban_dictionary`、`know_your_meme`、`anysearch` |
| `fact_check` | `wikipedia` | `wikipedia`、`anysearch`、`uapi`、`tavily`、`octen`、`byted` |
| `global_event` | `google_news` | `google_news`、`em_global_news`、`cls_telegraph` |
| `intl_news_flash` | `guardian_rss` | `guardian_rss`、`france24`、`dw_news` |
| `world_news` | `anysearch` | `anysearch`、`yna`、`tass`、`aljazeera`、`elpais`、`folha`、`lefigaro`、`faz`、`nhk`、`matichon`、`vnpress`、`antara`、`hurriyet`、`ynet`、`ct24`、`seltz` |
| `claim_check` | `factcheck_org` | `factcheck_org`、`full_fact`、`anysearch` |
| `news_realtime` | `byted` | `byted`、`zhihu_global`、`people_daily`、`google_news`、`octen`、`you`、`realtime_index` |
| `chinese_tech_deep` | `byted` | `byted`、`octen`、`juejin`、`cn_ai_news`、`parallel` |
| `english_tech` | `octen` | `octen`、`anysearch`、`keenable`、`exa`、`eng_blogs` |
| `company_search` | `opencorporates` | `yuanbao`、`gleif`、`opencorporates`、`cninfo`、`baidu_baike` |
| `video` | `youtube` | `youtube`、`bilibili`、`parallel_free`、`anysearch` |
| `chinese_general` | `bocha` | `bocha`、`yuanbao`、`byted`、`octen`、`anysearch`、`zhihu_global`、`wechat_sogou`、`local_search`、`so`、`shenma`、`metaso` |
| `local_chinese` | `local_search` | `local_search`、`bocha` |
| `local_news` | `local_search` | `local_search`、`byted` |
| `local_code` | `local_search` | `local_search`、`github`、`anysearch` |
| `local_academic` | `local_search` | `local_search`、`arxiv`、`semantic_scholar` |
| `local_reference` | `local_search` | `local_search`、`wikipedia`、`wikisource` |
| `local_general` | `local_search` | `local_search`、`anysearch` |
| `social` | `zhihu` | `zhihu`、`hackernews`、`bilibili`、`v2ex`、`twitter`、`fxtwitter`、`x_nitter`、`reddit`、`xiaohongshu`、`weibo`、`hatena_bookmark`、`qiita` |

## 七、怎么自己查当前状态

```bash
argo search --list-engines --detail | python3 -m json.tool | less   # 全部 328 个源的详情
argo search --list-engines --detail --routable-only              # 只看现在能用的
python3 scripts/matrix_search_eval.py --offline                   # 可达性门：有没有死源
python3 scripts/engine_validate.py --engine <名> --stage all       # 单个源的健康+质量双阶段体检
```

