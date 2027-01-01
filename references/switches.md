# Argo 功能开关总表（`ARGO_*`）

> 从 `references/usage.md` 拆出以降低 Agent 查命令文档时的上下文 Token 开销；与源码保持双向门禁对拍（见 `tests/test_usage_doc_gates.py`、`tests/test_switch_defaults_gate.py`）。

## 功能开关总表（`ARGO_*`，唯一事实=源码扫描）

> 208 个开关按六类 MECE。原则：调试/运行配置不进模型上下文（MCP schema 不暴露）；
> 本表由门禁与源码双向锁定——文档里的开关必须代码实存，代码新增开关必须入表。
> 源码口径含三处：`scripts/` 与 `bin/argo(.js)` 的字面量、`backends/env_passthrough.txt`
> 派生的引擎密钥名单、`sub-skills/*/scripts/*.py` 的字面量（后两处 2026-12-06 补齐，
> 此前只扫 scripts/，引擎声明与子技能里的开关从不进表，漂移无人拦截）。

### 能力开关（64）

| 变量 | 作用 | 默认/备注 |
|------|------|----------|
| `ARGO_ADMISSION_DIR` | 引擎准入状态与探针熔断记录存储目录 | 默认跟随平台状态目录；测试或多实例隔离时覆盖 |
| `ARGO_ALLOW_PRIVATE_URLS` | SSRF 安全防护放行开关（私有/内网 IP 请求） | 默认 0（阻止私有地址）；=1 放行（用于本地网关与抓取对拍测试） |
| `ARGO_ALLOW_RECOMPUTE` | research 深度研究可复算脚本执行受限授权 | 默认 0（拒绝执行子进程）；=1 允许调度器调用执行器 |
| `ARGO_CONFIG_CACHE` | 配置解析与合并结果的文件缓存 | 默认开；=0/false/no/off 关闭并回退实时解析 |
| `ARGO_CONFIG_STAMP_TTL_S` | 配置时间戳与签名缓存的有效期（秒） | 默认 1s；设 0 即关闭记忆、每次即时扫描 |
| `ARGO_CONTACT_EMAIL` | Crossref/OpenAlex 礼貌池联系方式（运行时注入 mailto 查询参数，真源 engines_http.contact_email） | 可选；未配置则 mailto 参数整体不发送，礼貌池降级为普通池（发保留域假邮箱会被官方降权，故诚实缺省） |
| `ARGO_CONTENT_RISK_GATE` | 内容风险安全门禁（高风险正文隔离清洗替换） | 默认开；=0 放行高风险内容（应急排障用） |
| `ARGO_CONTENT_RISK_THRESHOLD` | 内容风险判定阈值（risk_score ≥ 此值即隔离清洗） | 默认 0.5 |
| `ARGO_CROSS_DOMAIN_HOMOGENEITY` | 跨域内容同质惩罚（异域搬运同一内容降权） | 默认开；=0 关闭 |
| `ARGO_DOMAIN_CONCENTRATION` | 域级聚合惩罚（同域结果占比过半时降权） | 默认开；=0 关闭 |
| `ARGO_DISABLE_ENGINES` | 临时强行禁用的引擎名单（逗号分隔） | 覆盖 config.yaml 的启用状态 |
| `ARGO_ENABLE_ENGINES` | 临时强行启用的引擎名单（逗号分隔） | 覆盖 config.yaml 的禁用状态 |
| `ARGO_EFFECT_PRESET` | 代数沙箱策略预设（read-only / staged / workspace） | 默认 staged（与既有行为逐位一致）；未知预设 fail-closed 拒绝 |
| `ARGO_EFFECT_ALLOW` | 追加允许的效果层（逗号分隔：pure,read-net,paid,write-local,world） | 默认空；未知效果 fail-closed 拒绝 |
| `ARGO_EFFECT_DENY` | 显式拒绝的效果层（逗号分隔） | 默认空；优先级高于 ARGO_EFFECT_ALLOW |
| `ARGO_ENGINE_HTTP_CLIENT` | HttpClient 渐进增强层（UA 轮换/自适应节流/重试） | 默认开；=0 回退 urllib 保底 |
| `ARGO_ENV_FILE` | 单一配置真源文件的绝对路径 | 默认读取 ~/.config/argo/env；指定时只读此文件不做合并 |
| `ARGO_USER_ENGINES_DIR` | 用户级自定义外置引擎目录的绝对路径 | 默认读取 ~/.config/argo/engines（Windows 为 %APPDATA%\argo\engines），优先级高于仓库 engines/specs/ |
| `ARGO_FULLTEXT` | 网页抓取全文持久化存档开关 | 随 CLI --full 默认开启；=0 关闭存档 |
| `ARGO_HTTP_POOL` | HTTP keep-alive 连接池 | 默认开，同主机复用 TCP+TLS；=0 每次新建连接（对拍/应急用） |
| `ARGO_IDENTITY_MEMORY` | 移动端身份/车道记忆（统一落盘到 fetch-lane-memory，默认开） | 默认开；=0 关闭（不再记忆/命中移动端身份） |
| `ARGO_PATTERN_SEEDS` | 显式专用源的确定性模式种子（DOI→doi、App Store→appstore、数学→zbmath、AI 实验室→ai_labs、社科→ncpssd、知乎→zhihu_questions/kb） | 默认开；=0 关闭模式种子（explicit_only 仍仅显式 `--engine`） |
| `ARGO_AUTO_VERIFY` | 高后果域自动核验（fetch_required 且非 fast/budget 时自动 `--verify 2`） | 默认开；=0 关闭；墙钟仍受 `ARGO_VERIFY_BUDGET_S` 约束 |
| `ARGO_ACADEMIC_PROFILE` | 学术画像层（venue 分级／引用速度／paper_type／难度／版本合并／dossier 专题包与缺口；见 `scripts/academic_profile.py`） | 默认开；=0 关闭并回退原行为 |
| `ARGO_RAW_BUDGET_S` | 正文直达（`--raw-content`／学术标题类默认）全局墙钟预算（秒） | 默认 8：到点未回的条目标 `fetch_failed`；单条另有 2.5s 墙钟硬顶 |
| `ARGO_WIDE_CITE_BIND` | 广泛研究引用句绑定门禁（全预设默认开启；只降结论上限，显式 `--cite-bind` 才非零退出） | 默认 auto（全预设自动）；=0 关闭，=1 强制开启 |
| `ARGO_WIDE_RELEVANCE_MIN` | 广泛研究来源相关性阈值（BM25F 归一化分，低于即标 off_topic） | 默认 0.35 |
| `ARGO_WIDE_HOMOGENEITY_MAX` | 广泛研究轨道同质化阈值（轨道间来源平均 Jaccard，达到即差异化重跑） | 默认 0.60 |
| `ARGO_CLIFFORD_INTERACTION` | CliffordNet 几何代数多轨交互引擎 v2（稀疏移位几何积 $D_s/W_s$、口径级张力与消解闭环、GGR 信息密度锚点；见 `scripts/clifford_interaction.py`） | 默认开（1）；=0 回退旧逻辑（供 A/B 对拍） |
| `ARGO_CLIFFORD_COHERENCE_MAX` | Clifford 内积语义同质化均值阈值（另结合公共锚点信息重叠判定，互斥时间窗豁免） | 默认 0.68 |
| `ARGO_CLIFFORD_TEAM` | 角色化子智能体研究团队（6 种职能角色分工、专属 worker 指令与上游交接注入） | 默认开（1）；=0 退回无角色分工的旧派发 |
| `ARGO_RESEARCH_AUTO_HOP` | 深度研究自动桥接跳（常规档、无工作包且首轮稀疏/有失败子查询时执行 1 轮） | 默认开；=0 关闭；fast/budget 档不启用 |
| `ARGO_RESEARCH_CORPUS` | 深度研究离线语料目录（设置后检索走 corpus_search，不调 super_search；评测/离线复现用） | 默认空（走真实检索）；指向含 task.json 的语料目录时启用 |
| `ARGO_IMAGE_DB` | 本地图片索引数据库路径 | 默认 ~/.cache/unified-search/argo-image/index.db，指纹矩阵 fp.npy 同目录 |
| `ARGO_LOCAL_IMAGE` | 本地图片检索能力（local-image 子命令） | 具备 macOS+swiftc+numpy 时自动启用；=0 强制关闭，=1 强制开启 |
| `ARGO_LOCAL_RERANK` | 本地五维重排算子（相关性/权威度/时效/完整性/多样性） | 默认开；=0 关闭 |
| `ARGO_RANK_V2` | `argo-rank` v2 主链路（四档意图预设、口径加权交错与通稿独立性闭环） | 默认开；=0 回退静态权重与拼接 |
| `ARGO_SYNDICATION_FOLD` | 通稿转载结果折叠（同簇保留最高分主条，其余折叠为 `syndicated_count` / `also_seen_on` 省 Token） | 默认开；=0 关闭 |
| `ARGO_MAX_REDIRECTS` | 抓取与请求的最大重定向跳数 | 默认 5（合法范围 1-20，越界回落默认） |
| `ARGO_MCPJOBS_DIR` | mcp-jobs 招聘工具与环境安装根目录 | 默认随平台缓存根 argo-mcpjobs |
| `ARGO_MINHASH_DEDUPE` | 基于 MinHash 的近重复结果去重 | 默认开；=0 关闭 |
| `ARGO_MOBILE_FIRST_HOSTS` | 移动端优先请求 Host 白名单（逗号分隔） | 命中站点优先使用移动端 UA 与降级链 |
| `ARGO_MULTI_QUERY` | 多查询变体扩展召回 | 默认开；=0 一键回滚/用于 A-B 对拍测试 |
| `ARGO_NO_AUTORELOAD` | 关闭环境配置文件（~/.config/argo/env）热重载感知 | 默认开；=1 关闭 |
| `ARGO_NO_CACHE` | 测试模式跳过结果缓存读取 | 默认关，等价 --no-cache；仅改动调试需要实时结果时开启 |
| `ARGO_NO_PREWARM` | MCP warm 线程里的 anysearch 预连接 | 默认开（把 TLS 握手藏进初始化空档）；=1 跳过预连 |
| `ARGO_PIXIV_ALLOW_R18` | pixiv 引擎放行 R-18 作品（含下游预览图） | 默认关=只回全年龄档；=true 时每次都按原样返回 |
| `ARGO_PROXY` | 全局代理配置（支持 http://、socks5://） | 传 "direct" 表示强制直连 |
| `ARGO_PYTHON` | Argo 执行器与子进程使用的 Python 解释器路径覆盖 | 默认自动寻找系统高版本 python3.x |
| `ARGO_REDSKILL_CACHE` | 小红书 Redskill 搜索引擎本地缓存路径覆盖 | 默认跟随系统状态目录 |
| `ARGO_RESPECT_ROBOTS` | 抓取遵守目标站点 robots.txt 协议 | 默认遵守；=0 强制忽略 |
| `ARGO_ROUTE_CACHE` | 智能路由决策跨进程缓存 | 默认开；测试环境默认关，=0 强制关闭 |
| `ARGO_RRF_WEIGHTED` | RRF 加权融合算法 | 默认开；`=0` 逃生回退等权融合 |
| `ARGO_SEMANTIC_EVIDENCE` | 可选语义证据层（Gemini Decision 1 / TypeSafe JEV / SubQ Snap） | 默认 auto（配置任一通道 key 自动启用，无 key 跳过）；=0 强制关，=1 强制开 |
| `ARGO_SERP_GUARD` | SERP 垃圾与壳链结果守卫（过滤无效跳转与空壳） | 默认开；=0 关闭 |
| `ARGO_USAGE_LOG` | 本地使用日志流（JSONL，stats 统计数据源） | 默认开；=0 整体关闭 |
| `ARGO_USAGE_LOG_MASK` | 使用日志 query 原文整条哈希掩码（仅留长度与 SHA-256 前 12 位摘要），分析精度归零，只给「连查询词都不能留」的场景 | 默认关；=1 开启。不开时也已默认过 `secret_guard` 凭据脱敏 + `usage_privacy` 个人信息擦除（邮箱/手机/身份证/订单号/家目录/token 链接） |
| `ARGO_UNPAYWALL_EMAIL` | Unpaywall 学术开放获取 API 的联系人邮箱 | 遵循 polite pool 规范 |
| `ARGO_VIDEO_ASR_CMD` | 视频语音转写兜底命令模板（无字幕时调用） | 默认空，含 {url} 或自动追加 URL；shlex.split 执行 |
| `ARGO_WOLFRAM_APPID` | WolframAlpha 知识计算引擎的 AppID | 缺省则跳过该引擎 |
| `ARGO_XHS_TIMEOUT` | 小红书平台抓取请求超时上限（秒） | 默认 3.0s；慢网调试时可调大 |
| `ARGO_SEEK_CONTENT_RERANK` | local-seek 池内内容重排（按查询词切分后的深行评分） | 默认开；=0 关闭并退回 (路径, 行号) 基准序 |
| `ARGO_SEEK_GRAPH_PAGERANK` | local-seek 图排序（PageRank）加分 | 默认开；=0 关闭 |
| `ARGO_WATCH_REVALIDATE` | watch 快照走条件再验证（ETag/Last-Modified → 304 复用缓存正文，省整页重抓） | 默认开；=0 回退整页重抓（同改动前行为） |

