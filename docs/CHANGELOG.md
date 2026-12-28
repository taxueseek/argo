# Argo 变更日志

> 单一时间线，按版本倒序。每版保留「定位 + 关键变更 + 默认关闭开关」三段，细节见提交历史与 `references/`。
> 源数口径以 `docs/ENGINE_CATALOG.md`（生成）与 `argo search --list-engines`（本机）为准。

## Unreleased

**定位**：Windows 验证闭环与原子写收敛、抓取总预算与管道编码收口、本机检索差距模式对齐；路由守卫同类扩面（纯数字、算式、长查询、跨语天气）与误熔断收口——外部反馈在本地复现后同类一并修复，不再逐个等真机。

**关键变更**：
- **交替修复遗留的回归一并收口**：v2.30.1 之后 15 笔提交由不同模型交替修复，全量回归留有 2 红、另查出 12 处功能缺口，逐项复现后修复并各补回退用例——`--video` 模式给 `parallel_free` 拼的 `site:youtube.com` 被结构化剥离当场抹掉；熔断器负缓存键只含查询与引擎，带日期窗或 `site:` 查到 0 条后同查询的其它形态被直接判成「已缓存的无结果」；`.md` 变体负缓存在零探测、429/5xx 时也记成整站 24h，且键已收窄到栏目；YouTube 字幕回退结果的类型标签被质量评估改写、短挑战桩被当成成功、预算耗尽后仍追加抓取；Keenable 的 402 `insufficient_credits` 被判成可重试错误、`generate` 里的 `rate` 子串被当成限流。
- **并发路径三处透明性与正确性**：keep-alive 连接池补齐 urllib 默认会带的 `User-Agent` 与 `Accept-Encoding`（此前池路径裸发，GitHub API 等对缺 UA 直接 403）；daemon 并发快路径在进程环境偏离启动基线时退回串行；多源 RSS 并发扇出不再因队头种子卡住而丢弃已完成的种子。
- **DSH 插件 agent 模式恢复可用**：子代理工具白名单恒放行宿主的 `structured_output` 交付工具（带 `outputSchema` 的子代理只有该调用才算结果，此前默认配置直接 DENY）；quorum 已不可达时给悬决轨道加绝对上限，不再挂到宿主超时。
- **L2 变更感知选测补盲区**：`max_files=12` 先于时间预算生效，改 26 个脚本只跑 12 个文件、预估 0.11s；改为覆盖密度排序、时间预算作唯一约束、耗时表按平台选、跳过原因说真话，并移到与分片同窗后台执行。同一批改动 L2 选测 12 → 90 个文件、覆盖 46 → 1259 条已登记用例，hook 墙钟不变；两个漏网的回归测试文件入册快门禁（167 → 169 条）。
- **引擎健康画像不再把冷却已过的 open 报成「熔断冷却」**：熔断状态落盘后只在下次调用时才翻转，`argo stats` 的 `engine_health` 却按落盘 state 直接判 flapping；本机 15 个 flapping 全部已冷却 77h 以上（其中 github、tvmaze 等是 0eaf4564 修复前的旧记录），现按 `cooldown_remain` 归入 watch，flapping 15→0，真实故障（auth_down 3、suspect 8）计数不变。
- **`site:` 限定查询不再全空（Keenable 通道）**：`site:` 是召回边界而非排序偏好，但 Argo 在路由前就把操作符剥离、且只给 tavily 下推，Keenable 的 `site`/`exclude_domains`/`published_after`/`published_before` 原生参数从未接上——5 个平台限定查询实测 0 命中（通用源根本不召回该域名，后置过滤只能整批丢弃）。现改为：`compile_provider_params` 补 Keenable 映射（`site` 取单值；多站点改写 query 为 `(site:a OR site:b)`，只取第一个会让其余站点静默丢失）、`engines_base` 的 POST 分支统一走该函数（不再按引擎逐个 if）、keyless 通道同一契约、恢复链补齐 operators 传递（此前漏传导致恢复轮再次退化成全域召回）、路由在 `site:` 存在时锁定声明 `site_filter: true` 的引擎（按 priority 取首个，不依赖 dict 迭代序）。补齐完整 URL、端口与路径解析：`site:https://host:443/path` 不再残留 `://` 碎片，路径限定会原生下推并在结果侧按路径前缀过滤；其他域名型引擎仍只收 host，路径排除则保留为 Keenable 查询内 `-site:` 操作符。实测 5 平台 8/8 命中、`github.com/python/cpython` 路径查询 10 条候选均在目标路径、非 site 查询路由形态不变。
- **日期窗与引擎缓存键对齐真实请求**：`after:2025` 等四位年份不再被当成 Unix 秒（1970 年），ISO 时刻和 epoch 也能归一化成上游日期参数；外层缓存与单引擎缓存都按日期窗隔离，且引擎键补上实际下推的 `site`/排除站点/语言/国家维度，避免不同限定查询复用同一份引擎原始结果。结果侧是否有发布时间只决定是否做本地时间过滤，不再影响请求缓存身份。
- **Windows 快门禁进 CI**：新增 `windows-fast` 作业（`windows-latest`），只跑平台语义快文件（路径/编码/MCP 命令行解析/启动器探测/原子写）与 DSH 启动器单测；此前三个工作流全是 `ubuntu-latest`，#64/#66/#67/#68 全靠外部真机发现。
- **原子写唯一真源补重试**：`argo_paths._replace_with_retry` 统一处理 Windows `WinError 5`（目标被读者句柄占用时 `os.replace` 抛 `PermissionError`），`budget`、`daemon`、ego-search、`local_seek` 兜底、`engine_registry` 兜底、`local_image`、`seek_trigram` 与外部引擎落盘全部收敛，持续失败原样抛出。
- **Daemon 状态说清冷路径**：Windows 不自动拉起 daemon，`argo daemon status` 返回 `autostart: disabled_on_windows` 并在文本输出明示走冷路径；手动 `start` 的 detached 路径不变。
- **install.ps1 跳过 Store 假桩**：依次真探活 `py -3`、`python`、`python3`（要求版本返回 1），不再用 `Get-Command python` 当存在性判据。
- **抓取总预算贯穿全链（#95）**：首个桌面与移动 HTTP 请求按剩余预算计算超时，预算耗尽后不再探测 Markdown 变体且保留已取得正文；前置视频提取、专用分发（tweet、X Article 等）、`robots.txt` 探测与强制浏览器路径同样按同一总预算（自函数入口起算）传参；变体多候选按剩余时间逐个递减。`deadline_s=0` 关闭语义、单级 1 秒下限、变体 5 秒上限不变。
- **管道编码与参数解析统一（#94）**：`quota.py` 入口复用 `cli_io.ensure_utf8_stdio()`，GBK 管道下清除成功与无标记均以 0 退出；先解析参数再初始化，`reset --help` 只显示帮助。`budget`、`zhihu_quota`、`stats`、`adaptive`、`grok`、`daemon` 直接调用时一并统一编码与帮助处理，`bin/argo` 向子进程与守护进程注入 `PYTHONUTF8` 与 `PYTHONIOENCODING`。
- **本机检索三条保底路径对齐**：`grep` 保底路径此前未把原始查询传给内容收尾、直接按路径与行号取前三条（快门禁既存失败根因），现与 `rg` 路径同款走有界池、基准序、BM25F 重排与噪声地板；`rg`、`grep`、纯 Python 三条路径行为一致，修复既存失败用例。
- **查询超长与本机预算耗尽不再误熔断健康引擎**：引擎预算耗尽与查询形态问题改为不驱动熔断归因，避免本机侧问题把健康源熔断整天；ego 紧预算穿透与任务空间收尾同步收口（云车道与浏览器档同型穿透在本批后续收口，见下）。
- **路由守卫同类收口**：纯数字不再空返、中文算式降级、伪造试验号不再冒充强标识、外语天气不再错位、量词不再误判天气域；长多条件守卫补单段标记词信号；覆盖结论补原因码；漏斗阶段数字保持单调。
- **发版切 tag 前校验 Linux CI 全绿**：发版脚本在创建标签前强制校验目标提交的 Linux CI 状态，未全绿拒绝发版，避免把红提交发布出去。
- **离线 HTML 减法排版与研报视觉化规范**：离线研报 HTML 升级减法排版与本地图片内联，新增研报视觉化伴生规范；DSH 插件补齐 CI 全量测试与 checkJs 门禁；天气域 `unless` 改 block 序列修复多行 flow 触发快路回退致对拍红。
- **中文算式归一修静默错值**：函数名补括号此前只补开括号、闭括号一律追加到串尾，「log2加log2」被归一为 `log(2+log(2))`、「sin30加cos60」被归一为 `sin(30+cos(60))`——不报错、直接给出错误答案（实测 0.362，应为 0.602）。现改为按「参数原子」整体包裹成 `fn(参数)`，运算词落在括号外。同时修中文数字读法两处缺陷：「十/百」未计入数字字符集导致「十乘以十」「一百加二百」整条归一失败，`_cn_number_token("十")` 因单字分支先返回而恒为 None；现支持十位/百位与复合读法（一百二十三 → 123），并吃掉「减去/加上/乘以」的趋向补语（此前「十五减去三」归一成 `15-去3`）。
- **空正文假成功收口三条早退**：`guard_empty_unknown_result` 此前只挂在降级链尾部，知乎回答、视频页与专用 URL 分发三条早退直接 return，专用通道给出 `success=True` 但正文为空时下游赢家判据只看 success 即误判。现三类早退统一过同一守卫；相关逻辑拆出 `fetch_early.py`（`fetch_v3.py` 由 1120 行降到 1103 行）。
- **公众号通道预算贯穿**：五个专用通道里唯一不接收总预算的一个——紧预算下 HTTP→CDP→搜狗三级仍各跑满自己的超时。现按剩余预算递减，预算耗尽后不再起新通道，已取到的正文照样返回。
- **日语天气领队对齐**：上一版把韩文 Hangul 移出 CJK 判据，但日语天气（「東京の天気は？」「天気 大阪」）几乎都含汉字，仍被挡在 `_has_cjk` 外、领队还是中文源 byted/weather_cn。判据改为「是不是中文」（`lang_detect` primary_lang == zh），中文天气查询不受影响。
- **交替修复查漏第二批（2026-12-26）**：解压上限收口到 `decompress_guard`（连接池、`engines_http`、`http_client` 三路统一 16/20 MB 上限，超限抛 `DecompressLimitError`、损坏截断抛 `DecompressError`，不再返回截断数据或让压缩炸弹撑爆内存）；迟到源按既有榜首 95% 天花板等比缩放，不再以 0~1 原始分顶掉 RRF 榜首；`time_utils` 拒绝 `0000` 与非法紧凑日期（`20261332` 不再落成 1970 年假日期）；DeepSeek Search 的 `country:` 不再冒充 `localization`（官方口径是 IP）；MCP `argo_search` 的 `since`/`until` 与 CLI 同源校验；DSH 付费引擎清单改由 `gen_native_tools.py` 从 `config.yaml` 派生（11 → 33 个）并按逗号拆分判定，`workbench` 引用号归一化只认 1–2 位且 `scope=local` 的 wide 流不再恒报 `no_completed_tracks`。
- **时间窗输入侧与 seek 文档索引对齐（2026-12-26 审计补漏）**：`parse_time_value` 的 8 位数字分支此前只走 epoch，合法紧凑日期（`20261226`）被算成 1970-08、非法值（`20261332`）不被 `is_valid_time_window` 拒绝——与数据侧 `published_ts` 口径漂移；现抽出 `_compact_date_ts` 共用判据，CLI/MCP 入口对非法 8 位值同样 rc=2 拒绝。查询操作符 `after:`/`before:` 此前只认 4 位年，`after:20261332` 被截成 `after:2026` 静默放宽窗口、残词污染召回，现接受 8 位紧凑日期且非法值整条记 `dropped` 不截断。`search.py` 汇合点对操作符来源的非法日历值（`after:2026-02-30`）按入口同源判据归零，不再「原样回显却不过滤」。`argo seek` CLI 补齐与搜索管道/MCP 同口径的 FTS5 文档索引合并（文档命中在前、代码命中在后按真实路径去重，两类来源各自先过 mtime 窗），时间窗辅助随之下沉到 `seek_time.py`（seek.py 952→980 行，守住 1000 行门禁）。
- **交替修复查漏第三批（2026-12-26）**：查询操作符 `after:`/`before:` 补齐 `YYYY-MM` 形态（此前 `after:2026-02` 被截成 `after:2026` 且 `-02` 落进排除词，既放宽窗口又误杀含 02 的结果），非法日历值（`2026-13`、`2026-02-30`）在解析期整条记 `dropped` 不再进 ops，与 CLI/MCP 入口同源校验。早停后台补全改为先过请求边界（站点、短语、否定词、时间窗）再记学习器与合并缓存，越界迟到结果不再记 `success=True`，`skip_cache` 时同样过滤。残余远端解压点收口到 `decompress_guard`：arXiv 单文件 gzip 共用 `max_total`、StackOverflow 20 MB、local-search 抓取 10 MB；local-search 缺 `cache_guard` 时的 `ARGO_NO_CACHE` 兜底改走 `engine_env.flag_value`，与主搜索同源。
- **交替修复查漏第四批（2026-12-26）**：`local_doc_index` 重叠根目录改按路径闭开区间 `[lo, hi)` 同步与检索（零重写、切目录提速 15.9x~44.9x），中文非连续查询补齐词袋回退，`local_seek` 消除双重 FTS5 扫描，Brotli 解压接入 `decompress_guard` 上限。
- **交替修复查漏第五批（2026-12-27）**：日期操作符 `_DATE_RE` 改为整条捕获、由 `_date_sub` 按承诺形态（`YYYY`/`YYYY-MM`/`YYYY-MM-DD`/`YYYYMMDD`）判定——此前只捕获 `\d{8}|\d{4}(?:-\d{2}(?:-\d{2})?)?`，正则先于校验截前缀，`after:202612266` 被截成合法日期 `20261226` 静默放宽窗口且残词 `6` 落进检索词，`after:1789000000`（10 位 epoch）被截成 `17890000` 记 `dropped` 且残词 `00` 落进检索词；现非承诺形态整条记 `dropped`、不写 ops、不留残词，承诺形态（含 `after:2026`、`after:2026-02`、`after:20261226`）行为不变。`parse_time_value` 的纯数字分支补非承诺位数拒绝（6/7/9/11/12 位）与 4 位年范围（1900–2100）——此前 `2026122` 被算成 1970-01-24、`202612266` 算成 1976-06-03、`2026122666` 算成 2034 年，通过 `is_valid_time_window` 门禁后在 CLI/MCP 静默生效（`until` 侧把全部结果剔光、`since` 侧窗口形同虚设），并被 `_norm_ymd` 下推成假日历窗给上游引擎；10 位真实 epoch 秒（`1789000000`）与 8 位紧凑日期照常。`argo seek` 的 `--since`/`--until` 改为复用主仓 `time_utils`（与主搜索、查询操作符、MCP 同一真源），不再另写一套不认 epoch/YYYY-MM 的解析，并在入口加门禁拒绝坏值（此前 `--since 2026-02-30` 静默变成「不设窗」照常返回结果）；`seek_time` 登记进 local-seek 零依赖门禁的受信依赖白名单。
- **交替修复查漏第六批（2026-12-27）**：按 MECE 盘点近期交替修复的跨边界遗漏并实测修复五处高影响缺陷：① `query_operators._norm_ymd` 与 `x_keyword_route` 对 `before:`/`--until` 粗粒度日期（`YYYY`/`YYYY-MM`）未锚定年末/月末，导致下推给 Exa/Tavily/Keenable/Crossref/X 的截止日退化成 `YYYY-01-01`/`YYYY-MM-01`（上游直接丢弃整年 364 天 / 整月 27 天结果），现复用 `normalize_time_window` 统一锚定 `2025-12-31`/`2026-02-28`（闰年 `2024-02-29`）；② `seek_time` 新增 `parse_time_window` 复用主仓上界闭区间语义，修复 `argo seek --until YYYY-MM-DD`/`YYYYMMDD`/`YYYY-MM`/`YYYY` 与单日窗把当天/当月/当年修改的文件全部踢成 0 命中；③ `time_utils.normalize_time_window` 粗粒度 `until` 锚定增加 `u_ts is not None` 前提，修复 `0999`/`1234-05`/`9999` 绕过 `parse_time_value` 年份门禁复活，同时清理 `parse_time_value` 中依赖 `fromtimestamp` 越界抛异常才拒绝 13 位数字的隐晦 `pass` 分支；④ `local_doc_index.search_docs` 新增可选 `since_ts`/`until_ts` 下推到 SQLite `docs.mtime_ns` 过滤，由 `seek._fts5_doc_hits` 透传，修复 `argo seek --since` 在旧文档排前时 FTS5 top-K 被后过滤截断成 0 命中；⑤ `local_doc_index._locate_hit` 修正 Markdown 首行即 ATX 标题（`line_start=1`）时跨章节扫全文导致行号错位。
- **交替修复查漏第七批（2026-12-28）**：按 MECE 盘点近期交替修复的跨边界遗漏并实测修复五处：① 浏览器暖池复用死实例不再直接判失败——暖池实例在空闲期死掉（Chrome 崩溃/被杀/OOM）时，复用实例的 navigate 抛错此前直接返回 `success=False` 且不重试（实测 r2 失败），现丢弃死实例并换全新实例重试一次；② 子技能时间窗入参与主仓 `time_utils` 同源——`argo-search` 与 `local-search` 的 `_parse_time` 此前各自一套正则，`--since 2026` / `2026-02` / epoch 秒静默失效、`2026-02-30` 与 `2026-13-01` 原样透传成「看似生效」的边界，现统一走 `parse_time_value` / `normalize_time_window`（粗粒度 `until` 锚定年末/月末），并保留子技能既有的 `1m`/`1y` 相对时间承诺；③ `argo-search` 的 `filter_window` 不再因 `published_at` 带时刻（ISO datetime）抛 `ValueError` 炸掉整次搜索，改为只取日期段比较；④ `argo watch check` 并发快照异常隔离——单个 URL 抛错此前让整次 check 直接抛出、其余 URL 快照与落盘全丢，现按 URL 记 error；⑤ `cls_telegraph` / `wallstreetcn` 单条坏时间戳不再清空整个引擎（实测 3 条里 1 条字符串 `ctime` → 引擎 0 条），时间戳守卫下沉到 `time_utils.fmt_epoch`（`engines_builders_cn.py` 行数 978 → 977，祖父上限同步下调）。
- **交替修复查漏第八批（2026-12-28）**：按 MECE 盘点时间窗/归档/观测/子技能入口的跨边界遗漏并实测修复六处：① 查询操作符日期值整条捕获到词边界——`after:2026/08/01` 此前被截成 `after:2026` 静默放宽到整年且 `/08/01` 落进检索词，`after:2026-08-01T00:00` 同样截成日期并残留 `T00:00`，现非承诺形态整条记 `dropped`、不留残词，中文紧邻（`after:2026-08-01的新闻`）不吞字；② X 路由时间窗与主 CLI 同口径——`--since 2026-08` 与无时区时刻此前报 `invalid query window`，现粗粒度 `since` 归一成日期、无时区时刻补本地时区；日期/粗粒度 `until` 沿用 X 排他上界契约（纯日期以 UTC 零点计）；③ 归档检索 `--archive-since/--archive-until` 改走 `time_utils`——此前原始字符串字典序比较导致 `7d`/`20261226` 零命中、`until=2026-08` 踢掉整个 8 月、非法日历值静默放行，笔记索引同窗过滤，`research --archive-*` 非法值 rc=2 拒绝；④ `argo watch add` 单 URL 快照异常隔离（与 `check` 同款 `_safe_snapshot`），不再因一次抓取抛错拖垮整次 add；⑤ `badcase check --since` 与主搜索时间窗同源（`YYYY-MM`/`YYYYMMDD`/epoch 可用，非法值 rc=2 明确报错）；⑥ 子技能 CLI `argo-search` / `local-search` 的 `--since/--until` 入口校验，非法值 rc=2 拒绝，不再静默变成「不设窗」。
**默认关闭开关**：无新增开关，既有环境变量与默认值不变。

