#!/usr/bin/env python3
"""test_domain_pattern_precision.py — 域规则精度回归测试（纯本地，不联网）。

背景：config.yaml 的 domains 用**裸子串/无词边界正则**匹配查询，且匹配是
「先命中先赢」（route.py 按 config 列表顺序取第一个命中域，没有任何打分）。
于是短 ASCII 备选会撞进不相干的英文单词、多义中文词会撞进议题句，命中后
主域就锁死垂直引擎组合——而这些组合大多**不含通用保底源**，误命中时整批
结果与查询无关，且早停会把通用引擎一并跳过。

实测（2026-09-19，修复前）：
  「monetary policy tightening 2026」→ art_museum，返回三幅画
  「project manager 职责」          → sports_search，返回 F1 积分榜
  「React Native metro 报错」        → transport_rt，返回纽约共享单车站点
  「single threaded 性能」           → media_search，返回同名歌曲

修复分两类，本文件两类都锁：
  A. 词边界（\\b）——治「短词是别的英文单词的子串」：hn/technique、
     monet/monetary、TLE/settlement、VIN/Kevin、otc/notch、drug/drugstore。
  B. 让位表（route._POINTED_INTENT_RE）——治「整词多义」：天气/气候变化、
     在哪里/在哪里改配置、指南/编程指南。长主题句且无本域意图词时让位。

**两类都必须双向锁**：只锁「误判消失」会让域永久失能而无人察觉，所以每个
修复面都配一条「真查询仍命中」的对照用例。
"""

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from route import route_query  # noqa: E402


def _domain(query):
    return route_query(query).get("domain")