### API 密钥（值放 ~/.config/argo/env）（38）

| 变量 | 作用 | 默认/备注 |
|------|------|----------|
| `ARGO_ANYSEARCH_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_BOCHA_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_BRAVE_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_CONTEXT_DEV_API_KEY` | Context.dev 云端抓取、站点爬取与搜索凭据（裸名 `CONTEXT_DEV_API_KEY` 同样识别） | 可选；缺密钥走免 Key 限流档（单页抓取可用、搜索 web 10 条无 highlights），配置后 1000 credits/月并解锁搜索 highlights 与 crawl/map |
| `ARGO_CRAWL4AI_API_KEY` | Crawl4AI 云渲染凭据（裸名 `CRAWL4AI_API_KEY` 同样识别） | 缺密钥=云渲染层跳过，主链降级本地浏览器 |
| `ARGO_BYTED_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_EASTMONEY_APIKEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_EXA_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_EPOCHAL_API_KEY` | Epochal Live Search 凭据（裸名 `EPOCHAL_API_KEY` 同样识别） | 缺密钥=该源跳过；显式专用，付费按次 |
| `ARGO_FELO_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_FIRECRAWL_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_GEMINI_API_KEY` | Google Gemini Decision 1 key（语义证据层优先通道；官方名 `GEMINI_API_KEY` 同样识别） | 缺密钥=降级至 JEV 或本地启发式 |
| `ARGO_GITHUB_TOKEN` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_JEV_API_KEY` | TypeSafe JEV key（语义证据层 `semantic_evidence`；官方名 `TYPESAFE_API_KEY` 同样识别） | 缺密钥=语义层静默跳过，核验链路照常 |
| `ARGO_METASO_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_SAUCENAO_API_KEY` | SauceNAO 反搜图（saucenao.com 注册，免费档 150 次/日） | 缺密钥=saucenao 引擎跳过或返回「缺 key」错误 |
| `ARGO_SUBQ_API_KEY` | SubQ Snap key（语义证据层 `semantic_evidence` 第三通道；官方名 `SUBQ_API_KEY` 同样识别） | 缺密钥=该通道跳过（降级到声明的下一通道） |
| `ARGO_SERPAPI_API_KEY` | Google Lens 反搜图（serpapi.com 注册，免费档 250 次/月） | 缺密钥=google_lens 引擎跳过或返回「缺 key」错误 |
| `ARGO_OPENCORPORATES_API_TOKEN` | 对应引擎/服务的凭据（OpenCorporates，2026-10 起匿名请求被上游全面拒 401） | 缺密钥=该源跳过或降级 |
| `ARGO_OCTEN_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_PARALLEL_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_PIXIV_REFRESH_TOKEN` | Pixiv App API 的 OAuth refresh token（oauth.secure.pixiv.net 换 access token） | 缺失=pixiv 引擎走匿名 Web Ajax；配置后只走 App API，认证失败不回退 |
| `ARGO_QWEATHER_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_SELTZ_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_TAVILY_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_TINYFISH_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_WEB_SEARCH_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_WEREAD_API_KEY` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_YDC_API_KEY` | 对应引擎/服务的凭据（you.com） | 缺密钥=该源跳过或降级 |
| `ARGO_YUANBAO_API_KEY` | 对应引擎/服务的凭据（腾讯元宝搜索，官方名 `TENCENTCLOUD_WSA_APIKEY` 同样识别） | 缺密钥=该源跳过或降级 |
| `ARGO_ZHIHU_ACCESS_SECRET` | 对应引擎/服务的凭据 | 缺密钥=该源跳过或降级 |
| `ARGO_DEEPSEEK_API_KEY` | DeepSeek Search 引擎凭据（裸名 `DEEPSEEK_API_KEY` 同样识别） | 缺密钥=该源自动停用，路由跳过 |
| `ARGO_FOURGET_URL` | 4get 自建节点检索端点（裸名 `FOURGET_URL` 同样识别） | 缺省=该源跳过；仅 `--engine fourget` 显式调用 |
| `ARGO_HELVE_API_KEY` | Helve web search API 凭据（裸名 `HELVE_API_KEY` 同样识别） | 缺密钥=该源跳过；按次付费，仅 `--engine helve` 显式调用 |
| `ARGO_KEENABLE_API_KEY` | Keenable 通用网页搜索凭据（按 credits 计费） | 缺密钥=该源跳过或降级 |
| `ARGO_SCIVERSE_API_TOKEN` | SciVerse 学术检索凭据（裸名 `SCIVERSE_API_TOKEN` 同样识别） | 缺密钥=该源跳过或降级 |
| `ARGO_SEARXNG_URL` | SearXNG 自建实例地址（裸名 `SEARXNG_URL` 同样识别） | 缺省=该源跳过；该源已废弃，由 T3 替代 |
| `ARGO_NITTER_HOSTS` | 覆盖 x_nitter 使用的公开站点列表（逗号分隔主机名） | 不设置时使用内置列表；按各站点最近的可用性结果排序 |

