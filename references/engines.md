# Argo 路由速查与选源经验

> **跨层能力矩阵（`--as-of`、图片输入、`input_kinds`、停用原因）在 `docs/ENGINE_CAPABILITIES.md`**（由
> `scripts/gen_capability_matrix.py` 从声明生成，有检查防漂移）。
>
> **全量引擎清单、费用、密钥、状态、域组合在 `docs/ENGINE_CATALOG.md`**（由
> `scripts/gen_engine_catalog.py` 从声明生成，有检查防漂移）——本页不重复清单，
> 只放「清单生成不出来」的东西：语义分工与选源判断。
>
> 声明来源：`engines/specs/*.yaml`（每引擎一文件，唯一声明源；2026-11-09 迁移后
> `config.yaml` 不再放引擎声明，其 `engines: {}` 仅为兼容保留空键；运行时另有用户外置
> spec 目录与 `config.local.yaml` 两层覆盖，见 `references/operations.md` 工程纪律）。
> 本机此刻哪些源就绪：`argo search --list-engines --detail`。

## 一、选源第一原则：先看语义，再看名字

同一个「搜索」在不同意图下要的不是同一批源。选错源的典型症状是**结果同质化**
（十条来自同一家）或**答非所问**（要数据集却给论文）。

### 知乎四源（同一密钥，四种语义）

| 源 | 搜的是 | 什么时候用 |
|---|---|---|
| `zhihu` | 知乎站内 UGC | 观点 / 经验 / 评测（「怎么看待」「如何评价」「哪个好」） |
| `zhihu_global` | 全网索引（中文为主） | 中文时事、泛资讯；支持 `site:域名` / `host:域名` 限定；英文召回弱 |
| `zhihu_user` | 本人创作 / 收藏 / 关注 | 「我的回答」「我的收藏」「我关注的人」——个人运营与素材回溯，不是内容搜索 |
| `zhihu_hot` | 官方热榜快照 | 只看热榜时（100/天） |

### 内容类型先分清（2026-09-12 拆开的三组）

- **论文 ≠ 数据集**：`academic` 域（arXiv / OpenAlex / Crossref / EuropePMC / DBLP /
  Semantic Scholar）管论文；`dataset_search` 域（DataCite / Zenodo）管数据集、开放数据。
  一句话里出现「数据集 / 开放数据 / dataset」才走后者。
- **行情 ≠ 申报原文**：`us_stock` / `stock_query` 管报价与资金流；`sec_filings` 域
  （SEC EDGAR）管 10-K / 10-Q / 8-K / 招股书这类申报文件原文。
- **推文关键词 ≠ 单条推文**：`fxtwitter`（在 `social` 域内）做 X 关键词搜索；
  单条推文按 URL 取正文走 `twitter_syndication` 通道（见下「URL 类查询」）。

## 二、URL 类查询：不是搜索，是交接

输入是 URL 时，搜索层不会硬搜——`classify_input_kind` 判为 `known-url` 后返回
`handoff_required`，并给建议工具：

- 普通网页 → `argo_fetch`（PDF 用它的 `mode=pdf`）；
- **单条推文 URL → 提示 `argo_search(engine=twitter_syndication)`**（免登录、零密钥）。

想强行当关键词搜（用 URL 找相关讨论），加 `--input-kind url-seed`。

## 三、通用兜底的层次（两份名单，各司其职）

通用路径实际读配置池 `config.yaml` 的 `general_fallback.engines`
（`scripts/general_pool.py:configured_general_pool`），只声明入池资格、顺序不是优先级
（优先级由 `scripts/source_selection.py` 按先验与自适应分排序）：
`yuanbao`、`tavily_free`、`keenable`、`keenable_free`、`parallel_free`、`firecrawl`、`contextdev`、`anysearch`、`uapi`、
`local_bing`、`octen`、`deepseek_search`（付费候选，预算内才进池；
`local_baidu` 与 `wikipedia` 故意排除，理由见 `config.yaml` 注释）。
配置缺失或为空时才回退到代码常量 `engine_policy.GENERAL_FREE_FALLBACK`
（`octen`、`anysearch`、`local_bing`、`uapi`、`firecrawl`、`keenable_free`、`tavily_free`、
`contextdev`、`parallel_free`、`wikipedia`），常量另被 recovery L3 使用——
两份名单不要互抄，改池子改 `config.yaml`，改常量改 `engine_policy.py`。
`firecrawl` 排在自由额度型源（1000 credits/月）**末位**，日常 fast/auto 的 combo 预算
（2 / 3 个）够不到它，只在 deep / research 无截断时参战，共享免费层不会被烧穿。
`parallel_free`（2026-09-14 收录）同为末位补位：官方免费 MCP 端点
（search.parallel.ai，无账号无 key），与按量计费的 `parallel`（REST + key）分立——
key 缺失/额度耗尽/REST 失败时由它接住，自带 excerpts 长摘录省一次 fetch。
`duckduckgo` 2026-09-07 移出保底链（实测 45% 错误率 + 11 秒 0 条）；2026-09-26 两引擎（Instant Answer API + local_duckduckgo）随本机可达性门下线：出口对本域 TLS 层阻断，html/api 子域全灭，curl_cffi 三种指纹亦无法穿透，同类项目（ddgs 等）同样处于与该封锁的军备竞赛中，无客户端解法。