---

## v2.30.3

**定位**：本地 Markdown 文档索引与 `argo seek` 合并、Blood 只读浏览器抓取与匿名 ChromeCDP 暖池、X 浏览/批量与 Firecrawl 抓取车道、研究工包零 I/O 预检与跨阶段去重，以及时间窗/操作符、引擎归因与热路径降耗收口。

**关键变更**：
- **本地 Markdown 文档索引与 `argo seek` 合并**：新增可重建的 Markdown 全文文档索引，支持全文件哈希变更检测、代码围栏感知的分块与行号定位、安全增量同步（不完整遍历不误删、单文件读错不中断、符号链接边界受控）、过期/已删根目录自动清理与空间回收，以及宽泛根目录守卫（`--allow-broad-root` 放行）。`argo seek` 现在把文档命中与代码命中合并（文档在前、按真实路径去重、两类来源各自先过 mtime 窗），搜索管道与 MCP 同样拿到合并结果。实测：重叠根目录切换由 66–80 ms 全量重写降至 1.60 ms（44.9 倍提速），中文非连续词召回由 20% 提升至 100%，重复全文扫描消除（87.16 ms → 61.46 ms，−29.5%）。
- **Blood 只读浏览器抓取后端（可选开启）**：`ARGO_FETCH_BROWSER=blood` 新增无 cookie、无 profile、只读的浏览器后端，带 SSRF 防护与硬超时，并支持批量抓取与仅回环的暖服务；浏览器结果契约在各后端间统一。实测：Hacker News 上 1,156 ms 对比既有浏览器车道的 2,100 ms；6 个公网 URL 批量 3.873 s。
- **匿名 ChromeCDP 暖池与可选渲染缓存**：新增匿名暖浏览器池、可选渲染缓存、拦截契约与 `include_html` 开关；暖池实例空闲期死掉时丢弃并换新实例重试一次。
- **X 浏览/批量与 Firecrawl 抓取车道**：X 时间线、用户媒体、关注/粉丝、趋势与用户搜索，vxtwitter 兜底，并发批量抓取（`--batch`/`--workers`）、媒体并行下载与带回复的浏览模式；Firecrawl `/v2/scrape` Markdown 车道支持有 Key/免 Key 模式与 300 s 熔断。Firecrawl 默认仅在配置 API Key 时启用（`ARGO_FETCH_FIRECRAWL=1` 强开匿名免费层，`=0` 关闭）。`watch check` 改为并发检查多个监视 URL，并支持零 LLM 的 `--goal` 关键词过滤。
- **研究工包零 I/O 预检与跨阶段去重**：零网络 I/O 推导效应集合（免网/付费/本地读/重算/需登录），在发起任何网络调用前暴露循环依赖、缺失依赖、未授权重算与需登录步骤；同阶段与跨阶段的相同归一化查询自动折叠。6 包 7 查询基准实测：物理查询 7 → 4（−42.9%），编译 0.244 ms。

---

## v2.30.2

**定位**：DeepSeek Search 三模态适配、Keenable 云端抓取与免 key 兜底重排、X Article 正文重建与长串修复、`site:`/时间窗/缓存隔离收口、热路径降耗与安全边界加固。

**关键变更**：
- **DeepSeek Search 三模态能力适配**：按文本、以文搜图、以图搜图拆分为三个互斥引擎：`deepseek_search` 支持原生操作符（`site:`、`-site:`、`-词`、`-"短语"`、`lang:`、`after:`、`before:`）、模型长摘要、权威度与重排信号以及深度正文直达；`deepseek_image` 提供以文搜图与缩略图/来源页映射；`deepseek_visual` 接入 `--intent image-reverse`（遵循付费策略），支持公网图片 URL 与本地图片输入；同步补齐内容风控与余额不足的明确错误归因。
- **Keenable 云端抓取与免 key 兜底升级**：新增 Keenable 云端 L1 抓取车道（支持 `ARGO_KEENABLE_API_KEY` 或 `KEENABLE_API_KEY`，无 Key 自动走免 key 通道），免 key 搜索切换为 REST JSON；按有/无 Key 与实测可靠性重排 L1 抓取与免 key 兜底阶梯；YouTube 缺字幕或元数据失败时自动回退 Keenable，并将 `keenable_free` 纳入通用兜底池。
- **X Article 正文重建、长串时序与 Guest GraphQL 热备**：修复 X 长文章正文缺失与空正文假阳性（实测某篇长文 `tweet` 由 `0` 字恢复至 `1,102` 字，`fetch` `528.5 ms` 返回 `1,275` 字）；按时序升序排列长串与对话并准确区分作者自回主串与回复他人；新增内嵌正向引用提取与诚实诊断字段；在旧 syndication 端点返回 HTTP 403 时接入未认证 Guest GraphQL 热备降级。
- **`site:`、路径下推与时间窗缓存隔离**：修复 `site:` 限定查询零命中、多站点（含逗号分隔）静默丢站与学术参数丢失；支持 `site:` 路径与完整 URL 下推；粗粒度 `--until`（`YYYY` / `YYYY-MM`）自动锚定月末/年末并拒识非法年月；将日期窗与下推操作符纳入引擎缓存键，确保不同时间窗与站点条件彼此隔离。
- **热路径性能与写放大优化**：代码指纹轮询中位数由 `15.9 ms` 降至 `1.34 ms`（`-91.6%`）；抓取主入口子进程冷导入由 `58.7 ms` 降至 `47.5 ms`（`-19.1%`）；域匹配英文 `-7.5%`、中文 `-15.9%`；多源 RSS 改为并发扇出与单次紧凑批量落盘（写放大 `-85.2%`），并收紧 fast 对冲。
- **安全边界、并发隔离与告警降噪**：MCP 入口统一执行 SSRF 校验（拦截 `file://` 与回环地址）；连接池解压施加 `20 MB` 上限并剥离失效编码头防二次解压崩溃；修复本地检索跨线程记账与告警丢失；`ARGO_NO_CACHE=y` 收口到单入口同时跳过缓存读写；冷却已过的熔断不再误报 `flapping`，过期坏例告警由 `24` 条降至 `2` 条活跃（`-91.7%`）。

---

## v2.30.1

**定位**：抓取总预算全链路贯穿与早退回归修复、空正文假成功与误熔断收口、中文/混合算式与多语天气精度升级、DSH `0.4.0-alpha.1` 适配及跨平台 CI 加固。

**关键变更**：
- **抓取总预算全链路贯穿与早退回归修复**：将总墙钟预算贯穿 HTTP、浏览器/云渲染车道、PDF/论文分发、微信公众号三级降级（含搜狗兜底预算控制与上游耗尽短路）以及视频/专用 URL 前置通道；修复拆分重构时前置超时在真实单调时钟下被静默截断为 `1.0s` 的回归（实测恢复 `12.0s`），并保留主链 URL 规整结果。
- **空正文假成功收口**：视频页、知乎回答与专用 URL 分发三条早退统一纳入空正文失败守卫，杜绝零正文响应冒充成功。
- **查询超长与本机预算耗尽不再误熔断健康引擎**：本机调度预算耗尽与查询超长仅保留自明归因诊断，不再触发熔断、写入负缓存或降权健康源；同步收口浏览器紧预算穿透与任务空间收尾。
- **中文与混合算式归一精度升级**：修复函数参数括号错配导致的静默错值（如「log2加log2」实测由 `0.362` 修正为 `0.602`）；补齐十位/百位复合读法与口语补语清理；拒识「一百零十」等非法系数以免静默错值，支持「一百十」；兼容「ln2+ln3等于多少」等中英混合算式。
- **路由与多语天气精度加固**：日语及其他外语天气查询统一由全球源领队，中文天气保持国内源不变；收口纯数字空返、伪造试验号冒充、量词误判天气域与单段多条件长查询守卫；补齐覆盖结论原因码与漏斗阶段单调性。
- **DSH `0.4.0-alpha.1` 适配与离线研报升级**：适配冒号/点号服务键与卸载缓存清理，补齐 CI 全量插件测试与 `checkJs` 检查；升级离线 HTML 减法排版与本地图片内联。