### 行为调参（60）

| 变量 | 作用 | 默认/备注 |
|------|------|----------|
| `ARGO_ADAPTIVE_GRACE` | 对冲宽限窗按主引擎历史 P75 自适应收窄（只缩不放） | 默认开；=0 关闭（回固定 base 窗，作消融对照）。v2 冻结期 A/B 曾判未证实收益，c52b7d4 起转默认启用 |
| `ARGO_GENERAL_FALLBACK_LEAD` | 通用兜底链领队覆盖（传引擎名，提到首位） | 默认空=按 `source_selection` 实测先验排序；=anysearch 复现旧顺位。会钉住顺序，用于交错 A/B |
| `ARGO_PAID_SEARCH` | 付费搜索策略 | 默认 `auto`，新闻意图、付费对冲和通用候选池可按密钥与预算选用 `deepseek_search`。`off` 关闭这些自动选择路径，`--intent news` 回落到新闻优先路由。显式 `--engine deepseek_search` 仍优先。见 `scripts/paid_policy.py` |
| `ARGO_SEARCH_SITE_INTERVAL` | Argo Search 同站最小请求间隔秒数（节奏锁，旧名 `EGO_SEARCH_SITE_INTERVAL` 回退） | 默认 8；新名优先，双读过渡（阶段一） |
| `ARGO_PAID_HEDGE_DEFER` | english_tech/general_search 的付费对冲降到第三位（免费源先跑，不达标才付费） | 默认空=预算充足时第二位；DeepSeek 剩余预算 <25% 自动降位；=1 强制降位，=0 禁止自动降位。新闻域始终第二位 |
| `ARGO_BUDGET_DEEPSEEK_SEARCH` | DeepSeek 月度预算（元） | 默认 5（≈1000 次成功调用）；0=关闭自动使用。也可用 `argo budget set deepseek_search 5` 写共享文件 |
| `ARGO_GROK_BASE_URL` | Grok Responses API 基础地址 | 默认 `https://api.x.ai/v1`，使用 `XAI_API_KEY`；只接受 HTTPS，自动追加 `/responses` |
| `ARGO_GROK_AUTH_FILE` | Grok OAuth 登录态文件路径 | 默认与 argo env 同目录的 `grok-auth.json`；`argo grok login` 写入，缺 `XAI_API_KEY` 时引擎自动回落到它 |
| `ARGO_GROK_API_KEY` | 自定义地址专用密钥 | 只与下列绑定地址配套使用，不能代替官方密钥 |
| `ARGO_GROK_KEY_BASE_URL` | 保存专用密钥时的基础地址 | 忽略末尾 `/` 后必须与当前自定义地址相同；DSH 保存专用密钥时自动绑定 |
| `ARGO_GROK_MODEL` | 支持服务端搜索工具的模型 | 默认 `grok-4.7` |
| `ARGO_GROK_TIMEOUT` | 请求超时（秒） | 默认 60，范围 1–120，受调用方更短的时限约束 |
| `ARGO_GROK_MAX_TURNS` | 单次请求最大轮数 | 默认 2，范围 1–5；不等同于计费次数或金额上限 |
| `ARGO_GROK_IMAGE_UNDERSTANDING` | 允许分析结果图片 | 默认关，两种 Grok 搜索均可用 |
| `ARGO_GROK_VIDEO_UNDERSTANDING` | 允许分析帖子视频 | 默认关，仅 `grok_x` |
| `ARGO_QUOTA_GROK_WEB_LIMIT` | Grok Web 每月请求尝试上限 | 默认不限，0 不限；失败亦计入 |
| `ARGO_QUOTA_GROK_X_LIMIT` | Grok X 每月请求尝试上限 | 默认不限，0 不限；失败亦计入 |
| `ARGO_QUOTA_ANYSEARCH_LIMIT` | AnySearch 每日调用次数上限覆盖 | 默认 1000；0=不限制；空=沿用 config.yaml |
| `ARGO_QUOTA_ZHIHU_LIMIT` | 知乎每日调用次数上限覆盖 | 默认 5000；0=不限制；空=沿用 config.yaml |
| `ARGO_QUOTA_YUANBAO_LIMIT` | 元宝每月调用次数上限覆盖 | 默认 2000；0=不限制；空=沿用 config.yaml |
| `ARGO_BUDGET_EXA` | Exa 月度预算（美元） | 默认 10（≈1000 次）；0=关闭自动使用；按成功调用计费 |
| `ARGO_QUOTA_TAVILY_LIMIT` | Tavily 每月调用次数上限覆盖 | 默认 1000；0=不限制；空=沿用 config.yaml |
| `ARGO_BUDGETS_JSON` | 预算整份 JSON 覆盖 | 高级/测试用；优先级高于预算文件，例 `{"deepseek_search":{"amount":5,"currency":"CNY","period":"month"}}` |
| `ARGO_BUDGET_FILE` | 预算文件路径覆盖 | 默认 `~/.config/argo/budgets.json`；多环境隔离时用 |
| `ARGO_IMAGE_LOCAL_ROOTS` | 反搜图允许读取的本地目录（`os.pathsep` 分隔） | 默认空=不限目录（本机 CLI 由人直接调用）；MCP 宿主里设成收图目录，模型便只能把落盘的那几张图送去反搜，群消息无法驱动它读任意本地文件 |
| `ARGO_TRACEMOE_PROXY` | trace.moe 反搜图的出口代理覆盖（api.trace.moe 按出口 IP 限频） | 默认空=直连；共享机场节点被别的客户端打到 429 时设成代理端口 |
| `ARGO_PAID_BUDGET_BYPASS` | 单次绕过月度预算 | =1 时显式/自动调用都不检查预算；用于临时排障，不改变配置 |
| `ARGO_TAIL_COMPLETE_S` | 早停后台补全的收割宽限（秒）：弃置引擎宽限内完成则记学习器真实成绩并把交付合并进 L2 缓存 | 默认 3；0=关闭（回到纯丢弃）。CLI 由 atexit 等待、输出已先行；MCP/daemon 常驻进程自然收割。证据见 docs/QUALITY_OF_SLOW_SOURCES.md |
| `ARGO_ADMISSION_TTL_S` | 引擎准入缓存 TTL（秒） | 默认 1s，控制熔断与探针状态在进程间的同步延迟 |
| `ARGO_DAEMON` | 允许 search 在 daemon 不在位时自动后台拉起 | 默认开（未设即自启）；=0/false/no/off 关闭。`argo daemon start` 手动启动的实例不受此开关影响；`ARGO_NO_DAEMON=1` 优先 |
| `ARGO_DAEMON_TIMEOUT` | daemon 快路径客户端等待上限（秒） | 默认 120；deep 长查询可调大 |
| `ARGO_UI_LANG` | 设置页界面语言（`zh`/`en`/`ja`/`ko`/`es`） | 缺省依次取 `ui-lang.txt`、系统语言（`LANG`/`LC_*`）、`zh`；`ARGO_UI_LANG` 本身优先。`argo settings --lang <code>` 可单次覆盖。C/POSIX 回落 `zh`，故未设置时中文默认不变 |
| `ARGO_FETCH_DEADLINE_S` | 网页抓取全降级链总墙钟时间上限（秒） | 默认 60s |
| `ARGO_VERIFY_BUDGET_S` | `--verify` 全局墙钟预算（秒） | 默认 5：到点未回的 URL 进 `pending`，已回的照常回填；0=关闭（逐 URL 8s 降级链照旧）。2026-10-22 实测最坏 9.7s→≤5.5s |
| `ARGO_DEDUP_FUZZY` | minhash 近似命中带内的 rapidfuzz 模糊近重复复核 | 默认开；=0 关；未装 rapidfuzz 时自动回退纯 minhash |
| `ARGO_DEDUP_FUZZY_THR` | rapidfuzz 模糊去重判定阈值 | 默认 0.88（token_set_ratio 判定线） |
| `ARGO_DEDUP_FUZZY_BAND` | minhash 近似去重判定带下限 | 默认 0.55 |
| `ARGO_NUMBER_CROSSCHECK` | 数字交叉验证信号（多源同指标数值分歧标记） | 默认开；仅 deep/auto 且结果 ≥3；=0 关 |
| `ARGO_TEXT_LEXICON` | 数字交叉验证的指标词表 JSON 路径 | 默认 backends/text_lexicon.json |
| `ARGO_LOCAL_DOC_INDEX` | 本地 Markdown/txt 文档检索优先走可重建 SQLite FTS5 索引 | 默认 1（开启）；设 0/false/off 关闭并直接回退 seek.py |
| `ARGO_LOCAL_SEEK_GRACE_S` | 本地命中并入的宽限窗秒数 | 默认 0.25；覆盖 seek 常规 60~140ms |
| `ARGO_LOCAL_SEEK_MAX_HITS` | 单次搜索本机命中条数上限（防本地命中挤压公网结果排序） | 默认 3；=0 关闭本地轨 |
| `ARGO_MAX_PARALLEL_ENGINES` | 单轮编排并发引擎数上限（config.yaml `execution.max_parallel_engines` 的环境覆盖，供 A/B 对拍/运维应急） | 默认随配置（6）；非法值回落配置不报错 |
| `ARGO_MINHASH_THRESHOLD` | MinHash 近重复内容去重的相似度判定阈值 | 默认 0.85 |
| `ARGO_NO_DAEMON` | 关闭 UDS 快路径，search 恒走常态冷进程 | 默认开快路径；=1 关闭 |
| `ARGO_RELEVANCE_BM25` | 相关性算子：语料级 BM25 混合（TF 饱和+IDF，`tools/eval/retrieval_isolation_eval.py` 可隔离评测） | 按域默认：academic/medical 常开（BEIR 人工 qrels 实测 SciFact 78 条 +17.8%、NFCorpus 105 条 +2.3%，b=0）；技术、金融、法律域（含配置实名 `tech_deep`、`code_search`、`finance_data`、`stock_query`、`legal` 等，完整名单见 `scripts/rank_signals.py`）在查询单元数 ≥4 时条件自启；其余域关（web 6 条判例 Δ=−0.0042）；=1/=0 强制覆盖 |
| `ARGO_LOOP_RERANK` | 进程内双遍对比重排（Loop-Rerank + LoopCD，`scripts/loop_rerank.py`） | 默认开；=0 关闭退回 1-pass（BEIR 285 条 qrels 实测 6/6 组 nDCG@10 正增益，general 最高 +3.70 pts，academic 在 BM25 之上再涨 +2.08 pts，额外开销 < 1 ms/q） |
| `ARGO_ROUTE_SAMPLE_RATE` | 路由质量分析日志采样率分母 | 默认 20（即 1/20 采样率） |
| `ARGO_ROUTER_V2` | 选源代数模式：SourceView → 硬门禁 → 效用 → 家族 MMR（`scripts/router_select.py`） | 默认 `on`：应用选源代数排序；`shadow` 只按采样率记录新旧差异；`off` 关闭 |
| `ARGO_ROUTER_SHADOW_SAMPLE_RATE` | 选源代数影子对比采样率分母 | 默认 20（即 1/20 路由采样才构建对比视图） |
| `ARGO_ROUTER_MMR_LAMBDA` | 家族感知 MMR 的多样性惩罚系数 | 默认 0.15；0=只按效用排序，不惩罚同族重复 |
| `ARGO_SELECT_UCB` | 低样本源的确定性 UCB 奖励（只对样本 <3 的源生效） | 默认 0.10（防止新源冷启动饿死）；=0 关闭 |
| `ARGO_SERIAL_STAGGER_S` | 通用串行引擎启动间隔秒数 | 默认 0.8s（= `_PRIMARY_GRACE_S`，与 wave-1 宽限窗同源），避免并发突发流量 |
| `ARGO_STRAGGLER_GRACE_S` | 慢源（掉队者）等待宽限时间（秒） | 默认 1.5s（真源 `search._STRAGGLER_GRACE_S`），超期即截断早停；0 关闭 |
| `ARGO_TOOL_CALL_COALESCE` | MCP 工具并发单飞合并（single-flight）开关 | 默认 1（同一毫秒内相同请求合并执行）；=0 关闭 |
| `ARGO_PROFILE` | `bin/argo.js` 托管 `uv` 环境档位（`fast` 含 `curl_cffi`/`rapidfuzz`/`selectolax`，macOS 另含 `numpy`，3.10+ 另含 `trafilatura`；`core` 仅 `pyyaml`） | 默认 `fast`；离线或轮子不支持时自动降级 `core` |
| `ARGO_NO_RUNTIME_CACHE` | 关闭 `bin/argo.js` 持久化运行时解析缓存，强制每次重新探测 | 默认开运行时缓存（命中 <0.1ms）；=1 关闭 |
| `ARGO_NO_MANAGED_VENV` | 关闭 `bin/argo.js` 通过 `uv` 自动创建持久化 `uv-venv` 托管环境 | 默认开托管自举；=1 关闭，退回系统 Python 或 `uv run` |
| `ARGO_UV_BOOTSTRAP_TIMEOUT_MS` | `bin/argo.js` 通过 `uv` 创建虚拟环境与安装 `core` 依赖的超时（毫秒） | 默认 45000；超时后回落兼容环境并写入 24h 冷却 |
| `ARGO_UV_FAST_TIMEOUT_MS` | `bin/argo.js` 安装 `fast` 加速包（`curl_cffi`/`rapidfuzz`/`selectolax`/`numpy`/`trafilatura`）的超时（毫秒） | 默认 25000；超时或离线自动降级为 `core` 档 |