## 四、本地零成本引擎（`local_search` 聚合，28 个子引擎声明，28 个默认启用）

`local_bing` / `local_baidu` / `local_sogou` /
`local_github` / `local_gitlab` /


本地 SERP 直连引擎的可达性判决（2026-09-26 实测口径）：`local_bing`（稳定）/`local_baidu`（BAIDUID={UUID} 随机身份 + 2s 间隔 + chrome131/safari184 TLS 指纹仿冒 + /link 跳转链解析后可用）/`local_sogou`（跳转链解析后可用）；google（JS 壳）/startpage（Blocked）/mojeek（Captcha）/yandex（SmartCaptcha）四源为 IP 级反爬墙，curl_cffi 三种指纹均无法穿透，已下线——yandex 需求由 local-search 子技能的 ddgs cli 后端承接（实测可用）。
`local_npm` / `local_stackoverflow` / `local_arxiv` / `local_pubmed` /
`local_semantic_scholar` / `local_crossref` / `local_wikipedia` / `local_wikiquote` /
`local_wiktionary` / `local_openstreetmap` / `local_bing_news` /
`local_google_news` / `local_search`（聚合入口）。

`--local-first` 强制本地聚合优先；fast / budget 模式自动前置 `local_search`。
零密钥、零额度，语言相关的查询由它兜（`setlang` 按查询语言下推）。

## 五、选源反模式（都是踩过的坑）

1. **窄意图域必须排在宽泛域之前**：多意图查询按 `config.yaml` 域的顺序取主域。
   写新域时先看有没有更宽泛的域会先命中（`english_tech` / `chinese_general` 最容易抢）。
2. **抢词要收窄**：`dataset_search` 不写裸 `DOI`（论文也用 DOI），`sec_filings` 不写裸
   `财报`（那是 `financial_news` 的）。触发词只留能区分意图的那几个。
3. **引擎有「能力标签」才有话题信号**：`coverage` 写在 spec 里（不是注册表文档里）——
   互补回填要求主引擎带 coverage 才工作。
4. **付费档不进自动路由**：`paid` 档只有显式 `--engine` 才会用到；
   `low` / `api` 档有若干在自动路径上（见 catalog 的表），想完全避开用 `--mode budget`
   或显式指定免费源。`deepseek_search` 是默认开的 paid 引擎（需 `DEEPSEEK_API_KEY`，
   无 key 时路由自动跳过）：按次计费且只对成功请求收费，显式 `--engine` 调用；
   结果逐条带 authority 权威分级（0-4，≥3 极权威）与发布时间，是通用源里少见的
   全字段日期户——配 `--since` / `--until` 时间窗真正可滤（另两家通用源无日期字段，
   滤不了）。按场景选引擎的口径见 SKILL.md。
5. **别用「关键词」调抽取型引擎**：`twitter_syndication` 没有搜索端点，
   关键词查询诚实返回空——这是设计，不是故障。

## 六、常用调用

```bash
# 通用
python3 scripts/search.py "查询词" --json
python3 scripts/search.py "查询词" --engine anysearch          # 指定引擎
python3 scripts/search.py "查询词" --engine zhihu              # 知乎站内
python3 scripts/search.py "美联储 降息" --engine deepseek_search  # 官方 DeepSeek 文本搜索（需 key；操作符/长摘要/正文直达）
python3 scripts/search.py "DeepSeek V4 海报" --engine deepseek_image  # 官方 DeepSeek 以文搜图（需 key）
python3 scripts/search.py "https://example.com/a.png 同风格" --engine deepseek_visual  # 官方 DeepSeek 以图搜图（需 key，支持本地图与 region）
python3 scripts/search.py "from:xai Grok" --engine grok_x --json  # X 帖子（付费）
python3 scripts/search.py "Python documentation" --engine grok_web --json  # 网页（付费）
python3 scripts/search.py "阿里 财报 研报" --engine eastmoney
python3 scripts/search.py "苹果 10-K" --json                   # 自动进 sec_filings 域
python3 scripts/search.py "climate dataset" --json              # 自动进 dataset_search 域

# 抽取 / 抓取
python3 scripts/search.py "https://x.com/user/status/1585841080431321088" \
    --engine twitter_syndication --json                        # 单条推文（免登录）
python3 scripts/fetch_v3.py "https://example.com"               # 单页正文（四级降级）
python3 scripts/batch_probe.py "url1" "url2" --probe            # 批量预检

# 深度研究 / 证据
python3 scripts/research.py "问题" --json
python3 scripts/search.py "查询词" --verify 3                   # 核验 top-3 正文

# 小红书技能榜（redskill，本地缓存免认证）
python3 scripts/redskill/redskill_engine.py rank use -n 10      # use|new|today|author
```