# ─── A 类：ASCII 短词子串事故 ─────────────────────────────────────────────────
# 每条 (查询, 不得命中的域)。修复前实测均命中右侧域。
SUBSTRING_ACCIDENTS = [
    ("technique for reducing latency", "hackernews_search"),   # hn ⊂ technique
    ("monetary policy tightening 2026", "art_museum"),         # monet ⊂ monetary
    ("settlement 结算 周期", "astro_space"),                     # TLE ⊂ settlement
    ("newspaper 行业 衰退", "academic"),                         # paper ⊂ newspaper
    ("Kevin 的 项目", "vehicle_data"),                          # VIN ⊂ kevin
    ("notch 设计 模式", "medical"),                              # otc ⊂ notch
    ("drugstore 连锁", "chem_search"),                          # drug ⊂ drugstore
    ("price of iPhone 15", "stock_query"),                     # price 过泛
    ("who wrote the linux kernel", "org_entity"),              # who ⊂ 疑问句开头
    # C 类：CJK 单字/单音节备选（2026-09-21 实测，geo_places 18 例里 8 例误判）。
    # CJK 没有词边界，单字是最高频的构词成分，裸子串匹配必然撞车：
    #   川 ⊂ 川菜、塔 ⊂ 塔罗牌、山|川|湖|島|塔 ⊂ 汉字词
    #   산 ⊂ 산업|생산|부산、강 ⊂ 강아지|강의、섬 ⊂ 섬유、반도 ⊂ 반도체
    ("川菜 做法", "geo_places"),                                # 川 ⊂ 川菜
    ("塔罗牌 入门教程", "geo_places"),                           # 塔 ⊂ 塔罗牌
    ("한국 반도체 산업", "geo_places"),                          # 산 ⊂ 산업、반도 ⊂ 반도체
    ("일본 자동차 산업", "geo_places"),                          # 산 ⊂ 산업
    ("강아지 사료 추천", "geo_places"),                          # 강 ⊂ 강아지
    ("중국 산업 정책", "geo_places"),                            # 산 ⊂ 산업
    ("부산 맛집", "geo_places"),                                 # 산 ⊂ 부산
    ("국경일 휴무", "geo_places"),                               # 국경 ⊂ 국경일
    # 拉丁缩写无词边界事故（2026-10-02）：sports_search 首个
    # pattern 的 (NBA|CBA|WNBA|NFL|NHL|MLB|MLS) 是裸 alternation，
    # 拉丁缩写作为子串撞进普通词——yuanbao 含 nba、nbalive 含
    # nba。通用中文查询被抢进体育域，4 个慢体育源 6.4s 且结果
    # 全部无关。修复：拉丁缩写加 (?<![a-z0-9])/(?![a-z0-9])
    # 守卫（\b 在 CJK 边界不成立，会误伤「看NBA视频」）。
    ("腾讯元宝 yuanbao.com URL 参数 搜索", "sports_search"),  # nba ⊂ yuanbao
    ("nbalive 直播 源", "sports_search"),                           # nba ⊂ nbalive
    # 药靶点/蛋白/药物与商业市场词同现（2026-10-29，issue #34.1）：不得抢进生信/化学/临床试验库
    ("PD-1 抑制剂 2026 市场规模", "protein_search"),
    ("重组胶原蛋白 医美 市场规模", "protein_search"),
    ("BRCA1 基因检测 医保报销 价格", "protein_search"),
    ("gene therapy market size 2026", "protein_search"),
    ("ADC drug market size 2026", "chem_search"),
    ("创新药物 2026 市场规模", "medical"),
    ("药品集采 中选结果 市场份额", "medical"),
    # 专用数据域的子串误吸（2026-12-09）
    ("空气净化器 怎么选", "air_quality"),
    ("参考文献格式 怎么写", "citation_graph"),
    # 2026-12-22 SimpleQA / Chinese-SimpleQA 实测回归：
    # academic 短词 BERT/DOI 缺拉丁词界（Gilbert/Robert 撞 bert，Psalidopodoidea 撞 doi）；
    # geo_places 裸「在哪」吸进时间/文献量词（在哪一年/在哪本医学著作）。
    ("How many children did Gilbert Hani and Mary Hani have?", "academic"),
    ("Who was Robert J. Mrazek's first wife?", "academic"),
    ("Which infraorder in the animal kingdom does the superfamily Psalidopodoidea belong to?", "academic"),
    ("中国中医科学院望京医院是在哪一年正式挂牌成立的？", "geo_places"),
    ("狐惑病最早出现在哪本医学著作中？", "geo_places"),
    ("杨月楼奇案发生在哪一年？", "geo_places"),
    # 2026-12-22 social 操作符冒号误吸：普通英文标点冒号不得拉进 social
    ("how to: install python", "social"),
    ("refer to: section 3", "social"),
    ("guide from: official docs", "social"),
    ("sent via: email", "social"),
    ("changes since: 2024", "social"),
    ("valid until: december", "social"),
]


# ─── B 类：整词多义（定向收窄 / 行首负向排除处理）──────────────────────────
# 这些词本身是合法触发词，只是还有另一个义项。修法是**保留真查询、只排除
# 实际撞车的那种说法**，而不是把词删掉或走让位表——让位表的判据是「长主题句
# + 无本域意图词」，意图词永远列不全，2026-09-19 实测它会把「上海天气 未来
# 一周」和「東京 おすすめ ラーメン 屋 はどこ」一起误让位（三条既有回归门红）。
POLYSEMY_MISROUTES = [
    ("气候变化 极端天气 2026", "weather_query"),      # 行首负向排除气候议题
    ("在哪里 查看 报错 日志", "geo_places"),           # 行首负向排除软件语境
    ("Rust 编程指南 入门", "medical"),                 # 指南 → 临床/诊疗指南
    ("novel method for graph embedding", "book_search"),
    ("image crop 参数", "soil_agri"),
    ("fate of the project", "anime_encyclopedia"),
    ("single threaded 性能", "media_search"),
    ("type cast 性能", "film_search"),
    ("project manager 职责", "sports_search"),
    ("React Native metro 报错", "transport_rt"),
    ("income inequality 研究", "modal_card"),
    ("report 生成 工具", "financial_news"),
    ("指数 函数 求导", "stock_query"),                 # 指数 → 指数行情/大盘指数
    ("Adam momentum 优化器", "ths_hot_search"),
    ("国家自然科学基金 申请 2026", "fund_query"),       # 基金 → 基金净值/公募基金
    ("sentiment analysis 教程", "social"),
    ("动画 效果 CSS", "anime_encyclopedia"),
    ("Telegram 电报 机器人 开发", "cls_telegraph_search"),
    ("美国 人口 结构 变化", "macro_data"),             # 人口 → 人口数据/人口统计
    ("世界 贸易 组织 改革", "macro_data"),             # 贸易 → 贸易额/进出口
    ("日志 文件 位置", "geo_places"),                   # 位置 → 软件语境行首负向排除
    ("图片 位置 居中 CSS", "geo_places"),
    ("元素 位置 偏移", "geo_places"),
    # 疑问方位短语（2026-12-04）：`在哪` 是疑问代词，「在哪 + 名词」与
    # 「在哪 + 动词」两类疑问句都不是地理方位，此前全部误命中 geo_places。
    ("在哪方面 改进", "geo_places"),
    ("在哪些方面 体现", "geo_places"),
    ("在哪种情况下 需要 重启", "geo_places"),
    ("在哪个环节 出问题", "geo_places"),
    ("在哪买", "geo_places"),
    ("总部在哪方面", "entity_search"),
]