---

## v2.30.0

**定位**：Kaze v2 登录态适配与提取修复、付费策略严格遵守、学术检索与路由精度全面升级、站点档案与 MCP 实测自检。

**关键变更**：
- **Kaze v2 Playwright MCP 适配与零副作用探测**：`argo-search` 的 Kaze 适配器全面迁移至新版 4 工具 Playwright MCP，单次调用完成打开页面、等待就绪、提取与墙检，往返次数从 6–8 次降至 1 次；就绪探测改为零副作用 Unix socket 快检，未启动 Kaze 时不再谎报可用或静默冷启动浏览器（如需允许按需拉起，可设 `ARGO_SEARCH_KAZE_ALLOW_LAUNCH=1`）。
- **小红书与 B 站浏览器提取修复**：修复小红书已登录却因命中空文本封面链接导致 0 条结果的问题（`--runtime auto` 在 Helium 未登录时可无缝降级 Kaze 返回 5 条真实笔记）；修复 B 站浏览器搜索标题被抓成播放量/时长的问题。
- **关闭付费搜索时不再误选付费新闻源**：设置 `ARGO_PAID_SEARCH=off` 后，`--intent news`（含 CLI 与 MCP 入口、`auto` 与 `deep` 模式）正确回落至免费新闻优先路由并标明降级原因；用户显式指定 `--engine deepseek_search` 仍保持最高优先级。
- **学术检索管线全面升级**：补齐强标识解析、字段级核验、标题精确通道、正文直达与分项表，以及会议/期刊分级、引用速度、版本合并与专题缺口提示。
- **路由精度与冷启动提速**：引入零依赖语义原型分类与多特征本地评分（盲测总分 46% → 75%），收紧锚点与窄池契约；同步优化冷态配置解析、路由选源、去重与重排热路径。
- **站点档案与域名统计**：新增 `argo site audit|revisit|list|show <url>`（审计即存档、复访廉价探测、只重测变化条目）与 `argo stats domains`（按域名聚合常用站并建议建档）。

---

## v2.29.0

**定位**：噪声门加权相关度与基线语言覆盖、PDF 选页与密码参数、MCP 工具面自明收口、抓取完整性、登录态搜索渠道化，以及仓库门禁提速。

**关键变更**：
- **噪声门只认题眼词**：相关度按判别词加权计分，年份等泛词单独命中不再计满分；抽样中多数条目低相关时整页判为噪声丢弃，不再以平均分恰过线逃逸。英文与中文查询现也过噪声门（此前整段跳过），学术查询返回竞赛论文噪声时整页不再放行。离线重放隔离了会调用未录制引擎的补搜路径，重放只测加工逻辑本身。
- **PDF 选页与密码**：`argo_fetch` 新增 `pages` 与 `password` 参数（如 `pages="2-4"`），自动识别的 PDF 同样生效；`argo_pdf` 转发到同一模式。带密码的请求连接失败后不再回退到命令行传参。引用顺序编号、招聘平台筛选与本机检索目录参数同批对齐。
- **MCP 工具面**：每个工具补齐标注（如只读提示，客户端可自动放行只读调用）；Schema 拒绝未知参数并点名报错，不再静默忽略照常执行；工具描述写明不用时机。新增只读审计命令与门禁锁定工具面。
- **抓取完整性**：表格不再整表丢失或表头黏连，长表在全文模式下整表保留；旧提取代次的存档自动失联重抓，不再静默回放旧页。实测受影响页面由部分文本恢复为完整文本、端点行完整保留。
- **排序与评测**：书目主源补权威度保底，答案型结果不再被列表页碾压（18 条金标全满分）；离线评测集扩至 300 条并含对抗题与配对统计门禁；通稿折叠优先保留原文代表；相关性评测改混合口径。
- **登录态搜索渠道化**：登录态子技能更名为 Argo Search，多运行时统一到一个命令行入口，空结果与失败如实上报；旧别名入口保留兼容。

---

## v2.28.0

**定位**：内置 `argo-rank` v2 排序与核验引擎、代码搜索、Context.dev 搜索与站点抓取、能力台账与引擎收口、DSH 插件与原生工具默认集优化，以及发布与版本一致性加固。

**关键变更**：
- **内置 `argo-rank` v2 算法库**：默认启用新排序链路（`ARGO_RANK_V2=1`），支持意图画像、口径加权融合、五维重排、通稿独立性识别与通稿折叠，减少重复结果与 Token 消耗。`argo-rank` 随仓库、Skill 目录、npm 包与 Python wheel/sdist 分发，用户不需要单独执行 `pip install argo-rank`，默认无需额外配置。
- **代码搜索与引擎参数透传**：新增 `argo code qa|doc|snippet` 与 MCP `argo_code`，覆盖问题排障、文档查询与真实源码片段，支持仓库、语言、路径、正则过滤，可选全文二跳读取，以及 `--engine-param` 参数透传；新增 17 项离线回归测试。
- **Context.dev 搜索、抓取与站点爬取**：新增 `contextdev` 搜索源（可选 Key 高亮片段）、云端抓取车道与 `argo crawl --strategy contextdev|map|auto`（缺 Key 或失败时回退本地 BFS）；crawl 与 map 结果带 `outcome`、`source`、`partial` 与额度消耗，支持 `--out-dir` 落盘；docs.python.org 三页爬取实测 11.2s 降至 1.3s。
- **能力台账与引擎目录**：新增 `argo capabilities` 五态视图，输出可达原因与环境诊断；接入休眠源与确定性模式种子，恢复 `nbs_stats`，启用 `local_bing_news` RSS。引擎目录调整为 322 个源，本地搜索子技能声明 28 个已启用引擎；清理 5 个失效条目（`ecosia`、`qwant`、`local_goodreads`、`jikan`、`soilgrids`）。目录与台账区分 30 个仅 `--engine` 显式调用源、19 个命中确定性模式可自动带入源与 1 个已停用声明，合计 50 个显式声明源。
- **DSH 插件与原生工具**：适配 DSH `0.3.0-rc.3` 与 `0.3.0-rc.4`；补齐工作台首帧与证据缓存、划词浮层和侧栏界面开关、Daemon 证据接入与工作台证据映射。原生工具默认收敛为 6 个规范能力（`argo_search`、`argo_fetch`、`argo_code`、`argo_evidence`、`argo_clarify`、`argo_crawl`），其余 13 个原生工具仍可在设置页按需开启；`argo_research` 继续只通过 MCP 与 `wide_research` 使用。
- **外部反馈合入**：新增 Grok 会员 OAuth 登录态复用、Epochal Live Search 与豆包搜索 Global 三档（文搜文、文搜图、图搜图）；Epochal Time Portal（`--as-of`，缓存隔离）已完成离线契约测试，因缺少 `EPOCHAL_API_KEY` 未完成真实联网验收而默认停用；新增 `docs/ENGINE_CAPABILITIES.md` 能力支持矩阵与 `--as-of` 显式校验；Epochal 免 key 通道默认停用。
- **发布与升级一致性**：wheel、sdist 与 npm 包随包携带 `argo-rank` 及 MPL-2.0 `LICENSE`、`NOTICE`，并排除本地 `egg-info`；发版版本校验覆盖子技能、引用文档与 `uv.lock`；安装文档统一说明 Skill、CLI 与 DSH 插件的前置条件。
- 60 条 MECE 离线评测集与门禁、代码搜索离线回归、能力台账与引擎目录校验、发布与依赖一致性检查全部通过。

---

## v2.27.0

**定位**：DSH 情报工作台与领域包大升级（适配 DSH 0.3.0-rc.2 与 CUA 协同）、`selectolax` 极速 HTML 解析与 `trafilatura` 畸形页兜底、诚实极简输出契约、显式 Grok 原生搜索（总源数达 320）、`ego-search` Tier-0 直取与 AI 网页并发检索、五语设置页及 Windows 跨平台加固。

**关键变更**：
- **DSH 情报工作台、领域包与热点关注雷达**：工作台升级为「快速搜索 / 深度研究 / 广泛研究」正交检索，内置通用、科研学术、行业与公司、科技与开发、体育赛事五套垂直领域包（支持用户自定义覆盖），结果卡片展示三级证据口径徽章；新增双视图内嵌原生会话与前端流式渲染优化；整合每日热点、持续关注雷达、资料档案库与对比分析，原有定时关注自动迁移收敛为统一主题调度，设置页压平为清晰分区并全面去黑话。
- **DSH `0.3.0-rc.2` 适配与 CUA 协同**：完成 DSH `0.3.0-rc.2` 兼容与并行工具调用适配；新增 `argo mcp inject|undo|status --cua`，支持在不改动既有 `argo` 配置的前提下接入 DSH 自动电脑操作（CUA）伴随服务。
- **`selectolax` 极速解析与 `trafilatura` 畸形页兜底**：HTML 搜索结果解析与反爬检测优先使用 `selectolax`（Lexbor），实测 SERP 解析提速 16.6–17.3 倍、大页链接检测提速 22.9–34.5 倍，随 `fast` 加速档分发并纳入 `argo runtime` 探针，未安装时自动回退 BeautifulSoup；新增 `trafilatura` 仅在主路抽取为空时兜底救回畸形 HTML 正文（可用 `ARGO_TRAFILATURA_FALLBACK=0` 关闭），正常页面零额外开销。
- **诚实极简契约与显式 Grok 原生搜索**：全链路清零错误占位返回，统一输出 `outcome`（`ok`/`empty`/`partial`/`error`）与 `truncated` 信封头；`SKILL.md` 进一步瘦身 10.5%（7368 → 6591 字符）。合入社区 PR 新增显式 `grok_x` 与 `grok_web` 原生搜索（总搜索源达 320 个），仅显式指定时调用，不影响默认免费自动路由。
- **核心热路径提速、预算与安全加固**：DSH 插件首帧秒显并按需加载附属模块，启动零阻塞 I/O；原生快入口将稳态缓存命中耗时从 54.9–67.8 ms 降至 2.95 ms；路由与选源热路径会话级缓存收口；网页抓取缓存前置并补齐 `fetch --verify`；总墙钟预算跨线程共用不再超支；脱敏失败改为 fail-closed 拒绝输出未脱敏原文。
- **`ego-search` Tier-0 直取与 AI 网页并发检索**：新增 GitHub / Wikipedia / npm / StackOverflow / HackerNews / HuggingFace 免浏览器 Tier-0 结构化直取（失败自动降级浏览器），支持 26 个搜索/垂直站与 11 个 AI 网页平台并发检索、多端共识排序与 `--compact` 紧凑输出，同时代码量精简超 50%。

---

## v2.26.0

**定位**：选源代数默认转正与冷启动探索、全车道声明式抓取与 Crawl4AI 云渲染、正文双轨与自适应爬取停机、Schema 驱动抽取、免登录 X 搜索、研究引用双率与 Daemon 默认自启。

**关键变更**：
- **免登录 X / Twitter 搜索（`x_nitter`）**：新增免登录 Nitter 搜索通道，无需 Cookie 或密钥即可直接检索 X 公开内容，并支持多实例自动回退。
- **Crawl4AI 云渲染与全车道 Host 记忆**：抓取降级链接入 Crawl4AI 云端渲染（配置 `CRAWL4AI_API_KEY` 后默认开启，可用 `ARGO_FETCH_CRAWL4AI=0` 关闭）；Host 级车道记忆扩展至 L1–L3 全车道并按成本排序云渲染车道，强风控或 SPA 站点二次抓取由多级试探降至单次直跳（基准对比：171.3 ms / 3 次调用降至 64.6 ms / 1 次调用，耗时 -62.3%）。
- **正文双轨交付与爬取自适应停机**：网页抓取默认并行产出净化轨 `content_fit`（`ARGO_FETCH_DUAL_TRACK=1`，去目录与样板块，与 `--focus` 查询聚焦正交）；`argo crawl` 带 `--question`/`--query` 时按批信息增益自动停机，避免无效深爬。
- **Schema 驱动结构化抽取**：`argo extract` 新增 `--schema-file` 与 `--describe`，支持按 Host 缓存并在连续未命中时自动停用回退；普通 `fetch` 命中同 Host 已缓存 Schema 时自动零额外开销挂载 `structured` 字段。
- **研究引用双率与独立一手簇覆盖**：深度研究与广泛研究新增引用召回率与引用精确率双指标；主题覆盖度改为按独立一手来源聚类判定，避免多条同源转述虚高覆盖等级。
- **选源代数默认转正与路由精度修复**：`ARGO_ROUTER_V2` 默认切为 `on`（保留 `shadow`/`off`），`ARGO_SELECT_UCB` 默认开启 `0.10` 防止新源冷启动饿死，新增 `argo stats router-shadow` 查看新旧顺序差异，并保护领域主源不被挤出前二。路由决策缓存支持改后自动失效；修复城市名与「景点/名胜/地标」误锁地图路由、语义命中源未前置等问题；`finance` 与 `legal` 长查询自动启用字段加权 BM25 相关度。

---

## v2.25.0

**定位**：并发 MCP 与缓存全链路提速、确定性并行广泛研究与多预设、空气质量实测卡片与 DOI 引用图谱、跨平台本地稀疏索引及 Windows 跨平台修复。