### Grok 搜索

在 `argo_search` 中单独指定 `engine=grok_x` 或 `engine=grok_web`。两者都不参与自动选路，不合并本地结果；`ARGO_PAID_SEARCH=off` 时不调用。默认使用 `XAI_API_KEY`，地址、模型和独立凭据见[开关总表](switches.md#行为调参58)。DSH 可在「引擎 → Grok 搜索」保存设置，再在「密钥」页保存对应凭据。

有 Grok（grok.com）会员时，可以不动 API key，直接复用会员登录态：`argo grok login` 跑一次 OAuth 授权，令牌落在 argo 配置目录的 `grok-auth.json`（0600），`grok_web` / `grok_x` 在缺 `XAI_API_KEY` 时自动回落到它，并在过期前 120 秒刷新。`argo grok status`（只读，不联网）、`argo grok logout`（删除本地令牌）。令牌文件位置可用 `ARGO_GROK_AUTH_FILE` 覆盖。走登录态时不再按 `$5/1k` 美元计费，消耗的是会员搜索额度；`ARGO_PAID_SEARCH=off` 同样生效。

- `grok_x` 也支持 `domain=social`。指定作者或时间窗时，无法从帖子链接核对约束的结果会被过滤。
- `grok_web` 可指定最多 5 个允许或排除的域名，二者不能同时传；不支持 `since` / `until`。
- 有定位的引用附生成摘要，不是原文。仅访问过的链接标为检索线索；没有实际搜索记录时报错。
- 每次请求可能执行多次工具调用。实际费用取决于模型和检索用量，返回的 `grok_usage` 只列服务端提供的计数。可分别配置月度请求上限；对这两个源设置金额预算会阻止调用，因为无法按固定单价预扣。

## 七、招聘聚合（`argo job`，独立于搜索；`argo search` 招聘意图自动复用）

`argo search` 识别到招聘查询（或显式 `--intent job`）时自动走 `job_bridge` → 本管线：
输出与普通搜索同一份契约（`engine=job`、`domain=job`、`outcome`/`truncated`、`funnel`、`limitations`，`intent_resolution` 标 `auto_routed`），
结果附 `source`/`published_at`/`fields`/`hit_level`/`official_confirmed`，并复用 SearchCache（30 分钟）；
`argo search` 的 `-n` 截断总条数，`argo job` 与 MCP `domain=job` 仍返回全量。显式 `--engine`/`--domain`/`--video` 等不自动抢路由。

免 key 后端：`remotive` / `himalayas` / `jobicy` / `arbeitnow` / `greenhouse` / `ashby`；
免 key 通用搜索后端（按平台白名单逐个 site: 下推 + 后置过滤）：`keenable_free` / `firecrawl`；
免 key 直连源：`workable`（公开搜索 API，带 query）/ `jobspresso`（RSS）/ `wellfound`（页面 __NEXT_DATA__）/ `chinajob`（中国公共招聘网，官方）；
SEO 聚合页 / 公司页 / 城市站首页按 `_JOB_NOISE_URL_RE` 剔除，计入 `dropped_noise`。
海外查询：地区词经 `data/city_aliases.json` 展开英文别名（伦敦→London、东京→Tokyo）；白名单未命中时按 `_norm_overseas` 放行「招聘语义 URL 且非社交/UGC/博客」的本地招聘站。
国家级免密钥直连按城市启用：英国 NHS、瑞典 JobTech、挪威 NAV、瑞士 job-room、新加坡 MyCareersFuture、EURES（德法荷等已收录国家；不与挪威、瑞士、瑞典、英国重复启用）。
平台白名单：BOSS / 猎聘 / 智联 / 前程无忧 / 597 / 今日招聘 + 卓博 / 鱼泡 / 中华英才 /
智通 / 58 / 国聘 / 24365 / 91job / yingjiesheng / JobsDB / JobStreet / 苏州人社局。

```bash
python3 scripts/job.py "岗位 城市" --engine free -n 5 \
  --platforms zhipin,liepin,zhaopin,51job,597,jrzp --loose --json --fetch 5 --watch
```

`--watch` 增量监控，快照存 `data/jobs/`；`--engine free` 只走免 key 后端。