### 路径与数据位置（17）

| 变量 | 作用 | 默认/备注 |
|------|------|----------|
| `ARGO_ARCHIVE_ROOT` | 研究与搜索完整候选归档根目录 | 默认 `<工作区>/docs/research/archive/` 或 `<工作区>/research/archive/`；旧 `数据/argo-search-archive/` 存在时优先兼容 |
| `ARGO_EXTRACTORS_DIR` | schema 驱动抽取缓存目录（按 host 一个 YAML，与 engines 同根） | 默认 `~/.config/argo/engines/extractors/`（`ARGO_USER_ENGINES_DIR` 同级），测试隔离常用 |
| `ARGO_RESEARCH_ROOT` | 研究笔记归档根目录（`argo note`） | 默认与归档同一基目录（`docs/research/` 或 `research/`）；与 `ARGO_ARCHIVE_ROOT` 同设时两者索引合并检索 |
| `ARGO_CLIENTS_PATH` | MCP 客户端配置声明文件路径覆盖 | 默认 mcp/clients.yaml |
| `ARGO_FULLTEXT_DIR` | 网页全文抓取持久化存档目录 | 默认 <状态目录>/fulltext/ |
| `ARGO_HOME_OVERRIDE` | 用户 Home 目录覆盖（测试/沙箱隔离） | 隔离 ~/.argo 与 ~/.config/argo，防污染真实环境 |
| `ARGO_LINK_TARGETS` | 宿主 skill 软链安装目标路径列表（`os.pathsep` 分隔） | 供 `scripts/link_source.py` 与 `install.sh`/`install.ps1` 覆盖目标目录 |
| `ARGO_LOCAL_READ_DIRS` | MCP argo_local_read 允许读取的本地白名单目录（逗号分隔） | 没配置就不放行任何本地路径，保证安全沙箱 |
| `ARGO_LOCAL_SEEK_PATH` | 本机文件搜索 seek.py 脚本显式绝对路径 | 未设时按内置候选根自动寻找 |
| `ARGO_LOCAL_SEEK_ROOTS` | seek.py 自动发现时的候选搜索根目录（os.pathsep 分隔） | 找不到显式路径时按此候选列表顺次探测 |
| `ARGO_SEEK_SUBPROCESS` | 强制 `local_seek_adapter` 优先走子进程调用 seek.py | 默认关（优先进程内 `run_query` 降尾延迟）；=1 切回子进程隔离 |
| `ARGO_STATE_DIR` | Argo 运行时状态主目录 | 默认 ~/.cache/unified-search（或平台缓存目录） |
| `ARGO_SEARCH_STATE` | Argo Search 专业模式状态文件路径（旧名 `EGO_SEARCH_STATE` 回退） | 默认 `<状态根>/pro-mode.json`，新目录 `argo-search/`（旧 `ego-search/` 双跟随） |
| `ARGO_SEARCH_STATE_DIR` | Argo Search 状态目录（旧名 `EGO_SEARCH_STATE_DIR` 回退） | 未设时跟随 `ARGO_SEARCH_STATE` 与目录双跟随规则；`ARGO_SEARCH_` 前缀族（`BROWSE_BIN`/`BROWSE_TIMEOUT`/`EGO_BIN`/`WEBBRIDGE_URL`/`WEBBRIDGE_START`/`WEBBRIDGE_TIMEOUT`/`PROBE_TIMEOUT`/`STRICT_SSRF`）统一双读，新名优先 |
| `ARGO_TEMPLATES_FILE` | 用户查询模板注册表路径覆盖 | 默认 ~/.config/argo/query-templates.yaml（见 query-templates.md） |
| `ARGO_USAGE_LOG_DIR` | 本地使用日志（JSONL 流）存放目录 | 默认 <状态目录>/usage_log/ |
| `ARGO_CACHE_DIR` | local-seek 多跳检索的缓存目录 | 默认 `$XDG_CACHE_HOME/argo/local_seek_multihop`，否则 `~/.cache/argo/local_seek_multihop` |