**关键变更**：
- **空气质量实测卡片与 DOI 引用图谱**：空气质量问法（如「北京空气质量」「air quality Beijing」）改走免认证 Open-Meteo 空气质量实测卡片，直接返回当前 PM2.5、PM10、美国 AQI 与欧洲 AQI，天气查询仍走原天气路由。带 DOI 的学术问法（如「10.1038/nature12373 被谁引用」）展开为 5 条紧凑卡片（总被引次数 + 最新施引与参考文献样本），并自动通过 OpenAlex 与 Crossref 并行补齐论文题名。
- **确定性并行广泛研究与四套预设**：新增 `argo wide-research run` 与 MCP `argo_research(mode="wide")` 确定性多轨并行模式，无需 LLM 往返即可并行完成多轨取证，内置 `industry`、`tech`、`academic`、`general` 四套预设，支持法定人数慢尾剪枝、自动补漏、inline 正文渲染及可选 Markdown / HTML 持久化。DSH 插件的 `wide_research` 工具支持 `execution_mode="fast"`，无需配置子代理即可直接运行。
- **跨平台本地稀疏候选索引**：本地检索（`local-seek`）引入纯标准库轻量稀疏候选索引（不存正文），覆盖 macOS、Linux 与 Windows，大幅加快全新冷词检索，同时追踪子目录与文件新鲜度，遇到文件修改、单文件目标或未全量覆盖时自动回退 ripgrep 保证零假阴性。
- **并发 MCP 多路复用与缓存 / 守护进程提速**：MCP stdio `tools/call` 升级为 8 线程并发派发（本机实测 6 路 120 ms 并发调用从 >=720 ms 串行降至 126.4 ms，5.70x），热重载前自动排空在途请求；DSH 插件移除串行队头阻塞，单请求超时不再连坐同连接健康并发请求，并为进程内 L1 缓存补齐深拷贝隔离与取消信号隔离。热态缓存命中从 0.804 ms 降至 0.0044 ms，重复未命中从 2.361 ms 降至 0.0040 ms（支持 WAL 跨进程失效感知），`bin/argo-fast list-engines --json` 从 38.99 ms 降至 2.76 ms。
- **MCP 权限收口与搜索后处理优化**：MCP `tools/call` 与 `tools/list` 保持同一白名单门禁，未通过 `ARGO_MCP_TOOLS` 显式开启的隐藏工具一律拒绝；搜索后处理将硬过滤前移至 top-k 截断之前、路由改为批量配额快照读取，数值印证支持带货币前缀的等价量级单位换算（如 `¥10000万` 与 `1亿元`）。
- **Windows 跨平台修复**：修复 Windows 原生路径反斜杠在 MCP CLI 命令解析中被吞（Issue #68 / PR #71）、冷却状态读写竞争（Issue #67 / PR #70）、`ARGO_LOCAL_SEEK_ROOTS` 盘符被错误拆分（Issue #66 / PR #69），以及 DSH 插件在 Windows 下的 MCP 管道有界关闭与 UTF-8 自定义源调用（Issue #64 / PR #65）。

---

## v2.24.0

**定位**：缓存与冷启动更快，隔离源退出自动组合，可在仓库外接入自己的源。

**关键变更**：
- **缓存调用与冷启动**：守护进程已在跑时，DSH 插件缓存搜索中位数从 91.48 ms 降到 0.37 ms，clarify 从 41.12 ms 降到 0.33 ms。空白状态目录上的 clarify 从 549.6 ms 降到 42.1 ms。MCP 一次往返从 72 ms 降到 34 ms。冷启动装载引擎从 73.60 ms 降到 25.04 ms。`ARGO_BIN`、管道标准输入或 `ARGO_NO_DAEMON=1` 时退回普通进程。可选客户端用 `cc -O2 -o bin/argo-fast bin/argo-fast.c` 编译；热态 `list-engines` 从 64.50 ms 降到 2.53 ms。不编译则命令行行为不变。
- **隔离源退出自动组合**：连续契约失败后被隔离的源不再占自动组合的位置，也不从补位或空结果回退里回来。路由缓存指纹包含隔离集合。实测隔离一个源后组合长度不变，空位由其他可用源补上。
- **仓库外的自有源**：用户引擎目录（`ARGO_USER_ENGINES_DIR`）优先于随包规格，并进入配置指纹。`argo engine add --from-mcp` 与 `--from-curl` 可起草源，认证头换成占位符。合成源默认只接受 `--engine`。DSH 插件可增删试跑，并列出宿主上的其他 MCP 服务且不打印密钥。Antigravity 识别为 MCP 客户端。
- **锁版运行环境**：命令行与 MCP 启动优先随包锁版环境，其次 uv 托管环境，再是兼容 Python。隔离目录实测从模拟的 Python 3.9 升到带加速包的 Python 3.14（首次 5.66 秒，之后 26.39 ms，缓存命中 0.11 ms）。`ARGO_NO_MANAGED_VENV=1` 关闭自动建环境。`ARGO_PYTHON` 仍优先。npm 包带上 `.python-version`。`argo runtime --json` 打印选中的解释器。
- **路由与本机搜索**：「在哪方面」「在哪买」「在哪查」不再进入地点组合；写明地理单位的问法仍走地点。提前结束把结果清空时，先补跑被跳过的同域源。概念向量扩展删除，实测有效的领域词对并入中英对照表：工程词命中仍为 16、MRR 从 0.4704 升到 0.6014，领域词仍为 10 条命中、MRR 0.5667。
- **排序更快且顺序不变**：120 条结果上相关性计分 3.041 ms 降到 1.211 ms，通用五维精排 6.663 ms 降到 4.294 ms，学术域 8.166 ms 降到 5.810 ms。堆砌分逐位相同。到不了交付顺序的抛光步骤已去掉，`rank_method` 不再追加 `+tfidf`。没有观测时选源仍看先验；观测变多后实测权重升高，不再在第 3 条处跳变。
- **安全与默认**：`http://[::1]:端口` 视为本机回环，`.localhost` 视为本地。macOS 同时具备 `swiftc` 与 numpy 时本地图片检索自动打开（`ARGO_LOCAL_IMAGE=0` 关闭）。语义证据在已有通道密钥时运行，没有密钥则安静。已运行的守护进程空闲后最多每 24 小时探活一批公开源。随包核心从 117,894 行减到 58,719 行（−50.2%）。离线评测与静态检查脚本迁到 `tools/eval/` 与 `tools/lint/`，日常 `argo` 命令不变。

**默认关闭开关与兼容说明**：不再读取 `ARGO_CONCEPT_ROUTER`、`ARGO_TFIDF_RERANK`、`ARGO_RELEVANCE_V2`、`ARGO_COMPLETENESS_V2`。配置里的 `execution.budget` 与顶层 `output` 自 v2.0.0 起无读点，本版删除。`ARGO_NO_MANAGED_VENV=1` 与 `ARGO_NO_DAEMON=1` 可关回对应快路径。

---

## v2.23.0

**定位**：抓取按全文评分并隔离窗口外注入，行业研究两端输出同一份离线报告，fast 档缩短尾等待。

**关键变更**：
- **抓取按全文评分，窗口外的注入进不了存档**：长文按同一次抓取的全文评分。交付窗口缩到 80 字时，合格页的分数会从 0.91 掉到 0.28 并被标成不合格，现在不会。放在交付窗口之后的注入不再写入正文存档，按偏移回读也读不到；检测器自己出错时改为隔离，不再把原文标成合格。约 1.6 万字的干净正文，写存档多约 13.5 毫秒。维基的编辑控件不再进小节标题（用合成维基页面核对；当时没能打开真实维基页）。抓取缓存代数升到 v3，以前按短窗口裁过的缓存会重新抓。`argo fetch --max-chars` 的正数最小交付 500 字，与工具调用的下限一致；`0` 仍表示不截断。80、500、0 三个值用真实子进程核对过。
- **行业研究在命令行和 DSH 插件上是同一套预设**：`argo-wide-research --preset industry` 两边都走四条轨道。缺证伪或没写清数量口径时，结论上限是 medium；写全则保持 high。`--write-html` 写出一份离线页面，并转义脚本标签。插件的轨道、警告编号和页面字节与命令行报告一致。
- **fast 档少等慢源，YAML 更短**：fast 档没单独设置 `ARGO_STRAGGLER_GRACE_S`、且仍是默认尾等待时，已经有可交付结果之后的等待从 1.5 秒改为 0.5 秒。auto 和 deep 仍是 1.5 秒。这是排期等待，不是一次线上搜索的条数对照。`argo search --yaml` 在 8 条真实查询上平均从 3604 字节降到 2713 字节（−24.7%），结果可以带上来源层级：primary、news、community（该样本 40 条里 30 条有层级）。
- **语义证据可以改走 SubQ Snap，默认不变**：默认仍是 gemini。把传输设为 `subq` 并提供 `ARGO_SUBQ_API_KEY` 后走 SubQ Snap。记录中的探针集上，标签与原有降级通道接近，区分度最好的一组是 0.944 对 0.018，无关条目 0.998，单条延迟 0.65–1.07 秒，这条通道的输出不按聊天计费。classify 传输需要付费密钥，匿名调用仍返回 HTTP 403，不显式选择就不会走。
- **本地大纲只在语法工具真能跑通时启用**：本地代码大纲可以按语法展开、给目录做摘要，并保持围栏里的 Markdown 不被拆开。语法工具要有一次真实大纲调用返回可解析的一行，才算可用。帮助信息退出码为 0 不再够用。
- **DSH 追问、源探测和更安静的启动**：追问历史会补上宿主要求的消息来源，裸的助手轮次不再让回放抛错（Issue #63）。空白历史会先去掉，再保留最近 6 轮；流式报错保留模型名，不再退成 unknown。旧请求的收尾不会清掉新搜索的加载状态。搜索结果、消息和宿主槽位的边界有契约测试（结果形状做了 300 次对照）。Hacker News、Wikipedia、Open Library 的公开源存活探测 3/3 通过。分层排期对 316 个源的覆盖有测试；付费源的真实联网探测这次没跑。发布用的坏例计数只统计改代码能修的根因，上游网络、配额和限流另列；同一引擎同一天的熔断快照只记一条。缺少 PyYAML 时同一次运行只提示一次，并继续用内置默认配置。源生命周期命令的输出本来就是 JSON，去掉了不改变输出的 `--json`。模板命令最多等 120 秒。

---

## v2.22.0

**定位**：默认开启零额外网络开销的双遍对比重排、搜索结果接入 fail-closed 内容安全门禁与句级语境降级、多轨深度研究补齐引用句绑定与来源独立性双门禁，并收口熔断自愈与日志默认隐私脱敏。

**关键变更**：
- **默认开启进程内双遍对比重排（`ARGO_LOOP_RERANK`）**：在现有相关性精排之上新增零额外网络 I/O 的双遍对比精炼，经公开人工标注集（BEIR 285 条 qrels）实测 **6/6 组全正增益**（通用搜索最高 **+3.70 pts nDCG@10**，学术域在 BM25 之上再涨 **+2.08 pts**），单次查询额外耗时 **< 1 ms**；保留 `ARGO_LOOP_RERANK=0` 逃生开关可随时回退单遍精排。同步清理已证伪的旧开关 `ARGO_ADAPTIVE_TAIL`，并在 DSH 插件配置中同步替换为 `ARGO_LOOP_RERANK`。
- **搜索结果内容安全门禁（fail-closed）与句级语境降级**：搜索结果的标题、摘要与概要统一过内容安全门禁，并配套「文本即数据」执行守则；命中威胁时替换为清洗文本并标记 `content_quarantined` 及 `content_quarantine_reason`（明确区分真实威胁与检测器异常），检测器缺失或异常时默认 fail-closed 隔离占位，避免原文漏放。新增按命中所在句判定的语境降级，安全文章、协议定义与 `.env` 配置教程不再被误杀，同时拦截同句转述与包装指令绕过。
- **多轨深度研究双门禁（引用句绑定 + 来源独立性审计）**：`argo-wide-research` 新增可选引用句绑定门禁（`--cite-bind`）与默认开启的来源独立性审计，CLI 与 DSH 插件双端规则统一。可拦截悬空引用、伪造数字与引号错配并自动降级证据上限，并自动聚类转载稿与中英文通讯社电头，避免「多站同稿」被误判为独立交叉印证；兼容圆括号/全角/分号引用写法、千分位逗号、百分号、英文量级与数字区间。
- **熔断器自愈、调度归因分流与日志默认隐私脱敏**：修复半开态探测返回空结果未关闭熔断导致引擎长期卡死的问题；搜索归因将调度跳过（熔断冷却、缺密钥、预算耗尽）与真实引擎失败分流，结果字段稳定完整；使用日志升级为 schema v2 并默认自动脱敏邮箱、手机号、身份证号、长订单号、本机路径用户名与带凭据链接（脱敏失败时 fail-closed 拒写原文），评测流量自动隔离不污染日常日志。
- **缓存降级、五语文档与测试补齐**：过期技能目录刷新失败时自动降级沿用旧缓存；五语 README 补充端到端工作流与一键安装说明；修复已发布版本致谢倒查边界，并找回此前未被收集的 20 条单元测试且加装结构门禁。
- **致谢**：感谢 `@Cursor` 与 `@Claude Code` 参与深度研究门禁、内容安全加固与回归测试覆盖。

---

## v2.21.0

**定位**：预算闸全链路收口、学术与医学域默认开启语料级 BM25、研究包按问法分阶段早停，并补齐 Official MCP Registry 发布所需元数据与 DSH 插件跨平台稳定性。