# ─── 对照面：真查询必须仍然命中自己的域 ───────────────────────────────────────
# 只锁「误判消失」等于允许把域改废；这些用例保证能力没被误伤。
LEGITIMATE_ROUTES = [
    # A 类修复点的真查询
    ("hn search 讨论", "hackernews_search"),
    ("CISA KEV 漏洞", "security_search"),
    ("卫星 TLE 轨道根数", "astro_space"),
    ("莫奈 monet 画作", "art_museum"),
    ("深度学习 paper 论文", "academic"),
    ("车辆 VIN 查询", "vehicle_data"),
    ("药品 说明书", "medical"),
    ("阿司匹林 分子式", "chem_search"),
    ("苹果股价 行情", "stock_query"),
    # 2026-11-15：平台语境复合守卫的对照面——加守卫不得把社交语境改废
    ("X 上对 GPT-6 的评价", "social"),
    ("小红书 上 GPT-6 测评", "social"),
    ("reddit 上对 rust 的讨论", "social"),
    # 2026-12-31：口碑词在社交平台/社区语境下仍是社交讨论（修 c126ad6f 过度收口）；
    # 摘掉 social unless 里的「平台语境豁免」分支，这两条即红
    ("社区讨论 口碑", "social"),
    ("reddit 口碑", "social"),
    ("小红书 口碑 讨论", "social"),
    ("Twitter 情感分析 研究综述", "academic"),
    ("rust 内存安全 深入研究", "chinese_tech_deep"),
    # 平台词是内容来源，但同句有论文词时仍须归 academic（复合守卫不误伤）
    ("X 射线 论文", "academic"),                                     # X ⊂ 粒子物理 X(1870)
    ("基于微博数据的舆情分析 论文", "academic"),                        # 微博 ⊂ social 触发词
    # B 类修复点的真查询（意图词必须仍然豁免让位）
    ("北京 今天 天气", "weather_query"),
    ("上海 天气 怎么样", "weather_query"),
    ("北京 天气", "weather_query"),
    ("埃菲尔铁塔 在哪里", "geo_places"),
    ("埃菲尔铁塔 经纬度", "geo_places"),
    ("火影忍者 番剧 声优", "anime_encyclopedia"),
    ("三体 小说 书评", "book_search"),
    ("土壤 重金属 检测", "soil_agri"),
    ("糖尿病 症状 用药", "medical"),
    ("沪深300 基金净值", "fund_query"),
    ("财联社 电报 快讯", "cls_telegraph_search"),
    ("NBA 球队 排名", "sports_search"),
    ("看NBA视频 集锦", "sports_search"),                  # CJK 邻接拉丁无词边界
    ("MLB 季后赛 赛程", "sports_search"),
    ("杭州亚运会 场馆", "sports_search"),                      # 亚运会词条（2026-10-02 补）
    ("周杰伦 新歌 专辑", "media_search"),
    ("电影 主演 是谁", "film_search"),
    # 2026-10-26：transport_rt 收窄到 NYC Citi Bike 实际覆盖，通用地铁/公交
    # 查询交回通用检索域（此前 gbfs_nyc 白等 890ms，中位耗时是通用的 2.6 倍）。
    ("北京 地铁 时刻表", "chinese_general"),
    ("纽约 共享单车 站点", "transport_rt"),
    # 曾经被「让位表」方案误伤的用例（2026-09-19 三条既有回归门同时红）——
    # 这两条是定向收窄相对让位表的核心优势，必须常驻。
    ("上海天气 未来一周", "weather_query"),
    ("東京 おすすめ ラーメン 屋 はどこ", "geo_places"),
    # C 类修复点的对照面：单字触发词删掉后，无歧义的日韩地理说法必须仍然命中
    ("エッフェル塔 どこ", "geo_places"),
    ("에펠탑 어디", "geo_places"),
    ("富士山 標高", "geo_places"),
    ("東京 地図", "geo_places"),
    ("한강 지도", "geo_places"),
    ("한반도 지도", "geo_places"),
    ("국경 분쟁", "geo_places"),
    ("埃菲尔铁塔 位置", "geo_places"),
    # 2026-12-04 疑问方位短语修复的对照面：「哪个」是疑问代词，但「在哪个
    # 岛屿 上」问的仍是地理（走「岛屿」这条独立触发词，不经过弱方位词条目），
    # 加 @question_direction 不得把这类真地理查询改废。
    ("在哪个岛屿 上", "geo_places"),
    # 2026-12-05：`哪(个|种|类)` 裸分支曾把「在哪个 + 行政地理单位」一并否决，
    # 北京在哪个省 / 巴黎在哪个国家 从 geo_places 掉到 chinese_general。宏已加
    # 地理单位否定前瞻；三条常驻，摘掉前瞻即红。
    ("北京在哪个省", "geo_places"),
    ("巴黎在哪个国家", "geo_places"),
    ("杭州在哪个区", "geo_places"),
    ("黄河 发源地", "geo_places"),
    # 收窄后的真查询
    ("上证指数 行情", "stock_query"),
    ("临床指南 糖尿病", "medical"),
    ("沪深300 基金定投", "fund_query"),
    ("财联社 快讯", "cls_telegraph_search"),
    # #34 对照面：商业意图词不该连坐生信查询
    ("PD-1 蛋白 结构域 序列", "protein_search"),
    # 2026-12-22 academic 拉丁词界修复对照面：真学术 BERT/DOI 查询不受误伤
    ("BERT 微调 论文", "academic"),
    ("查 DOI 10.1038", "academic"),
    ("BERT attention mechanism", "academic"),
    # 2026-12-22 social 操作符收紧对照面：真实搜索操作符仍须命中 social
    ("from:elonmusk Starship", "social"),
    ("subreddit:python asyncio", "social"),
    # 2026-12-29 多词拉丁专名让位对照面：项目名 + 中文问句走 code_search
    # （GitHub + 通用源），单个拉丁词的百科点查仍归 cn_encyclopedia。
    ("Verovo roy-tong AI bill verification Proof Bundle 是什么项目，可信度如何", "code_search"),
    ("BERT 是什么", "cn_encyclopedia"),
    # 2026-12-31 主体核验收口对照面：店铺运营主体/品牌授权核验必须落 company_search
    # （交付源是元宝的中文工商数据）。此前落 chinese_general（知乎组合）与
    # org_entity/fact_check（wikidata/wikipedia），三类都不交付主体。摘掉
    # config.yaml 里 company_search 的两条店铺触发词、或 org_entity / fact_check
    # 的对应让位词，本组即红。
    ("晨曦旗舰店 运营主体是谁", "company_search"),
    ("晨曦合成科技有限公司 天猫店铺 是不是品牌自营", "company_search"),
    ("天猫店铺 营业执照 查运营方", "company_search"),
    ("晨曦旗舰店 品牌授权书 怎么查", "company_search"),
    # 2026-12-31 购物决策收口的双向锁：口碑/购物动作归 shopping，同时**防伪扩张**——
    # 泛意图（怎么选/哪个好）仍归通用保底、真伪归 company_search、售后与价格各有
    # 更合适的域。摘掉 config.yaml 里 shopping 的口碑词或 social 的让位词，前两组即红；
    # 把 shopping 词表扩到泛意图/真伪/售后，后两组即红。
    ("空气炸锅 通病 差评 吐槽", "shopping"),
    ("海尔 避雷 踩坑 开箱 好物", "shopping"),
    ("扫地机器人 怎么选", "chinese_general"),
    ("海尔 保修 几年 售后", "chinese_general"),
]