### MCP 运行配置（7）

| 变量 | 作用 | 默认/备注 |
|------|------|----------|
| `ARGO_MCP_PRETTY` | MCP 输出缩进美化 | server 层接管，模型不可见 |
| `ARGO_MCP_SKIP_CACHE` | 跳过缓存直连 | server 层接管，模型不可见 |
| `ARGO_MCP_TIMEOUT` | MCP 工具统一超时秒 | server 层接管，模型不可见 |
| `ARGO_MCP_TIMEOUT_CRAWL` | crawl 专用超时秒 | server 层接管，模型不可见 |
| `ARGO_MCP_TIMEOUT_FETCH` | fetch 专用超时秒 | server 层接管，模型不可见 |
| `ARGO_MCP_TOOLS` | tools/list 注入范围（CORE 4 个正交集/all/逗号名单） | server 层接管；DSH 面板可配（同时决定原生工具是否优先复用 MCP 连接） |
| `ARGO_PROBE_HEADERS_JSON` | 自定义源探测请求头 JSON（DSH 插件经子进程环境传入，避免密钥进入 argv） | 仅由插件 `custom-sources` 写入；不用手配 |

### 抓取降级链分级开关（22）

| 变量 | 作用 | 默认/备注 |
|------|------|----------|
| `ARGO_FETCH_CONTEXTDEV` | Context.dev 云端抓取车道（api.context.dev，免 Key 可用，L1 与 jina 竞速） | 默认开启；=0 关闭 |
| `ARGO_FETCH_KEENABLE` | Keenable 云端抓取车道（api.keenable.ai/v1/fetch，有 Key 走配额，无 Key 走 /public，L1 竞速） | 默认开启；=0 关闭 |
| `ARGO_CRAWL_CONTEXTDEV` | Context.dev 云端站点 crawl/map 与 crawl auto 策略开关 | 默认开启；=0 关闭云端，auto 回退本地 BFS |
| `ARGO_FETCH_CRAWL4AI` | Crawl4AI 云端渲染车道（api.crawl4ai.com，TinyFish 之后、本地浏览器之前） | 配置 `CRAWL4AI_API_KEY` 后默认开启；=0 关闭 |
| `ARGO_FETCH_DUAL_TRACK` | 正文双轨交付（content_fit 净化轨，与 content 主轨并行） | 默认开启；=0 关闭 |
| `ARGO_FETCH_FIRECRAWL` | Firecrawl `/v2/scrape` 云端 Markdown 抓取车道（默认有 Key 才启用，避免无 Key 用户白等 403/429；显式 `=1` 可启用匿名免费层，403/429 进程内短熔断 300s） | 默认随 Key；=1 强开 / =0 关闭 |
| `ARGO_FETCH_IMPERSONATE` | TLS/浏览器指纹仿冒降级车道（curl_cffi 仿冒 Chrome/Safari） | 默认自动降级开启；=0 关闭 |
| `ARGO_FETCH_JINA` | Jina Reader 远程 Markdown 渲染转码兜底车道 | 默认自动降级开启；=0 关闭 |
| `ARGO_FETCH_JSRUN` | js-run V8 纯计算沙箱车道（跑反爬 JS 挑战算通行证） | 默认开启；=0 关闭 |
| `ARGO_FETCH_MD_NEGOTIATE` | HTTP Accept Markdown 内容协商直取车道 | 默认自动降级开启；=0 关闭 |
| `ARGO_FETCH_MD_VARIANT` | 目标站点官方/镜像 Markdown 变体直取车道（.md 或 llms.txt） | 默认自动降级开启；=0 关闭 |
| `ARGO_FETCH_MOBILE` | 移动端端点与移动 UA 降级直取车道 | 默认自动降级开启；=0 关闭 |
| `ARGO_FETCH_PARALLEL` | 多车道并发竞速抓取优化 | 默认自动降级开启；=0 关闭 |
| `ARGO_FETCH_TINYFISH` | TinyFish 原生直连提取与动态渲染车道 | 配置 key 后默认开启；=0 关闭 |
| `ARGO_FETCH_BROWSER` | 浏览器档后端选择：`=ego` 走 ego-browser 任务空间只读抓取（常规路径显式加长 goto 至 ≥30s，上层 <15s 紧预算时紧贴预算）；`=blood` 走 Blood Browser 轻量只读抓取（无登录态、禁 `--insecure`）；其余值（含未设）走 Chrome CDP。登录态 profile 与 actions 交互恒走 CDP | 默认 CDP；`=ego` / `=blood` 启用（需本机装对应二进制）。daemon 已运行时改此变量须先 `argo daemon stop` 重启（环境在 daemon 启动时冻结） |
| `ARGO_BLOOD_BIN` | 指定 Blood Browser 可执行文件路径（配合 `ARGO_FETCH_BROWSER=blood` 使用） | 可选；默认从 PATH 查找 `blood-browser` |
| `ARGO_CDP_WARM_POOL` | 匿名只读 `ChromeCDP` 空闲暖池（仅无 `auth_profile`、无 `actions` 时复用进程；退出或空闲超时自动回收） | 默认开启；=0 关闭 |
| `ARGO_CDP_WARM_TTL_S` | 匿名只读 `ChromeCDP` 暖池空闲回收 TTL（秒；<=0 等同不驻留） | 默认 `60` |
| `ARGO_BROWSER_CACHE_TTL_S` | 公开只读浏览器渲染短 TTL 内存缓存（秒；仅缓存无登录态、无交互且非阻断结果，<=0 关闭） | 默认 `0`（关闭；按需设正秒数开启，如 `30`） |
| `ARGO_JINA_API_KEY` | Jina Reader 密钥（配置后走 Key 档 500 RPM；缺失时降级为免 Key 匿名档，可能因 IP 信誉被拒） | 可选；写入 `~/.config/argo/env` |
| `ARGO_AUTH_FETCH`（别名 `ARGO_FETCH_AUTH`） | 登录态车道（站点有 argo auth profile 时跳过匿名链直进 Chromium） | 默认开启；=0 关闭。不影响 auth 子命令本身 |
| `ARGO_TRAFILATURA_FALLBACK` | 正文提取兜底（主路返回空正文时用 trafilatura 救畸形页；整替换实测丢契约故不替换） | 默认开；=0 关闭。未装 trafilatura 时自动跳过 |

### argo auth — 浏览器登录态（A2，2026-10）

```bash
argo auth login "https://example.com"   # 开可见窗口登录/扫码一次，回终端按 Enter 保存
argo auth status                        # 已登录站点清单（--json 可供脚本消费）
argo auth logout "example.com"          # 删除该站 profile（Chrome 占用时拒绝并提示）
```

- profile 是 argo 自持的独立 Chromium profile（状态根 `browser-profiles/<site>/`，**不是你的主 Chrome**）。
- cookie 只存 Chrome 自身加密存储（macOS Keychain），argo 全程不读取、不导出 cookie 值；抓取由浏览器页面内带凭证发请求，argo 只收响应体。
- 登录态抓取结果标 `login_state_used: true` / `cache_eligible: false`：不进公共缓存、envelope 记为 authenticated 可见性。
- 未登录站点零行为变化（不破默认路径）；批量爬取（`use_browser_fallback=False` 调用方）也不走登录态车道。