**关键变更**：
- **预算闸从连接层到子进程全链路收口**：单次引擎调用、HTTP 多跳重定向、连接池复用、RSS 种子、curl 回退、解链与反搜图、JS 挑战重试、本地检索双段回退、变体召回波与 MCP stdio 交换统一共用同一份只收紧不放宽的墙钟预算，彻底消除扇出或超时引擎将单次搜索拖慢数倍的问题。
- **学术与医学域默认开启语料级 BM25（`ARGO_RELEVANCE_BM25`）**：在公开人工标注集（BEIR）上实测，学术摘要池 **SciFact +17.8%**、医学摘要池 **NFCorpus +2.3%**，通用网页域维持默认关闭以守住既有排序稳定性；支持通过 `ARGO_RELEVANCE_BM25=1/0` 显式覆盖。混合分同步受堆砌惩罚与核心锚点门禁保护，实测堆砌页不再反超正常论文，无锚点噪声页被压回低分段。
- **研究包按问法分阶段与早停**：`argo research` 支持按问法类型分阶段执行，比较类问题自动补充后置反证包，在两份独立一手源达成一致或预算耗尽时提前止损；当正题未拿到一手证据时，不再错误跳过后置反证阶段。
- **新增 2 个免 Key 数据源（`youtube` / `appstore`）**：引擎库增至 **316 个**，补齐视频检索与 App Store 检索免密覆盖。
- **增量差集验货、`next_actions` 与统一不可信边界**：搜索、正文抓取与研究包（CLI 与 MCP 路径）统一附加 `content_trust: "untrusted"` 并清洗边界标记；高后果查询与已知 URL 分流自动返回下一步 `argo fetch` 指令（`next_actions`）；新增增量差集验货（`grounding_delta`）识别空洞复读页。
- **财经路由免地名劫持与策略感知缓存**：含地名的公司名（如宁德时代、北京银行、上海机场）不再被地理 POI 源抢占财经组合位，实测「宁德时代 三季度 毛利率」由 **1 条行情快照 → 5–8 条行情与研报资讯**；组合缓存键升级为配置内容、外置引擎声明与关键开关的摘要指纹，改配置或切开关即刻生效。

---

## v2.20.0

**定位**：本版零新增数据源，重心从能力扩张转向底层的可用性与可靠性，并确立「如实上报」原则——截断、失败、空结果必须如实标注，不再静默降级。

**关键变更**：
- **搜索稳定可用**：必败引擎自动跳过，同口径实测 **32.7 秒 / 0 条结果 → 0.6 秒 / 5 条结果**；熔断引擎按每日封顶的阶梯自动恢复，不再有整小时级的恢复盲区（修复前实测有引擎卡死 19 天）。
- **配额更经济**：余额耗尽逐级退避（24 小时封顶），充值后自动恢复、换新 Key 立即生效；付费源无 Key 不再占用候选轮次。
- **隐私进一步收紧**：搜索用量日志由「只脱敏查询词」升级为「全记录脱敏」；密钥文件跨平台可靠读取（Windows 记事本 BOM 不再吞首键）；本地检索硬拦截密钥与证书类文件。
- **深度研报更快更诚实**：掉队源达到法定多数后截断，不再拖垮整体；交付更小；新增显式 Unresolved 章节，拿不到的维度明说；停滞误报修正。
- **正文提取完整性**：官方文档、PEP、教程类页面的开头小节与短节不再被当噪音丢弃（重点页实测提取量 **×1.25–×2.96**，全部对照页无一变少）；超 2000 字长文自动归档、断点续取。
- **如实上报与社区**：失败子查询与真无结果区分并透传脱敏错误（外部 PR #59）；发布说明新增外部贡献致谢门禁（感谢 @antonio-amore-akiki、@OMSociety）；五语 README 顶部新增面向 Agent 的多环境速览块。

---

## v2.19.0

**定位**：Agent 紧凑 YAML 输出（体积再降 40%+）+ 零依赖本地代码检索精度与一跳效率跃升 + 本地表格 SQL 分析 + 热榜与 DSH 插件稳定性加固。

**关键变更**：
- **跨词与连写符号精准直达**：开启本地索引加速（`ARGO_LOCAL_FTS=1`）后，用自然空格词组也能直接搜到驼峰或下划线命名的代码定义，同口径实测从「0 命中」提升至 **0.55 ms 内 Top-1 精准命中**，常规代码与文档检索耗时平均降低 **10%–23%**。
- **核心定义优先**：多文件命中时自动识别并置顶核心定义文件，减少测试文件与顺带提及的干扰（默认开启，可设 `ARGO_SEEK_GRAPH_PAGERANK=0` 关闭）。
- **一跳直达代码块边界**：`local-seek` 新增 `--block` 参数，单次搜索即可直接拿到所属函数、类或章节的起止行与签名，将原本「先搜行号、再查大纲」的两步操作合并为一步，**调用轮次减半，耗时降低 47.5%**。
- **更精准的代码结构搜索**：`local-seek --structural` 升级语法级识别，显著减少注释与字符串误报（本机安装 `ast-grep` 后自动生效，未安装时自动无缝回落），并修复无匹配或报错时 `--json` 输出格式异常的问题。
- **本地表格与图片能力扩展**：新增 `argo table` 只读 SQL 表格分析与 PDF 抽表联动；本地图片检索（需设 `ARGO_LOCAL_IMAGE=1` 并先运行 `argo local-image index <目录>` 建库）升级文字与缩图检索体验。
- **紧凑 YAML 输出模式**：`argo search` 新增 `--yaml`（及 `--format yaml`），在完整保留所有结果、出处链接与质量信号的前提下，实测输出体积比 `--agent` JSON **再减少 39.8%–46.7%**；原有 `--agent` / `--json` 管道保持完全兼容。

---

## v2.18.0

**定位**：Agent 入口收口 + 统一 URL 分发 + `local-seek` 精读与工作台直连 + 社区 4 项 PR 合入（源 313→314）。完整吸纳社区贡献者 `@OMSociety`（山海学社OMSociety）的 PR #52、#53、#54、#55 并保留原始提交署名。

**关键变更**：
- **社区贡献合入（感谢 `@OMSociety`，PR #52/#53/#54/#55）**：
  - 知乎指定回答精确抓取（PR #54）：`argo fetch` 与 MCP 支持读取已核验展开正文与开放平台游标分页摘要回退（`--answer-offset` / `answer_offset`），保留 `--offset` 切片语义并拆出 `scripts/fetch_cli_output.py`
  - X 关键词核验检索与单帖补读（PR #55，源 313→314）：新增 `twitter_cli` 社交源与自动选路、`from:` 与时间窗精确核验、`twitter_syndication` 单帖临时失败回退 FxTwitter 并校验 ID，MCP 同步暴露 `platforms` 与 `engine_outcomes`
  - `--fields agent` 保留图片元数据（PR #52）：`search_output.py` 白名单补齐 `author`、`tags`、`similarity`、`image_url_preview`
  - DSH 工作台状态锁目录修复（PR #53）：`acquireStateFileLock` 创建锁前先 `mkdirSync` 父目录，并发测试隔离至临时目录
- **Agent 入口与统一 URL 分发**：新增 `--agent` 单开关与 `--intent` 意图路由（`intent_router.py` + `engines_boost` 真实选源 + `--envelope` 冲突 Fail-Fast）；新增 `fetch_dispatch.py` 统一分发微信、推文、arXiv 论文与 PDF（空正文 PDF 显式失败），升级分层 `--help` 与 `S_ISSOCK` 管道兼容
- **`local-seek` 与工作台直连**：`local-seek` 拆出 `seek_inspect.py` 与 `seek_git.py`，新增 `--outline` 行跨度、`--symbol-body` 符号直读与零命中 `handoff_hint`；DSH 工作台直连 `--intent`、`/argo/api/local-inspect`（带路径沙箱）与 `/argo/api/note-study`，加固 Windows/EPIPE 跨平台 I/O
- **质量与工程门禁**：补齐源头错误分类、HTTP 状态码归因与全模式配额预检；新增开关默认值对拍门禁（`test_switch_defaults_gate.py`）与 L2 变更感知增量选测（`scripts/affected_tests.py`）；快门禁扩展至 83 项

**默认关闭开关**：`twitter_cli` 按运行环境凭据按需启用

---

## v2.17.0

**定位**：机制收口 + 登录态与证据锚定升级 + 查询原生下推 + 工作台热榜与安全加固。把 v2.16.0 之后的点状修补收敛为硬机制约束：新增 `helve` 付费源（源 312→313）、落地查询操作符原生下推与登录态四态防抖/CDP 网络流捕获、统一 `ego-search` 与主仓登录态词表单真源、上线工作台每日实时热榜与零 LLM 兴趣重排、落地 TCP 回环围栏与快门禁 4 片并行。

**关键变更**：
- **新源与画像治理（源 312→313）**：按 `paid + explicit_only` 纪律纳入 `helve` 搜索源（基于外部 PR #50，感谢 Owen Gallagher / `@helve-dev-mcp`）；补齐 18 个源的域画像并建立空画像棘轮（`AUTO_EMPTY_PROFILE_BASELINE=182`），新增非 `explicit_only` 源空画像直接红灯；OpenAlex 证据链接改 DOI 直链并完善摘要拼接；4 源补齐 `item_upstream_authority` 透传
- **查询原生下推与引擎可靠性**：`query_operators.py` 落地引擎原生参数下推（含 Tavily 原生 `language` 下发）；`engines_fields.py` 收敛 body 模板 `nan`/`inf` 序列化唯一出口；打通熔断超冷却探测恢复环（`route_combo.py`）并新增 `engine_fingerprint.py` 环境指纹自愈与健康回归差分
- **登录态治理与双套单真源**：`browser_auth.py` 与 `chrome_cdp.py` 落地登录态四态防抖与 CDP 网络流捕获；`ego-search` 新增 `pacing.py`（无守护 OS 文件锁跨进程槽位、同站节奏锁与站点级终态冷却）与 `site_profiles.py`（Cookie 探针与静默限权判定），并收敛至 `engine_states.py` 登录态词表单真源（含 `ImportError` 兜底对齐测试）
- **证据锚定与新源发现**：新增 `evidence_grounding.py`（NFKC 折叠、≥3 位防编造数字门禁、近实体窗口锚定与 sha1 摘录哈希）接入 `numeric_verify.py`；`research_gates.py` 新增覆盖高水位线停滞传感器；`argo engine add` 新增 `--probe-domain` / `--from-har` / `--discover-gaps` / `--verify-draft` 隔离子进程烟测与 HAR 脱敏
- **DSH 插件与工作台**：对齐 DSH `v0.2.2-rc.5`（含路由感知 `web_search` 装饰器、HMR 重注册修复）；新增工作台每日实时热榜、零 LLM 兴趣重排与顶栏更新时间选择器（含失败不盖章与跨进程锁防互踩）；新增 `route-guard.js` TCP 回环安全围栏与 `PanelBoundary` 容错边界；移除冗余联网模式开关（净瘦身 538 行）并拆出 `workbench-search.js` 守 1,000 行门禁
- **工程门禁与对外证据图**：取消 `# skip` 豁免层（加反向断言拦截），快门禁改 4 片并行并补齐 `sub-skills/ego-search/tests` 与全量 136 项 DSH 插件 Node 测试；出口门禁扩至 `sub-skills/`；新增发布说明纯净性门禁；`assets/readme/hero.svg` 与 `proof-routes.svg` 改为由 `scripts/gen_readme_art.py` 数据驱动生成并接入发版校验

**默认关闭开关**：无新增（`helve` 为 `explicit_only` 付费源；`--probe-domain` / `--from-har` / `--verify-draft` 为按需显式调用）

---

## v2.16.0

**定位**：DSH 插件搜索工作台 + 直调 4 阶段查证管线 + `linux.do`/Keenable 信源扩展 + 并发状态机收敛。在 CLI 与 MCP 之外补齐浏览器端可视化搜索工作台，接入 `local-seek` 本机检索与首页自适应推荐，并系统性收敛缓存、熔断、配额与抓取并发路径。源 311→312。

**关键变更**：
- **DSH 插件搜索工作台（Argo Workbench）**：新增工作台界面（全网搜索 / 热点分析 / 深度研究 / 本机检索 / 定时搜索），支持首页自适应推荐词条、五大特定主题卡片（真假核验 / 选型对比 / 学术文献 / 插件评测 / 本机检索）与「左文右证」双栏核验视图；后端去 MCP 化直调 `bin/argo` CLI 四阶段查证管线并补齐 launchd PATH 兼容
- **新源与抓取优化**：新增 `linux.do` 社区源（RSS 热帖池 + 本地过滤）；激活 `keenable` 免费通道（10 万次/月）；Jina Reader 改为「有 Key 用 Key、无 Key 兜底」并拆模块；TheSportsDB 裸实体名强命中早停、瞬时错误单次重试与 `sports_search` 相关性保底
- **路由与排序接线**：`QDII`/外管局词表纳入 `fund_query` 与 `financial_news`；`route_combo.py` 接入 spec 的 `recommended` 优先与 `latency_ms` 升序排序；`route_policy.py` 新专源被自适应重排挤出预算窗口时同样进 `must_keep` 保底（2026-09-16 wallstreetcn 实测缺口，随本版入库并补契约测试 `TestSqueezedNewSourceStillPinned`）
- **缓存与并发状态机收敛**：缓存 schema bump 自动自愈旧库；`config_cache.py` 规范化 `config_path` 槽位并收紧过期回收（3 天 / 临时目录 24 小时）；`cache_hit` 写入内部使用账；`circuit_breaker.py` half-open 30s 单探测门控、`quota.py` RLock、`fetch_v3.py` 身份锁与 `file_lock`、`runner.js` 异常定时器清理、`single_flight.py` 覆盖 `BaseException`；UA/mailto 单源化门禁
- **子技能与升级体验**：子技能 7→5 收敛并统一 `argo seek` 入口；新增 `docs/UPGRADE.md` 与 `install.sh` 重启提醒

**默认关闭开关**：无新增

---

## v2.15.0

**定位**：知乎全链 + 证据层权威透传 + MCP 连接器 + 路由零基域评分。把「路由命中之后」的能力做厚：证据层拿到上游权威档、无 key 用户走本地语义兜底、任意 MCP server 声明式接入为搜索源；同步还掉一批工程债（裸吞棘轮 187→160、运行时状态补生命周期、单真源收口）。源 304→311，域 306→313。