def test_fact_check_combo_includes_global_web_engines_ahead_of_byted():
    """fact_check 域须包含全球通用引擎且排在中文 byted 之前，防止英文问答被单源 byted 锁死。"""
    from config import load_config
    fc = next(d for d in (load_config().get("domains") or []) if isinstance(d, dict) and d.get("name") == "fact_check")
    combo = list(fc.get("engines_combo") or [])
    assert fc.get("primary") == "wikipedia"
    assert "anysearch" in combo, f"fact_check 缺少全球通用源 anysearch: {combo}"
    assert combo.index("anysearch") < combo.index("byted"), f"fact_check 中 anysearch 应排在 byted 之前: {combo}"


def test_substring_accidents_do_not_hijack():
    """短 ASCII 备选不得撞进不相干的英文单词。"""
    wrong = [(q, _domain(q)) for q, bad in SUBSTRING_ACCIDENTS
             if _domain(q) == bad]
    assert not wrong, f"子串事故复发：{wrong}"


def test_polysemous_domains_yield_on_topical_queries():
    """多义域在长主题句上让位给通用组合。"""
    wrong = [(q, _domain(q)) for q, bad in POLYSEMY_MISROUTES
             if _domain(q) == bad]
    assert not wrong, f"多义域仍然劫持：{wrong}"