**关键变更**：
- **知乎全链**：`zhihu_questions`/`zhihu_kb` 接入、问题自动下钻与精选回答摘要、Keychain 凭证自省、点赞质量加权、画像推荐与合成 snippet 修复；上游 `AuthorityLevel` 解析并经 `upstream_authority` 全程透传
- **证据层 authority 透传（方案C）**：`compute_credibility` 读结果行 `upstream_authority`（回落 `authority_level`）挂 `credibility.authority.upstream_level`——只透传不赋权，selection/final 逐位不变（测试锁死）
- **无 key 语义兜底**：Gemini Decision 三级阶梯最后一级落本地启发式（CJK/日韩 2-gram、同句极性窗口）；JEV 改内置本地高精度判定，清退过度评测包袱
- **MCP 通用连接器**：`type: mcp` 适配器（stdio 换行帧 / Streamable HTTP JSON-RPC+SSE 双传输，内容层声明式：JSON 走标准 output_map、纯文本走分块正则），首接 `grepapp_mcp`；HTTP 出口统一 `http_open`（egress 门禁）
- **路由零基域评分**：域评分声明式下放、多语种概念表与脱敏遥测飞轮；标注路由集 13/13
- **研报链路**：单文件标准化落盘、资产化与上游结构自愈、excerpt frontmatter 修复、去重收敛
- **工程还债**：宽吞异常棘轮 187→160；运行时状态补生命周期（墓碑+观测）；`docs/LEDGERS.md` 统一台账真源；无时间窗搜索不再全量解析 307 份 spec；占位符白名单 fail-closed + 前向授权门禁；CLI 子进程 env 最小化；settings 页无 fd `/dev/tty` 阻塞修复；软链直连安装下 schemastery 面板修复
- **修复**：mp.weixin 专用分支移到 robots 闸前（原闸门顺序使其 100% 不可达）；MCP 可选参数显式 null 炸 TypeError；cn_ai_news 迁 AIHOT v1（issue #49）；fxtwitter 搜索端点复测恢复；五语 README 计数与死链清理

**默认关闭开关**：新增垂类源（`ai_labs`/`eng_blogs`/`cisa_alerts`/`lobsters`/`zhihu_questions`/`zhihu_kb`/`grepapp_mcp`）均 `explicit_only` 不占自动路由预算，点名调用（如 `argo search "..." --engine ai_labs`）；`grepapp_mcp` 带 `synthesized: true` 标记（人工确认后摘除）；语义兜底本地启发式为最后一级自动降级，无需配置。

## v2.14.1

**定位**：信源架构精简 + 免认证新源接入 + MCP 3+1 收敛 + 安全脱敏与 Release 瘦身。用奥卡姆剃刀做架构减法，退役历史专用胶水并消减专用构建器；收敛极简 MCP 核心工具面以对齐 MaaS 规范；新增 Hugging Face、Maven、NuGet 等开发者免认证开放数据源；落地全链路输出脱敏与轻量 Release 打包。

**关键变更**：
- **JEV 硬截止失效（P0）**：`_classify_jev` 用 `with ThreadPoolExecutor(...)`，退出时 `shutdown(wait=True)` 会把 `as_completed` 超时后仍在跑的请求全部 join 完——实测 sleep 3s 的任务让整轮耗时 3.01s，1.2s 硬截止形同虚设，且因结果全 None 退化成「语义层未开启」。改为显式建池 + `shutdown(wait=False, cancel_futures=True)`
- **`sanitize_schema` 是死代码（P0）**：aedee08 逐条手工删掉 19 个工具的非标注解，但 tools/list 与 DSH 派生两条出口都没调净化函数。新增 `sanitize_tool` 并挂到 `mcp_transport.handle_rpc` 与 `gen_native_tools.build_native_tools`，重新生成 `native-tools.mjs`
- **脱敏出口不全（P1）**：`secret_guard` 只在 `search_cli` 一处接线，而 MCP 是「结果交给 Agent 与 LLM」的那条路。`_ok` 覆盖成功分支，错误分支、surface 工具与兜底 except 仍是裸 return；`--list-engines` 在 search 之前 return 也走不到文件底部。在 `handle_rpc` 的 tools/call 边界统一再兜一层，`--list-engines` 补脱敏出口
- **阶段2 加权没落到排序分（P1）**：`+0.20/+0.15/-0.10` 只改 `_record_verify` 新建的 `verified` 展示副本，而下游 `reorder_by_evidence` 读的是 `results` 原始行的 `post_fetch_absorption`。按 URL 定位原始行同步写回
- **`argo_search(domain=social)` 软别名丢旧参数**：`platforms`、`mode`（含 `sentiment` 与 `social-sentiment` 双写法）、`num` 与 `max_results` 原样进来却不读，会静默退化成默认值；schema 的 `mode` enum 补入 `sentiment`
- **文案与工具面漂移**：`initialize.instructions` 仍写 `argo_local_search` 并描述旧的 19 工具面，改为与 `CORE_TOOL_NAMES` 同源并补回「内建 topic、不调外部 skill」；`mcp_tools` / `mcp_server` 文件头、`references/operations.md`、`docs/MCP_SETUP.md`、`references/usage.md` 五处「三件套」改为「CORE 4 个正交集」
- **快门禁扩容**：`scripts/pre-commit` 从 25 份补到 34 份 pytest，新增覆盖 MCP 工具面、MaaS 兼容净化接线、输出脱敏、JEV、解析器漂移诊断、智能推断与本地意图
- **新增 `test_agents_md_precommit_file_count_matches`**：AGENTS.md 里的 pytest 文件数是纯手写的，改了清单忘改文案不会变红；现按 `pre-commit` 实际清单对拍，两个方向（文案写错、清单变更）都验证过会红
- **去掉运行时源码包**：`build_release_assets.sh` 不再产出 `argo-v<ver>.tar.gz`。GitHub 每个 Release 页面自动生成 Source code (tar.gz/zip)，「要源码」的需求已被平台覆盖；同类项目都是 wheel + sdist 两件套。那个包服务的需求没有安装路径能触达，保留它意味着每版多约 2 MB 下载、多一处版本号同步、多一个可能与 sdist 不一致的副本
- **sdist 排除 tests/**：`MANIFEST.in` 加 `recursive-exclude tests *`。tests/ 解包后约 4 MB、占 sdist 三分之一，而 sdist 服务「从源码构建」不服务「跑测试」——想跑测试的人用 `git clone`。sdist 从 3.1 MB 降到 2.2 MB
- **校验和改为逐资产独立 `.sha256`**：不再产出合并的 `SHA256SUMS.txt`（照 astral-sh/uv 格式）。合并清单是单点，损坏则所有校验失效；独立文件可以边下边校，一个损坏不影响其余
- **新增 `tests/test_release_assets_contract.py`** 锁住以上三条，三处都做了回退验证（把旧写法加回来，对应用例必须挂）。首次写的断言漏了「带路径前缀」的变体写法，回退时没抓到，已改为正则匹配；资产总下载从 7.4 MB 降到约 4.7 MB
- **脱敏出口 fail-closed（P1，2026-11-12 评审）**：`mcp_handlers._ok` 唯一出口处 `except Exception: pass`——脱敏失败会静默放行原始 payload，是全仓唯一「吞异常产生可利用后果」的实例。改为 ImportError 即拒绝输出、`redact_data` 运行时异常同语义穿透（与 `mcp_transport` 边界层同语义），补两条负向测试
- **宽口径吞异常棘轮门禁**：新增 `tests/test_silent_catch_gate.py`——`except Exception` + 裸 `pass/continue` 全仓实测 187 处，只准减不准增（与 `test_http_attribution` 管裸 urlopen 同范式；存量每处需判断正确异常类型，非机械改动，走棘轮不走零祖父）。同批：`replay_eval` 两处 naive `datetime.now()` 落盘补 `.astimezone()`（展示字段）；static_lint 门禁五处重复全仓 `ast.parse` 收进会话级缓存
- **SKILL.md 补 explicit_only 引导**：34 个垂类强源（grep_app/openaire/feed/tracemoe 等）不进自动路由，此前零文档入口，agent 日常点不了名；补一行按名点用说明（不写死数字防漂移）
- **存根生命周期日落门禁**：退役存根（`engines_builders_batch16.py` 等）声明 `__sunset_version__` 与 `__deprecation_reason__`，`tests/test_stub_targets.py` 锁住日落版本到达时强制阻断，杜绝存根无限期滞留
- **JEV 语义深度判定黄金基准集（Evals-as-Code）**：新增 `tests/evals/golden_depth_jev.json` 固化 20 条人工标注样本；快门禁测数据集健康度与管道契约（mock 与标注零耦合），真实 Precision/Recall/F1 评测走 `tests/evals/eval_depth_jev.py` 真实模型通道（按 topic 分组、失败显式退出码），修正首版「离线 F1 门禁」的循环论证
- **系统四大台账规范与概览收敛**：新增 `docs/LEDGERS.md` 统一坏例/休眠/棘轮/配额四大台账契约；`badcase_ledger.py overview` 提供一键系统全貌输出并接入 `AGENTS.md` 路由表
- **概览与台账勘误（2026-11-12 评审）**：`overview` 的休眠数据改走 `dormant_engines()` 派生真值并暴露对账问题——首版读不存在的 `data/dormant_ledger.json` 且异常静默降级，输出恒 `count=0` 假健康，现取数失败显式 `status=error` 并退出非零；宽吞棘轮基线收口单真源 `BROAD_SILENT_CATCH_BASELINE`（门禁与概览消费同一常量，消手抄 187）；`LEDGERS.md` 真源路径列全面勘误（坏例实为 `<state>/badcase.db` SQLite、配额实为 `<state>/quota.json`、休眠为派生计算无 json、`--audit` 命令不存在）

**默认关闭**：无新增

---

## v2.14.0

**定位**：解析器层收口 + 引擎扩容 + 错题本机制落地。把「新引擎接入要手写解析」变成「声明字段即可推断」，源从 290 增到 300；把「失败可归因、经验可复用」从口号变成可执行机制。

**关键变更**：
- 修掉恢复链 L0 门控失效：`max_level="L0"` 与任何未登记值此前都通过 `_TIER.get(..., 3)` 落到最高档，放行 L3 换引擎与 L4 跨语言；现在等级词表与成本序收进 `engine_states.py`，未登记值 fail-closed 返回空计划。补 `tests/test_p0_v25.py` 两条红转绿契约。
- 抓取降级链词表与代码实际值对齐：登记 `http_mobile` / `tls_spoof` / `jina_reader` / `md_variant` / `llms_txt` / `robots_blocked` / `http_direct` / `full` 八个此前未进词表的值，修正词表写 `tls` 而代码写 `tls_spoof` 的失配；`fetch_v3` 与四个抓取侧脚本改引用常量，`is_degraded_fetch_method` 的判据集合也收进词表。
- 验证结论状态机收口：`pass/fail/skipped/error` 与阶段名 `health/quality` 由 `engine_validate.py`（产出）、`engine_admission.py`（落库）共用同一常量，消除 `skipped` 改名漏一处即静默拉黑引擎并落库的隐患；结论上限 `conclusion_cap` 三态由 Python 三处与 JS `wide-research` 共用同一词表。
- 跨侧状态词表投影：`scripts/gen_native_tools.py` 除 `NATIVE_TOOLS` 外新增导出 `STATES`（plugin / daemon / conclusionCap），与 `engine_states.py` 逐值对拍；`py_bridge.py` 的 CLI 回退分支不再写死 `running/stopped`。此前改 Python 词表不会让任何 JS 或桥侧测试变红。
- 新增机械门禁 `tests/test_state_literal_drift.py`：AST 扫 `scripts/*.py` 状态字段上下文，已登记状态值再退回裸字面量即红（含同名异义白名单与负向验证）。它与 `test_engine_states.py`、`test_native_tools_sync.py`、`test_zcode_bridge_daemon_state.py` 一并挂进 `scripts/pre-commit` 快门禁——此前改 `engine_states.py` 不跑全量 pytest 就能提交。
- 文档：`references/architecture.md` 的状态机登记表从 22 台更新到 25 台（22 台 + 3 台新登记），补三道门禁的说明。

- **坏例账本加归因层**：`scripts/badcase_ledger.py` 每条坏例入账时按证据判 `root_cause`（词表为 `scripts/badcase_causes.py`，12 个值；由该模块自行注册进 `engine_states.STATE_REGISTRY` 成为第 27 台状态机），判不出归 `unattributed` 不硬猜。新增 `root_cause_stats()` 按根因聚合出 `seen_days`（在多少个不同日期出现过）与首末日期。老库自动补列不重建——历史坏例是证据，重建等于丢掉。
- **Seen N× 升级判定**：`check` 增加 `--promote-days`（默认 3），同一根因跨 3 个不同日期出现即非零退出并点名「该挪进硬规则」。判定与条数门相互独立，报告里分开列。`external_ranking`（活网排名漂移）排除在升级判定外——它不是 argo 的问题，算成复发会制造长期噪音（2026-10-28 issue #35 误报根因）。新增 `lessons` 子命令导出 LESSONS.md 格式清单。
- **提交检查清单契约**：新增 `docs/COMMIT_STANDARD.md`（提交信息格式唯一真源）与 `scripts/check_commit_report.py`。高风险提交（新增引擎、改路由、改状态词表、动发版或依赖链）须写「跑了 / 在 commit / 未跑」三段，`未跑: 无` 合法但整段省略不合法。挂进 pre-commit 时**只警告不硬拦**——hook 慢于 20s 就会被 `--no-verify` 绕过，一道会被绕过的硬门比没有门更坏。
- **AGENTS.md 路由表**：新增仓库根 `AGENTS.md`，只写路由不写规则。含「先读哪份」表、「不可回退的决定」清单（12 个默认关能力开关 + 已停用引擎 + 出口安全边界）、工程纪律结论、提交纪律与坏例复发处理。规则本身仍在各份被引用文档里，不复制第二份真源。
- **三道机械门禁**：`tests/test_badcase_ledger.py` 补 9 条（含 4 条回退测试）、新增 `tests/test_check_commit_report.py`（26 条）、`tests/test_agents_routing.py`（6 条）。三者一并挂进 `scripts/pre-commit`。AGENTS.md 的门禁会机械对拍「usage.md 的默认关开关是否都登记进不可回退清单」，漏登即红。
- **回退测试**：三处新判定都做了回退验证——把旧实现放回去，新测试必须挂（旧 `check()` 无 `recurrence_ok` 字段直接 KeyError；旧 `check_commit_report` 恒回 ok 导致 4 条断言失败；删掉 AGENTS.md 或抽空开关清单都会红）。「测试存在」不等于「测试有效」。

**默认关闭**：无新增

---

## v2.13.0

**定位**：文档分层收口 + 22 台状态机单点真源 + 调度尾宽修复。把 `docs/` 从 87 份精简到 26 份，把散落的状态词收进一个真源文件，修掉 deep 档 10 秒空等缺陷。

**关键变更**：
- 文档分层收口：删除 `docs/engines/` 60 份（与 `engines/specs/*.yaml` 真源重复）；18 份过程报告归档 `docs-local/archive/`（不进公开仓，保留本机可追溯性）；新增 `docs/CHANGELOG.md` 合并 23 份 RELEASE_NOTES；README 27 处死链改为指向 CHANGELOG
- 22 台状态机单点真源：`scripts/engine_states.py` 从 12 台扩到 22 台，34 个模块引用，各文件字面量残留从 19 处降到 0；修掉精排降级集合 4 处手抄导致的高危静默退化、`health_check --category` 必崩、daemon 状态靠文案反推、缓存命中路径无终态事件
- 调度尾宽修复：deep 档全量并行分支补 `tail_grace_s` 与 `tail_grace_fn`，中位 10,000ms → 2,324ms，条数不变（公开版同查询同样 10s 空等）
- 引擎声明单源：165 个引擎声明从 `config.yaml` 迁到 `engines/specs/*.yaml`，`config.py` 合并逻辑从双源覆盖变单向 specs→config，删 3523 行
- 依赖收口到 uv：`uv.lock`（3196 行钉版）+ `.python-version` + `pyproject.toml` 真源，新增 `test_dependency_source_gate.py` 机械对账漂移
- 图像源扩容：V&A（vam）与 Wallhaven 过质量门禁准入，met_museum 迁 v1.1 复活（源 288→290）

**默认关闭**：无新增

---

## v2.12.0

**定位**：统一设置中心首发；社区贡献 pixiv 正向搜图合入，内置 trace.moe 场景识别（源 286→288）；fetch 对微信公众号文章不再零处理；调度与路由算法内部优化。

**关键变更**：
- `argo settings` 零服务设置页与写回（密钥状态、客户端接入片段、开关现值）；`argo settings set/unset/list` 命令行直改，值走 stdin 不进 argv；`argo ui` 同义别名
- pixiv 双通道正向搜图（匿名 Web + App API），默认只交付全年龄结果；trace.moe 动画场景识别（免 key，100 次/小时）
- fetch 对公众号文章前置分流（host+path 精确匹配，r.jina.ai 代理 URL 不误分流）
- 调度与路由内部优化：对冲宽限窗、尾宽分层、查询信号与 TF-IDF 路由、场景桶收缩

**默认关闭**：`ARGO_PIXIV_ALLOW_R18`（R18 放行）、`ARGO_TRACEMOE_PROXY`（出口代理覆盖）

---

## v2.11.2

**定位**：外部反馈收口版本。合入三条以图搜图引擎并摘除已失效的 tineye；修掉四类长期静默失效——keyRefs 凭证从未转发到子进程、quota 换 Key 不自愈与 402 误锁 30 天、社交引擎 env 与凭据透传、以及主干常红的 YAML loader 门禁。

**关键变更**：
- 接入 SauceNAO / AnimeTrace / Google Lens 三条 `explicit_only` 反搜图引擎；tineye 彻底摘除
- dsh 插件 `searchViaArgoMCP` 池连接与 provider 注册显式带上 `hostCredentials`，凭证能到达需要密钥的引擎（#41）
- `_engine_key_fp` 与 `search._missing_env_for` 同源读实际生效变量，换 Key 即自愈；预算周期拆到独立 `budget_period`，`period` 保留原值；远端 402 余额不足类固定 1h 短冷却（#42）
- xhs / twitter 子进程统一走 `_child_env()`（UTF-8 环境、剥除 `NO_PROXY` 中的 `[::1]`）；twitter 透传 `TWITTER_AUTH_TOKEN` / `TWITTER_CT0` / `TWITTER_PROXY`（#36）
- `lint_spec_contracts` 改走共享 `yaml_load.loads`，解除主干常红
- `--plan-only` 走路由缓存并补计时（端到端 110ms→60ms）；`_channel_intent_gate` 让 local_* 六域命中 0/6→6/6；多语言天气触发词 3 种→15 种
- 路由评测资产：`tests/golden/route_labeled.jsonl` 100 条构造用例，域覆盖 99/99、语言覆盖 13 种

**默认关闭**：`ARGO_SAUCENAO_API_KEY` / `ARGO_SERPAPI_API_KEY`（仅显式反搜图时需要）

---

## v2.10.2

**定位**：语义路由三步走（P0-P1 相关性锚点加权 + P2 静态概念向量表）与路由准确率收口。标注定向 76.9%→100%，路由快照 61% 决策从 tfidf 打分换概念直判；熔断器工厂模块别名分裂修复；ZCode 面板三页版入库。

**关键变更**：
- `test_route_accuracy_labeled` 13 条人工标注集域定向与主源族定向双双 13/13
- `backends/engine_concept_vectors.json` + `concept_vectors.bin` 静态概念向量表入仓，`ARGO_CONCEPT_ROUTER=1` 开启（默认关）
- 熔断器工厂改调用期解析，模块别名分裂消除
- 摘要标签卫生 `snippet_clean.py` 与口径去重 `caliber_dedupe.py` 落地
- ZCode 面板三页版入库（看板/密钥/诊断三 tab，CSS 变量化 + 深色模式）
- conftest 新增 `ARGO_*` 环境变量每用例快照恢复层

**默认关闭**：`ARGO_CONCEPT_ROUTER`（概念语义路由）

---

## v2.10.1

**定位**：路由精度与边界收口、空链与双跑缺陷修复。集中收口 3 个社区反馈（Issue #29、#34、#35）：引入声明式商业意图否决宏消除医药商业误路由、接入免 Key 海外视频检索并归一化 YouTube URL、消除本机检索零命中双跑税与工具缺失静默、支持无外链 spec 与空占位符死链守卫、引擎状态自洽并清理孤儿文件、解耦夜间漂移门并杜绝基线自动滚降。

**关键变更**：
- `scripts/route_domains.py` 引入命名否决宏 `@commercial_market`，`protein_search` / `chem_search` / `medical` 统一接入 `unless`（#34.1）
- `video` 域与 `--video` 强制决策接入 `parallel_free`，自动附加 `site:youtube.com`；`url_canon.py` 追加 `vl` 与 `si` 追踪参数（#34.3）
- `local_seek.py` 修复零命中退出码处理，消除 100% 触发的子进程二次重跑税（近 800ms）（#34.4）
- spec 支持 `url_kind: none`；`_format_url_template` 空占位符返回空并清空非 HTTP 原生字段（#29）
- 未收录引擎正确返回 `status="unknown", enabled=False`；清理孤儿 `_cisa_kev.yaml` / `_osv.yaml`（#29、#34.6）
- `ci_drift_gate.py` 结果体积漂移降为纯信息项；nightly.yml 移除自动覆盖基线并直推 `main` 的步骤（#35）

**默认关闭**：无新增

---

## v2.10.0

**定位**：能力面扩张。三条主线：源从 272 增到 284（秘塔五档、Sciverse、NCPSSD、DSH 插件目录与技能索引）、视频检索与抓取一条线走通、抓取链重写前沿质控与礼貌节奏；另有一批交付质量改造：通用选源实测排序、DeepSeek 英文条件对冲、响应体统一解码、安装器 venv 化、发布一致性预检。

**关键变更**：
- 新增秘塔五档（metaso_scholar/doc/image/video/podcast，均 `explicit_only`）、Sciverse 题录档、NCPSSD 中文社科、DSH 插件目录三源、技能索引两源
- 新增 `video` 域（第 99 个域）；`--video` / `--min-duration` / `--max-duration`；B 站字幕与 YouTube timedtext、可选 ASR
- `scripts/crawl_frontier.py` + `crawl_policy.py`：同主机最小间隔 / 并发上限、429 指数退避、robots `Crawl-delay`
- `scripts/charset_decode.py` 三级解码（头声明 > meta 嗅探 > 猜测链），GBK / Big5 / Shift_JIS 不再乱码
- `scripts/general_pool.py` + `source_selection.py`：通用选源实测排序；英文通用查询接入 DeepSeek 条件对冲（¥0.005/次）
- 安装器 venv 化：`install.sh` / `install.ps1` 依赖安装改走 venv 主路，三个入口自动发现 `.venv`
- `scripts/release_check.py` 13 处版本声明一致性预检；新增 `server.json` MCP Registry 清单
- `wikipedia` 补 `output_map`（此前永远空结果）；`reddit` 迁 RSS

**默认关闭**：`ARGO_VIDEO_ASR_CMD`、`ARGO_PAID_HEDGE_DEFER`、`ARGO_GENERAL_FALLBACK_LEAD`、`ARGO_GENERAL_FALLBACK_LEGACY`、`ARGO_GENERAL_FALLBACK_STATIC`

---

## v2.9.9

**定位**：安全纵深 + 交付质量。三条主线：内容与网络出口的安全加固（高风险正文隔离、逐跳重定向校验、DNS 重绑定封堵）、调度与学习重构（早停弃置的慢源交付不再丢弃、场景分桶学习）、路由精度的六族真实场景扫描收口；另有 `argo engine add` 一键接入与 ZCode 插件包两个能力扩展。

**关键变更**：
- `risk_score ≥ 0.5` 的正文被隔离：清洗后正文替换原始正文、标 `content_quarantined`、不进证据分
- 重定向逐跳校验（`ARGO_MAX_REDIRECTS` 默认 5）；DNS 解析一次锁定给本次 TCP 连接，堵住 DNS 重绑定窗口
- 早停弃置的引擎转入后台收割（`ARGO_TAIL_COMPLETE_S` 默认 3 秒）；学习器记真实成绩
- 六族真实场景扫描收口学术/财务/企业/法律/医药误路由
- `argo engine add` 一键接引擎（写 spec→设 env→验证→同步→改 combo→补白名单→补语料）
- 场景分桶学习：自适应学习按 `(engine, domain, lang)` 分桶聚合
- ZCode 插件包入库；DSH 设置页新增路由观测卡片与工具推荐组合

**默认关闭**：`ARGO_TAIL_COMPLETE_S`（默认 3，0=关）、`ARGO_CONTENT_RISK_GATE`（默认开）、`ARGO_CONTENT_RISK_THRESHOLD`（默认 0.5）、`ARGO_MAX_REDIRECTS`（默认 5）

---

## v2.9.8

**定位**：路由精度审计与反馈闭环。把 v2.9.7 以来积累的分发、质量、重构改动一并收进本版，并集中修掉 issue #18 / #19 暴露的路由与夜间任务问题。

**关键变更**：
- `latest` 只有在 `latest news / on / about / in` 等明确新闻搭配下才触发实时新闻
- 人民网默认 feed、SERP 缓存页按 query token 覆盖率识别为「答非所问」，整页丢弃并触发恢复链
- `local_bing` 年份表垃圾页被覆盖率门拦下；`cross_validation` 改用 CJK 二元组覆盖率
- 审计并收窄 16 类误触发（CJK 构词成分、ASCII 子串、跨域同形、域缺口）
- `argo stats` 空日志也返回稳定字段形状（`None` 表示无样本）；夜间工作流按 `samples` 判断
- 补 53 个零用例域的路由用例，加「每域至少一条路由用例」门禁

**默认关闭**：无新增

---

## v2.9.0

**定位**：搜索源优化——新增 16 个源、替换部分质量不佳的源，净 237 → 253（免配置 198 → 219）；两个常青源修活；插件与 CLI 搜索能力首次完全持平（19 个 MCP 工具）；多语言小语种源 +14 并按语言自动配源；本地使用日志规范化（仅本机）并新增 `argo stats` 读出口；74 个功能开关成表可查。

**关键变更**：
- 新增 14 个小语种本地新闻源、CORE 开放获取全文源、iPlant 植物智、sov2ex 全文搜索、TinEye 反搜图、Bing RSS 稳定出口、Exa 免 key 匿名通道；PubMed 修复
- 百度与搜狗修活：引擎层逐条解析跳转链换真实 URL
- CLI 18 个命令与 MCP 19 个工具一一对应；一致性由门禁锁定
- 导入链 252ms → 35ms（−79%）；重排序 n=200 场景 33ms → 1.5ms
- 新增 `argo stats` 本地使用日志（四个 JSONL 流，单流自动回缩 1MB/2000 行，总开关 `ARGO_USAGE_LOG=0`）
- `references/usage.md` 升级：74 个 `ARGO_*` 开关按六类成表

**默认关闭**：`ARGO_USAGE_LOG=0`（本地使用日志总开关）

---

## v2.8.9

**定位**：搜索更快也更省——默认输出体积 −66%、重复查询整次耗时 −30%、慢网轮等待 −36%；拿到手的内容更完整——召回 +35%、抓取时延 −30%、正文结构保真 0/6 → 6/6；新增 5 个外媒与核查源（全部免密钥，源 232 → 237、领域 90 → 92）；修复六处「数字互相矛盾」的记账缺陷；新增离线重跑对比工具。

**关键变更**：
- 默认输出 15.5KB → 5.2KB（−66%）；`--envelope` 显式打开，`--archive` 自动保留
- 路由决策缓存：重复查询 168ms → 118ms（−30%）
- 串行查询主源 0.8 秒宽限窗补发备选源：8 条慢查询 21.0s → 13.4s
- 正文结构保留标题层级、列表、表格结构（HTML → Markdown），六类典型页面 0/6 → 6/6
- 新增 `guardian_rss` / `france24` / `dw_news` / `factcheck_org` / `full_fact` 五个免密钥源；下线死源 gdelt
- 修复六处记账缺陷：缓存命中率口径、部分成功被当失败、全引擎超时报「跑了 0 个引擎」、深度模式报出「用时超过总预算」、每次启动白付 15ms、DSH 插件连接池四处收口
- 新增 `scripts/replay_eval.py` 离线重跑对比工具（录制 → 重跑 → 对比）

**默认关闭**：`--envelope`（完整输出封套）、`ARGO_ROUTE_CACHE=0`（路由决策缓存）、`--no-timing`（阶段耗时账）

---

## v2.8.8

**定位**：修复两个真实用户报告的问题——按文档推荐名配置密钥后引擎静默失效（issue #12）、抓取链不走代理导致需代理站点必然失败（issue #13）；搜索源 218 → 232（免配置开箱 184 → 194）、领域 89 → 90；冷启动与热路径全面提速（命令冷启动 2.1s → 0.55s）；Windows / Linux / macOS 三平台惯例路径适配，支持 Python 3.9；新增「直答」与「网页观察」两个子命令。

**关键变更**：
- 16 处密钥读取统一走别名链，推荐名/旧名任一就绪都出结果，缺 key 显式报错；新增源码级一致性门禁（#12）
- 新增统一出口调度层：`ARGO_PROXY` / config 按域规则 / 标准代理环境变量三条路都生效，`NO_PROXY` 全程尊重（#13）
- 命令冷启动 2.1s → 0.55s；配置跨进程缓存 50–82ms → 16–18ms
- 搜索源 218 → 232：新增 `weibo_hot` / `douyin_hot` / `csdn` / `wallstreetcn` / `weather_cn` / `osv` / `cisa_kev` / `federal_register` / `unpaywall` / `opencitations` / `skillsmp` / `clawhub` / `parallel_free` / `seltz`
- 69 个引擎补归类，`web_general` 兜底占比 41% → 20%；新增 `security` 领域
- 新增 `argo answer` 直答（带引用合成答案）与 `argo watch` 网页观察模式
- 三平台惯例路径：Linux 走 XDG、Windows 走 `LOCALAPPDATA`/`APPDATA`、macOS 走 `~/Library`；新增 `argo paths` 自省命令

**默认关闭**：`ARGO_PROXY`（代理默认跟随标准环境变量）、`ARGO_FETCH_PARALLEL=0`（parallel_free 抓取级）

---

## v2.8.7

**定位**：搜索源 168 → 218（+50，其中 184 个免配置开箱可用），业务域 72 → 89；抓取链新增三条「拿正文」的直出通道；修掉一批真实场景里会空手而归、答非所问或整串失效的问题。

**关键变更**：
- 新增 50 个数据源：金融财经（finviz / seeking_alpha / sec_edgar / eastmoney / fred / worldbank / eurostat / nbs_stats / fx_rate / jin10 / em_global_news / ths_hot / cninfo）、法律法规（flk_law / egov_law / kor_law / gov_regulations）、标准合规（std_samr / openstd）、安全情报（nvd / crt_sh / deps_dev）、学术科研（openalex / europepmc / openreview / biorxiv / semantic_scholar / datacite / zenodo / google_patents / clinicaltrials / openfda / pubchem / uniprot / rcsb_pdb / gbif / obis）、新闻舆情（people_daily / google_news / gdelt / zhihu_hot）、生活文娱（douban_movie / bangumi / netease_music / met_museum / nasa_images / steam / zdic / wikisource / sspai / weread）、能源交通空间（energy_charts / carbon_intensity / aviation_weather / noaa_swpc / tle_mirror / gbfs_nyc / nhtsa_vpic / usda）、其他（polymarket / coingecko / huggingface / docker_hub / openverse / opencorporates / un_comtrade / who_don）
- 抓取链新增三条直出通道：站点根 `/llms.txt` 探测、页面 `.md` 直出、r.jina.ai 阅读器级
- stackexchange 引擎一套接 180+ 问答站；doi 引擎 DOI 号直出结构化论文元数据
- `--engine "a,b,c"` 逗号多引擎修复；宏观数据域零结果修复
- 新增排序金标度量（MRR/nDCG 地板锁死）+ 融合增益消融门禁

**默认关闭**：`ARGO_TINYFISH_API_KEY`（TinyFish 三引擎）、`ARGO_FETCH_JINA=0`（jina 阅读器级）、`ARGO_FETCH_MD_VARIANT=0`（.md/llms.txt 探测）

---

## v2.8.6

**定位**：搜索更快更准、长尾拖尾大幅收敛；知乎三源语义分工并解锁全部额度；新源接入从「改多处配置」变成「声明一次」，死源由门禁自动显形。

**关键变更**：
- 首引擎宽限窗竞速（hedged racing）：主引擎 2 秒宽限窗内出结果且合格 → 只付 1 次调用
- 地理查询拖尾 −56%（12.4s→5.5s）：OSM 的 6s 超时声明修复为硬上限
- live 多语言金标命中率 69%→100%：实体型引擎查询规范化
- 知乎三源语义分工：站内搜索（5000/天）、全网搜索（5000/天）、个人数据（10000/天，新增）
- 声明式语言分发：引擎语言能力进元数据，路由的语言重排/ja-ko 过滤由元数据派生
- 可达性门（WARN）：enabled 引擎必须被 ≥1 条分发路径可达
- 新增 `references/academic-query.md` 学术检索协议（17 学术源查询构造、多库去重、相关性五因子排序、引用网络挖掘、18 条反模式）
- 新增 `zhihu_user` 个人数据引擎；小红书 REDSkill 技能检索域
- YAML 同名键静默覆盖修复：新增 `test_config_dup_keys` 门

**默认关闭**：无新增

---

## v2.8.5

**定位**：DSH 插件工具原生化 + MCP 默认关闭 + Windows 全平台兼容（社区贡献）+ 配额自愈闭环 + 抓取降级链全局 deadline + 审查加固。

**关键变更**：
- `argo_search` / `argo_fetch` 以原生一等工具注册，默认即可用；工具 schema 由 `gen_native_tools.py` 从唯一真源自动生成
- DSH 插件三形态接入：MCP（默认关）、原生一等工具（默认入口）、原生 `web_search` seam
- Windows 全平台兼容（PR #11，感谢 HiSeax）：临时文件统一走 `tempfile.gettempdir()`、HTML 引擎显式 `encoding="utf-8"`、CLI 解释器运行时解析、Skill 链接退化为 junction、新增 PowerShell 一键安装
- 配额自愈闭环：HTTP 200 响应体里的业务错误封套被识别透出；识别为配额耗尽 → 路由全模式排除该引擎 → 到配额周期边界惰性自愈
- 抓取降级链全局 deadline（`ARGO_FETCH_DEADLINE_S` 默认 60s）；429/503 明确停止信号；tinyfish 免费渲染层；客户端形态分流
- 密钥热读：`~/.config/argo/env` 作为 env 文件真源；本地状态目录单一真源 `scripts/argo_paths.py`；热生效基建 `scripts/hot_state.py`

**默认关闭**：MCP 14 工具（DSH profile patch 开启）、`nativeTools` 全部 13 个（默认仅 search/fetch）、`ARGO_FETCH_TINYFISH=0`（TinyFish 渲染层）

---

## v2.8.4

**定位**：深度研究本地数据融合 L1 + 多客户端 MCP 一键接入 + 结构化搜索增强 + Keenable 接入 + 安全加固。

**关键变更**：
- 工作包可带 `file_inputs`（本地一手数据，白名单制）与 `recompute`（可复算执行器：只读挂载输入 → 受限子进程执行 → 输出 `{ok, exit_code, stdout, elapsed_ms}`）
- `argo mcp inject --all` 一键注入所有已安装客户端（原子写 + 写前自动备份 + 0600 权限）；`argo mcp undo --all` 精确移除
- 查询归一化 + 复杂度门控：低复杂度查询只允许低成本放宽（L1/L2），禁掉高价多源 / 跨语言（L3/L4）
- 接入 Keenable 通用网页搜索引擎（`ARGO_KEENABLE_API_KEY`）
- recompute 断网承诺真正成立：meta_path 拦截 `subprocess/multiprocessing/ctypes/pty/pexpect` 导入 + 覆盖 os 进程 / 执行入口
- 主机路径单真源化：`scripts/seek_locator.py` 统一发现

**默认关闭**：`ARGO_ALLOW_RECOMPUTE=1`（recompute 数值重算器，默认 fail-closed）

---

## v2.8.3

**定位**：多语言路由修复 + anysearch 进程化 + weighted RRF 融合强化。

**关键变更**：
- anysearch 从子进程改为进程内 builder（`_build_anysearch_engine`），省掉每次 subprocess 启动（约 0.2-0.3s 纯开销）；网络失败自动重试降错
- 语言门控：日/韩查询不再误入中文泛内容域；中文引擎双层过滤
- anysearch 多语言兜底：ja/ko 宏观返回日语/韩语结果；德法西意走 anysearch
- Bing `mkt` 市场码：`local_bing` 追加市场码
- `_engine_weight` 升级为静态基础权重 × 动态可靠性因子（熔断与高错误引擎自动降权）

**默认关闭**：无新增

---

## v2.8.2

**定位**：Windows 全平台可用 + 证据语义统一（dossier 与 wide_research 同一套门禁）。

**关键变更**：
- 移除 npm `os` 限制，Windows 直接安装；全链路 UTF-8 防线（Node 入口注入 `PYTHONUTF8=1`，Python 入口 `-X utf8` 重启动）
- 工具探测改 `shutil.which`（跨平台），无 rg 时经 Git 自带 grep 兜底；Chrome 自动发现新增 `CHROME_PATH` + Windows Chrome/Edge 五个常见安装路径
- DSH 插件两种装法：`dsh plugin --profile web add "github:taxueseek/argo"`（仅 10 个 MCP 搜索工具）与 `dsh plugin --profile web add "github:taxueseek/argo#main&path:packages/dsh-plugin"`（搜索工具 + wide_research 并行研究编排）
- `wide_research` 输出新增 `quality_gate_results`（`passed` / `conclusion_cap`），与 dossier 同一套语义；支持 `depends_on` 依赖分阶段
- 取证协议化：机器只产出 dossier（来源 / 覆盖 / 缺口 / 门禁 / 待核验 URL），判断稿由 Agent 按 `references/research-protocol.md` 写
- npm 包补 `engines/`、`data/`；安装脚本新增 `ARGO_PIN` 固定 commit

**默认关闭**：无新增

---

## v2.8.0

**定位**：从「帮你搜到」升级为「帮你核到」。新增证据闭环、求职搜索 v3、天气双源、通用搜索增强。

**关键变更**：
- 证据闭环：金融/医疗/法律问题结果自带 `fetch_required`；每条结果标注 `fetch_suggested`；`--verify` 一键核验并记住已核实链接（URL→证据分缓存）
- `argo job` 升级到 v3：结构化字段（岗位名称、公司、地点、薪资、发布时间）、增量监控（指纹去重）、新增 Ashby ATS 免 key 后端
- 天气双源并行：wttr.in 和 Open-Meteo，支持地理编码与空气质量查询
- 新增 Parallel 搜索（`PARALLEL_API_KEY`）与 You.com 搜索（`YDC_API_KEY`）两个免 Key 可选引擎
- 稳定性修复：`health_check` 崩溃修复、日韩股票查询错配修复

**默认关闭**：无新增

---

## v2.7.x 及更早

| 版本 | 说明 |
|------|------|
| **v2.7.3** | 引擎层接入 HTTP 客户端（UA 轮换 / 重试 / 重定向跟随，arxiv 从 5s 超时变 2s 内 10 条）；TF-IDF 强语义注入激活 25 个此前永远选不中的垂直引擎；70 域缓存 TTL 全覆盖；国际引擎中文查询 URL 编码修复 |
| **v2.7.2** | 新增 ego-search 子技能（默认关闭）；搜索保底与多意图路由；日韩文查询不再混入中文引擎 |
| **v2.7.1** | SSRF 防护（URL 白名单 + IP 段检查）；路由健康状态语义漂移根因修复；深度研究 local_first 浪费修复 |
| **v2.7.0** | 内建 `bocha` / `bocha_ai` 原生引擎，`modal_card` 域统一识别火车票 / 油价 / 贵金属 / 万年历 / 星座等实时卡片 |
| **v2.6.2** | 网络环境感知 / 加权 RRF 与语义缓存 / 自适应引擎禁用 / 内容安全与查询变体 / 三大垂直引擎；含 v2.6.1 路由修复 |
| **v2.6.1** | v2.6.0 修复版：路由误伤修复（`capital of` 不再抢 fact_check）；版本同步 |
| **v2.6.0** | 多语言搜索（检测 / 引擎参数 / 跨语言回退）；影视·体育·地理·组织·媒体等垂直补全；约 120+ 源 |
| **v2.5.1** | 金融/宏观/化学等垂直答案源加厚；引擎分层 + combo 预算 |
| **v2.5.0** | 安装脚本 + npx；查询改写与路由拆开；路由热路径缓存；MCP 紧凑响应 |
| **v2.4.0** | 路由低分回退与社交误吸过滤；缓存 depth / 柔性命中；熔断与负缓存；`engine_outcomes` |
| **v2.2–v2.3** | 证据两阶段、中文信源表、content_signals、fetch 栈、引擎扩充 |
| **v2.1** | 社交引擎层（多平台 UGC） |
| **v1.x** | 统一命名为 Argo，多引擎路由与双层缓存成型 |