def test_legitimate_queries_still_route_to_their_domain():
    """对照面：修复不得把域改废。"""
    wrong = [(q, _domain(q), want) for q, want in LEGITIMATE_ROUTES
             if _domain(q) != want]
    assert not wrong, f"真查询被误让位（能力回退）：{wrong}"


def test_pointed_intent_re_stays_minimal():
    """意图门（`intent_required`）名单必须**保持最小**：只收「域主源是唯一
    入口、误命中无通用保底」的点查域。

    2026-09-19 实测：把 weather_query / geo_places 等 9 个多义域加进来治误判，
    三条既有回归门同时红——「上海天气 未来一周」被让位到 chinese_general、
    「東京 おすすめ ラーメン 屋 はどこ」丢掉 geo 主源。让位判据是「长主题句
    + 无本域意图词」，而意图词表永远列不全（未来一周、はどこ 都漏了），失败
    模式是**静默的能力回退**。多义域改用定向否决（config.yaml 里挂在触发词
    上的 `unless`），不动这份契约。

    2026-09-21：机制从 Python 侧的 `_POINTED_INTENT_RE` 字典搬到域声明的
    `intent_required` 字段（与 `unless` 合成同一套精度机制），契约不变。
    """
    from route_domains import intent_gated_domains
    extra = sorted(intent_gated_domains() - {"package_search", "ai_model"})
    assert not extra, f"意图门被扩充（会静默让位真查询）：{extra}"


# 「域正则写坏即静默失能」的检查统一在 tests/test_domain_rule_schema.py：
# 那里同时覆盖条目形态、内联否决禁令、unless 反例与字段白名单。此处不再留
# 第二份实现——两份重复的门禁会各自漂移（旧版只认字符串条目，新条目形态上线
# 当天它就误报了三处）。
